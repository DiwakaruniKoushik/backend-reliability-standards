# app/services/fmeda_sheet_service.py
"""
Build the FMEDA form sheet from what the document already knows.

CARTESIAN, LIKE FMEDA
    One row per (component, failure mode, system effect). A mode that is a
    single line in the failure-mode table becomes one row per effect here.

WHAT GENERATION DOES AND DOES NOT DECIDE
    It states facts: lambda, alpha, lambda x alpha, and what the simulation
    observed. It asserts NO safety judgement -- every row is left at
    FmedaRow's default residualSafetyViolation (True, "needs evaluation") with
    an empty rationale, so a sheet that has not been through the AI or a human
    is visibly undecided rather than quietly claiming everything is safe.

THE LOCAL EFFECT
    Three situations, three distinct texts -- a safety reviewer must be able
    to tell them apart, because they carry different consequences:
      - measured: the campaign exercised this mode and reached a verdict.
        The text is the campaign's own reason string, the same text the
        results table shows.
      - attempted but produced no result: the campaign tried this mode and
        it errored or failed to converge. This is an open risk -- nobody has
        verified the effect -- and the text names what happened so it is
        never mistaken for an accepted limitation.
      - never runnable: no circuit representation, or not part of the last
        campaign. This is the accepted-limitation case.
    All three carry failure rate and must appear as a row regardless of
    which applies; only "measured" sets simulated True.

EVERY COMPONENT IS IN THE SHEET
    A component with a computed failure-mode split becomes its Cartesian rows
    (above). A component WITHOUT one -- still a draft, or calculated but never
    split into modes -- is no longer dropped: it becomes one inert `incomplete`
    placeholder row per system effect (failureRateFm 0, no AI, empty local
    effect, failure mode "(not analysed)"). This keeps every part VISIBLE and
    available for Add-failure-mode or hand-filling, and closes the old failure
    mode where a sheet quietly covered fewer parts than the bill of materials
    and so read BETTER than the real circuit -- the one direction a safety
    artifact must never be wrong in. An incomplete row carries zero rate, so it
    never inflates a metric, and fmeda_metrics reports it under incompleteRows,
    never as coverage.

WHAT `warnings` IS FOR
    Naming which components are in the sheet but not yet analysed, and why
    (draft vs a rate with no split), so the alert above the sheet says what is
    missing and what it costs. The placeholder rows make those parts visible IN
    the sheet; the warning tells the engineer they are a gap to close, not
    coverage.

THE QUANTITY MULTIPLIER (F1.2)
    A component created from a BOM line with Qty > 1 and no explicit
    designators (app/services/bom_parser.py) carries `quantity=N`: this ONE
    row stands in for N IDENTICAL physical parts. lambda (componentFailureRate)
    and alpha (failureModeDistribution) stay PER-UNIT -- they describe one
    instance of the part, exactly as "lambda and alpha carry through
    untouched" already pins -- but failureRateFm, the row's AGGREGATE
    contribution to the sheet (and from there to every metric total), is
    lambda x alpha x N. Applying the multiplier here, once, at the single
    place failureRateFm is computed, is what lets fmeda_math's residual/latent/
    dpfDetected (all derived FROM failureRateFm in _apply_rates) and
    fmeda_metrics.compute_metrics (which only ever sums what is already on the
    row) reflect it automatically, with nothing downstream re-applying it.
    quantity defaults to 1 (both on the stored component and, defensively,
    here) for every manual/netlist-derived/designator-expanded row, which is
    exactly one physical part -- so this is a no-op for every row this feature
    did not touch.

EFFECTIVE MODES, IDENTITY AND LABEL (feature batch 13-17, F13 D11)
    `breakdown.modes` holds the component's EFFECTIVE modes (contract C1): the
    standard split with the user's edits, removals and custom modes applied.
    A row carries the mode's identity key in `failureModeKey` (what the sync,
    the simulation link-up and the ReqIF ids key on) and its display label in
    `failureMode`, so renaming a mode changes the text and nothing else. The
    simulation runs are looked up by that identity key; the mechanism a mode
    is injected as (`simulateAs`) is recorded on the row next to its evidence.

SWEEPS ROLL UP CONSERVATIVELY (F14 S5, D14-1)
    A swept mode ran once per variant (+20% and -20% drift, say). Its row
    reads detected only if EVERY variant ran and was detected; one variant
    that was missed or failed makes it not detected. Lambda is not split
    across variants. Each variant's own outcome is kept in `variantResults`.
    This is the same rule as the campaign's coverage tally
    (FaultSimulationService._tally), so the sheet and the coverage figure
    agree (the lesson of feature 11).

STALE EVIDENCE
    A row's `simulateAs` and `modeParams` record the configuration its
    simulation evidence was produced with. When the mode is later remapped or
    its params change, the evidence describes a different fault: the row is
    marked `stale` and its local effect is prefixed "stale: re-run
    simulation" until a re-run (or a revert) brings them back in step.

EXTERNAL SOURCES (F15 D15-1)
    A V/I source row whose scope is external (`sourceScope` "external", or
    unset, which means external for a source) is outside the item. Its rows
    are kept as robustness evidence with lambda 0, marked `external`, and
    fmeda_metrics leaves them out of every total, never as coverage nor as a
    gap.
"""

