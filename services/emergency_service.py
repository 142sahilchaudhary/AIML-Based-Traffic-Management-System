"""Manual emergency vehicle priority SIMULATION service.

IMPORTANT:
- Supports Ambulance, Fire Brigade, and Police events registered manually.
- Does NOT claim automatic emergency vehicle visual or siren recognition.
- Persists all events to the emergency_alerts MongoDB collection.
"""

from __future__ import annotations

import logging
import threading
from datetime import datetime, timezone
from typing import Any, Callable

from pymongo import DESCENDING

from database import get_collection
from database import is_connected as db_is_connected
from database.models import EMERGENCY_ALERTS, iso_or_none, utc_now
from services.signal_service import DIRECTIONS, AdaptiveSignalController

logger = logging.getLogger(__name__)

VALID_EMERGENCY_TYPES: dict[str, str] = {
    "ambulance": "Ambulance",
    "fire brigade": "Fire Brigade",
    "fire": "Fire Brigade",
    "police": "Police",
}


class EmergencyPriorityService:
    """Coordinates manual emergency alerts with the simulated signal controller."""

    def __init__(
        self,
        signal_controller: AdaptiveSignalController,
        on_emergency_event: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.signal_controller = signal_controller
        self._on_emergency_event = on_emergency_event
        self._lock = threading.Lock()
        self._active_alert: dict[str, Any] | None = None
        self._active_db_id: str | None = None
        self._memory_history: list[dict[str, Any]] = []

    def activate(
        self,
        vehicle_type: str,
        direction: str,
        description: str | None = None,
    ) -> tuple[bool, str, dict[str, Any]]:
        norm_type = VALID_EMERGENCY_TYPES.get((vehicle_type or "").strip().lower())
        if not norm_type:
            return False, "Invalid emergency vehicle type. Choose Ambulance, Fire Brigade, or Police.", {}

        norm_dir = (direction or "").strip().capitalize()
        if norm_dir not in DIRECTIONS:
            return False, "Invalid direction. Choose North, South, East, or West.", {}

        now = utc_now()
        now_iso = datetime.now(timezone.utc).isoformat()
        note = (description or "").strip()[:255] or f"Manual {norm_type} priority simulation for {norm_dir} approach."

        db_id: str | None = None
        if db_is_connected():
            try:
                col = get_collection(EMERGENCY_ALERTS)
                # Close any previous active alert cleanly
                for old in col.find({"status": "ACTIVE"}):
                    started = old.get("activated_at") or now
                    duration = max(0, int((now - started).total_seconds()))
                    col.update_one(
                        {"_id": old["_id"]},
                        {"$set": {"status": "CLEARED", "cleared_at": now, "duration_seconds": duration}},
                    )

                res = col.insert_one(
                    {
                        "vehicle_type": norm_type,
                        "direction": norm_dir,
                        "status": "ACTIVE",
                        "registration_mode": "MANUAL_SIMULATION",
                        "description": note,
                        "activated_at": now,
                        "cleared_at": None,
                        "duration_seconds": None,
                    }
                )
                db_id = str(res.inserted_id)
            except Exception as exc:
                logger.warning("Could not persist emergency alert: %s", exc)

        payload = {
            "id": db_id,
            "vehicle_type": norm_type,
            "direction": norm_dir,
            "status": "ACTIVE",
            "registration_mode": "MANUAL_SIMULATION",
            "disclaimer": "Manual emergency registration — not automatic emergency vehicle detection.",
            "description": note,
            "activated_at": now_iso,
            "cleared_at": None,
            "duration_seconds": None,
        }

        with self._lock:
            self._active_alert = payload
            self._active_db_id = db_id
            self._memory_history.insert(0, dict(payload))
            self._memory_history = self._memory_history[:50]

        signal_state = self.signal_controller.activate_emergency(norm_dir, norm_type)

        if self._on_emergency_event is not None:
            self._on_emergency_event({"alert": payload, "signals": signal_state})

        return True, f"Emergency priority simulation activated for {norm_type} on {norm_dir} corridor.", {
            "alert": payload,
            "signals": signal_state,
        }

    def clear(self) -> tuple[bool, str, dict[str, Any]]:
        now = utc_now()
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._lock:
            active = self._active_alert
            db_id = self._active_db_id
            self._active_alert = None
            self._active_db_id = None

        if db_is_connected():
            try:
                col = get_collection(EMERGENCY_ALERTS)
                for row in col.find({"status": "ACTIVE"}):
                    started = row.get("activated_at") or now
                    duration = max(0, int((now - started).total_seconds()))
                    col.update_one(
                        {"_id": row["_id"]},
                        {"$set": {"status": "CLEARED", "cleared_at": now, "duration_seconds": duration}},
                    )
            except Exception as exc:
                logger.warning("Could not clear emergency alerts in MongoDB: %s", exc)

        if active is not None:
            active["status"] = "CLEARED"
            active["cleared_at"] = now_iso
            for item in self._memory_history:
                if item.get("status") == "ACTIVE" and item.get("id") == db_id:
                    item["status"] = "CLEARED"
                    item["cleared_at"] = now_iso

        signal_state = self.signal_controller.clear_emergency()
        if self._on_emergency_event is not None:
            self._on_emergency_event({"alert": None, "signals": signal_state})

        return True, "Emergency priority cleared. Returned to normal adaptive simulation.", {
            "alert": None,
            "signals": signal_state,
        }

    def get_active(self) -> dict[str, Any] | None:
        with self._lock:
            return dict(self._active_alert) if self._active_alert else None

    def get_history(self, limit: int = 50) -> list[dict[str, Any]]:
        if db_is_connected():
            try:
                col = get_collection(EMERGENCY_ALERTS)
                rows = col.find().sort("activated_at", DESCENDING).limit(limit)
                return [
                    {
                        "id": str(r["_id"]),
                        "vehicle_type": r.get("vehicle_type", ""),
                        "direction": r.get("direction", ""),
                        "status": r.get("status", "CLEARED"),
                        "registration_mode": r.get("registration_mode", "MANUAL_SIMULATION"),
                        "description": r.get("description"),
                        "activated_at": iso_or_none(r.get("activated_at")),
                        "cleared_at": iso_or_none(r.get("cleared_at")),
                        "duration_seconds": r.get("duration_seconds"),
                    }
                    for r in rows
                ]
            except Exception as exc:
                logger.warning("Could not read emergency history from MongoDB: %s", exc)
        with self._lock:
            return [dict(item) for item in self._memory_history[:limit]]
