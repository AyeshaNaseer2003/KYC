"""Liveness Agent - is a real person in front of the camera right now?

An optional check, run on request after the main verification. The camera
captures a few frames (no head turns or other gestures) and two questions are
answered for them:

1. **Presentation attack** - a passive anti-spoofing model scores each frame
   as a live capture or a *recapture* (a printed photo or a screen held up to
   the camera). The median over the frames decides, so one blurred frame does
   not.
2. **Same person** - the face in the live capture is compared with the face
   already verified for this case (the selfie, or the ID portrait), so someone
   else cannot step in front of the camera for this check.

It only *raises* suspicion. A suspected spoof or an unconfirmed identity sends
the case to manual review; only a confidently different face is critical. A
check that could not run - no model, no usable face - is recorded as not
evaluated and never counts against the person.
"""

from __future__ import annotations

import statistics
from typing import Any

import numpy as np

from app.agents.base import Agent
from app.agents.state import VerificationState
from app.schemas.verification import LivenessResult
from app.vision.face import FaceToolkit, cosine_similarity
from app.vision.liveness import MIN_FACE_PX, LivenessDetector


class LivenessAgent(Agent):
    name = "liveness_agent"

    def __init__(self, detector: LivenessDetector | None, toolkit: FaceToolkit | None, threshold: float):
        self.detector = detector
        self.toolkit = toolkit
        self.threshold = threshold

    def run(self, state: VerificationState) -> dict[str, Any]:
        detector, toolkit = self.detector, self.toolkit
        if detector is None or not detector.available or toolkit is None:
            result = LivenessResult(available=False, detail="No liveness model installed")
            return {"liveness": result, "_summary": "skipped: no liveness model"}

        result = LivenessResult(available=True, model=detector.name, threshold=self.threshold)
        scores: list[float] = []
        best_frame, best_face = None, None
        too_small = False
        for frame in state.get("liveness_frames") or []:
            face = toolkit.largest_face(frame)
            if face is None:
                continue
            if min(face.bbox[2], face.bbox[3]) < MIN_FACE_PX:
                too_small = True
                continue
            scores.append(detector.live_probability(frame, face))
            if best_face is None or face.area > best_face.area:
                best_frame, best_face = frame, face

        result.frames_evaluated = len(scores)
        if not scores:
            result.detail = (
                f"Not evaluated: the face was smaller than {MIN_FACE_PX} px - move closer to the camera"
                if too_small
                else "Not evaluated: no face found in the live capture"
            )
            return {"liveness": result, "_summary": result.detail}

        probability = statistics.median(scores)
        result.score = round(probability, 4)
        result.passed = probability >= self.threshold
        self._compare_identity(result, best_frame, best_face, state)

        parts = [
            f"Live capture (score {probability:.2f})"
            if result.passed
            else f"Possible photo of a printed picture or a screen (score {probability:.2f} < {self.threshold:.2f})"
        ]
        reference = "verified selfie" if state.get("selfie_embedding") is not None else "photo on the ID"
        if result.same_person is True:
            parts.append(f"same person as the {reference}")
        elif result.same_person is False:
            parts.append(f"a DIFFERENT person from the {reference}")
        elif result.face_similarity is not None:
            parts.append("identity not confirmed (weak face match)")
        result.detail = "; ".join(parts)
        return {"liveness": result, "_summary": result.detail}

    def _compare_identity(self, result: LivenessResult, frame, face, state: VerificationState) -> None:
        embedder = self.toolkit.embedder if self.toolkit else None
        reference = state.get("selfie_embedding")
        if reference is None:
            reference = state.get("document_embedding")
        if embedder is None or reference is None or frame is None:
            return  # nothing verified to compare with: identity stays unknown
        similarity = cosine_similarity(embedder.embed(frame, face), np.asarray(reference))
        result.face_similarity = round(similarity, 4)
        if similarity >= embedder.match_threshold:
            result.same_person = True
        elif similarity < embedder.mismatch_threshold:
            result.same_person = False

    def fallback(self, exc: Exception) -> dict[str, Any]:
        return {
            "liveness": LivenessResult(available=False, detail=f"Liveness check failed: {exc}"),
            "_summary": f"error: {exc}",
        }
