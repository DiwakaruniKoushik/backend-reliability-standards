# tests/test_local_executor_delegates.py
"""LocalExecutor decides WHERE, never WHICH. It resolves the engine from the
registry and records which one produced the numbers, because a coverage figure
that cannot be traced to a simulator build is not evidence a reviewer can check.
"""
from __future__ import annotations

from pathlib import Path

from app.services.executors import Deck, LocalExecutor
from app.services.simulators.ltspice import SimResult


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
