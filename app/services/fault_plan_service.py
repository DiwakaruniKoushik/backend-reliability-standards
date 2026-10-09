# app/services/fault_plan_service.py
"""
Turn a document's computed failure modes into a simulation plan.

WHAT A PLAN IS
    Every tabulated failure mode in the document, sorted into two lists: those
    that can be injected into the stored netlist, and those that cannot -- each
    with a reason and, crucially, with its failure rate still attached.

WHY THE PLAN EXISTS SEPARATELY FROM THE RUN
    It needs no simulator, so it can be produced instantly and reviewed before
    anyone commits to a campaign that may take an hour. It is also where the
    honest accounting lives: the plan states what share of the document's
    failure rate a simulation could examine at all.

    That share is usually well under half. The modes norm emits 31 distinct mode
    keys; nine have a circuit representation. A user who sees "coverage 80%"
    without also seeing "of the 34% we could simulate" has been misled, so the
    two numbers are produced together, by the same code, and cannot be separated.

WHAT IT READS
    Component rows (name, mappingConfirmed, breakdown) and the stored netlist.
    It writes nothing back. No failure-rate number changes because fault
    injection exists.
"""

from __future__ import annotations

import logging
import re
from dataclasses import replace
from typing import Any, Optional

from app.engine.injection import (
    InjectionError,
    InjectionSpec,
    apply_fault,
    build_inventory,
    mechanism,
)
from app.engine.injection.netlist import Inventory, parse_cards
from app.engine.injection.recipes import RULE_VALUE_DRIFT
from app.models.fault_simulation import (
    ExcludedFault,
    ExclusionReason,
    FaultPlan,
    PlannedFault,
)
from app.services.pin_targets import PinTarget, pin_targets, positive_rail, supply_rails
from app.services.simulators.base import Dialect
from app.services.simulators.registry import DEFAULT_DIALECT, detect_dialect, get_dialect

logger = logging.getLogger(__name__)


def _find_element(inventory: Inventory, designator: str, dialect: Dialect,
                  netlist: str):
    """The netlist element for a BOM row's designator.

    `designator` is the schematic name the BOM row carries (e.g. "R1"), but for
    a dialect that mangles the card (Altium: "RR1") the netlist inventory is
    keyed by the CARD name. Try the schematic name first -- correct for
    LTspice and for a bare card Altium leaves alone -- and only fall back to
    the dialect's resolved card name when that misses, so a genuinely absent
    designator still fails the lookup honestly.
    """
    if not designator:
        return None
    element = inventory.by_designator(designator)
    if element is None:
        card_name = dialect.to_card(designator, netlist)
        if card_name != designator:
            element = inventory.by_designator(card_name)
    return element


def _resolve_dialect(netlist_text: str, dialect: Optional[Dialect]) -> Dialect:
    """The caller's dialect if it gave one, otherwise the one the netlist itself
    indicates -- so stripping directives never assumes LTspice for a deck that
    says it is something else."""
    if dialect is not None:
        return dialect
    return get_dialect(detect_dialect(netlist_text, default=DEFAULT_DIALECT).name)


def _describe_for_user(detail: str, card_name: str, schematic_name: str) -> str:
    """An InjectionError's message names the netlist CARD, because that is
    what `apply_fault` matches against. A user reads an exclusion detail
    against the schematic, so the display name is substituted back in before
    it is stored. Done textually, on the finished string, rather than by
    threading a dialect into app/engine/injection/rules.py: that module is
    deliberately pure and dialect-agnostic (see its module docstring), and
    every current and future InjectionError message is covered this way
    without it knowing dialects exist. A no-op for LTspice and for a bare
    Altium card, where the two names are identical.
    """
    if card_name and card_name != schematic_name:
        return detail.replace(card_name, schematic_name)
    return detail


_LABEL_PARAMS_SUFFIX = re.compile(r"\[[^\]]*\]$")


def _strip_label_params(label: str) -> str:
    """A fault label with its trailing `[pct=-20]`-style suffix removed.

    Used to match a user's selection to the plan's faults by WHICH fault was
    picked, not by the parameter value it carried at selection time -- so a
    drift fault's selection survives the campaign's drift size changing
    between selection and this call.
    """
    return _LABEL_PARAMS_SUFFIX.sub("", label)


