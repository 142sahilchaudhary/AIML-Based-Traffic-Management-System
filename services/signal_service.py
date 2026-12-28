"""Adaptive 4-direction traffic signal SIMULATION controller.

IMPORTANT:
- This is strictly a software simulation for academic/demonstration purposes.
- It never connects to or controls real public-road traffic lights.
- When live/recorded camera counts exist, they feed the selected monitored
  direction (default: North). All other directions remain explicitly labeled
  as SIMULATION MODE until separate directional cameras are configured.
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable

from config import Config
from database import get_collection
from database import is_connected as db_is_connected
from database.models import SIGNAL_HISTORY, TRAFFIC_SIGNALS, utc_now

logger = logging.getLogger(__name__)

DIRECTIONS: tuple[str, ...] = ("North", "East", "South", "West")


class AdaptiveSignalController:
    """Thread-safe adaptive intersection simulation with fairness & safety phases."""

    def __init__(
        self,
        get_camera_vehicle_count: Callable[[], tuple[int, bool, str]] | None = None,
        on_signal_update: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self._get_camera_count = get_camera_vehicle_count
        self._on_signal_update = on_signal_update
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._ticker_thread: threading.Thread | None = None

        self.min_green = Config.SIGNAL_MIN_GREEN
        self.max_green = Config.SIGNAL_MAX_GREEN
        self.yellow_duration = Config.SIGNAL_YELLOW_DURATION
        self.all_red_duration = Config.SIGNAL_ALL_RED_DURATION
        self.max_wait_cycles = Config.SIGNAL_MAX_WAIT_CYCLES

        self.monitored_direction: str = "North"
        self.auto_cycle_enabled: bool = True
        self._active_direction: str = "North"
        self._phase: str = "GREEN"  # GREEN | YELLOW | ALL_RED
        self._next_direction: str | None = None
        self._remaining_seconds: int = self.min_green
        self._cycle_count: int = 0

        # Emergency preemption state
        self._emergency_active: bool = False
        self._emergency_direction: str | None = None
        self._emergency_vehicle_type: str | None = None

        # Per-direction state (no random counts — starts at 0)
        self._directions: dict[str, dict[str, Any]] = {}
        for d in DIRECTIONS:
            self._directions[d] = {
                "direction": d,
                "state": "GREEN" if d == "North" else "RED",
                "allocated_green_seconds": self.min_green,
                "remaining_seconds": self.min_green if d == "North" else 0,
                "vehicle_count": 0,
                "data_basis": "CAMERA_DERIVED" if d == self.monitored_direction else "SIMULATION",
                "wait_cycles": 0,
                "is_emergency_override": False,
                "last_changed_at": datetime.now(timezone.utc).isoformat(),
            }

        self._last_updated_at: str = datetime.now(timezone.utc).isoformat()

    def start_ticker(self) -> None:
        if self._ticker_thread is not None and self._ticker_thread.is_alive():
            return
        self._stop_event.clear()
        self._ticker_thread = threading.Thread(target=self._tick_loop, name="SignalSimTicker", daemon=True)
        self._ticker_thread.start()

    def stop_ticker(self) -> None:
        self._stop_event.set()
        if self._ticker_thread is not None and self._ticker_thread.is_alive():
            self._ticker_thread.join(timeout=2.0)
        self._ticker_thread = None

    def _tick_loop(self) -> None:
        while not self._stop_event.is_set():
            time.sleep(1.0)
            if self._stop_event.is_set():
                break
            try:
                self.step_one_second()
            except Exception as exc:
                logger.warning("Signal ticker error: %s", exc)

    def _refresh_camera_basis(self) -> None:
        """Pull real vehicle count from camera service for the monitored direction."""
        if self._get_camera_count is None:
            return
        count, camera_active, mode = self._get_camera_count()
        entry = self._directions[self.monitored_direction]
        entry["vehicle_count"] = max(0, int(count)) if camera_active else 0
        entry["data_basis"] = f"CAMERA_DERIVED ({mode})" if camera_active else "SIMULATION"

    def compute_green_duration(self, vehicle_count: int) -> int:
        """Calculate adaptive green seconds bounded by [min_green, max_green]."""
        count = max(0, int(vehicle_count))
        # Base min_green + 2.5s per observed vehicle in FOV
        scaled = self.min_green + int(round(count * 2.5))
        return max(self.min_green, min(self.max_green, scaled))

    def _choose_next_direction(self, exclude: str | None = None) -> tuple[str, str]:
        """Select next green direction using queue count + fairness anti-starvation."""
        candidates = [d for d in DIRECTIONS if d != exclude]

        # Anti-starvation: prioritize any direction waiting >= max_wait_cycles
        starved = [d for d in candidates if self._directions[d]["wait_cycles"] >= self.max_wait_cycles]
        if starved:
            chosen = max(starved, key=lambda d: (self._directions[d]["wait_cycles"], self._directions[d]["vehicle_count"]))
            return chosen, "FAIRNESS_ANTI_STARVATION"

        # Otherwise choose highest vehicle count, breaking ties by longest wait cycles
        chosen = max(
            candidates,
            key=lambda d: (self._directions[d]["vehicle_count"], self._directions[d]["wait_cycles"]),
        )
        basis = "ADAPTIVE_DEMAND" if self._directions[chosen]["vehicle_count"] > 0 else "ROUND_ROBIN_SIMULATION"
        return chosen, basis

    def step_one_second(self) -> dict[str, Any]:
        """Advance the simulated intersection controller by 1 second."""
        changed_records: list[tuple[str, str, str, int, int, str, str]] = []
        with self._lock:
            self._refresh_camera_basis()

            if self._emergency_active:
                # Keep emergency corridor green after safe transition completes
                if self._phase == "GREEN":
                    self._directions[self._active_direction]["remaining_seconds"] = 0
                    self._last_updated_at = datetime.now(timezone.utc).isoformat()
                    snap = self._build_status_locked()
                    emit = True
                else:
                    self._remaining_seconds -= 1
                    self._directions[self._active_direction]["remaining_seconds"] = max(0, self._remaining_seconds)
                    if self._remaining_seconds <= 0:
                        changed_records = self._advance_phase_locked(force_next=self._emergency_direction, reason="EMERGENCY_PRIORITY")
                    snap = self._build_status_locked()
                    emit = True
            elif not self.auto_cycle_enabled:
                snap = self._build_status_locked()
                emit = False
            else:
                self._remaining_seconds -= 1
                self._directions[self._active_direction]["remaining_seconds"] = max(0, self._remaining_seconds)
                if self._remaining_seconds <= 0:
                    changed_records = self._advance_phase_locked()
                snap = self._build_status_locked()
                emit = True

        for rec in changed_records:
            self._persist_transition(*rec)
        if changed_records:
            self._persist_signal_table()
        if emit and self._on_signal_update is not None:
            self._on_signal_update(snap)
        return snap

    def _advance_phase_locked(
        self,
        force_next: str | None = None,
        reason: str | None = None,
    ) -> list[tuple[str, str, str, int, int, str, str]]:
        now_iso = datetime.now(timezone.utc).isoformat()
        transitions: list[tuple[str, str, str, int, int, str, str]] = []

        if self._phase == "GREEN":
            # Transition active direction GREEN -> YELLOW
            cur = self._active_direction
            prev_state = self._directions[cur]["state"]
            self._directions[cur]["state"] = "YELLOW"
            self._directions[cur]["last_changed_at"] = now_iso
            self._phase = "YELLOW"
            self._remaining_seconds = self.yellow_duration
            self._directions[cur]["remaining_seconds"] = self.yellow_duration
            if force_next:
                self._next_direction = force_next
            elif self._next_direction is None:
                self._next_direction, _ = self._choose_next_direction(exclude=cur)
            transitions.append(
                (cur, prev_state, "YELLOW", 0, self._directions[cur]["vehicle_count"], reason or "PHASE_YELLOW", self._directions[cur]["data_basis"])
            )
            return transitions

        if self._phase == "YELLOW":
            # Transition YELLOW -> ALL_RED safety clearance
            cur = self._active_direction
            prev_state = self._directions[cur]["state"]
            self._directions[cur]["state"] = "RED"
            self._directions[cur]["remaining_seconds"] = 0
            self._directions[cur]["last_changed_at"] = now_iso
            self._phase = "ALL_RED"
            self._remaining_seconds = self.all_red_duration
            transitions.append(
                (cur, prev_state, "RED", 0, self._directions[cur]["vehicle_count"], reason or "ALL_RED_CLEARANCE", self._directions[cur]["data_basis"])
            )
            return transitions

        # ALL_RED -> GREEN for next direction
        chosen = force_next or self._next_direction
        computed_reason = reason or "ADAPTIVE_CYCLE"
        if not chosen or chosen not in DIRECTIONS:
            chosen, computed_reason = self._choose_next_direction(exclude=self._active_direction)
        self._next_direction = None

        for d in DIRECTIONS:
            if d == chosen:
                self._directions[d]["wait_cycles"] = 0
            else:
                self._directions[d]["wait_cycles"] += 1
                self._directions[d]["state"] = "RED"
                self._directions[d]["remaining_seconds"] = 0
                self._directions[d]["is_emergency_override"] = False

        green_secs = self.compute_green_duration(self._directions[chosen]["vehicle_count"])
        prev_state = self._directions[chosen]["state"]
        self._directions[chosen]["state"] = "GREEN"
        self._directions[chosen]["allocated_green_seconds"] = green_secs
        self._directions[chosen]["remaining_seconds"] = 0 if self._emergency_active else green_secs
        self._directions[chosen]["is_emergency_override"] = self._emergency_active and (chosen == self._emergency_direction)
        self._directions[chosen]["last_changed_at"] = now_iso

        self._active_direction = chosen
        self._phase = "GREEN"
        self._remaining_seconds = green_secs
        self._cycle_count += 1
        self._last_updated_at = now_iso

        basis = "EMERGENCY" if self._emergency_active else self._directions[chosen]["data_basis"]
        transitions.append(
            (chosen, prev_state, "GREEN", green_secs, self._directions[chosen]["vehicle_count"], computed_reason, basis)
        )
        return transitions

    def optimize_now(self, direction_counts: dict[str, int] | None = None) -> dict[str, Any]:
        """Update simulated direction demands (optional) and optimize green durations."""
        transitions: list[tuple[str, str, str, int, int, str, str]] = []
        with self._lock:
            self._refresh_camera_basis()

            if direction_counts:
                for d, count in direction_counts.items():
                    norm = d.strip().capitalize()
                    if norm in DIRECTIONS:
                        self._directions[norm]["vehicle_count"] = max(0, int(count))
                        if norm != self.monitored_direction:
                            self._directions[norm]["data_basis"] = "MANUAL_INPUT"

            for d in DIRECTIONS:
                self._directions[d]["allocated_green_seconds"] = self.compute_green_duration(
                    self._directions[d]["vehicle_count"]
                )

            if not self._emergency_active:
                best_dir, reason = self._choose_next_direction(exclude=self._active_direction)
                if self._directions[best_dir]["vehicle_count"] > self._directions[self._active_direction]["vehicle_count"]:
                    self._next_direction = best_dir
                    if self._phase == "GREEN":
                        transitions = self._advance_phase_locked(force_next=best_dir, reason=f"OPTIMIZE_{reason}")
                else:
                    # Extend/adjust current green smoothly
                    new_green = self._directions[self._active_direction]["allocated_green_seconds"]
                    self._remaining_seconds = max(5, min(self.max_green, new_green))
                    self._directions[self._active_direction]["remaining_seconds"] = self._remaining_seconds

            self._last_updated_at = datetime.now(timezone.utc).isoformat()
            snap = self._build_status_locked()

        for rec in transitions:
            self._persist_transition(*rec)
        self._persist_signal_table()
        if self._on_signal_update is not None:
            self._on_signal_update(snap)
        return snap

    def manual_override(self, direction: str, state: str = "GREEN", duration_seconds: int | None = None) -> tuple[bool, str, dict[str, Any]]:
        norm_dir = direction.strip().capitalize()
        norm_state = state.strip().upper()
        if norm_dir not in DIRECTIONS:
            return False, f"Invalid direction '{direction}'. Use North, South, East, or West.", self.get_status()
        if norm_state not in {"RED", "YELLOW", "GREEN"}:
            return False, f"Invalid signal state '{state}'. Use RED, YELLOW, or GREEN.", self.get_status()

        transitions: list[tuple[str, str, str, int, int, str, str]] = []
        with self._lock:
            now_iso = datetime.now(timezone.utc).isoformat()
            dur = int(duration_seconds) if duration_seconds else self.compute_green_duration(self._directions[norm_dir]["vehicle_count"])
            dur = max(self.min_green, min(self.max_green, dur))

            if norm_state == "GREEN":
                for d in DIRECTIONS:
                    if d != norm_dir and self._directions[d]["state"] != "RED":
                        transitions.append((d, self._directions[d]["state"], "RED", 0, self._directions[d]["vehicle_count"], "MANUAL_OVERRIDE", "MANUAL"))
                        self._directions[d]["state"] = "RED"
                        self._directions[d]["remaining_seconds"] = 0
                        self._directions[d]["last_changed_at"] = now_iso
                prev = self._directions[norm_dir]["state"]
                self._directions[norm_dir]["state"] = "GREEN"
                self._directions[norm_dir]["allocated_green_seconds"] = dur
                self._directions[norm_dir]["remaining_seconds"] = dur
                self._directions[norm_dir]["wait_cycles"] = 0
                self._directions[norm_dir]["last_changed_at"] = now_iso
                self._active_direction = norm_dir
                self._phase = "GREEN"
                self._remaining_seconds = dur
                transitions.append((norm_dir, prev, "GREEN", dur, self._directions[norm_dir]["vehicle_count"], "MANUAL_OVERRIDE", "MANUAL"))
            else:
                prev = self._directions[norm_dir]["state"]
                self._directions[norm_dir]["state"] = norm_state
                self._directions[norm_dir]["remaining_seconds"] = self.yellow_duration if norm_state == "YELLOW" else 0
                self._directions[norm_dir]["last_changed_at"] = now_iso
                transitions.append((norm_dir, prev, norm_state, 0, self._directions[norm_dir]["vehicle_count"], "MANUAL_OVERRIDE", "MANUAL"))

            self._last_updated_at = now_iso
            snap = self._build_status_locked()

        for rec in transitions:
            self._persist_transition(*rec)
        self._persist_signal_table()
        if self._on_signal_update is not None:
            self._on_signal_update(snap)
        return True, f"Simulated signal for {norm_dir} set to {norm_state}.", snap

    def activate_emergency(self, direction: str, vehicle_type: str) -> dict[str, Any]:
        norm_dir = direction.strip().capitalize()
        transitions: list[tuple[str, str, str, int, int, str, str]] = []
        with self._lock:
            self._emergency_active = True
            self._emergency_direction = norm_dir
            self._emergency_vehicle_type = vehicle_type
            for d in DIRECTIONS:
                self._directions[d]["is_emergency_override"] = (d == norm_dir)

            if self._active_direction == norm_dir and self._phase == "GREEN":
                self._directions[norm_dir]["remaining_seconds"] = 0
            else:
                # Safe transition via YELLOW -> ALL_RED -> target GREEN
                if self._phase == "GREEN":
                    transitions = self._advance_phase_locked(force_next=norm_dir, reason=f"EMERGENCY_{vehicle_type.upper()}")
                else:
                    self._next_direction = norm_dir
            self._last_updated_at = datetime.now(timezone.utc).isoformat()
            snap = self._build_status_locked()

        for rec in transitions:
            self._persist_transition(*rec)
        self._persist_signal_table()
        if self._on_signal_update is not None:
            self._on_signal_update(snap)
        return snap

    def clear_emergency(self) -> dict[str, Any]:
        with self._lock:
            self._emergency_active = False
            self._emergency_direction = None
            self._emergency_vehicle_type = None
            for d in DIRECTIONS:
                self._directions[d]["is_emergency_override"] = False
            green_secs = self.compute_green_duration(self._directions[self._active_direction]["vehicle_count"])
            self._remaining_seconds = green_secs
            self._directions[self._active_direction]["remaining_seconds"] = green_secs
            self._last_updated_at = datetime.now(timezone.utc).isoformat()
            snap = self._build_status_locked()

        self._persist_signal_table()
        if self._on_signal_update is not None:
            self._on_signal_update(snap)
        return snap

    def set_auto_cycle(self, enabled: bool) -> dict[str, Any]:
        with self._lock:
            self.auto_cycle_enabled = bool(enabled)
            snap = self._build_status_locked()
        if self._on_signal_update is not None:
            self._on_signal_update(snap)
        return snap

    def _build_status_locked(self) -> dict[str, Any]:
        return {
            "is_simulation": True,
            "simulation_label": "SIMULATION MODE — NOT CONTROLLING PUBLIC-ROAD TRAFFIC LIGHTS",
            "auto_cycle_enabled": self.auto_cycle_enabled,
            "active_direction": self._active_direction,
            "phase": self._phase,
            "monitored_direction": self.monitored_direction,
            "cycle_count": self._cycle_count,
            "emergency_active": self._emergency_active,
            "emergency_direction": self._emergency_direction,
            "emergency_vehicle_type": self._emergency_vehicle_type,
            "timing": {
                "min_green": self.min_green,
                "max_green": self.max_green,
                "yellow": self.yellow_duration,
                "all_red": self.all_red_duration,
            },
            "directions": [dict(self._directions[d]) for d in DIRECTIONS],
            "last_updated_at": self._last_updated_at,
        }

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            self._refresh_camera_basis()
            return self._build_status_locked()

    def _persist_transition(
        self,
        direction: str,
        previous_state: str,
        new_state: str,
        green_duration: int,
        vehicle_count_basis: int,
        reason: str,
        data_basis: str,
    ) -> None:
        if not db_is_connected():
            return
        try:
            get_collection(SIGNAL_HISTORY).insert_one(
                {
                    "direction": direction,
                    "previous_state": previous_state,
                    "new_state": new_state,
                    "green_duration_seconds": green_duration,
                    "vehicle_count_basis": vehicle_count_basis,
                    "reason": reason[:120],
                    "data_basis": data_basis[:32],
                    "changed_at": utc_now(),
                }
            )
        except Exception as exc:
            logger.debug("Could not persist signal history: %s", exc)

    def _persist_signal_table(self) -> None:
        if not db_is_connected():
            return
        try:
            col = get_collection(TRAFFIC_SIGNALS)
            now = utc_now()
            for d in DIRECTIONS:
                info = self._directions[d]
                col.update_one(
                    {"direction": d},
                    {
                        "$set": {
                            "direction": d,
                            "state": info["state"],
                            "allocated_green_seconds": info["allocated_green_seconds"],
                            "remaining_seconds": info["remaining_seconds"],
                            "vehicle_count_input": info["vehicle_count"],
                            "wait_cycles": info["wait_cycles"],
                            "is_simulation": True,
                            "is_emergency_override": info["is_emergency_override"],
                            "updated_at": now,
                        }
                    },
                    upsert=True,
                )
        except Exception as exc:
            logger.debug("Could not persist traffic_signals collection: %s", exc)