from __future__ import annotations

import logging
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Iterable, Optional

from app.models.fmeda_sheet import FmedaRow, FmedaSheet
from app.models.mode_contract import mode_params, mode_simulate_as, mode_source
from app.services import iec61508
from app.services.fmeda_math import dpf_detected, row_failure_rates

logger = logging.getLogger(__name__)

NOT_SIMULATED = ("not simulated - this failure mode has no circuit "
                 "representation, or was not part of the last campaign")

#: The failure-mode label on an `incomplete` placeholder row -- a component that
#: is in the sheet but has no computed mode split yet. Reads as a plain fact, not
#: a mode name, so it is never mistaken for a real Annex A mode.
NOT_ANALYSED = "(not analysed)"

#: Prefix of a local effect whose campaign tried the fault and got nothing.
ATTEMPTED = "simulation attempted but produced no result"

#: Prefix put on a stale row's local effect (F13 D11).
STALE_PREFIX = "stale: re-run simulation - "

#: How external-source rows are described (F15 D15-1), e.g. in the export.
EXTERNAL_LABEL = "external supply, robustness evidence"

#: An effective-mode percent sum further than this from 100 is named in the
#: sheet warnings (F13 D2). Percent points, not a ratio.
SUM_TOLERANCE = 0.01

#: Start of the D2 warning, so a reader (and a test) can find it.
SUM_WARNING_PREFIX = "The failure-mode percentages do not add up to 100% for"


def is_external(comp: dict[str, Any]) -> bool:
    """True for a V/I source row whose faults are outside the item (D15-1).

    Only a source row (`request.source_kind` set) has a scope; on any other
    row `sourceScope` is ignored (contract C2). On a source, an unset scope
    means external: most schematic sources are test supplies."""
    if not (comp.get("request") or {}).get("source_kind"):
        return False
    return (comp.get("sourceScope") or "external") == "external"


def lambda_override_keys(breakdown: dict[str, Any]) -> list[str]:
    """The overridden terms of a breakdown's lambda (contract C7), sorted."""
    return sorted((breakdown.get("overrides") or {}).keys())


def ai_standard_kwargs(standard: str) -> dict[str, str]:
    """The keyword FmedaAiService.fill_rows takes for the document's safety
    standard: {"standard": "IEC61508"} on an IEC 61508 document, {} on an
    ISO 26262 one, so every ISO 26262 call stays exactly what it was before
    feature 19 (fill_rows defaults to ISO26262)."""
    return {"standard": standard} if standard == "IEC61508" else {}


def apply_rates(sheet: FmedaSheet, standard: str = "ISO26262",
                effect_ids: Optional[Iterable[str]] = None) -> FmedaSheet:
    """Recompute every row's rates from its failureRateFm and its judgement
    columns. The server always owns them: a save, a generate and a sync all
    end here.

    `standard` is the document's safetyStandard (feature 19). Under ISO 26262
    (the default, and every document before the field existed) this is the
    residual, latent and detected-dual-point arithmetic it always was, and the
    IEC 61508 columns stay None. Under IEC 61508 see _apply_iec61508_rates;
    `effect_ids` are the document's current system effect ids, which decide
    the counted rows there (ignored under ISO 26262)."""
    if standard == "IEC61508":
        return _apply_iec61508_rates(sheet, effect_ids)
    for row in sheet.rows:
        residual, latent = row_failure_rates(
            row.failure_rate_fm,
            row.residual_safety_violation, row.residual_coverage,
            row.latent_safety_violation, row.latent_coverage,
        )
        row.residual_failure_rate = residual
        row.latent_failure_rate = latent
        # The detected dual-point share: base x cov_residual when the row
        # carries a residual violation, else 0. This is the per-row value
        # fmeda_metrics sums into totalDpfDet, through the one shared helper.
        row.dpf_detected = dpf_detected(
            row.failure_rate_fm,
            row.residual_safety_violation, row.residual_coverage,
        )
        # The IEC 61508 columns mean nothing on an ISO 26262 row. Cleared
        # here so a client cannot park a value in them that a later reader
        # (an export, a snapshot) might take for a real classification.
        row.failure_class = None
        row.lambda_s = row.lambda_dd = row.lambda_du = None
        row.sff_excluded_by = None
    return sheet


