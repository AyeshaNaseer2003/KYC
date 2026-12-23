"""MongoDB repository using PyMongo's native asyncio API (``AsyncMongoClient``)."""

from __future__ import annotations

import logging
import re
from datetime import datetime
from typing import Any

from pymongo import ASCENDING, DESCENDING, AsyncMongoClient

logger = logging.getLogger(__name__)

_NO_EMBEDDING = {"face_embedding": 0, "portrait_embedding": 0}


class MongoRepository:
    name = "mongo"

    def __init__(self, uri: str, database: str):
        self._client: AsyncMongoClient = AsyncMongoClient(uri, tz_aware=True, serverSelectionTimeoutMS=5000)
        self._db = self._client[database]
        self.verifications = self._db["verifications"]

    async def init(self) -> None:
        await self.verifications.create_index([("status", ASCENDING), ("created_at", DESCENDING)])
        await self.verifications.create_index([("created_at", DESCENDING)])
        await self.verifications.create_index("id_number_hash", sparse=True)
        await self.verifications.create_index([("client.ip", ASCENDING), ("created_at", DESCENDING)])
        logger.info("MongoDB indexes ensured")

    async def close(self) -> None:
        await self._client.close()

    async def ping(self) -> bool:
        try:
            await self._client.admin.command("ping")
            return True
        except Exception:  # noqa: BLE001
            return False

    # ---- verifications -------------------------------------------------
    async def insert(self, record: dict[str, Any]) -> None:
        await self.verifications.insert_one(record)

    async def update(self, verification_id: str, fields: dict[str, Any]) -> None:
        await self.verifications.update_one({"_id": verification_id}, {"$set": fields})

    async def get(self, verification_id: str) -> dict[str, Any] | None:
        return await self.verifications.find_one({"_id": verification_id}, _NO_EMBEDDING)

    async def get_face_embedding(self, verification_id: str, field: str = "face_embedding") -> list[float] | None:
        record = await self.verifications.find_one({"_id": verification_id}, {field: 1})
        return (record or {}).get(field)

    async def delete(self, verification_id: str) -> bool:
        result = await self.verifications.delete_one({"_id": verification_id})
        return result.deleted_count == 1

    async def list(
        self, *, status: str | None, query: str | None, page: int, page_size: int
    ) -> tuple[list[dict[str, Any]], int]:
        flt: dict[str, Any] = {}
        if status:
            flt["status"] = status
        if query:
            escaped = re.escape(query.lower())
            flt["$or"] = [{"search_text": {"$regex": escaped}}, {"_id": {"$regex": f"^{re.escape(query)}"}}]
        total = await self.verifications.count_documents(flt)
        cursor = (
            self.verifications.find(flt, _NO_EMBEDDING)
            .sort("created_at", DESCENDING)
            .skip((page - 1) * page_size)
            .limit(page_size)
        )
        return await cursor.to_list(length=page_size), total

    # ---- fraud lookups -------------------------------------------------
    async def find_by_id_hash(self, id_hash: str, exclude_id: str) -> list[dict[str, Any]]:
        cursor = self.verifications.find(
            {"id_number_hash": id_hash, "_id": {"$ne": exclude_id}},
            {"status": 1, "face_embedding": 1, "created_at": 1},
        )
        return await cursor.to_list(length=200)

    async def face_candidates(self, exclude_id: str, limit: int = 5000) -> list[dict[str, Any]]:
        # MVP: brute-force cosine search in Python. For large volumes switch to
        # MongoDB Atlas Vector Search ($vectorSearch) on `face_embedding`.
        cursor = (
            self.verifications.find(
                {"_id": {"$ne": exclude_id}, "face_embedding": {"$ne": None}},
                {"status": 1, "id_number_hash": 1, "face_embedding": 1, "created_at": 1},
            )
            .sort("created_at", DESCENDING)
            .limit(limit)
        )
        return await cursor.to_list(length=limit)

    async def count_by_ip_since(self, ip: str, since: datetime, exclude_id: str) -> int:
        return await self.verifications.count_documents(
            {"client.ip": ip, "created_at": {"$gte": since}, "_id": {"$ne": exclude_id}}
        )

    # ---- analytics -----------------------------------------------------
    async def stats_rows(self, since: datetime | None) -> list[dict[str, Any]]:
        flt = {"created_at": {"$gte": since}} if since else {}
        cursor = self.verifications.find(
            flt,
            {
                "status": 1,
                "created_at": 1,
                "processing_ms": 1,
                "decision.confidence": 1,
                "decision.decided_by": 1,
                "fraud.flags.code": 1,
            },
        )
        return await cursor.to_list(length=None)
