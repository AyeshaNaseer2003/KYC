"""Deterministic test doubles for the vision components.

Synthetic images carry a *marker* in their top-left pixel, read by the fakes:

* ``pixel[0, 0, 1]`` - identity id (which person is in the picture), 0 = no face
* ``pixel[0, 0, 2]`` - ``SPOOF_MARKER`` when the picture is a recapture (photo of a photo/screen)

This lets tests drive the full LangGraph pipeline (genuine user, impostor,
stolen ID, missing portrait...) without real faces or model files.
Images are encoded as PNG so markers survive the upload round-trip.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from app.vision.card_detector import CardDetection
from app.vision.face import DetectedFace, FaceToolkit, l2_normalize
from app.vision.ocr import OcrLine

EMBED_DIM = 16
SPOOF_MARKER = 200


def make_image(identity: int, seed: int = 0, size=(240, 320), *, spoof: bool = False) -> np.ndarray:
    """Textured colour image carrying the identity marker."""
    rng = np.random.default_rng(1234 + seed)
    image = rng.integers(40, 216, size=(*size, 3)).astype(np.float32)
    image = cv2.GaussianBlur(image, (3, 3), 0).astype(np.uint8)
    image[0, 0, 0] = 0
    image[0, 0, 1] = identity
    image[0, 0, 2] = SPOOF_MARKER if spoof else 0
    return image


def png(image: np.ndarray) -> bytes:
    ok, buf = cv2.imencode(".png", image)
    assert ok
    return buf.tobytes()


class FakeCardDetector:
    name = "fake-card"
    available = True

    def detect(self, image):
        return CardDetection(image=image, found=True, confidence=0.95, method=self.name)


class FakeOcr:
    name = "fake-ocr"
    available = True

    def __init__(self, lines: list[str] | None = None):
        self.lines = lines if lines is not None else []

    def read(self, image):
        return [OcrLine(text, 0.95, (10.0, 20.0 * i, 200.0, 18.0)) for i, text in enumerate(self.lines)]


class FakeFaceDetector:
    name = "fake-faces"
    available = True

    def detect(self, image):
        identity = int(image[0, 0, 1])
        if identity == 0:
            return []
        h, w = image.shape[:2]
        x, y, fw, fh = w * 0.3, h * 0.2, w * 0.3, h * 0.45
        eye_y = y + fh * 0.4
        left, right = (x + fw * 0.3, eye_y), (x + fw * 0.7, eye_y)
        nose = (x + fw * 0.5, y + fh * 0.6)
        landmarks = np.array(
            [left, right, nose, (x + fw * 0.35, y + fh * 0.8), (x + fw * 0.65, y + fh * 0.8)], dtype=np.float32
        )
        return [DetectedFace(bbox=(x, y, fw, fh), score=0.99, landmarks=landmarks)]


class FakeEmbedder:
    name = "fake-embedder"
    available = True
    match_threshold = 0.35
    mismatch_threshold = 0.15

    def embed(self, image, face):
        identity = int(image[0, 0, 1])
        vec = np.zeros(EMBED_DIM, dtype=np.float32)
        vec[identity % EMBED_DIM] = 1.0
        vec[(identity * 7 + 3) % EMBED_DIM] += 0.3  # a little structure, still distinct
        return l2_normalize(vec)


class FakeLiveness:
    """Scores a selfie 0.05 (spoof) when it carries the spoof marker, else 0.97."""

    name = "fake-liveness"
    available = True

    def live_probability(self, image, face):
        return 0.05 if int(image[0, 0, 2]) == SPOOF_MARKER else 0.97


def watchlist_entry(
    name: str, *, aliases: list[str] | None = None, birth_dates: list[str] | None = None, entry_id: str = "ofac-1"
) -> dict[str, Any]:
    return {
        "id": entry_id,
        "list": "OFAC SDN",
        "category": "sanctions",
        "name": name,
        "aliases": aliases or [],
        "birth_dates": birth_dates or [],
        "programs": ["SDGT"],
        "url": None,
    }


def write_watchlist(directory: Path, entries: list[dict[str, Any]]) -> Path:
    """Write a watchlist file in the format built by scripts/download_watchlists.py."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "watchlist.json"
    sources = [{"name": "OFAC SDN", "retrieved": "2026-12-01T00:00:00Z", "count": len(entries)}]
    path.write_text(json.dumps({"sources": sources, "entries": entries}), encoding="utf-8")
    return path


def fake_toolkit() -> FaceToolkit:
    return FaceToolkit(detector=FakeFaceDetector(), embedder=FakeEmbedder())


def id_card_lines(
    name: str = "AYESHA KHAN",
    id_number: str = "35202-1234567-1",
    dob: str = "14.08.1994",
    issue: str = "01.02.2021",
    expiry: str = "01.02.2031",
) -> list[str]:
    """OCR output shaped like a Pakistani CNIC (labels above values)."""
    return [
        "ISLAMIC REPUBLIC OF PAKISTAN",
        "National Identity Card",
        "Name",
        name,
        "Father Name",
        "IMRAN KHAN",
        "Gender  Country of Stay",
        "F  Pakistan",
        "Identity Number   Date of Birth",
        f"{id_number}   {dob}",
        "Date of Issue   Date of Expiry",
        f"{issue}   {expiry}",
    ]
