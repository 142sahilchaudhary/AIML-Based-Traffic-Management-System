"""Background camera & video processing service with thread synchronization.

Supports three honest input modes:
- Mode A: Built-in MacBook webcam (cv2.VideoCapture, default index 0)
- Mode B: Future IP camera / CCTV (RTSP, RTSPS, HTTP streams) with secure credential masking
- Mode C: Recorded demo video upload (MP4, AVI, MOV) clearly labeled NOT LIVE

Guarantees:
- No duplicate worker threads
- Non-blocking Flask requests
- Clean VideoCapture release on stop or app shutdown
- Zero fake/random counts
- Real MJPEG output + throttled SocketIO live broadcasts
"""

from __future__ import annotations

import logging
import os
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Generator
from urllib.parse import urlsplit

import cv2
import numpy as np

from ai.detector import YOLOv8nVehicleDetector
from ai.tracker import CATEGORY_KEYS
from config import Config, mask_stream_url
from database import get_collection
from database import is_connected as db_is_connected
from database.models import (
    CAMERA_SOURCES,
    DETECTION_SESSIONS,
    TRAFFIC_DENSITY,
    TRAFFIC_RECORDS,
    VEHICLES,
    utc_now,
)
from services.density_service import TrafficDensityAnalyzer

logger = logging.getLogger(__name__)

ALLOWED_STREAM_SCHEMES = frozenset({"rtsp", "rtsps", "http", "https"})


def validate_stream_url(url: str) -> tuple[bool, str | None]:
    """Validate RTSP/RTSPS/HTTP video stream URL format safely."""
    cleaned = (url or "").strip()
    if not cleaned:
        return False, "Stream URL is required."
    try:
        parsed = urlsplit(cleaned)
    except Exception:
        return False, "Malformed stream URL."
    if parsed.scheme.lower() not in ALLOWED_STREAM_SCHEMES:
        return False, "Unsupported protocol. Use rtsp://, rtsps://, http://, or https://."
    if not parsed.hostname:
        return False, "Stream URL must include a valid hostname or IP address."
    if any(ch.isspace() for ch in cleaned):
        return False, "Stream URL must not contain whitespace."
    return True, None


