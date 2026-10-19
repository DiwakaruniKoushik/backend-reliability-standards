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

IDENTITY VERSUS MECHANISM (feature batch 13-17, F13 D8)
    A mode's identity (`mode`: what FMEDA rows and run results link on) and
    the mechanism it is injected as (`simulate_as`) are separate since users
    can remap a standard mode or add custom ones. Every fault keeps the
    identity in `mode` and `label`; injection uses the mechanism. A mode with
    no mechanism is excluded as `not_mapped`, its lambda still counted.

SWEEPS (F14)
    A mode whose mechanism has a sweepable param can be run at several values
    (drift +20/-20/+45/-45). Each value is one fault, a VARIANT, labelled
    `R1:drift#2[pct=-20]`. Variants do not split the mode's lambda: every
    variant carries the mode's full (per-pin) share, and the totals below
    count that share ONCE per (component, mode, pin), not once per variant.
    The verdict is conservative (D14-1): a mode is detected only if every
    variant ran and detected it.

EXTERNAL SUPPLIES (F15 D15-1)
    A V/I source row whose sourceScope is "external" (or unset) is outside the
    item: its faults are planned and run as robustness evidence, with lambda
    0 and `external: true`, so they can never move a coverage figure.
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
from app.engine.injection.netlist import Inventory, fmt, parse_cards
from app.engine.injection.recipes import RULE_VALUE_DRIFT, Mechanism
from app.models.fault_simulation import (
    ExcludedFault,
    ExclusionReason,
    FaultPlan,
    PlannedFault,
)
from app.models.mode_contract import mode_params, mode_simulate_as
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


def _slot(it) -> tuple[str, str, Optional[int]]:
    """The (component, mode, pin) a fault or exclusion accounts for."""
    return (it.component_id, it.mode, it.pin)


def _lambda_by_mode(items) -> float:
    """Sum failure rate over the faults/exclusions given.

    Per-pin expansion produces several faults from ONE tabulated mode, and each
    carries its own SHARE of that mode's failure rate (lambda_mode /
    pin_count), rather than the full rate, so pin faults are summed as they
    are. Sweep variants (feature 14) are the opposite: every variant carries
    the SAME full share, so a slot's variants are counted once.
    """
    total = 0.0
    seen: set[tuple[str, str, Optional[int]]] = set()
    for it in items:
        if it.variant is None:
            total += it.lambda_mode
            continue
        if _slot(it) in seen:
            continue
        seen.add(_slot(it))
        total += it.lambda_mode
    return total


def _plan_totals(plan: FaultPlan) -> None:
    """injectable / excluded / total lambda, each slot counted once.

    A swept slot with some variants planned and some excluded (one value
    failed to inject, or was left unselected) is examined, so its lambda sits
    in `injectable`; it only counts as excluded when no variant of it runs.
    The conservative verdict (D14-1) is what keeps that honest: a slot with an
    excluded variant can never read as detected.
    """
    planned_slots = {_slot(f) for f in plan.faults if f.variant is not None}
    excluded = [e for e in plan.excluded
                if e.variant is None or _slot(e) not in planned_slots]
    plan.injectable_lambda = round(_lambda_by_mode(plan.faults), 12)
    plan.excluded_lambda = round(_lambda_by_mode(excluded), 12)
    plan.total_lambda = round(plan.injectable_lambda + plan.excluded_lambda, 12)


def fault_label(designator: str, mode: str, pin: Optional[int],
                params: dict[str, float], variant: Optional[int] = None,
                variant_count: Optional[int] = None) -> str:
    """`{designator}:{pinN_}{mode}#{variant}[k=v,...]` (contract C5).

    Built from the mode's IDENTITY, never its mechanism, so a remapped or
    custom mode's faults link back to its FMEDA rows. `#n` appears only for a
    real sweep (variant_count > 1); the `[...]` suffix is what selection
    strips, so a value edit keeps a fault selected while `#n` keeps two
    variants apart.
    """
    p = ",".join(f"{k}={v:g}" for k, v in sorted(params.items()))
    pin_part = f"pin{pin}_" if pin is not None else ""
    var = f"#{variant}" if variant is not None and (variant_count or 0) > 1 else ""
    return f"{designator}:{pin_part}{mode}{var}" + (f"[{p}]" if p else "")


