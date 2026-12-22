"""Evidence image storage on the local filesystem.

Only three derived images are kept per verification (rectified document,
document portrait, best selfie frame). Raw uploads are never written to disk.
Swap this class for an S3/GCS implementation with the same three methods.
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path

IMAGE_KINDS = ("document", "document_face", "selfie")
_SAFE_ID = re.compile(r"^[a-f0-9\-]{8,64}$")


class LocalFileStorage:
    def __init__(self, base_dir: Path):
        self.base_dir = Path(base_dir)
        self.base_dir.mkdir(parents=True, exist_ok=True)

    def _dir(self, verification_id: str) -> Path:
        if not _SAFE_ID.match(verification_id):
            raise ValueError("Invalid verification id")
        return self.base_dir / verification_id

    def save(self, verification_id: str, kind: str, data: bytes) -> str:
        if kind not in IMAGE_KINDS:
            raise ValueError(f"Unknown image kind {kind!r}")
        folder = self._dir(verification_id)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{kind}.jpg").write_bytes(data)
        return f"{verification_id}/{kind}.jpg"

    def load(self, verification_id: str, kind: str) -> bytes | None:
        if kind not in IMAGE_KINDS:
            return None
        path = self._dir(verification_id) / f"{kind}.jpg"
        return path.read_bytes() if path.exists() else None

    def delete(self, verification_id: str) -> None:
        shutil.rmtree(self._dir(verification_id), ignore_errors=True)
