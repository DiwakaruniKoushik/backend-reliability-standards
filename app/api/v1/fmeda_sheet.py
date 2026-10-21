# app/api/v1/fmeda_sheet.py
"""
The FMEDA form sheet: generate it, read it, edit it.

WHAT A PUT MAY AND MAY NOT CHANGE
    A PUT is an engineer saving judgements, so the judgement columns are
    genuinely theirs to send: residualSafetyViolation, residualRationale, the
    chosen residual measure, residualCoverage, all four latent columns, and the
    workflow columns status and recommendedAction. On an IEC 61508 document
    (feature 19) the verdict is failureClass instead: residualSafetyViolation
    is then derived from it, and lambdaS/DD/DU and sffExcludedBy are computed,
    so none of those four nor the flag is the client's. The row's system effect
    (systemEffectId/systemEffectTitle) and its local effect are the engineer's
    too -- the drawer edits Global Effect and Local effect directly -- so a PUT
    may change them and they are NOT restored (a regenerate still overwrites
    them from the document and the simulation, which is expected). Everything
    else on a row is either derived or a record of what the server did, and the
    server -- not the client -- owns it:

    RATES ARE RECOMPUTED, AND SO ARE THEIR INPUTS
        residualFailureRate/latentFailureRate have always been re-derived here
        rather than taken as sent, so a stale tab cannot save numbers that no
        longer match its own columns. That guarantee was narrower than it
        sounded, though: everything the formula CONSUMES was still accepted
        verbatim. A PUT with failureRateFm 0 on every row drove the totals,
        and pmhf, to a clean 0.000e+0 that the panel then presented as a real
        answer with hasData true. So the generated columns (lambda, alpha,
        lambda x alpha, whether it was simulated) are restored from the stored
        sheet before the rates are recomputed. Recomputing from inputs the
        caller supplied is not recomputing. (The local effect and the row's
        system effect used to be restored here too; they are now editable in
        the drawer, so a PUT owns them -- see the split above.)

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
from io import BytesIO
from typing import Annotated, Any, Optional

from bson import ObjectId
from bson.errors import InvalidId
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from motor.motor_asyncio import AsyncIOMotorDatabase
from pydantic import BaseModel, ConfigDict, Field

from app.deps import get_db, get_reliability_component_service, verify_supabase_token
from app.engine.stages.modes.iec61709_failuremode import tabulated_modes
from app.models.fmeda_sheet import FmedaRow, FmedaSheet
from app.models.mode_contract import new_custom_key
from app.repositories.effects_repo import EffectsRepo
from app.repositories.fault_run_repo import FaultRunRepo
from app.repositories.fmeda_sheet_repo import FmedaSheetRepo
from app.repositories.reliability_component_repo import ReliabilityComponentRepo
from app.services.fmeda_ai_service import FmedaAiService
from app.services.fmeda_export import build_fmeda_workbook, mode_changes
from app.services.reqif_export import build_reqif
from app.services import iec61508
from app.services.fmeda_metrics import compute_metrics
from app.services.fmeda_sheet_service import (
    FmedaSheetService,
    ai_standard_kwargs,
    apply_rates,
)
from app.services.fmeda_sync import pin_sets_for, sync_component_rows
from app.services.mode_overrides import effective_overrides

logger = logging.getLogger(__name__)
router = APIRouter()


def _is_fault_campaign(run: dict[str, Any]) -> bool:
    """A finished run that actually injected faults -- the only kind a sheet
    can take its detection evidence from.

    A golden-run-only campaign (feature 10, D8) runs deck 0 alone to measure
    the operating point: its `runs` is empty, so taking it as "the campaign"
    would mark every mode "not simulated". It is recognised by the recorded
    `settings.goldenOnly` flag, or by `runCount == 0` -- a normal campaign
    always has at least one fault (the route refuses an empty plan), so this
    also covers a run stored before the flag existed.
    """
    if run.get("state") != "done":
        return False
    if (run.get("settings") or {}).get("goldenOnly"):
        return False
    return (run.get("runCount") or 0) > 0


async def _require_document(document_id: str, db: AsyncIOMotorDatabase) -> str:
    """404 a document_id that is malformed OR simply matches nothing.

    Returns the document's analysisMode ("simulation" | "standards", same
    default as ReliabilityDocumentRepo._to_api for documents written before
    the field existed). Most callers just await this for its 404 side effect
    and discard the return value; generate_sheet and add_failure_mode capture
    it to decide whether the AI may be shown a local effect at all -- fetching
    it here, off the same existence lookup, avoids a second round trip to a
    document this call has already read.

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
    return (await _require_document_info(document_id, db))["analysisMode"]


