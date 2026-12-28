"""Traffic density analysis based strictly on real camera detections."""

from __future__ import annotations

import threading
from datetime import datetime, timezone
from typing import Any

from config import Config


class TrafficDensityAnalyzer:
    """Computes LOW / MEDIUM / HIGH / VERY HIGH density for the monitored FOV."""

    def __init__(
        self,
        low_max: int | None = None,
        medium_max: int | None = None,
        high_max: int | None = None,
    ) -> None:
        self._lock = threading.Lock()
        self.low_max = int(low_max if low_max is not None else Config.DENSITY_LOW_MAX)
        self.medium_max = int(medium_max if medium_max is not None else Config.DENSITY_MEDIUM_MAX)
        self.high_max = int(high_max if high_max is not None else Config.DENSITY_HIGH_MAX)
        self._ensure_ordering()
        self._latest: dict[str, Any] = self.empty_snapshot()

    def _ensure_ordering(self) -> None:
        self.low_max = max(1, self.low_max)
        self.medium_max = max(self.low_max + 1, self.medium_max)
        self.high_max = max(self.medium_max + 1, self.high_max)

    def update_thresholds(self, low_max: int | None = None, medium_max: int | None = None, high_max: int | None = None) -> None:
        with self._lock:
            if low_max is not None:
                self.low_max = int(low_max)
            if medium_max is not None:
                self.medium_max = int(medium_max)
            if high_max is not None:
                self.high_max = int(high_max)
            self._ensure_ordering()

    def get_thresholds(self) -> dict[str, int]:
        with self._lock:
            return {
                "low_max": self.low_max,
                "medium_max": self.medium_max,
                "high_max": self.high_max,
            }

    def empty_snapshot(self) -> dict[str, Any]:
        return {
            "vehicle_count": 0,
            "occupancy_percentage": 0.0,
            "density_percentage": 0.0,
            "density_level": "LOW",
            "congestion_warning": False,
            "warning_message": None,
            "has_camera_data": False,
            "is_live": False,
            "scope_note": "Monitored camera field of view only — not entire city.",
            "thresholds": {
                "low_max": self.low_max,
                "medium_max": self.medium_max,
                "high_max": self.high_max,
            },
            "last_update_at": None,
        }

    def evaluate(
        self,
        vehicle_count: int,
        occupancy_percentage: float = 0.0,
        is_live: bool = False,
        camera_active: bool = True,
    ) -> dict[str, Any]:
        """Classify density using actual observed vehicle count & optional frame occupancy."""
        count = max(0, int(vehicle_count))
        occ = round(min(100.0, max(0.0, float(occupancy_percentage))), 2)

        with self._lock:
            low_max = self.low_max
            medium_max = self.medium_max
            high_max = self.high_max

            # Combine normalized vehicle count (75%) and bounding-box occupancy (25%)
            count_ratio = min(1.0, count / max(1, high_max + 4))
            occ_ratio = min(1.0, occ / 65.0) if occ > 0 else count_ratio
            density_pct = round(min(100.0, (count_ratio * 75.0) + (occ_ratio * 25.0)), 1)

            if count <= low_max and occ < 20.0:
                level = "LOW"
                warning = False
                warning_msg = None
            elif count <= medium_max and occ < 38.0:
                level = "MEDIUM"
                warning = False
                warning_msg = None
            elif count <= high_max and occ < 55.0:
                level = "HIGH"
                warning = True
                warning_msg = "Elevated congestion detected inside the monitored camera area."
            else:
                level = "VERY HIGH"
                warning = True
                warning_msg = "Heavy congestion inside the monitored camera area — adaptive green extension recommended."

            snapshot = {
                "vehicle_count": count,
                "occupancy_percentage": occ,
                "density_percentage": density_pct,
                "density_level": level,
                "congestion_warning": warning,
                "warning_message": warning_msg,
                "has_camera_data": camera_active,
                "is_live": is_live,
                "scope_note": "Monitored camera field of view only — not entire city.",
                "thresholds": {
                    "low_max": low_max,
                    "medium_max": medium_max,
                    "high_max": high_max,
                },
                "last_update_at": datetime.now(timezone.utc).isoformat(),
            }
            self._latest = snapshot
            return dict(snapshot)

    def get_latest(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._latest)
