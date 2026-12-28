"""REST API blueprint implementing every required endpoint with strict JSON responses."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from flask import Blueprint, Response, current_app, jsonify, request
from pymongo import DESCENDING
from werkzeug.utils import secure_filename

from config import Config
from database import get_collection, get_db_status
from database import is_connected as db_is_connected
from database.models import (
    DETECTION_SESSIONS,
    SIGNAL_HISTORY,
    SYSTEM_SETTINGS,
    TRAFFIC_DENSITY,
    TRAFFIC_RECORDS,
    VEHICLES,
    iso_or_none,
    utc_now,
)
from services.analytics_service import export_csv, get_analytics
from security import is_authenticated

logger = logging.getLogger(__name__)

api_bp = Blueprint("api", __name__, url_prefix="/api")


@api_bp.before_request
def require_api_auth():
    """Require session login for all private /api/* routes except /api/health."""
    if request.endpoint == "api.health" and request.method == "GET":
        return None
    if request.method == "OPTIONS":
        return None
    if not is_authenticated():
        return jsonify({"ok": False, "error": "Authentication required."}), 401
    return None


def _services() -> dict[str, Any]:
    return current_app.extensions["traffic_services"]


def _json_error(message: str, status_code: int = 400, **extra: Any):
    payload: dict[str, Any] = {"ok": False, "error": message}
    payload.update(extra)
    return jsonify(payload), status_code


def _allowed_video(filename: str) -> bool:
    if "." not in filename:
        return False
    ext = filename.rsplit(".", 1)[1].lower()
    return ext in Config.ALLOWED_VIDEO_EXTENSIONS


# ----------------------------------------------------------------------
# Health & Dashboard Summary
# ----------------------------------------------------------------------

@api_bp.route("/health", methods=["GET"])
def health():
    """Public, minimal health endpoint — exposes no internal paths or DB details."""
    svc = _services()
    cam = svc["camera"].get_camera_status()
    db_status = get_db_status()
    ai_status = svc["detector"].get_status()
    return jsonify(
        {
            "ok": True,
            "status": "healthy" if db_status["connected"] else "degraded",
            "service": "AIML-Based-Traffic-Management-System",
            "database_connected": bool(db_status["connected"]),
            "ai_model_ready": bool(ai_status["loaded"]),
            "camera_connected": bool(cam["connected"]),
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
    )


@api_bp.route("/dashboard/stats", methods=["GET"])
def dashboard_stats():
    svc = _services()
    live = svc["camera"].get_live_stats()
    signals = svc["signals"].get_status()
    active_emergency = svc["emergency"].get_active()
    db_status = get_db_status()

    # Pull latest persisted detections when live buffer is empty (strictly real DB docs)
    recent_db = []
    if not live["recent_detections"] and db_status["connected"]:
        try:
            rows = get_collection(VEHICLES).find().sort("detected_at", DESCENDING).limit(15)
            recent_db = [
                {
                    "id": str(r["_id"]),
                    "tracking_id": r.get("tracking_id"),
                    "category": r.get("category"),
                    "confidence": round(float(r.get("confidence", 0.0)), 3),
                    "direction": r.get("crossing_direction"),
                    "camera_source": r.get("camera_source"),
                    "detection_mode": r.get("detection_mode"),
                    "is_live": bool(r.get("is_live", False)),
                    "detected_at": iso_or_none(r.get("detected_at")),
                }
                for r in rows
            ]
        except Exception as exc:
            logger.debug("Could not fetch recent vehicles from MongoDB: %s", exc)

    return jsonify(
        {
            "ok": True,
            **live,
            "recent_detections": live["recent_detections"] or recent_db,
            "recent_source": "active_session" if live["recent_detections"] else ("database" if recent_db else "none"),
            "database_connected": db_status["connected"],
            "signals_summary": {
                "active_direction": signals["active_direction"],
                "phase": signals["phase"],
                "is_simulation": True,
                "emergency_active": signals["emergency_active"],
            },
            "active_emergency": active_emergency,
            "config": Config.public_summary(),
        }
    )


# ----------------------------------------------------------------------
# Camera Controls & MJPEG Stream
# ----------------------------------------------------------------------

@api_bp.route("/camera/status", methods=["GET"])
def camera_status():
    return jsonify({"ok": True, **_services()["camera"].get_camera_status()})


@api_bp.route("/camera/start", methods=["POST"])
def camera_start():
    data = request.get_json(silent=True) or {}
    mode = str(data.get("mode", "webcam")).strip().lower()
    cam = _services()["camera"]

    if mode in {"webcam", "local", "camera"}:
        try:
            idx = int(data.get("device_index", Config.CAMERA_INDEX))
        except (TypeError, ValueError):
            return _json_error("device_index must be an integer between 0 and 10.", 400)
        ok, msg = cam.start_webcam(device_index=idx)
    elif mode in {"rtsp", "ip", "stream"}:
        ok, msg = cam.connect_stream(stream_url=data.get("url"), name=data.get("name"))
    else:
        return _json_error(f"Unsupported camera mode '{mode}'. Use 'webcam' or 'rtsp'.", 400)

    status_code = 200 if ok else 400
    return jsonify({"ok": ok, "message": msg, "camera": cam.get_camera_status()}), status_code


@api_bp.route("/camera/stop", methods=["POST"])
def camera_stop():
    cam = _services()["camera"]
    ok, msg = cam.stop()
    return jsonify({"ok": ok, "message": msg, "camera": cam.get_camera_status()})


@api_bp.route("/camera/pause", methods=["POST"])
def camera_pause():
    cam = _services()["camera"]
    ok, msg = cam.pause()
    return jsonify({"ok": ok, "message": msg, "camera": cam.get_camera_status()}), (200 if ok else 409)


@api_bp.route("/camera/resume", methods=["POST"])
def camera_resume():
    cam = _services()["camera"]
    ok, msg = cam.resume()
    return jsonify({"ok": ok, "message": msg, "camera": cam.get_camera_status()}), (200 if ok else 409)


@api_bp.route("/camera/connect", methods=["POST"])
def camera_connect():
    data = request.get_json(silent=True) or {}
    url = (data.get("url") or "").strip()
    name = (data.get("name") or "").strip()
    cam = _services()["camera"]

    # If URL omitted, try backend-configured CAMERA_RTSP_URL securely
    ok, msg = cam.connect_stream(stream_url=url or None, name=name or None)
    return jsonify({"ok": ok, "message": msg, "camera": cam.get_camera_status()}), (200 if ok else 400)


@api_bp.route("/camera/stream", methods=["GET"])
def camera_stream():
    cam = _services()["camera"]
    return Response(
        cam.mjpeg_stream(),
        mimetype="multipart/x-mixed-replace; boundary=frame",
        headers={
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "Pragma": "no-cache",
            "Expires": "0",
        },
    )


# ----------------------------------------------------------------------
# Recorded Demo Video Upload & Processing
# ----------------------------------------------------------------------

@api_bp.route("/video/upload", methods=["POST"])
def video_upload():
    if "video" not in request.files and "file" not in request.files:
        return _json_error("No video file provided. Use multipart field name 'video'.", 400)

    file = request.files.get("video") or request.files.get("file")
    if not file or not file.filename:
        return _json_error("Empty filename.", 400)

    if not _allowed_video(file.filename):
        return _json_error("Unsupported file type. Allowed formats: MP4, AVI, MOV.", 400)

    upload_dir = Path(Config.UPLOAD_FOLDER)
    upload_dir.mkdir(parents=True, exist_ok=True)
    safe_name = secure_filename(file.filename)
    unique_name = f"{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}_{safe_name}"
    dest = (upload_dir / unique_name).resolve()
    file.save(str(dest))

    return jsonify(
        {
            "ok": True,
            "message": "Video uploaded successfully. Ready to process through YOLOv8n.",
            "filename": unique_name,
            "original_name": safe_name,
            "size_bytes": dest.stat().st_size,
            "label": "RECORDED VIDEO — NOT LIVE CAMERA",
        }
    ), 201


@api_bp.route("/video/process", methods=["POST"])
def video_process():
    data = request.get_json(silent=True) or {}
    filename = secure_filename(str(data.get("filename", "")).strip())
    if not filename:
        return _json_error("Provide the uploaded video 'filename'.", 400)

    upload_dir = Path(Config.UPLOAD_FOLDER).resolve()
    target = (upload_dir / filename).resolve()
    if not str(target).startswith(str(upload_dir)) or not target.exists():
        return _json_error("Uploaded video file not found.", 404)

    cam = _services()["camera"]
    ok, msg = cam.process_video(str(target))
    return jsonify(
        {
            "ok": ok,
            "message": msg,
            "is_live": False,
            "label": "RECORDED VIDEO — NOT LIVE CAMERA",
            "camera": cam.get_camera_status(),
        }
    ), (200 if ok else 400)


# ----------------------------------------------------------------------
# Vehicles & Detection History
# ----------------------------------------------------------------------

@api_bp.route("/vehicles", methods=["GET"])
def get_vehicles():
    limit = min(500, max(1, request.args.get("limit", default=100, type=int)))
    category = (request.args.get("category") or "").strip().lower()
    mode = (request.args.get("mode") or "all").strip().lower()

    if not db_is_connected():
        return jsonify({"ok": True, "database_connected": False, "vehicles": [], "count": 0})

    try:
        query: dict[str, Any] = {}
        if category in {"car", "motorcycle", "bus", "truck"}:
            query["category"] = category
        if mode == "live":
            query["is_live"] = True
        elif mode in {"recorded", "demo", "video"}:
            query["is_live"] = False

        rows = get_collection(VEHICLES).find(query).sort("detected_at", DESCENDING).limit(limit)
        items = [
            {
                "id": str(r["_id"]),
                "session_id": str(r.get("session_id") or ""),
                "tracking_id": r.get("tracking_id"),
                "category": r.get("category"),
                "coco_class_id": r.get("coco_class_id"),
                "confidence": round(float(r.get("confidence", 0.0)), 3),
                "camera_source": r.get("camera_source"),
                "detection_mode": r.get("detection_mode"),
                "is_live": bool(r.get("is_live", False)),
                "crossed_line": bool(r.get("crossed_line", True)),
                "crossing_direction": r.get("crossing_direction"),
                "detected_at": iso_or_none(r.get("detected_at")),
            }
            for r in rows
        ]
        return jsonify({"ok": True, "database_connected": True, "count": len(items), "vehicles": items})
    except Exception as exc:
        return _json_error(f"Failed querying vehicles: {exc}", 500)


@api_bp.route("/detections/history", methods=["GET"])
def detections_history():
    limit = min(200, max(1, request.args.get("limit", default=50, type=int)))
    if not db_is_connected():
        return jsonify({"ok": True, "database_connected": False, "sessions": [], "count": 0})

    try:
        rows = get_collection(DETECTION_SESSIONS).find().sort("started_at", DESCENDING).limit(limit)
        items = [
            {
                "id": str(s["_id"]),
                "session_code": s.get("session_code"),
                "detection_mode": s.get("detection_mode"),
                "source_label": s.get("source_label"),
                "location": s.get("location"),
                "model_name": s.get("model_name"),
                "device_used": s.get("device_used"),
                "confidence_threshold": s.get("confidence_threshold", 0.35),
                "image_size": s.get("image_size", 640),
                "is_live": bool(s.get("is_live", False)),
                "status": s.get("status"),
                "total_crossings": s.get("total_crossings", 0),
                "cars_count": s.get("cars_count", 0),
                "motorcycles_count": s.get("motorcycles_count", 0),
                "buses_count": s.get("buses_count", 0),
                "trucks_count": s.get("trucks_count", 0),
                "avg_fps": round(float(s.get("avg_fps", 0.0)), 1),
                "frames_processed": s.get("frames_processed", 0),
                "started_at": iso_or_none(s.get("started_at")),
                "ended_at": iso_or_none(s.get("ended_at")),
            }
            for s in rows
        ]
        return jsonify({"ok": True, "database_connected": True, "count": len(items), "sessions": items})
    except Exception as exc:
        return _json_error(f"Failed querying detection history: {exc}", 500)


# ----------------------------------------------------------------------
# Traffic Density & History
# ----------------------------------------------------------------------

@api_bp.route("/traffic/density", methods=["GET"])
def traffic_density():
    svc = _services()
    live = svc["camera"].get_live_stats()
    return jsonify(
        {
            "ok": True,
            "location": Config.location_label(),
            "camera_mode": live["mode"],
            "is_live": live["is_live"],
            **live["density"],
        }
    )


@api_bp.route("/traffic/history", methods=["GET"])
def traffic_history():
    limit = min(300, max(1, request.args.get("limit", default=60, type=int)))
    mode = (request.args.get("mode") or "all").strip().lower()
    if not db_is_connected():
        return jsonify({"ok": True, "database_connected": False, "records": [], "density_history": []})

    try:
        query: dict[str, Any] = {}
        if mode == "live":
            query["is_live"] = True
        elif mode in {"recorded", "demo", "video"}:
            query["is_live"] = False

        rec_rows = list(
            get_collection(TRAFFIC_RECORDS).find(query).sort("recorded_at", DESCENDING).limit(limit)
        )
        den_rows = list(
            get_collection(TRAFFIC_DENSITY).find(query).sort("measured_at", DESCENDING).limit(limit)
        )

        records = [
            {
                "id": str(r["_id"]),
                "detection_mode": r.get("detection_mode"),
                "is_live": bool(r.get("is_live", False)),
                "camera_source": r.get("camera_source"),
                "active_vehicles": r.get("active_vehicles", 0),
                "total_crossings": r.get("total_crossings", 0),
                "cars": r.get("cars", 0),
                "motorcycles": r.get("motorcycles", 0),
                "buses": r.get("buses", 0),
                "trucks": r.get("trucks", 0),
                "fps": round(float(r.get("fps", 0.0)), 1),
                "density_level": r.get("density_level", "LOW"),
                "density_percentage": r.get("density_percentage", 0.0),
                "recorded_at": iso_or_none(r.get("recorded_at")),
            }
            for r in reversed(rec_rows)
        ]
        density_history = [
            {
                "id": str(d["_id"]),
                "detection_mode": d.get("detection_mode"),
                "is_live": bool(d.get("is_live", False)),
                "vehicle_count": d.get("vehicle_count", 0),
                "occupancy_percentage": d.get("occupancy_percentage", 0.0),
                "density_percentage": d.get("density_percentage", 0.0),
                "density_level": d.get("density_level", "LOW"),
                "congestion_warning": bool(d.get("congestion_warning", False)),
                "measured_at": iso_or_none(d.get("measured_at")),
            }
            for d in reversed(den_rows)
        ]
        return jsonify({"ok": True, "database_connected": True, "records": records, "density_history": density_history})
    except Exception as exc:
        return _json_error(f"Failed querying traffic history: {exc}", 500)


# ----------------------------------------------------------------------
# Adaptive Traffic Signals (Simulation)
# ----------------------------------------------------------------------

@api_bp.route("/signals/status", methods=["GET"])
def signals_status():
    svc = _services()
    history: list[dict[str, Any]] = []
    if db_is_connected():
        try:
            rows = get_collection(SIGNAL_HISTORY).find().sort("changed_at", DESCENDING).limit(25)
            history = [
                {
                    "id": str(h["_id"]),
                    "direction": h.get("direction"),
                    "previous_state": h.get("previous_state"),
                    "new_state": h.get("new_state"),
                    "green_duration_seconds": h.get("green_duration_seconds", 0),
                    "vehicle_count_basis": h.get("vehicle_count_basis", 0),
                    "reason": h.get("reason"),
                    "data_basis": h.get("data_basis"),
                    "changed_at": iso_or_none(h.get("changed_at")),
                }
                for h in rows
            ]
        except Exception as exc:
            logger.debug("Could not load signal history: %s", exc)
    return jsonify({"ok": True, **svc["signals"].get_status(), "history": history})


@api_bp.route("/signals/optimize", methods=["POST"])
def signals_optimize():
    data = request.get_json(silent=True) or {}
    direction_counts = data.get("direction_counts")
    if direction_counts is not None and not isinstance(direction_counts, dict):
        return _json_error("direction_counts must be an object mapping North/South/East/West to counts.", 400)

    cleaned: dict[str, int] | None = None
    if direction_counts:
        cleaned = {}
        for k, v in direction_counts.items():
            try:
                cleaned[str(k)] = max(0, int(v))
            except (TypeError, ValueError):
                return _json_error(f"Invalid vehicle count for direction '{k}'.", 400)

    status = _services()["signals"].optimize_now(direction_counts=cleaned)
    return jsonify({"ok": True, "message": "Adaptive signal timings optimized (simulation mode).", **status})


@api_bp.route("/signals/override", methods=["POST"])
def signals_override():
    data = request.get_json(silent=True) or {}
    direction = str(data.get("direction", ""))
    state = str(data.get("state", "GREEN"))
    duration = data.get("duration_seconds")
    if duration is not None:
        try:
            duration = int(duration)
        except (TypeError, ValueError):
            return _json_error("duration_seconds must be an integer.", 400)

    ok, msg, status = _services()["signals"].manual_override(direction, state, duration)
    return jsonify({"ok": ok, "message": msg, **status}), (200 if ok else 400)


@api_bp.route("/signals/auto", methods=["POST"])
def signals_auto():
    data = request.get_json(silent=True) or {}
    enabled = bool(data.get("enabled", True))
    status = _services()["signals"].set_auto_cycle(enabled)
    return jsonify({"ok": True, "message": f"Auto cycle {'enabled' if enabled else 'paused'}.", **status})


# ----------------------------------------------------------------------
# Emergency Vehicle Priority (Manual Simulation)
# ----------------------------------------------------------------------

@api_bp.route("/emergency/activate", methods=["POST"])
def emergency_activate():
    data = request.get_json(silent=True) or {}
    vehicle_type = str(data.get("vehicle_type", "")).strip()
    direction = str(data.get("direction", "")).strip()
    description = data.get("description")

    ok, msg, payload = _services()["emergency"].activate(vehicle_type, direction, description)
    return jsonify({"ok": ok, "message": msg, **payload}), (200 if ok else 400)


@api_bp.route("/emergency/clear", methods=["POST"])
def emergency_clear():
    ok, msg, payload = _services()["emergency"].clear()
    return jsonify({"ok": ok, "message": msg, **payload})


@api_bp.route("/emergency/history", methods=["GET"])
def emergency_history():
    limit = min(200, max(1, request.args.get("limit", default=50, type=int)))
    svc = _services()["emergency"]
    return jsonify(
        {
            "ok": True,
            "active_alert": svc.get_active(),
            "history": svc.get_history(limit=limit),
            "disclaimer": "Manual emergency registration simulation — not automatic detection.",
        }
    )


# ----------------------------------------------------------------------
# Analytics & CSV Export
# ----------------------------------------------------------------------

@api_bp.route("/analytics", methods=["GET"])
def analytics():
    mode = (request.args.get("mode") or "all").strip().lower()
    return jsonify({"ok": True, **get_analytics(mode=mode)})


@api_bp.route("/reports/export", methods=["GET"])
def reports_export():
    report_type = (request.args.get("type") or "vehicles").strip().lower()
    mode = (request.args.get("mode") or "all").strip().lower()
    if report_type not in {"vehicles", "sessions", "density", "records"}:
        return _json_error("Invalid report type. Use vehicles, sessions, density, or records.", 400)

    csv_text, filename = export_csv(report_type=report_type, mode=mode)
    return Response(
        csv_text,
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ----------------------------------------------------------------------
# Settings (non-sensitive tuning & location)
# ----------------------------------------------------------------------

@api_bp.route("/settings", methods=["GET", "POST"])
def settings():
    svc = _services()
    if request.method == "GET":
        return jsonify({"ok": True, "settings": Config.public_summary()})

    data = request.get_json(silent=True) or {}
    try:
        if "confidence" in data:
            conf = float(data["confidence"])
            svc["detector"].update_settings(confidence=conf)
            Config.YOLO_CONFIDENCE = svc["detector"].confidence
        if "image_size" in data:
            imgsz = int(data["image_size"])
            svc["detector"].update_settings(image_size=imgsz)
            Config.YOLO_IMAGE_SIZE = svc["detector"].image_size
        if "frame_skip" in data:
            fskip = int(data["frame_skip"])
            svc["camera"].set_frame_skip(fskip)
            Config.YOLO_FRAME_SKIP = min(15, max(1, fskip))
        if "line_orientation" in data or "line_position" in data:
            svc["detector"].update_settings(
                line_orientation=data.get("line_orientation"),
                line_position=float(data["line_position"]) if "line_position" in data else None,
            )
            Config.LINE_ORIENTATION = svc["detector"].counter.orientation
            Config.LINE_POSITION = svc["detector"].counter.position
        if any(k in data for k in ("low_max", "medium_max", "high_max")):
            svc["density"].update_thresholds(
                low_max=data.get("low_max"),
                medium_max=data.get("medium_max"),
                high_max=data.get("high_max"),
            )
            th = svc["density"].get_thresholds()
            Config.DENSITY_LOW_MAX = th["low_max"]
            Config.DENSITY_MEDIUM_MAX = th["medium_max"]
            Config.DENSITY_HIGH_MAX = th["high_max"]
        if "city" in data and str(data["city"]).strip():
            Config.CITY_NAME = str(data["city"]).strip()[:64]
        if "state" in data and str(data["state"]).strip():
            Config.STATE_NAME = str(data["state"]).strip()[:64]
        if "country" in data and str(data["country"]).strip():
            Config.COUNTRY_NAME = str(data["country"]).strip()[:64]
        if "monitored_direction" in data:
            md = str(data["monitored_direction"]).strip().capitalize()
            if md in {"North", "South", "East", "West"}:
                svc["signals"].monitored_direction = md
    except (TypeError, ValueError) as exc:
        return _json_error(f"Invalid setting value: {exc}", 400)

    if db_is_connected():
        try:
            col = get_collection(SYSTEM_SETTINGS)
            now = utc_now()
            updates = {
                "city_name": Config.CITY_NAME,
                "state_name": Config.STATE_NAME,
                "country_name": Config.COUNTRY_NAME,
                "yolo_confidence": str(Config.YOLO_CONFIDENCE),
                "yolo_image_size": str(Config.YOLO_IMAGE_SIZE),
                "yolo_frame_skip": str(Config.YOLO_FRAME_SKIP),
                "line_orientation": Config.LINE_ORIENTATION,
                "line_position": str(Config.LINE_POSITION),
                "density_low_max": str(Config.DENSITY_LOW_MAX),
                "density_medium_max": str(Config.DENSITY_MEDIUM_MAX),
                "density_high_max": str(Config.DENSITY_HIGH_MAX),
            }
            for k, v in updates.items():
                col.update_one(
                    {"key": k},
                    {"$set": {"value": v, "updated_at": now}, "$setOnInsert": {"key": k, "category": "runtime"}},
                    upsert=True,
                )
        except Exception as exc:
            logger.debug("Could not persist updated settings: %s", exc)

    return jsonify({"ok": True, "message": "Settings updated successfully.", "settings": Config.public_summary()})
