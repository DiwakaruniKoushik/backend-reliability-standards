# tests/test_local_executor_delegates.py
"""LocalExecutor decides WHERE, never WHICH. It resolves the engine from the
registry and records which one produced the numbers, because a coverage figure
that cannot be traced to a simulator build is not evidence a reviewer can check.

AgentExecutor makes the same traceability claim for the paired-machine path --
its tests below check that it records "simulator" too, even though it holds no
engine object to read the name from.
"""
from __future__ import annotations

import asyncio
from pathlib import Path

from app.services.executors import AgentExecutor, Deck, LocalExecutor
from app.services.simulators.ltspice import SimResult
from app.services.simulators.registry import DEFAULT_SIMULATOR


class _Engine:
    name = "stub"

    def __init__(self):
        self.seen = None

    def run_campaign(self, decks, *, tsettle, signals, workdir, progress=None):
        self.seen = [d.fault_id for d in decks]
        return {d.fault_id: SimResult("ok") for d in decks}

    def close(self):
        pass


def test_it_hands_the_whole_campaign_to_the_engine(tmp_path):
    engine = _Engine()
    decks = [Deck(0, "golden", "x"), Deck(1, "f1", "x")]
    out = LocalExecutor(simulator=engine).execute(
        decks, tsettle=0.0, signals=[], workdir=Path(tmp_path))
    assert engine.seen == [0, 1]
    assert set(out) == {0, 1}


def test_it_records_which_simulator_ran(tmp_path):
    ex = LocalExecutor(simulator=_Engine())
    ex.execute([Deck(0, "golden", "x")], tsettle=0.0, signals=[],
               workdir=Path(tmp_path))
    assert ex.provenance["ranOn"] == "server"
    assert ex.provenance["simulator"] == "stub"


def test_it_defaults_to_the_registry_when_given_no_engine():
    assert LocalExecutor().simulator.name == "ltspice"


def test_agent_executor_also_records_which_simulator_it_was_dispatched_for():
    """No engine object lives here -- the campaign runs on the paired machine --
    so this executor must still name the simulator it was built for, the same
    way LocalExecutor names the engine it actually holds. Otherwise a run
    routed through a runner carries strictly less traceability than one run
    in-process, which the safety argument cannot afford."""
    ex = AgentExecutor(repo=None, runner_id="r1", run_id="run1", user_id="u1",
                        loop=asyncio.new_event_loop())
    assert ex.provenance["ranOn"] == "runner"
    assert ex.provenance["runnerId"] == "r1"
    assert ex.provenance["simulator"] == DEFAULT_SIMULATOR


def test_agent_executor_accepts_an_explicit_simulator_name():
    ex = AgentExecutor(repo=None, runner_id="r1", run_id="run1", user_id="u1",
                        loop=asyncio.new_event_loop(), simulator_name="stub-sim")
    assert ex.provenance["simulator"] == "stub-sim"
