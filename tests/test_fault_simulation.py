# tests/test_fault_simulation.py
"""End-to-end: plan a document's failure modes, run them through real LTspice,
and check the weighted coverage arithmetic.

Requires LTspice; skipped without it.

The circuit is a rail -> series resistor -> LED, plus a second branch whose
component is not in the BOM. Behaviour is predictable enough to assert on:
opening the series resistor kills the branch, shorting the LED collapses the
node, and a modest resistor drift does not move it far enough to notice.
"""
from __future__ import annotations

import pytest

from app.models.fault_simulation import RunStatus, SimulationRequest
from app.services.fault_plan_service import FaultPlanService
from app.services.fault_simulation_service import (
    FaultSimulationService,
    GoldenFailed,
    classify,
)
from app.services.simulators import find_ltspice

# The `.tran` belongs to the DECK, not to the request: stop time, maximum
# timestep (the fourth field) and any modifiers are the user's to set, and
# regenerating them here is what used to flatten fast circuits.
NET = """* fault-injection e2e
VCC vcc 0 DC 5
Rs vcc nled 100
D1 nled 0 DLED
Rload nled 0 10k
.model DLED D(IS=1e-20 N=2 RS=5)
.tran 0 1m 0 1u
.end
"""

SIGNALS = [{"kind": "v", "a": "nled"}, {"kind": "i", "device": "VCC", "a": "VCC"}]


def _request(**kw):
    return SimulationRequest.model_validate(
        {"tsettle": 5e-4, "signals": SIGNALS, **kw})


def _comp(cid, name, modes, group=""):
    return {
        "id": cid, "name": name, "mappingConfirmed": True,
        "breakdown": {
            "modes": [{"mode": m, "label": m, "percent": p, "lambda_mode": lam}
                      for m, p, lam in modes],
            "modes_detail": {"status": "computed", "mode_group": group},
        },
    }


COMPONENTS = [
    # Series resistor: open is obvious, drift of 50% is not.
    _comp("c1", "Rs", [("open_circuit", 50.0, 50.0), ("drift", 50.0, 50.0)],
          group="a7_resistor_metal_film"),
    # LED: short collapses the node; the optical mode cannot be injected at all.
    _comp("c2", "D1", [("short_circuit", 60.0, 60.0),
                       ("optical_coupling_or_fibre", 40.0, 40.0)],
          group="a3_led_window_fixed"),
]


@pytest.fixture(scope="module")
def ltspice():
    exe = find_ltspice()
    if exe is None:
        pytest.skip("LTspice not installed")
    return exe


@pytest.fixture(scope="module")
def plan():
    return FaultPlanService().build(
        document_id="doc1", components=COMPONENTS, netlist_text=NET,
        netlist_import_id="imp1")


@pytest.fixture(scope="module")
def outcome(ltspice, plan):
    return FaultSimulationService().run_campaign(
        netlist_text=NET, plan=plan, request=_request())


# ---- the plan ---------------------------------------------------------------

def test_the_plan_separates_injectable_from_excluded(plan):
    # Labels carry their parameters, so two runs of the same mode at different
    # severities stay distinguishable in the results table.
    assert sorted(f.label for f in plan.faults) == [
        "D1:short_circuit", "Rs:drift[pct=50]", "Rs:open_circuit"]
    assert [e.mode for e in plan.excluded] == ["optical_coupling_or_fibre"]


def test_the_excluded_optical_mode_still_counts_against_the_denominator(plan):
    assert plan.excluded_lambda == 40.0
    assert plan.injectable_lambda == 160.0
    assert plan.total_lambda == 200.0
    assert plan.injectable_share == pytest.approx(0.8)


# ---- execution --------------------------------------------------------------

def test_the_golden_run_succeeds_and_measures_what_was_asked_for(outcome):
    assert outcome.golden.status == "ok"
    assert "v(nled).dc" in outcome.golden.measures
    assert "i(VCC).dc" in outcome.golden.measures
    # forward-biased LED behind a 100 ohm series resistor
    assert 1.5 < outcome.golden.measures["v(nled).dc"] < 3.0


