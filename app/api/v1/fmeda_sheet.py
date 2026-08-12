# app/api/v1/fmeda_sheet.py
"""
The FMEDA form sheet: generate it, read it, edit it.

RATES ARE ALWAYS RECOMPUTED HERE
    A client sends columns; it never sends residualFailureRate. If the browser
    computed rates, a stale tab could save numbers that no longer match its own
    columns and the metrics endpoint would disagree with the table on screen.
"""

from __future__ import annotations

import logging
from typing import Annotated, Any

from bson import ObjectId
from bson.errors import InvalidId
from fastapi import APIRouter, Depends, HTTPException, Query
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.deps import get_db, verify_supabase_token
from app.models.fmeda_sheet import FmedaSheet
from app.repositories.effects_repo import EffectsRepo
from app.repositories.fault_run_repo import FaultRunRepo
from app.repositories.fmeda_sheet_repo import FmedaSheetRepo
from app.repositories.reliability_component_repo import ReliabilityComponentRepo
from app.services.fmeda_ai_service import FmedaAiService
from app.services.fmeda_math import row_failure_rates
from app.services.fmeda_metrics import compute_metrics
from app.services.fmeda_sheet_service import FmedaSheetService

logger = logging.getLogger(__name__)
router = APIRouter()


async def _require_document(document_id: str, db: AsyncIOMotorDatabase) -> None:
    """404 a document_id that is malformed OR simply matches nothing.

    FmedaSheetRepo.replace() upserts, so without this check a PUT (or a
    generate) against an unknown or mistyped id would silently create a
    sheet keyed to nothing and return 200 -- the same defect Task 1's review
    found in EffectsRepo, fixed there by dropping the upsert and adding this
    exact check in put_effects. Malformed reads as 404, not 400, matching
    the convention ReliabilityDocumentRepo and reliability_documents.py
    already established: a caller cannot tell "no such id" from "not even a
    valid id" apart, and both mean the same thing here -- there is nothing
    to act on.
    """
    try:
        oid = ObjectId(document_id)
    except (InvalidId, TypeError):
        raise HTTPException(404, "unknown document")

    exists = await db.reliability_documents.find_one({"_id": oid}, {"_id": 1})
    if exists is None:
        raise HTTPException(404, "unknown document")


def _apply_rates(sheet: FmedaSheet) -> FmedaSheet:
    for row in sheet.rows:
        residual, latent = row_failure_rates(
            row.failure_rate_fm,
            row.residual_safety_violation, row.residual_coverage,
            row.latent_safety_violation, row.latent_coverage,
        )
        row.residual_failure_rate = residual
        row.latent_failure_rate = latent
    return sheet


@router.post("/reliability-standards/{document_id}/fmeda/generate")
async def generate_sheet(
    document_id: str,
    user: Annotated[dict, Depends(verify_supabase_token)],
    db=Depends(get_db),
) -> dict[str, Any]:
    """Build the sheet and have the assistant assess every row.

    Replaces any existing sheet: generation is derived from the components,
    modes, effects and simulation as they stand now, so merging would leave
    rows describing a state that no longer exists.
    """
    # Before anything else: EffectsRepo.get() on an unknown id returns the
    # SAME empty shape as a real document that just has no effects yet, so
    # the 422 below would otherwise fire for "this document doesn't exist"
    # and tell the caller to go add an effect on a document they can't open.
    # Checking existence first, and before any component/simulation reads or
    # a call to the assistant, means there is no work spent on a document
    # that isn't there.
    await _require_document(document_id, db)

    effects = await EffectsRepo(db).get(document_id)
    if not effects["systemEffects"]:
        raise HTTPException(
            422, "no system effect has been defined for this document. Add at "
                 "least one on the Effects step -- an FMEDA row is a failure "
                 "mode judged against a system effect.")

    components = await ReliabilityComponentRepo(db).list_by_document(document_id)
    runs = await FaultRunRepo(db).list_by_document(document_id)
    newest = next((r for r in runs if r.get("state") == "done"), None)
    run = await FaultRunRepo(db).get(newest["id"]) if newest else None

    sheet = FmedaSheetService().generate(
        document_id, components, effects["systemEffects"], run)

    if sheet.rows:
        await FmedaAiService().fill_rows(
            sheet.rows, effects["systemEffects"], effects["safetyMeasures"])

    _apply_rates(sheet)
    return await FmedaSheetRepo(db).replace(
        document_id, sheet.model_dump(by_alias=True))


@router.get("/reliability-standards/{document_id}/fmeda")
async def get_sheet(
    document_id: str,
    user: Annotated[dict, Depends(verify_supabase_token)],
    db=Depends(get_db),
) -> dict[str, Any]:
    sheet = await FmedaSheetRepo(db).get(document_id)
    if sheet is None:
        return {"documentId": document_id, "rows": [], "warnings": [],
                "generatedAt": None, "simulationRunId": None}
    return sheet


@router.put("/reliability-standards/{document_id}/fmeda")
async def put_sheet(
    document_id: str,
    sheet: FmedaSheet,
    user: Annotated[dict, Depends(verify_supabase_token)],
    db=Depends(get_db),
) -> dict[str, Any]:
    """Save edits. Rates are recomputed from the columns, never taken as sent."""
    # Same reasoning as generate_sheet: FmedaSheetRepo.replace() upserts, so
    # without this check a PUT against an unknown or malformed document_id
    # would silently create a sheet keyed to nothing and return 200.
    await _require_document(document_id, db)

    _apply_rates(sheet)
    return await FmedaSheetRepo(db).replace(
        document_id, sheet.model_dump(by_alias=True))


@router.get("/reliability-standards/{document_id}/fmeda/metrics")
async def get_metrics(
    document_id: str,
    user: Annotated[dict, Depends(verify_supabase_token)],
    # gt=0: pmhf = residual + (dpf_detected x latent x lifetimeHours x 1e-9)
    # (fmeda_metrics.py) and, unlike spfm/lfm, pmhf is never clamped there. A
    # zero or negative lifetime would not error -- it would silently pull
    # pmhf down to (or below) the residual sum, a "response looks healthier
    # than reality" bug instead of a visible one. Rejected here, at the one
    # and only caller of compute_metrics, rather than inside that pure
    # function: this value is externally supplied, and a 422 tells the
    # caller it sent something invalid instead of quietly reinterpreting it.
    lifetimeHours: float = Query(10000.0, gt=0),
    db=Depends(get_db),
) -> dict[str, Any]:
    """Metrics computed from the STORED sheet.

    Recomputed on read rather than cached: the sheet is edited constantly and a
    stale metric is worse than a slow one. Same 404-before-work reasoning as
    generate_sheet/put_sheet: an unknown or malformed document_id must not
    silently compute a "no data" response indistinguishable from a real,
    empty document.
    """
    await _require_document(document_id, db)

    effects = await EffectsRepo(db).get(document_id)
    sheet = await FmedaSheetRepo(db).get(document_id) or {"rows": []}
    # rows are stored via FmedaSheet.model_dump(by_alias=True) (see
    # generate_sheet/put_sheet), so they are already plain dicts keyed by the
    # same camelCase names compute_metrics indexes by (systemEffectId,
    # failureRateFm, residualFailureRate, ...) -- no reshaping needed, and
    # NEVER recompute rates here: compute_metrics consumes what is stored.
    return compute_metrics(sheet.get("rows") or [],
                           effects["systemEffects"], lifetimeHours)
