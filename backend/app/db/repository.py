"""Persistence interface.

Two implementations share this contract:

* :class:`app.db.mongo.MongoRepository` - production (MongoDB 6+).
* :class:`app.db.memory.InMemoryRepository` - development and tests.

Records are plain dicts shaped like the MongoDB documents (see
``docs/ARCHITECTURE.md#data-model``). ``face_embedding`` is never returned by
``get``/``list`` unless explicitly requested.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Protocol


class VerificationRepository(Protocol):
    name: str

    async def init(self) -> None: ...

    async def close(self) -> None: ...

    async def ping(self) -> bool: ...

    # ---- verifications -------------------------------------------------
    async def insert(self, record: dict[str, Any]) -> None: ...

    async def update(self, verification_id: str, fields: dict[str, Any]) -> None: ...

    async def get(self, verification_id: str) -> dict[str, Any] | None: ...

    async def get_face_embedding(self, verification_id: str, field: str = "face_embedding") -> list[float] | None:
        """A stored embedding: ``face_embedding`` (the person) or ``portrait_embedding`` (the ID photo)."""
        ...

    async def delete(self, verification_id: str) -> bool: ...

    async def list(
        self, *, status: str | None, query: str | None, page: int, page_size: int
    ) -> tuple[list[dict[str, Any]], int]: ...

    # ---- fraud lookups -------------------------------------------------
    async def find_by_id_hash(self, id_hash: str, exclude_id: str) -> list[dict[str, Any]]: ...

    async def face_candidates(self, exclude_id: str, limit: int = 5000) -> list[dict[str, Any]]: ...

    async def count_by_ip_since(self, ip: str, since: datetime, exclude_id: str) -> int: ...

    # ---- analytics -----------------------------------------------------
    async def stats_rows(self, since: datetime | None) -> list[dict[str, Any]]: ...
