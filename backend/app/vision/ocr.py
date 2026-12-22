"""OCR engines.

* :class:`PaddleOcrEngine` - PaddleOCR (preferred, best accuracy). Supports
  both the 2.x (``ocr.ocr``) and 3.x (``ocr.predict``) Python APIs.
* :class:`RapidOcrEngine` - RapidOCR, which runs PaddleOCR's models through
  ONNX Runtime. Lightweight and installs on any recent Python.
* :class:`NullOcrEngine` - used when no engine is installed; returns nothing so
  that the decision agent routes the request to manual review.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from typing import Any, Protocol

import numpy as np

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class OcrLine:
    text: str
    confidence: float
    box: tuple[float, float, float, float]  # x, y, w, h

    @property
    def center_y(self) -> float:
        return self.box[1] + self.box[3] / 2


class OcrEngine(Protocol):
    name: str

    @property
    def available(self) -> bool: ...

    def read(self, image: np.ndarray) -> list[OcrLine]: ...


def _poly_to_box(poly: Any) -> tuple[float, float, float, float]:
    pts = np.asarray(poly, dtype=np.float32).reshape(-1, 2)
    x0, y0 = pts.min(axis=0)
    x1, y1 = pts.max(axis=0)
    return float(x0), float(y0), float(x1 - x0), float(y1 - y0)


def group_rows(lines: list[OcrLine]) -> list[list[OcrLine]]:
    """Group text boxes into visual rows (top-to-bottom), each sorted left-to-right."""
    if not lines:
        return []
    median_h = float(np.median([ln.box[3] for ln in lines])) or 1.0
    rows: list[list[OcrLine]] = []
    for line in sorted(lines, key=lambda ln: ln.center_y):
        if rows and abs(rows[-1][0].center_y - line.center_y) < median_h * 0.5:
            rows[-1].append(line)
        else:
            rows.append([line])
    return [sorted(row, key=lambda ln: ln.box[0]) for row in rows]


def sort_reading_order(lines: list[OcrLine]) -> list[OcrLine]:
    """Sort lines top-to-bottom, then left-to-right within the same visual row."""
    return [ln for row in group_rows(lines) for ln in row]


class NullOcrEngine:
    name = "none"

    @property
    def available(self) -> bool:
        return False

    def read(self, image: np.ndarray) -> list[OcrLine]:
        return []


class RapidOcrEngine:
    name = "rapidocr"

    def __init__(self) -> None:
        self._engine = None
        self._lock = threading.Lock()

    @property
    def available(self) -> bool:
        try:
            import rapidocr_onnxruntime  # noqa: F401
        except ImportError:
            try:
                import rapidocr  # noqa: F401
            except ImportError:
                return False
        return True

    def _load(self):
        if self._engine is None:
            try:
                from rapidocr_onnxruntime import RapidOCR
            except ImportError:  # newer package name
                from rapidocr import RapidOCR
            self._engine = RapidOCR()
            logger.info("Loaded RapidOCR engine")
        return self._engine

    def read(self, image: np.ndarray) -> list[OcrLine]:
        with self._lock:
            output = self._load()(image)
        lines: list[OcrLine] = []
        if isinstance(output, tuple):  # rapidocr_onnxruntime: (result, elapse)
            for box, text, score in output[0] or []:
                lines.append(OcrLine(str(text), float(score), _poly_to_box(box)))
        else:  # rapidocr >= 2: RapidOCROutput with boxes/txts/scores
            boxes = getattr(output, "boxes", None)
            if boxes is not None:
                for box, text, score in zip(boxes, output.txts, output.scores, strict=False):
                    lines.append(OcrLine(str(text), float(score), _poly_to_box(box)))
        return sort_reading_order(lines)


class PaddleOcrEngine:
    name = "paddleocr"

    def __init__(self, lang: str = "en") -> None:
        self.lang = lang
        self._engine = None
        self._lock = threading.Lock()

    @property
    def available(self) -> bool:
        try:
            import paddleocr  # noqa: F401
        except ImportError:
            return False
        return True

    def _load(self):
        if self._engine is None:
            from paddleocr import PaddleOCR

            try:  # PaddleOCR 3.x
                self._engine = PaddleOCR(
                    lang=self.lang,
                    use_doc_orientation_classify=False,
                    use_doc_unwarping=False,
                    use_textline_orientation=True,
                )
            except TypeError:  # PaddleOCR 2.x
                self._engine = PaddleOCR(lang=self.lang, use_angle_cls=True, show_log=False)
            logger.info("Loaded PaddleOCR engine")
        return self._engine

    def read(self, image: np.ndarray) -> list[OcrLine]:
        lines: list[OcrLine] = []
        with self._lock:
            engine = self._load()
            if hasattr(engine, "predict"):
                results = engine.predict(image)
                for res in results or []:
                    if isinstance(res, dict) and "rec_texts" in res:
                        data = res  # OCRResult is a dict subclass
                    else:
                        payload = res.json if hasattr(res, "json") else res
                        data = payload.get("res", payload)
                    for text, score, poly in zip(
                        data.get("rec_texts", []),
                        data.get("rec_scores", []),
                        data.get("rec_polys", data.get("dt_polys", [])),
                        strict=False,
                    ):
                        lines.append(OcrLine(str(text), float(score), _poly_to_box(poly)))
            else:
                results = engine.ocr(image, cls=True)
                for page in results or []:
                    for poly, (text, score) in page or []:
                        lines.append(OcrLine(str(text), float(score), _poly_to_box(poly)))
        return sort_reading_order(lines)
