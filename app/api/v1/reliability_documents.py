# app/api/v1/reliability_documents.py
"""
Reliability Standards DOCUMENT routes (API v1).

Thin HTTP layer over ReliabilityDocumentService. Every route requires a valid
Supabase token (verify_supabase_token). Project access is NOT re-checked here:
it is enforced upstream (the Next.js /api/projects layer + collaboration
backend), so these feature routes verify the token and trust the projectId in
the path -- identical to the HAZOP backend.

PREFIX
    The router carries no internal prefix; main.py mounts it at "/api/v1".
    So the full paths are:
        POST   /api/v1/projects/{project_id}/reliability-standards
        GET    /api/v1/projects/{project_id}/reliability-standards
        GET    /api/v1/reliability-standards/{document_id}
        PATCH  /api/v1/reliability-standards/{document_id}
        PATCH  /api/v1/reliability-standards/{document_id}/rename
        PUT    /api/v1/reliability-standards/{document_id}/iec61508
        DELETE /api/v1/reliability-standards/{document_id}
    This mirrors HAZOP: create/list are project-scoped; get/update/rename/delete
    key off the document id alone.

RESPONSES
    Return the Pydantic models directly; FastAPI serializes them by alias
    (camelCase) via response_model. A missing/malformed document id -> 404.
"""

from __future__ import annotations

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status

from app.deps import get_reliability_document_service, verify_supabase_token
from app.models.reliability_document import (
    Document,
    DocumentCreate,
    DocumentListItem,
    DocumentRename,
    DocumentUpdate,
    Iec61508Inputs,
)
from app.services.reliability_document_service import ReliabilityDocumentService

logger = logging.getLogger(__name__)

router = APIRouter(tags=["reliability-standards"])


# -- create -------------------------------------------------------------------

@router.post(
    "/projects/{project_id}/reliability-standards",
    response_model=Document,
    status_code=status.HTTP_201_CREATED,
)
async def create_document(
    project_id: str,
    body: DocumentCreate,
    user: Annotated[dict, Depends(verify_supabase_token)],
    svc: Annotated[ReliabilityDocumentService, Depends(get_reliability_document_service)],
) -> Document:
    logger.info(
        f"🔵 [RELIABILITY-STD] POST /projects/{project_id}/reliability-standards "
        f"- User: {user['email']}, Name: {body.name}"
    )
    return await svc.create_document(
        project_id,
        body.name,
        base_norm=body.base_norm.value,
        operating_norm=body.operating_norm.value,
        modes_norm=body.modes_norm.value,
        environment=body.environment,
        analysis_mode=body.analysis_mode,
        safety_standard=body.safety_standard,
    )


# -- list ---------------------------------------------------------------------

@router.get(
    "/projects/{project_id}/reliability-standards",
    response_model=list[DocumentListItem],
)
async def list_documents(
    project_id: str,
    user: Annotated[dict, Depends(verify_supabase_token)],
    svc: Annotated[ReliabilityDocumentService, Depends(get_reliability_document_service)],
) -> list[DocumentListItem]:
    logger.info(
        f"📋 [RELIABILITY-STD] GET /projects/{project_id}/reliability-standards "
        f"- User: {user['email']}"
    )
    return await svc.list_documents(project_id)


# -- get ----------------------------------------------------------------------

@router.get(
    "/reliability-standards/{document_id}",
    response_model=Document,
)
async def get_document(
    document_id: str,
    user: Annotated[dict, Depends(verify_supabase_token)],
    svc: Annotated[ReliabilityDocumentService, Depends(get_reliability_document_service)],
) -> Document:
    logger.info(
        f"📋 [RELIABILITY-STD] GET /reliability-standards/{document_id} "
        f"- User: {user['email']}"
    )
    doc = await svc.get_document(document_id)
    if doc is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Document not found"
        )
    return doc


# -- update (name and/or status) ---------------------------------------------

@router.patch(
    "/reliability-standards/{document_id}",
    response_model=Document,
)
async def update_document(
    document_id: str,
    body: DocumentUpdate,
    user: Annotated[dict, Depends(verify_supabase_token)],
    svc: Annotated[ReliabilityDocumentService, Depends(get_reliability_document_service)],
) -> Document:
    logger.info(
        f"🔵 [RELIABILITY-STD] PATCH /reliability-standards/{document_id} "
        f"- User: {user['email']}"
    )
    status_value = body.status.value if body.status is not None else None
    doc = await svc.update_document(document_id, name=body.name, status=status_value)
    if doc is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Document not found"
        )
    return doc


# -- rename (dedicated, mirrors HAZOP) ---------------------------------------

@router.patch(
    "/reliability-standards/{document_id}/rename",
    response_model=Document,
)
async def rename_document(
    document_id: str,
    body: DocumentRename,
    user: Annotated[dict, Depends(verify_supabase_token)],
    svc: Annotated[ReliabilityDocumentService, Depends(get_reliability_document_service)],
) -> Document:
    logger.info(
        f"🔵 [RELIABILITY-STD] PATCH /reliability-standards/{document_id}/rename "
        f"- User: {user['email']}, Name: {body.name}"
    )
    doc = await svc.rename_document(document_id, body.name)
    if doc is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Document not found"
        )
    return doc


# -- IEC 61508 system parameters (feature 19) ---------------------------------

@router.put(
    "/reliability-standards/{document_id}/iec61508",
    response_model=Document,
)
async def set_iec61508_inputs(
    document_id: str,
    body: Iec61508Inputs,
    user: Annotated[dict, Depends(verify_supabase_token)],
    svc: Annotated[ReliabilityDocumentService, Depends(get_reliability_document_service)],
) -> Document:
    """Store the element type, HFT and target SIL the IEC 61508 metrics are
    judged against. Ranges are validated by Iec61508Inputs (422). 404 for an
    unknown or malformed id; 422 on an ISO 26262 document, whose standard is
    fixed at creation."""
    logger.info(
        f"🔵 [RELIABILITY-STD] PUT /reliability-standards/{document_id}/iec61508 "
        f"- User: {user['email']}"
    )
    try:
        doc = await svc.set_iec61508_inputs(document_id, body)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    if doc is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Document not found"
        )
    return doc


# -- delete -------------------------------------------------------------------

@router.delete("/reliability-standards/{document_id}")
async def delete_document(
    document_id: str,
    user: Annotated[dict, Depends(verify_supabase_token)],
    svc: Annotated[ReliabilityDocumentService, Depends(get_reliability_document_service)],
) -> dict:
    logger.info(
        f"🔴 [RELIABILITY-STD] DELETE /reliability-standards/{document_id} "
        f"- User: {user['email']}"
    )
    deleted = await svc.delete_document(document_id)
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Document not found"
        )
    return {"success": True, "message": "Document deleted"}