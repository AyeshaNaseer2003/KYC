"""ID-card localisation.

Two interchangeable implementations of :class:`CardDetector`:

* :class:`YoloCardDetector` - an Ultralytics YOLO model fine-tuned on ID cards
  (see ``scripts/train_yolo.py``). Supports both axis-aligned (detect) and
  oriented-bounding-box (OBB) models.
* :class:`ContourCardDetector` - a classic OpenCV pipeline (edges, contours,
  quadrilateral fit, perspective warp). Needs no model and works well for a
  card photographed on a contrasting background.

The YOLO detector falls back to the contour detector when it finds nothing, and
both fall back to the full frame (``found=False``) so the pipeline never stops.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import cv2
import numpy as np

from app.vision.image_io import resize_to_width

logger = logging.getLogger(__name__)

ID1_ASPECT = 85.60 / 53.98  # ISO/IEC 7810 ID-1 card ratio (~1.586)
CARD_WIDTH = 1000
CARD_HEIGHT = round(CARD_WIDTH / ID1_ASPECT)


@dataclass
class CardDetection:
    image: np.ndarray  # rectified card (or the full frame when not found)
    found: bool
    confidence: float
    method: str
    quad: np.ndarray | None = None  # 4x2 corner points in the source image


class CardDetector(Protocol):
    name: str

    @property
    def available(self) -> bool: ...

    def detect(self, image: np.ndarray) -> CardDetection: ...


# ---------------------------------------------------------------------------
# Geometry helpers
# ---------------------------------------------------------------------------
def order_corners(pts: np.ndarray) -> np.ndarray:
    """Order 4 points as top-left, top-right, bottom-right, bottom-left."""
    pts = np.asarray(pts, dtype=np.float32).reshape(4, 2)
    s = pts.sum(axis=1)
    d = np.diff(pts, axis=1).ravel()
    return np.array(
        [pts[np.argmin(s)], pts[np.argmin(d)], pts[np.argmax(s)], pts[np.argmax(d)]],
        dtype=np.float32,
    )


def warp_card(image: np.ndarray, quad: np.ndarray) -> np.ndarray:
    """Perspective-rectify a card to a landscape ``CARD_WIDTH`` x ``CARD_HEIGHT`` image."""
    tl, tr, br, bl = order_corners(quad)
    width = max(np.linalg.norm(tr - tl), np.linalg.norm(br - bl))
    height = max(np.linalg.norm(bl - tl), np.linalg.norm(br - tr))
    src = np.array([tl, tr, br, bl], dtype=np.float32)
    if height > width:  # portrait capture: rotate so the card is landscape
        src = np.array([bl, tl, tr, br], dtype=np.float32)
    dst = np.array(
        [[0, 0], [CARD_WIDTH - 1, 0], [CARD_WIDTH - 1, CARD_HEIGHT - 1], [0, CARD_HEIGHT - 1]],
        dtype=np.float32,
    )
    matrix = cv2.getPerspectiveTransform(src, dst)
    return cv2.warpPerspective(image, matrix, (CARD_WIDTH, CARD_HEIGHT), flags=cv2.INTER_CUBIC)


def quad_aspect(quad: np.ndarray) -> float:
    tl, tr, br, bl = order_corners(quad)
    width = (np.linalg.norm(tr - tl) + np.linalg.norm(br - bl)) / 2
    height = (np.linalg.norm(bl - tl) + np.linalg.norm(br - tr)) / 2
    if min(width, height) == 0:
        return 0.0
    return float(max(width, height) / min(width, height))


def full_frame(image: np.ndarray, method: str) -> CardDetection:
    return CardDetection(image=resize_to_width(image, CARD_WIDTH), found=False, confidence=0.0, method=method)


# ---------------------------------------------------------------------------
# Contour (classic CV) detector
# ---------------------------------------------------------------------------
class ContourCardDetector:
    name = "opencv-contour"
    min_area_ratio = 0.12
    max_area_ratio = 0.92  # a "card" filling the whole frame is almost always noise
    aspect_range = (1.25, 2.0)

    @property
    def available(self) -> bool:
        return True

    def detect(self, image: np.ndarray) -> CardDetection:
        h, w = image.shape[:2]
        scale = 800.0 / max(h, w)
        small = cv2.resize(image, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
        gray = cv2.GaussianBlur(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY), (5, 5), 0)
        image_area = small.shape[0] * small.shape[1]

        best: tuple[float, np.ndarray] | None = None
        for low, high in ((30, 120), (50, 150), (75, 200)):
            edges = cv2.Canny(gray, low, high)
            edges = cv2.dilate(edges, np.ones((3, 3), np.uint8), iterations=2)
            contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            for contour in sorted(contours, key=cv2.contourArea, reverse=True)[:5]:
                area = cv2.contourArea(contour)
                if area < self.min_area_ratio * image_area:
                    break
                if area > self.max_area_ratio * image_area:
                    continue
                peri = cv2.arcLength(contour, True)
                approx = cv2.approxPolyDP(contour, 0.02 * peri, True)
                if len(approx) == 4 and cv2.isContourConvex(approx):
                    quad = approx.reshape(4, 2).astype(np.float32)
                else:  # tolerate rounded corners: use the min-area rectangle
                    quad = cv2.boxPoints(cv2.minAreaRect(contour)).astype(np.float32)
                    if area / max(cv2.contourArea(quad), 1.0) < 0.85:
                        continue
                aspect = quad_aspect(quad)
                if not (self.aspect_range[0] <= aspect <= self.aspect_range[1]):
                    continue
                aspect_fit = 1.0 - min(abs(aspect - ID1_ASPECT) / ID1_ASPECT, 1.0)
                coverage = min(area / image_area / 0.5, 1.0)
                confidence = round(0.55 + 0.30 * aspect_fit + 0.15 * coverage, 3)
                if best is None or confidence > best[0]:
                    best = (confidence, quad / scale)
            if best is not None:
                break

        if best is None:
            return full_frame(image, self.name)
        confidence, quad = best
        return CardDetection(
            image=warp_card(image, quad), found=True, confidence=confidence, method=self.name, quad=quad
        )


# ---------------------------------------------------------------------------
# YOLO detector
# ---------------------------------------------------------------------------
class YoloCardDetector:
    name = "yolo"

    def __init__(self, weights: Path, fallback: CardDetector | None = None, conf: float = 0.35):
        self.weights = weights
        self.fallback = fallback
        self.conf = conf
        self._model = None
        self._lock = threading.Lock()
        self._error: str | None = None

    @property
    def available(self) -> bool:
        if not self.weights.exists():
            return False
        try:
            import ultralytics  # noqa: F401
        except ImportError:
            return False
        return True

    def _load(self):
        if self._model is None:
            from ultralytics import YOLO

            self._model = YOLO(str(self.weights))
            logger.info("Loaded YOLO card detector from %s", self.weights)
        return self._model

    def detect(self, image: np.ndarray) -> CardDetection:
        try:
            with self._lock:
                result = self._load().predict(image, conf=self.conf, verbose=False)[0]
        except Exception as exc:  # pragma: no cover - depends on optional runtime
            logger.exception("YOLO inference failed: %s", exc)
            result = None

        if result is not None:
            obb = getattr(result, "obb", None)
            if obb is not None and len(obb) > 0:
                idx = int(obb.conf.argmax())
                quad = obb.xyxyxyxy[idx].cpu().numpy().reshape(4, 2)
                return CardDetection(
                    image=warp_card(image, quad),
                    found=True,
                    confidence=float(obb.conf[idx]),
                    method=self.name,
                    quad=quad,
                )
            boxes = getattr(result, "boxes", None)
            if boxes is not None and len(boxes) > 0:
                idx = int(boxes.conf.argmax())
                x0, y0, x1, y1 = boxes.xyxy[idx].cpu().numpy().tolist()
                quad = np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1]], dtype=np.float32)
                # Refine the axis-aligned box with the contour detector when possible.
                crop = image[int(y0) : int(y1), int(x0) : int(x1)]
                if self.fallback is not None and crop.size:
                    refined = self.fallback.detect(crop)
                    if refined.found:
                        refined.method = f"{self.name}+{refined.method}"
                        refined.confidence = max(refined.confidence, float(boxes.conf[idx]))
                        return refined
                return CardDetection(
                    image=warp_card(image, quad),
                    found=True,
                    confidence=float(boxes.conf[idx]),
                    method=self.name,
                    quad=quad,
                )

        if self.fallback is not None:
            return self.fallback.detect(image)
        return full_frame(image, self.name)