def test_every_fault_run_produced_a_result(outcome):
    assert len(outcome.runs) == 3
    assert outcome.failed_runs == 0, [r.reasons for r in outcome.runs
                                      if r.status is RunStatus.FAILED]


def test_opening_the_series_resistor_is_detected(outcome):
    r = next(r for r in outcome.runs if r.label == "Rs:open_circuit")
    assert r.detected is True
    assert r.measures["v(nled).dc"] < 0.5      # branch is dead


def test_shorting_the_led_is_detected(outcome):
    r = next(r for r in outcome.runs if r.label == "D1:short_circuit")
    assert r.detected is True
    assert r.measures["v(nled).dc"] < 0.5      # node pulled to ground


def test_a_measurable_but_small_change_is_reported_with_its_reason(outcome):
    """Whatever the verdict, an undetected fault must say WHY it looks healthy
    rather than returning an empty explanation."""
    r = next(r for r in outcome.runs if r.mode == "drift")
    assert r.status is RunStatus.OK
    assert r.reasons and r.reasons[0]


def test_no_simulator_warnings_on_a_clean_circuit(outcome):
    assert not outcome.golden.warnings
    for r in outcome.runs:
        assert not r.warnings, (r.label, r.warnings)


# ---- the arithmetic ---------------------------------------------------------

def test_coverage_is_weighted_by_failure_rate_not_fault_count(outcome):
    """Two of three faults detected is 67% by count. By failure rate it is
    110/200 = 55%, because the undetectable optical mode carries 40 FIT that
    still has to be accounted for."""
    assert outcome.total_lambda == 200.0
    assert outcome.detected_lambda == 110.0        # 50 open + 60 short
    assert outcome.coverage == pytest.approx(0.55)


def test_the_excluded_share_is_carried_through_to_the_outcome(outcome):
    assert outcome.excluded_lambda == 40.0


# ---- failure handling -------------------------------------------------------

def test_a_netlist_that_cannot_simulate_stops_the_campaign(ltspice):
    """No fault result means anything if the fault-free circuit did not run."""
    broken = "* broken\nR1 a b\n.end\n"          # malformed R card
    p = FaultPlanService().build(
        document_id="d", components=[], netlist_text=broken,
        netlist_import_id="i")
    with pytest.raises(GoldenFailed, match="did not simulate"):
        FaultSimulationService().run_campaign(
            netlist_text=broken, plan=p, request=_request())


def test_asking_for_a_signal_the_circuit_does_not_have_fails_the_golden(ltspice, plan):
    """A typo'd node name must not silently produce an empty measurement set."""
    with pytest.raises(GoldenFailed):
        FaultSimulationService().run_campaign(
            netlist_text=NET, plan=plan,
            request=_request(signals=[{"kind": "v", "a": "no_such_node"}]))


# ---- classification ---------------------------------------------------------

def test_a_failed_run_is_never_counted_as_a_detected_fault():
    """A tooling failure -- bad measurement request, missing model, timeout --
    must not read as safety evidence."""
    from app.models.fault_simulation import FaultRunResult
    from app.services.fault_simulation_service import FaultSimulationService as S
    from app.models.fault_simulation import FaultPlan

    runs = [FaultRunResult(faultId=1, label="X:open_circuit", designator="X",
                           mode="open_circuit", lambdaMode=99.0,
                           status=RunStatus.FAILED, detected=False)]
    empty = FaultPlan(documentId="d", totalLambda=99.0)
    out = S._tally(empty, runs, golden=None)
    assert out.detected_lambda == 0.0
    assert out.failed_runs == 1