def is_external(comp: dict[str, Any]) -> bool:
    """A V/I source row outside the item (F15 D15-1): sourceScope "external",
    or unset, which defaults to external for a source."""
    request = comp.get("request") or {}
    if not request.get("source_kind"):
        return False
    return (comp.get("sourceScope") or "external") == "external"


def _as_list(v: Any) -> list[float]:
    return [float(x) for x in v] if isinstance(v, (list, tuple)) else [float(v)]


def sweep_values_for(mech_key: str, mech: Mechanism, m: dict[str, Any],
                     comp_id: str, *, sweep_values: dict[str, list[float]],
                     part_sweeps: dict[str, dict[str, list[float]]],
                     drift_pct: float, drift_overrides: dict[str, float],
                     ) -> list[float]:
    """The values a mode's swept param takes, by contract C5 precedence:
    the mode's own params > partSweeps > driftOverrides (drift only) >
    sweepValues > driftPct (drift only) > the mechanism default."""
    spec = mech.sweep_param()
    if spec is None:
        return []
    own = mode_params(m).get(spec.name)
    if own is not None and _as_list(own):
        return _as_list(own)
    part = (part_sweeps.get(comp_id) or {}).get(mech_key)
    if part:
        return _as_list(part)
    is_drift = mech.rule == RULE_VALUE_DRIFT
    if is_drift and comp_id in drift_overrides:
        return [float(drift_overrides[comp_id])]
    if sweep_values.get(mech_key):
        return _as_list(sweep_values[mech_key])
    if is_drift:
        return [float(drift_pct)]
    return [float(spec.default)]


