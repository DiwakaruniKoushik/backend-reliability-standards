# app/repositories/gerber_import_repo.py
"""
Mongo CRUD for the `gerber_imports` collection -- the Gerber (X2/X3 assembly-
data) uploads that Reliability Standards component rows were generated from.
Pure persistence: no parser, no Pydantic, no HTTP. Stores/returns plain dicts
already API-shaped (camelCase envelope keys, string `id`, ISO timestamps),
exactly like BomImportRepo and NetlistImportRepo.

STORAGE SHAPE
    {
      _id:            ObjectId,      # exposed as str `id`
      documentId:     str,           # parent document id (string form)
      projectId:      str,           # inherited from the document, not the client
      filename:       str,
      sha256:         str,           # hash of the RAW UPLOADED BYTES
      statistics:     dict,          # parser output, stored verbatim
      skipped:        list[dict],    #   "
      warnings:       list[str],     #   "
      createdComponentIds: list[str],
      duplicateOf:    str | None,    # earlier import of the same bytes, if any
      createdAt:      datetime,      # returned as .isoformat()
    }
    Unlike BomImportRepo there is no `mapping` field: a Gerber's component
    attributes are self-describing, so there is no confirmed column mapping to
    keep (see models/gerber_import.py). statistics/skipped/warnings are opaque
    blobs this repo never introspects.

NO UPDATE METHOD, AND NO updatedAt
    An import record is a HISTORICAL FACT, same reasoning as BomImportRepo:
    this file, with these bytes, produced these rows. Nothing about it can
    legitimately change afterwards, so there is no update path.

CASCADE
    delete_by_document() lets the SERVICE purge a document's Gerber imports when
    the document is deleted, mirroring BomImportRepo.delete_by_document.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from bson import ObjectId
from bson.errors import InvalidId
from motor.motor_asyncio import AsyncIOMotorDatabase

COLLECTION = "gerber_imports"


class GerberImportRepo:
    def __init__(self, db: AsyncIOMotorDatabase):
        self._db = db
        self._col = db[COLLECTION]

    # -- helpers --------------------------------------------------------------

    @staticmethod
    def _oid(import_id: str) -> Optional[ObjectId]:
        try:
            return ObjectId(import_id)
        except (InvalidId, TypeError):
            return None

    @staticmethod
    def _iso(v: Any) -> Any:
        return v.isoformat() if isinstance(v, datetime) else v

    @classmethod
    def _to_api(cls, doc: dict[str, Any]) -> dict[str, Any]:
        """Mongo document -> API-shaped dict. Every field is read with a default
        so a record written by an earlier version still deserializes."""
        return {
            "id": str(doc["_id"]),
            "documentId": doc.get("documentId", ""),
            "projectId": doc.get("projectId", ""),
            "filename": doc.get("filename", ""),
            "sha256": doc.get("sha256", ""),
            "statistics": doc.get("statistics", {}),
            "skipped": list(doc.get("skipped", [])),
            "warnings": list(doc.get("warnings", [])),
            "createdComponentIds": list(doc.get("createdComponentIds", [])),
            "duplicateOf": doc.get("duplicateOf"),
            "createdAt": cls._iso(doc.get("createdAt")),
        }

    # -- create ---------------------------------------------------------------

    async def create(
        self,
        *,
        document_id: str,
        project_id: str,
        filename: str,
        sha256: str,
        statistics: Optional[dict[str, Any]] = None,
        skipped: Optional[list[dict[str, Any]]] = None,
        warnings: Optional[list[str]] = None,
        created_component_ids: Optional[list[str]] = None,
        duplicate_of: Optional[str] = None,
    ) -> dict[str, Any]:
        """Insert a Gerber import record. Written once, after the component rows
        exist, so created_component_ids is complete at insert time."""
        now = datetime.now(timezone.utc)
        to_insert = {
            "documentId": document_id,
            "projectId": project_id,
            "filename": filename,
            "sha256": sha256,
            "statistics": statistics or {},
            "skipped": skipped or [],
            "warnings": warnings or [],
            "createdComponentIds": list(created_component_ids or []),
            "duplicateOf": duplicate_of,
            "createdAt": now,
        }
        result = await self._col.insert_one(to_insert)
        to_insert["_id"] = result.inserted_id
        return self._to_api(to_insert)

    # -- read -----------------------------------------------------------------

    async def get(self, import_id: str) -> Optional[dict[str, Any]]:
        oid = self._oid(import_id)
        if oid is None:
            return None
        doc = await self._col.find_one({"_id": oid})
        return self._to_api(doc) if doc else None

    async def list_by_document(self, document_id: str) -> list[dict[str, Any]]:
        cursor = self._col.find({"documentId": document_id}).sort("createdAt", -1)
        docs = await cursor.to_list(length=None)
        return [self._to_api(d) for d in docs]

    async def find_by_hash(
        self, document_id: str, sha256: str
    ) -> Optional[dict[str, Any]]:
        """The EARLIEST import of these exact bytes into this document, or None
        -- scoped to the document, mirroring BomImportRepo.find_by_hash."""
        cursor = self._col.find(
            {"documentId": document_id, "sha256": sha256}
        ).sort("createdAt", 1).limit(1)
        rows = await cursor.to_list(length=1)
        return self._to_api(rows[0]) if rows else None

    # -- delete ---------------------------------------------------------------

    async def delete_by_document(self, document_id: str) -> int:
        result = await self._col.delete_many({"documentId": document_id})
        return result.deleted_count
