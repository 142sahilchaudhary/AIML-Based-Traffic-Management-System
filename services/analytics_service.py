"""Analytics & CSV export service backed strictly by real MongoDB documents.

Always separates LIVE camera observations from RECORDED_VIDEO demo results.
Never injects synthetic or random chart data.
"""

from __future__ import annotations

import csv
import io
import logging
from collections import defaultdict
from datetime import datetime
from typing import Any

from pymongo import DESCENDING

from database import get_collection
from database import is_connected as db_is_connected
from database.models import (
    DETECTION_SESSIONS,
    SIGNAL_HISTORY,
    TRAFFIC_DENSITY,
    TRAFFIC_RECORDS,
    VEHICLES,
    iso_or_none,
)

logger = logging.getLogger(__name__)


def _mode_query(mode: str) -> dict[str, Any]:
    m = (mode or "all").strip().lower()
    if m == "live":
        return {"is_live": True}
    if m in {"recorded", "demo", "video"}:
        return {"is_live": False}
    return {}


def get_analytics(mode: str = "all") -> dict[str, Any]:
    """Compute real analytics strictly from stored MongoDB records."""
    empty = {
        "database_connected": False,
        "filter_mode": mode,
        "summary": {
            "total_vehicles": 0,
            "live_vehicles": 0,
            "recorded_vehicles": 0,
            "total_sessions": 0,
            "live_sessions": 0,
            "recorded_sessions": 0,
        },
        "category_breakdown": {"car": 0, "motorcycle": 0, "bus": 0, "truck": 0},
        "live_vs_recorded": {"live": 0, "recorded": 0},
        "hourly_traffic": [],
        "daily_traffic": [],
        "density_trend": [],
        "signal_performance": [],
        "note": "No database connection. Connect MongoDB to view persisted analytics.",
    }
    if not db_is_connected():
        return empty

    try:
        vehicles_col = get_collection(VEHICLES)
        sessions_col = get_collection(DETECTION_SESSIONS)
        density_col = get_collection(TRAFFIC_DENSITY)
        sig_col = get_collection(SIGNAL_HISTORY)

        live_vehicles_total = vehicles_col.count_documents({"is_live": True})
        rec_vehicles_total = vehicles_col.count_documents({"is_live": False})
        total_vehicles = live_vehicles_total + rec_vehicles_total

        live_sessions_total = sessions_col.count_documents({"is_live": True})
        rec_sessions_total = sessions_col.count_documents({"is_live": False})
        total_sessions = live_sessions_total + rec_sessions_total

        categories = {"car": 0, "motorcycle": 0, "bus": 0, "truck": 0}
        hourly: dict[str, dict[str, int]] = defaultdict(lambda: {"live": 0, "recorded": 0, "total": 0})
        daily: dict[str, dict[str, int]] = defaultdict(lambda: {"live": 0, "recorded": 0, "total": 0})

        for v in vehicles_col.find(_mode_query(mode)):
            cat = str(v.get("category", "")).lower()
            if cat in categories:
                categories[cat] += 1
            ts = v.get("detected_at")
            if isinstance(ts, datetime):
                hk = ts.strftime("%Y-%m-%d %H:00")
                dk = ts.strftime("%Y-%m-%d")
                bucket = "live" if v.get("is_live") else "recorded"
                hourly[hk][bucket] += 1
                hourly[hk]["total"] += 1
                daily[dk][bucket] += 1
                daily[dk]["total"] += 1

        density_rows = list(
            density_col.find(_mode_query(mode)).sort("measured_at", DESCENDING).limit(40)
        )
        density_trend = [
            {
                "timestamp": iso_or_none(r.get("measured_at")),
                "vehicle_count": r.get("vehicle_count", 0),
                "density_percentage": r.get("density_percentage", 0.0),
                "density_level": r.get("density_level", "LOW"),
                "is_live": bool(r.get("is_live", False)),
            }
            for r in reversed(density_rows)
        ]

        sig_agg: dict[str, dict[str, Any]] = defaultdict(lambda: {"count": 0, "total_green": 0})
        for sr in sig_col.find({"new_state": "GREEN"}):
            d = str(sr.get("direction", ""))
            sig_agg[d]["count"] += 1
            sig_agg[d]["total_green"] += int(sr.get("green_duration_seconds", 0))

        signal_perf = [
            {
                "direction": d,
                "green_cycles": sig_agg[d]["count"],
                "avg_green_seconds": round(sig_agg[d]["total_green"] / sig_agg[d]["count"], 1)
                if sig_agg[d]["count"] > 0
                else 0.0,
            }
            for d in ("North", "East", "South", "West")
        ]

        return {
            "database_connected": True,
            "filter_mode": mode,
            "summary": {
                "total_vehicles": total_vehicles,
                "live_vehicles": live_vehicles_total,
                "recorded_vehicles": rec_vehicles_total,
                "total_sessions": total_sessions,
                "live_sessions": live_sessions_total,
                "recorded_sessions": rec_sessions_total,
            },
            "category_breakdown": categories,
            "live_vs_recorded": {"live": live_vehicles_total, "recorded": rec_vehicles_total},
            "hourly_traffic": [{"hour": k, **v} for k, v in sorted(hourly.items())[-24:]],
            "daily_traffic": [{"date": k, **v} for k, v in sorted(daily.items())[-30:]],
            "density_trend": density_trend,
            "signal_performance": signal_perf,
            "note": "Calculated strictly from stored MongoDB records; live and recorded video results are separated.",
        }
    except Exception as exc:
        logger.warning("Analytics query failed: %s", exc)
        empty["note"] = f"Analytics query error: {exc}"
        return empty


