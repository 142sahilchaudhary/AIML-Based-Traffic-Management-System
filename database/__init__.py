"""Centralized MongoDB (PyMongo) database connection, health checks, and seeding.

Configuration (from .env / Config):
- MONGODB_URI (default: mongodb://127.0.0.1:27017/)
- MONGODB_DATABASE (default: traffic_management_system)
"""

from __future__ import annotations

import logging
import threading
from typing import Any

from bson import ObjectId
from bson.errors import InvalidId
from pymongo import MongoClient
from pymongo.collection import Collection
from pymongo.database import Database
from pymongo.errors import PyMongoError

from config import Config, mask_stream_url
from database.models import (
    ALL_COLLECTIONS,
    COLLECTION_INDEXES,
    SYSTEM_SETTINGS,
    TRAFFIC_SIGNALS,
    utc_now,
)

logger = logging.getLogger(__name__)

_lock = threading.Lock()
_client: MongoClient | None = None
_db: Database | None = None
_db_name: str | None = None
_uri: str | None = None
_last_error: str | None = None


def _sanitize_error(message: str, uri: str | None = None) -> str:
    """Ensure credentials in a MongoDB URI never leak into logs or health JSON."""
    raw = uri or Config.MONGODB_URI
    if raw and "@" in raw and ":" in raw:
        try:
            creds = raw.split("://", 1)[1].split("@", 1)[0]
            if ":" in creds:
                password = creds.split(":", 1)[1]
                if password:
                    message = message.replace(password, "***")
        except Exception:
            pass
    return message


def init_db(uri: str | None = None, db_name: str | None = None) -> tuple[bool, str | None]:
    """Initialize the global MongoClient and verify connectivity via ping.

    Returns (success, error_message). Never raises on connection failure so the
    Flask server can still boot and report diagnostic status via /api/health.
    """
    global _client, _db, _db_name, _uri, _last_error

    target_uri = (uri if uri is not None else Config.MONGODB_URI).strip()
    target_db = (db_name if db_name is not None else Config.MONGODB_DATABASE).strip()

    if not target_uri:
        with _lock:
            _client = None
            _db = None
            _db_name = None
            _uri = None
            _last_error = "MONGODB_URI is not configured. Copy .env.example to .env and set MONGODB_URI."
        return False, _last_error

    if not target_db:
        with _lock:
            _client = None
            _db = None
            _db_name = None
            _uri = target_uri
            _last_error = "MONGODB_DATABASE is not configured."
        return False, _last_error

    try:
        client: MongoClient = MongoClient(
            target_uri,
            serverSelectionTimeoutMS=4000,
            connectTimeoutMS=4000,
            socketTimeoutMS=5000,
        )
        client.admin.command("ping")
        database = client[target_db]

        with _lock:
            if _client is not None:
                try:
                    _client.close()
                except Exception:
                    pass
            _client = client
            _db = database
            _db_name = target_db
            _uri = target_uri
            _last_error = None

        logger.info("MongoDB connected successfully to database '%s' (%s).", target_db, mask_stream_url(target_uri))
        return True, None
    except PyMongoError as exc:
        err = _sanitize_error(str(exc), target_uri)
        with _lock:
            _client = None
            _db = None
            _db_name = target_db
            _uri = target_uri
            _last_error = err
        logger.warning("MongoDB connection failed: %s", err)
        return False, err
    except Exception as exc:
        err = _sanitize_error(str(exc), target_uri)
        with _lock:
            _client = None
            _db = None
            _db_name = target_db
            _uri = target_uri
            _last_error = err
        logger.warning("Unexpected MongoDB init error: %s", err)
        return False, err


def get_client() -> MongoClient | None:
    return _client


def get_database() -> Database | None:
    return _db


def get_collection(name: str) -> Collection:
    """Return a reusable MongoDB collection handle; raises if disconnected."""
    if _db is None:
        raise RuntimeError(_last_error or "MongoDB is not initialized.")
    return _db[name]


def to_object_id(value: str | ObjectId | None) -> ObjectId | None:
    """Safely convert string or ObjectId; return None if invalid."""
    if value is None:
        return None
    if isinstance(value, ObjectId):
        return value
    try:
        return ObjectId(str(value))
    except (InvalidId, TypeError):
        return None


def is_connected() -> bool:
    """Perform a lightweight MongoDB ping check."""
    client = _client
    if client is None or _db is None:
        return False
    try:
        client.admin.command("ping")
        return True
    except Exception:
        return False


