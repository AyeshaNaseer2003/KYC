"""Passive liveness (face anti-spoofing) on a single selfie.

:class:`MiniFasLivenessDetector` runs a MiniFASNetV2-SE classifier (ONNX,
INT8-quantised, ~0.6 MB) from facenox/face-antispoof-onnx (Apache-2.0),
trained on CelebA-Spoof. It looks at the texture around the face and tells a
live capture from a *recapture*: a printed photo or a phone/monitor screen held
up to the camera. It adds no step for the user.

Preprocessing mirrors the reference implementation exactly:

1. square crop around the detected face, 1.5x the larger side, centred,
   edges padded by reflection;
2. letterbox-resize to 128x128 (aspect kept, reflect padding);
3. RGB, scaled to 0..1, CHW.

The model returns two logits ``[real, spoof]``; ``P(live) = sigmoid(real - spoof)``.

Known limits (docs/MODELS.md): it does not detect a genuine digital photo
uploaded instead of a camera capture, 3D masks, or deepfake injection, and very
dark or blurred selfies score lower.
"""

from __future__ import annotations

import logging
import math
import threading
from pathlib import Path
from typing import Protocol

import cv2
import numpy as np

from app.vision.face import DetectedFace

logger = logging.getLogger(__name__)

INPUT_SIZE = 128
CROP_EXPANSION = 1.5
# Below this face size the texture cues the model relies on are lost.
MIN_FACE_PX = 64


class LivenessDetector(Protocol):
    name: str

    @property
    def available(self) -> bool: ...

    def live_probability(self, image: np.ndarray, face: DetectedFace) -> float: ...


def square_crop(image: np.ndarray, bbox: tuple[float, float, float, float], expansion: float) -> np.ndarray:
    """Square crop of ``expansion`` x the face's larger side, reflect-padded at the edges."""
    height, width = image.shape[:2]
    x, y, w, h = bbox
    side = max(w, h)
    size = max(1, int(side * expansion))
    x0 = int(x + w / 2 - side * expansion / 2)
    y0 = int(y + h / 2 - side * expansion / 2)
    patch = image[max(0, y0) : min(height, y0 + size), max(0, x0) : min(width, x0 + size)]
    if patch.size == 0:
        raise ValueError("Face box lies outside the image")
    top, left = max(0, -y0), max(0, -x0)
    bottom, right = max(0, y0 + size - height), max(0, x0 + size - width)
    if top or bottom or left or right:
        # BORDER_REFLECT_101 needs the pad to be smaller than the patch; fall back
        # to edge replication for faces cut off by more than their own size.
        mode = (
            cv2.BORDER_REFLECT_101
            if max(top, bottom) < patch.shape[0] and max(left, right) < patch.shape[1]
            else cv2.BORDER_REPLICATE
        )
        patch = cv2.copyMakeBorder(patch, top, bottom, left, right, mode)
    return patch


def letterbox(image: np.ndarray, size: int) -> np.ndarray:
    ratio = size / max(image.shape[:2])
    new_h, new_w = (max(1, int(d * ratio)) for d in image.shape[:2])
    interpolation = cv2.INTER_LANCZOS4 if ratio > 1.0 else cv2.INTER_AREA
    resized = cv2.resize(image, (new_w, new_h), interpolation=interpolation)
    dh, dw = size - new_h, size - new_w
    if dh or dw:
        resized = cv2.copyMakeBorder(resized, dh // 2, dh - dh // 2, dw // 2, dw - dw // 2, cv2.BORDER_REFLECT_101)
    return resized


def preprocess(image_bgr: np.ndarray, face: DetectedFace) -> np.ndarray:
    patch = square_crop(image_bgr, face.bbox, CROP_EXPANSION)
    rgb = cv2.cvtColor(letterbox(patch, INPUT_SIZE), cv2.COLOR_BGR2RGB)
    return (rgb.astype(np.float32) / 255.0).transpose(2, 0, 1)[None, ...]


def live_probability_from_logits(real_logit: float, spoof_logit: float) -> float:
    diff = float(real_logit) - float(spoof_logit)
    if diff >= 0:
        return 1.0 / (1.0 + math.exp(-diff))
    exp = math.exp(diff)
    return exp / (1.0 + exp)


class MiniFasLivenessDetector:
    name = "minifasnet-v2se"

    def __init__(self, model_path: Path):
        self.model_path = model_path
        self._session = None
        self._input_name: str | None = None
        self._lock = threading.Lock()

    @property
    def available(self) -> bool:
        if not self.model_path.exists():
            return False
        try:
            import onnxruntime  # noqa: F401
        except ImportError:
            return False
        return True

    def _load(self):
        if self._session is None:
            import onnxruntime as ort

            self._session = ort.InferenceSession(str(self.model_path), providers=["CPUExecutionProvider"])
            self._input_name = self._session.get_inputs()[0].name
            logger.info("Loaded liveness model from %s", self.model_path)
        return self._session

    def live_probability(self, image: np.ndarray, face: DetectedFace) -> float:
        blob = preprocess(image, face)
        with self._lock:
            session = self._load()
            logits = session.run(None, {self._input_name: blob})[0]
        if logits.shape != (1, 2):
            raise ValueError(f"Unexpected liveness model output shape {logits.shape}")
        return live_probability_from_logits(logits[0, 0], logits[0, 1])
