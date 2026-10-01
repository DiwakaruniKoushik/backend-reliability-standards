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
"""

from __future__ import annotations

import logging
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from app.models.fmeda_sheet import FmedaRow, FmedaSheet

logger = logging.getLogger(__name__)

NOT_SIMULATED = ("not simulated - this failure mode has no circuit "
                 "representation, or was not part of the last campaign")

#: The failure-mode label on an `incomplete` placeholder row -- a component that
#: is in the sheet but has no computed mode split yet. Reads as a plain fact, not
#: a mode name, so it is never mistaken for a real Annex A mode.
NOT_ANALYSED = "(not analysed)"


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
        number = 0
        # Components in the sheet but not yet analysed, by reason. Named, not
        # just counted: "9 of 12" tells a reviewer the sheet is partial, but
        # only the names tell them WHICH parts to go analyse. These now still
        # produce rows (inert `incomplete` placeholders, below), so nothing
        # vanishes from the sheet -- the lists drive the warning only.
        not_calculated: list[str] = []
        no_mode_split: list[str] = []

        for comp in components:
            comp_id = str(comp.get("id", ""))
            name = (comp.get("name") or "").strip()
            # `breakdown` is None for a draft row (ReliabilityComponentRepo
            # returns it that way rather than inventing one on read).
            breakdown = comp.get("breakdown") or {}
            # lambda_op is INSIDE breakdown, alongside the mode split -- not on
            # the component root. Reading it from the root yields 0.0 silently
            # and every failure rate in the sheet comes out zero.
            lam = float(breakdown.get("lambda_op") or 0.0)
            # BOM quantity multiplier (F1.2) -- see the module docstring. Floored
            # at 1 defensively (the repo already floors it on write; this covers
            # a hand-built component dict, e.g. add_failure_mode's single-row
            # rebuild in api/v1/fmeda_sheet.py) so a missing/zero/corrupt value
            # can never zero out or invert a row's rate.
            quantity = int(comp.get("quantity") or 1)
            if quantity < 1:
                quantity = 1
            modes = breakdown.get("modes") or []

            if not modes:
                # No computed mode split -- but the component is STILL put in the
                # sheet, as one inert placeholder row per system effect, so it is
                # visible and can be analysed (Add-failure-mode) or hand-filled
                # rather than silently dropped. `incomplete` marks it: zero rate,
                # no AI, never read as coverage. Its label also drives the warning
                # below, split by reason (draft vs a rate with no split).
                label = name or (f"unnamed component {comp_id}" if comp_id
                                 else "an unnamed component")
                (not_calculated if not breakdown else no_mode_split).append(label)
                for eff in effects:
                    number += 1
                    sheet.rows.append(FmedaRow(
                        id=f"row_{uuid.uuid4().hex[:10]}",
                        rowNumber=number,
                        componentId=comp_id,
                        componentName=name,
                        # The component's own lambda when it has one (the
                        # no-mode-split case), else 0 (a draft). Either way the
                        # per-mode rate is 0 -- there is no mode to apportion it
                        # to -- so this row adds nothing to any metric total.
                        componentFailureRate=lam,
                        failureMode=NOT_ANALYSED,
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
                continue

            for m in modes:
                mode = m.get("mode", "")
                alpha = float(m.get("percent") or 0.0)
                lambda_mode = float(m.get("lambda_mode") or m.get("lambdaMode") or 0.0)

                # An IC mode the planner expands per pin (feature 11, D4) gets
                # one row per pin instead of one row for the whole part. Every
                # OTHER mode -- and every IC mode when the document has no
                # netlist to expand against (pin_sets empty) -- keeps today's
                # single part-level row, below.
                targets = (pin_sets or {}).get((name.lower(), mode))
                if targets:
                    n = len(targets)
                    for target in targets:
                        observed = by_fault.get((name.lower(), mode, target.pin))
                        measured = bool(observed and observed["ok"])
                        for eff in effects:
                            number += 1
                            sheet.rows.append(FmedaRow(
                                id=f"row_{uuid.uuid4().hex[:10]}",
                                rowNumber=number,
                                componentId=comp_id,
                                componentName=name,
                                componentFailureRate=lam,
                                failureMode=mode,
                                # D3: the mode's alpha and lambda x alpha are
                                # SHARED across its pins -- the part's total
                                # (and so SPFM/LFM's denominators) is unchanged.
                                failureModeDistribution=alpha / n,
                                failureRateFm=(lambda_mode * quantity) / n,
                                pin=target.pin,
                                pinNet=target.net,
                                localEffect=(observed["text"] if observed
                                            else NOT_SIMULATED),
                                simulated=measured,
                                simulationDetected=(
                                    observed["detected"] if measured else None),
                                systemEffectId=str(eff.get("id", "")),
                                systemEffectTitle=str(eff.get("title", "")),
                            ))
                    continue

                # lambda x alpha for ONE part, x quantity identical parts (F1.2)
                # -- see "THE QUANTITY MULTIPLIER" above. quantity is 1 for any
                # row this feature did not touch, so this is unchanged for them.
                fm_rate = lambda_mode * quantity
                observed = by_fault.get((name.lower(), mode))
                # "ok" means the campaign reached a verdict. A non-ok entry
                # is still present in the index (see _index_simulation) but
                # must not read as simulated=True -- no measurement was
                # obtained, only an attempt.
                measured = bool(observed and observed["ok"])

                for eff in effects:
                    number += 1
                    sheet.rows.append(FmedaRow(
                        id=f"row_{uuid.uuid4().hex[:10]}",
                        rowNumber=number,
                        componentId=comp_id,
                        componentName=name,
                        componentFailureRate=lam,
                        failureMode=mode,
                        failureModeDistribution=alpha,
                        failureRateFm=fm_rate,
                        localEffect=(observed["text"] if observed else NOT_SIMULATED),
                        simulated=measured,
                        simulationDetected=(observed["detected"] if measured else None),
                        systemEffectId=str(eff.get("id", "")),
                        systemEffectTitle=str(eff.get("title", "")),
                    ))

        skipped = len(not_calculated) + len(no_mode_split)
        if skipped:
            sheet.warnings.append(
                f"{skipped} of {len(components)} components are in the sheet but "
                "not yet analysed. Their failure modes have not been computed, "
                "so their failure rate is not yet counted in the metrics below "
                "-- add failure modes to them, or calculate them on the "
                "Components step, then regenerate. They appear as placeholder "
                "rows marked incomplete, never as coverage.")
            if not_calculated:
                sheet.warnings.append(
                    "No failure rate has been calculated yet (still a draft): "
                    + ", ".join(not_calculated)
                    + ". Calculate these on the Components step, then "
                      "regenerate the sheet.")
            if no_mode_split:
                sheet.warnings.append(
                    "A failure rate exists but nothing splits it into failure "
                    "modes, so there is nothing to assess yet: "
                    + ", ".join(no_mode_split)
                    + ". Recalculate these on the Components step, then "
                      "regenerate the sheet.")

        return sheet

    @staticmethod
    def _index_simulation(
        run: Optional[dict[str, Any]],
        pin_sets: Optional[dict[tuple[str, str], list]] = None,
    ) -> dict:
        """(designator, mode) -> what the campaign observed or attempted, for
        a part-level row; ALSO (designator, mode, pin) -> the same, for one
        pin's own row (feature 11).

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

        One mode can have SEVERAL runs: the plan expands an IC's stuck-at and
        open-circuit modes to one fault per pin. For the part-level entry they
        are gathered before a verdict is drawn, and the mode reads as detected
        if any pin detected it -- the same rule as the campaign's own coverage
        (FaultSimulationService._tally). Keeping only the last pin's run let
        the sheet say "not detected" for a mode the coverage counted.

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
        consults `by_pin` (it looks up the two-tuple key), so gating here just
        keeps this fallback from manufacturing a pin for a mode that never had
        one.
        """
        pin_sets = pin_sets or {}
        grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
        by_pin: dict[tuple[str, str, int], dict[str, Any]] = {}
        for r in (run or {}).get("runs") or []:
            designator = str(r.get("designator", "")).lower()
            mode = r.get("mode", "")
            grouped.setdefault((designator, mode), []).append(r)
            pin = _pin_of(r)
            if (pin is None and mode == "open_circuit"
                    and (designator, mode) in pin_sets):
                pin = 0
            if pin is not None:
                by_pin[(designator, mode, pin)] = _observe([r])
        result: dict[tuple, dict[str, Any]] = {
            key: _observe(runs) for key, runs in grouped.items()}
        result.update(by_pin)
        return result


_PIN_IN_LABEL = re.compile(r":pin(\d+)_")
#: A drift mode's simulated percentage, carried on its fault label as
#: `[pct=-20]` (feature 12). Absent from every other mode's label. The
#: planner formats pct with Python's `{v:g}`, which switches to exponent
#: notation for a small-magnitude value (1e-05, not 0.00001) -- the exponent
#: is optional in this pattern so that label still parses, instead of silently
#: not matching and reading as no pct at all (Minor 7).
_DRIFT_PCT_IN_LABEL = re.compile(r"\[pct=([-+]?\d+(?:\.\d+)?(?:e[-+]?\d+)?)\]")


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


def _drift_prefix(r: dict[str, Any]) -> str:
    """"at -20% drift: " for a `drift` mode's run, read from its label's
    `[pct=<v>]` (feature 12, D7). "" for any other mode, or a drift run with
    no `pct` in its label (stored before this feature)."""
    if r.get("mode") != "drift":
        return ""
    m = _DRIFT_PCT_IN_LABEL.search(str(r.get("label", "")))
    return f"at {float(m.group(1)):+g}% drift: " if m else ""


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


def _observe(runs: list[dict[str, Any]]) -> dict[str, Any]:
    """One mode's verdict from all of its runs."""
    ok_runs = [r for r in runs if r.get("status") == "ok"]
    if len(runs) == 1:
        r = runs[0]
        if ok_runs:
            reasons = r.get("reasons") or []
            text = reasons[0] if reasons else "simulated"
            return {"ok": True,
                    "text": _drift_prefix(r) + text,
                    "detected": bool(r.get("detected"))}
        return {"ok": False,
                "text": ("simulation attempted but produced no result: "
                         f"{_failure_detail(r)}"),
                "detected": None}

    failed = [r for r in runs if r.get("status") != "ok"]
    if not ok_runs:
        return {"ok": False,
                "text": ("simulation attempted but produced no result: "
                         + "; ".join(f"{_pins([r])}: {_failure_detail(r)}"
                                     for r in failed)),
                "detected": None}

    hits = [r for r in ok_runs if r.get("detected")]
    misses = [r for r in ok_runs if not r.get("detected")]
    parts: list[str] = []
    if hits:
        reasons = hits[0].get("reasons") or []
        parts.append(f"detected on {_pins(hits)}: "
                     f"{reasons[0] if reasons else 'simulated'}")
    if misses:
        parts.append(f"not detected on {_pins(misses)}")
    parts.extend(f"no result on {_pins([r])}: {_failure_detail(r)}"
                 for r in failed)
    return {"ok": True, "text": "; ".join(parts), "detected": bool(hits)}
