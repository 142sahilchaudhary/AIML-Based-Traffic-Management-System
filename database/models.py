"""MongoDB collection names, index definitions, and document helpers.

Database: traffic_management_system
All collections preserve the exact names and logical fields previously used in
the relational schema so APIs, analytics, and CSV exports remain backward compatible.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from pymongo import ASCENDING, DESCENDING, IndexModel

# Reusable collection name constants
USERS = "users"
CAMERA_SOURCES = "camera_sources"
DETECTION_SESSIONS = "detection_sessions"
VEHICLES = "vehicles"
TRAFFIC_RECORDS = "traffic_records"
TRAFFIC_DENSITY = "traffic_density"
TRAFFIC_SIGNALS = "traffic_signals"
SIGNAL_HISTORY = "signal_history"
EMERGENCY_ALERTS = "emergency_alerts"
SYSTEM_SETTINGS = "system_settings"

ALL_COLLECTIONS: tuple[str, ...] = (
    USERS,
    CAMERA_SOURCES,
    DETECTION_SESSIONS,
    VEHICLES,
    TRAFFIC_RECORDS,
    TRAFFIC_DENSITY,
    TRAFFIC_SIGNALS,
    SIGNAL_HISTORY,
    EMERGENCY_ALERTS,
    SYSTEM_SETTINGS,
)

# Declarative, idempotent index definitions per collection
COLLECTION_INDEXES: dict[str, list[IndexModel]] = {
    USERS: [
        IndexModel([("email", ASCENDING)], unique=True, name="uq_users_email"),
    ],
    DETECTION_SESSIONS: [
        IndexModel([("session_code", ASCENDING)], unique=True, name="uq_sessions_code"),
        IndexModel([("detection_mode", ASCENDING)], name="ix_sessions_mode"),
        IndexModel([("started_at", DESCENDING)], name="ix_sessions_started"),
    ],
    VEHICLES: [
        IndexModel([("session_id", ASCENDING), ("tracking_id", ASCENDING)], name="ix_vehicles_session_track"),
        IndexModel([("category", ASCENDING), ("detected_at", DESCENDING)], name="ix_vehicles_cat_ts"),
        IndexModel([("detected_at", DESCENDING)], name="ix_vehicles_detected_at"),
        IndexModel([("is_live", ASCENDING), ("detected_at", DESCENDING)], name="ix_vehicles_live_ts"),
    ],
    TRAFFIC_RECORDS: [
        IndexModel([("detection_mode", ASCENDING), ("recorded_at", DESCENDING)], name="ix_records_mode_ts"),
        IndexModel([("is_live", ASCENDING), ("recorded_at", DESCENDING)], name="ix_records_live_ts"),
    ],
    TRAFFIC_DENSITY: [
        IndexModel([("measured_at", DESCENDING)], name="ix_density_measured"),
        IndexModel([("is_live", ASCENDING), ("measured_at", DESCENDING)], name="ix_density_live_ts"),
    ],
    TRAFFIC_SIGNALS: [
        IndexModel([("direction", ASCENDING)], unique=True, name="uq_signals_direction"),
    ],
    SIGNAL_HISTORY: [
        IndexModel([("direction", ASCENDING)], name="ix_signal_history_dir"),
        IndexModel([("changed_at", DESCENDING)], name="ix_signal_history_changed"),
    ],
    EMERGENCY_ALERTS: [
        IndexModel([("activated_at", DESCENDING)], name="ix_emergency_activated"),
        IndexModel([("status", ASCENDING)], name="ix_emergency_status"),
    ],
    SYSTEM_SETTINGS: [
        IndexModel([("key", ASCENDING)], unique=True, name="uq_settings_key"),
    ],
}


def utc_now() -> datetime:
    """Return timezone-naive UTC datetime for consistent MongoDB storage."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def iso_or_none(value: Any) -> str | None:
    """Safely convert a datetime (or ISO string) into ISO-8601 string."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def str_id(doc: dict[str, Any] | None) -> str | None:
    """Return string form of MongoDB _id."""
    if not doc or "_id" not in doc:
        return None
    return str(doc["_id"])


def build_user_doc(
    full_name: str,
    email: str,
    password_hash: str,
    role: str = "operator",
) -> dict[str, Any]:
    return {
        "full_name": full_name,
        "email": email.strip().lower(),
        "password_hash": password_hash,
        "role": role,
        "is_active": True,
        "created_at": utc_now(),
        "last_login_at": None,
    }