async def _require_document_info(document_id: str,
                                 db: AsyncIOMotorDatabase) -> dict[str, Any]:
    """_require_document, returning every document setting the sheet routes
    branch on: {"analysisMode", "safetyStandard", "iec61508"}.

    Same 404 rules and the same read defaults as ReliabilityDocumentRepo.
    _to_api: analysisMode "simulation", safetyStandard "ISO26262" (every
    document before feature 19 was one), iec61508 None (inputs not set)."""
    try:
        oid = ObjectId(document_id)
    except (InvalidId, TypeError):
        raise HTTPException(404, "unknown document")

    doc = await db.reliability_documents.find_one(
        {"_id": oid},
        {"_id": 1, "analysisMode": 1, "safetyStandard": 1, "iec61508": 1})
    if doc is None:
        raise HTTPException(404, "unknown document")
    return {"analysisMode": doc.get("analysisMode", "simulation"),
            "safetyStandard": doc.get("safetyStandard", "ISO26262"),
            "iec61508": doc.get("iec61508")}


#: (attribute, stored alias) for every column a PUT may not author. These are
#: derived from the BOM, the failure-rate calculation and the simulation run --
#: generation is the only thing that may write them, and _restore_generated puts
#: them back before the rates are recomputed.
#:
#: NOT here, deliberately: the row's system effect (systemEffectId/
#: systemEffectTitle) and its local effect. Those are editable in the drawer
#: (Global Effect + Local effect), so a PUT owns them -- moving them out of this
#: set is exactly what makes that edit stick instead of being restored away.
#: `incomplete` IS here: it marks a placeholder row for a component not yet
#: analysed, and only generation may set it -- a client that could clear it
#: would make an un-analysed component read as assessed.
_GENERATED_COLUMNS = (
    ("row_number", "rowNumber"),
    ("component_id", "componentId"),
    ("component_name", "componentName"),
    ("component_failure_rate", "componentFailureRate"),
    ("failure_mode", "failureMode"),
    # Feature 11: which pin this row is for -- generated from the netlist's
    # pin sets, same as every other column here. A client editing the local
    # effect or the system effect must not be able to relabel which pin a row
    # is about.
    ("pin", "pin"),
    ("pin_net", "pinNet"),
    ("failure_mode_distribution", "failureModeDistribution"),
    ("failure_rate_fm", "failureRateFm"),
    ("simulated", "simulated"),
    ("simulation_detected", "simulationDetected"),
    ("incomplete", "incomplete"),
    # Server-computed like residualFailureRate/latentFailureRate, and listed
    # here so it reads as what it is: a column a PUT may not author. _apply_rates
    # recomputes it fresh from failureRateFm and the residual verdict/coverage
    # right after this restore runs, so the recompute is what truly owns the
    # value -- this entry is the backstop that keeps it off the client's list.
    ("dpf_detected", "dpfDetected"),
    # Feature 19: the IEC 61508 lambda split and the "not counted" mark.
    # Server-computed exactly like dpfDetected (apply_rates rewrites all four
    # right after this restore); listed so they read as what they are.
    ("lambda_s", "lambdaS"),
    ("lambda_dd", "lambdaDD"),
    ("lambda_du", "lambdaDU"),
    ("sff_excluded_by", "sffExcludedBy"),
)

#: Feature batch 13-17 (contract C6): the mode's identity and provenance, the
#: simulation configuration its evidence belongs to, the sweep sub-results,
#: the scope and the lambda source. All written by generation and the sync,
#: none by a client: a PUT that could set `external` would drop a part out of
#: every metric, and one that could clear `stale` would pass old evidence off
#: as current. Restored even when the stored row predates them, from the
#: validated stored row (which backfills `failureModeKey`).
_GENERATED_C6_COLUMNS = (
    "failure_mode_key", "mode_source", "simulate_as", "variant_results",
    "external", "stale", "lambda_source", "lambda_overrides", "mode_note",
    "mode_description", "mode_params",
)


