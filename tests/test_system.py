"""Comprehensive tests covering Phase 14 requirements."""

from __future__ import annotations

import io
import os
from pathlib import Path

import cv2
import numpy as np

from ai.detector import VEHICLE_CLASSES, YOLOv8nVehicleDetector
from ai.tracker import LineCrossingCounter
from config import Config, mask_stream_url
from database import get_collection, get_db_status
from database.models import DETECTION_SESSIONS, VEHICLES, utc_now
from services.camera_service import validate_stream_url
from services.density_service import TrafficDensityAnalyzer


def test_port_is_5005_not_5000():
    assert Config.PORT == 5005
    assert Config.PORT != 5000


def test_health_endpoint(client):
    resp = client.get("/api/health")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["ok"] is True
    assert data["status"] == "healthy"
    assert data["database_connected"] is True
    assert "ai_model_ready" in data
    assert "camera_connected" in data


def test_database_tables_initialized(test_app):
    status = get_db_status()
    assert status["connected"] is True
    expected = {
        "camera_sources",
        "detection_sessions",
        "vehicles",
        "traffic_records",
        "traffic_density",
        "traffic_signals",
        "signal_history",
        "emergency_alerts",
        "system_settings",
    }
    assert expected.issubset(set(status["tables"]))


def test_dashboard_stats_no_fake_data(auth_client):
    resp = auth_client.get("/api/dashboard/stats")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["ok"] is True
    assert data["active_vehicles"] == 0
    assert data["total_crossings"] == 0
    assert data["status_label"] == "CAMERA NOT CONNECTED"
    assert data["is_live"] is False
    assert data["crossings_by_category"] == {"car": 0, "motorcycle": 0, "bus": 0, "truck": 0}


def test_homepage_renders_dark_dashboard(client):
    from tests.conftest import extract_csrf_token

    # Unauthenticated visitors are redirected to /login
    unauth = client.get("/")
    assert unauth.status_code == 302
    assert "/login" in unauth.headers.get("Location", "")

    # Sign up & log in with real CSRF tokens, then verify existing dashboard renders
    su_tok = extract_csrf_token(client.get("/signup").get_data(as_text=True))
    client.post(
        "/signup",
        data={
            "csrf_token": su_tok,
            "full_name": "Dashboard Tester",
            "email": "tester@vadodara.local",
            "password": "StrongPassword123",
            "confirm_password": "StrongPassword123",
        },
    )
    li_tok = extract_csrf_token(client.get("/login").get_data(as_text=True))
    login_resp = client.post(
        "/login",
        data={"csrf_token": li_tok, "email": "tester@vadodara.local", "password": "StrongPassword123"},
        follow_redirects=True,
    )
    assert login_resp.status_code == 200
    html = login_resp.get_data(as_text=True)
    assert "Vadodara" in html
    assert "CAMERA NOT CONNECTED" in html
    assert "AI MODEL NOT READY" in html
    assert "5005" in html
    assert 'name="csrf-token"' in html


def test_line_crossing_unique_tracking_prevents_double_count():
    counter = LineCrossingCounter(orientation="horizontal", position=0.5)
    # Track 101 starts above line (y=100), crosses below (y=320), jitters back up & down
    frames = [
        [{"tracking_id": 101, "category": "car", "coco_class_id": 2, "confidence": 0.88, "bbox": (50, 80, 150, 120)}],
        [{"tracking_id": 101, "category": "car", "coco_class_id": 2, "confidence": 0.90, "bbox": (50, 290, 150, 350)}],
        [{"tracking_id": 101, "category": "car", "coco_class_id": 2, "confidence": 0.87, "bbox": (50, 100, 150, 160)}],
        [{"tracking_id": 101, "category": "car", "coco_class_id": 2, "confidence": 0.91, "bbox": (50, 300, 150, 360)}],
        # Track 202 (motorcycle) crosses upward
        [{"tracking_id": 202, "category": "motorcycle", "coco_class_id": 3, "confidence": 0.77, "bbox": (200, 300, 240, 360)}],
        [{"tracking_id": 202, "category": "motorcycle", "coco_class_id": 3, "confidence": 0.80, "bbox": (200, 80, 240, 140)}],
    ]
    all_crossings = []
    for dets in frames:
        all_crossings.extend(counter.update(dets, frame_width=640, frame_height=480))

    assert len(all_crossings) == 2
    assert counter.total_crossings == 2
    assert counter.counts_by_category["car"] == 1
    assert counter.counts_by_category["motorcycle"] == 1
    assert counter.counts_by_category["bus"] == 0
    assert counter.counts_by_category["truck"] == 0


