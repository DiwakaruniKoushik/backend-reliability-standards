# app/repositories/netlist_import_repo.py
"""
Mongo CRUD for the `netlist_imports` collection -- the source files that
Reliability Standards component rows were generated from. Pure persistence: no
parser, no Pydantic, no HTTP. Stores/returns plain dicts already API-shaped
(camelCase envelope keys, string `id`, ISO timestamps), exactly like
ReliabilityComponentRepo.

STORAGE SHAPE
    {
      _id:            ObjectId,      # exposed as str `id`
      documentId:     str,           # parent document id (string form)
      projectId:      str,           # inherited from the document, not the client
      filename:       str,
      content:        str,           # original decoded netlist text
      contentSha256:  str,           # hash of the RAW BYTES (pre-decode)
      encoding:       str,           # "utf-8" | "latin-1" -- which decode ran
      sizeBytes:      int,
      importedBy:     str,
      statistics:     dict,          # parser output, stored verbatim
      skipped:        list[dict],    #   "
      warnings:       list[str],     #   "
      createdComponentIds: list[str],
      duplicateOf:    str | None,    # earlier import of the same bytes, if any
      createdAt:      datetime,      # returned as .isoformat()
    }
    statistics / skipped / warnings are VALUES (nested docs and arrays), not keys,
    so the dot-in-key ObjectId-splitting trap does not apply. This repo treats
    them as opaque blobs -- it never introspects them, exactly as the component
    repo treats `request` / `breakdown`.

NO UPDATE METHOD, AND NO updatedAt
    An import record is a HISTORICAL FACT: this file, with these bytes, was
    imported by this user at this time and produced these rows. Nothing about it
    can legitimately change afterwards, so there is no update path and no
    updatedAt field to imply one. The whole record is written in a single insert
    once the component rows exist and their ids are known.

CONTENT IS PROJECTED OUT OF LISTS
    list_by_document() explicitly excludes `content`. A document with a dozen
    imports would otherwise return a dozen full netlists just to render a list of
    filenames and dates. The body is fetched only by get(), when a caller has
    actually asked for that one import.

INDEX WORTH ADDING (not created here)
    A compound index on {documentId: 1, contentSha256: 1} would make
    find_by_hash() a lookup rather than a scan. Left out deliberately: this repo
    creates no indexes, matching ReliabilityComponentRepo, so index management
    stays in one place rather than being scattered across constructors.

CASCADE
    delete_by_document() lets the SERVICE purge a document's imports when the
    document is deleted, mirroring ReliabilityComponentRepo.delete_by_document.
    This repo owns exactly one collection; the service sequences the cascade.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from bson import ObjectId
from bson.errors import InvalidId
from motor.motor_asyncio import AsyncIOMotorDatabase

COLLECTION = "netlist_imports"


class NetlistImportRepo:
    def __init__(self, db: AsyncIOMotorDatabase):
        self._db = db
        self._col = db[COLLECTION]

    # -- helpers --------------------------------------------------------------

    @staticmethod
    def _oid(import_id: str) -> Optional[ObjectId]:
        """Parse a string id into an ObjectId, or None if malformed (callers map
        None -> 404, matching the component/document repo convention)."""
        try:
            return ObjectId(import_id)
        except (InvalidId, TypeError):
            return None

    @staticmethod
    def _iso(v: Any) -> Any:
        return v.isoformat() if isinstance(v, datetime) else v

    @classmethod
    def _common(cls, doc: dict[str, Any]) -> dict[str, Any]:
        """The fields shared by the full and list-item API shapes.

        Every field is read with a default so a record written by an earlier
        version of this code (or a partially-written one) still deserializes
        rather than raising -- the same back-compatible posture the component
        repo's _to_api takes.
        """
        return {
            "id": str(doc["_id"]),
            "documentId": doc.get("documentId", ""),
            "filename": doc.get("filename", ""),
            "contentSha256": doc.get("contentSha256", ""),
            # Defaults to utf-8: records predating the field can only have come
            # from the UTF-8 path, since the latin-1 fallback is what prompted
            # recording it in the first place.
            "encoding": doc.get("encoding", "utf-8"),
            "sizeBytes": int(doc.get("sizeBytes", 0)),
            "importedBy": doc.get("importedBy", ""),
            "statistics": doc.get("statistics", {}),
            "createdComponentIds": list(doc.get("createdComponentIds", [])),
            "duplicateOf": doc.get("duplicateOf"),
            "createdAt": cls._iso(doc.get("createdAt")),
        }

    @classmethod
    def _to_api(cls, doc: dict[str, Any]) -> dict[str, Any]:
        """Mongo document -> full API-shaped dict, INCLUDING the file text."""
        out = cls._common(doc)
        out.update({
            "projectId": doc.get("projectId", ""),
            "content": doc.get("content", ""),
            "skipped": list(doc.get("skipped", [])),
            "warnings": list(doc.get("warnings", [])),
        })
        return out

    @classmethod
    def _to_list_api(cls, doc: dict[str, Any]) -> dict[str, Any]:
        """Mongo document -> list-item API dict, WITHOUT the file text.

        Deliberately a separate shape rather than _to_api with the content
        blanked: returning content="" would be a lie (the record does have
        content), and a caller could not tell an empty netlist from an omitted
        one.
        """
        return cls._common(doc)

    # -- create ---------------------------------------------------------------

    async def create(
        self,
        *,
        document_id: str,
        project_id: str,
        filename: str,
        content: str,
        content_sha256: str,
        encoding: str,
        size_bytes: int,
        imported_by: str,
        statistics: Optional[dict[str, Any]] = None,
        skipped: Optional[list[dict[str, Any]]] = None,
        warnings: Optional[list[str]] = None,
        created_component_ids: Optional[list[str]] = None,
        duplicate_of: Optional[str] = None,
    ) -> dict[str, Any]:
        """Insert an import record. Written once, after the component rows exist,
        so created_component_ids is complete at insert time and the record never
        needs updating.

        statistics / skipped / warnings are stored verbatim as the parser emitted
        them. `content` is the ORIGINAL decoded text, not the preprocessed form --
        preprocessing is deterministic and therefore re-derivable.
        """
        now = datetime.now(timezone.utc)
        to_insert = {
            "documentId": document_id,
            "projectId": project_id,
            "filename": filename,
            "content": content,
            "contentSha256": content_sha256,
            "encoding": encoding,
            "sizeBytes": int(size_bytes),
            "importedBy": imported_by,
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
        """One import, WITH its file text. None if the id is malformed/missing."""
        oid = self._oid(import_id)
        if oid is None:
            return None
        doc = await self._col.find_one({"_id": oid})
        return self._to_api(doc) if doc else None

    async def list_by_document(self, document_id: str) -> list[dict[str, Any]]:
        """A document's import history, newest first, WITHOUT file bodies.

        `content` is projected out at the database rather than dropped in Python,
        so the bytes never cross the wire from Mongo either.
        """
        cursor = self._col.find(
            {"documentId": document_id}, {"content": 0}
        ).sort("createdAt", -1)
        docs = await cursor.to_list(length=None)
        return [self._to_list_api(d) for d in docs]

    async def get_latest_by_document(
        self, document_id: str
    ) -> Optional[dict[str, Any]]:
        """The MOST RECENT import for a document, WITH its file text. None if the
        document has never had one.

        Exists for consumers that hold a documentId and want the netlist itself in
        one call -- another backend fetching the source file, rather than a UI
        rendering an import history. list_by_document() deliberately omits bodies,
        so without this such a caller has to list, pick, then get.

        "Most recent" is a CONVENIENCE, not a guarantee of correspondence: a
        document may have several imports, and the newest one is not necessarily
        the one the current component rows came from (rows can be added, deleted
        and edited after an import, and a later import does not replace earlier
        rows). A caller needing the netlist that actually produced a given set of
        rows cannot get that from here -- that needs the forward link from the
        component, which is not stored yet.
        """
        cursor = self._col.find({"documentId": document_id}).sort("createdAt", -1).limit(1)
        rows = await cursor.to_list(length=1)
        return self._to_api(rows[0]) if rows else None

    async def find_by_hash(
        self, document_id: str, content_sha256: str
    ) -> Optional[dict[str, Any]]:
        """The EARLIEST import of these exact bytes into this document, or None.

        Earliest rather than latest on purpose: `duplicateOf` should point at the
        ORIGINAL import, so that a third upload of the same file points at the
        same record the second one did, instead of forming a chain that has to be
        walked to find the first.

        Scoped to the document, not global: the same netlist legitimately imported
        into two different documents is not a duplicate of anything.

        Projects out `content` -- the caller only needs the id and metadata to
        raise a warning, and the body would be the payload of a file we already
        know matches byte-for-byte.
        """
        cursor = self._col.find(
            {"documentId": document_id, "contentSha256": content_sha256},
            {"content": 0},
        ).sort("createdAt", 1).limit(1)
        rows = await cursor.to_list(length=1)
        return self._to_list_api(rows[0]) if rows else None

    # -- delete ---------------------------------------------------------------

    async def delete_by_document(self, document_id: str) -> int:
        """Purge all import records for a document (cascade from document
        delete). Returns the number removed."""
        result = await self._col.delete_many({"documentId": document_id})
        return result.deleted_count