# app/services/backfill_policy.py
"""
Feature 10, D12: which measured quantity fills which `operatingPoint` field,
for one component / one probe result.

Pure function, no I/O and no Mongo -- `backfill_service.py` is the only
caller, and it feeds this one component + one `OpResult` (both already
plain dicts) at a time so the mapping is unit-testable without a database or
a simulator.

THE PIVOT CLASS
    The component's IEC 61709 leaf (`request.component.component_class`,
    `.subtype`, `.technology`) decides which quantity is the right stress
    proxy for U_op / I_op -- the same triple the engine itself pivots on for
    the stress model and Annex A modes (see reliability_component.py's
    module docstring, "BASE-NORM MAPPING"). A `component` triple is stamped
    onto EVERY computed row regardless of base norm, so this reads it the
    same way regardless of whether the document's base norm is IEC 61709 or
    a data-book norm.

P_op IS UNCONDITIONAL
    Every probe kind can carry a `p.avg` (D12's "any / any" row): a capacitor
    measured on a two-node card, a BJT, an IC's inline-subckt power sum. So
    P_op is filled whenever the result HAS one, independent of whether the
    class/kind pivot for U_op/I_op matched at all -- a capacitor probed on an
    unexpected card kind still contributes a power number even though its
    voltage stress could not be taken from that card. Float noise around
    zero (|P| < P_NOISE_W) is taken as 0 W; a materially negative P -- the
    part delivers power -- is not written, with a note instead.

A CLASS/KIND MISMATCH IS A NOTE, NOT AN ERROR
    A part's pivot class only fits certain probe KINDS (a capacitor is a
    "two"-node stress, an IC is "ic"). When the netlist card the probe
    ref actually matched does not agree -- e.g. a capacitor row landed on a
    subcircuit card -- there is nothing to safely read U_op/I_op from, so the
    field is simply not written and a human-readable note is returned instead
    of raising. The caller (backfill_service.apply_run) collects these across
    every matched component into the run's `opPointWarnings`.
"""
from __future__ import annotations

from typing import Any, Optional

#: field this pivot writes -> {probe kind: quantity key in OpResult.q}.
#: Order matters: the first matching rule wins, and "analog + regulator
#: subtype" must be checked BEFORE the general analog/logic/... rule so a
#: regulator's peak-input reading is not shadowed by the average-supply one.
_LABEL = {"uOp": "U_op", "iOp": "I_op"}

#: |P| below this is float noise around zero, taken as 0 W. A capacitor's
#: average v·i over whole cycles is ideally 0 and comes back as a few 1e-17 W
#: either side of it; a negative one would fail `ThetaOpComputed.p_op >= 0`.
P_NOISE_W = 1e-9


def _policy(component_class: str, subtype: str, technology: str
           ) -> Optional[tuple[str, dict[str, str]]]:
    """(field, {probe kind -> quantity key}) for this pivot triple, or None
    when the class has no U_op/I_op policy at all (e.g. a resistor -- it
    still gets P_op, unconditionally, back in `golden_fields`)."""
    cls = (component_class or "").strip().lower()
    sub = (subtype or "").strip().lower()
    tech = (technology or "").strip().lower()

    if cls == "capacitor":
        return "uOp", {"two": "u.peak"}
    # A phototransistor is (opto_receiver, phototransistor, si|inp|ge) in the
    # taxonomy: `phototransistor` is its TECHNOLOGY, the material its subtype.
    if cls == "transistor" or (cls == "opto_receiver" and tech == "phototransistor"):
        return "uOp", {"bjt": "uce.peak", "fet": "uds.peak"}
    if cls == "analog" and "regulator" in sub:
        return "uOp", {"ic": "supply.peak"}
    if cls in ("analog", "analog_hf", "logic", "memory", "microprocessor") or cls.startswith("asic"):
        return "uOp", {"ic": "supply.avg"}
    if cls == "lamp":
        return "uOp", {"two": "u.rms"}
    if cls == "opto_emitter" and tech in ("led", "ired", "display_led"):
        return "iOp", {"two": "i.avg"}
    return None


def golden_fields(
    component: dict[str, Any],
    result: dict[str, Any],
    run_id: str,
    evidence_prefix: str = "golden run",
) -> tuple[dict[str, dict], list[str]]:
    """The `operatingPoint` golden fields (D10 shape) one matched probe result
    contributes to one component, plus any notes about what could not be
    taken.

    `component` is the component's stored/API dict (only `name` and
    `request.component` are read). `result` is one entry of the run's
    `opPoint` map -- an `OpResult.model_dump(by_alias=True)`-shaped dict:
    `{kind, q, pair?, pairBy?, notes?}`. `run_id` is stamped onto every field
    so a later re-apply (or a stale-field check) can tell which run measured
    it.

    Each field is `{value, source: "golden", runId, stat, evidence}` (D11).
    `evidence` reads "<evidence_prefix> <run_id[:8]> · <stat>", with
    "· supply pins guessed (check)" appended when the probe's supply pair
    was inferred by extremes rather than named pins (`pairBy == "extremes"`)
    -- the one case where the reading might be pinned to the wrong two nets.
    """
    ref = component.get("name") or ""
    comp = ((component.get("request") or {}).get("component") or {})
    component_class = comp.get("component_class") or ""
    kind = result.get("kind") or ""
    q = result.get("q") or {}
    pair_by = result.get("pairBy") or result.get("pair_by")
    short_run = str(run_id)[:8]

    def evidence(stat: str) -> str:
        text = f"{evidence_prefix} {short_run} · {stat}"
        if pair_by == "extremes":
            text += " · supply pins guessed (check)"
        return text

    fields: dict[str, dict] = {}
    notes: list[str] = []

    policy = _policy(component_class, comp.get("subtype") or "", comp.get("technology") or "")
    if policy is not None:
        field_key, quantity_by_kind = policy
        stat = quantity_by_kind.get(kind)
        if stat is None:
            notes.append(f"{ref}: {component_class} on a {kind} card; "
                         f"{_LABEL[field_key]} not taken")
        elif stat in q:
            fields[field_key] = {
                "value": q[stat], "source": "golden", "runId": run_id,
                "stat": stat, "evidence": evidence(stat),
            }

    # P_op: unconditional (D12's "any / any" row) -- taken whenever the
    # result measured one, regardless of whether the U_op/I_op pivot above
    # matched.
    if "p.avg" in q:
        p = float(q["p.avg"])
        if abs(p) < P_NOISE_W:
            p = 0.0
        if p < 0:
            # A part that DELIVERS power over the settled window has no
            # dissipation to derive θ from, and every θ model refuses a
            # negative P_op -- so nothing is written rather than a value that
            # would 422 the next compute.
            notes.append(f"{ref}: P_op measured negative ({p:.3g} W) -- the part "
                         "delivers power in the golden run; P_op not taken")
        else:
            fields["pOp"] = {
                "value": p, "source": "golden", "runId": run_id,
                "stat": "p.avg", "evidence": evidence("p.avg"),
            }

    return fields, notes