def _restore_generated(row, stored: dict[str, Any]) -> None:
    """Put the generated columns back to what generation recorded."""
    for attr, alias in _GENERATED_COLUMNS:
        if alias in stored:
            setattr(row, attr, stored[alias])
    stored_row = FmedaRow.model_validate(stored)
    for attr in _GENERATED_C6_COLUMNS:
        setattr(row, attr, getattr(stored_row, attr))


def _residual_source(row, stored: dict[str, Any],
                     standard: str = "ISO26262") -> str:
    """Who decided this row's residual assessment, judged by what changed.

    Mirrors the editor's own rule (FmedaSheetPhase's `isJudgement`) rather
    than inventing a second one, so the badge the user sees while editing and
    the badge the server stores agree: only a VERDICT -- the violation flag or
    the coverage word -- retires an "unavailable" marker. A rationale typed
    beside an unassessed row is a note about the absence of an assessment, not
    an assessment, and must not make the row read as reviewed.

    Under IEC 61508 (feature 19) the verdict is failureClass instead of the
    violation flag: the flag is derived from the class on that standard, so
    a client-sent flag is not a judgement and is not compared. An unset class
    reads as dangerous on both sides, the same default apply_rates applies.

    A row whose residual block is untouched keeps whatever source it had, so
    saving a latent edit or a note does not relabel the assistant's work as a
    human's. Anything else a save changes is "user": a PUT is a person.
    """
    previous = str(stored.get("residualSource") or "ai")

    if standard == "IEC61508":
        verdict_changed = (
            (row.failure_class or "dangerous")
            != (stored.get("failureClass") or "dangerous"))
    else:
        verdict_changed = row.residual_safety_violation != bool(
            stored.get("residualSafetyViolation", True))
    verdict_changed = verdict_changed or (
        row.residual_coverage != str(stored.get("residualCoverage") or "None"))

    if previous == "unavailable":
        return "user" if verdict_changed else "unavailable"

    touched = verdict_changed or (
        row.residual_rationale != str(stored.get("residualRationale") or "")
        or row.residual_safety_measure_id != stored.get("residualSafetyMeasureId")
        or row.residual_safety_measure_name != str(
            stored.get("residualSafetyMeasureName") or ""))
    return "user" if touched else previous


async def _pin_sets_from_netlist(
    db: AsyncIOMotorDatabase, document_id: str,
    components: list[dict[str, Any]], supply_net: Optional[str],
) -> dict[tuple[str, str], list]:
    """(component name lower-cased, mode) -> the pins that mode expands to
    (feature 11, D10). Lives in fmeda_sync so the in-place sync builds pin
    rows with the same lookup; see pin_sets_for."""
    return await pin_sets_for(db, document_id, components, supply_net)


