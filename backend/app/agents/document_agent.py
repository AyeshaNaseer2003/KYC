"""Document Agent - detect the ID card, read it, extract fields and validate it.

Pipeline: card detection (YOLO / contours) -> perspective rectification ->
quality assessment -> OCR (PaddleOCR / RapidOCR) -> field extraction & MRZ ->
portrait detection -> rule-based validation checks.
"""

from __future__ import annotations

from typing import Any

import cv2

from app.agents.base import Agent, weighted_score
from app.agents.state import VerificationState
from app.core.config import Settings
from app.extraction.dates import age_on
from app.extraction.fields import ExtractionResult, extract_fields
from app.extraction.id_formats import is_plausible_id
from app.schemas.verification import CheckResult, DocumentResult, MrzInfo
from app.vision.card_detector import CardDetector
from app.vision.face import FaceDetector
from app.vision.ocr import OcrEngine, OcrLine
from app.vision.quality import assess_quality

# Checks whose failure means the document itself is not acceptable.
CRITICAL_DOCUMENT_CHECKS = (
    "document_not_expired",
    "age_eligible",
    "mrz_checksum",
    "mrz_consistency",
    "portrait_present",
)
REQUIRED_FIELDS = ("full_name", "id_number", "date_of_birth", "expiry_date")