def export_csv(report_type: str = "vehicles", mode: str = "all") -> tuple[str, str]:
    """Generate CSV export text and filename from actual MongoDB documents."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    rtype = (report_type or "vehicles").strip().lower()

    if not db_is_connected():
        writer.writerow(["status", "message"])
        writer.writerow(["error", "Database not connected"])
        return buf.getvalue(), f"traffic_{rtype}_unavailable.csv"

    query = _mode_query(mode)

    if rtype == "sessions":
        writer.writerow([
            "session_code", "detection_mode", "is_live", "source_label", "location",
            "model_name", "device_used", "confidence_threshold", "status",
            "total_crossings", "cars", "motorcycles", "buses", "trucks",
            "avg_fps", "frames_processed", "started_at", "ended_at",
        ])
        rows = get_collection(DETECTION_SESSIONS).find(query).sort("started_at", DESCENDING)
        for r in rows:
            writer.writerow([
                r.get("session_code", ""), r.get("detection_mode", ""), r.get("is_live", False),
                r.get("source_label", ""), r.get("location", ""),
                r.get("model_name", ""), r.get("device_used", ""), r.get("confidence_threshold", 0.35),
                r.get("status", ""), r.get("total_crossings", 0), r.get("cars_count", 0),
                r.get("motorcycles_count", 0), r.get("buses_count", 0), r.get("trucks_count", 0),
                r.get("avg_fps", 0.0), r.get("frames_processed", 0),
                iso_or_none(r.get("started_at")) or "",
                iso_or_none(r.get("ended_at")) or "",
            ])
        return buf.getvalue(), f"vadodara_traffic_sessions_{mode}.csv"

    if rtype == "density":
        writer.writerow([
            "id", "detection_mode", "is_live", "camera_source", "vehicle_count",
            "occupancy_percentage", "density_percentage", "density_level",
            "congestion_warning", "measured_at",
        ])
        rows = get_collection(TRAFFIC_DENSITY).find(query).sort("measured_at", DESCENDING)
        for r in rows:
            writer.writerow([
                str(r["_id"]), r.get("detection_mode", ""), r.get("is_live", False),
                r.get("camera_source", ""), r.get("vehicle_count", 0),
                r.get("occupancy_percentage", 0.0), r.get("density_percentage", 0.0),
                r.get("density_level", "LOW"), r.get("congestion_warning", False),
                iso_or_none(r.get("measured_at")) or "",
            ])
        return buf.getvalue(), f"vadodara_traffic_density_{mode}.csv"

    if rtype == "records":
        writer.writerow([
            "id", "detection_mode", "is_live", "camera_source", "location",
            "active_vehicles", "total_crossings", "cars", "motorcycles",
            "buses", "trucks", "fps", "density_level", "density_percentage", "recorded_at",
        ])
        rows = get_collection(TRAFFIC_RECORDS).find(query).sort("recorded_at", DESCENDING)
        for r in rows:
            writer.writerow([
                str(r["_id"]), r.get("detection_mode", ""), r.get("is_live", False),
                r.get("camera_source", ""), r.get("location", ""),
                r.get("active_vehicles", 0), r.get("total_crossings", 0), r.get("cars", 0),
                r.get("motorcycles", 0), r.get("buses", 0), r.get("trucks", 0),
                r.get("fps", 0.0), r.get("density_level", "LOW"), r.get("density_percentage", 0.0),
                iso_or_none(r.get("recorded_at")) or "",
            ])
        return buf.getvalue(), f"vadodara_traffic_records_{mode}.csv"

    # Default: vehicles
    writer.writerow([
        "id", "session_id", "tracking_id", "category", "coco_class_id",
        "confidence", "camera_source", "detection_mode", "is_live",
        "crossed_line", "crossing_direction", "detected_at",
    ])
    rows = get_collection(VEHICLES).find(query).sort("detected_at", DESCENDING)
    for r in rows:
        writer.writerow([
            str(r["_id"]), str(r.get("session_id") or ""), r.get("tracking_id", ""),
            r.get("category", ""), r.get("coco_class_id", ""),
            r.get("confidence", 0.0), r.get("camera_source", ""), r.get("detection_mode", ""),
            r.get("is_live", False), r.get("crossed_line", True),
            r.get("crossing_direction") or "",
            iso_or_none(r.get("detected_at")) or "",
        ])
    return buf.getvalue(), f"vadodara_vehicles_{mode}.csv"