def _apply_iec61508_rates(sheet: FmedaSheet,
                          effect_ids: Optional[Iterable[str]]) -> FmedaSheet:
    """The IEC 61508 rates (feature 19, D19-1/D19-2).

    Per row: an unset failureClass becomes "dangerous" (an unassessed row must
    carry its whole rate as lambda_DU, see iec61508's module docstring);
    residualSafetyViolation is DERIVED as failureClass == "dangerous", so any
    code that still reads the flag (the ReqIF links, the sheet's tint) stays
    right; the ISO 26262 residual, latent and dpf rates are 0, because the
    61508 sheet has no latent block and no PMHF; lambda_S/DD/DU come from
    iec61508.rates. Then the counted row of each (component, mode key, pin) is
    marked by iec61508.annotate_sff against `effect_ids`, the same live-row
    rule the metrics and the export use. None means "every effect a row
    names is current" (a caller with no effect list, such as a unit test);
    every route and the sync pass the document's effects."""
    for row in sheet.rows:
        if row.failure_class is None:
            row.failure_class = "dangerous"
        row.residual_safety_violation = row.failure_class == "dangerous"
        row.residual_failure_rate = 0.0
        row.latent_failure_rate = 0.0
        row.dpf_detected = 0.0
        row.lambda_s, row.lambda_dd, row.lambda_du = iec61508.rates(
            row.failure_rate_fm, row.failure_class, row.residual_coverage)

    # annotate_sff works on the camelCase dicts the metrics read, so it is
    # handed a minimal view of each row and its verdict copied back.
    views = [{"id": r.id, "rowNumber": r.row_number,
              "componentId": r.component_id,
              "failureModeKey": r.failure_mode_key,
              "failureMode": r.failure_mode, "pin": r.pin,
              "failureClass": r.failure_class,
              "residualCoverage": r.residual_coverage,
              "external": r.external, "incomplete": r.incomplete,
              "systemEffectId": r.system_effect_id} for r in sheet.rows]
    if effect_ids is None:
        effect_ids = {r.system_effect_id for r in sheet.rows}
    iec61508.annotate_sff(views, effect_ids)
    for row, view in zip(sheet.rows, views):
        row.sff_excluded_by = view["sffExcludedBy"]
    return sheet