def _apply_rates(sheet: FmedaSheet, standard: str = "ISO26262",
                 effect_ids: Optional[set[str]] = None) -> FmedaSheet:
    """Recompute residual, latent and dpfDetected (or, on an IEC 61508
    document, the lambda split) server-side. Moved to
    fmeda_sheet_service.apply_rates so the in-place sync recomputes the same
    way; kept here under its old name for the routes and their tests."""
    return apply_rates(sheet, standard, effect_ids)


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
    # that isn't there. It also hands back analysisMode, which everything
    # below branches on, and the safety standard the rows are assessed and
    # rated under (feature 19).
    info = await _require_document_info(document_id, db)
    analysis_mode = info["analysisMode"]
    standard = info["safetyStandard"]
    # A "standards" document has no circuit evidence: the AI prompt must not
    # reference a local effect that was never observed (see fmeda_ai_service's
    # _prompt), and there is no completed simulation run to look up either.
    simulated = analysis_mode != "standards"

    effects = await EffectsRepo(db).get(document_id)
    if not effects["systemEffects"]:
        raise HTTPException(
            422, "no system effect has been defined for this document. Add at "
                 "least one on the Effects step -- an FMEDA row is a failure "
                 "mode judged against a system effect.")

    components = await ReliabilityComponentRepo(db).list_by_document(document_id)
    if simulated:
        runs = await FaultRunRepo(db).list_by_document(document_id)
        newest = next((r for r in runs if _is_fault_campaign(r)), None)
        run = await FaultRunRepo(db).get(newest["id"]) if newest else None
        supply_net = ((newest or {}).get("settings") or {}).get("supplyNet")
    else:
        # No lookup at all for a standards-only document -- a completed run
        # has nothing to tell a sheet that "standards" has already decided to
        # ignore.
        run = None
        supply_net = None

    # Feature 11, D10: pin sets come from the document's stored netlist, {}
    # for a standards document -- EVEN if one happens to have a stored netlist
    # import (e.g. switched to standards mode after being simulated once): a
    # standards document has no circuit evidence to expand against, so it
    # keeps today's part-level rows regardless of what the netlist contains.
    pin_sets = (
        await _pin_sets_from_netlist(db, document_id, components, supply_net)
        if simulated else {}
    )

    sheet = FmedaSheetService().generate(
        document_id, components, effects["systemEffects"], run, pin_sets=pin_sets)

    # `incomplete` placeholder rows stand in for components not yet analysed:
    # zero rate, no mode to judge. They are deliberately kept OUT of the AI fill
    # -- there is nothing to assess -- so they stay at FmedaRow's pessimistic
    # residual defaults (and residualSource "unavailable"), never read as
    # AI-assessed, and never as coverage.
    to_assess = [r for r in sheet.rows if not r.incomplete]
    if to_assess:
        await FmedaAiService().fill_rows(
            to_assess, effects["systemEffects"], effects["safetyMeasures"],
            simulated=simulated, **ai_standard_kwargs(standard))

    # Under IEC 61508 the counted rows are marked against the effects this
    # sheet was just built from, so the stored marks (and this response)
    # already follow the rule _sheet_response re-applies on every read.
    _apply_rates(sheet, standard, _effect_ids(effects))
    return await FmedaSheetRepo(db).replace(
        document_id, sheet.model_dump(by_alias=True))


@router.get("/reliability-standards/{document_id}/fmeda")
async def get_sheet(
    document_id: str,
    user: Annotated[dict, Depends(verify_supabase_token)],
    db=Depends(get_db),
) -> dict[str, Any]:
    return await _sheet_response(db, document_id)


def _effect_ids(effects: dict[str, Any]) -> set[str]:
    """The ids of an EffectsRepo.get() result's current system effects."""
    return {str(e.get("id", "")) for e in effects.get("systemEffects") or []}


async def _sheet_response(db: AsyncIOMotorDatabase, document_id: str) -> dict[str, Any]:
    """The stored sheet as the client reads it, or the empty shape.

    On an IEC 61508 document (feature 19) the "not counted" marks
    (sffExcludedBy) are re-derived here against the CURRENT system effects
    through iec61508.annotate_sff, the rule the metrics and the Excel export
    use. A mark stored before an effect was deleted would otherwise name a
    row the metrics no longer count. An unknown document reads as ISO 26262
    here, as it always has: this function never 404s."""
    sheet = await FmedaSheetRepo(db).get(document_id)
    if sheet is None:
        return {"documentId": document_id, "rows": [], "warnings": [],
                "generatedAt": None, "simulationRunId": None}
    # Rows stored before feature batch 13-17 are read through the model so
    # they carry every C6 column, with `failureModeKey` backfilled from
    # `failureMode` (their identity key then): the client groups on it.
    sheet["rows"] = [FmedaRow.model_validate(r).model_dump(by_alias=True)
                     for r in sheet.get("rows") or []]
    if await _safety_standard(db, document_id) == "IEC61508":
        iec61508.annotate_sff(
            sheet["rows"], _effect_ids(await EffectsRepo(db).get(document_id)))
    return sheet


async def _safety_standard(db: AsyncIOMotorDatabase, document_id: str) -> str:
    """The document's safetyStandard, "ISO26262" when unset or when the id
    matches nothing (callers that must 404 use _require_document_info)."""
    try:
        oid = ObjectId(document_id)
    except (InvalidId, TypeError):
        return "ISO26262"
    doc = await db.reliability_documents.find_one(
        {"_id": oid}, {"_id": 1, "safetyStandard": 1})
    return (doc or {}).get("safetyStandard", "ISO26262")


