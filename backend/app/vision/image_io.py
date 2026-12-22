"""Image decoding / encoding helpers."""

from __future__ import annotations

import cv2
import numpy as np

from app.core.errors import InvalidUploadError

ALLOWED_CONTENT_TYPES = {"image/jpeg", "image/jpg", "image/png", "image/webp"}
MAX_SIDE = 1920  # images are downscaled to this size before processing


def decode_image(data: bytes, *, field: str = "image") -> np.ndarray:
    """Decode bytes into a BGR ``uint8`` image, honouring EXIF orientation."""
    if not data:
        raise InvalidUploadError(f"'{field}' is empty", details={"field": field})
    buffer = np.frombuffer(data, dtype=np.uint8)
    image = cv2.imdecode(buffer, cv2.IMREAD_COLOR)
    if image is None or image.size == 0:
        raise InvalidUploadError(f"'{field}' is not a valid JPEG/PNG/WebP image", details={"field": field})
    h, w = image.shape[:2]
    if min(h, w) < 120:
        raise InvalidUploadError(f"'{field}' is too small ({w}x{h}); minimum side is 120px", details={"field": field})
    return resize_max(image, MAX_SIDE)


def resize_max(image: np.ndarray, max_side: int) -> np.ndarray:
    h, w = image.shape[:2]
    scale = max_side / max(h, w)
    if scale >= 1:
        return image
    return cv2.resize(image, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)


def resize_to_width(image: np.ndarray, width: int) -> np.ndarray:
    h, w = image.shape[:2]
    if w == width:
        return image
    interp = cv2.INTER_CUBIC if width > w else cv2.INTER_AREA
    return cv2.resize(image, (width, max(1, int(h * width / w))), interpolation=interp)


def encode_jpeg(image: np.ndarray, quality: int = 90) -> bytes:
    ok, buf = cv2.imencode(".jpg", image, [int(cv2.IMWRITE_JPEG_QUALITY), quality])
    if not ok:
        raise ValueError("JPEG encoding failed")
    return buf.tobytes()


def crop(image: np.ndarray, x: float, y: float, w: float, h: float, margin: float = 0.0) -> np.ndarray:
    """Crop a box (with an optional relative margin), clamped to the image bounds."""
    ih, iw = image.shape[:2]
    mx, my = w * margin, h * margin
    x0, y0 = max(0, int(x - mx)), max(0, int(y - my))
    x1, y1 = min(iw, int(x + w + mx)), min(ih, int(y + h + my))
    return image[y0:y1, x0:x1].copy()