class DocumentAgent(Agent):
    name = "document_agent"

    def __init__(
        self,
        card_detector: CardDetector,
        ocr: OcrEngine,
        face_detector: FaceDetector | None,
        settings: Settings,
    ):
        self.card_detector = card_detector
        self.ocr = ocr
        self.face_detector = face_detector
        self.settings = settings

    # ------------------------------------------------------------------
    def _read_text(self, card) -> list[OcrLine]:
        if not self.ocr.available:
            return []
        lines = self.ocr.read(card)
        if sum(len(ln.text) for ln in lines) < 25:  # maybe upside-down
            rotated = self.ocr.read(cv2.rotate(card, cv2.ROTATE_180))
            if sum(len(ln.text) for ln in rotated) > sum(len(ln.text) for ln in lines):
                return rotated
        return lines

    def run(self, state: VerificationState) -> dict[str, Any]:
        today = state["now"].date()
        detection = self.card_detector.detect(state["document_image"])
        card = detection.image
        quality = assess_quality(card)
        lines = self._read_text(card)
        extraction = extract_fields(lines, today)

        face = None
        if self.face_detector is not None and self.face_detector.available:
            faces = self.face_detector.detect(card)
            card_area = card.shape[0] * card.shape[1]
            # The portrait on an ID covers roughly 2-35% of the card.
            faces = [f for f in faces if 0.01 <= f.area / card_area <= 0.45]
            face = faces[0] if faces else None

        checks = self._checks(detection, quality, lines, extraction, face, today)
        score = weighted_score(checks)
        critical_fail = any(c.passed is False for c in checks if c.code in CRITICAL_DOCUMENT_CHECKS)
        result = DocumentResult(
            card_detected=detection.found,
            card_detector=detection.method,
            card_confidence=round(detection.confidence, 3),
            ocr_engine=self.ocr.name,
            ocr_lines=[ln.text for ln in lines],
            ocr_mean_confidence=(round(sum(ln.confidence for ln in lines) / len(lines), 3) if lines else None),
            fields=extraction.fields,
            field_confidence=extraction.confidence,
            mrz=_mrz_info(extraction),
            face_found=face is not None,
            checks=checks,
            score=score,
            passed=(not critical_fail) and score >= 0.7,
        )
        failed_checks = [c.code for c in checks if c.passed is False]
        summary = (
            f"Card {'detected' if detection.found else 'NOT detected'} via {detection.method}; "
            f"{len(lines)} OCR lines; score {score:.2f}"
            + (f"; failed: {', '.join(failed_checks)}" if failed_checks else "")
        )
        return {
            "document": result,
            "document_crop": card,
            "document_face": face,
            "_summary": summary,
        }

    # ------------------------------------------------------------------
    def _checks(self, detection, quality, lines, extraction: ExtractionResult, face, today) -> list[CheckResult]:
        f = extraction.fields
        ocr_ok = self.ocr.available
        checks: list[CheckResult] = []

        checks.append(
            CheckResult(
                code="card_detected",
                label="ID card located in image",
                passed=detection.found,
                detail=f"{detection.method} confidence {detection.confidence:.2f}"
                if detection.found
                else "No card boundary found - full image used",
                weight=1.0,
            )
        )

        problems = []
        if quality.is_blurry:
            problems.append(f"blurry (sharpness {quality.sharpness:.0f})")
        if quality.is_too_dark:
            problems.append(f"too dark (brightness {quality.brightness:.0f})")
        if quality.is_overexposed:
            problems.append(f"glare/overexposed ({quality.glare_ratio:.0%} saturated)")
        checks.append(
            CheckResult(
                code="image_quality",
                label="Image is sharp and well lit",
                passed=not problems,
                detail="; ".join(problems) or f"sharpness {quality.sharpness:.0f}, brightness {quality.brightness:.0f}",
                weight=1.0,
            )
        )

        mean_conf = sum(ln.confidence for ln in lines) / len(lines) if lines else 0.0
        checks.append(
            CheckResult(
                code="text_readable",
                label="Document text is readable",
                passed=(len(lines) >= 4 and mean_conf >= 0.6) if ocr_ok else None,
                detail=f"{len(lines)} lines, mean confidence {mean_conf:.2f}" if ocr_ok else "No OCR engine installed",
                score=round(mean_conf, 3) if ocr_ok and lines else None,
                weight=1.5,
            )
        )

        present = [name for name in REQUIRED_FIELDS if getattr(f, name)]
        missing = [name for name in REQUIRED_FIELDS if not getattr(f, name)]
        checks.append(
            CheckResult(
                code="required_fields",
                label="Name, ID number, birth and expiry dates extracted",
                passed=(not missing) if ocr_ok else None,
                detail=("missing: " + ", ".join(missing)) if missing else "all required fields present",
                score=round(len(present) / len(REQUIRED_FIELDS), 3) if ocr_ok else None,
                weight=2.0,
            )
        )

        if f.expiry_date:
            expired = f.expiry_date < today
            checks.append(
                CheckResult(
                    code="document_not_expired",
                    label="Document is not expired",
                    passed=not expired,
                    detail=f"{'expired' if expired else 'valid until'} {f.expiry_date.isoformat()}",
                    weight=3.0,
                )
            )
        else:
            checks.append(
                CheckResult(
                    code="document_not_expired",
                    label="Document is not expired",
                    passed=None,
                    detail="Expiry date not found",
                    weight=3.0,
                )
            )

        if f.date_of_birth:
            age = age_on(f.date_of_birth, today)
            ok = self.settings.min_age_years <= age <= 120
            checks.append(
                CheckResult(
                    code="age_eligible",
                    label=f"Holder is at least {self.settings.min_age_years}",
                    passed=ok,
                    detail=f"age {age}",
                    weight=1.5,
                )
            )
        else:
            checks.append(
                CheckResult(
                    code="age_eligible",
                    label=f"Holder is at least {self.settings.min_age_years}",
                    passed=None,
                    detail="Date of birth not found",
                    weight=1.5,
                )
            )

        if f.id_number:
            known = extraction.id_format
            plausible = known is not None or is_plausible_id(f.id_number)
            checks.append(
                CheckResult(
                    code="id_number_format",
                    label="ID number has a valid format",
                    passed=plausible,
                    detail=f"matches {known}" if known else ("generic format" if plausible else "unrecognised format"),
                    weight=1.0,
                )
            )
        else:
            checks.append(
                CheckResult(
                    code="id_number_format",
                    label="ID number has a valid format",
                    passed=None,
                    detail="ID number not found",
                    weight=1.0,
                )
            )

        mrz = extraction.mrz
        checks.append(
            CheckResult(
                code="mrz_checksum",
                label="MRZ check digits are valid",
                passed=mrz.valid if mrz else None,
                detail=(
                    "all check digits valid"
                    if mrz and mrz.valid
                    else ("invalid: " + ", ".join(k for k, v in mrz.checks.items() if not v))
                    if mrz
                    else "No MRZ on document"
                ),
                weight=2.0 if mrz else 0.5,
            )
        )
        consistency = extraction.mrz_consistency
        checks.append(
            CheckResult(
                code="mrz_consistency",
                label="Printed data matches the MRZ",
                passed=all(consistency.values()) if consistency else None,
                detail=(
                    ("mismatch: " + ", ".join(k for k, v in consistency.items() if not v))
                    if consistency and not all(consistency.values())
                    else ("consistent: " + ", ".join(consistency))
                    if consistency
                    else "Nothing to cross-check"
                ),
                weight=2.0 if consistency else 0.5,
            )
        )

        if f.issue_date and f.expiry_date:
            ok = f.issue_date < f.expiry_date and (f.date_of_birth is None or f.date_of_birth < f.issue_date)
            checks.append(
                CheckResult(
                    code="date_logic",
                    label="Birth < issue < expiry",
                    passed=ok,
                    detail="dates are consistent" if ok else "dates are out of order",
                    weight=1.0,
                )
            )

        checks.append(
            CheckResult(
                code="portrait_present",
                label="Holder portrait found on document",
                passed=(face is not None) if self.face_detector is not None and self.face_detector.available else None,
                detail=(f"face score {face.score:.2f}" if face else "No face found on the document")
                if self.face_detector is not None and self.face_detector.available
                else "No face detector available",
                weight=2.0,
            )
        )

        checks.append(
            CheckResult(
                code="color_document",
                label="Original colour document (not a photocopy)",
                passed=not quality.is_grayscale,
                detail=f"mean saturation {quality.saturation:.0f}",
                weight=0.5,
            )
        )
        return checks

    def fallback(self, exc: Exception) -> dict[str, Any]:
        return {
            "document": DocumentResult(
                available=False,
                checks=[CheckResult(code="agent_error", label="Document analysis", passed=None, detail=str(exc))],
            ),
            "document_crop": None,
            "document_face": None,
            "_summary": f"error: {exc}",
        }


def _mrz_info(extraction: ExtractionResult) -> MrzInfo | None:
    mrz = extraction.mrz
    if mrz is None:
        return None
    return MrzInfo(
        format=mrz.format,  # type: ignore[arg-type]
        document_number=mrz.document_number,
        surname=mrz.surname,
        given_names=mrz.given_names,
        nationality=mrz.nationality,
        birth_date=mrz.birth_date,
        expiry_date=mrz.expiry_date,
        sex=mrz.sex,
        checks=mrz.checks,
        valid=mrz.valid,
    )