@router.put("/reliability-standards/{document_id}/fmeda")
async def put_sheet(
    document_id: str,
    sheet: FmedaSheet,
    user: Annotated[dict, Depends(verify_supabase_token)],
    db=Depends(get_db),
) -> dict[str, Any]:
    """Save the judgement columns. Everything else comes from the stored sheet.

    See the module header for the full split. In short: the client may send
    verdicts, coverage, measures, rationale, the latent columns, the workflow
    columns (status, recommendedAction) and the row's system effect + local
    effect (editable in the drawer); the generated columns, the residual
    provenance and the sheet's own generation record are restored from what was
    stored, and the rates -- residual, latent and dpfDetected -- are then
    recomputed from those restored inputs.
    """
    # Same reasoning as generate_sheet: FmedaSheetRepo.replace() upserts, so
    # without this check a PUT against an unknown or malformed document_id
    # would silently create a sheet keyed to nothing and return 200.
    standard = (await _require_document_info(document_id, db))["safetyStandard"]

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
        row.residual_source = _residual_source(row, stored_row, standard)
        _restore_generated(row, stored_row)

    # The record of what generation did, not part of the edit.
    sheet.generated_at = stored_sheet.get("generatedAt")
    sheet.simulation_run_id = stored_sheet.get("simulationRunId")
    sheet.warnings = list(stored_sheet.get("warnings") or [])

    # Under IEC 61508 this also re-derives residualSafetyViolation from the
    # (possibly flipped) failureClass, moves the rate between lambda_S/DD/DU
    # and re-marks which row of each mode is counted in the SFF, against the
    # document's current effects (read only for a 61508 document, so an ISO
    # 26262 save does exactly the work it always did).
    effect_ids = (_effect_ids(await EffectsRepo(db).get(document_id))
                  if standard == "IEC61508" else None)
    _apply_rates(sheet, standard, effect_ids)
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

    The shape follows the document's safety standard (feature 19). ISO 26262:
    the per-effect SPFM/LFM/PMHF dict it always was, plus "standard". IEC
    61508: the one system-level SFF/SIL block of iec61508.compute_metrics
    (the frontend's Iec61508Metrics), from the stored inputs or None while
    they are unset; lifetimeHours is accepted and unused there.
    """
    info = await _require_document_info(document_id, db)

    effects = await EffectsRepo(db).get(document_id)
    sheet = await FmedaSheetRepo(db).get(document_id) or {"rows": []}
    if info["safetyStandard"] == "IEC61508":
        return iec61508.compute_metrics(sheet.get("rows") or [],
                                        effects["systemEffects"],
                                        info["iec61508"])
    # rows are stored via FmedaSheet.model_dump(by_alias=True) (see
    # generate_sheet/put_sheet), so they are already plain dicts keyed by the
    # same camelCase names compute_metrics indexes by (systemEffectId,
    # failureRateFm, residualFailureRate, ...) -- no reshaping needed, and
    # NEVER recompute rates here: compute_metrics consumes what is stored.
    metrics = compute_metrics(sheet.get("rows") or [],
                              effects["systemEffects"], lifetimeHours)
    return {**metrics, "standard": "ISO26262"}


@router.get("/reliability-standards/{document_id}/fmeda/export")
async def export_sheet(
    document_id: str,
    user: Annotated[dict, Depends(verify_supabase_token)],
    # Same query param, default and precondition as get_metrics: an exported
    # PMHF must mean the same lifetime the UI is showing when the engineer
    # downloaded it. See get_metrics for why a non-positive value is rejected
    # here rather than inside compute_metrics.
    lifetimeHours: float = Query(10000.0, gt=0),
    db=Depends(get_db),
):
    """Stream the FMEDA workbook: an "FMEDA" sheet (one row per stored row)
    and a "Metrics" sheet (compute_metrics(), recomputed fresh -- same
    reasoning as get_metrics: the sheet is edited constantly and a stale
    export is worse than a slow one). "Backend, minimal" per
    docs/planning/feature-03-excel-export.md: two sheets, light styling, no
    cover sheet, no components sheet.

    409, not 404: the document exists (checked below) but has nothing to
    export yet -- the same "prerequisite step not done" case
    fault_simulation.py's "the stored netlist import has no content" reports
    with the same status.

    On an IEC 61508 document (feature 19) the workbook takes the 61508
    column set and its Metrics sheet is the same iec61508.compute_metrics()
    block get_metrics returns, with the document's stored inputs (the sheet
    says "System parameters not set" while they are None). lifetimeHours is
    accepted and ignored there: 61508 metrics have no lifetime.
    """
    info = await _require_document_info(document_id, db)
    standard = info["safetyStandard"]

    # "if none" -- a sheet that exists but happens to have zero rows (e.g.
    # system effects defined, no components yet) is still a generated sheet
    # and is exported as one (header-only FMEDA sheet, each effect reporting
    # hasData false on Metrics), not an error. Only a sheet that was NEVER
    # generated -- FmedaSheetRepo.get returns None -- is rejected.
    stored = await FmedaSheetRepo(db).get(document_id)
    if stored is None:
        raise HTTPException(409, "Generate the FMEDA sheet first")

    effects = await EffectsRepo(db).get(document_id)
    # rows are stored via FmedaSheet.model_dump(by_alias=True) (see
    # generate_sheet/put_sheet), so compute_metrics -- which indexes the
    # stored camelCase dicts directly, same as get_metrics -- takes them
    # as-is; model_validate below is only for the typed FmedaRow list the
    # workbook builder reads (row_number, component_name, ... by attribute).
    if standard == "IEC61508":
        metrics = None
        iec_metrics = iec61508.compute_metrics(stored.get("rows") or [],
                                               effects["systemEffects"],
                                               info["iec61508"])
    else:
        metrics = compute_metrics(stored.get("rows") or [],
                                  effects["systemEffects"], lifetimeHours)
        iec_metrics = None
    rows = FmedaSheet.model_validate(stored).rows
    # F13 D3: the notes on edited and REMOVED modes. A removed mode has no
    # row, so its justification is read from the components themselves.
    components = await ReliabilityComponentRepo(db).list_by_document(document_id)

    workbook_bytes = build_fmeda_workbook(rows, effects, metrics,
                                          mode_changes(components),
                                          standard=standard,
                                          iec61508_metrics=iec_metrics)
    filename = f"fmeda_{document_id}.xlsx"
    return StreamingResponse(
        BytesIO(workbook_bytes),
        media_type=("application/vnd.openxmlformats-officedocument."
                    "spreadsheetml.sheet"),
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Content-Length": str(len(workbook_bytes)),
        },
    )


@router.get("/reliability-standards/{document_id}/fmeda/export-reqif")
async def export_reqif(
    document_id: str,
    user: Annotated[dict, Depends(verify_supabase_token)],
    db=Depends(get_db),
):
    """Stream the sheet's Failure Mode -> Safety Measure links as a ReqIF
    (.reqif) file (Feature 4, Part B). See
    docs/planning/feature-04-reqif-import-export.md and
    app/services/reqif_export.py.

    Same precondition and status as the xlsx export above (409, not 404: the
    document exists but has no generated sheet to export links from). Only the
    sheet rows and the document's safety-measure list are needed -- the measure
    names/descriptions are resolved from the latter, tolerating a measure that
    has since been deleted. On an IEC 61508 document only dangerous rows
    link their measure, and there is no latent link (feature 19)."""
    standard = (await _require_document_info(document_id, db))["safetyStandard"]

    stored = await FmedaSheetRepo(db).get(document_id)
    if stored is None:
        raise HTTPException(409, "Generate the FMEDA sheet first")

    effects = await EffectsRepo(db).get(document_id)
    rows = FmedaSheet.model_validate(stored).rows

    xml_bytes = build_reqif(rows, effects["safetyMeasures"], standard)
    filename = f"fmeda_{document_id}.reqif"
    return StreamingResponse(
        BytesIO(xml_bytes),
        media_type="application/xml",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Content-Length": str(len(xml_bytes)),
        },
    )


# ---------------------------------------------------------------------------
# Add a failure mode to a component (Feature 1), and advertise which Annex A
# modes it could still take. Both are keyed by (document, component) and reuse
# _require_document, so an unknown or malformed document is 404 before any work.
# ---------------------------------------------------------------------------


class AddFailureModeBody(BaseModel):
    """Body of POST .../components/{id}/failure-modes.

    `mode` is the Annex A machine key when adding a from-standard mode (one of
    the keys GET .../available-modes returned); it is omitted for a pure-custom
    mode, which `name` alone identifies. `distributionPct` is alpha for the new
    mode -- it MAY push the component's per-mode sum over 100%, which is
    deliberately allowed (no renormalise): _apply_rates computes lambda x alpha
    from whatever alpha is stored.
    """
    model_config = ConfigDict(populate_by_name=True)

    mode: Optional[str] = Field(None, alias="mode")
    name: str = Field(..., alias="name", min_length=1)
    distribution_pct: float = Field(..., alias="distributionPct", ge=0.0)
    description: Optional[str] = Field(None, alias="description")


async def _require_component(document_id: str, component_id: str,
                             db: AsyncIOMotorDatabase) -> dict[str, Any]:
    """The component, or 404. ReliabilityComponentRepo.get maps a malformed id
    to None (the document repo's convention), and this additionally checks the
    component belongs to THIS document -- a valid component id under the wrong
    document must not resolve, or a caller could reach across documents."""
    comp = await ReliabilityComponentRepo(db).get(component_id)
    if comp is None or str(comp.get("documentId")) != str(document_id):
        raise HTTPException(404, "unknown component")
    return comp


def _component_triple(request: dict[str, Any]) -> Optional[tuple[str, str, str]]:
    """The IEC 61709 taxonomy triple on a stored component request, or None when
    it has none (a manual V/I source, or a directly-supplied lambda_op)."""
    comp_type = request.get("component") or {}
    cc = comp_type.get("component_class")
    tech = comp_type.get("technology")
    sub = comp_type.get("subtype")
    if cc and tech and sub:
        return str(cc), str(tech), str(sub)
    return None


@router.get(
    "/reliability-standards/{document_id}/components/{component_id}/available-modes")
async def get_available_modes(
    document_id: str,
    component_id: str,
    user: Annotated[dict, Depends(verify_supabase_token)],
    db=Depends(get_db),
) -> list[dict[str, Any]]:
    """The Annex A failure modes this component could add, MINUS the ones it
    already carries. Shape: [{mode, label, defaultPercent}].

    Advertises without computing: it resolves the component's Annex A table from
    the taxonomy triple plus the discriminators already on its stored request
    (environment, package type, ...), then subtracts the modes present in its
    breakdown. An empty list means the standard offers nothing more -- the type
    is not tabulated, a required discriminator is absent so no specific table
    resolves, or every tabulated mode is already on the component -- and the UI
    then offers only the custom path.
    """
    await _require_document(document_id, db)
    comp = await _require_component(document_id, component_id, db)

    request = comp.get("request") or {}
    triple = _component_triple(request)
    if triple is None:
        return []

    fm = request.get("failure_mode") or {}
    modes = tabulated_modes(
        component_class=triple[0],
        technology=triple[1],
        subtype=triple[2],
        environment=request.get("environment"),
        package_type=fm.get("package_type"),
        ceramic_class=fm.get("ceramic_class"),
        nominal_voltage_v=fm.get("nominal_voltage_v"),
        material=fm.get("material"),
    )
    have = {str(m.get("mode")) for m in
            ((comp.get("breakdown") or {}).get("modes") or [])}
    return [m for m in modes if m["mode"] not in have]


def _with_added_mode(overrides: list[dict[str, Any]], comp: dict[str, Any],
                     body: AddFailureModeBody) -> list[dict[str, Any]]:
    """The component's overrides with the requested mode added (F13 D12).

    - `mode` names a standard mode the component has REMOVED: the removal is
      undone, and an `edit` records whatever the request changes from the
      standard (percent, name, description). Restoring with the standard's
      own percent and name leaves a plain standard mode, not an edited one.
    - `mode` names a mode the component already has: 422, the Failure modes
      step edits it in place.
    - otherwise: a `custom` mode with a fresh "cm_" identity key. When the
      request named a standard key the split does not carry (the type is not
      tabulated, say), that key is what the user meant to simulate, so it
      becomes the custom mode's `simulateAs` when it is injectable.
    """
    breakdown = comp.get("breakdown") or {}
    present = {str(m.get("mode")) for m in breakdown.get("modes") or []}
    removed = {str(r.get("mode")): r for r in
               (breakdown.get("modes_detail") or {}).get("removed") or []}
    removed_keys = set(removed) | {str(o.get("mode")) for o in overrides
                                   if o.get("kind") == "remove"}
    pct = float(body.distribution_pct)

    if body.mode and body.mode in removed_keys:
        out = [o for o in overrides
               if not (o.get("kind") == "remove" and o.get("mode") == body.mode)]
        std = removed.get(body.mode) or {}
        changes: dict[str, Any] = {}
        std_pct = std.get("standard_percent")
        if std_pct is None or abs(pct - float(std_pct)) > 1e-9:
            changes["percent"] = pct
        if body.name.strip() != str(std.get("label") or "").strip():
            changes["label"] = body.name.strip()
        if body.description:
            changes["description"] = body.description
        if changes:
            edit = next((o for o in out if o.get("kind") == "edit"
                         and o.get("mode") == body.mode), None)
            if edit is None:
                out.append({"kind": "edit", "mode": body.mode, **changes})
            else:
                edit.update(changes)
        return out

    if body.mode and body.mode in present:
        raise HTTPException(
            422, f"this component already has the failure mode '{body.mode}'. "
                 "Edit its percentage on the Failure modes step instead.")

    custom: dict[str, Any] = {"kind": "custom", "mode": new_custom_key(),
                              "label": body.name.strip(), "percent": pct}
    if body.description:
        custom["description"] = body.description
    if body.mode:
        from app.engine.injection.recipes import is_injectable
        if is_injectable(body.mode):
            custom["simulateAs"] = body.mode
    return overrides + [custom]


@router.post(
    "/reliability-standards/{document_id}/components/{component_id}/failure-modes")
async def add_failure_mode(
    document_id: str,
    component_id: str,
    body: AddFailureModeBody,
    user: Annotated[dict, Depends(verify_supabase_token)],
    svc=Depends(get_reliability_component_service),
    db=Depends(get_db),
) -> dict[str, Any]:
    """Add one failure mode to a component and sync just that component's
    rows in the stored sheet.

    Kept for the FMEDA sheet's Add-failure-mode action (same path, same body)
    but, since feature batch 13-17, the mode is written the way every other
    mode edit is: as an override on the component's envelope (a `custom`
    mode, or an `edit` that restores a removed standard mode; see
    _with_added_mode), through the component service, which validates it and
    recomputes the effective modes. The sheet is then brought in step by the
    same in-place sync the Failure modes step triggers
    (fmeda_sync.sync_component_rows): the new mode's rows are added and
    assessed by the assistant, this component's `incomplete` placeholders go,
    and every other row keeps its judgements. distributionPct may push the
    component's alpha sum over 100%; it is NOT renormalised -- the sheet
    names the component in its warnings instead (F13 D2).

    Returns the stored sheet, as GET does.
    """
    await _require_document(document_id, db)
    comp = await _require_component(document_id, component_id, db)

    # An FMEDA row is a failure mode judged against a system effect, so there
    # must be at least one -- the same precondition, and message, as generate.
    effects = await EffectsRepo(db).get(document_id)
    if not effects["systemEffects"]:
        raise HTTPException(
            422, "no system effect has been defined for this document. Add at "
                 "least one on the Effects step -- an FMEDA row is a failure "
                 "mode judged against a system effect.")

    # Start from the overrides in force -- the stored list plus any legacy
    # feature-9 `addedModes` entry -- because the service replaces the list and
    # retires `addedModes`: starting from less would drop the user's edits.
    overrides = _with_added_mode(effective_overrides(comp), comp, body)
    try:
        await svc.set_mode_overrides(component_id, overrides)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

    await sync_component_rows(db, document_id, component_id,
                              reason="add_failure_mode")
    return await _sheet_response(db, document_id)