class FmedaSheetService:
    """Pure with respect to the database: handed rows, returns a sheet."""

    def generate(
        self,
        document_id: str,
        components: list[dict[str, Any]],
        effects: list[dict[str, Any]],
        run: Optional[dict[str, Any]] = None,
        pin_sets: Optional[dict[tuple[str, str], list]] = None,
    ) -> FmedaSheet:
        sheet = FmedaSheet(
            documentId=document_id,
            generatedAt=datetime.now(timezone.utc).isoformat(),
            simulationRunId=(run or {}).get("id"),
        )

        # Unreachable over HTTP -- generate_sheet (api/v1/fmeda_sheet.py) 422s
        # on an empty effects list before it ever calls this service, so a
        # caller can act on the error rather than read a warning on an empty
        # sheet. Kept because this service is also called directly (and unit
        # tested that way), and a silently empty sheet is the failure mode this
        # whole channel exists to prevent.
        if not effects:
            sheet.warnings.append(
                "no system effect has been defined, so no rows could be "
                "generated; add at least one on the Effects step")
            return sheet

        if not components:
            sheet.warnings.append(
                "this document has no components, so the sheet is empty and "
                "every metric computed from it is meaningless; add the bill "
                "of materials on the Components step")
            return sheet

        by_fault = self._index_simulation(run, pin_sets)
        for comp in components:
            sheet.rows.extend(
                self.component_rows(comp, effects, by_fault, pin_sets))
        for number, row in enumerate(sheet.rows, start=1):
            row.row_number = number
        sheet.warnings.extend(self.warnings(components))
        return sheet

    def component_rows(
        self,
        comp: dict[str, Any],
        effects: list[dict[str, Any]],
        by_fault: dict,
        pin_sets: Optional[dict[tuple[str, str], list]] = None,
    ) -> list[FmedaRow]:
        """One component's rows: its effective modes x pins x system effects,
        or one `incomplete` placeholder per effect when it has no modes.

        Shared by generate (every component) and the in-place sync
        (app/services/fmeda_sync.py, one component), so a synced row and a
        generated row can never be built two different ways. Row numbers are
        left at 0: the caller numbers the whole sheet."""
        comp_id = str(comp.get("id", ""))
        name = (comp.get("name") or "").strip()
        # `breakdown` is None for a draft row (ReliabilityComponentRepo
        # returns it that way rather than inventing one on read).
        breakdown = comp.get("breakdown") or {}
        external = is_external(comp)
        # lambda_op is INSIDE breakdown, alongside the mode split -- not on
        # the component root. Reading it from the root yields 0.0 silently
        # and every failure rate in the sheet comes out zero. An external
        # source's lambda is fixed at 0 (D15-1): its faults are evidence about
        # the item's robustness, not part of the item's failure rate.
        lam = 0.0 if external else float(breakdown.get("lambda_op") or 0.0)
        # BOM quantity multiplier (F1.2) -- see the module docstring. Floored
        # at 1 defensively (the repo already floors it on write; this covers
        # a hand-built component dict) so a missing/zero/corrupt value can
        # never zero out or invert a row's rate.
        quantity = int(comp.get("quantity") or 1)
        if quantity < 1:
            quantity = 1
        overrides = lambda_override_keys(breakdown)
        common = {
            "componentId": comp_id,
            "componentName": name,
            "componentFailureRate": lam,
            "external": external,
            "lambdaSource": "overridden" if overrides else "calculated",
            "lambdaOverrides": overrides,
        }
        modes = breakdown.get("modes") or []
        rows: list[FmedaRow] = []

        if not modes:
            # No computed mode split -- but the component is STILL put in the
            # sheet, as one inert placeholder row per system effect, so it is
            # visible and can be analysed (Add-failure-mode) or hand-filled
            # rather than silently dropped. `incomplete` marks it: zero rate,
            # no AI, never read as coverage.
            for eff in effects:
                rows.append(FmedaRow(
                    id=_new_row_id(),
                    rowNumber=0,
                    **common,
                    failureMode=NOT_ANALYSED,
                    failureModeKey=NOT_ANALYSED,
                    # The component's own lambda when it has one (the
                    # no-mode-split case), else 0 (a draft). Either way the
                    # per-mode rate is 0 -- there is no mode to apportion it
                    # to -- so this row adds nothing to any metric total.
                    failureModeDistribution=0.0,
                    failureRateFm=0.0,
                    localEffect="",
                    simulated=False,
                    simulationDetected=None,
                    incomplete=True,
                    systemEffectId=str(eff.get("id", "")),
                    systemEffectTitle=str(eff.get("title", "")),
                    # The AI is deliberately NOT run on a placeholder, so it
                    # must not read as AI-decided. "unavailable" is the honest
                    # provenance -- the same marker the AI path uses when no
                    # verdict was obtained -- so the row shows as unassessed
                    # rather than quietly attributed to the assistant.
                    residualSource="unavailable",
                ))
            return rows

        for m in modes:
            mode = str(m.get("mode", ""))
            alpha = float(m.get("percent") or 0.0)
            lambda_mode = (0.0 if external else
                           float(m.get("lambda_mode") or m.get("lambdaMode") or 0.0))
            mode_fields = {
                # The display label; the identity key travels separately so
                # a rename changes this text and nothing else.
                "failureMode": str(m.get("label") or mode),
                "failureModeKey": mode,
                "modeSource": mode_source(m),
                "modeNote": m.get("note"),
                "modeDescription": m.get("description"),
            }
            mech = mode_simulate_as(m)
            params = dict(mode_params(m))

            # An IC mode the planner expands per pin (feature 11, D4) gets
            # one row per pin instead of one row for the whole part. Every
            # OTHER mode -- and every IC mode when the document has no
            # netlist to expand against (pin_sets empty) -- keeps a single
            # part-level row, below.
            targets = (pin_sets or {}).get((name.lower(), mode))
            if targets:
                n = len(targets)
                for target in targets:
                    evidence = _evidence(
                        by_fault.get((name.lower(), mode, target.pin)), mech, params)
                    for eff in effects:
                        rows.append(FmedaRow(
                            id=_new_row_id(),
                            rowNumber=0,
                            **common,
                            **mode_fields,
                            **evidence,
                            # D3: the mode's alpha and lambda x alpha are
                            # SHARED across its pins -- the part's total (and
                            # so SPFM/LFM's denominators) is unchanged.
                            failureModeDistribution=alpha / n,
                            failureRateFm=(lambda_mode * quantity) / n,
                            pin=target.pin,
                            pinNet=target.net,
                            systemEffectId=str(eff.get("id", "")),
                            systemEffectTitle=str(eff.get("title", "")),
                        ))
                continue

            # lambda x alpha for ONE part, x quantity identical parts (F1.2)
            # -- see "THE QUANTITY MULTIPLIER" above. quantity is 1 for any
            # row this feature did not touch, so this is unchanged for them.
            evidence = _evidence(by_fault.get((name.lower(), mode)), mech, params)
            for eff in effects:
                rows.append(FmedaRow(
                    id=_new_row_id(),
                    rowNumber=0,
                    **common,
                    **mode_fields,
                    **evidence,
                    failureModeDistribution=alpha,
                    failureRateFm=lambda_mode * quantity,
                    systemEffectId=str(eff.get("id", "")),
                    systemEffectTitle=str(eff.get("title", "")),
                ))
        return rows

    @staticmethod
    def warnings(components: list[dict[str, Any]]) -> list[str]:
        """What the alert above the sheet says about these components.

        Naming which components are in the sheet but not yet analysed, and
        why (draft vs a rate with no split), so the alert says what is
        missing and what it costs; and naming every component whose effective
        mode percentages do not add up to 100% (F13 D2: warn, never block,
        never normalise). An external source is never a gap (D15-1), so it is
        not named as unanalysed."""
        out: list[str] = []
        not_calculated: list[str] = []
        no_mode_split: list[str] = []
        off_sum: list[str] = []
        for comp in components:
            comp_id = str(comp.get("id", ""))
            name = (comp.get("name") or "").strip()
            label = name or (f"unnamed component {comp_id}" if comp_id
                             else "an unnamed component")
            breakdown = comp.get("breakdown") or {}
            modes = breakdown.get("modes") or []
            if not modes:
                if not is_external(comp):
                    (not_calculated if not breakdown else no_mode_split).append(label)
                continue
            total = sum(float(m.get("percent") or 0.0) for m in modes)
            if abs(total - 100.0) > SUM_TOLERANCE:
                off_sum.append(f"{label} ({round(total, 2):g}%)")

        skipped = len(not_calculated) + len(no_mode_split)
        if skipped:
            out.append(
                f"{skipped} of {len(components)} components are in the sheet but "
                "not yet analysed. Their failure modes have not been computed, "
                "so their failure rate is not yet counted in the metrics below "
                "-- add failure modes to them, or calculate them on the "
                "Components step, then regenerate. They appear as placeholder "
                "rows marked incomplete, never as coverage.")
            if not_calculated:
                out.append(
                    "No failure rate has been calculated yet (still a draft): "
                    + ", ".join(not_calculated)
                    + ". Calculate these on the Components step, then "
                      "regenerate the sheet.")
            if no_mode_split:
                out.append(
                    "A failure rate exists but nothing splits it into failure "
                    "modes, so there is nothing to assess yet: "
                    + ", ".join(no_mode_split)
                    + ". Recalculate these on the Components step, then "
                      "regenerate the sheet.")
        if off_sum:
            out.append(
                f"{SUM_WARNING_PREFIX}: " + ", ".join(off_sum)
                + ". The sheet uses the percentages as they are; adjust them "
                  "on the Failure modes step if that is not intended.")
        return out

    @staticmethod
    def _index_simulation(
        run: Optional[dict[str, Any]],
        pin_sets: Optional[dict[tuple[str, str], list]] = None,
    ) -> dict:
        """(designator, mode) -> what the campaign observed or attempted, for
        a part-level row; ALSO (designator, mode, pin) -> the same, for one
        pin's own row (feature 11). `mode` is the mode's IDENTITY key (a run
        carries it in `mode`; the mechanism is in `simulateAs`).

        Keyed case-insensitively on the designator: the netlist and the BOM
        disagree about case ("RB" vs "Rb") and a case-sensitive lookup would
        silently mark every simulated mode as not simulated.

        A non-"ok" entry is kept, not discarded. A fault the campaign tried
        that then errored or failed to converge is a different situation from
        one with no circuit representation at all: the first is an open risk
        that should prompt a re-run or manual analysis, the second is an
        accepted structural limitation. Discarding the entry here would
        collapse both into the same "not simulated" text and hide that
        difference from a safety reviewer.

        One mode can have SEVERAL runs, in two independent directions:
          - pins: the plan expands an IC's stuck-at and open-circuit modes to
            one fault per pin. For the part-level entry the pins are gathered
            before a verdict is drawn, and the mode reads as detected if any
            pin detected it.
          - variants (F14): a swept mode runs once per parameter value. Within
            one pin (or one part-level fault) the variants roll up
            conservatively (D14-1): detected only if every variant ran OK and
            was detected. The campaign coverage (_tally) uses the same rule.

        For the per-pin entry, each run is indexed on its OWN pin, read from
        the run's `pin` field or, for a run stored before that field existed,
        parsed from its fault label (`_pin_of`). A pin the last campaign did
        not run has no entry here, which the caller reads as not simulated --
        this is how an older campaign's open-circuit run (pin 0 only, before
        66461ec) leaves every other pin's row unfilled rather than crashing.

        An open-circuit run with NEITHER a `pin` field nor a `:pin(\\d+)_` in
        its label (spec D12) predates per-pin expansion entirely -- it ran on
        pin 0 only. It is read as pin 0, but ONLY for a (designator, mode)
        `pin_sets` says is being built as per-pin rows: a part-level row never
        consults the per-pin entries (it looks up the two-tuple key), so
        gating here just keeps this fallback from manufacturing a pin for a
        mode that never had one.
        """
        pin_sets = pin_sets or {}
        grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
        by_pin: dict[tuple[str, str, int], list[dict[str, Any]]] = {}
        for r in (run or {}).get("runs") or []:
            designator = str(r.get("designator", "")).lower()
            mode = r.get("mode", "")
            grouped.setdefault((designator, mode), []).append(r)
            pin = _pin_of(r)
            if (pin is None and mode == "open_circuit"
                    and (designator, mode) in pin_sets):
                pin = 0
            if pin is not None:
                by_pin.setdefault((designator, mode, pin), []).append(r)
        result: dict[tuple, dict[str, Any]] = {
            key: _observe(runs) for key, runs in grouped.items()}
        result.update({key: _observe_variants(runs)
                       for key, runs in by_pin.items()})
        return result


