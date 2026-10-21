"""Keep one component's FMEDA rows in step with its effective failure modes.

WHY IN PLACE
    Regenerating the sheet throws away every residual / latent judgement a
    person made. A change to one component's modes (percent, label, removal,
    addition, simulate-as) or to its lambda (a rate override, a recompute) must
    therefore touch only that component's rows and keep their judgements
    (feature batch 13-17, F13 D11, F16 O6, contract C6).

CALLERS
    A1's endpoints after a modes PUT, apply-to-type (once per updated
    component), a source-scope PUT, a rate-override PATCH, and every recompute
    in update_component; and the FMEDA sheet's own Add-failure-mode endpoint.
    A no-op when the document has no stored sheet: there is nothing to keep in
    step, and the next Generate builds the rows from scratch anyway.

WHAT A SYNC DOES TO THE COMPONENT'S ROWS
    The rows the component SHOULD have are built exactly as Generate builds
    them (FmedaSheetService.component_rows), then matched to the stored rows
    on (mode identity key, pin, system effect):
      - a match keeps its id, its judgements (residual and latent columns,
        failureClass on an IEC 61508 sheet, status, recommended action,
        global effect) and its simulation
        evidence, and takes the regenerated columns: label, lambda, alpha,
        lambda x alpha, source, note, scope, lambda source. A percent change
        re-rates the row; a rename changes `failureMode`.
      - a stored row with no match is dropped: its mode was removed (or its
        pin no longer exists in the netlist).
      - a wanted row with no match is new: its mode was added or restored. It
        takes the stored campaign's evidence when that campaign ran it (a
        restored standard mode), and is assessed by the assistant, the same
        way Add-failure-mode always has.
    Removing every mode turns the component back into `incomplete`
    placeholders; adding a mode to a placeholder replaces them.

STALE
    A row's `simulateAs` / `modeParams` record the configuration its evidence
    was produced with. When the mode's current mechanism or params differ,
    the row is marked `stale` and its local effect is prefixed "stale: re-run
    simulation"; when they match again (the user reverted) the mark and the
    prefix come off. A row with no evidence just follows the mode.

ROWS UNDER A DELETED SYSTEM EFFECT
    Rows whose system effect has since been deleted (fmeda_metrics counts
    them as orphaned) are refreshed like any other, but no NEW row is created
    under a deleted effect.

CONCURRENCY
    Read, merge, write, like every other sheet write: the last write wins.
"""

from __future__ import annotations

import logging
from typing import Any, Optional

from bson import ObjectId
from bson.errors import InvalidId

from app.models.fmeda_sheet import FmedaRow, FmedaSheet
from app.models.mode_contract import mode_params, mode_simulate_as
from app.services.fmeda_sheet_service import (
    ATTEMPTED,
    STALE_PREFIX,
    FmedaSheetService,
    ai_standard_kwargs,
    apply_rates,
)

logger = logging.getLogger(__name__)

#: The columns a sync takes from the freshly built row. Everything else on a
#: matched row -- the judgements, the evidence, the editable effects -- is the
#: stored row's and is kept.
_REFRESHED = (
    "component_name", "component_failure_rate", "failure_mode",
    "failure_mode_distribution", "failure_rate_fm", "pin_net", "mode_source",
    "external", "lambda_source", "lambda_overrides", "mode_note",
    "mode_description", "incomplete",
)


def _row_key(row: FmedaRow) -> tuple[str, Optional[int], str]:
    return (row.failure_mode_key, row.pin, row.system_effect_id)


def strip_stale(text: str) -> str:
    """The local effect without the stale prefix."""
    return text[len(STALE_PREFIX):] if text.startswith(STALE_PREFIX) else text


def has_evidence(row: FmedaRow) -> bool:
    """True when the row's local effect came from a campaign (measured, or
    attempted and failed). A hand-written local effect on a row the campaign
    never ran is not evidence and is never marked stale."""
    return bool(row.simulated or row.variant_results or row.stale
                or strip_stale(row.local_effect).startswith(ATTEMPTED))


