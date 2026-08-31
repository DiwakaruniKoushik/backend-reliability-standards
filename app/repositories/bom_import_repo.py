# app/repositories/bom_import_repo.py
"""
Mongo CRUD for the `bom_imports` collection -- the BOM (Bill of Materials)
uploads that Reliability Standards component rows were generated from. Pure
persistence: no parser, no Pydantic, no HTTP. Stores/returns plain dicts
already API-shaped (camelCase envelope keys, string `id`, ISO timestamps),
exactly like NetlistImportRepo and ReliabilityComponentRepo.

STORAGE SHAPE
    {
      _id:            ObjectId,      # exposed as str `id`
      documentId:     str,           # parent document id (string form)
      projectId:      str,           # inherited from the document, not the client
      filename:       str,
      sha256:         str,           # hash of the RAW UPLOADED BYTES
      mapping:        dict,          # confirmed our-field -> their-header map
      statistics:     dict,          # parser output, stored verbatim
      skipped:        list[dict],    #   "
      warnings:       list[str],     #   "
      createdComponentIds: list[str],
      duplicateOf:    str | None,    # earlier import of the same bytes, if any
      createdAt:      datetime,      # returned as .isoformat()
    }
    mapping / statistics / skipped / warnings are VALUES (nested docs and
    arrays), not keys, so the dot-in-key ObjectId-splitting trap does not
    apply. This repo treats them as opaque blobs -- it never introspects them,
    exactly as NetlistImportRepo treats its parser output.

NO UPDATE METHOD, AND NO updatedAt
    An import record is a HISTORICAL FACT, same reasoning as NetlistImportRepo:
    this file, with these bytes, mapped this way, produced these rows. Nothing
    about it can legitimately change afterwards, so there is no update path and
    no updatedAt field to imply one.

NO SEPARATE LIST-ITEM SHAPE
    NetlistImportRepo projects `content` out of list_by_document() because a
    stored netlist body is large and a list view has no use for it. A BomImport
    has no equivalent heavy field -- `mapping` is a small dict, not a file body
    -- so one `_to_api` shape serves get() and list_by_document() alike; there
    is nothing to strip.

INDEX WORTH ADDING (not created here)
    A compound index on {documentId: 1, sha256: 1} would make find_by_hash() a
    lookup rather than a scan. Left out deliberately, matching
    NetlistImportRepo and ReliabilityComponentRepo: index management stays in
    one place rather than being scattered across constructors.

CASCADE
    delete_by_document() lets the SERVICE purge a document's BOM imports when
    the document is deleted, mirroring NetlistImportRepo.delete_by_document.
    This repo owns exactly one collection; the service sequences the cascade.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from bson import ObjectId
from bson.errors import InvalidId
from motor.motor_asyncio import AsyncIOMotorDatabase

COLLECTION = "bom_imports"


class BomImportRepo:
    def __init__(self, db: AsyncIOMotorDatabase):
        self._db = db
        self._col = db[COLLECTION]

    # -- helpers --------------------------------------------------------------

    @staticmethod
    def _oid(import_id: str) -> Optional[ObjectId]:
        """Parse a string id into an ObjectId, or None if malformed (callers map
        None -> 404, matching the component/netlist-import repo convention)."""
        try:
            return ObjectId(import_id)
        except (InvalidId, TypeError):
            return None

    @staticmethod
    def _iso(v: Any) -> Any:
        return v.isoformat() if isinstance(v, datetime) else v

    @classmethod
    def _to_api(cls, doc: dict[str, Any]) -> dict[str, Any]:
        """Mongo document -> API-shaped dict.

        Every field is read with a default so a record written by an earlier
        version of this code (or a partially-written one) still deserializes
        rather than raising -- the same back-compatible posture
        NetlistImportRepo/ReliabilityComponentRepo take."""
        return {
            "id": str(doc["_id"]),
            "documentId": doc.get("documentId", ""),
            "projectId": doc.get("projectId", ""),
            "filename": doc.get("filename", ""),
            "sha256": doc.get("sha256", ""),
            "mapping": dict(doc.get("mapping", {})),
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
        mapping: Optional[dict[str, str]] = None,
        statistics: Optional[dict[str, Any]] = None,
        skipped: Optional[list[dict[str, Any]]] = None,
        warnings: Optional[list[str]] = None,
        created_component_ids: Optional[list[str]] = None,
        duplicate_of: Optional[str] = None,
    ) -> dict[str, Any]:
        """Insert a BOM import record. Written once, after the component rows
        exist, so created_component_ids is complete at insert time and the
        record never needs updating.

        mapping/statistics/skipped/warnings are stored verbatim as the parser
        emitted/consumed them.
        """
        now = datetime.now(timezone.utc)
        to_insert = {
            "documentId": document_id,
            "projectId": project_id,
            "filename": filename,
            "sha256": sha256,
            "mapping": dict(mapping or {}),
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
        """One BOM import. None if the id is malformed/missing."""
        oid = self._oid(import_id)
        if oid is None:
            return None
        doc = await self._col.find_one({"_id": oid})
        return self._to_api(doc) if doc else None

    async def list_by_document(self, document_id: str) -> list[dict[str, Any]]:
        """A document's BOM import history, newest first."""
        cursor = self._col.find({"documentId": document_id}).sort("createdAt", -1)
        docs = await cursor.to_list(length=None)
        return [self._to_api(d) for d in docs]

    async def get_latest_by_document(
        self, document_id: str
    ) -> Optional[dict[str, Any]]:
        """The MOST RECENT BOM import for a document, or None if it has never
        had one.

        "Most recent" is a CONVENIENCE, not a guarantee of correspondence --
        same caveat as NetlistImportRepo.get_latest_by_document: a document may
        have several BOM imports (and netlist imports besides), and the newest
        BOM import is not necessarily the one that produced the CURRENT state
        of any given row (rows can be added, deleted and edited afterwards).
        """
        cursor = self._col.find({"documentId": document_id}).sort("createdAt", -1).limit(1)
        rows = await cursor.to_list(length=1)
        return self._to_api(rows[0]) if rows else None

    async def find_by_hash(
        self, document_id: str, sha256: str
    ) -> Optional[dict[str, Any]]:
        """The EARLIEST import of these exact bytes into this document, or None.

        Earliest rather than latest on purpose, mirroring
        NetlistImportRepo.find_by_hash: `duplicateOf` should point at the
        ORIGINAL import, so a third upload of the same file points at the same
        record the second one did, instead of forming a chain that has to be
        walked to find the first.

        Scoped to the document, not global: the same BOM legitimately imported
        into two different documents is not a duplicate of anything.
        """
        cursor = self._col.find(
            {"documentId": document_id, "sha256": sha256}
        ).sort("createdAt", 1).limit(1)
        rows = await cursor.to_list(length=1)
        return self._to_api(rows[0]) if rows else None

    # -- delete ---------------------------------------------------------------

    async def delete_by_document(self, document_id: str) -> int:
        """Purge all BOM import records for a document (cascade from document
        delete). Returns the number removed."""
        result = await self._col.delete_many({"documentId": document_id})
        return result.deleted_count