class CameraProcessingService:
    """Manages a single background VideoCapture + YOLOv8n worker thread."""

    def __init__(
        self,
        detector: YOLOv8nVehicleDetector,
        density_analyzer: TrafficDensityAnalyzer,
        on_stats_update: Callable[[dict[str, Any]], None] | None = None,
        on_camera_status: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.detector = detector
        self.density_analyzer = density_analyzer
        self._on_stats_update = on_stats_update
        self._on_camera_status = on_camera_status

        self._state_lock = threading.Lock()
        self._frame_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._pause_event = threading.Event()

        self._worker: threading.Thread | None = None
        self._cap: cv2.VideoCapture | None = None
        self._latest_jpeg: bytes | None = None
        self._latest_frame_seq: int = 0

        # Active source state (RTSP raw URL kept strictly in backend memory — NEVER returned to frontend)
        self._mode: str = "NONE"  # NONE | LIVE_WEBCAM | LIVE_RTSP | RECORDED_VIDEO
        self._status: str = "CAMERA NOT CONNECTED"
        self._is_live: bool = False
        self._is_running: bool = False
        self._is_paused: bool = False
        self._source_label: str = "No camera connected"
        self._device_index: int | None = None
        self._rtsp_url_secret: str = Config.CAMERA_RTSP_URL
        self._rtsp_masked_url: str = mask_stream_url(Config.CAMERA_RTSP_URL)
        self._video_path: str | None = None
        self._last_error: str | None = None
        self._frame_skip: int = Config.YOLO_FRAME_SKIP
        self._session_id: Any = None
        self._camera_source_id: Any = None
        self._session_code: str | None = None
        self._started_at: str | None = None
        self._last_update_at: str | None = None

        # Live telemetry (always derived strictly from actual YOLO inference; starts at 0)
        self._fps: float = 0.0
        self._inference_ms: float = 0.0
        self._frames_processed: int = 0
        self._active_vehicles: int = 0
        self._active_by_category: dict[str, int] = {k: 0 for k in CATEGORY_KEYS}
        self._total_crossings: int = 0
        self._crossings_by_category: dict[str, int] = {k: 0 for k in CATEGORY_KEYS}
        self._unique_seen: int = 0
        self._occupancy_pct: float = 0.0
        self._recent_events: list[dict[str, Any]] = []
        self._density_snapshot: dict[str, Any] = self.density_analyzer.empty_snapshot()
        self._last_db_record_ts: float = 0.0
        self._last_emit_ts: float = 0.0

    # ------------------------------------------------------------------
    # Public Control Methods
    # ------------------------------------------------------------------

    def start_webcam(self, device_index: int | None = None) -> tuple[bool, str]:
        idx = int(Config.CAMERA_INDEX if device_index is None else device_index)
        if idx < 0 or idx > 10:
            return False, "Webcam device index must be between 0 and 10."

        return self._start_worker(
            mode="LIVE_WEBCAM",
            source=idx,
            source_label=f"Built-in Webcam (Index {idx})",
            is_live=True,
            device_index=idx,
            masked_url=None,
            video_path=None,
        )

    def connect_stream(self, stream_url: str | None = None, name: str | None = None) -> tuple[bool, str]:
        url = (stream_url or self._rtsp_url_secret or Config.CAMERA_RTSP_URL).strip()
        ok, err = validate_stream_url(url)
        if not ok:
            with self._state_lock:
                self._last_error = err
            return False, err or "Invalid stream URL."

        # Store raw URL only inside backend memory; expose only masked URL everywhere else.
        masked = mask_stream_url(url)
        with self._state_lock:
            self._rtsp_url_secret = url
            self._rtsp_masked_url = masked

        label = (name or "").strip() or f"IP Camera ({masked})"
        return self._start_worker(
            mode="LIVE_RTSP",
            source=url,
            source_label=label,
            is_live=True,
            device_index=None,
            masked_url=masked,
            video_path=None,
        )

    def process_video(self, video_path: str) -> tuple[bool, str]:
        resolved = Path(video_path).resolve()
        upload_root = Path(Config.UPLOAD_FOLDER).resolve()
        if not str(resolved).startswith(str(upload_root)):
            return False, "Invalid video path outside upload directory."
        if not resolved.exists() or not resolved.is_file():
            return False, f"Video file not found: {resolved.name}"

        ext = resolved.suffix.lower().lstrip(".")
        if ext not in Config.ALLOWED_VIDEO_EXTENSIONS:
            return False, f"Unsupported video format '.{ext}'. Allowed: MP4, AVI, MOV."

        return self._start_worker(
            mode="RECORDED_VIDEO",
            source=str(resolved),
            source_label=f"Recorded Video: {resolved.name}",
            is_live=False,
            device_index=None,
            masked_url=None,
            video_path=str(resolved),
        )

    def pause(self) -> tuple[bool, str]:
        with self._state_lock:
            if not self._is_running:
                return False, "No active camera or video stream to pause."
            self._pause_event.set()
            self._is_paused = True
            self._status = "PAUSED"
            self._update_session_status("PAUSED")
        self._emit_camera_status()
        return True, "Processing paused."

    def resume(self) -> tuple[bool, str]:
        with self._state_lock:
            if not self._is_running:
                return False, "No active camera or video stream to resume."
            self._pause_event.clear()
            self._is_paused = False
            self._status = "LIVE CAMERA CONNECTED" if self._is_live else "RECORDED VIDEO DEMO"
            self._update_session_status("RUNNING")
        self._emit_camera_status()
        return True, "Processing resumed."

    def stop(self) -> tuple[bool, str]:
        worker_to_join: threading.Thread | None = None
        with self._state_lock:
            if not self._is_running and self._worker is None:
                self._status = "CAMERA NOT CONNECTED"
                self._mode = "NONE"
                self._is_live = False
                return True, "Camera is already stopped."
            self._stop_event.set()
            self._pause_event.clear()
            worker_to_join = self._worker

        if worker_to_join is not None and worker_to_join.is_alive():
            worker_to_join.join(timeout=4.0)

        self._release_capture()
        with self._state_lock:
            self._finalize_session("COMPLETED")
            self._worker = None
            self._is_running = False
            self._is_paused = False
            self._mode = "NONE"
            self._is_live = False
            self._status = "CAMERA NOT CONNECTED"
            self._source_label = "No camera connected"
            self._fps = 0.0
            self._active_vehicles = 0
            self._active_by_category = {k: 0 for k in CATEGORY_KEYS}
            self._occupancy_pct = 0.0
            self._density_snapshot = self.density_analyzer.empty_snapshot()
            self._last_update_at = datetime.now(timezone.utc).isoformat()

        with self._frame_lock:
            self._latest_jpeg = None

        self._emit_camera_status()
        self._emit_stats(force=True)
        return True, "Camera stopped and resources released."

    def set_frame_skip(self, frame_skip: int) -> None:
        with self._state_lock:
            self._frame_skip = min(15, max(1, int(frame_skip)))

    # ------------------------------------------------------------------
    # Worker Lifecycle
    # ------------------------------------------------------------------

    def _start_worker(
        self,
        mode: str,
        source: int | str,
        source_label: str,
        is_live: bool,
        device_index: int | None,
        masked_url: str | None,
        video_path: str | None,
    ) -> tuple[bool, str]:
        # Stop any existing worker first to avoid duplicate camera threads
        if self._worker is not None and self._worker.is_alive():
            self.stop()

        # Ensure YOLO model is loaded once
        if not self.detector.is_loaded:
            ok, err = self.detector.load()
            if not ok:
                with self._state_lock:
                    self._last_error = err
                self._emit_camera_status()
                return False, err or "AI MODEL NOT READY"

        # Open VideoCapture and verify at least one readable handle before starting thread
        cap = self._open_capture(source, mode)
        if cap is None or not cap.isOpened():
            if cap is not None:
                cap.release()
            err_msg = self._diagnose_open_failure(mode, device_index, masked_url)
            with self._state_lock:
                self._status = "CAMERA NOT CONNECTED"
                self._last_error = err_msg
                self._mode = "NONE"
                self._is_live = False
            self._emit_camera_status()
            return False, err_msg

        self.detector.reset_tracking()
        self._stop_event.clear()
        self._pause_event.clear()

        with self._state_lock:
            self._cap = cap
            self._mode = mode
            self._is_live = is_live
            self._is_running = True
            self._is_paused = False
            self._source_label = source_label
            self._device_index = device_index
            self._video_path = video_path
            self._last_error = None
            self._status = "LIVE CAMERA CONNECTED" if is_live else "RECORDED VIDEO DEMO"
            self._fps = 0.0
            self._inference_ms = 0.0
            self._frames_processed = 0
            self._active_vehicles = 0
            self._active_by_category = {k: 0 for k in CATEGORY_KEYS}
            self._total_crossings = 0
            self._crossings_by_category = {k: 0 for k in CATEGORY_KEYS}
            self._unique_seen = 0
            self._occupancy_pct = 0.0
            self._recent_events = []
            self._started_at = datetime.now(timezone.utc).isoformat()
            self._last_update_at = self._started_at
            self._density_snapshot = self.density_analyzer.empty_snapshot()
            self._session_id, self._session_code = self._create_db_session(
                mode=mode,
                source_label=source_label,
                is_live=is_live,
                device_index=device_index,
                masked_url=masked_url,
            )

            self._worker = threading.Thread(
                target=self._run_loop,
                args=(mode, source, is_live, source_label),
                name=f"CameraWorker-{mode}",
                daemon=True,
            )
            self._worker.start()

        self._emit_camera_status()
        return True, f"Started {source_label}."

    def _open_capture(self, source: int | str, mode: str) -> cv2.VideoCapture | None:
        try:
            if mode == "LIVE_WEBCAM":
                # AVFoundation is native on macOS Apple Silicon
                if os.uname().sysname == "Darwin":
                    cap = cv2.VideoCapture(int(source), cv2.CAP_AVFOUNDATION)
                    if not cap.isOpened():
                        cap.release()
                        cap = cv2.VideoCapture(int(source))
                else:
                    cap = cv2.VideoCapture(int(source))
                cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
                return cap

            if mode == "LIVE_RTSP":
                os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp|stimeout;5000000")
                cap = cv2.VideoCapture(str(source), cv2.CAP_FFMPEG)
                if not cap.isOpened():
                    cap.release()
                    cap = cv2.VideoCapture(str(source))
                cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
                return cap

            return cv2.VideoCapture(str(source))
        except Exception as exc:
            logger.warning("VideoCapture open failed for %s: %s", mode, exc)
            return None

    def _diagnose_open_failure(self, mode: str, device_index: int | None, masked_url: str | None) -> str:
        if mode == "LIVE_WEBCAM":
            return (
                f"Unable to open webcam at index {device_index}. On macOS, verify camera permission in "
                "System Settings → Privacy & Security → Camera for your Terminal / Python / IDE, and ensure "
                "no other app is using the webcam."
            )
        if mode == "LIVE_RTSP":
            return (
                f"Unable to connect to IP camera stream ({masked_url}). Check network reachability, "
                "RTSP port (usually 554), stream path, and camera credentials in backend configuration."
            )
        return "Unable to open the uploaded video file. Verify the file is a valid MP4, AVI, or MOV video."

    def _release_capture(self) -> None:
        with self._state_lock:
            cap = self._cap
            self._cap = None
        if cap is not None:
            try:
                cap.release()
            except Exception as exc:
                logger.warning("Error releasing VideoCapture: %s", exc)

    def _run_loop(self, mode: str, source: int | str, is_live: bool, source_label: str) -> None:
        logger.info("Camera worker started: mode=%s source=%s", mode, source_label)
        frame_idx = 0
        fps_start = time.perf_counter()
        fps_frames = 0
        consecutive_failures = 0
        video_fps = 25.0

        with self._state_lock:
            if self._cap is not None:
                prop_fps = self._cap.get(cv2.CAP_PROP_FPS)
                if prop_fps and 1.0 <= prop_fps <= 120.0:
                    video_fps = float(prop_fps)

        frame_interval = 1.0 / video_fps if not is_live else 0.0
        banner = (
            f"LIVE CAMERA CONNECTED | {Config.location_label()} | FOV ONLY"
            if is_live
            else f"RECORDED VIDEO — NOT LIVE CAMERA | {Config.location_label()}"
        )

        try:
            while not self._stop_event.is_set():
                if self._pause_event.is_set():
                    time.sleep(0.1)
                    continue

                loop_t0 = time.perf_counter()
                with self._state_lock:
                    cap = self._cap
                    frame_skip = self._frame_skip

                if cap is None:
                    break

                ok, frame = cap.read()
                if not ok or frame is None:
                    if mode == "RECORDED_VIDEO":
                        # Video finished cleanly — do NOT loop silently or pretend it's live
                        logger.info("Recorded video playback finished: %s", source_label)
                        with self._state_lock:
                            self._finalize_session("COMPLETED")
                            self._status = "RECORDED VIDEO COMPLETED"
                            self._is_running = False
                            self._last_update_at = datetime.now(timezone.utc).isoformat()
                        self._emit_camera_status()
                        self._emit_stats(force=True)
                        break

                    consecutive_failures += 1
                    logger.warning("Frame read failure #%d for %s", consecutive_failures, source_label)
                    if consecutive_failures >= 10:
                        with self._state_lock:
                            self._status = "CAMERA DISCONNECTED"
                            self._last_error = (
                                "Camera stream disconnected after repeated frame read failures. "
                                "Attempting to clean up resources."
                            )
                            self._finalize_session("ERROR")
                            self._is_running = False
                        self._emit_camera_status()
                        break
                    time.sleep(0.15)
                    continue

                consecutive_failures = 0
                frame_idx += 1

                # Resize oversized frames gently for smooth MacBook Air M1 CPU throughput
                h, w = frame.shape[:2]
                if w > 960:
                    scale = 960.0 / w
                    frame = cv2.resize(frame, (960, int(h * scale)), interpolation=cv2.INTER_AREA)

                run_ai = (frame_idx % frame_skip == 1) or frame_skip == 1
                analysis = self.detector.process_frame(frame, run_inference=run_ai, status_banner=banner)

                density = self.density_analyzer.evaluate(
                    vehicle_count=analysis.active_count,
                    occupancy_percentage=analysis.occupancy_percentage,
                    is_live=is_live,
                    camera_active=True,
                )

                # Update FPS counter using wall clock
                fps_frames += 1
                elapsed = time.perf_counter() - fps_start
                if elapsed >= 0.75:
                    measured_fps = fps_frames / elapsed
                    fps_start = time.perf_counter()
                    fps_frames = 0
                else:
                    measured_fps = self._fps

                # Encode annotated frame as JPEG for MJPEG stream
                enc_ok, jpeg_buf = cv2.imencode(".jpg", analysis.annotated_frame, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
                if enc_ok:
                    with self._frame_lock:
                        self._latest_jpeg = jpeg_buf.tobytes()
                        self._latest_frame_seq += 1

                now_iso = datetime.now(timezone.utc).isoformat()
                with self._state_lock:
                    self._fps = round(measured_fps, 1)
                    if run_ai:
                        self._inference_ms = analysis.inference_ms
                        self._frames_processed += 1
                    self._active_vehicles = analysis.active_count
                    self._active_by_category = dict(analysis.active_by_category)
                    self._total_crossings = analysis.total_crossings
                    self._crossings_by_category = dict(analysis.crossings_by_category)
                    self._unique_seen = analysis.unique_seen
                    self._occupancy_pct = analysis.occupancy_percentage
                    self._density_snapshot = density
                    self._last_update_at = now_iso

                    for ev in analysis.new_crossings:
                        self._recent_events.insert(
                            0,
                            {
                                "tracking_id": ev.tracking_id,
                                "category": ev.category,
                                "confidence": round(ev.confidence, 3),
                                "direction": ev.direction,
                                "camera_source": source_label,
                                "detection_mode": mode,
                                "is_live": is_live,
                                "detected_at": now_iso,
                            },
                        )
                    self._recent_events = self._recent_events[:50]

                # Persist new unique crossings immediately to MongoDB
                if analysis.new_crossings:
                    self._persist_crossings(analysis.new_crossings, mode, is_live, source_label)

                # Persist periodic density + traffic record snapshots (~every 5s)
                now_mono = time.monotonic()
                if now_mono - self._last_db_record_ts >= 5.0:
                    self._last_db_record_ts = now_mono
                    self._persist_periodic_snapshot(mode, is_live, source_label, density)

                # Throttled SocketIO broadcast (~every 0.5s)
                if now_mono - self._last_emit_ts >= 0.5:
                    self._last_emit_ts = now_mono
                    self._emit_stats()

                if not is_live and frame_interval > 0:
                    spent = time.perf_counter() - loop_t0
                    remaining = frame_interval - spent
                    if remaining > 0:
                        time.sleep(remaining)
        except Exception as exc:
            logger.exception("Unhandled error in camera worker loop: %s", exc)
            with self._state_lock:
                self._status = "CAMERA ERROR"
                self._last_error = str(exc)
                self._is_running = False
                self._finalize_session("ERROR")
            self._emit_camera_status()
        finally:
            self._release_capture()
            logger.info("Camera worker exited: mode=%s", mode)

    # ------------------------------------------------------------------
    # MJPEG Generator
    # ------------------------------------------------------------------

    def mjpeg_stream(self) -> Generator[bytes, None, None]:
        """Yield multipart JPEG frames for /api/camera/stream."""
        last_seq = -1
        placeholder_sent = False
        while True:
            with self._frame_lock:
                jpeg = self._latest_jpeg
                seq = self._latest_frame_seq

            if jpeg is not None and seq != last_seq:
                last_seq = seq
                placeholder_sent = False
                yield b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + jpeg + b"\r\n"
                time.sleep(0.03)
            elif jpeg is None and not placeholder_sent:
                placeholder = self._render_placeholder_jpeg()
                placeholder_sent = True
                yield b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + placeholder + b"\r\n"
                time.sleep(0.5)
            else:
                if not self._is_running and placeholder_sent:
                    time.sleep(0.5)
                    placeholder_sent = False
                else:
                    time.sleep(0.05)

    def _render_placeholder_jpeg(self) -> bytes:
        canvas = np.zeros((420, 760, 3), dtype=np.uint8)
        canvas[:] = (26, 15, 10)  # Deep navy BGR
        cv2.rectangle(canvas, (20, 20), (740, 400), (70, 48, 28), 1)
        status_text = self._status
        sub_text = (
            "Select Built-in Webcam, IP/RTSP Camera, or Upload Recorded Demo Video"
            if "NOT CONNECTED" in status_text
            else f"Location: {Config.location_label()} — Monitoring Field of View Only"
        )
        cv2.putText(canvas, status_text, (180, 195), cv2.FONT_HERSHEY_SIMPLEX, 0.95, (238, 211, 34), 2, cv2.LINE_AA)
        cv2.putText(canvas, sub_text, (105, 238), cv2.FONT_HERSHEY_SIMPLEX, 0.52, (190, 175, 160), 1, cv2.LINE_AA)
        cv2.putText(
            canvas,
            f"AI Engine: {'READY (' + self.detector.active_device.upper() + ')' if self.detector.is_loaded else 'AI MODEL NOT READY'}",
            (245, 275),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.52,
            (140, 220, 160) if self.detector.is_loaded else (80, 110, 255),
            1,
            cv2.LINE_AA,
        )
        ok, buf = cv2.imencode(".jpg", canvas, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
        return buf.tobytes() if ok else b""

    # ------------------------------------------------------------------
    # State Snapshots (credential-safe)
    # ------------------------------------------------------------------

    def get_camera_status(self) -> dict[str, Any]:
        with self._state_lock:
            return {
                "connected": self._is_running,
                "running": self._is_running,
                "paused": self._is_paused,
                "mode": self._mode,
                "is_live": self._is_live,
                "status_label": self._status,
                "source_label": self._source_label,
                "device_index": self._device_index,
                "rtsp_configured": bool(self._rtsp_url_secret),
                "rtsp_masked_url": self._rtsp_masked_url,
                "frame_skip": self._frame_skip,
                "fps": self._fps,
                "inference_ms": self._inference_ms,
                "frames_processed": self._frames_processed,
                "session_id": str(self._session_id) if self._session_id is not None else None,
                "session_code": self._session_code,
                "started_at": self._started_at,
                "last_update_at": self._last_update_at,
                "last_error": self._last_error,
                "ai_model": self.detector.get_status(),
                "location": Config.location_label(),
                "fov_disclaimer": "Measures only the connected camera's field of view — not Vadodara-wide live traffic.",
            }

    def get_live_stats(self) -> dict[str, Any]:
        with self._state_lock:
            return {
                "mode": self._mode,
                "is_live": self._is_live,
                "running": self._is_running,
                "paused": self._is_paused,
                "status_label": self._status,
                "ai_status_label": "AI MODEL READY" if self.detector.is_loaded else "AI MODEL NOT READY",
                "source_label": self._source_label,
                "location": Config.location_label(),
                "fov_disclaimer": "Counts represent the connected camera's field of view only.",
                "active_vehicles": self._active_vehicles,
                "active_by_category": dict(self._active_by_category),
                "total_crossings": self._total_crossings,
                "crossings_by_category": dict(self._crossings_by_category),
                "unique_seen": self._unique_seen,
                "fps": self._fps,
                "inference_ms": self._inference_ms,
                "frames_processed": self._frames_processed,
                "occupancy_percentage": self._occupancy_pct,
                "density": dict(self._density_snapshot),
                "recent_detections": list(self._recent_events[:15]),
                "session_code": self._session_code,
                "last_update_at": self._last_update_at,
                "last_error": self._last_error,
            }

    # ------------------------------------------------------------------
    # Database Persistence (graceful if DB temporarily disconnected)
    # ------------------------------------------------------------------

    def _create_db_session(
        self,
        mode: str,
        source_label: str,
        is_live: bool,
        device_index: int | None,
        masked_url: str | None,
    ) -> tuple[Any, str]:
        code = f"SES-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:6].upper()}"
        if not db_is_connected():
            self._camera_source_id = None
            return None, code
        try:
            now = utc_now()
            cam_res = get_collection(CAMERA_SOURCES).insert_one(
                {
                    "name": source_label[:120],
                    "source_type": "webcam" if mode == "LIVE_WEBCAM" else ("rtsp" if mode == "LIVE_RTSP" else "video"),
                    "location": Config.location_label(),
                    "device_index": device_index,
                    "masked_url": masked_url,
                    "is_live": is_live,
                    "is_active": True,
                    "status": "CONNECTED" if is_live else "PROCESSING_DEMO",
                    "last_connected_at": now,
                    "created_at": now,
                }
            )
            self._camera_source_id = cam_res.inserted_id

            sess_res = get_collection(DETECTION_SESSIONS).insert_one(
                {
                    "session_code": code,
                    "camera_source_id": cam_res.inserted_id,
                    "detection_mode": mode,
                    "source_label": source_label[:255],
                    "location": Config.location_label(),
                    "model_name": self.detector.model_path.name,
                    "device_used": self.detector.active_device,
                    "confidence_threshold": self.detector.confidence,
                    "image_size": self.detector.image_size,
                    "is_live": is_live,
                    "status": "RUNNING",
                    "total_crossings": 0,
                    "cars_count": 0,
                    "motorcycles_count": 0,
                    "buses_count": 0,
                    "trucks_count": 0,
                    "avg_fps": 0.0,
                    "frames_processed": 0,
                    "started_at": now,
                    "ended_at": None,
                    "notes": None,
                }
            )
            return sess_res.inserted_id, code
        except Exception as exc:
            logger.warning("Could not create MongoDB detection session: %s", exc)
            return None, code

    def _update_session_status(self, status: str) -> None:
        if self._session_id is None or not db_is_connected():
            return
        try:
            get_collection(DETECTION_SESSIONS).update_one(
                {"_id": self._session_id},
                {"$set": {"status": status}},
            )
        except Exception as exc:
            logger.warning("Could not update session status: %s", exc)

    def _finalize_session(self, status: str) -> None:
        if self._session_id is None or not db_is_connected():
            return
        try:
            get_collection(DETECTION_SESSIONS).update_one(
                {"_id": self._session_id},
                {
                    "$set": {
                        "status": status,
                        "ended_at": utc_now(),
                        "total_crossings": self._total_crossings,
                        "cars_count": self._crossings_by_category.get("car", 0),
                        "motorcycles_count": self._crossings_by_category.get("motorcycle", 0),
                        "buses_count": self._crossings_by_category.get("bus", 0),
                        "trucks_count": self._crossings_by_category.get("truck", 0),
                        "frames_processed": self._frames_processed,
                        "avg_fps": self._fps,
                    }
                },
            )
            if self._camera_source_id is not None:
                get_collection(CAMERA_SOURCES).update_one(
                    {"_id": self._camera_source_id},
                    {"$set": {"is_active": False, "status": "DISCONNECTED"}},
                )
        except Exception as exc:
            logger.warning("Could not finalize MongoDB detection session: %s", exc)

    def _persist_crossings(self, events: list, mode: str, is_live: bool, source_label: str) -> None:
        if self._session_id is None or not db_is_connected():
            return
        try:
            now = utc_now()
            docs = [
                {
                    "session_id": self._session_id,
                    "tracking_id": ev.tracking_id,
                    "category": ev.category,
                    "coco_class_id": ev.coco_class_id,
                    "confidence": ev.confidence,
                    "camera_source": source_label[:180],
                    "detection_mode": mode,
                    "is_live": is_live,
                    "crossed_line": True,
                    "crossing_direction": ev.direction,
                    "bbox_x1": ev.bbox[0],
                    "bbox_y1": ev.bbox[1],
                    "bbox_x2": ev.bbox[2],
                    "bbox_y2": ev.bbox[3],
                    "detected_at": now,
                }
                for ev in events
            ]
            if docs:
                get_collection(VEHICLES).insert_many(docs)
            get_collection(DETECTION_SESSIONS).update_one(
                {"_id": self._session_id},
                {
                    "$set": {
                        "total_crossings": self._total_crossings,
                        "cars_count": self._crossings_by_category.get("car", 0),
                        "motorcycles_count": self._crossings_by_category.get("motorcycle", 0),
                        "buses_count": self._crossings_by_category.get("bus", 0),
                        "trucks_count": self._crossings_by_category.get("truck", 0),
                        "frames_processed": self._frames_processed,
                        "avg_fps": self._fps,
                    }
                },
            )
        except Exception as exc:
            logger.warning("Could not persist vehicle crossings: %s", exc)

    def _persist_periodic_snapshot(self, mode: str, is_live: bool, source_label: str, density: dict[str, Any]) -> None:
        if not db_is_connected():
            return
        try:
            now = utc_now()
            get_collection(TRAFFIC_DENSITY).insert_one(
                {
                    "session_id": self._session_id,
                    "camera_source": source_label[:180],
                    "detection_mode": mode,
                    "is_live": is_live,
                    "vehicle_count": density["vehicle_count"],
                    "occupancy_percentage": density["occupancy_percentage"],
                    "density_percentage": density["density_percentage"],
                    "density_level": density["density_level"],
                    "congestion_warning": density["congestion_warning"],
                    "warning_message": density.get("warning_message"),
                    "measured_at": now,
                }
            )
            get_collection(TRAFFIC_RECORDS).insert_one(
                {
                    "session_id": self._session_id,
                    "camera_source": source_label[:180],
                    "detection_mode": mode,
                    "is_live": is_live,
                    "location": Config.location_label(),
                    "active_vehicles": self._active_vehicles,
                    "total_crossings": self._total_crossings,
                    "cars": self._crossings_by_category.get("car", 0),
                    "motorcycles": self._crossings_by_category.get("motorcycle", 0),
                    "buses": self._crossings_by_category.get("bus", 0),
                    "trucks": self._crossings_by_category.get("truck", 0),
                    "fps": self._fps,
                    "density_level": density["density_level"],
                    "density_percentage": density["density_percentage"],
                    "recorded_at": now,
                }
            )
        except Exception as exc:
            logger.warning("Could not persist periodic traffic snapshot: %s", exc)

    # ------------------------------------------------------------------
    # Event Hooks
    # ------------------------------------------------------------------

    def _emit_stats(self, force: bool = False) -> None:
        if self._on_stats_update is None:
            return
        try:
            self._on_stats_update(self.get_live_stats())
        except Exception as exc:
            logger.debug("Stats callback error: %s", exc)

    def _emit_camera_status(self) -> None:
        if self._on_camera_status is None:
            return
        try:
            self._on_camera_status(self.get_camera_status())
        except Exception as exc:
            logger.debug("Camera status callback error: %s", exc)