def _new_row_id() -> str:
    return f"row_{uuid.uuid4().hex[:10]}"


def _evidence(observed: Optional[dict[str, Any]], mech: Optional[str],
              params: dict[str, Any]) -> dict[str, Any]:
    """The row columns that come from the campaign, for a mode currently
    simulated as `mech` with its own `params`.

    `simulateAs` / `modeParams` record the configuration the evidence belongs
    to. When the run injected a different mechanism than the mode now asks
    for, the evidence describes another fault: the row is stale (F13 D11).
    The run does not record the mode's own params separately from the
    campaign's sweep values, so at generation only the mechanism is compared;
    the sync compares both against what the row recorded."""
    if observed is None:
        return {"localEffect": NOT_SIMULATED, "simulated": False,
                "simulationDetected": None, "variantResults": [],
                "simulateAs": mech, "modeParams": params, "stale": False}
    # "ok" means the campaign reached a verdict. A non-ok entry is still
    # present in the index (see _index_simulation) but must not read as
    # simulated=True -- no measurement was obtained, only an attempt.
    measured = bool(observed["ok"])
    stale = observed["mechanism"] != mech
    text = observed["text"]
    return {"localEffect": (STALE_PREFIX + text) if stale else text,
            "simulated": measured,
            "simulationDetected": observed["detected"] if measured else None,
            "variantResults": observed["variants"],
            "simulateAs": observed["mechanism"],
            "modeParams": params,
            "stale": stale}


