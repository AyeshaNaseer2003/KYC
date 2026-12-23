"""Download the pretrained models used by KYC Sentinel into ``backend/models``.

Usage (from the backend directory)::

    python scripts/download_models.py            # YuNet + SFace + liveness (small, permissive licences)
    python scripts/download_models.py --arcface  # also ArcFace R50 from InsightFace buffalo_l

Licences - read docs/MODELS.md before any commercial deployment:
  * YuNet (face detection)        - MIT           (OpenCV Zoo)
  * SFace (face recognition)      - Apache-2.0    (OpenCV Zoo)
  * MiniFASNetV2-SE (liveness)    - Apache-2.0    (facenox/face-antispoof-onnx)
  * ArcFace w600k_r50 (buffalo_l) - InsightFace pretrained models are released
                                    for NON-COMMERCIAL research use only.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import sys
import urllib.request
import zipfile
from pathlib import Path

MODELS_DIR = Path(__file__).resolve().parents[1] / "models"

OPENCV_ZOO = "https://github.com/opencv/opencv_zoo/raw/main/models"
FILES = {
    "face_detection_yunet_2023mar.onnx": f"{OPENCV_ZOO}/face_detection_yunet/face_detection_yunet_2023mar.onnx",
    "face_recognition_sface_2021dec.onnx": f"{OPENCV_ZOO}/face_recognition_sface/face_recognition_sface_2021dec.onnx",
}
# Passive anti-spoofing model, pinned to a commit and checked against its SHA-256.
LIVENESS_COMMIT = "2f8dd93dd0fd9d120f08e83d9020719f67ffdb68"
FILES["face_antispoof_minifasnet_v2se.onnx"] = (
    f"https://raw.githubusercontent.com/facenox/face-antispoof-onnx/{LIVENESS_COMMIT}/models/best_model_quantized.onnx"
)
SHA256 = {"face_antispoof_minifasnet_v2se.onnx": "fde20585635cae62ed1d41796f76b6f8bc4b92cd91ec1cf0f1bc6485d2d587a9"}
BUFFALO_L = "https://github.com/deepinsight/insightface/releases/download/v0.7/buffalo_l.zip"
ARCFACE_MEMBER = "w600k_r50.onnx"


def fetch(url: str) -> bytes:
    if not url.startswith("https://"):
        raise ValueError(f"Refusing non-HTTPS URL: {url}")
    request = urllib.request.Request(url, headers={"User-Agent": "kyc-sentinel-model-downloader"})  # noqa: S310
    with urllib.request.urlopen(request, timeout=120) as response:  # noqa: S310 - scheme checked above
        total = int(response.headers.get("Content-Length") or 0)
        chunks, read = [], 0
        while chunk := response.read(1 << 20):
            chunks.append(chunk)
            read += len(chunk)
            if total:
                print(f"\r  {read / 1e6:6.1f} / {total / 1e6:.1f} MB", end="", flush=True)
        print()
        return b"".join(chunks)


def save(name: str, data: bytes) -> None:
    if len(data) < 10_000 or data[:4] == b"vers":  # a Git-LFS pointer instead of the real file
        raise RuntimeError(f"{name}: download looks invalid ({len(data)} bytes)")
    expected = SHA256.get(name)
    if expected and hashlib.sha256(data).hexdigest() != expected:
        raise RuntimeError(f"{name}: SHA-256 does not match the pinned model - refusing to save it")
    path = MODELS_DIR / name
    path.write_bytes(data)
    print(f"  saved {path} ({len(data) / 1e6:.1f} MB, sha256 {hashlib.sha256(data).hexdigest()[:16]}...)")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--arcface", action="store_true", help="also download ArcFace R50 (non-commercial licence)")
    parser.add_argument("--force", action="store_true", help="re-download files that already exist")
    args = parser.parse_args()
    MODELS_DIR.mkdir(parents=True, exist_ok=True)

    for name, url in FILES.items():
        if (MODELS_DIR / name).exists() and not args.force:
            print(f"[skip] {name} already present")
            continue
        print(f"[get ] {name}")
        save(name, fetch(url))

    if args.arcface:
        if (MODELS_DIR / ARCFACE_MEMBER).exists() and not args.force:
            print(f"[skip] {ARCFACE_MEMBER} already present")
        else:
            print(f"[get ] {ARCFACE_MEMBER} (from buffalo_l.zip, ~280 MB)")
            with zipfile.ZipFile(io.BytesIO(fetch(BUFFALO_L))) as archive:
                member = next(n for n in archive.namelist() if n.endswith(ARCFACE_MEMBER))
                save(ARCFACE_MEMBER, archive.read(member))
    print("Done. Restart the API and check GET /api/v1/health.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