def mode_configs(comp: dict[str, Any]) -> dict[str, tuple[Optional[str], dict]]:
    """identity key -> (mechanism, own params) for each effective mode."""
    modes = (comp.get("breakdown") or {}).get("modes") or []
    return {str(m.get("mode", "")): (mode_simulate_as(m), dict(mode_params(m)))
            for m in modes}


def merge_component_rows(
    existing: list[FmedaRow],
    wanted: list[FmedaRow],
    configs: dict[str, tuple[Optional[str], dict]],
    live_effect_ids: set[str],
) -> tuple[list[FmedaRow], list[FmedaRow]]:
    """Merge one component's stored rows with the rows it should have.

    Returns (the component's rows in their new order, the rows among them
    that are new). Pure: no database, no assistant; see the module docstring
    for the rules."""
    by_key = {_row_key(r): r for r in existing}
    block: list[FmedaRow] = []
    new: list[FmedaRow] = []
    for want in wanted:
        old = by_key.get(_row_key(want))
        if old is None:
            if want.system_effect_id not in live_effect_ids:
                continue
            block.append(want)
            if not want.incomplete:
                new.append(want)
            continue
        for attr in _REFRESHED:
            setattr(old, attr, getattr(want, attr))
        _refresh_evidence(old, configs.get(old.failure_mode_key))
        block.append(old)
    return block, new


def _refresh_evidence(row: FmedaRow,
                      config: Optional[tuple[Optional[str], dict]]) -> None:
    if row.incomplete or config is None:
        return
    mech, params = config
    if not has_evidence(row):
        row.simulate_as = mech
        row.mode_params = params
        row.stale = False
        return
    stale = mech != row.simulate_as or params != row.mode_params
    text = strip_stale(row.local_effect)
    row.local_effect = (STALE_PREFIX + text) if stale else text
    row.stale = stale


async def pin_sets_for(db: Any, document_id: str,
                       components: list[dict[str, Any]],
                       supply_net: Optional[str]) -> dict[tuple[str, str], list]:
    """(component name lower-cased, mode) -> the pins that mode expands to
    (feature 11, D10), from the document's newest stored netlist import.

    {} -- part-level rows only -- when the document has never had a netlist
    import, or the stored import has no content: a standards-mode document
    has neither, and this must not raise for one."""
    from app.repositories.netlist_import_repo import NetlistImportRepo
    from app.services.fault_plan_service import FaultPlanService

    netlist = await NetlistImportRepo(db).get_latest_by_document(document_id)
    content = (netlist or {}).get("content")
    if not content:
        return {}
    return FaultPlanService().pin_sets(components, content, supply_net)


async def _document_settings(db: Any,
                             document_id: str) -> Optional[tuple[str, str]]:
    """(analysisMode, safetyStandard) of the document, with the same read
    defaults as ReliabilityDocumentRepo._to_api ("simulation", "ISO26262"),
    or None for an unknown or malformed id."""
    try:
        oid = ObjectId(document_id)
    except (InvalidId, TypeError):
        return None
    doc = await db.reliability_documents.find_one(
        {"_id": oid}, {"_id": 1, "analysisMode": 1, "safetyStandard": 1})
    if doc is None:
        return None
    return (doc.get("analysisMode", "simulation"),
            doc.get("safetyStandard", "ISO26262"))