def get_db_status() -> dict[str, Any]:
    """Return safe diagnostic status for /api/health (never exposes credentials)."""
    collections: list[str] = []
    connected = False
    error = _last_error

    client = _client
    database = _db
    if client is not None and database is not None:
        try:
            client.admin.command("ping")
            collections = sorted(database.list_collection_names())
            connected = True
            error = None
        except Exception as exc:
            error = _sanitize_error(str(exc), _uri)

    return {
        "connected": connected,
        "configured": bool(_uri or Config.MONGODB_URI),
        "dialect": "mongodb",
        "database": _db_name or Config.MONGODB_DATABASE,
        "collections": collections,
        # Keep `tables` alias for backward compatibility with existing consumers/tests.
        "tables": collections,
        "error": error,
    }


def ensure_indexes_and_seed() -> tuple[bool, str | None]:
    """Create collections/indexes idempotently and seed default signals & settings.

    Uses $setOnInsert so existing records and user modifications are NEVER overwritten.
    """
    if _db is None:
        ok, err = init_db()
        if not ok:
            return False, err

    assert _db is not None
    try:
        existing_cols = set(_db.list_collection_names())
        for col_name in ALL_COLLECTIONS:
            if col_name not in existing_cols:
                _db.create_collection(col_name)

        for col_name, indexes in COLLECTION_INDEXES.items():
            if indexes:
                _db[col_name].create_indexes(indexes)

        now = utc_now()

        # Seed four-direction simulated signals (never overwrites existing state)
        signals_col = _db[TRAFFIC_SIGNALS]
        default_directions = [
            ("North", "GREEN", Config.SIGNAL_MIN_GREEN, Config.SIGNAL_MIN_GREEN),
            ("South", "RED", Config.SIGNAL_MIN_GREEN, 0),
            ("East", "RED", Config.SIGNAL_MIN_GREEN, 0),
            ("West", "RED", Config.SIGNAL_MIN_GREEN, 0),
        ]
        for direction, state, green_s, rem_s in default_directions:
            signals_col.update_one(
                {"direction": direction},
                {
                    "$setOnInsert": {
                        "direction": direction,
                        "state": state,
                        "allocated_green_seconds": green_s,
                        "remaining_seconds": rem_s,
                        "vehicle_count_input": 0,
                        "wait_cycles": 0,
                        "is_simulation": True,
                        "is_emergency_override": False,
                        "updated_at": now,
                    }
                },
                upsert=True,
            )

        # Seed default non-sensitive settings (never overwrites existing settings)
        settings_col = _db[SYSTEM_SETTINGS]
        defaults = [
            ("city_name", Config.CITY_NAME, "location", "Monitoring city name"),
            ("state_name", Config.STATE_NAME, "location", "Monitoring state name"),
            ("country_name", Config.COUNTRY_NAME, "location", "Monitoring country name"),
            ("yolo_confidence", str(Config.YOLO_CONFIDENCE), "ai", "YOLOv8 confidence threshold"),
            ("yolo_image_size", str(Config.YOLO_IMAGE_SIZE), "ai", "YOLOv8 inference image size"),
            ("yolo_frame_skip", str(Config.YOLO_FRAME_SKIP), "ai", "Frames skipped between YOLO runs"),
            ("line_orientation", Config.LINE_ORIENTATION, "counting", "Virtual line orientation (horizontal/vertical)"),
            ("line_position", str(Config.LINE_POSITION), "counting", "Normalized virtual line position (0.1 - 0.9)"),
            ("density_low_max", str(Config.DENSITY_LOW_MAX), "density", "Max active vehicles for LOW density"),
            ("density_medium_max", str(Config.DENSITY_MEDIUM_MAX), "density", "Max active vehicles for MEDIUM density"),
            ("density_high_max", str(Config.DENSITY_HIGH_MAX), "density", "Max active vehicles for HIGH density"),
        ]
        for key, value, category, description in defaults:
            settings_col.update_one(
                {"key": key},
                {
                    "$setOnInsert": {
                        "key": key,
                        "value": value,
                        "category": category,
                        "description": description,
                        "updated_at": now,
                    }
                },
                upsert=True,
            )

        return True, None
    except Exception as exc:
        err = _sanitize_error(str(exc), _uri)
        logger.exception("Failed ensuring MongoDB indexes or seeding defaults: %s", err)
        return False, err


def close_db() -> None:
    """Cleanly close the MongoClient connection pool on shutdown."""
    global _client, _db, _db_name
    with _lock:
        if _client is not None:
            try:
                _client.close()
            except Exception:
                pass
        _client = None
        _db = None
        _db_name = None
