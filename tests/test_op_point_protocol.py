# tests/test_op_point_protocol.py
"""Feature 10 D6: the operating-point probes travel to the runner and back.

The keys are additive (`opPoint`, `opPointSaveAll`): an old runner that does
not read them still completes a campaign, and an engine without op_point
support (the fake `NoOp` below; LTspice and Altium both have it) must never
be handed them.
"""
from __future__ import annotations

from app.models.operating_point import OpProbe
from app.services.executors import AgentExecutor, Deck, LocalExecutor
from app.services.simulators.base import EngineCapabilities, SimResult

P = OpProbe(ref="R1", card="R1", kind="two", nodes={"a": "n1", "b": "0"}, currents={"a": "I(R1)"})


def test_decode_keeps_op_point_and_marks_its_absence():
    res = AgentExecutor._decode({"results": [
        {"faultId": 0, "status": "ok", "measures": {}, "opPoint": {"R1": {"kind": "two", "q": {"p.avg": 0.1}}}},
        {"faultId": 1, "status": "ok", "measures": {}}]}, [Deck(0, "g", ""), Deck(1, "f", "")])
    assert res[0].op_point["R1"]["q"]["p.avg"] == 0.1
    assert res[1].op_point is None


def test_local_executor_does_not_pass_probes_to_an_engine_without_support():
    got = {}

    class NoOp:
        capabilities = EngineCapabilities(signal_kinds=frozenset({"v"}), analyses=frozenset({"tran"}))
        def run_campaign(self, decks, *, tsettle, signals, workdir, progress=None):   # old signature
            got["called"] = True
            return {0: SimResult("ok", measures={"x": 1.0})}
        def close(self):
            pass

    out = LocalExecutor(NoOp()).execute([Deck(0, "g", "")], tsettle=0.0, signals=[],
                                        workdir=".", op_point=[P])
    assert got["called"] and out[0].op_point is None


def test_job_request_round_trips_the_probes():
    from app.models.runner import JobRequest
    j = JobRequest.model_validate({"jobId": "j", "decks": [], "tsettle": 0.0, "signals": [],
                                   "opPoint": [P.model_dump(by_alias=True)], "opPointSaveAll": True})
    assert j.op_point[0]["ref"] == "R1" and j.op_point_save_all
