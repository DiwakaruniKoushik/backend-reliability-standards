# app/api/v1/fmeda_sheet.py
"""
The FMEDA form sheet: generate it, read it, edit it.

WHAT A PUT MAY AND MAY NOT CHANGE
    A PUT is an engineer saving judgements, so the judgement columns are
    genuinely theirs to send: residualSafetyViolation, residualRationale, the
    chosen residual measure, residualCoverage, all four latent columns, and the
    workflow columns status and recommendedAction. Everything else on a row is
    either derived or a record of what the server did, and the server -- not the
    client -- owns it:

    RATES ARE RECOMPUTED, AND SO ARE THEIR INPUTS
        residualFailureRate/latentFailureRate have always been re-derived here
        rather than taken as sent, so a stale tab cannot save numbers that no
        longer match its own columns. That guarantee was narrower than it
        sounded, though: everything the formula CONSUMES was still accepted
        verbatim. A PUT with failureRateFm 0 on every row drove the totals,
        and pmhf, to a clean 0.000e+0 that the panel then presented as a real
        answer with hasData true. So the generated columns (lambda, alpha,
        lambda x alpha, the local effect, whether it was simulated, and which
        system effect the row is judged against) are restored from the stored
        sheet before the rates are recomputed. Recomputing from inputs the
        caller supplied is not recomputing.

    PROVENANCE IS THE SERVER'S
        residualSource says WHO decided: "ai", "user", or "unavailable" for a
        row nobody assessed. The editor is careful about this -- only a verdict
        or a coverage word retires an "unavailable" marker, not a note typed
        beside it -- but a PUT could simply assert residualSource "ai" on rows
        the assistant never managed to assess and the unassessed badge, tint
        and banner would all vanish with no verdict behind them. The server
        derives it instead, from what actually changed against the stored row.
        Same for the sheet's own generatedAt, simulationRunId and warnings:
        they record what generation found (including which components it could
        not cover), and a save must not be able to quietly erase them.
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
from app.services.fmeda_math import dpf_detected, row_failure_rates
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


#: (attribute, stored alias) for every column a PUT may not author. These are
#: derived from the BOM, the failure-rate calculation, the simulation run and
#: the document's effects list -- generation is the only thing that may write
#: them, and _restore_generated puts them back before the rates are recomputed.
_GENERATED_COLUMNS = (
    ("row_number", "rowNumber"),
    ("component_id", "componentId"),
    ("component_name", "componentName"),
    ("component_failure_rate", "componentFailureRate"),
    ("failure_mode", "failureMode"),
    ("failure_mode_distribution", "failureModeDistribution"),
    ("failure_rate_fm", "failureRateFm"),
    ("local_effect", "localEffect"),
    ("simulated", "simulated"),
    ("simulation_detected", "simulationDetected"),
    ("system_effect_id", "systemEffectId"),
    ("system_effect_title", "systemEffectTitle"),
    # Server-computed like residualFailureRate/latentFailureRate, and listed
    # here so it reads as what it is: a column a PUT may not author. _apply_rates
    # recomputes it fresh from failureRateFm and the residual verdict/coverage
    # right after this restore runs, so the recompute is what truly owns the
    # value -- this entry is the backstop that keeps it off the client's list.
    ("dpf_detected", "dpfDetected"),
)


def _restore_generated(row, stored: dict[str, Any]) -> None:
    """Put the generated columns back to what generation recorded."""
    for attr, alias in _GENERATED_COLUMNS:
        if alias in stored:
            setattr(row, attr, stored[alias])


def _residual_source(row, stored: dict[str, Any]) -> str:
    """Who decided this row's residual assessment, judged by what changed.

    Mirrors the editor's own rule (FmedaSheetPhase's `isJudgement`) rather
    than inventing a second one, so the badge the user sees while editing and
    the badge the server stores agree: only a VERDICT -- the violation flag or
    the coverage word -- retires an "unavailable" marker. A rationale typed
    beside an unassessed row is a note about the absence of an assessment, not
    an assessment, and must not make the row read as reviewed.

    A row whose residual block is untouched keeps whatever source it had, so
    saving a latent edit or a note does not relabel the assistant's work as a
    human's. Anything else a save changes is "user": a PUT is a person.
    """
    previous = str(stored.get("residualSource") or "ai")

    verdict_changed = (
        row.residual_safety_violation != bool(
            stored.get("residualSafetyViolation", True))
        or row.residual_coverage != str(stored.get("residualCoverage") or "None"))

    if previous == "unavailable":
        return "user" if verdict_changed else "unavailable"

    touched = verdict_changed or (
        row.residual_rationale != str(stored.get("residualRationale") or "")
        or row.residual_safety_measure_id != stored.get("residualSafetyMeasureId")
        or row.residual_safety_measure_name != str(
            stored.get("residualSafetyMeasureName") or ""))
    return "user" if touched else previous


def _apply_rates(sheet: FmedaSheet) -> FmedaSheet:
    for row in sheet.rows:
        residual, latent = row_failure_rates(
            row.failure_rate_fm,
            row.residual_safety_violation, row.residual_coverage,
            row.latent_safety_violation, row.latent_coverage,
        )
        row.residual_failure_rate = residual
        row.latent_failure_rate = latent
        # The detected dual-point share, same server-owned treatment as the two
        # rates above: recomputed here so a PUT cannot author it. base is
        # failureRateFm (lambda x alpha); zero unless the row carries a residual
        # violation. This is the per-row value fmeda_metrics sums into
        # totalDpfDet, computed through the one shared helper.
        row.dpf_detected = dpf_detected(
            row.failure_rate_fm,
            row.residual_safety_violation, row.residual_coverage,
        )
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
    """Save the judgement columns. Everything else comes from the stored sheet.

    See the module header for the full split. In short: the client may send
    verdicts, coverage, measures, rationale, the latent columns and the
    workflow columns (status, recommendedAction); the generated columns, the
    residual provenance and the sheet's own generation record are restored from
    what was stored, and the rates -- residual, latent and dpfDetected -- are
    then recomputed from those restored inputs.
    """
    # Same reasoning as generate_sheet: FmedaSheetRepo.replace() upserts, so
    # without this check a PUT against an unknown or malformed document_id
    # would silently create a sheet keyed to nothing and return 200.
    await _require_document(document_id, db)

    stored_sheet = await FmedaSheetRepo(db).get(document_id) or {}
    stored_rows = {str(r.get("id")): r for r in (stored_sheet.get("rows") or [])}

    # A row the stored sheet does not have is a row whose generated columns
    # cannot be verified against anything, so accepting it would mean
    # accepting a client-authored failure rate -- the whole hole this closes.
    # It also means the tab is out of date: generation replaces the sheet and
    # mints new row ids, so these rows describe a state that no longer exists.
    unknown = [r.id for r in sheet.rows if r.id not in stored_rows]
    if unknown:
        raise HTTPException(
            422,
            f"{len(unknown)} of the {len(sheet.rows)} rows in this save are "
            "not part of the stored sheet, which was regenerated or removed "
            "since this tab loaded it. Reload the sheet and reapply the edit "
            "-- a row's component, failure rate and system effect come from "
            "generation and cannot be created by a save.")

    for row in sheet.rows:
        stored_row = stored_rows[row.id]
        row.residual_source = _residual_source(row, stored_row)
        _restore_generated(row, stored_row)

    # The record of what generation did, not part of the edit.
    sheet.generated_at = stored_sheet.get("generatedAt")
    sheet.simulation_run_id = stored_sheet.get("simulationRunId")
    sheet.warnings = list(stored_sheet.get("warnings") or [])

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
