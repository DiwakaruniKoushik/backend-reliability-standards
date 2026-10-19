# tests/test_sim_batch_a3.py
"""Feature batch 13-17, task A3: simulate-as, parameter sweeps and source faults.

What is guarded here is the accounting as much as the injection: a remapped
mode must link back to its own rows, a sweep must not multiply a mode's
lambda, every variant must agree before a mode reads as detected, and an
external supply must never move a coverage figure.
"""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from app.engine.injection import InjectionError, InjectionSpec, apply_fault
from app.engine.injection.recipes import MECHANISMS
from app.models.fault_simulation import (
    ExclusionReason,
    FaultRunResult,
    RunStatus,
)
from app.services.coverage_service import reweight
from app.services.fault_plan_service import (
    FaultPlanService,
    fault_label,
    validate_sweeps,
)
from app.services.fault_simulation_service import FaultSimulationService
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
.end
"""

PMIC = (Path(__file__).parent / "fixtures" / "altium" / "pmic_top.nsx").read_text(encoding="utf-8")


def mode(key, lam, *, source="standard", **extra):
    return {"mode": key, "label": key, "percent": 50.0, "lambda_mode": lam,
            "source": source, **extra}


def comp(cid, name, modes, *, group="", confirmed=True, **envelope):
    return {"id": cid, "name": name, "mappingConfirmed": confirmed,
            "status": "computed",
            "breakdown": {"modes": modes,
                          "modes_detail": {"status": "computed", "mode_group": group}},
            **envelope}


def build(components, netlist=NET, **kw):
    return FaultPlanService().build(document_id="doc1", components=components,
                                    netlist_text=netlist, netlist_import_id="imp1", **kw)


# ---- source rules ----------------------------------------------------------

@pytest.mark.parametrize("card,mech,params,expected", [
    ("V1 vcc 0 12", "over_voltage", {"pct": 20.0}, "V1 vcc 0 14.4"),
    ("VV+ N4 0 5 AC 0 0", "under_voltage", {"pct": -20.0}, "VV+ N4 0 4 AC 0 0"),
    ("V1 a 0 DC 5 AC 1", "over_voltage", {"pct": 10.0}, "V1 a 0 DC 5.5 AC 1"),
    ("V1 a 0 PULSE(0 5 1u 1n 1n 5u 10u) Rser=0.1", "over_voltage", {"pct": 20.0},
     "V1 a 0 PULSE(0 6 1u 1n 1n 5u 10u) Rser=0.1"),
    ("V2 in 0 SINE(2 1 1k)", "over_voltage", {"pct": 20.0}, "V2 in 0 SINE(2.4 1.2 1k)"),
    ("VVin N7 0 SIN(0 1 1k)", "under_voltage", {"pct": -50.0}, "VVin N7 0 SIN(0 0.5 1k)"),
    ("V1 a 0 EXP(0 5 1u 1u 5u 1u)", "output_collapse", {}, "V1 a 0 EXP(0 0 1u 1u 5u 1u)"),
    ("V1 a 0 {vcc}", "over_voltage", {"pct": 20.0}, "V1 a 0 {(vcc)*1.2}"),
    ("I1 a 0 DC 10u", "under_current", {"pct": -50.0}, "I1 a 0 DC 5e-06"),
    ("I1 a 0 DC 10u", "loss_of_supply", {}, "I1 a 0 DC 0"),
])
def test_source_levels_scale_and_times_do_not(card, mech, params, expected):
    net = f"* t\n.param vcc=5\n{card}\nR1 a 0 1k\n.end"
    designator = card.split()[0]
    out = apply_fault(net, InjectionSpec(designator=designator, mode=mech, params=params))
    assert expected in out.split("\n")


def test_a_wrapped_pwl_is_rewritten_as_one_line():
    net = "* t\nV1 a 0 PWL(0 0 1m 5\n+ 2m 5 3m 0)\nR1 a 0 1k\n.end"
    out = apply_fault(net, InjectionSpec(designator="V1", mode="over_voltage",
                                         params={"pct": 20.0}))
    assert "V1 a 0 PWL(0 0 1m 6 2m 6 3m 0)" in out
    assert "+ 2m 5 3m 0" not in out


def test_loss_of_supply_opens_a_voltage_source():
    out = apply_fault("* t\nV1 vcc 0 12\nR1 vcc 0 1k\n.end",
                      InjectionSpec(designator="V1", mode="loss_of_supply"))
    assert "V1 V1_pin0_open 0 12" in out and "Rflt_V1 vcc V1_pin0_open 1e+09" in out


@pytest.mark.parametrize("card,mech", [
    ("I1 a 0 DC 1m", "over_voltage"),     # a voltage mechanism on a current source
    ("V1 a 0 5", "over_current"),         # and the reverse
    ("R1 a 0 1k", "output_collapse"),     # a source mechanism on a part
])
def test_a_source_mechanism_refuses_the_wrong_card(card, mech):
    net = f"* t\n{card}\nR9 a 0 1k\n.end"
    with pytest.raises(InjectionError, match="applies to"):
        apply_fault(net, InjectionSpec(designator=card.split()[0], mode=mech,
                                       params={"pct": 10.0}))


def test_an_unscalable_level_is_refused_by_name():
    with pytest.raises(InjectionError, match="V1"):
        apply_fault("* t\nV1 a 0 PWL(file=wave.txt)\nR1 a 0 1k\n.end",
                    InjectionSpec(designator="V1", mode="over_voltage",
                                  params={"pct": 20.0}))


# ---- simulate-as -----------------------------------------------------------

def test_a_custom_mode_is_injected_as_its_mechanism_but_keeps_its_identity():
    plan = build([comp("c1", "R1", [mode("cm_00000001", 4.0, source="custom",
                                         simulate_as="short_circuit")])])
    (f,) = plan.faults
    assert f.mode == "cm_00000001" and f.simulate_as == "short_circuit"
    assert f.label == "R1:cm_00000001"


def test_a_standard_mode_can_be_remapped():
    plan = build([comp("c1", "R1", [mode("no_output", 4.0, simulate_as="open_circuit")])])
    (f,) = plan.faults
    assert (f.mode, f.simulate_as) == ("no_output", "open_circuit")


def test_a_mode_with_no_mechanism_is_not_mapped_and_still_weighs():
    plan = build([comp("c1", "R1", [mode("cm_00000002", 3.0, source="custom"),
                                    mode("open_circuit", 7.0, simulate_as=None)])])
    assert not plan.faults
    assert {e.reason for e in plan.excluded} == {ExclusionReason.NOT_MAPPED}
    assert plan.total_lambda == pytest.approx(10.0)


def test_legacy_modes_without_simulate_as_inject_as_their_own_key():
    plan = build([comp("c1", "R1", [{"mode": "open_circuit", "label": "Open",
                                     "percent": 100.0, "lambda_mode": 4.0}])])
    assert [f.simulate_as for f in plan.faults] == ["open_circuit"]


def test_pin_sets_key_on_identity_and_expand_by_mechanism():
    comps = [comp("c1", "XU1", [mode("cm_00000003", 6.0, source="custom",
                                     simulate_as="fixed_to_0")], group="ic_digital")]
    sets = FaultPlanService().pin_sets(comps, NET, supply_net="vcc")
    assert ("xu1", "cm_00000003") in sets
    assert len(sets[("xu1", "cm_00000003")]) >= 2


# ---- sweeps ----------------------------------------------------------------

def test_a_drift_sweep_gives_one_variant_per_value_and_counts_lambda_once():
    plan = build([comp("c1", "R1", [mode("drift", 8.0)])],
                 sweep_values={"drift": [20, -20, 45, -45]})
    assert [f.label for f in plan.faults] == [
        "R1:drift#1[pct=20]", "R1:drift#2[pct=-20]",
        "R1:drift#3[pct=45]", "R1:drift#4[pct=-45]"]
    assert all(f.lambda_mode == 8.0 and f.variant_count == 4 for f in plan.faults)
    assert [f.variant_params for f in plan.faults] == [
        {"pct": 20.0}, {"pct": -20.0}, {"pct": 45.0}, {"pct": -45.0}]
    assert plan.total_lambda == pytest.approx(8.0)
    assert plan.injectable_lambda == pytest.approx(8.0)


def test_one_value_is_a_plain_fault_with_no_variant_suffix():
    plan = build([comp("c1", "R1", [mode("drift", 8.0)])], drift_pct=-20)
    (f,) = plan.faults
    assert f.label == "R1:drift[pct=-20]" and f.variant is None


@pytest.mark.parametrize("kw,mode_params,expected", [
    ({}, {}, [50.0]),                                                  # mechanism default via driftPct default
    ({"drift_pct": 30}, {}, [30.0]),
    ({"sweep_values": {"drift": [10, -10]}, "drift_pct": 30}, {}, [10.0, -10.0]),
    ({"drift_overrides": {"c1": 15}, "sweep_values": {"drift": [10]}}, {}, [15.0]),
    ({"part_sweeps": {"c1": {"drift": [5, -5]}}, "drift_overrides": {"c1": 15}}, {}, [5.0, -5.0]),
    ({"part_sweeps": {"c1": {"drift": [5]}}}, {"pct": [60, -60]}, [60.0, -60.0]),
])
def test_sweep_precedence(kw, mode_params, expected):
    plan = build([comp("c1", "R1", [mode("drift", 8.0, params=mode_params)])], **kw)
    assert [f.params["pct"] for f in plan.faults] == expected


def test_an_out_of_range_mode_value_excludes_the_mode_with_the_reason():
    plan = build([comp("c1", "R1", [mode("drift", 8.0, params={"pct": [0, 20]})])])
    assert not plan.faults
    (e,) = plan.excluded
    assert e.reason == ExclusionReason.INJECTION_FAILED and "pct" in e.detail


def test_validate_sweeps_names_the_bad_entry():
    with pytest.raises(ValueError, match=r"partSweeps\[c9\]\[drift\]"):
        validate_sweeps({}, {"c9": {"drift": [150]}})
    with pytest.raises(ValueError, match="no sweepable"):
        validate_sweeps({"open_circuit": [1]}, {})
    validate_sweeps({"drift": [20, -20], "over_voltage": [5, 10]}, {})


def test_selection_keeps_variants_apart_and_ignores_their_values():
    plan = build([comp("c1", "R1", [mode("drift", 8.0)])],
                 sweep_values={"drift": [20, -20]})
    plan = FaultPlanService.restrict_to(plan, ["R1:drift#2[pct=-99]"])
    assert [f.label for f in plan.faults] == ["R1:drift#2[pct=-20]"]
    (dropped,) = plan.excluded
    assert dropped.variant == 1 and dropped.reason == ExclusionReason.NOT_SELECTED
    # the slot is still examined, so its lambda stays injectable, once
    assert plan.injectable_lambda == pytest.approx(8.0)
    assert plan.total_lambda == pytest.approx(8.0)


def test_fault_label_format():
    assert fault_label("XU1", "fixed_to_0", 2, {}, None, None) == "XU1:pin2_fixed_to_0"
    assert fault_label("R1", "drift", None, {"pct": -20.0}, 2, 4) == "R1:drift#2[pct=-20]"
    assert fault_label("R1", "drift", None, {"pct": 50.0}, 1, 1) == "R1:drift[pct=50]"


# ---- conservative roll-up --------------------------------------------------

def _runs_for(plan, detected):
    return [FaultRunResult(faultId=i, label=f.label, designator=f.designator,
                           mode=f.mode, lambdaMode=f.lambda_mode, pin=f.pin,
                           pinCount=f.pin_count, variant=f.variant,
                           variantCount=f.variant_count, status=RunStatus.OK,
                           detected=d)
            for i, (f, d) in enumerate(zip(plan.faults, detected), start=1)]


@pytest.mark.parametrize("detected,expected", [
    ([True, True, True, True], 8.0),
    ([True, False, True, True], 0.0),
])
def test_a_swept_mode_is_detected_only_if_every_variant_is(detected, expected):
    plan = build([comp("c1", "R1", [mode("drift", 8.0)])],
                 sweep_values={"drift": [20, -20, 45, -45]})
    out = FaultSimulationService._tally(plan, _runs_for(plan, detected), golden=None)
    assert out.detected_lambda == pytest.approx(expected)
    assert out.total_lambda == pytest.approx(8.0)


def test_a_failed_variant_makes_the_mode_undetected():
    plan = build([comp("c1", "R1", [mode("drift", 8.0)])],
                 sweep_values={"drift": [20, -20]})
    runs = _runs_for(plan, [True, True])
    runs[1].status = RunStatus.FAILED
    assert FaultSimulationService._tally(plan, runs, golden=None).detected_lambda == 0.0


def test_an_unselected_variant_makes_the_mode_undetected():
    plan = build([comp("c1", "R1", [mode("drift", 8.0)])],
                 sweep_values={"drift": [20, -20]})
    plan = FaultPlanService.restrict_to(plan, ["R1:drift#1[pct=20]"])
    runs = _runs_for(plan, [True])
    assert FaultSimulationService._tally(plan, runs, golden=None).detected_lambda == 0.0


def test_stored_run_reweighting_is_conservative_too():
    plan = build([comp("c1", "R1", [mode("drift", 8.0)])],
                 sweep_values={"drift": [20, -20]})
    runs = [r.model_dump(by_alias=True) for r in _runs_for(plan, [True, False])]
    run = {"runs": runs, "excluded": []}
    comps = [comp("c1", "R1", [mode("drift", 8.0)])]
    assert reweight(run, comps)["detectedLambda"] == 0.0
    runs[1]["detected"] = True
    assert reweight({"runs": runs, "excluded": []}, comps)["detectedLambda"] == pytest.approx(8.0)


# ---- external supplies ----------------------------------------------------

def _source(scope, *, lam=2.0):
    env = {"request": {"source_kind": "voltage"}}
    if scope is not None:
        env["sourceScope"] = scope
    return comp("s1", "VCC", [mode("cm_00000010", lam, source="custom",
                                   simulate_as="over_voltage", params={"pct": [10, 20]})],
                confirmed=False, **env)


@pytest.mark.parametrize("scope", [None, "external"])
def test_an_external_supply_is_simulated_with_no_weight(scope):
    plan = build([_source(scope)], sweep_values={})
    assert plan.faults and all(f.external and f.lambda_mode == 0.0 for f in plan.faults)
    assert plan.total_lambda == 0.0


def test_an_item_supply_weighs_and_needs_no_mapping_confirmation():
    plan = build([_source("item", lam=2.0)])
    assert [f.label for f in plan.faults] == [
        "VCC:cm_00000010#1[pct=10]", "VCC:cm_00000010#2[pct=20]"]
    assert not any(f.external for f in plan.faults)
    assert plan.total_lambda == pytest.approx(2.0)


def test_an_external_supply_never_moves_stored_coverage():
    plan = build([_source(None)])
    runs = [r.model_dump(by_alias=True) for r in _runs_for(plan, [True, True])]
    for r in runs:
        r["external"] = True
    out = reweight({"runs": runs, "excluded": []}, [_source(None)])
    assert out["totalLambda"] == 0.0 and out["detectedLambda"] == 0.0


# ---- Altium fixture and the catalogue ---------------------------------------

def test_an_over_voltage_sweep_on_the_pmic_battery_injects_on_the_altium_card():
    batt = comp("b1", "V_BATT", [mode("cm_00000020", 1.0, source="custom",
                                     simulate_as="over_voltage", params={"pct": [10, 20]})],
                confirmed=False, request={"source_kind": "voltage"}, sourceScope="item")
    plan = FaultPlanService().build(document_id="d", components=[batt], netlist_text=PMIC,
                                    netlist_import_id="i", dialect=AltiumDialect())
    assert [f.label for f in plan.faults] == [
        "V_BATT:cm_00000020#1[pct=10]", "V_BATT:cm_00000020#2[pct=20]"]
    deck = FaultPlanService().preview(PMIC, InjectionSpec(
        designator="V_BATT", mode="over_voltage", params={"pct": 10.0}),
        dialect=AltiumDialect())
    assert "VV_Batt L1 0 13.2 AC 0 0" in deck


def test_the_catalogue_lists_source_mechanisms_with_ranges():
    from app.api.v1.fault_simulation import list_mechanisms

    out = {m.key: m for m in asyncio.run(list_mechanisms(user={"email": "t"}))}
    assert set(MECHANISMS) == set(out)
    ov = out["over_voltage"]
    assert ov.applies_to == "voltage_source" and ov.injectable
    (p,) = ov.params
    assert (p.name, p.min, p.max, p.sweepable) == ("pct", 0.1, 500.0, True)
    assert out["drift"].params[0].name == "pct"
    assert out["forward_leakage_current_drift"].params[0].name == "ohms"
    assert not out["no_display"].injectable and out["no_display"].reason
