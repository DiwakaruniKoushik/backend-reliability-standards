# app/services/reliability_document_service.py
"""
Reliability Standards DOCUMENT service -- orchestration for the top-level
document envelope. Sits between the routes (HTTP/auth) and the repo (Mongo).

RESPONSIBILITIES
    1. Own the repo(s). Constructed from a single db handle so that when the
       component layer lands, this service builds BOTH repos from the same
       connection and can cascade (delete a document -> delete its components)
       in one place.
    2. Map repo dicts (camelCase, API-shaped) onto Pydantic models
       (Document / DocumentListItem). The models validate by alias, so the
       camelCase repo dicts construct them directly.
    3. Expose intent-named methods the routes call:
       create / list / get / update / rename / delete.

WHAT IT DOES NOT DO
    No Mongo mechanics (the repo owns those). No auth (the routes own that via
    verify_supabase_token). No engine (documents are just containers; the
    per-component failure-rate compute happens in the component service).

RETURN SHAPE
    Methods return Pydantic models (or None for a miss). Routes declare these as
    response_model; FastAPI serializes them by alias -> camelCase on the wire.

ENVIRONMENT
    Passed through to the repo at creation and never updatable, exactly like the
    three norm axes. Whether it is REQUIRED is decided by DocumentCreate's
    validator (it is, when modes_norm splits), so this layer just forwards it.

CASCADE SCOPE
    A document owns TWO kinds of child rows, and both are purged on delete:
      - its component rows (`reliability_components`)
      - its netlist import records (`netlist_imports`) -- the source files a set
        of those rows was generated from
    Each repo stays single-collection; this service, owning all of them, is the
    one place the cascade is sequenced. A child collection added later must be
    added to delete_document too, or its rows outlive their parent.
"""

from __future__ import annotations

from typing import Optional

from motor.motor_asyncio import AsyncIOMotorDatabase

from app.models.reliability_document import (
    Document,
    DocumentListItem,
    Iec61508Inputs,
)
from app.repositories.netlist_import_repo import NetlistImportRepo
from app.repositories.reliability_component_repo import ReliabilityComponentRepo
from app.repositories.reliability_document_repo import ReliabilityDocumentRepo


class ReliabilityDocumentService:
    def __init__(self, db: AsyncIOMotorDatabase):
        self._db = db
        self._docs = ReliabilityDocumentRepo(db)
        # Owned so delete_document can cascade-purge the doc's component rows.
        # The document service owns both repos precisely so the cascade lives in
        # one place; each repo stays single-collection.
        self._components = ReliabilityComponentRepo(db)
        # Same reasoning for netlist provenance: an import record belongs to a
        # document, so it must not outlive it.
        self._imports = NetlistImportRepo(db)

    # -- create ---------------------------------------------------------------

    async def create_document(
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
    ) -> Document:
        doc = await self._docs.create(
            project_id,
            name,
            base_norm=base_norm,
            operating_norm=operating_norm,
            modes_norm=modes_norm,
            environment=environment,
            analysis_mode=analysis_mode,
            safety_standard=safety_standard,
        )
        return Document.model_validate(doc)

    # -- read -----------------------------------------------------------------

    async def list_documents(self, project_id: str) -> list[DocumentListItem]:
        rows = await self._docs.list_by_project(project_id)
        return [DocumentListItem.model_validate(r) for r in rows]

    async def get_document(self, document_id: str) -> Optional[Document]:
        doc = await self._docs.get(document_id)
        return Document.model_validate(doc) if doc else None

    # -- update ---------------------------------------------------------------

    async def update_document(
        self,
        document_id: str,
        *,
        name: Optional[str] = None,
        status: Optional[str] = None,
    ) -> Optional[Document]:
        doc = await self._docs.update(document_id, name=name, status=status)
        return Document.model_validate(doc) if doc else None

    async def rename_document(
        self, document_id: str, name: str
    ) -> Optional[Document]:
        """Dedicated rename, mirroring HAZOP's /rename endpoint. Same as an
        update with only `name`, but named for the route that calls it."""
        doc = await self._docs.update(document_id, name=name)
        return Document.model_validate(doc) if doc else None

    async def set_iec61508_inputs(
        self, document_id: str, inputs: Iec61508Inputs,
    ) -> Optional[Document]:
        """Store the IEC 61508 SIL-check inputs (feature 19).

        None for an unknown or malformed id. ValueError when the document is
        an ISO 26262 one: the standard is fixed at creation (D19-3), so 61508
        inputs on it would describe a check the document never runs."""
        doc = await self._docs.get(document_id)
        if doc is None:
            return None
        if doc.get("safetyStandard") != "IEC61508":
            raise ValueError(
                "this document follows ISO 26262, so it has no IEC 61508 "
                "system parameters. The safety standard is chosen when the "
                "document is created and cannot be changed.")
        doc = await self._docs.set_iec61508(
            document_id, inputs.model_dump(by_alias=True))
        return Document.model_validate(doc) if doc else None

    # -- delete ---------------------------------------------------------------

    async def delete_document(self, document_id: str) -> bool:
        """Delete a document and cascade-purge its child rows.

        Order: delete the document first; if it did not exist, do not touch the
        children and report False. If it existed, purge every component row AND
        every netlist import record carrying this documentId, so no orphans
        remain. The document repo cannot do this (single-collection); the
        service, owning all three repos, is where the cascade belongs.

        The netlist imports are purged for the same reason as the components:
        an import record is provenance FOR a document's rows, so once the
        document is gone the record describes nothing -- and it is the largest
        child row by far (it holds the file text), so leaving it behind wastes
        the most space of anything here.

        NOTE: this is a best-effort cascade, not a transaction. If a purge failed
        after the document delete, orphan rows could remain -- but they are
        unreachable (their parent is gone) and a later delete of a re-created
        document would not collide (ids differ). A transactional version can wrap
        all of them in a Mongo session later if needed.
        """
        deleted = await self._docs.delete(document_id)
        if not deleted:
            return False
        await self._components.delete_by_document(document_id)
        await self._imports.delete_by_document(document_id)
        return True