def test_rtsp_validation_and_credential_masking():
    ok, _ = validate_stream_url("rtsp://admin:SuperSecret@192.168.1.10:554/stream1")
    assert ok is True
    masked = mask_stream_url("rtsp://admin:SuperSecret@192.168.1.10:554/stream1")
    assert "SuperSecret" not in masked
    assert "admin" not in masked
    assert "***:***@192.168.1.10:554/stream1" in masked

    bad_ok, err = validate_stream_url("ftp://example.com/cam")
    assert bad_ok is False
    assert "Unsupported protocol" in (err or "")


def test_rtsp_connect_invalid_url_returns_400(auth_client):
    resp = auth_client.post("/api/camera/connect", json={"url": "invalid-url"}, headers=auth_client.csrf_headers)
    assert resp.status_code == 400
    data = resp.get_json()
    assert data["ok"] is False


def test_webcam_invalid_index_returns_400(auth_client):
    resp = auth_client.post(
        "/api/camera/start",
        json={"mode": "webcam", "device_index": 99},
        headers=auth_client.csrf_headers,
    )
    assert resp.status_code == 400
    assert resp.get_json()["ok"] is False


def test_density_classification_thresholds():
    analyzer = TrafficDensityAnalyzer(low_max=4, medium_max=10, high_max=18)
    assert analyzer.evaluate(2, occupancy_percentage=5.0)["density_level"] == "LOW"
    assert analyzer.evaluate(7, occupancy_percentage=22.0)["density_level"] == "MEDIUM"
    high = analyzer.evaluate(14, occupancy_percentage=42.0)
    assert high["density_level"] == "HIGH"
    assert high["congestion_warning"] is True
    vhigh = analyzer.evaluate(24, occupancy_percentage=62.0)
    assert vhigh["density_level"] == "VERY HIGH"
    assert vhigh["congestion_warning"] is True


def test_signal_simulation_adaptive_and_override(auth_client):
    r0 = auth_client.get("/api/signals/status")
    assert r0.status_code == 200
    d0 = r0.get_json()
    assert d0["is_simulation"] is True
    assert len(d0["directions"]) == 4

    r1 = auth_client.post(
        "/api/signals/optimize",
        json={"direction_counts": {"North": 2, "East": 14, "South": 1, "West": 3}},
        headers=auth_client.csrf_headers,
    )
    assert r1.status_code == 200
    d1 = r1.get_json()
    east = next(x for x in d1["directions"] if x["direction"] == "East")
    north = next(x for x in d1["directions"] if x["direction"] == "North")
    assert east["allocated_green_seconds"] > north["allocated_green_seconds"]

    r2 = auth_client.post(
        "/api/signals/override",
        json={"direction": "South", "state": "GREEN"},
        headers=auth_client.csrf_headers,
    )
    assert r2.status_code == 200
    d2 = r2.get_json()
    south = next(x for x in d2["directions"] if x["direction"] == "South")
    assert south["state"] == "GREEN"


