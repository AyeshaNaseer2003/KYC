"""Face detection, alignment and embedding.

Detection
    :class:`YuNetFaceDetector` (OpenCV DNN, returns 5 landmarks) with a
    :class:`HaarFaceDetector` fallback (bounding boxes only).

Recognition (embedding)
    :class:`ArcFaceEmbedder` - InsightFace ArcFace ResNet-50 (``w600k_r50.onnx``)
    executed with ONNX Runtime on a 112x112 face aligned with the standard
    ArcFace 5-point template.
    :class:`SFaceEmbedder` - OpenCV Zoo SFace, a lighter ArcFace-style model
    (Apache-2.0) used when the ArcFace weights are absent.

Every embedding is L2-normalised, so cosine similarity is a dot product.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import cv2
import numpy as np

from app.vision.image_io import crop

logger = logging.getLogger(__name__)

# Reference landmark positions for a 112x112 ArcFace crop (InsightFace).
ARCFACE_TEMPLATE = np.array(
    [
        [38.2946, 51.6963],  # eye on the image's left
        [73.5318, 51.5014],  # eye on the image's right
        [56.0252, 71.7366],  # nose tip
        [41.5493, 92.3655],  # mouth corner, image left
        [70.7299, 92.2041],  # mouth corner, image right
    ],
    dtype=np.float32,
)


@dataclass
class DetectedFace:
    bbox: tuple[float, float, float, float]  # x, y, w, h
    score: float
    landmarks: np.ndarray | None = None  # (5, 2), ordered like ARCFACE_TEMPLATE

    @property
    def area(self) -> float:
        return self.bbox[2] * self.bbox[3]

    def to_yunet_row(self) -> np.ndarray:
        lm = self.landmarks if self.landmarks is not None else np.zeros((5, 2), np.float32)
        return np.array([*self.bbox, *lm.reshape(-1), self.score], dtype=np.float32)


class FaceDetector(Protocol):
    name: str

    @property
    def available(self) -> bool: ...

    def detect(self, image: np.ndarray) -> list[DetectedFace]: ...


class FaceEmbedder(Protocol):
    name: str
    match_threshold: float  # cosine similarity at/above which two faces match
    mismatch_threshold: float  # below this the faces are confidently different

    @property
    def available(self) -> bool: ...

    def embed(self, image: np.ndarray, face: DetectedFace) -> np.ndarray: ...


def cosine_similarity(a: np.ndarray, b: np.ndarray) -> float:
    a = np.asarray(a, dtype=np.float32).ravel()
    b = np.asarray(b, dtype=np.float32).ravel()
    denom = float(np.linalg.norm(a) * np.linalg.norm(b))
    return 0.0 if denom == 0 else float(np.dot(a, b) / denom)


def l2_normalize(vector: np.ndarray) -> np.ndarray:
    vector = np.asarray(vector, dtype=np.float32).ravel()
    norm = float(np.linalg.norm(vector))
    return vector if norm == 0 else vector / norm


def align_face(image: np.ndarray, face: DetectedFace, size: int = 112) -> np.ndarray:
    """Similarity-transform the face so its landmarks match the ArcFace template."""
    if face.landmarks is None:
        x, y, w, h = face.bbox
        side = max(w, h) * 1.25
        cx, cy = x + w / 2, y + h / 2
        patch = crop(image, cx - side / 2, cy - side / 2, side, side)
        return cv2.resize(patch, (size, size), interpolation=cv2.INTER_LINEAR)
    template = ARCFACE_TEMPLATE * (size / 112.0)
    matrix, _ = cv2.estimateAffinePartial2D(face.landmarks.astype(np.float32), template, method=cv2.LMEDS)
    if matrix is None:
        return align_face(image, DetectedFace(face.bbox, face.score, None), size)
    return cv2.warpAffine(image, matrix, (size, size), borderValue=0.0)


# ---------------------------------------------------------------------------
# Detectors
# ---------------------------------------------------------------------------
class YuNetFaceDetector:
    name = "yunet"

    def __init__(self, model_path: Path, score_threshold: float = 0.6):
        self.model_path = model_path
        self.score_threshold = score_threshold
        self._detector = None
        self._lock = threading.Lock()

    @property
    def available(self) -> bool:
        return self.model_path.exists() and hasattr(cv2, "FaceDetectorYN")

    def _load(self):
        if self._detector is None:
            self._detector = cv2.FaceDetectorYN.create(
                str(self.model_path), "", (320, 320), self.score_threshold, 0.3, 50
            )
            logger.info("Loaded YuNet face detector from %s", self.model_path)
        return self._detector

    def detect(self, image: np.ndarray) -> list[DetectedFace]:
        h, w = image.shape[:2]
        with self._lock:
            detector = self._load()
            detector.setInputSize((w, h))
            _, raw = detector.detect(image)
        faces: list[DetectedFace] = []
        for row in raw if raw is not None else []:
            faces.append(
                DetectedFace(
                    bbox=(float(row[0]), float(row[1]), float(row[2]), float(row[3])),
                    score=float(row[14]),
                    landmarks=np.asarray(row[4:14], dtype=np.float32).reshape(5, 2),
                )
            )
        return sorted(faces, key=lambda f: f.area, reverse=True)


class HaarFaceDetector:
    """Fallback detector bundled with OpenCV. It returns no landmarks, so faces are not aligned."""

    name = "haar-cascade"

    def __init__(self) -> None:
        self._cascade = None
        # OpenCV 5 removed CascadeClassifier from the main package.
        if hasattr(cv2, "CascadeClassifier") and hasattr(cv2, "data"):
            path = Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"
            cascade = cv2.CascadeClassifier(str(path))
            self._cascade = None if cascade.empty() else cascade
        self._lock = threading.Lock()

    @property
    def available(self) -> bool:
        return self._cascade is not None

    def detect(self, image: np.ndarray) -> list[DetectedFace]:
        if self._cascade is None:
            return []
        gray = cv2.equalizeHist(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY))
        min_side = max(24, int(min(gray.shape[:2]) * 0.08))
        with self._lock:
            boxes = self._cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=6, minSize=(min_side, min_side))
        faces = [
            DetectedFace(bbox=(float(x), float(y), float(w), float(h)), score=0.8)
            for (x, y, w, h) in (boxes if len(boxes) else [])
        ]
        return sorted(faces, key=lambda f: f.area, reverse=True)


# ---------------------------------------------------------------------------
# Embedders
# ---------------------------------------------------------------------------
class ArcFaceEmbedder:
    name = "arcface-r50"
    # Calibrated for ID-photo vs. selfie comparisons (lower than selfie-vs-selfie).
    match_threshold = 0.35
    mismatch_threshold = 0.15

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

            self._session = ort.InferenceSession(str(self.model_path), providers=ort.get_available_providers())
            self._input_name = self._session.get_inputs()[0].name
            logger.info("Loaded ArcFace model from %s", self.model_path)
        return self._session

    def embed(self, image: np.ndarray, face: DetectedFace) -> np.ndarray:
        aligned = align_face(image, face, 112)
        rgb = cv2.cvtColor(aligned, cv2.COLOR_BGR2RGB).astype(np.float32)
        blob = ((rgb - 127.5) / 127.5).transpose(2, 0, 1)[None, ...]
        with self._lock:
            session = self._load()
            output = session.run(None, {self._input_name: blob})[0]
        return l2_normalize(output[0])


class SFaceEmbedder:
    name = "sface"
    match_threshold = 0.363  # OpenCV's published cosine threshold
    mismatch_threshold = 0.20

    def __init__(self, model_path: Path):
        self.model_path = model_path
        self._recognizer = None
        self._lock = threading.Lock()

    @property
    def available(self) -> bool:
        return self.model_path.exists() and hasattr(cv2, "FaceRecognizerSF")

    def _load(self):
        if self._recognizer is None:
            self._recognizer = cv2.FaceRecognizerSF.create(str(self.model_path), "")
            logger.info("Loaded SFace model from %s", self.model_path)
        return self._recognizer

    def embed(self, image: np.ndarray, face: DetectedFace) -> np.ndarray:
        with self._lock:
            recognizer = self._load()
            if face.landmarks is not None:
                aligned = recognizer.alignCrop(image, face.to_yunet_row())
            else:
                aligned = align_face(image, face, 112)
            feature = recognizer.feature(aligned)
        return l2_normalize(feature)


@dataclass
class FaceToolkit:
    """Bundle of the face detector and (optional) embedder used by the agents."""

    detector: FaceDetector
    embedder: FaceEmbedder | None

    @property
    def can_match(self) -> bool:
        return self.embedder is not None

    def largest_face(self, image: np.ndarray) -> DetectedFace | None:
        faces = self.detector.detect(image)
        return faces[0] if faces else None
