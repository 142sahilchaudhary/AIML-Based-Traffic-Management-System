"""Application configuration loader.

Reads settings from environment variables / `.env` without ever hardcoding
secrets or exposing RTSP credentials to the frontend.
"""

from __future__ import annotations

import os
import secrets
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


def _as_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _as_int(value: str | None, default: int, minimum: int | None = None, maximum: int | None = None) -> int:
    try:
        parsed = int(value) if value is not None and value.strip() != "" else default
    except ValueError:
        parsed = default
    if minimum is not None:
        parsed = max(minimum, parsed)
    if maximum is not None:
        parsed = min(maximum, parsed)
    return parsed


def _as_float(value: str | None, default: float, minimum: float | None = None, maximum: float | None = None) -> float:
    try:
        parsed = float(value) if value is not None and value.strip() != "" else default
    except ValueError:
        parsed = default
    if minimum is not None:
        parsed = max(minimum, parsed)
    if maximum is not None:
        parsed = min(maximum, parsed)
    return parsed


def mask_stream_url(url: str | None) -> str:
    """Return a stream URL with embedded credentials redacted."""
    if not url:
        return ""
    try:
        parsed = urlsplit(url)
        if parsed.username or parsed.password:
            host = parsed.hostname or ""
            if parsed.port:
                host = f"{host}:{parsed.port}"
            netloc = f"***:***@{host}"
            return urlunsplit((parsed.scheme, netloc, parsed.path, parsed.query, parsed.fragment))
        return url
    except Exception:
        return "[REDACTED_STREAM_URL]"


def _parse_origins(raw: str | None, default: list[str]) -> list[str]:
    """Parse comma-separated allowed CORS/Socket.IO origins."""
    if raw is None or not raw.strip():
        return list(default)
    return [item.strip().rstrip("/") for item in raw.split(",") if item.strip()]


