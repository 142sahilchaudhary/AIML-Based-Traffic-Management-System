"""Persistent track ID line-crossing counter to prevent duplicate counts."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable


CATEGORY_KEYS = ("car", "motorcycle", "bus", "truck")


@dataclass
class CrossingEvent:
    tracking_id: int
    category: str
    coco_class_id: int
    confidence: float
    direction: str  # IN | OUT | LEFT_TO_RIGHT | RIGHT_TO_LEFT
    bbox: tuple[int, int, int, int]


@dataclass
class TrackState:
    last_cx: float
    last_cy: float
    last_side: int
    frames_seen: int = 1
    counted: bool = False


class LineCrossingCounter:
    """Tracks persistent vehicle IDs across a configurable virtual line.

    Guarantees each `tracking_id` is counted at most once, even when a
    bounding box jitters near the virtual line or disappears briefly.
    """

    def __init__(self, orientation: str = "horizontal", position: float = 0.58) -> None:
        self.orientation = "vertical" if orientation == "vertical" else "horizontal"
        self.position = min(0.9, max(0.1, float(position)))
        self._tracks: dict[int, TrackState] = {}
        self.counted_ids: set[int] = set()
        self.seen_ids: set[int] = set()
        self.counts_by_category: dict[str, int] = {k: 0 for k in CATEGORY_KEYS}
        self.direction_counts: dict[str, int] = {
            "IN": 0,
            "OUT": 0,
            "LEFT_TO_RIGHT": 0,
            "RIGHT_TO_LEFT": 0,
        }

    def configure(self, orientation: str | None = None, position: float | None = None) -> None:
        if orientation is not None:
            self.orientation = "vertical" if orientation.lower() == "vertical" else "horizontal"
        if position is not None:
            self.position = min(0.9, max(0.1, float(position)))
        # Reset last_side relative to new line while keeping counted_ids intact
        self._tracks.clear()

    def reset(self) -> None:
        self._tracks.clear()
        self.counted_ids.clear()
        self.seen_ids.clear()
        self.counts_by_category = {k: 0 for k in CATEGORY_KEYS}
        self.direction_counts = {
            "IN": 0,
            "OUT": 0,
            "LEFT_TO_RIGHT": 0,
            "RIGHT_TO_LEFT": 0,
        }

    def line_endpoints(self, frame_width: int, frame_height: int) -> tuple[tuple[int, int], tuple[int, int]]:
        if self.orientation == "vertical":
            x = int(frame_width * self.position)
            return (x, 0), (x, frame_height)
        y = int(frame_height * self.position)
        return (0, y), (frame_width, y)

    def _side_of_line(self, cx: float, cy: float, frame_width: int, frame_height: int) -> int:
        if self.orientation == "vertical":
            line_x = frame_width * self.position
            return -1 if cx < line_x else (1 if cx > line_x else 0)
        line_y = frame_height * self.position
        return -1 if cy < line_y else (1 if cy > line_y else 0)

    def update(
        self,
        detections: Iterable[dict],
        frame_width: int,
        frame_height: int,
    ) -> list[CrossingEvent]:
        """Update tracker states with current frame detections and return new crossings.

        Each detection dict must contain:
            tracking_id, category, coco_class_id, confidence, bbox (x1, y1, x2, y2)
        """
        new_crossings: list[CrossingEvent] = []

        for det in detections:
            tid = det.get("tracking_id")
            if tid is None or tid < 0:
                continue
            tid = int(tid)
            category = str(det["category"]).lower()
            x1, y1, x2, y2 = det["bbox"]
            cx = (x1 + x2) / 2.0
            cy = (y1 + y2) / 2.0

            self.seen_ids.add(tid)
            side = self._side_of_line(cx, cy, frame_width, frame_height)

            state = self._tracks.get(tid)
            if state is None:
                self._tracks[tid] = TrackState(last_cx=cx, last_cy=cy, last_side=side, frames_seen=1, counted=(tid in self.counted_ids))
                continue

            state.frames_seen += 1
            prev_side = state.last_side

            if (
                not state.counted
                and tid not in self.counted_ids
                and prev_side != 0
                and side != 0
                and prev_side != side
            ):
                if self.orientation == "vertical":
                    direction = "LEFT_TO_RIGHT" if prev_side < side else "RIGHT_TO_LEFT"
                else:
                    direction = "IN" if prev_side < side else "OUT"

                state.counted = True
                self.counted_ids.add(tid)
                if category in self.counts_by_category:
                    self.counts_by_category[category] += 1
                self.direction_counts[direction] = self.direction_counts.get(direction, 0) + 1

                new_crossings.append(
                    CrossingEvent(
                        tracking_id=tid,
                        category=category,
                        coco_class_id=int(det["coco_class_id"]),
                        confidence=float(det["confidence"]),
                        direction=direction,
                        bbox=(int(x1), int(y1), int(x2), int(y2)),
                    )
                )

            state.last_cx = cx
            state.last_cy = cy
            if side != 0:
                state.last_side = side

        return new_crossings

    @property
    def total_crossings(self) -> int:
        return len(self.counted_ids)

    @property
    def total_unique_seen(self) -> int:
        return len(self.seen_ids)

    def snapshot(self) -> dict:
        return {
            "orientation": self.orientation,
            "position": round(self.position, 3),
            "total_crossings": self.total_crossings,
            "unique_seen": self.total_unique_seen,
            "counts": dict(self.counts_by_category),
            "directions": dict(self.direction_counts),
        }
