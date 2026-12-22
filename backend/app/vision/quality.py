"""Image quality heuristics (pure OpenCV / NumPy).

All functions are deterministic and model-free, so they always run, even when
no deep-learning model is installed.
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np


@dataclass(frozen=True)
class QualityReport:
    sharpness: float  # variance of the Laplacian (higher = sharper)
    brightness: float  # mean luminance 0..255
    glare_ratio: float  # fraction of near-saturated pixels
    saturation: float  # mean HSV saturation 0..255

    @property
    def is_blurry(self) -> bool:
        return self.sharpness < 60.0

    @property
    def is_too_dark(self) -> bool:
        return self.brightness < 45.0

    @property
    def is_overexposed(self) -> bool:
        return self.brightness > 225.0 or self.glare_ratio > 0.25

    @property
    def is_grayscale(self) -> bool:
        """Very low colour saturation suggests a photocopy or a B/W print."""
        return self.saturation < 12.0


def to_gray(image: np.ndarray) -> np.ndarray:
    return image if image.ndim == 2 else cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)


def assess_quality(image: np.ndarray) -> QualityReport:
    gray = to_gray(image)
    sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    brightness = float(gray.mean())
    glare_ratio = float((gray >= 250).mean())
    if image.ndim == 3:
        saturation = float(cv2.cvtColor(image, cv2.COLOR_BGR2HSV)[..., 1].mean())
    else:
        saturation = 0.0
    return QualityReport(sharpness, brightness, glare_ratio, saturation)
