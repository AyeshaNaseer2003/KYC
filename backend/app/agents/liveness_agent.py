"""Liveness Agent - is the selfie a live capture or a photo of a photo/screen?

Runs a passive anti-spoofing model on the selfie the user already took, so it
adds no step and well under 100 ms. It only *raises* suspicion: a failed check
becomes a ``LIVENESS_FAILED`` high-severity flag (manual review, never an
automatic rejection), and a check that could not run - no model installed, no
face, a face too small to judge - is recorded as not evaluated and never counts
against the user.
"""

from __future__ import annotations

from typing import Any

from app.agents.base import Agent
from app.agents.state import VerificationState
from app.schemas.verification import LivenessResult
from app.vision.face import FaceToolkit
from app.vision.liveness import MIN_FACE_PX, LivenessDetector


class LivenessAgent(Agent):
    name = "liveness_agent"

    def __init__(self, detector: LivenessDetector | None, toolkit: FaceToolkit | None, threshold: float):
        self.detector = detector
        self.toolkit = toolkit
        self.threshold = threshold

    def run(self, state: VerificationState) -> dict[str, Any]:
        detector = self.detector
        if detector is None or not detector.available or self.toolkit is None:
            result = LivenessResult(available=False, detail="No liveness model installed")
            return {"liveness": result, "_summary": "skipped: no liveness model"}

        result = LivenessResult(available=True, model=detector.name, threshold=self.threshold)
        selfie = state.get("selfie_image")
        face = state.get("selfie_face")
        if face is None and selfie is not None:
            face = self.toolkit.largest_face(selfie)
        if selfie is None or face is None:
            result.detail = "Not evaluated: no face found in the selfie"
            return {"liveness": result, "_summary": result.detail}
        if min(face.bbox[2], face.bbox[3]) < MIN_FACE_PX:
            result.detail = f"Not evaluated: face smaller than {MIN_FACE_PX} px - move closer to the camera"
            return {"liveness": result, "_summary": result.detail}

        probability = detector.live_probability(selfie, face)
        result.score = round(probability, 4)
        result.passed = probability >= self.threshold
        result.detail = (
            f"Live capture (score {probability:.2f})"
            if result.passed
            else f"Possible photo of a printed picture or a screen (score {probability:.2f} < {self.threshold:.2f})"
        )
        return {"liveness": result, "_summary": result.detail}

    def fallback(self, exc: Exception) -> dict[str, Any]:
        return {
            "liveness": LivenessResult(available=False, detail=f"Liveness check failed: {exc}"),
            "_summary": f"error: {exc}",
        }