_PIN_IN_LABEL = re.compile(r":pin(\d+)_")
#: The trailing `[k=v,...]` parameter block of a fault label, e.g.
#: `R1:drift#2[pct=-20]` (features 12 and 14). The planner formats values with
#: Python's `{v:g}`, which switches to exponent notation for a small magnitude
#: (1e-05, not 0.00001); float() parses both.
_PARAMS_IN_LABEL = re.compile(r"\[([^\[\]]*)\]\s*$")

#: How a percentage change reads for the mechanisms that take a signed `pct`
#: (drift, and the F15 source mechanisms): "at -20% drift", "at +20%
#: over-voltage". Any other mechanism falls back to its catalogue label.
_PCT_NOUNS = {
    "drift": "drift",
    "over_voltage": "over-voltage",
    "under_voltage": "under-voltage",
    "over_current": "over-current",
    "under_current": "under-current",
}


def _pin_of(r: dict[str, Any]) -> Optional[int]:
    """The run's pin: the `pin` field when a run carries one (feature 11,
    B2), else parsed from its fault label (`XU1:pin2_fixed_to_0`) for a run
    stored before that field existed. None when neither is present -- a
    part-level fault, or an open-circuit run from before 66461ec whose label
    names no pin at all."""
    pin = r.get("pin")
    if pin is not None:
        return int(pin)
    m = _PIN_IN_LABEL.search(str(r.get("label", "")))
    return int(m.group(1)) if m else None


