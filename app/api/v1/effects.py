# app/api/v1/effects.py
"""
System effects and safety measures for a reliability-standards document.

These are the two lists the FMEDA form sheet is judged against, and neither can
be derived from a netlist. They arrive by one of three routes: imported from the
project's FMEA, extracted from an uploaded image, or typed in.
"""

from __future__ import annotations

import logging
import uuid
from typing import Annotated, Any

from bson import ObjectId
from bson.errors import InvalidId
from fastapi import APIRouter, Depends, HTTPException

from app.deps import get_db, verify_supabase_token
from app.models.effects import EffectsData
from app.repositories.effects_repo import EffectsRepo

logger = logging.getLogger(__name__)
router = APIRouter()


@router.get("/reliability-standards/{document_id}/effects")
async def get_effects(
    document_id: str,
    user: Annotated[dict, Depends(verify_supabase_token)],
    db=Depends(get_db),
) -> dict[str, Any]:
    return await EffectsRepo(db).get(document_id)


@router.put("/reliability-standards/{document_id}/effects")
async def put_effects(
    document_id: str,
    data: EffectsData,
    user: Annotated[dict, Depends(verify_supabase_token)],
    db=Depends(get_db),
) -> dict[str, Any]:
    """Replace both lists. The editor owns them wholesale, so a merge would
    make deleting an entry impossible.

    EffectsRepo.replace() no longer upserts (Task 1 review): a write against a
    document_id that is malformed OR simply matches nothing comes back as the
    exact same {[], []} shape as a legitimate write of two empty lists, so the
    caller cannot tell "saved" from "silently discarded" apart. Check
    existence first so either case is a 404 instead of a 200 that lied.
    """
    try:
        oid = ObjectId(document_id)
    except (InvalidId, TypeError):
        raise HTTPException(404, "unknown document")

    exists = await db.reliability_documents.find_one({"_id": oid}, {"_id": 1})
    if exists is None:
        raise HTTPException(404, "unknown document")

    return await EffectsRepo(db).replace(document_id, data.model_dump(by_alias=True))


@router.get("/reliability-standards/{document_id}/effects/from-fmea")
async def effects_from_fmea(
    document_id: str,
    user: Annotated[dict, Depends(verify_supabase_token)],
    db=Depends(get_db),
) -> dict[str, Any]:
    """The project's FMEA system effects, offered for import.

    Reads the shared `analyses` collection directly. Every SLIKWORKS backend
    points at one database and slikworks-fmeda-backend sources its effects the
    same way; an HTTP hop would add a failure mode for data already local.

    Returns an empty list rather than an error when the project has no FMEA --
    that is a normal state, not a fault.
    """
    try:
        oid = ObjectId(document_id)
    except (InvalidId, TypeError):
        return {"systemEffects": []}

    doc = await db.reliability_documents.find_one({"_id": oid}, {"projectId": 1})
    project_id = (doc or {}).get("projectId")
    if not project_id:
        return {"systemEffects": []}

    # FMEA stores projectId as a string in some documents and an ObjectId in
    # others -- and reliability_documents' own projectId can be stored as
    # either type too, so which side is which cannot be assumed. Normalize to
    # the string form first (str() is a no-op if project_id already is one)
    # and derive the ObjectId form from THAT, so both candidates are produced
    # regardless of which type this document's projectId happens to be.
    project_id_str = str(project_id)
    candidates: list[Any] = [project_id_str]
    try:
        candidates.append(ObjectId(project_id_str))
    except (InvalidId, TypeError):
        pass

    analysis = await db.analyses.find_one({"projectId": {"$in": candidates}})
    raw = (analysis or {}).get("systemEffects") or []

    return {
        "systemEffects": [
            {
                "id": f"se_{uuid.uuid4().hex[:8]}",
                "title": e.get("title") or e.get("name") or "",
                "description": e.get("description") or "",
                "source": "fmea",
                "linkedFmeaEffectId": e.get("id"),
            }
            for e in raw
        ]
    }
