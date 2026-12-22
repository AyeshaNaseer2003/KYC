"""Unit tests: card detection, image quality, face alignment and matching (FR-02, FR-04, FR-06)."""

from __future__ import annotations

import cv2
import numpy as np
import pytest

from app.agents.face_match_agent import similarity_to_score
from app.vision.card_detector import CARD_HEIGHT, CARD_WIDTH, ContourCardDetector
from app.vision.face import DetectedFace, align_face, cosine_similarity
from app.vision.quality import assess_quality


def synthetic_card_photo(angle: float = 12.0) -> np.ndarray:
    """A light ID-1 shaped card, rotated, on a dark textured table."""
    rng = np.random.default_rng(7)
    scene = rng.integers(20, 60, size=(900, 1200, 3)).astype(np.uint8)
    card = np.full((340, 540, 3), (225, 215, 200), np.uint8)
    cv2.putText(card, "IDENTITY CARD", (30, 60), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (40, 40, 40), 3)
    cv2.rectangle(card, (30, 100), (170, 290), (120, 140, 160), -1)
    center = (600, 450)
    matrix = cv2.getRotationMatrix2D((270, 170), angle, 1.0)
    matrix[:, 2] += np.array(center) - np.array([270, 170])
    warped = cv2.warpAffine(card, matrix, (1200, 900))
    mask = cv2.warpAffine(np.full((340, 540), 255, np.uint8), matrix, (1200, 900))
    scene[mask > 0] = warped[mask > 0]
    return scene


def test_contour_detector_finds_and_rectifies_a_rotated_card():
    detection = ContourCardDetector().detect(synthetic_card_photo())
    assert detection.found
    assert detection.image.shape[:2] == (CARD_HEIGHT, CARD_WIDTH)
    assert detection.confidence > 0.7
    # The rectified card is mostly the light card colour, not the dark table.
    assert detection.image.mean() > 150


def test_contour_detector_falls_back_to_full_frame_without_a_card():
    noise = np.random.default_rng(1).integers(0, 255, size=(480, 640, 3)).astype(np.uint8)
    detection = ContourCardDetector().detect(noise)
    assert not detection.found
    assert detection.image.shape[1] == CARD_WIDTH


def test_quality_flags_blur_darkness_and_grayscale():
    sharp = synthetic_card_photo()
    assert not assess_quality(sharp).is_blurry
    assert assess_quality(cv2.GaussianBlur(sharp, (31, 31), 15)).is_blurry
    assert assess_quality((sharp * 0.1).astype(np.uint8)).is_too_dark
    gray = cv2.cvtColor(cv2.cvtColor(sharp, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)
    assert assess_quality(gray).is_grayscale


# ---------------------------------------------------------------- faces ----
def frontal_face() -> DetectedFace:
    lm = np.array([[100, 100], [140, 100], [120, 120], [105, 140], [135, 140]], dtype=np.float32)
    return DetectedFace(bbox=(80, 70, 80, 100), score=0.9, landmarks=lm)


def test_align_face_produces_arcface_input_size():
    image = np.random.default_rng(0).integers(0, 255, size=(240, 320, 3)).astype(np.uint8)
    assert align_face(image, frontal_face()).shape == (112, 112, 3)
    # Without landmarks (Haar fallback) the face is cropped to the same size.
    assert align_face(image, DetectedFace(bbox=(80, 70, 80, 100), score=0.9)).shape == (112, 112, 3)


def test_cosine_similarity_and_score_mapping():
    a, b = np.array([1.0, 0.0]), np.array([0.0, 1.0])
    assert cosine_similarity(a, a) == pytest.approx(1.0)
    assert cosine_similarity(a, b) == pytest.approx(0.0)
    assert similarity_to_score(0.10, match=0.35, mismatch=0.15) == 0.0
    assert similarity_to_score(0.35, match=0.35, mismatch=0.15) == pytest.approx(0.7)
    assert similarity_to_score(0.60, match=0.35, mismatch=0.15) == 1.0
