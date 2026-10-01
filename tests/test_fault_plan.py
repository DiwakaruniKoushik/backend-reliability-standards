# tests/test_fault_plan.py
"""The plan: what gets simulated, what does not, and whose lambda counts.

The accounting is the part worth guarding. A mode that vanishes from the
denominator inflates coverage, and inflated coverage in a safety artifact is
worse than no coverage at all.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from app.engine.injection import InjectionSpec
from app.models.fault_simulation import ExclusionReason
from app.services.fault_plan_service import FaultPlanService
from app.services.simulators.dialects.altium_dialect import AltiumDialect

NET = """* demo
VCC vcc 0 DC 5
VIN vin 0 PULSE(0 5 0 10n 10n 2u 4u)
R1 vcc nout 10k
D1 nout 0 DLED
XU1 vin nout vcc 0 BUF
.model DLED D(IS=1e-20 N=2 RS=5)
.subckt BUF a y vdd vss
Rin a vss 100Meg
Rout a y 100
.ends
.tran 1u 1m
.backanno
.end
"""


def comp(cid, name, modes, *, group="", confirmed=True):
    """A component row shaped as the repository returns it."""
    return {
        "id": cid, "name": name, "mappingConfirmed": confirmed,
        "breakdown": {
            "modes": [{"mode": m, "label": m, "percent": p, "lambda_mode": lam}
                      for m, p, lam in modes],
            "modes_detail": {"status": "computed", "mode_group": group},
        },
    }


def build(components, **kw):
    return FaultPlanService().build(
        document_id="doc1", components=components, netlist_text=NET,
        netlist_import_id="imp1", **kw)


PMIC = (Path(__file__).parent / "fixtures" / "altium" / "pmic_top.nsx").read_text(encoding="utf-8")


def _pmic_plan(components, **kw):
    return FaultPlanService().build(document_id="doc1", components=components,
                                    netlist_text=PMIC, netlist_import_id="imp1",
                                    dialect=AltiumDialect(), **kw)


def _ic(cid, name, lam=5.04):
    return comp(cid, name, [("fixed_to_1", 5.0, lam * 0.05), ("fixed_to_0", 5.0, lam * 0.05),
                            ("open_circuit", 90.0, lam * 0.9)], group="ic_digital")


# ---- the happy path ---------------------------------------------------------

def test_an_injectable_mode_becomes_a_planned_fault():
    plan = build([comp("c1", "R1", [("open_circuit", 100.0, 40.0)])])
    assert [f.label for f in plan.faults] == ["R1:open_circuit"]
    assert plan.faults[0].lambda_mode == 40.0
    assert not plan.excluded


def test_stuck_at_expands_across_signal_pins_only():
    """The standard tabulates stuck-at for the PART; a part has many pins."""
    plan = build([comp("c1", "XU1", [("fixed_to_0", 50.0, 10.0)])],
                 supply_net="vcc")
    pins = sorted(f.pin for f in plan.faults)
    # XU1 pins are [vin, nout, vcc, 0]. Annex A's mode is "input/output fixed
    # to 0": pin 2 is the supply and pin 3 is ground, neither an input nor an
    # output, so both are skipped.
    assert pins == [0, 1]


def test_stuck_at_1_skips_the_supply_and_the_ground_pin():
    """Holding the supply pin at the supply is a self-loop; holding the ground
    pin at the supply is a supply-to-ground short through the part, not an
    output stuck at 1."""
    plan = build([comp("c1", "XU1", [("fixed_to_1", 50.0, 10.0)])],
                 supply_net="vcc")
    assert sorted(f.pin for f in plan.faults) == [0, 1]


def test_a_supply_pin_is_recognised_by_name_without_a_supply_net():
    plan = build([comp("c1", "XU1", [("fixed_to_0", 50.0, 10.0)])])
    assert sorted(f.pin for f in plan.faults) == [0, 1]


def test_a_stuck_at_mode_on_a_part_with_only_rail_pins_keeps_its_lambda():
    """If every pin is a supply or ground pin, nothing is left to hold. The
    mode must stay in the denominator as an exclusion, not vanish from it."""
    net = "* rails only\nVCC vcc 0 DC 5\nXP1 vcc 0 LOAD\n.subckt LOAD a b\nR1 a b 1k\n.ends\n.end\n"
    plan = FaultPlanService().build(
        document_id="doc1", netlist_text=net, netlist_import_id="imp1",
        supply_net="vcc",
        components=[comp("c1", "XP1", [("fixed_to_0", 50.0, 7.0)], group="ic_digital")])
    assert plan.faults == []
    [ex] = plan.excluded
    assert ex.reason is ExclusionReason.INJECTION_FAILED
    assert ex.lambda_mode == 7.0
    assert "supply or ground" in ex.detail
    assert plan.total_lambda == 7.0


def test_an_ic_open_circuit_is_tried_on_every_pin():
    """A subcircuit's pin order is its own .subckt declaration, so no pin is
    "the" terminal to open. Opening pin 0 alone judged the whole mode by
    whichever pin happened to be listed first (often the supply)."""
    plan = build([comp("c1", "XU1", [("open_circuit", 90.0, 9.0)],
                       group="ic_digital")])
    assert sorted(f.pin for f in plan.faults) == [0, 1, 2, 3]
    assert [f.label for f in plan.faults][0] == "XU1:pin0_open_circuit"
    assert all(f.lambda_mode == 2.25 for f in plan.faults)
    assert plan.total_lambda == 9.0            # counted once, not 36


def test_a_subcircuit_with_declared_pin_roles_still_opens_its_anode_only():
    """A thyristor modelled as a subcircuit declares its anode, so open circuit
    keeps meaning "the anode lifts"."""
    plan = build([comp("c1", "XU1", [("open_circuit", 100.0, 5.0)],
                       group="thyristor")])
    assert [f.label for f in plan.faults] == ["XU1:open_circuit"]


# ---- the adjustable drift size (feature 12) ---------------------------------

def test_the_campaign_drift_size_goes_into_the_fault_and_its_label():
    plan = build([comp("c1", "R1", [("drift", 100.0, 5.0)])], drift_pct=-20.0)
    [f] = plan.faults
    assert f.params == {"pct": -20.0}
    assert f.label == "R1:drift[pct=-20]"


def test_a_per_part_override_wins_over_the_campaign_value():
    plan = build([comp("c1", "R1", [("drift", 100.0, 5.0)])],
                 drift_pct=-20.0, drift_overrides={"c1": 30.0})
    assert plan.faults[0].params == {"pct": 30.0}


def test_an_override_for_an_unknown_part_is_ignored():
    plan = build([comp("c1", "R1", [("drift", 100.0, 5.0)])], drift_overrides={"gone": 10.0})
    assert plan.faults[0].params == {"pct": 50.0}


# ---- exclusions, each with its own reason -----------------------------------

def test_a_mode_with_no_circuit_meaning_is_excluded_but_keeps_its_lambda():
    plan = build([comp("c1", "R1", [("no_display", 100.0, 25.0)])])
    assert not plan.faults
    assert plan.excluded[0].reason is ExclusionReason.NOT_REPRESENTABLE
    assert plan.excluded[0].lambda_mode == 25.0
    assert plan.excluded_lambda == 25.0
    assert plan.total_lambda == 25.0          # still in the denominator


def test_a_component_absent_from_the_netlist_is_excluded_as_divergence():
    plan = build([comp("c1", "Input resistor", [("open_circuit", 100.0, 5.0)])])
    assert plan.excluded[0].reason is ExclusionReason.NO_NETLIST_ELEMENT
    assert "diverged" in plan.excluded[0].detail


def test_an_unconfirmed_mapping_is_excluded_by_default():
    """The Annex A table is selected by a classification that may be LLM-derived.
    Injecting on a guess yields a clean simulation of the wrong fault."""
    plan = build([comp("c1", "R1", [("open_circuit", 100.0, 5.0)],
                       confirmed=False)])
    assert not plan.faults
    assert plan.excluded[0].reason is ExclusionReason.NOT_CONFIRMED


def test_confirmation_can_be_waived_explicitly():
    plan = build([comp("c1", "R1", [("open_circuit", 100.0, 5.0)],
                       confirmed=False)], require_confirmed=False)
    assert len(plan.faults) == 1


def test_a_row_with_no_computed_modes_is_recorded_without_weight():
    plan = build([{"id": "c1", "name": "R1", "mappingConfirmed": True,
                   "breakdown": {}}])
    assert plan.excluded[0].reason is ExclusionReason.NO_MODES_COMPUTED
    assert plan.excluded[0].lambda_mode == 0.0


def test_a_rule_that_refuses_is_excluded_not_silently_skipped():
    """D1's value token is a model name, so drift cannot apply. Producing an
    identical netlist would simulate as 'not detected' -- a wrong answer."""
    plan = build([comp("c1", "D1", [("drift", 100.0, 7.0)])])
    assert plan.excluded[0].reason is ExclusionReason.INJECTION_FAILED
    assert plan.excluded[0].lambda_mode == 7.0


# ---- the accounting ---------------------------------------------------------

def test_totals_split_the_document_lambda_without_losing_any():
    plan = build([
        comp("c1", "R1", [("open_circuit", 50.0, 30.0),     # injectable
                          ("drift", 50.0, 30.0)]),           # injectable
        comp("c2", "D1", [("no_display", 100.0, 40.0)]),     # not representable
    ])
    assert plan.injectable_lambda == 60.0
    assert plan.excluded_lambda == 40.0
    assert plan.total_lambda == 100.0
    assert plan.injectable_share == pytest.approx(0.6)


def test_the_examinable_share_is_reported_alongside_the_plan():
    """Coverage without this number is misleading, so it is produced together
    with the plan rather than left for a caller to compute."""
    plan = build([comp("c1", "D1", [("open_circuit", 20.0, 20.0),
                                    ("coupling_failure", 80.0, 80.0)])])
    assert plan.injectable_share == pytest.approx(0.2)


def test_per_pin_expansion_does_not_multiply_the_lambda():
    """Two signal pins SHARE one tabulated mode's failure rate.

    Annex A gives that mode a single failure rate for the part. Attributing
    the full rate to each pin fault would double it in the denominator and
    quietly deflate coverage, so each pin carries its own share instead.
    """
    plan = build([comp("c1", "XU1", [("fixed_to_0", 100.0, 9.0)])],
                 supply_net="vcc")
    assert len(plan.faults) == 2
    assert all(f.lambda_mode == 4.5 and f.pin_count == 2 for f in plan.faults)
    assert plan.total_lambda == 9.0            # counted once, not 18
    assert plan.injectable_lambda == 9.0


def test_a_mode_split_across_pins_and_one_excluded_mode_still_totals_correctly():
    """Mixing per-pin expansion with an exclusion is where a naive sum breaks."""
    plan = build([comp("c1", "XU1", [("fixed_to_0", 50.0, 9.0),     # 2 pins
                                     ("no_display", 50.0, 9.0)])],  # excluded
                 supply_net="vcc")
    assert plan.injectable_lambda == 9.0
    assert plan.excluded_lambda == 9.0
    assert plan.total_lambda == 18.0
    assert plan.injectable_share == pytest.approx(0.5)


def test_restricting_a_plan_keeps_the_denominator_whole():
    """Running fewer faults must not improve coverage.

    If unselected faults vanished, the metric would reward looking less -- so
    they move to `excluded` with their failure rate intact.
    """
    plan = build([comp("c1", "R1", [("open_circuit", 50.0, 30.0),
                                    ("drift", 50.0, 30.0)])])
    assert plan.injectable_lambda == 60.0

    FaultPlanService.restrict_to(plan, ["R1:open_circuit"])
    assert [f.label for f in plan.faults] == ["R1:open_circuit"]
    assert plan.injectable_lambda == 30.0
    assert plan.excluded_lambda == 30.0
    assert plan.total_lambda == 60.0          # unchanged
    dropped = next(e for e in plan.excluded if e.mode == "drift")
    assert dropped.reason is ExclusionReason.NOT_SELECTED


def test_restricting_a_drift_fault_ignores_a_stale_pct_in_the_label():
    """A drift label carries its pct (`R1:drift[pct=-20]`). A stale selection
    -- built against an earlier drift size -- must still keep the fault: the
    match is on the fault that was picked, not on the pct it had then.
    """
    plan = build([comp("c1", "R1", [("drift", 100.0, 5.0)])], drift_pct=-20.0)
    assert plan.faults[0].label == "R1:drift[pct=-20]"

    FaultPlanService.restrict_to(plan, ["R1:drift[pct=50]"])
    assert [f.label for f in plan.faults] == ["R1:drift[pct=-20]"]
    assert plan.injectable_lambda == 5.0
    assert plan.excluded_lambda == 0.0


def test_restricting_to_nothing_leaves_the_plan_alone():
    """An empty selection means 'everything', not 'nothing'."""
    plan = build([comp("c1", "R1", [("open_circuit", 100.0, 30.0)])])
    FaultPlanService.restrict_to(plan, None)
    assert len(plan.faults) == 1


def test_simulation_directives_are_stripped_and_reported():
    plan = build([comp("c1", "R1", [("open_circuit", 100.0, 1.0)])])
    assert any("stripped" in w for w in plan.warnings)
    # ...but never the analysis. The deck's time window is the user's, and
    # regenerating it is what used to flatten fast circuits.
    assert not any(".tran" in w for w in plan.warnings)


# ---- preview ----------------------------------------------------------------

def test_preview_returns_the_faulted_deck_for_inspection():
    out = FaultPlanService().preview(
        NET, InjectionSpec(designator="R1", mode="open_circuit"))
    assert "R1_pin0_open" in out
    assert ".tran" in out              # the deck's own analysis, carried through


# ---- the PMIC: real per-pin sharing, rails from the circuit -----------------

def test_the_pmic_op_amp_gets_eleven_pin_faults_that_sum_to_its_rate():
    plan = _pmic_plan([_ic("c1", "OP2177_1")], supply_net="L1")
    by_mode = {}
    for f in plan.faults:
        by_mode.setdefault(f.mode, []).append(f.pin)
    assert by_mode == {"fixed_to_1": [0, 1, 4], "fixed_to_0": [0, 1, 4], "open_circuit": [0, 1, 2, 3, 4]}
    assert plan.total_lambda == pytest.approx(5.04)
    assert sum(f.lambda_mode for f in plan.faults) == pytest.approx(5.04)


def test_stuck_at_1_holds_a_pin_at_the_parts_own_supply():
    plan = _pmic_plan([_ic("c1", "OP2177_1"), _ic("c2", "LDO_1")], supply_net="L1")
    nets = {(f.designator, f.mode): f.supply_net for f in plan.faults if f.mode == "fixed_to_1"}
    assert nets[("OP2177_1", "fixed_to_1")] == "N4"     # its own +5 V, not the 12 V battery
    assert nets[("LDO_1", "fixed_to_1")] == "L1"


def test_stuck_at_1_on_a_part_with_no_supply_pin_uses_the_document_supply_net():
    net = "* t\nVCC vcc 0 DC 5\nXU9 a b BUF\n.subckt BUF i o\nR1 i o 1k\n.ends\n.end\n"
    plan = FaultPlanService().build(document_id="d", netlist_text=net, netlist_import_id="i",
                                    supply_net="vcc",
                                    components=[comp("c1", "XU9", [("fixed_to_1", 50.0, 4.0)], group="ic_digital")])
    assert {f.supply_net for f in plan.faults} == {"vcc"}


def test_narrowing_a_per_pin_campaign_keeps_the_total_exact():
    plan = build([comp("c1", "XU1", [("open_circuit", 100.0, 10.0)], group="ic_digital")])
    FaultPlanService.restrict_to(plan, ["XU1:pin0_open_circuit"])
    assert plan.injectable_lambda == pytest.approx(2.5)
    assert plan.excluded_lambda == pytest.approx(7.5)
    assert plan.injectable_lambda + plan.excluded_lambda == pytest.approx(plan.total_lambda)
    assert sorted(e.pin for e in plan.excluded) == [1, 2, 3]


def test_pin_sets_match_the_planned_faults():
    comps = [_ic("c1", "OP2177_1")]
    plan = _pmic_plan(comps, supply_net="L1")
    sets = FaultPlanService().pin_sets(comps, PMIC, "L1", dialect=AltiumDialect())
    for mode in ("fixed_to_1", "fixed_to_0", "open_circuit"):
        assert [t.pin for t in sets[("op2177_1", mode)]] == [f.pin for f in plan.faults if f.mode == mode]
    assert sets[("op2177_1", "open_circuit")][2].net == "N4"
