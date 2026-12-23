"""Face Match Agent - compare the ID portrait with the selfie (1:1 verification).

The largest face in the selfie is used. Both faces are aligned to the ArcFace
template, embedded, and compared with cosine similarity.

The selfie is optional. Without one the ID portrait is still embedded (for the
duplicate checks and a later liveness or face-match check) and the comparison
is marked as skipped, not failed. When run as an optional check on a stored
case there is no card image in the state: the stored portrait embedding is used.
"""

from __future__ import annotations

from typing import Any

from app.agents.base import Agent
from app.agents.state import VerificationState
from app.schemas.verification import FaceMatchResult
from app.vision.face import FaceToolkit, cosine_similarity
from app.vision.image_io import crop


def similarity_to_score(similarity: float, match: float, mismatch: float) -> float:
    """Map raw cosine similarity onto a 0..1 confidence.

    ``mismatch`` -> 0.0, ``match`` -> 0.7, ``match + 0.2`` and above -> 1.0.
    """
    if similarity <= mismatch:
        return 0.0
    if similarity < match:
        return round(0.7 * (similarity - mismatch) / (match - mismatch), 4)
    return round(min(1.0, 0.7 + 0.3 * (similarity - match) / 0.2), 4)


class FaceMatchAgent(Agent):
    name = "face_match_agent"

    def __init__(self, toolkit: FaceToolkit | None):
        self.toolkit = toolkit

    def run(self, state: VerificationState) -> dict[str, Any]:
        toolkit = self.toolkit
        selfie_provided = state.get("selfie_image") is not None
        if toolkit is None or toolkit.embedder is None or not toolkit.detector.available:
            return {
                "face_match": FaceMatchResult(
                    available=False, selfie_provided=selfie_provided, detail="No face recognition model installed"
                ),
                "_summary": "skipped: no face model",
            }
        embedder = toolkit.embedder
        card = state.get("document_crop")
        doc_face = state.get("document_face")
        selfie = state.get("selfie_image")
        selfie_face = toolkit.largest_face(selfie) if selfie is not None else None

        update: dict[str, Any] = {"selfie_face": selfie_face}
        doc_emb = selfie_emb = None
        if card is not None and doc_face is not None:
            doc_emb = embedder.embed(card, doc_face)
            update["document_face_crop"] = crop(card, *doc_face.bbox, margin=0.25)
        elif card is None and state.get("document_embedding") is not None:
            doc_emb = state["document_embedding"]  # optional check on a stored case
        if selfie is not None and selfie_face is not None:
            selfie_emb = embedder.embed(selfie, selfie_face)
            update["selfie_crop"] = crop(selfie, *selfie_face.bbox, margin=0.25)
        update["document_embedding"] = doc_emb
        update["selfie_embedding"] = selfie_emb

        result = FaceMatchResult(
            available=True,
            model=embedder.name,
            document_face_found=doc_emb is not None,
            selfie_face_found=selfie_emb is not None,
            selfie_provided=selfie_provided,
            threshold=embedder.match_threshold,
        )
        if not selfie_provided:
            result.detail = "No face image provided: the face match was skipped"
            update["face_match"] = result
            update["_summary"] = result.detail
            return update
        if doc_emb is None or selfie_emb is None:
            missing = "document portrait" if doc_emb is None else "selfie face"
            result.detail = f"Cannot compare: no {missing} detected"
            update["face_match"] = result
            update["_summary"] = result.detail
            return update

        similarity = cosine_similarity(doc_emb, selfie_emb)
        result.similarity = round(similarity, 4)
        result.matched = similarity >= embedder.match_threshold
        result.score = similarity_to_score(similarity, embedder.match_threshold, embedder.mismatch_threshold)
        if result.matched:
            result.detail = f"Faces match (similarity {similarity:.3f} >= {embedder.match_threshold})"
        elif similarity < embedder.mismatch_threshold:
            result.detail = f"Faces belong to different people (similarity {similarity:.3f})"
        else:
            result.detail = f"Weak match (similarity {similarity:.3f}) - needs human review"
        update["face_match"] = result
        update["_summary"] = result.detail
        return update

    def fallback(self, exc: Exception) -> dict[str, Any]:
        return {
            "face_match": FaceMatchResult(available=False, detail=f"Face match failed: {exc}"),
            "document_embedding": None,
            "selfie_embedding": None,
            "_summary": f"error: {exc}",
        }
