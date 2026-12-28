"""Real YOLOv8n vehicle detection + ByteTrack tracking module.

Detects COCO vehicle classes:
- 2: car
- 3: motorcycle
- 5: bus
- 7: truck

Optimized for Apple Silicon MacBook Air M1:
- CPU inference by default.
- Optional MPS acceleration with automatic compatibility check & CPU fallback.
- Single model instance reused across all frames.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from ai.tracker import CATEGORY_KEYS, CrossingEvent, LineCrossingCounter
from config import Config

logger = logging.getLogger(__name__)

# Strict COCO vehicle mapping required by specification
VEHICLE_CLASSES: dict[int, str] = {
    2: "car",
    3: "motorcycle",
    5: "bus",
    7: "truck",
}
VEHICLE_CLASS_IDS: list[int] = list(VEHICLE_CLASSES.keys())

# BGR colors for crisp dark-dashboard overlays
CLASS_COLORS: dict[str, tuple[int, int, int]] = {
    "car": (255, 212, 56),         # Cyan-blue
    "motorcycle": (88, 214, 141),  # Emerald green
    "bus": (0, 179, 255),          # Amber-gold
    "truck": (118, 92, 255),       # Coral-red
}


@dataclass
class FrameAnalysis:
    annotated_frame: np.ndarray
    detections: list[dict[str, Any]]
    active_count: int
    active_by_category: dict[str, int]
    occupancy_percentage: float
    new_crossings: list[CrossingEvent]
    total_crossings: int
    crossings_by_category: dict[str, int]
    unique_seen: int
    inference_ms: float
    used_tracking: bool = True
    error: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


class YOLOv8nVehicleDetector:
    """Thread-safe wrapper around Ultralytics YOLOv8n with ByteTrack."""

    def __init__(
        self,
        model_path: str | Path | None = None,
        device: str | None = None,
        confidence: float | None = None,
        image_size: int | None = None,
        line_orientation: str | None = None,
        line_position: float | None = None,
    ) -> None:
        self.model_path = Path(model_path) if model_path else Config.resolve_model_path()
        self.requested_device = (device or Config.YOLO_DEVICE or "cpu").strip().lower()
        self.active_device = "cpu"
        self.confidence = float(confidence if confidence is not None else Config.YOLO_CONFIDENCE)
        self.image_size = int(image_size if image_size is not None else Config.YOLO_IMAGE_SIZE)

        self.model: Any = None
        self.is_loaded = False
        self.load_error: str | None = None
        self._lock = threading.Lock()
        self._last_detections: list[dict[str, Any]] = []
        self._last_active_by_cat: dict[str, int] = {k: 0 for k in CATEGORY_KEYS}
        self._last_occupancy: float = 0.0
        self._fallback_track_seq = 0

        self.counter = LineCrossingCounter(
            orientation=line_orientation or Config.LINE_ORIENTATION,
            position=line_position if line_position is not None else Config.LINE_POSITION,
        )

    def _select_device(self) -> str:
        """Select CPU by default; verify MPS safely if explicitly requested."""
        if self.requested_device != "mps":
            return "cpu"
        try:
            import torch

            if hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
                return "mps"
            logger.warning("MPS requested but not available on this host; falling back to CPU.")
            return "cpu"
        except Exception as exc:
            logger.warning("MPS probe failed (%s); falling back to CPU.", exc)
            return "cpu"

    def load(self) -> tuple[bool, str | None]:
        """Load the YOLOv8n model once into memory."""
        with self._lock:
            if self.is_loaded and self.model is not None:
                return True, None

            # Ensure Ultralytics config dir is writable in restricted environments
            os.environ.setdefault("YOLO_CONFIG_DIR", str((Config.BASE_DIR / "tmp" / "ultralytics").resolve()))

            if not self.model_path.exists():
                self.is_loaded = False
                self.load_error = (
                    f"AI MODEL NOT READY: weights file not found at '{self.model_path}'. "
                    "Download yolov8n.pt into ai/models/yolov8n.pt."
                )
                return False, self.load_error

            try:
                from ultralytics import YOLO

                self.active_device = self._select_device()
                model = YOLO(str(self.model_path))
                # Warm up gracefully on MPS; fall back to CPU on any incompatibility
                if self.active_device == "mps":
                    try:
                        dummy = np.zeros((320, 320, 3), dtype=np.uint8)
                        model.predict(dummy, imgsz=320, device="mps", verbose=False)
                    except Exception as mps_err:
                        logger.warning("MPS warmup failed (%s); switching to CPU.", mps_err)
                        self.active_device = "cpu"

                self.model = model
                self.is_loaded = True
                self.load_error = None
                logger.info(
                    "Loaded YOLOv8n model from %s on device=%s (imgsz=%d, conf=%.2f)",
                    self.model_path,
                    self.active_device,
                    self.image_size,
                    self.confidence,
                )
                return True, None
            except Exception as exc:
                self.model = None
                self.is_loaded = False
                self.load_error = f"AI MODEL NOT READY: {exc}"
                logger.exception("Failed to load YOLOv8n model.")
                return False, self.load_error

    def reset_tracking(self) -> None:
        """Reset line-crossing counts and internal tracker state for a new session."""
        with self._lock:
            self.counter.reset()
            self._last_detections = []
            self._last_active_by_cat = {k: 0 for k in CATEGORY_KEYS}
            self._last_occupancy = 0.0
            self._fallback_track_seq = 0
            # Reset Ultralytics predictor tracker state if present
            if self.model is not None:
                predictor = getattr(self.model, "predictor", None)
                if predictor is not None and hasattr(predictor, "trackers"):
                    try:
                        for tracker in predictor.trackers:
                            if hasattr(tracker, "reset"):
                                tracker.reset()
                    except Exception:
                        pass

    def update_settings(
        self,
        confidence: float | None = None,
        image_size: int | None = None,
        line_orientation: str | None = None,
        line_position: float | None = None,
    ) -> None:
        with self._lock:
            if confidence is not None:
                self.confidence = min(0.95, max(0.05, float(confidence)))
            if image_size is not None:
                self.image_size = min(1280, max(160, int(image_size)))
            if line_orientation is not None or line_position is not None:
                self.counter.configure(orientation=line_orientation, position=line_position)

    def get_status(self) -> dict[str, Any]:
        return {
            "loaded": self.is_loaded,
            "status_label": "AI MODEL READY" if self.is_loaded else "AI MODEL NOT READY",
            "model_name": self.model_path.name,
            "model_path": str(self.model_path),
            "weights_exist": self.model_path.exists(),
            "requested_device": self.requested_device,
            "active_device": self.active_device,
            "confidence": round(self.confidence, 2),
            "image_size": self.image_size,
            "classes": VEHICLE_CLASSES,
            "tracker": "ByteTrack",
            "error": self.load_error,
            "line": {
                "orientation": self.counter.orientation,
                "position": round(self.counter.position, 3),
            },
        }

    def process_frame(self, frame: np.ndarray, run_inference: bool = True, status_banner: str = "") -> FrameAnalysis:
        """Run YOLOv8n + ByteTrack on a frame (or redraw last boxes on skipped frames)."""
        h, w = frame.shape[:2]

        if not self.is_loaded or self.model is None:
            annotated = frame.copy()
            self._draw_virtual_line(annotated, w, h)
            cv2.putText(
                annotated,
                "AI MODEL NOT READY",
                (16, 36),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.8,
                (0, 80, 255),
                2,
                cv2.LINE_AA,
            )
            return FrameAnalysis(
                annotated_frame=annotated,
                detections=[],
                active_count=0,
                active_by_category={k: 0 for k in CATEGORY_KEYS},
                occupancy_percentage=0.0,
                new_crossings=[],
                total_crossings=self.counter.total_crossings,
                crossings_by_category=dict(self.counter.counts_by_category),
                unique_seen=self.counter.total_unique_seen,
                inference_ms=0.0,
                used_tracking=False,
                error=self.load_error or "AI MODEL NOT READY",
            )

        if not run_inference:
            annotated = frame.copy()
            self._draw_overlay(annotated, self._last_detections, w, h, status_banner)
            return FrameAnalysis(
                annotated_frame=annotated,
                detections=list(self._last_detections),
                active_count=len(self._last_detections),
                active_by_category=dict(self._last_active_by_cat),
                occupancy_percentage=self._last_occupancy,
                new_crossings=[],
                total_crossings=self.counter.total_crossings,
                crossings_by_category=dict(self.counter.counts_by_category),
                unique_seen=self.counter.total_unique_seen,
                inference_ms=0.0,
                used_tracking=True,
            )

        t0 = time.perf_counter()
        used_tracking = True
        detections: list[dict[str, Any]] = []
        active_by_cat: dict[str, int] = {k: 0 for k in CATEGORY_KEYS}
        box_area_total = 0.0
        error: str | None = None

        with self._lock:
            try:
                results = self.model.track(
                    source=frame,
                    persist=True,
                    tracker="bytetrack.yaml",
                    classes=VEHICLE_CLASS_IDS,
                    conf=self.confidence,
                    imgsz=self.image_size,
                    device=self.active_device,
                    verbose=False,
                )
            except Exception as track_err:
                logger.warning("ByteTrack call failed (%s); falling back to plain predict.", track_err)
                used_tracking = False
                try:
                    results = self.model.predict(
                        source=frame,
                        classes=VEHICLE_CLASS_IDS,
                        conf=self.confidence,
                        imgsz=self.image_size,
                        device=self.active_device,
                        verbose=False,
                    )
                except Exception as pred_err:
                    error = str(pred_err)
                    results = []

            if results:
                boxes = results[0].boxes
                if boxes is not None and len(boxes) > 0:
                    xyxy_arr = boxes.xyxy.cpu().numpy()
                    cls_arr = boxes.cls.cpu().numpy().astype(int)
                    conf_arr = boxes.conf.cpu().numpy()
                    id_arr = boxes.id.cpu().numpy().astype(int) if boxes.id is not None else None

                    for idx in range(len(xyxy_arr)):
                        cls_id = int(cls_arr[idx])
                        if cls_id not in VEHICLE_CLASSES:
                            continue
                        category = VEHICLE_CLASSES[cls_id]
                        x1, y1, x2, y2 = [int(v) for v in xyxy_arr[idx]]
                        x1, y1 = max(0, x1), max(0, y1)
                        x2, y2 = min(w - 1, x2), min(h - 1, y2)
                        conf = float(conf_arr[idx])

                        # If tracking IDs are absent, keep None so LineCrossingCounter won't invent fake IDs
                        tid = int(id_arr[idx]) if id_arr is not None else None

                        area = max(0, x2 - x1) * max(0, y2 - y1)
                        box_area_total += area
                        active_by_cat[category] += 1

                        detections.append(
                            {
                                "tracking_id": tid,
                                "category": category,
                                "coco_class_id": cls_id,
                                "confidence": round(conf, 3),
                                "bbox": (x1, y1, x2, y2),
                            }
                        )

            new_crossings = self.counter.update(detections, w, h)
            frame_area = max(1, w * h)
            occupancy_pct = round(min(100.0, (box_area_total / frame_area) * 100.0), 2)

            self._last_detections = detections
            self._last_active_by_cat = active_by_cat
            self._last_occupancy = occupancy_pct

        inference_ms = (time.perf_counter() - t0) * 1000.0
        annotated = frame.copy()
        self._draw_overlay(annotated, detections, w, h, status_banner)

        return FrameAnalysis(
            annotated_frame=annotated,
            detections=detections,
            active_count=len(detections),
            active_by_category=active_by_cat,
            occupancy_percentage=occupancy_pct,
            new_crossings=new_crossings,
            total_crossings=self.counter.total_crossings,
            crossings_by_category=dict(self.counter.counts_by_category),
            unique_seen=self.counter.total_unique_seen,
            inference_ms=round(inference_ms, 2),
            used_tracking=used_tracking,
            error=error,
        )

    def _draw_virtual_line(self, frame: np.ndarray, width: int, height: int) -> None:
        p1, p2 = self.counter.line_endpoints(width, height)
        cv2.line(frame, p1, p2, (255, 224, 34), 2, cv2.LINE_AA)
        label_pos = (p1[0] + 10, max(24, p1[1] - 8)) if self.counter.orientation == "horizontal" else (p1[0] + 8, 28)
        cv2.putText(
            frame,
            f"COUNTING LINE  |  Crossings: {self.counter.total_crossings}",
            label_pos,
            cv2.FONT_HERSHEY_SIMPLEX,
            0.52,
            (255, 224, 34),
            2,
            cv2.LINE_AA,
        )

    def _draw_overlay(
        self,
        frame: np.ndarray,
        detections: list[dict[str, Any]],
        width: int,
        height: int,
        status_banner: str = "",
    ) -> None:
        self._draw_virtual_line(frame, width, height)

        for det in detections:
            x1, y1, x2, y2 = det["bbox"]
            cat = det["category"]
            conf = det["confidence"]
            tid = det.get("tracking_id")
            color = CLASS_COLORS.get(cat, (255, 212, 56))

            cv2.rectangle(frame, (x1, y1), (x2, y2), color, 2)
            label = f"{cat.upper()} #{tid} {conf:.2f}" if tid is not None else f"{cat.upper()} {conf:.2f}"
            (tw, th), baseline = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.5, 1)
            top = max(th + 6, y1)
            cv2.rectangle(frame, (x1, top - th - 6), (x1 + tw + 8, top + baseline - 2), color, -1)
            cv2.putText(
                frame,
                label,
                (x1 + 4, top - 4),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.5,
                (10, 15, 30),
                1,
                cv2.LINE_AA,
            )

        # Compact status badge bar at top-left
        if status_banner:
            cv2.rectangle(frame, (0, 0), (width, 32), (10, 18, 36), -1)
            color = (64, 215, 255) if "LIVE" in status_banner else (0, 195, 255)
            cv2.putText(
                frame,
                status_banner,
                (12, 22),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.55,
                color,
                2,
                cv2.LINE_AA,
            )