def validate_sweeps(sweep_values: dict[str, list[float]],
                    part_sweeps: dict[str, dict[str, list[float]]]) -> None:
    """Refuse an unknown mechanism, an empty list, or an out-of-range value,
    naming where it was. Raised as ValueError; the route maps it to 422."""
    def check(where: str, key: str, values: list[float]) -> None:
        mech = mechanism(key)
        spec = mech.sweep_param() if mech.rule is not None else None
        if spec is None:
            raise ValueError(f"{where}: {key!r} has no sweepable parameter")
        if not values:
            raise ValueError(f"{where}: {key!r} needs at least one value")
        for v in values:
            try:
                spec.check(float(v))
            except ValueError as exc:
                raise ValueError(f"{where}[{key}]: {exc}") from exc

    for key, values in (sweep_values or {}).items():
        check("sweepValues", key, values)
    for cid, by_mech in (part_sweeps or {}).items():
        for key, values in (by_mech or {}).items():
            check(f"partSweeps[{cid}]", key, values)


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
        sweep_values: dict[str, list[float]] | None = None,
        part_sweeps: dict[str, dict[str, list[float]]] | None = None,
    ) -> FaultPlan:
        resolved_dialect = _resolve_dialect(netlist_text, dialect)
        netlist, removed = resolved_dialect.strip_analyses(netlist_text)
        inventory = build_inventory(netlist)
        rails = supply_rails(parse_cards(netlist), supply_net)
        overrides = drift_overrides or {}
        sweeps = dict(sweep_values=sweep_values or {}, part_sweeps=part_sweeps or {})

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
                drift_pct=drift_pct, drift_overrides=overrides, **sweeps,
            )

        # A stuck-at mode's pin faults each carry only their SHARE of the
        # part's rate, so they sum back to it; sweep variants each carry the
        # full share and count once (see _plan_totals).
        _plan_totals(plan)

        plan.faults.sort(key=lambda f: (f.designator, f.mode, f.pin or -1, f.variant or 0))
        plan.excluded.sort(key=lambda e: (e.designator, e.mode, e.variant or 0))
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
        sweep_values: dict[str, list[float]],
        part_sweeps: dict[str, dict[str, list[float]]],
    ) -> None:
        comp_id = str(comp.get("id", ""))
        designator = (comp.get("name") or "").strip()
        breakdown = comp.get("breakdown") or {}
        modes = breakdown.get("modes") or []
        detail = breakdown.get("modes_detail") or breakdown.get("modesDetail") or {}
        mode_group = detail.get("mode_group") or ""
        external = is_external(comp)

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
                external=external,
            ))
            return

        element = _find_element(inventory, designator, dialect, netlist)
        confirmed = bool(comp.get("mappingConfirmed", False))
        # A source row has no taxonomy mapping to confirm: its modes are the
        # user's own (F15), so the confirmation gate does not apply to it.
        is_source = bool((comp.get("request") or {}).get("source_kind"))

        for m in modes:
            mode = m.get("mode", "")
            # An external supply's faults are evidence, never weight (D15-1).
            lam = 0.0 if external else float(
                m.get("lambda_mode") or m.get("lambdaMode") or 0.0)
            mech_key = mode_simulate_as(m)
            base = dict(componentId=comp_id, designator=designator,
                        mode=mode, modeGroup=mode_group, lambdaMode=lam,
                        simulateAs=mech_key, external=external)

            if mech_key is None:
                plan.excluded.append(ExcludedFault(
                    **base, reason=ExclusionReason.NOT_MAPPED,
                    detail="no simulation fault type is chosen for this mode; "
                           "pick one under Simulate as on the Failure-modes step"))
                continue

            mech = mechanism(mech_key)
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
            if require_confirmed and not confirmed and not is_source:
                plan.excluded.append(ExcludedFault(
                    **base, reason=ExclusionReason.NOT_CONFIRMED,
                    detail="the taxonomy mapping for this row has not been "
                           "confirmed; confirm it in Mapping Review to simulate"))
                continue

            # Params: the mechanism's defaults, then the mode's own scalar
            # params, then the swept param's value per variant (C5 precedence
            # in sweep_values_for). Written into each fault's params, so the
            # label carries them (`R1:drift#2[pct=-20]`) and injection needs no
            # change -- rules.py reads `params`.
            params = dict(mech.params)
            sweep = mech.sweep_param()
            for k, v in mode_params(m).items():
                if not isinstance(v, (list, tuple)):
                    params[k] = float(v)
            values = sweep_values_for(
                mech_key, mech, m, comp_id, sweep_values=sweep_values,
                part_sweeps=part_sweeps, drift_pct=drift_pct,
                drift_overrides=drift_overrides)
            bad = None
            if sweep is not None:
                for v in values:
                    try:
                        sweep.check(v)
                    except ValueError as exc:
                        bad = str(exc)
                        break
            if bad:
                plan.excluded.append(ExcludedFault(
                    **base, reason=ExclusionReason.INJECTION_FAILED,
                    detail=f"{mech.label}: {bad}"))
                continue
            # One entry per variant: (variant, count, params). A mode with one
            # value is a plain fault, with no variant fields and no `#n`.
            if sweep is not None and len(values) > 1:
                variants = [(i, len(values), {**params, sweep.name: v})
                            for i, v in enumerate(values, start=1)]
            else:
                if sweep is not None and values:
                    params[sweep.name] = values[0]
                variants = [(None, None, params)]

            targets = pin_targets(mech_key, element, mode_group, rails)

            if targets is None:
                # One part-level fault, exactly as before pins were tracked.
                for variant, count, vparams in variants:
                    self._inject_one(
                        plan, netlist, comp_id, designator, mode, mode_group,
                        element, pin=None, pin_count=None, lam=lam,
                        supply_net=supply_net, params=dict(vparams),
                        mech_key=mech_key, variant=variant, variant_count=count,
                        sweep_name=sweep.name if sweep else None, external=external)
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
                for variant, count, vparams in variants:
                    self._inject_one(
                        plan, netlist, comp_id, designator, mode, mode_group,
                        element, pin=target.pin, pin_count=len(targets),
                        lam=share, supply_net=rail, params=dict(vparams),
                        mech_key=mech_key, variant=variant, variant_count=count,
                        sweep_name=sweep.name if sweep else None, external=external)

    def _inject_one(
        self, plan: FaultPlan, netlist: str, comp_id: str, designator: str,
        mode: str, mode_group: str, element, *, pin: Optional[int],
        pin_count: Optional[int], lam: float, supply_net: Optional[str],
        params: dict[str, float], mech_key: Optional[str] = None,
        variant: Optional[int] = None, variant_count: Optional[int] = None,
        sweep_name: Optional[str] = None, external: bool = False,
    ) -> None:
        """Try one fault and record it as planned or excluded.

        Proves the fault actually applies now, while a failure is still cheap
        to report -- rather than discovering it mid-campaign. `mode` is the
        identity (labels, rows); `mech_key` is what is injected.
        """
        mech_key = mech_key or mode
        spec = InjectionSpec(designator=element.designator, mode=mech_key,
                             mode_group=mode_group, pin=pin,
                             supply_net=supply_net, params=params)
        variant_params = ({sweep_name: params[sweep_name]}
                          if variant is not None and sweep_name in params else {})
        common = dict(componentId=comp_id, designator=designator, mode=mode,
                      modeGroup=mode_group, lambdaMode=lam, pin=pin,
                      pinCount=pin_count, simulateAs=mech_key, variant=variant,
                      variantCount=variant_count, variantParams=variant_params,
                      external=external)
        try:
            apply_fault(netlist, spec)
        except InjectionError as exc:
            plan.excluded.append(ExcludedFault(
                **common, reason=ExclusionReason.INJECTION_FAILED,
                detail=_describe_for_user(str(exc), spec.designator, designator)))
            return
        # `spec.designator` is the netlist CARD (injection matched on it
        # above); `label` is read by a user, so it is built from the
        # SCHEMATIC name and the mode's IDENTITY instead. Injection itself is
        # untouched: `simulateAs` and the params are stored so the run
        # re-injects the same fault later.
        plan.faults.append(PlannedFault(
            **common,
            label=fault_label(designator, mode, pin, dict(spec.params),
                              variant, variant_count),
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
                simulateAs=f.simulate_as, variant=f.variant,
                variantCount=f.variant_count, variantParams=dict(f.variant_params),
                external=f.external,
                reason=ExclusionReason.NOT_SELECTED,
                detail="left out of this campaign; its failure rate still counts "
                       "toward the total",
            )
            for f in drop
        )
        # total is unchanged by definition -- the same modes, sorted differently
        _plan_totals(plan)
        plan.excluded.sort(key=lambda e: (e.designator, e.mode, e.variant or 0))
        return plan

    # -- pin sets for the sheet ------------------------------------------------

    def pin_sets(self, components: list[dict[str, Any]], netlist_text: str,
                 supply_net: Optional[str], dialect: Optional[Dialect] = None,
                 ) -> dict[tuple[str, str], list[PinTarget]]:
        """(component name lower-cased, mode) -> the pins that mode expands to,
        for every mode the planner would expand per pin. The FMEDA sheet builds
        its per-pin rows from this, so rows and faults share one rule (D4).

        Keyed on the mode's IDENTITY, expanded by its MECHANISM: a custom mode
        simulated as `fixed_to_0` gets one row per pin, like the standard one."""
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
                mech_key = mode_simulate_as(m)
                if mech_key is None:
                    continue
                targets = pin_targets(mech_key, element, detail.get("mode_group") or "", rails)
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
