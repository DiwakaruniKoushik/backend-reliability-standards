# app/repositories/fmeda_sheet_repo.py
"""Mongo storage for a document's FMEDA form sheet. One sheet per document."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from motor.motor_asyncio import AsyncIOMotorDatabase

COLLECTION = "fmeda_sheets"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class FmedaSheetRepo:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.col = db[COLLECTION]

    async def get(self, document_id: str) -> Optional[dict[str, Any]]:
        doc = await self.col.find_one({"documentId": document_id})
        if doc is None:
            return None
        doc.pop("_id", None)
        return doc

    async def replace(self, document_id: str,
                      sheet: dict[str, Any]) -> dict[str, Any]:
        payload = {**sheet, "documentId": document_id, "updatedAt": _now()}
        await self.col.replace_one({"documentId": document_id}, payload,
                                   upsert=True)
        payload.pop("_id", None)
        return payload
