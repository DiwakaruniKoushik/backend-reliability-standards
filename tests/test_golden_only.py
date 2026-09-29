# tests/test_golden_only.py
"""Feature 10, Task 6 (D8, D9): golden-only campaigns, and the operating
point every campaign -- golden-only or not -- collects on its golden deck.

Runs without LTspice: a fake executor stands in, the same seam
FaultSimulationService already takes a real one through (`executor=`), so
these are pure-Python tests of the campaign's accounting rather than a real
simulator's numbers.
"""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.api.v1.fault_simulation import op_point_status
from app.models.fault_simulation import FaultPlan, SimulationRequest
from app.models.operating_point import OpProbe
from app.services.fault_simulation_service import FaultSimulationService
from app.services.simulators.ltspice import SimResult

NET = """* golden-only test
VCC vcc 0 DC 5
Rs vcc nled 100
D1 nled 0 DLED
.model DLED D(IS=1e-20 N=2 RS=5)
.tran 0 1m 0 1u
.end
"""


class _FakeExecutor:
    """Stands in for LocalExecutor/AgentExecutor: records exactly what it was
    called with, and returns one scripted golden `SimResult`."""

    def __init__(self, golden: SimResult):
        self.golden = golden
        self.calls: list[dict] = []

    def execute(self, decks, *, tsettle, signals, workdir, progress=None,
                op_point=None, op_point_save_all=False):
        self.calls.append({
            "decks": decks, "tsettle": tsettle, "signals": signals,
            "op_point": op_point, "op_point_save_all": op_point_save_all,
        })
        return {0: self.golden}


def _golden_only_request() -> SimulationRequest:
    return SimulationRequest.model_validate(
        {"tsettle": 0.0, "signals": [], "goldenOnly": True})


def _empty_plan() -> FaultPlan:
    return FaultPlan(document_id="doc1", netlist_import_id="imp1")


def test_golden_only_runs_one_deck_with_no_signals(tmp_path):
    fake = _FakeExecutor(SimResult("ok", measures={}))

    outcome = FaultSimulationService(executor=fake).run_campaign(
        netlist_text=NET, plan=_empty_plan(), request=_golden_only_request(),
        workdir=tmp_path)

    assert len(fake.calls) == 1
    decks = fake.calls[0]["decks"]
    assert len(decks) == 1 and decks[0].fault_id == 0
    assert fake.calls[0]["signals"] == []
    assert outcome.runs == []


def test_probes_reach_the_executor_and_come_back(tmp_path):
    probe = OpProbe(ref="R1", card="R1", kind="two",
                    nodes={"a": "vcc", "b": "nled"})
    golden = SimResult("ok", measures={},
                       op_point={"R1": {"kind": "two", "q": {"uOp": 1.0}}})
    fake = _FakeExecutor(golden)

    outcome = FaultSimulationService(executor=fake).run_campaign(
        netlist_text=NET, plan=_empty_plan(), request=_golden_only_request(),
        workdir=tmp_path, op_probes=[probe], op_save_all=True)

    assert fake.calls[0]["op_point"] == [probe]
    assert fake.calls[0]["op_point_save_all"] is True
    assert outcome.op_point["R1"]["q"]["uOp"] == 1.0


def test_an_old_runner_without_op_point_marks_runner_outdated(tmp_path):
    """The fake executor ignores `op_point` and returns `op_point=None` --
    exactly what an older runner (or an old-style fake) does. The campaign
    still succeeds; only the operating point is missing."""
    probe = OpProbe(ref="R1", card="R1", kind="two",
                    nodes={"a": "vcc", "b": "nled"})
    fake = _FakeExecutor(SimResult("ok", measures={}, op_point=None))

    outcome = FaultSimulationService(executor=fake).run_campaign(
        netlist_text=NET, plan=_empty_plan(), request=_golden_only_request(),
        workdir=tmp_path, op_probes=[probe])

    assert outcome.golden.status == "ok"
    assert outcome.op_point is None
    assert op_point_status([probe], True, outcome) == "runner_outdated"


def test_signals_are_still_required_for_a_normal_campaign():
    with pytest.raises(ValidationError):
        SimulationRequest.model_validate({"tsettle": 0.0, "signals": []})


# ---- op_point_status, the pure decision table (route helper) ---------------

def _stub_outcome():
    from app.services.fault_simulation_service import CampaignOutcome
    return CampaignOutcome(golden=SimResult("ok"), runs=[], total_lambda=0.0,
                           detected_lambda=0.0, excluded_lambda=0.0, failed_runs=0)


def test_op_point_status_none_when_no_probes():
    assert op_point_status([], True, _stub_outcome()) == "none"


def test_op_point_status_unsupported_simulator_when_capability_is_off():
    # The real call site (start_simulation) only ever builds probes when the
    # capability is already true, so an unsupported engine reaches this
    # helper with an EMPTY probe list, not a populated one -- exercising that
    # exact combination is the point: "no probes" must not shadow "the
    # engine can't measure one" when both are true at once.
    assert op_point_status([], False, _stub_outcome()) == "unsupported_simulator"


def test_op_point_status_ok_when_probes_sent_and_measured():
    probe = OpProbe(ref="R1", card="R1", kind="two",
                    nodes={"a": "vcc", "b": "nled"})
    outcome = _stub_outcome()
    outcome.op_point = {"R1": {}}
    assert op_point_status([probe], True, outcome) == "ok"