def test_emergency_priority_activate_history_and_clear(auth_client):
    r1 = auth_client.post(
        "/api/emergency/activate",
        json={"vehicle_type": "Ambulance", "direction": "West", "description": "Test corridor"},
        headers=auth_client.csrf_headers,
    )
    assert r1.status_code == 200
    d1 = r1.get_json()
    assert d1["ok"] is True
    assert d1["alert"]["vehicle_type"] == "Ambulance"
    assert d1["alert"]["registration_mode"] == "MANUAL_SIMULATION"
    assert d1["signals"]["emergency_active"] is True

    rh = auth_client.get("/api/emergency/history")
    assert rh.status_code == 200
    assert len(rh.get_json()["history"]) == 1

    rc = auth_client.post("/api/emergency/clear", headers=auth_client.csrf_headers)
    assert rc.status_code == 200
    assert rc.get_json()["signals"]["emergency_active"] is False


def test_video_upload_validation_and_csv_export(auth_client):
    # Reject invalid extension
    bad = auth_client.post(
        "/api/video/upload",
        data={"video": (io.BytesIO(b"not a video"), "bad.txt")},
        content_type="multipart/form-data",
        headers=auth_client.csrf_headers,
    )
    assert bad.status_code == 400

    # Accept valid synthetic MP4 upload
    tmp_mp4 = Path(Config.UPLOAD_FOLDER) / "_pytest_tmp.mp4"
    writer = cv2.VideoWriter(str(tmp_mp4), cv2.VideoWriter_fourcc(*"mp4v"), 10.0, (320, 240))
    for _ in range(5):
        writer.write(np.zeros((240, 320, 3), dtype=np.uint8))
    writer.release()

    with open(tmp_mp4, "rb") as f:
        good = auth_client.post(
            "/api/video/upload",
            data={"video": (f, "demo.mp4")},
            content_type="multipart/form-data",
            headers=auth_client.csrf_headers,
        )
    assert good.status_code == 201
    uploaded_name = good.get_json()["filename"]
    assert "NOT LIVE CAMERA" in good.get_json()["label"]

    # Clean up temp uploaded files
    tmp_mp4.unlink(missing_ok=True)
    (Path(Config.UPLOAD_FOLDER) / uploaded_name).unlink(missing_ok=True)

    # Seed real MongoDB documents and verify analytics separation + CSV export
    sessions_col = get_collection(DETECTION_SESSIONS)
    vehicles_col = get_collection(VEHICLES)
    now = utc_now()
    s_live_id = sessions_col.insert_one(
        {
            "session_code": "TEST-LIVE-1",
            "detection_mode": "LIVE_WEBCAM",
            "source_label": "Webcam 0",
            "location": "Vadodara, Gujarat, India",
            "is_live": True,
            "status": "COMPLETED",
            "total_crossings": 1,
            "cars_count": 1,
            "motorcycles_count": 0,
            "buses_count": 0,
            "trucks_count": 0,
            "avg_fps": 12.0,
            "frames_processed": 10,
            "started_at": now,
            "ended_at": now,
        }
    ).inserted_id
    s_rec_id = sessions_col.insert_one(
        {
            "session_code": "TEST-REC-1",
            "detection_mode": "RECORDED_VIDEO",
            "source_label": "demo.mp4",
            "location": "Vadodara, Gujarat, India",
            "is_live": False,
            "status": "COMPLETED",
            "total_crossings": 1,
            "cars_count": 0,
            "motorcycles_count": 0,
            "buses_count": 0,
            "trucks_count": 1,
            "avg_fps": 15.0,
            "frames_processed": 10,
            "started_at": now,
            "ended_at": now,
        }
    ).inserted_id
    vehicles_col.insert_many(
        [
            {
                "session_id": s_live_id,
                "tracking_id": 1,
                "category": "car",
                "coco_class_id": 2,
                "confidence": 0.9,
                "camera_source": "Webcam 0",
                "detection_mode": "LIVE_WEBCAM",
                "is_live": True,
                "crossed_line": True,
                "crossing_direction": "IN",
                "detected_at": now,
            },
            {
                "session_id": s_rec_id,
                "tracking_id": 2,
                "category": "truck",
                "coco_class_id": 7,
                "confidence": 0.85,
                "camera_source": "demo.mp4",
                "detection_mode": "RECORDED_VIDEO",
                "is_live": False,
                "crossed_line": True,
                "crossing_direction": "OUT",
                "detected_at": now,
            },
        ]
    )

    an = auth_client.get("/api/analytics?mode=all").get_json()
    assert an["live_vs_recorded"]["live"] == 1
    assert an["live_vs_recorded"]["recorded"] == 1

    csv_resp = auth_client.get("/api/reports/export?type=vehicles&mode=live")
    assert csv_resp.status_code == 200
    assert "text/csv" in csv_resp.content_type
    body = csv_resp.get_data(as_text=True)
    assert "car" in body
    assert "truck" not in body