def _mechanism(r: dict[str, Any]) -> Optional[str]:
    """The mechanism a run injected: its `simulateAs` (feature batch 13-17),
    else its mode key, which was the mechanism for every run stored before
    the identity and the mechanism were split."""
    return r.get("simulateAs") or r.get("mode") or None


def _params_of(r: dict[str, Any]) -> dict[str, float]:
    """The run's swept params (`variantParams`, F14) or, for any other run,
    the params its label carries (`[pct=-20]`). {} when neither."""
    if r.get("variantParams"):
        return {str(k): float(v) for k, v in r["variantParams"].items()}
    m = _PARAMS_IN_LABEL.search(str(r.get("label", "")))
    out: dict[str, float] = {}
    if m:
        for part in m.group(1).split(","):
            key, sep, value = part.partition("=")
            if not sep:
                continue
            try:
                out[key.strip()] = float(value)
            except ValueError:
                continue
    return out


def _noun(mech: Optional[str]) -> str:
    if not mech:
        return ""
    if mech in _PCT_NOUNS:
        return _PCT_NOUNS[mech]
    try:
        from app.engine.injection.recipes import MECHANISMS
        known = MECHANISMS.get(mech)
        if known is not None:
            return known.label.lower()
    except Exception:                                           # noqa: BLE001
        pass
    return mech.replace("_", " ")


def _change(r: dict[str, Any]) -> str:
    """What a run changed, in words: "+20% drift", "-20% over-voltage",
    "ohms=100000 forward leakage current drift". "" when the run carries no
    params (a plain open or short)."""
    params = _params_of(r)
    noun = _noun(_mechanism(r))
    if "pct" in params:
        return f"{params['pct']:+g}% {noun}".strip()
    if params:
        listed = ", ".join(f"{k}={v:g}" for k, v in sorted(params.items()))
        return f"{listed} {noun}".strip()
    return ""


def _param_prefix(r: dict[str, Any]) -> str:
    """"at -20% drift: " for a run whose label carries a signed `pct`
    (feature 12, D7; F15 P5: "at +20% over-voltage: "). "" for any other
    run, including a drift run stored before feature 12 with no `pct`."""
    if "pct" not in _params_of(r):
        return ""
    return f"at {_change(r)}: "


def _failure_detail(r: dict[str, Any]) -> str:
    """Why a run produced no result. A campaign stores the simulator's error
    as the run's first reason (FaultRunResult has no `error` field)."""
    reasons = r.get("reasons") or []
    return (r.get("error") or (reasons[0] if reasons else "")
            or r.get("status") or "unknown error")


def _pins(runs: list[dict[str, Any]]) -> str:
    """"pin 2" or "pins 0, 2", read from the fault labels (`XU1:pin2_...`)."""
    nums = []
    for r in runs:
        m = _PIN_IN_LABEL.search(str(r.get("label", "")))
        nums.append(m.group(1) if m else "?")
    return ("pin " if len(nums) == 1 else "pins ") + ", ".join(nums)


def _variant_result(r: dict[str, Any], index: int) -> dict[str, Any]:
    """One variant's sub-row (F14 S5): "at +20% drift: detected, DC shift on
    v(out): 3.30 -> 3.63"."""
    change = _change(r)
    where = f"at {change}" if change else f"variant {r.get('variant') or index}"
    ok = r.get("status") == "ok"
    if ok:
        reasons = r.get("reasons") or []
        detected = bool(r.get("detected"))
        text = (f"{where}: {'detected' if detected else 'not detected'}"
                + (f", {reasons[0]}" if reasons else ""))
    else:
        detected = None
        text = f"{where}: no result: {_failure_detail(r)}"
    return {"params": _params_of(r), "label": str(r.get("label", "")),
            "detected": detected, "text": text, "ok": ok}


