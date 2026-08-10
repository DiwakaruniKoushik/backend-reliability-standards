# app/repositories/effects_repo.py
"""
Mongo access for a document's system effects and safety measures.

Stored as one subdocument on the reliability_standards document. Replace, never
merge: the editor owns the whole list and a merge would make deletion
impossible.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from bson import ObjectId
from bson.errors import InvalidId
from motor.motor_asyncio import AsyncIOMotorDatabase

COLLECTION = "reliability_documents"
EMPTY: dict[str, list] = {"systemEffects": [], "safetyMeasures": []}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class EffectsRepo:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.col = db[COLLECTION]

    @staticmethod
    def _oid(value: str) -> Optional[ObjectId]:
        try:
            return ObjectId(value)
        except (InvalidId, TypeError):
            return None

    async def get(self, document_id: str) -> dict[str, Any]:
        oid = self._oid(document_id)
        if oid is None:
            return dict(EMPTY)
        doc = await self.col.find_one({"_id": oid}, {"effects": 1})
        effects = (doc or {}).get("effects") or {}
        return {
            "systemEffects": effects.get("systemEffects") or [],
            "safetyMeasures": effects.get("safetyMeasures") or [],
        }

    async def replace(self, document_id: str,
                      effects: dict[str, Any]) -> dict[str, Any]:
        oid = self._oid(document_id)
        if oid is None:
            return dict(EMPTY)
        payload = {
            "systemEffects": effects.get("systemEffects") or [],
            "safetyMeasures": effects.get("safetyMeasures") or [],
        }
        await self.col.update_one(
            {"_id": oid},
            {"$set": {"effects": payload, "updatedAt": _now()}},
            upsert=True,
        )
        return payload
