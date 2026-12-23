"""Builds the AI components from settings, picking the best available backend.

Resolution order when a setting is ``auto``:

* card detector: YOLO weights present + ultralytics installed -> YOLO, else contours
* OCR:           PaddleOCR -> RapidOCR -> none
* face:          YuNet detector (else Haar cascade);
                 ArcFace weights -> ArcFace, else SFace weights -> SFace, else none
* liveness:      MiniFASNet anti-spoofing weights present -> MiniFASNet, else none
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from app.core.config import Settings
from app.schemas.common import ComponentHealth
from app.vision.card_detector import CardDetector, ContourCardDetector, YoloCardDetector
from app.vision.face import (
    ArcFaceEmbedder,
    FaceDetector,
    FaceEmbedder,
    FaceToolkit,
    HaarFaceDetector,
    SFaceEmbedder,
    YuNetFaceDetector,
)
from app.vision.liveness import LivenessDetector, MiniFasLivenessDetector
from app.vision.ocr import NullOcrEngine, OcrEngine, PaddleOcrEngine, RapidOcrEngine

logger = logging.getLogger(__name__)


@dataclass
class VisionComponents:
    card_detector: CardDetector
    ocr: OcrEngine
    faces: FaceToolkit
    liveness: LivenessDetector | None = None

    def health(self) -> dict[str, ComponentHealth]:
        embedder = self.faces.embedder
        return {
            "card_detector": ComponentHealth(name=self.card_detector.name, available=self.card_detector.available),
            "ocr": ComponentHealth(name=self.ocr.name, available=self.ocr.available),
            "face_detector": ComponentHealth(name=self.faces.detector.name, available=self.faces.detector.available),
            "face_recognition": ComponentHealth(
                name=embedder.name if embedder else "none",
                available=bool(embedder and embedder.available),
                detail="" if embedder else "Run scripts/download_models.py to enable face matching",
            ),
            "liveness": ComponentHealth(
                name=self.liveness.name if self.liveness else "none",
                available=bool(self.liveness and self.liveness.available),
                detail="" if self.liveness else "Run scripts/download_models.py to enable the liveness check",
            ),
        }

    def warmup(self) -> None:
        """Load lazily-initialised models now instead of on the first request."""
        import numpy as np

        blank = np.full((480, 640, 3), 255, np.uint8)
        for step in (
            lambda: self.ocr.read(blank),
            lambda: self.card_detector.detect(blank),
            lambda: self.faces.detector.detect(blank),
        ):
            try:
                step()
            except Exception as exc:  # noqa: BLE001
                logger.warning("Warm-up step failed: %s", exc)


def build_card_detector(settings: Settings) -> CardDetector:
    contour = ContourCardDetector()
    if settings.card_detector == "contour":
        return contour
    yolo = YoloCardDetector(settings.model_path(settings.yolo_weights), fallback=contour)
    if yolo.available:
        return yolo
    if settings.card_detector == "yolo":
        logger.warning("YOLO requested but weights/ultralytics missing - using contour detector")
    return contour


def build_ocr(settings: Settings) -> OcrEngine:
    order: list[OcrEngine]
    if settings.ocr_engine == "none":
        return NullOcrEngine()
    if settings.ocr_engine == "paddle":
        order = [PaddleOcrEngine(), RapidOcrEngine()]
    elif settings.ocr_engine == "rapid":
        order = [RapidOcrEngine(), PaddleOcrEngine()]
    else:
        order = [PaddleOcrEngine(), RapidOcrEngine()]
    for engine in order:
        if engine.available:
            return engine
    logger.warning("No OCR engine installed - documents will go to manual review")
    return NullOcrEngine()


def build_face_toolkit(settings: Settings) -> FaceToolkit:
    yunet = YuNetFaceDetector(settings.model_path(settings.yunet_model))
    detector: FaceDetector = yunet if yunet.available else HaarFaceDetector()
    if not yunet.available:
        logger.warning("YuNet model missing - using Haar cascade (no landmarks, head-turn check disabled)")

    embedder: FaceEmbedder | None = None
    if settings.face_engine != "none":
        arcface = ArcFaceEmbedder(settings.model_path(settings.arcface_model))
        sface = SFaceEmbedder(settings.model_path(settings.sface_model))
        candidates = {"arcface": [arcface, sface], "sface": [sface, arcface], "auto": [arcface, sface]}
        for candidate in candidates[settings.face_engine]:
            if candidate.available:
                embedder = candidate
                break
        if embedder is None:
            logger.warning("No face recognition model found in %s", settings.models_dir)
    return FaceToolkit(detector=detector, embedder=embedder)


def build_liveness(settings: Settings) -> LivenessDetector | None:
    if settings.liveness_engine == "none":
        return None
    detector = MiniFasLivenessDetector(settings.model_path(settings.liveness_model))
    if detector.available:
        return detector
    logger.warning("No liveness model found in %s - selfies are not checked for spoofing", settings.models_dir)
    return None


def build_components(settings: Settings) -> VisionComponents:
    components = VisionComponents(
        card_detector=build_card_detector(settings),
        ocr=build_ocr(settings),
        faces=build_face_toolkit(settings),
        liveness=build_liveness(settings),
    )
    for key, info in components.health().items():
        logger.info("component %-16s -> %-16s available=%s", key, info.name, info.available)
    return components