def _observe_variants(runs: list[dict[str, Any]]) -> dict[str, Any]:
    """One fault's verdict -- one part-level fault, or one pin of a per-pin
    mode -- from all of its variant runs (one run when it was not swept).

    Conservative roll-up (D14-1): detected only if every variant ran OK and
    was detected. `ok` (a verdict was reached at all) is true when any
    variant ran, so a mode with one failed variant reads as simulated and not
    detected, never as unsimulated."""
    mech = _mechanism(runs[0])
    if len(runs) == 1:
        r = runs[0]
        if r.get("status") == "ok":
            reasons = r.get("reasons") or []
            text = reasons[0] if reasons else "simulated"
            return {"ok": True, "text": _param_prefix(r) + text,
                    "detected": bool(r.get("detected")),
                    "mechanism": mech, "variants": []}
        return {"ok": False,
                "text": f"{ATTEMPTED}: {_failure_detail(r)}",
                "detected": None, "mechanism": mech, "variants": []}

    ordered = sorted(enumerate(runs),
                     key=lambda pair: (pair[1].get("variant") or pair[0] + 1))
    variants = [_variant_result(r, i + 1) for i, r in ordered]
    if not any(v["ok"] for v in variants):
        return {"ok": False,
                "text": f"{ATTEMPTED}: " + "; ".join(v["text"] for v in variants),
                "detected": None, "mechanism": mech, "variants": variants}

    def where(v: dict[str, Any]) -> str:
        return v["text"].split(":", 1)[0]

    hits = [v for v in variants if v["ok"] and v["detected"]]
    if len(hits) == len(variants):
        return {"ok": True,
                "text": (f"detected at every one of {len(variants)} variants ("
                         + ", ".join(where(v) for v in hits) + ")"),
                "detected": True, "mechanism": mech, "variants": variants}
    misses = [v for v in variants if v["ok"] and not v["detected"]]
    failed = [v for v in variants if not v["ok"]]
    parts: list[str] = []
    if misses:
        parts.append("not detected " + ", ".join(where(v) for v in misses))
    parts.extend(v["text"] for v in failed)
    if hits:
        parts.append("detected " + ", ".join(where(v) for v in hits))
    return {"ok": True, "text": "; ".join(parts), "detected": False,
            "mechanism": mech, "variants": variants}


def _observe(runs: list[dict[str, Any]]) -> dict[str, Any]:
    """One mode's part-level verdict from all of its runs.

    Runs are first grouped by pin and each pin's variants rolled up
    (_observe_variants). A mode with one pin group (every part-level mode)
    is that group's verdict. A mode expanded per pin reads as detected if
    any pin detected it -- the rule a part-level row for a per-pin mode has
    always used (only reached when the document has no netlist to build
    per-pin rows from)."""
    by_pin: dict[Optional[int], list[dict[str, Any]]] = {}
    for r in runs:
        by_pin.setdefault(_pin_of(r), []).append(r)
    if len(by_pin) == 1:
        return _observe_variants(runs)

    verdicts = [(group, _observe_variants(group)) for group in by_pin.values()]
    mech = _mechanism(runs[0])
    variants = [v for _, verdict in verdicts for v in verdict["variants"]]
    failed = [(g, v) for g, v in verdicts if not v["ok"]]
    if len(failed) == len(verdicts):
        return {"ok": False,
                "text": (f"{ATTEMPTED}: "
                         + "; ".join(f"{_pins(g[:1])}: "
                                     f"{v['text'][len(ATTEMPTED) + 2:]}"
                                     for g, v in failed)),
                "detected": None, "mechanism": mech, "variants": variants}

    hits = [(g, v) for g, v in verdicts if v["ok"] and v["detected"]]
    misses = [(g, v) for g, v in verdicts if v["ok"] and not v["detected"]]
    parts: list[str] = []
    if hits:
        parts.append(f"detected on {_pins([g[0] for g, _ in hits])}: "
                     f"{hits[0][1]['text']}")
    if misses:
        parts.append(f"not detected on {_pins([g[0] for g, _ in misses])}")
    parts.extend(f"no result on {_pins(g[:1])}: "
                 f"{v['text'][len(ATTEMPTED) + 2:]}" for g, v in failed)
    return {"ok": True, "text": "; ".join(parts), "detected": bool(hits),
            "mechanism": mech, "variants": variants}