def test_a_mode_detected_on_only_some_of_its_pins_is_credited_for_their_share():
    """Feature 11: each pin fault carries its own share of the mode's failure
    rate, so a mode detected on some pins and not others is credited only for
    the pins that were -- not the mode's full rate just because one pin fired."""
    from app.models.fault_simulation import FaultPlan, FaultRunResult, PlannedFault
    from app.services.fault_simulation_service import FaultSimulationService as S

    faults = [
        PlannedFault(componentId="c1", designator="XU1", mode="fixed_to_0",
                    label="XU1:pin0_fixed_to_0", pin=0, pinCount=2, lambdaMode=4.5),
        PlannedFault(componentId="c1", designator="XU1", mode="fixed_to_0",
                    label="XU1:pin1_fixed_to_0", pin=1, pinCount=2, lambdaMode=4.5),
    ]
    plan = FaultPlan(documentId="d", totalLambda=9.0, faults=faults)
    runs = [
        FaultRunResult(faultId=1, label="XU1:pin0_fixed_to_0", designator="XU1",
                       mode="fixed_to_0", lambdaMode=4.5,
                       status=RunStatus.OK, detected=True),
        FaultRunResult(faultId=2, label="XU1:pin1_fixed_to_0", designator="XU1",
                       mode="fixed_to_0", lambdaMode=4.5,
                       status=RunStatus.OK, detected=False),
    ]
    out = S._tally(plan, runs, golden=None)
    assert out.detected_lambda == 4.5


def test_a_campaign_run_records_carry_the_pin(tmp_path):
    """Feature 11, B2: a campaign over a per-pin fault stores `pin` and
    `pinCount` on its run entries, on both the OK and the FAILED path -- a
    fake executor stands in so this does not need LTspice."""
    from app.models.fault_simulation import FaultPlan, PlannedFault, SimulationRequest
    from app.services.fault_simulation_service import FaultSimulationService
    from app.services.simulators.ltspice import SimResult

    # An IC netlist (borrowed from test_fault_plan.py) with a real XU1 to
    # inject against, so the decks build without diverging from a real plan.
    ic_net = """* demo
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

    class _FakeExecutor:
        """Answers fault 1 OK and fault 2 FAILED, so both paths of the run
        construction (fault_simulation_service.py ~295-310) are exercised."""

        def execute(self, decks, *, tsettle, signals, workdir, progress=None,
                    op_point=None, op_point_save_all=False):
            out = {0: SimResult("ok", measures={"v(nout).dc": 1.0})}
            for d in decks:
                if d.fault_id == 1:
                    out[1] = SimResult("ok", measures={"v(nout).dc": 0.0})
                elif d.fault_id == 2:
                    out[2] = SimResult("failed", error="boom")
            return out

    faults = [
        PlannedFault(componentId="c1", designator="XU1", mode="fixed_to_0",
                    label="XU1:pin0_fixed_to_0", pin=0, pinCount=2, lambdaMode=4.5),
        PlannedFault(componentId="c1", designator="XU1", mode="fixed_to_0",
                    label="XU1:pin1_fixed_to_0", pin=1, pinCount=2, lambdaMode=4.5),
    ]
    plan = FaultPlan(documentId="d", totalLambda=9.0, faults=faults)
    request = SimulationRequest.model_validate(
        {"tsettle": 0.0, "signals": [{"kind": "v", "a": "nout"}]})

    outcome = FaultSimulationService(executor=_FakeExecutor()).run_campaign(
        netlist_text=ic_net, plan=plan, request=request, workdir=tmp_path)

    ok_run = next(r for r in outcome.runs if r.status is RunStatus.OK)
    failed_run = next(r for r in outcome.runs if r.status is RunStatus.FAILED)
    assert ok_run.pin == 0 and ok_run.pin_count == 2
    assert failed_run.pin == 1 and failed_run.pin_count == 2


def test_classify_flags_a_dc_shift_beyond_the_threshold():
    detected, reasons = classify({"v(a).dc": 1.0}, {"v(a).dc": 3.0}, {})
    assert detected and "DC shift" in reasons[0]


def test_classify_explains_itself_when_nothing_fired():
    detected, reasons = classify({"v(a).dc": 1.0}, {"v(a).dc": 1.01}, {})
    assert detected is False
    assert "within tolerance" in reasons[0]
