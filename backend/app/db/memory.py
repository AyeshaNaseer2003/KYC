"""In-memory repository - zero-setup development and fast tests.

Data is lost when the process stops. Not suitable for multiple workers.
"""

from __future__ import annotations

import asyncio
import copy
import re
from datetime import datetime
from typing import Any


class InMemoryRepository:
    name = "memory"

    def __init__(self) -> None:
        self._records: dict[str, dict[str, Any]] = {}
        self._lock = asyncio.Lock()

    async def init(self) -> None:  # nothing to set up
        return None

    async def close(self) -> None:
        return None

    async def ping(self) -> bool:
        return True

    # ---- verifications -------------------------------------------------
    async def insert(self, record: dict[str, Any]) -> None:
        async with self._lock:
            self._records[record["_id"]] = copy.deepcopy(record)

    async def update(self, verification_id: str, fields: dict[str, Any]) -> None:
        async with self._lock:
            if verification_id in self._records:
                self._records[verification_id].update(copy.deepcopy(fields))

    async def get(self, verification_id: str) -> dict[str, Any] | None:
        record = self._records.get(verification_id)
        if record is None:
            return None
        result = copy.deepcopy(record)
        result.pop("face_embedding", None)
        result.pop("portrait_embedding", None)
        return result

    async def get_face_embedding(self, verification_id: str, field: str = "face_embedding") -> list[float] | None:
        record = self._records.get(verification_id)
        return list(record[field]) if record and record.get(field) else None

    async def delete(self, verification_id: str) -> bool:
        async with self._lock:
            return self._records.pop(verification_id, None) is not None

    async def list(
        self, *, status: str | None, query: str | None, page: int, page_size: int
    ) -> tuple[list[dict[str, Any]], int]:
        items = list(self._records.values())
        if status:
            items = [r for r in items if r.get("status") == status]
        if query:
            pattern = re.compile(re.escape(query.lower()))
            items = [r for r in items if pattern.search(r.get("search_text", "")) or r["_id"].startswith(query)]
        items.sort(key=lambda r: r["created_at"], reverse=True)
        total = len(items)
        start = (page - 1) * page_size
        page_items = [copy.deepcopy(r) for r in items[start : start + page_size]]
        for r in page_items:
            r.pop("face_embedding", None)
        return page_items, total

    # ---- fraud lookups -------------------------------------------------
    async def find_by_id_hash(self, id_hash: str, exclude_id: str) -> list[dict[str, Any]]:
        return [
            copy.deepcopy(r)
            for r in self._records.values()
            if r.get("id_number_hash") == id_hash and r["_id"] != exclude_id
        ]

    async def face_candidates(self, exclude_id: str, limit: int = 5000) -> list[dict[str, Any]]:
        rows = [
            {
                "_id": r["_id"],
                "status": r.get("status"),
                "id_number_hash": r.get("id_number_hash"),
                "face_embedding": r.get("face_embedding"),
                "created_at": r["created_at"],
            }
            for r in self._records.values()
            if r["_id"] != exclude_id and r.get("face_embedding") is not None
        ]
        rows.sort(key=lambda r: r["created_at"], reverse=True)
        return rows[:limit]

    async def count_by_ip_since(self, ip: str, since: datetime, exclude_id: str) -> int:
        return sum(
            1
            for r in self._records.values()
            if r["_id"] != exclude_id and (r.get("client") or {}).get("ip") == ip and r["created_at"] >= since
        )

    # ---- analytics -----------------------------------------------------
    async def stats_rows(self, since: datetime | None) -> list[dict[str, Any]]:
        return [
            copy.deepcopy({k: r.get(k) for k in ("_id", "status", "created_at", "processing_ms", "decision", "fraud")})
            for r in self._records.values()
            if since is None or r["created_at"] >= since
        ]
