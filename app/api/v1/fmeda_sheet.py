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

from fastapi import APIRouter, Depends, HTTPException

from app.deps import get_db, verify_supabase_token
from app.models.fmeda_sheet import FmedaSheet
from app.repositories.effects_repo import EffectsRepo
from app.repositories.fault_run_repo import FaultRunRepo
from app.repositories.fmeda_sheet_repo import FmedaSheetRepo
from app.repositories.reliability_component_repo import ReliabilityComponentRepo
from app.services.fmeda_ai_service import FmedaAiService
from app.services.fmeda_math import row_failure_rates
from app.services.fmeda_sheet_service import FmedaSheetService

logger = logging.getLogger(__name__)
router = APIRouter()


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
    _apply_rates(sheet)
    return await FmedaSheetRepo(db).replace(
        document_id, sheet.model_dump(by_alias=True))
