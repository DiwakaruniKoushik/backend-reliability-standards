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
from dataclasses import replace
from typing import Any, Optional

from app.engine.injection import (
    InjectionError,
    InjectionSpec,
    apply_fault,
    build_inventory,
    mechanism,
)
from app.engine.injection.netlist import Inventory
from app.engine.injection.recipes import PIN_ROLES, RULE_OPEN_TERMINAL
from app.models.fault_simulation import (
    ExcludedFault,
    ExclusionReason,
    FaultPlan,
    PlannedFault,
)
from app.services.simulators.base import Dialect
from app.services.simulators.registry import DEFAULT_SIMULATOR, detect_dialect, get

logger = logging.getLogger(__name__)

#: Pins of a subcircuit that are supply/ground rather than signal. Annex A's
#: stuck-at modes are "input/output fixed to 0/1"; on a rail pin they are
#: either degenerate (holding a rail at itself) or a different failure
#: entirely (a supply shorted to ground through the part), so per-pin
#: expansion skips them. The document's own supply net counts as a rail too
#: (see `_is_rail`).
_RAIL_HINTS = {"0", "gnd", "vss", "vee", "agnd", "dgnd", "vcc", "vdd"}


def _is_rail(node: str, supply_net: Optional[str]) -> bool:
    low = node.lower()
    return low in _RAIL_HINTS or (bool(supply_net) and low == supply_net.lower())


def _resolve_dialect(netlist_text: str, dialect: Optional[Dialect]) -> Dialect:
    """The caller's dialect if it gave one, otherwise the one the netlist itself
    indicates -- so stripping directives never assumes LTspice for a deck that
    says it is something else."""
    if dialect is not None:
        return dialect
    return get(detect_dialect(netlist_text, default=DEFAULT_SIMULATOR).name).dialect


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


def _lambda_by_mode(items) -> float:
    """Sum failure rate over distinct (component, mode) pairs.

    Per-pin expansion produces several faults from ONE tabulated mode. Annex A
    gives that mode a single failure rate for the part, so counting it per fault
    would multiply it by the pin count.
    """
    seen: dict[tuple[str, str], float] = {}
    for it in items:
        seen[(it.component_id, it.mode)] = it.lambda_mode
    return sum(seen.values())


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
    ) -> FaultPlan:
        resolved_dialect = _resolve_dialect(netlist_text, dialect)
        netlist, removed = resolved_dialect.strip_analyses(netlist_text)
        inventory = build_inventory(netlist)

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
                plan, comp, netlist, inventory, resolved_dialect,
                supply_net=supply_net, require_confirmed=require_confirmed,
            )

        # Totals are summed over DISTINCT (component, mode) pairs, not over
        # faults. A stuck-at mode expands to one fault per pin, but the standard
        # tabulates that failure rate ONCE for the part -- summing per fault
        # would triple it in the denominator and quietly deflate coverage.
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
        *,
        supply_net: Optional[str],
        require_confirmed: bool,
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

        # `designator` is the schematic name the BOM row carries (e.g. "R1"),
        # but for a dialect that mangles the card (Altium: "RR1") the netlist
        # inventory is keyed by the CARD name. Try the schematic name first --
        # correct for LTspice and for a bare card Altium leaves alone -- and
        # only fall back to the dialect's resolved card name when that misses,
        # so a genuinely absent designator still fails the lookup honestly.
        element = None
        if designator:
            element = inventory.by_designator(designator)
            if element is None:
                card_name = dialect.to_card(designator, netlist)
                if card_name != designator:
                    element = inventory.by_designator(card_name)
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

            specs = self._expand(mode, designator, mode_group, element,
                                 supply_net)
            if not specs:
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
            for spec in specs:
                # Prove the fault actually applies now, while a failure is still
                # cheap to report -- rather than discovering it mid-campaign.
                try:
                    apply_fault(netlist, spec)
                except InjectionError as exc:
                    plan.excluded.append(ExcludedFault(
                        **base, reason=ExclusionReason.INJECTION_FAILED,
                        detail=_describe_for_user(
                            str(exc), spec.designator, designator)))
                    continue
                # `spec.designator` is the netlist CARD (injection matched on
                # it above); `label` is read by a user, so it is built from
                # the SCHEMATIC name instead -- the only field that differs
                # between the two. Injection itself is untouched: `spec`
                # keeps the card name it needs for `apply_fault` and for the
                # run to re-inject the same fault later.
                plan.faults.append(PlannedFault(
                    componentId=comp_id, designator=designator, mode=mode,
                    modeGroup=mode_group,
                    label=replace(spec, designator=designator).label(),
                    pin=spec.pin, lambdaMode=lam, params=dict(spec.params),
                ))

    # -- expansion ------------------------------------------------------------

    def _expand(self, mode: str, designator: str, mode_group: str,
                element, supply_net: Optional[str]) -> list[InjectionSpec]:
        """One mode becomes one spec, or one per pin.

        A stuck-at mode is tabulated for the PART, but a part has many pins and
        the standard does not say which. Expanding across pins is the honest
        reading; the mode's failure rate is shared, which the caller handles by
        attributing the same lambda to each and treating the mode as detected if
        any pin is. Only signal pins are expanded (see `_RAIL_HINTS`).

        Open circuit is expanded the same way on a subcircuit instance (an IC)
        whose group declares no pin roles: its pin order is its own `.subckt`
        declaration, so no pin is "the" terminal, and opening pin 0 alone
        judged the whole mode by whichever pin was listed first. Every pin is
        tried, rails included -- a lifted supply pin is a real open. A
        two-terminal part, or a group with declared roles (a thyristor's
        anode), keeps its single fault.
        """
        mech = mechanism(mode)
        spec_args = dict(designator=element.designator, mode=mode,
                         mode_group=mode_group, supply_net=supply_net,
                         params=dict(mech.params))
        if mech.per_pin:
            return [InjectionSpec(**spec_args, pin=idx)
                    for idx, node in enumerate(element.nodes)
                    if not _is_rail(node, supply_net)]
        if (mech.rule == RULE_OPEN_TERMINAL and element.ctype == "X"
                and mode_group not in PIN_ROLES):
            return [InjectionSpec(**spec_args, pin=idx)
                    for idx in range(len(element.nodes))]
        return [InjectionSpec(**spec_args)]

    # -- preview --------------------------------------------------------------

    @staticmethod
    def restrict_to(plan: FaultPlan, labels: list[str] | None) -> FaultPlan:
        """Narrow a plan to a chosen set of faults, keeping the denominator whole.

        Everything dropped moves to `excluded` with reason `not_selected` rather
        than disappearing. If unselected faults simply vanished, coverage would
        improve every time a user ran fewer of them -- the metric would reward
        looking less.
        """
        if not labels:
            return plan
        wanted = set(labels)
        keep = [f for f in plan.faults if f.label in wanted]
        drop = [f for f in plan.faults if f.label not in wanted]

        plan.faults = keep
        plan.excluded.extend(
            ExcludedFault(
                componentId=f.component_id, designator=f.designator, mode=f.mode,
                modeGroup=f.mode_group, lambdaMode=f.lambda_mode,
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
