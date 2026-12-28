"""AIML-Based Traffic Management System — Vadodara, Gujarat, India.

Runs strictly on http://127.0.0.1:5005 (configurable via PORT in .env; never 5000).
"""

from __future__ import annotations

import atexit
import logging
import os
import signal
import sys
from datetime import timedelta
from pathlib import Path

from flask import Flask, jsonify, request
from flask_cors import CORS
from flask_socketio import SocketIO, join_room

from ai.detector import YOLOv8nVehicleDetector
from config import Config
from database import close_db, ensure_indexes_and_seed, init_db
from routes.api import api_bp
from routes.auth import auth_bp
from routes.pages import pages_bp
from security import (
    UNSAFE_METHODS,
    csrf_error_response,
    extract_request_csrf_token,
    get_csrf_token,
    is_authenticated,
    is_valid_csrf_token,
)
from services.camera_service import CameraProcessingService
from services.density_service import TrafficDensityAnalyzer
from services.emergency_service import EmergencyPriorityService
from services.signal_service import AdaptiveSignalController

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("traffic_app")


AUTH_ROOM = "authenticated_users"


def create_app(
    mongodb_uri: str | None = None,
    mongodb_database: str | None = None,
    load_yolo_on_start: bool = True,
    start_signal_ticker: bool = True,
) -> tuple[Flask, SocketIO]:
    """Application factory creating Flask + Flask-SocketIO + all services."""
    Config.validate_for_env()

    app = Flask(
        __name__,
        template_folder=str(Config.BASE_DIR / "templates"),
        static_folder=str(Config.BASE_DIR / "static"),
    )
    app.config["SECRET_KEY"] = Config.SECRET_KEY
    app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(days=30)
    app.config["SESSION_COOKIE_HTTPONLY"] = Config.SESSION_COOKIE_HTTPONLY
    app.config["SESSION_COOKIE_SAMESITE"] = Config.SESSION_COOKIE_SAMESITE
    app.config["SESSION_COOKIE_SECURE"] = Config.SESSION_COOKIE_SECURE
    app.config["CSRF_ENABLED"] = Config.WTF_CSRF_ENABLED
    app.config["MAX_CONTENT_LENGTH"] = Config.MAX_CONTENT_LENGTH
    app.config["UPLOAD_FOLDER"] = Config.UPLOAD_FOLDER
    Path(Config.UPLOAD_FOLDER).mkdir(parents=True, exist_ok=True)

    allowed_origins = Config.CORS_ALLOWED_ORIGINS
    CORS(
        app,
        resources={r"/api/*": {"origins": allowed_origins}},
        supports_credentials=True,
    )
    socketio = SocketIO(
        app,
        cors_allowed_origins=allowed_origins if allowed_origins else [],
        async_mode="threading",
    )

    # 1. MongoDB initialization (non-fatal if MongoDB is temporarily unavailable)
    db_ok, db_err = init_db(
        uri=mongodb_uri if mongodb_uri is not None else Config.MONGODB_URI,
        db_name=mongodb_database if mongodb_database is not None else Config.MONGODB_DATABASE,
    )
    if db_ok:
        ensure_indexes_and_seed()
    else:
        logger.warning("Starting without active MongoDB connection: %s", db_err)

    # 2. Single shared YOLOv8n detector (Apple Silicon M1 optimized)
    detector = YOLOv8nVehicleDetector()
    if load_yolo_on_start:
        ai_ok, ai_err = detector.load()
        if not ai_ok:
            logger.warning("%s", ai_err)

    # 3. Core domain services
    density_analyzer = TrafficDensityAnalyzer()

    def emit_stats(payload: dict) -> None:
        socketio.emit("traffic_update", payload, to=AUTH_ROOM)

    def emit_camera(payload: dict) -> None:
        socketio.emit("camera_status", payload, to=AUTH_ROOM)

    def emit_signal(payload: dict) -> None:
        socketio.emit("signal_update", payload, to=AUTH_ROOM)

    def emit_emergency(payload: dict) -> None:
        socketio.emit("emergency_alert", payload, to=AUTH_ROOM)

    camera_service = CameraProcessingService(
        detector=detector,
        density_analyzer=density_analyzer,
        on_stats_update=emit_stats,
        on_camera_status=emit_camera,
    )

    def get_camera_count_for_signals() -> tuple[int, bool, str]:
        snap = camera_service.get_live_stats()
        return snap["active_vehicles"], bool(snap["running"]), str(snap["mode"])

    signal_controller = AdaptiveSignalController(
        get_camera_vehicle_count=get_camera_count_for_signals,
        on_signal_update=emit_signal,
    )
    emergency_service = EmergencyPriorityService(
        signal_controller=signal_controller,
        on_emergency_event=emit_emergency,
    )

    if start_signal_ticker:
        signal_controller.start_ticker()

    app.extensions["traffic_services"] = {
        "detector": detector,
        "density": density_analyzer,
        "camera": camera_service,
        "signals": signal_controller,
        "emergency": emergency_service,
        "socketio": socketio,
    }

    # Expose csrf_token() helper to all Jinja templates
    app.jinja_env.globals["csrf_token"] = get_csrf_token

    # Enforce CSRF validation on state-changing requests (POST/PUT/PATCH/DELETE)
    @app.before_request
    def enforce_csrf():
        if not app.config.get("CSRF_ENABLED", True):
            return None
        if request.method not in UNSAFE_METHODS:
            return None
        # Ensure unauthenticated private API calls return 401 before CSRF 403
        if request.path.startswith("/api/") and request.endpoint != "api.health" and not is_authenticated():
            return jsonify({"ok": False, "error": "Authentication required."}), 401
        if not is_valid_csrf_token(extract_request_csrf_token()):
            return csrf_error_response()
        return None

    # 4. Register blueprints & SocketIO handlers
    app.register_blueprint(auth_bp)
    app.register_blueprint(pages_bp)
    app.register_blueprint(api_bp)

    @socketio.on("connect")
    def on_ws_connect():
        if not is_authenticated():
            logger.info("Rejected unauthenticated Socket.IO connection.")
            return False
        join_room(AUTH_ROOM)
        sid = request.sid
        socketio.emit("camera_status", camera_service.get_camera_status(), to=sid)
        socketio.emit("traffic_update", camera_service.get_live_stats(), to=sid)
        socketio.emit("signal_update", signal_controller.get_status(), to=sid)
        return True

    # 5. JSON error handlers for API routes
    @app.errorhandler(404)
    def handle_404(err):
        return jsonify({"ok": False, "error": "Resource not found."}), 404

    @app.errorhandler(413)
    def handle_413(err):
        return jsonify({"ok": False, "error": f"Uploaded file exceeds max limit of {Config.MAX_UPLOAD_MB} MB."}), 413

    @app.errorhandler(500)
    def handle_500(err):
        return jsonify({"ok": False, "error": "Internal server error."}), 500

    # 6. Graceful shutdown helper
    def shutdown_resources() -> None:
        try:
            camera_service.stop()
        except Exception:
            pass
        try:
            signal_controller.stop_ticker()
        except Exception:
            pass
        try:
            close_db()
        except Exception:
            pass

    app.extensions["shutdown_resources"] = shutdown_resources
    return app, socketio


def main() -> None:
    port = int(os.getenv("PORT", str(Config.PORT)))
    if not Config.IS_PRODUCTION and port == 5000:
        logger.error("Refusing to start locally on port 5000. Use PORT=5005 (default).")
        sys.exit(1)

    app, socketio = create_app()
    shutdown_fn = app.extensions["shutdown_resources"]
    atexit.register(shutdown_fn)

    def _sig_handler(signum, frame):
        logger.info("Received signal %s — shutting down gracefully...", signum)
        shutdown_fn()
        sys.exit(0)

    signal.signal(signal.SIGINT, _sig_handler)
    signal.signal(signal.SIGTERM, _sig_handler)

    logger.info(
        "Starting Traffic Management System (%s) on http://%s:%d (env=%s)",
        Config.location_label(),
        Config.HOST,
        port,
        Config.APP_ENV,
    )
    socketio.run(
        app,
        host=Config.HOST,
        port=port,
        debug=Config.DEBUG,
        use_reloader=False,
        allow_unsafe_werkzeug=not Config.IS_PRODUCTION,
    )


if __name__ == "__main__":
    main()
