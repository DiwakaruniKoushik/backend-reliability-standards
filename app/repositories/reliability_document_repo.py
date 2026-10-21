# app/repositories/reliability_document_repo.py
"""
Mongo CRUD for the `reliability_documents` collection -- the top-level
"Reliability Standards" document envelope. Pure persistence: no engine, no
Pydantic, no HTTP. Takes/returns plain dicts already shaped for the API
(camelCase keys, `id` as a string, timestamps as ISO strings). The service
layer wraps these into Pydantic models; the routes never touch Mongo directly.

WHY A REPO (not inline in the service)
    Mirrors the SLIKWORKS fleet's repo/service split. The service orchestrates
    (auth context, model mapping, calling the engine for component rows); the
    repo does storage mechanics only. Swapping storage later touches one file.

STORAGE SHAPE (Option A: camelCase end-to-end, matching HAZOP documents)
    {
      _id:         ObjectId,          # Mongo identity; exposed as str `id`
      projectId:   str,               # trusted from the path (access checked upstream)
      name:        str,
      status:      "draft"|"in_progress"|"in_review"|"completed",
      version:     int,               # starts at 1
      baseNorm:    str,               # immutable, chosen at creation
      operatingNorm: str,             # immutable
      modesNorm:   str,               # immutable
      environment: str | None,        # immutable; "E1"|"E2"|"E3" (IEC 61709 Table 1)
      analysisMode: str,              # immutable; "simulation"|"standards", default "simulation"
      safetyStandard: str,            # immutable; "ISO26262"|"IEC61508", default "ISO26262"
      iec61508:    dict | None,       # {elementType, hft, targetSil}; IEC 61508 only, None until set
      createdAt:   datetime (BSON),   # returned as .isoformat() string
      updatedAt:   datetime (BSON),
    }
    `name` is a value, never a key, so the dot-in-key ObjectId-splitting trap
    (F-1.3 -> nested) does not apply here. Identity is a Mongo ObjectId.

ENVIRONMENT
    Stored alongside the norms and, like them, written ONCE at create and never
    touched by update() -- it selects the Annex A failure-mode column for every
    component in the document, so changing it would silently invalidate every
    stored mode split. Documents written before the modes axis have no
    `environment` key and read back as None (NOT defaulted to "E1": a default
    would assert a mission profile the document never declared).

COLLECTION
    reliability_documents  (namespaced so it never collides with the RBD
    feature's collections or HAZOP's `hazops`).
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from bson import ObjectId
from bson.errors import InvalidId
from motor.motor_asyncio import AsyncIOMotorDatabase

COLLECTION = "reliability_documents"


class ReliabilityDocumentRepo:
    def __init__(self, db: AsyncIOMotorDatabase):
        self._db = db
        self._col = db[COLLECTION]

    # -- helpers --------------------------------------------------------------

    @staticmethod
    def _oid(document_id: str) -> Optional[ObjectId]:
        """Parse a string id into an ObjectId, or None if malformed.

        A malformed id is treated as 'not found' by callers (the route maps a
        None get() to 404) rather than raising -- matches how the collaboration
        backend guards ObjectId(...) with try/except and returns 404/400.
        """
        try:
            return ObjectId(document_id)
        except (InvalidId, TypeError):
            return None

    @staticmethod
    def _to_api(doc: dict[str, Any]) -> dict[str, Any]:
        """Mongo document -> API-shaped dict (string id, ISO timestamps)."""
        def _iso(v: Any) -> Any:
            if isinstance(v, datetime):
                return v.isoformat()
            return v

        return {
            "id": str(doc["_id"]),
            "projectId": doc.get("projectId", ""),
            "name": doc.get("name", ""),
            "status": doc.get("status", "draft"),
            "version": doc.get("version", 1),
            # Norms default for documents created before the multi-norm change.
            "baseNorm": doc.get("baseNorm", "Custom"),
            "operatingNorm": doc.get("operatingNorm", "IEC61709"),
            "modesNorm": doc.get("modesNorm", "Custom"),
            # Environment has NO default: a document written before the modes
            # axis never declared a mission profile, and inventing one would let
            # a mode split be computed against an assumption the user never made.
            "environment": doc.get("environment"),
            # Unlike environment, this DOES default: a document written before
            # this field existed only ever had one path -- simulation -- so
            # reading it back as "simulation" states a fact, not a guess.
            "analysisMode": doc.get("analysisMode", "simulation"),
            # Same reasoning (feature 19): every document written before the
            # field existed was an ISO 26262 one, so the default is a fact.
            "safetyStandard": doc.get("safetyStandard", "ISO26262"),
            # The IEC 61508 SIL-check inputs; None until the first Metrics
            # visit sets them (and always on an ISO 26262 document).
            "iec61508": doc.get("iec61508"),
            "createdAt": _iso(doc.get("createdAt")),
            "updatedAt": _iso(doc.get("updatedAt")),
        }

    # -- create ---------------------------------------------------------------

    async def create(
        self,
        project_id: str,
        name: str,
        *,
        base_norm: str = "Custom",
        operating_norm: str = "IEC61709",
        modes_norm: str = "Custom",
        environment: Optional[str] = None,
        analysis_mode: str = "simulation",
        safety_standard: str = "ISO26262",
    ) -> dict[str, Any]:
        """Insert a new document in `draft`, version 1, with its (immutable)
        norm axes, environment, analysis mode and safety standard. Returns the
        API dict."""
        now = datetime.now(timezone.utc)
        to_insert = {
            "projectId": project_id,
            "name": name,
            "status": "draft",
            "version": 1,
            "baseNorm": base_norm,
            "operatingNorm": operating_norm,
            "modesNorm": modes_norm,
            "environment": environment,
            "analysisMode": analysis_mode,
            "safetyStandard": safety_standard,
            "iec61508": None,
            "createdAt": now,
            "updatedAt": now,
        }
        result = await self._col.insert_one(to_insert)
        to_insert["_id"] = result.inserted_id
        return self._to_api(to_insert)

    # -- read -----------------------------------------------------------------

    async def list_by_project(self, project_id: str) -> list[dict[str, Any]]:
        """All documents in a project, newest first. Lightweight list rows."""
        cursor = self._col.find({"projectId": project_id}).sort("updatedAt", -1)
        docs = await cursor.to_list(length=None)
        return [self._to_api(d) for d in docs]

    async def get(self, document_id: str) -> Optional[dict[str, Any]]:
        """One document by id, or None (malformed id also -> None)."""
        oid = self._oid(document_id)
        if oid is None:
            return None
        doc = await self._col.find_one({"_id": oid})
        return self._to_api(doc) if doc else None

    # -- update ---------------------------------------------------------------

    async def update(
        self,
        document_id: str,
        *,
        name: Optional[str] = None,
        status: Optional[str] = None,
    ) -> Optional[dict[str, Any]]:
        """Partial metadata update (name and/or status). Bumps updatedAt.

        Deliberately CANNOT change the norms or the environment: both are chosen
        at creation and immutable, because every stored breakdown (norms) and
        every stored mode split (environment) was computed against them.

        Returns the updated API dict, or None if the id is malformed / missing.
        A call with nothing to set still refreshes updatedAt (harmless no-op
        touch), matching how the frontend rename/status flows expect a fresh doc
        back.
        """
        oid = self._oid(document_id)
        if oid is None:
            return None

        set_fields: dict[str, Any] = {"updatedAt": datetime.now(timezone.utc)}
        if name is not None:
            set_fields["name"] = name
        if status is not None:
            set_fields["status"] = status

        result = await self._col.update_one({"_id": oid}, {"$set": set_fields})
        if result.matched_count == 0:
            return None
        return await self.get(document_id)

    async def set_iec61508(
        self, document_id: str, inputs: dict[str, Any],
    ) -> Optional[dict[str, Any]]:
        """Store the IEC 61508 SIL-check inputs ({elementType, hft,
        targetSil}, already validated) and bump updatedAt.

        Only the inputs are stored: the SFF and the verdict are computed on
        every read, so they cannot go stale. Whether the document is an IEC
        61508 one is the caller's check; this is storage only. Returns the
        updated API dict, or None if the id is malformed / missing."""
        oid = self._oid(document_id)
        if oid is None:
            return None
        result = await self._col.update_one(
            {"_id": oid},
            {"$set": {"iec61508": inputs,
                      "updatedAt": datetime.now(timezone.utc)}})
        if result.matched_count == 0:
            return None
        return await self.get(document_id)

    # -- delete ---------------------------------------------------------------

    async def delete(self, document_id: str) -> bool:
        """Delete by id. Returns True if a document was removed.

        NOTE: component rows belonging to this document are deleted by the
        SERVICE (which owns both repos), not here -- this repo only knows the
        documents collection. Keeps each repo single-collection.
        """
        oid = self._oid(document_id)
        if oid is None:
            return False
        result = await self._col.delete_one({"_id": oid})
        return result.deleted_count > 0