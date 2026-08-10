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


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _empty() -> dict[str, list]:
    """A fresh empty shape, never a shared constant -- a module-level dict
    would hand every malformed-id caller the SAME two list objects, so one
    caller mutating its "empty" result would corrupt what every other caller
    sees for the rest of the process."""
    return {"systemEffects": [], "safetyMeasures": []}


class EffectsRepo:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.col = db[COLLECTION]

    @staticmethod
    def _oid(value: Optional[str]) -> Optional[ObjectId]:
        # ObjectId(None) does NOT raise -- bson's contract for a None argument
        # is "generate a fresh id", not "signal absence". Left unguarded, a
        # missing id would silently address a random, almost-certainly-empty
        # document instead of hitting the None branch below.
        if not value:
            return None
        try:
            return ObjectId(value)
        except (InvalidId, TypeError):
            return None

    async def get(self, document_id: str) -> dict[str, Any]:
        oid = self._oid(document_id)
        if oid is None:
            return _empty()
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
            return _empty()
        payload = {
            "systemEffects": effects.get("systemEffects") or [],
            "safetyMeasures": effects.get("safetyMeasures") or [],
        }
        # No upsert: a document_id that matches nothing must not invent a
        # reliability_documents record containing only _id/effects/updatedAt --
        # every real document also carries projectId/name/status/baseNorm.
        # Matches reliability_document_repo.update()'s matched_count check.
        result = await self.col.update_one(
            {"_id": oid},
            {"$set": {"effects": payload, "updatedAt": _now()}},
        )
        if result.matched_count == 0:
            return _empty()
        return payload
