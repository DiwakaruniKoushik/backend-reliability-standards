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
"""

from __future__ import annotations

from typing import Optional

from motor.motor_asyncio import AsyncIOMotorDatabase

from app.models.reliability_document import Document, DocumentListItem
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
    ) -> Document:
        doc = await self._docs.create(
            project_id,
            name,
            base_norm=base_norm,
            operating_norm=operating_norm,
            modes_norm=modes_norm,
            environment=environment,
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

    # -- delete ---------------------------------------------------------------

    async def delete_document(self, document_id: str) -> bool:
        """Delete a document and cascade-purge its component rows.

        Order: delete the document first; if it did not exist, do not touch
        components and report False. If it existed, purge every component row
        with this documentId so no orphans remain. The document repo cannot do
        this (single-collection); the service, owning both repos, is where the
        cascade belongs.

        NOTE: this is a best-effort cascade, not a transaction. If the component
        purge failed after the document delete, orphan rows could remain -- but
        they are unreachable (their parent is gone) and a later delete of a
        re-created document would not collide (ids differ). A transactional
        version can wrap both in a Mongo session later if needed.
        """
        deleted = await self._docs.delete(document_id)
        if not deleted:
            return False
        await self._components.delete_by_document(document_id)
        return True