def test_yolo_model_load_and_vehicle_detection_if_weights_present():
    detector = YOLOv8nVehicleDetector()
    if not detector.model_path.exists():
        ok, err = detector.load()
        assert ok is False
        assert "AI MODEL NOT READY" in (err or "")
        return

    ok, err = detector.load()
    assert ok is True, f"Model failed to load: {err}"
    assert detector.active_device in {"cpu", "mps"}
    assert set(VEHICLE_CLASSES.keys()) == {2, 3, 5, 7}

    blank = np.zeros((320, 320, 3), dtype=np.uint8)
    result = detector.process_frame(blank, run_inference=True, status_banner="TEST")
    assert result.annotated_frame.shape == blank.shape
    assert result.active_count == 0
    assert result.error is None


def test_settings_update(auth_client):
    resp = auth_client.post(
        "/api/settings",
        json={"confidence": 0.45, "frame_skip": 3, "line_position": 0.62, "low_max": 5, "medium_max": 12, "high_max": 20},
        headers=auth_client.csrf_headers,
    )
    assert resp.status_code == 200
    s = resp.get_json()["settings"]
    assert s["yolo_confidence"] == 0.45
    assert s["yolo_frame_skip"] == 3
    assert abs(s["line_position"] - 0.62) < 1e-3
    assert s["density_thresholds"]["low_max"] == 5


def test_camera_detection_persistence_and_retrieval(test_app, auth_client):
    from ai.tracker import CrossingEvent

    app, _ = test_app
    cam = app.extensions["traffic_services"]["camera"]
    density = app.extensions["traffic_services"]["density"]

    # Create session in MongoDB
    sess_id, sess_code = cam._create_db_session(
        mode="RECORDED_VIDEO",
        source_label="pytest_sample.mp4",
        is_live=False,
        device_index=None,
        masked_url=None,
    )
    assert sess_id is not None
    cam._session_id = sess_id
    cam._session_code = sess_code
    cam._total_crossings = 1
    cam._crossings_by_category = {"car": 1, "motorcycle": 0, "bus": 0, "truck": 0}
    cam._active_vehicles = 1
    cam._frames_processed = 5
    cam._fps = 11.5

    cam._persist_crossings(
        [
            CrossingEvent(
                tracking_id=77,
                category="car",
                coco_class_id=2,
                confidence=0.92,
                direction="IN",
                bbox=(10, 20, 110, 120),
            )
        ],
        mode="RECORDED_VIDEO",
        is_live=False,
        source_label="pytest_sample.mp4",
    )
    snap = density.evaluate(vehicle_count=1, occupancy_percentage=8.5, is_live=False, camera_active=True)
    cam._persist_periodic_snapshot("RECORDED_VIDEO", False, "pytest_sample.mp4", snap)
    cam._finalize_session("COMPLETED")

    # Verify via REST APIs (authenticated)
    v_res = auth_client.get("/api/vehicles?category=car&mode=recorded").get_json()
    assert v_res["database_connected"] is True
    assert v_res["count"] == 1
    assert v_res["vehicles"][0]["tracking_id"] == 77

    h_res = auth_client.get("/api/detections/history").get_json()
    assert h_res["count"] == 1
    assert h_res["sessions"][0]["session_code"] == sess_code
    assert h_res["sessions"][0]["status"] == "COMPLETED"

    t_res = auth_client.get("/api/traffic/history?mode=recorded").get_json()
    assert len(t_res["records"]) == 1
    assert len(t_res["density_history"]) == 1