def _lambda_by_mode(items) -> float:
    """Sum failure rate over the faults/exclusions given.

    Per-pin expansion produces several faults from ONE tabulated mode, and each
    carries its own SHARE of that mode's failure rate (lambda_mode /
    pin_count), rather than the full rate. A plain sum is therefore exact:
    there is nothing left to de-duplicate, because summing each fault's own
    share already reconstructs the part's tabulated rate without multiplying
    it.
    """
    return sum(it.lambda_mode for it in items)


class FaultPlanService:
    """Builds a FaultPlan. Pure with respect to the database: it is handed the
    rows it needs, so it can be tested without Mongo."""

    def build(
        self,
        *,
        document_id: str,
        components: list[dict[str, Any]],
        netlist_text: str,
        netlist_import_id: Optional[str],
        supply_net: Optional[str] = None,
        require_confirmed: bool = True,
        dialect: Optional[Dialect] = None,
        drift_pct: float = 50.0,
        drift_overrides: dict[str, float] | None = None,
    ) -> FaultPlan:
        resolved_dialect = _resolve_dialect(netlist_text, dialect)
        netlist, removed = resolved_dialect.strip_analyses(netlist_text)
        inventory = build_inventory(netlist)
        rails = supply_rails(parse_cards(netlist), supply_net)
        overrides = drift_overrides or {}

        plan = FaultPlan(
            documentId=document_id,
            netlistImportId=netlist_import_id,
            supplyNet=supply_net,
        )
        if removed:
            plan.warnings.append(
                f"stripped {len(removed)} simulation directive(s) from the stored "
                "netlist; the analysis directive comes from the run settings"
            )

        for comp in components:
            self._plan_component(
                plan, comp, netlist, inventory, resolved_dialect, rails,
                supply_net=supply_net, require_confirmed=require_confirmed,
                drift_pct=drift_pct, drift_overrides=overrides,
            )

        # Totals are a plain sum over faults. A stuck-at mode expands to one
        # fault per pin, but each pin fault already carries only its SHARE of
        # the part's tabulated rate (lambda_mode / pin_count), so summing them
        # back up reconstructs the part's rate exactly, with no double count.
        plan.injectable_lambda = round(_lambda_by_mode(plan.faults), 12)
        plan.excluded_lambda = round(_lambda_by_mode(plan.excluded), 12)
        plan.total_lambda = round(plan.injectable_lambda + plan.excluded_lambda, 12)

        plan.faults.sort(key=lambda f: (f.designator, f.mode, f.pin or -1))
        plan.excluded.sort(key=lambda e: (e.designator, e.mode))
        return plan

    # -- per component --------------------------------------------------------

    def _plan_component(
        self,
        plan: FaultPlan,
        comp: dict[str, Any],
        netlist: str,
        inventory: Inventory,
        dialect: Dialect,
        rails: dict[str, Optional[float]],
        *,
        supply_net: Optional[str],
        require_confirmed: bool,
        drift_pct: float,
        drift_overrides: dict[str, float],
    ) -> None:
        comp_id = str(comp.get("id", ""))
        designator = (comp.get("name") or "").strip()
        breakdown = comp.get("breakdown") or {}
        modes = breakdown.get("modes") or []
        detail = breakdown.get("modes_detail") or breakdown.get("modesDetail") or {}
        mode_group = detail.get("mode_group") or ""

        if not modes:
            # No split was computed -- Custom modes norm, an uncomputed draft, or
            # a type Annex A does not tabulate. There is no lambda to account for
            # here, so this is recorded without weight.
            plan.excluded.append(ExcludedFault(
                componentId=comp_id, designator=designator, mode="-",
                modeGroup=mode_group, lambdaMode=0.0,
                reason=ExclusionReason.NO_MODES_COMPUTED,
                detail=detail.get("reason")
                       or "no failure-mode split has been computed for this row",
            ))
            return

        element = _find_element(inventory, designator, dialect, netlist)
        confirmed = bool(comp.get("mappingConfirmed", False))

        for m in modes:
            mode = m.get("mode", "")
            lam = float(m.get("lambda_mode") or m.get("lambdaMode") or 0.0)
            base = dict(componentId=comp_id, designator=designator,
                        mode=mode, modeGroup=mode_group, lambdaMode=lam)

            mech = mechanism(mode)
            if mech.rule is None:
                plan.excluded.append(ExcludedFault(
                    **base, reason=ExclusionReason.NOT_REPRESENTABLE,
                    detail=mech.reason))
                continue

            if element is None:
                plan.excluded.append(ExcludedFault(
                    **base, reason=ExclusionReason.NO_NETLIST_ELEMENT,
                    detail=f"no element named {designator!r} in the stored netlist; "
                           "the BOM row and the circuit have diverged"))
                continue

            # An LLM-derived classification selects the Annex A table. Injecting
            # on an unconfirmed guess produces a clean simulation of the wrong
            # fault, which is worse than not simulating at all.
            if require_confirmed and not confirmed:
                plan.excluded.append(ExcludedFault(
                    **base, reason=ExclusionReason.NOT_CONFIRMED,
                    detail="the taxonomy mapping for this row has not been "
                           "confirmed; confirm it in Mapping Review to simulate"))
                continue

            # The campaign's drift size, or this part's override when it has
            # one (feature 12, D3): written into the fault's own params so the
            # label carries it (`R1:drift[pct=-20]`) and injection needs no
            # change -- rules.py already reads `params["pct"]`. Only a `drift`
            # mode is adjustable (D8); every other mode's params pass through.
            params = dict(mech.params)
            if mech.rule == RULE_VALUE_DRIFT:
                params["pct"] = drift_overrides.get(comp_id, drift_pct)

            targets = pin_targets(mode, element, mode_group, rails)

            if targets is None:
                # One part-level fault, exactly as before pins were tracked.
                self._inject_one(
                    plan, netlist, comp_id, designator, mode, mode_group,
                    element, pin=None, pin_count=None, lam=lam,
                    supply_net=supply_net, params=dict(params))
                continue

            if not targets:
                # Nothing left to inject once rail pins are skipped. The mode
                # stays in the denominator: vanishing would inflate coverage.
                plan.excluded.append(ExcludedFault(
                    **base, reason=ExclusionReason.INJECTION_FAILED,
                    detail=(f"every pin of {designator} is a supply or ground "
                            "pin, so there is no input or output to hold"
                            if mech.per_pin else
                            f"{designator} contributes no nets, so there is "
                            "nothing to fault")))
                continue

            # A stuck-at mode is tabulated for the PART, but a part has many
            # pins and the standard does not say which. Its failure rate is
            # SHARED across the pins it expands to (feature 11, D4): summing
            # lambda_mode over the resulting faults reconstructs the part's
            # tabulated rate without multiplying it.
            share = lam / len(targets)
            rail = (positive_rail(element.nodes, rails) or supply_net
                    if mech.needs_supply_net else supply_net)
            for target in targets:
                self._inject_one(
                    plan, netlist, comp_id, designator, mode, mode_group,
                    element, pin=target.pin, pin_count=len(targets),
                    lam=share, supply_net=rail, params=dict(params))

    def _inject_one(
        self, plan: FaultPlan, netlist: str, comp_id: str, designator: str,
        mode: str, mode_group: str, element, *, pin: Optional[int],
        pin_count: Optional[int], lam: float, supply_net: Optional[str],
        params: dict[str, float],
    ) -> None:
        """Try one fault and record it as planned or excluded.

        Proves the fault actually applies now, while a failure is still cheap
        to report -- rather than discovering it mid-campaign.
        """
        spec = InjectionSpec(designator=element.designator, mode=mode,
                             mode_group=mode_group, pin=pin,
                             supply_net=supply_net, params=params)
        try:
            apply_fault(netlist, spec)
        except InjectionError as exc:
            plan.excluded.append(ExcludedFault(
                componentId=comp_id, designator=designator, mode=mode,
                modeGroup=mode_group, lambdaMode=lam, pin=pin, pinCount=pin_count,
                reason=ExclusionReason.INJECTION_FAILED,
                detail=_describe_for_user(str(exc), spec.designator, designator)))
            return
        # `spec.designator` is the netlist CARD (injection matched on it
        # above); `label` is read by a user, so it is built from the
        # SCHEMATIC name instead -- the only field that differs between the
        # two. Injection itself is untouched: `spec` keeps the card name it
        # needs for `apply_fault` and for the run to re-inject the same fault
        # later.
        plan.faults.append(PlannedFault(
            componentId=comp_id, designator=designator, mode=mode,
            modeGroup=mode_group,
            label=replace(spec, designator=designator).label(),
            pin=pin, pinCount=pin_count, lambdaMode=lam,
            params=dict(spec.params), supplyNet=supply_net,
        ))

    # -- preview --------------------------------------------------------------

    @staticmethod
    def restrict_to(plan: FaultPlan, labels: list[str] | None) -> FaultPlan:
        """Narrow a plan to a chosen set of faults, keeping the denominator whole.

        Everything dropped moves to `excluded` with reason `not_selected` rather
        than disappearing. If unselected faults simply vanished, coverage would
        improve every time a user ran fewer of them -- the metric would reward
        looking less.

        Labels are compared with their trailing `[...]` parameter suffix
        stripped, on both sides (feature 12, Important 1). A drift fault's
        label carries its pct (`R1:drift[pct=-20]`); if the campaign's drift
        size changes between the user's selection and this call -- a stale
        plan response, or Start clicked before a re-plan returns -- the pct in
        `labels` no longer matches the pct in `plan.faults`, and an exact
        match would silently drop every drift fault to `not_selected`.
        """
        if not labels:
            return plan
        wanted = {_strip_label_params(label) for label in labels}
        keep = [f for f in plan.faults if _strip_label_params(f.label) in wanted]
        drop = [f for f in plan.faults if _strip_label_params(f.label) not in wanted]

        plan.faults = keep
        plan.excluded.extend(
            ExcludedFault(
                componentId=f.component_id, designator=f.designator, mode=f.mode,
                modeGroup=f.mode_group, lambdaMode=f.lambda_mode,
                pin=f.pin, pinCount=f.pin_count,
                reason=ExclusionReason.NOT_SELECTED,
                detail="left out of this campaign; its failure rate still counts "
                       "toward the total",
            )
            for f in drop
        )
        plan.injectable_lambda = round(_lambda_by_mode(plan.faults), 12)
        plan.excluded_lambda = round(_lambda_by_mode(plan.excluded), 12)
        # total is unchanged by definition -- the same modes, sorted differently
        plan.excluded.sort(key=lambda e: (e.designator, e.mode))
        return plan

    # -- pin sets for the sheet ------------------------------------------------

    def pin_sets(self, components: list[dict[str, Any]], netlist_text: str,
                 supply_net: Optional[str], dialect: Optional[Dialect] = None,
                 ) -> dict[tuple[str, str], list[PinTarget]]:
        """(component name lower-cased, mode) -> the pins that mode expands to,
        for every mode the planner would expand per pin. The FMEDA sheet builds
        its per-pin rows from this, so rows and faults share one rule (D4)."""
        resolved = _resolve_dialect(netlist_text, dialect)
        netlist, _ = resolved.strip_analyses(netlist_text)
        inventory = build_inventory(netlist)
        rails = supply_rails(parse_cards(netlist), supply_net)
        out: dict[tuple[str, str], list[PinTarget]] = {}
        for comp in components:
            name = (comp.get("name") or "").strip()
            element = _find_element(inventory, name, resolved, netlist) if name else None
            if element is None:
                continue
            breakdown = comp.get("breakdown") or {}
            detail = breakdown.get("modes_detail") or breakdown.get("modesDetail") or {}
            for m in breakdown.get("modes") or []:
                targets = pin_targets(m.get("mode", ""), element, detail.get("mode_group") or "", rails)
                if targets:
                    out[(name.lower(), m.get("mode", ""))] = targets
        return out

    def preview(self, netlist_text: str, spec: InjectionSpec,
                dialect: Optional[Dialect] = None) -> str:
        """The faulted netlist for one fault, for inspection in the UI.

        Being able to look at the deck before running a campaign is what makes
        an unexpected result diagnosable rather than mysterious.
        """
        resolved_dialect = _resolve_dialect(netlist_text, dialect)
        netlist, _ = resolved_dialect.strip_analyses(netlist_text)
        schematic_name = spec.designator
        card_name = resolved_dialect.to_card(schematic_name, netlist)
        if card_name != schematic_name:
            spec = replace(spec, designator=card_name)
        try:
            return apply_fault(netlist, spec)
        except InjectionError as exc:
            # Same substitution as the plan's own INJECTION_FAILED detail: the
            # message names the card `apply_fault` matched, the caller (a
            # preview request from the UI) knows the schematic name it asked
            # for.
            raise InjectionError(
                _describe_for_user(str(exc), card_name, schematic_name)) from exc
