"""Unit tests: liveness preprocessing, scoring and the Liveness Agent (FR-15)."""

from __future__ import annotations

from datetime import UTC, datetime

import numpy as np
import pytest

from app.agents.decision_policy import decide
from app.agents.fraud_agent import aggregate_risk, liveness_flags
from app.agents.liveness_agent import LivenessAgent
from app.core.config import Settings
from app.schemas.verification import (
    DocumentResult,
    FaceMatchResult,
    FraudResult,
    LivenessResult,
    VerificationStatus,
)
from app.services.components import build_liveness
from app.vision.face import DetectedFace
from app.vision.liveness import (
    INPUT_SIZE,
    MiniFasLivenessDetector,
    letterbox,
    live_probability_from_logits,
    preprocess,
    square_crop,
)
from tests.fakes import FakeLiveness, fake_toolkit, make_image


def face(x=100.0, y=80.0, w=100.0, h=120.0) -> DetectedFace:
    return DetectedFace(bbox=(x, y, w, h), score=0.99)


# ----------------------------------------------------- preprocessing ----
def test_square_crop_is_one_and_a_half_times_the_larger_side():
    image = np.zeros((480, 640, 3), np.uint8)
    assert square_crop(image, face().bbox, 1.5).shape == (180, 180, 3)


def test_square_crop_pads_faces_at_the_image_border():
    image = np.full((200, 200, 3), 50, np.uint8)
    patch = square_crop(image, (-20.0, -10.0, 100.0, 100.0), 1.5)
    assert patch.shape == (150, 150, 3)


def test_letterbox_keeps_aspect_and_size():
    out = letterbox(np.zeros((90, 60, 3), np.uint8), INPUT_SIZE)
    assert out.shape == (INPUT_SIZE, INPUT_SIZE, 3)


def test_preprocess_gives_a_normalised_rgb_chw_blob():
    image = np.zeros((480, 640, 3), np.uint8)
    image[..., 0] = 255  # pure blue in BGR
    blob = preprocess(image, face())
    assert blob.shape == (1, 3, INPUT_SIZE, INPUT_SIZE) and blob.dtype == np.float32
    assert blob[0, 2].mean() == pytest.approx(1.0) and blob[0, 0].mean() == pytest.approx(0.0)  # RGB order


def test_probability_from_logits_is_a_stable_sigmoid():
    assert live_probability_from_logits(2.0, 2.0) == pytest.approx(0.5)
    assert live_probability_from_logits(3.0, 0.0) == pytest.approx(0.9526, abs=1e-4)
    assert live_probability_from_logits(-1000.0, 1000.0) == 0.0
    assert live_probability_from_logits(1000.0, -1000.0) == 1.0


# ------------------------------------------------------------- agent ----
def state(image) -> dict:
    return {"verification_id": "v", "now": datetime.now(UTC), "selfie_image": image, "trace": []}


def agent(detector=None) -> LivenessAgent:
    return LivenessAgent(detector, fake_toolkit(), threshold=0.5)


def test_live_selfie_passes():
    result = agent(FakeLiveness())(state(make_image(7)))["liveness"]
    assert result.available and result.passed is True and result.score == pytest.approx(0.97)


def test_recaptured_selfie_fails():
    result = agent(FakeLiveness())(state(make_image(7, spoof=True)))["liveness"]
    assert result.passed is False and "screen" in result.detail


def test_without_a_model_the_check_is_skipped():
    update = agent(None)(state(make_image(7)))
    assert update["liveness"].available is False and update["liveness"].passed is None
    assert update["trace"][0].status == "ok"


def test_no_face_or_a_tiny_face_is_not_evaluated():
    assert agent(FakeLiveness())(state(make_image(0)))["liveness"].passed is None
    tiny = make_image(7, size=(100, 120))  # the fake face is ~36 x 45 px
    result = agent(FakeLiveness())(state(tiny))["liveness"]
    assert result.passed is None and "smaller than" in result.detail


def test_a_crash_is_contained():
    class Broken(FakeLiveness):
        def live_probability(self, image, face):
            raise RuntimeError("model exploded")

    update = agent(Broken())(state(make_image(7)))
    assert update["liveness"].passed is None and update["trace"][0].status == "error"


# -------------------------------------------------- flags and policy ----
def test_failed_liveness_is_a_high_flag_that_sends_to_review_not_rejection():
    flags = liveness_flags(LivenessResult(available=True, passed=False, score=0.1))
    assert [(f.code, f.severity.value) for f in flags] == [("LIVENESS_FAILED", "high")]
    assert liveness_flags(LivenessResult(available=True, passed=None)) == []

    risk, level = aggregate_risk(flags)
    document = DocumentResult(available=True, passed=True, score=1.0)
    face_match = FaceMatchResult(available=True, similarity=0.8, matched=True, score=1.0)
    outcome = decide(document, face_match, FraudResult(flags=flags, risk_score=risk, risk_level=level))
    assert outcome.status == VerificationStatus.MANUAL_REVIEW


def test_liveness_engine_setting(tmp_path):
    settings = Settings(_env_file=None, models_dir=tmp_path)
    assert build_liveness(settings) is None  # no weights in the folder
    (tmp_path / settings.liveness_model).write_bytes(b"onnx")
    assert isinstance(build_liveness(settings), MiniFasLivenessDetector)
    settings.liveness_engine = "none"
    assert build_liveness(settings) is None


# ----------------------------------------------- the real ONNX model ----
REAL_MODEL = Settings(_env_file=None).model_path(Settings(_env_file=None).liveness_model)


@pytest.mark.skipif(not REAL_MODEL.exists(), reason="liveness model not downloaded")
def test_real_model_returns_a_probability():
    probability = MiniFasLivenessDetector(REAL_MODEL).live_probability(make_image(7, size=(480, 640)), face())
    assert 0.0 <= probability <= 1.0