async def sync_component_rows(db: Any, document_id: str, component_id: str, *,
                              reason: str) -> None:
    """Re-sync the stored FMEDA rows of one component.

    `reason` names the trigger ("modes_put", "apply_to_type", "source_scope",
    "rate_override", "recompute", "add_failure_mode", ...) for the log.
    """
    from app.repositories.effects_repo import EffectsRepo
    from app.repositories.fault_run_repo import FaultRunRepo
    from app.repositories.fmeda_sheet_repo import FmedaSheetRepo
    from app.repositories.reliability_component_repo import ReliabilityComponentRepo
    from app.services.fmeda_ai_service import FmedaAiService

    sheet_repo = FmedaSheetRepo(db)
    stored = await sheet_repo.get(document_id)
    if stored is None:
        return
    settings = await _document_settings(db, document_id)
    if settings is None:
        return
    # The safety standard decides how a new row is assessed and how every
    # row is rated (feature 19), threaded the same way analysisMode is.
    analysis_mode, standard = settings
    comp_repo = ReliabilityComponentRepo(db)
    comp = await comp_repo.get(component_id)
    if comp is None or str(comp.get("documentId")) != str(document_id):
        logger.warning("fmeda sync (%s): component %s is not in document %s",
                       reason, component_id, document_id)
        return

    simulated = analysis_mode != "standards"
    sheet = FmedaSheet.model_validate(stored)
    effects = await EffectsRepo(db).get(document_id)
    live_effects = list(effects["systemEffects"])
    live_ids = {str(e.get("id", "")) for e in live_effects}

    existing = [r for r in sheet.rows if r.component_id == component_id]
    # Rows under a since-deleted effect are refreshed, never multiplied: the
    # effect is offered to the builder only so its stored rows can match.
    orphan_effects: dict[str, dict[str, Any]] = {}
    for r in existing:
        if r.system_effect_id not in live_ids:
            orphan_effects.setdefault(r.system_effect_id, {
                "id": r.system_effect_id, "title": r.system_effect_title})

    run = None
    pin_sets: dict[tuple[str, str], list] = {}
    if simulated:
        # The evidence a new or restored row takes is the campaign the sheet
        # was generated from, never a newer one: mixing campaigns in one
        # sheet would make its simulationRunId a lie.
        if sheet.simulation_run_id:
            run = await FaultRunRepo(db).get(sheet.simulation_run_id)
        supply_net = ((run or {}).get("settings") or {}).get("supplyNet")
        pin_sets = await pin_sets_for(db, document_id, [comp], supply_net)

    service = FmedaSheetService()
    wanted = service.component_rows(
        comp, live_effects + list(orphan_effects.values()),
        service._index_simulation(run, pin_sets), pin_sets)
    block, new_rows = merge_component_rows(
        existing, wanted, mode_configs(comp), live_ids)

    if new_rows:
        await FmedaAiService().fill_rows(
            new_rows, live_effects, effects["safetyMeasures"],
            simulated=simulated, **ai_standard_kwargs(standard))

    # The component's block goes where its rows were, so the sheet keeps its
    # order; a component the sheet did not have yet is appended.
    rows: list[FmedaRow] = []
    placed = False
    for r in sheet.rows:
        if r.component_id == component_id:
            if not placed:
                rows.extend(block)
                placed = True
            continue
        rows.append(r)
    if not placed:
        rows.extend(block)
    for number, r in enumerate(rows, start=1):
        r.row_number = number
    sheet.rows = rows

    # Warnings describe the components in the sheet as they are NOW (an
    # unanalysed part just got modes, a sum was fixed), so they are rebuilt
    # rather than patched.
    in_sheet = {r.component_id for r in rows}
    components = [c for c in await comp_repo.list_by_document(document_id)
                  if str(c.get("id")) in in_sheet]
    sheet.warnings = service.warnings(components)

    apply_rates(sheet, standard, live_ids)
    payload = sheet.model_dump(by_alias=True)
    before = {k: stored.get(k) for k in ("rows", "warnings")}
    if before == {k: payload[k] for k in ("rows", "warnings")}:
        return
    await sheet_repo.replace(document_id, payload)
    logger.info("fmeda sync (%s): component %s, %d rows (%d new)",
                reason, component_id, len(block), len(new_rows))