class Config:
    """Centralized, environment-driven application configuration."""

    BASE_DIR: Path = BASE_DIR

    # Environment mode: development | production | staging | testing
    APP_ENV: str = os.getenv("APP_ENV", "development").strip().lower()
    IS_PRODUCTION: bool = APP_ENV == "production"

    # Server (local development stays strictly on 127.0.0.1:5005; cloud may pass HOST/PORT)
    HOST: str = os.getenv("HOST", "0.0.0.0" if IS_PRODUCTION else "127.0.0.1")
    PORT: int = _as_int(os.getenv("PORT"), 5005, minimum=1, maximum=65535)
    DEBUG: bool = False if IS_PRODUCTION else _as_bool(os.getenv("DEBUG"), False)

    # Secret key (production MUST supply a strong stable SECRET_KEY)
    _RAW_SECRET_KEY: str = os.getenv("SECRET_KEY", "").strip()
    _PLACEHOLDER_SECRETS: frozenset[str] = frozenset({
        "",
        "replace-with-a-random-secret-key",
        "changeme",
        "dev",
        "secret",
    })
    SECRET_KEY: str = _RAW_SECRET_KEY or ("" if IS_PRODUCTION else secrets.token_hex(32))

    # Session & CSRF cookie security
    SESSION_COOKIE_HTTPONLY: bool = True
    SESSION_COOKIE_SAMESITE: str = os.getenv("SESSION_COOKIE_SAMESITE", "Lax").strip() or "Lax"
    _REQUESTED_SESSION_COOKIE_SECURE: bool = _as_bool(os.getenv("SESSION_COOKIE_SECURE"), IS_PRODUCTION)
    _REQUESTED_CSRF_ENABLED: bool = _as_bool(os.getenv("CSRF_ENABLED"), True)
    SESSION_COOKIE_SECURE: bool = IS_PRODUCTION or _REQUESTED_SESSION_COOKIE_SECURE
    WTF_CSRF_ENABLED: bool = IS_PRODUCTION or _REQUESTED_CSRF_ENABLED

    # Explicit CORS / Socket.IO origin allowlist (NO wildcard "*" in production)
    _DEFAULT_DEV_ORIGINS: list[str] = [
        f"http://127.0.0.1:{PORT}",
        f"http://localhost:{PORT}",
    ]
    CORS_ALLOWED_ORIGINS: list[str] = _parse_origins(
        os.getenv("CORS_ALLOWED_ORIGINS"),
        default=[] if IS_PRODUCTION else _DEFAULT_DEV_ORIGINS,
    )

    @classmethod
    def validate_for_env(
        cls,
        env: str | None = None,
        secret_key: str | None = None,
        cors_origins: list[str] | None = None,
        session_cookie_secure: bool | None = None,
        csrf_enabled: bool | None = None,
    ) -> None:
        """Fail fast in production when insecure defaults are detected."""
        target_env = (env if env is not None else cls.APP_ENV).strip().lower()
        if target_env != "production":
            return

        secure_cookie = (
            session_cookie_secure
            if session_cookie_secure is not None
            else cls._REQUESTED_SESSION_COOKIE_SECURE
        )
        csrf_is_enabled = csrf_enabled if csrf_enabled is not None else cls._REQUESTED_CSRF_ENABLED
        if not secure_cookie:
            raise RuntimeError("Insecure production SESSION_COOKIE_SECURE: secure session cookies are required.")
        if not csrf_is_enabled:
            raise RuntimeError("Insecure production CSRF_ENABLED: CSRF protection must remain enabled.")

        key = (secret_key if secret_key is not None else cls.SECRET_KEY).strip()
        if key in cls._PLACEHOLDER_SECRETS or len(key) < 32:
            raise RuntimeError(
                "Insecure production SECRET_KEY: set a stable random SECRET_KEY (at least 32 characters) in environment variables."
            )

        origins = cors_origins if cors_origins is not None else cls.CORS_ALLOWED_ORIGINS
        if any(o == "*" for o in origins):
            raise RuntimeError(
                "Insecure production CORS_ALLOWED_ORIGINS: wildcard '*' is not allowed in production. Specify explicit origins."
            )

    # Monitoring location metadata
    CITY_NAME: str = os.getenv("CITY_NAME", "Vadodara")
    STATE_NAME: str = os.getenv("STATE_NAME", "Gujarat")
    COUNTRY_NAME: str = os.getenv("COUNTRY_NAME", "India")

    # Database (MongoDB via PyMongo — no hardcoded credentials)
    MONGODB_URI: str = os.getenv("MONGODB_URI", "mongodb://127.0.0.1:27017/").strip()
    MONGODB_DATABASE: str = os.getenv("MONGODB_DATABASE", "traffic_management_system").strip()

    # YOLO AI settings
    YOLO_MODEL_PATH: str = os.getenv("YOLO_MODEL_PATH", "ai/models/yolov8n.pt")
    YOLO_DEVICE: str = os.getenv("YOLO_DEVICE", "cpu").strip().lower()
    YOLO_CONFIDENCE: float = _as_float(os.getenv("YOLO_CONFIDENCE"), 0.35, 0.05, 0.95)
    YOLO_IMAGE_SIZE: int = _as_int(os.getenv("YOLO_IMAGE_SIZE"), 640, 160, 1280)
    YOLO_FRAME_SKIP: int = _as_int(os.getenv("YOLO_FRAME_SKIP"), 2, 1, 15)

    # Camera settings
    CAMERA_MODE: str = os.getenv("CAMERA_MODE", "none").strip().lower()
    CAMERA_INDEX: int = _as_int(os.getenv("CAMERA_INDEX"), 0, 0, 10)
    CAMERA_RTSP_URL: str = os.getenv("CAMERA_RTSP_URL", "").strip()
    CAMERA_RECONNECT_SECONDS: int = _as_int(os.getenv("CAMERA_RECONNECT_SECONDS"), 5, 1, 60)
    ENABLE_DEMO_MODE: bool = _as_bool(os.getenv("ENABLE_DEMO_MODE"), True)

    # Virtual line crossing
    LINE_ORIENTATION: str = os.getenv("LINE_ORIENTATION", "horizontal").strip().lower()
    LINE_POSITION: float = _as_float(os.getenv("LINE_POSITION"), 0.58, 0.1, 0.9)

    # Traffic density thresholds (active vehicles in camera FOV)
    DENSITY_LOW_MAX: int = _as_int(os.getenv("DENSITY_LOW_MAX"), 4, 1, 100)
    DENSITY_MEDIUM_MAX: int = _as_int(os.getenv("DENSITY_MEDIUM_MAX"), 10, 2, 200)
    DENSITY_HIGH_MAX: int = _as_int(os.getenv("DENSITY_HIGH_MAX"), 18, 3, 500)

    # Adaptive traffic signal simulation parameters (seconds)
    SIGNAL_MIN_GREEN: int = _as_int(os.getenv("SIGNAL_MIN_GREEN"), 15, 5, 120)
    SIGNAL_MAX_GREEN: int = _as_int(os.getenv("SIGNAL_MAX_GREEN"), 60, 15, 180)
    SIGNAL_YELLOW_DURATION: int = _as_int(os.getenv("SIGNAL_YELLOW_DURATION"), 4, 2, 10)
    SIGNAL_ALL_RED_DURATION: int = _as_int(os.getenv("SIGNAL_ALL_RED_DURATION"), 2, 1, 10)
    SIGNAL_MAX_WAIT_CYCLES: int = _as_int(os.getenv("SIGNAL_MAX_WAIT_CYCLES"), 3, 1, 10)

    # Uploads
    UPLOAD_FOLDER: str = str((BASE_DIR / os.getenv("UPLOAD_FOLDER", "uploads")).resolve())
    MAX_UPLOAD_MB: int = _as_int(os.getenv("MAX_UPLOAD_MB"), 200, 10, 1024)
    MAX_CONTENT_LENGTH: int = MAX_UPLOAD_MB * 1024 * 1024
    ALLOWED_VIDEO_EXTENSIONS: frozenset[str] = frozenset({"mp4", "avi", "mov"})

    @classmethod
    def resolve_model_path(cls) -> Path:
        raw = Path(cls.YOLO_MODEL_PATH)
        return raw if raw.is_absolute() else (cls.BASE_DIR / raw).resolve()

    @classmethod
    def location_label(cls) -> str:
        parts = [p.strip() for p in (cls.CITY_NAME, cls.STATE_NAME, cls.COUNTRY_NAME) if p and p.strip()]
        return ", ".join(parts) if parts else "Vadodara, Gujarat, India"

    @classmethod
    def public_summary(cls) -> dict:
        """Non-sensitive config summary safe for frontend display."""
        return {
            "host": cls.HOST,
            "port": cls.PORT,
            "city": cls.CITY_NAME,
            "state": cls.STATE_NAME,
            "country": cls.COUNTRY_NAME,
            "location": cls.location_label(),
            "mongodb_database": cls.MONGODB_DATABASE,
            "yolo_device": cls.YOLO_DEVICE,
            "yolo_confidence": cls.YOLO_CONFIDENCE,
            "yolo_image_size": cls.YOLO_IMAGE_SIZE,
            "yolo_frame_skip": cls.YOLO_FRAME_SKIP,
            "camera_mode_default": cls.CAMERA_MODE,
            "camera_index_default": cls.CAMERA_INDEX,
            "rtsp_configured": bool(cls.CAMERA_RTSP_URL),
            "rtsp_masked_url": mask_stream_url(cls.CAMERA_RTSP_URL) if cls.CAMERA_RTSP_URL else "",
            "enable_demo_mode": cls.ENABLE_DEMO_MODE,
            "line_orientation": cls.LINE_ORIENTATION,
            "line_position": cls.LINE_POSITION,
            "density_thresholds": {
                "low_max": cls.DENSITY_LOW_MAX,
                "medium_max": cls.DENSITY_MEDIUM_MAX,
                "high_max": cls.DENSITY_HIGH_MAX,
            },
            "signal_timing": {
                "min_green": cls.SIGNAL_MIN_GREEN,
                "max_green": cls.SIGNAL_MAX_GREEN,
                "yellow": cls.SIGNAL_YELLOW_DURATION,
                "all_red": cls.SIGNAL_ALL_RED_DURATION,
            },
        }
