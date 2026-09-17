# tests/test_ltspice_unchanged.py
"""The plugin refactor must not have moved a number.

Runs a real campaign through the new path and asserts the same physics the
pre-refactor suite asserted: opening the series resistor kills the branch.
Skipped without LTspice, like the rest of the end-to-end tests.
"""
from __future__ import annotations

import pytest

from app.engine.injection import InjectionSpec, apply_fault
from app.services.executors import Deck, LocalExecutor
from app.services.simulators import find_ltspice

NET = """* plugin refactor guard
VCC vcc 0 DC 5
Rs vcc nled 100
D1 nled 0 DLED
Rload nled 0 10k
.model DLED D(IS=1e-20 N=2 RS=5)
.tran 0 1m 0 1u
.end
"""

pytestmark = pytest.mark.skipif(
    find_ltspice() is None, reason="LTspice is not installed on this machine")


def test_opening_the_series_resistor_collapses_the_node(tmp_path):
    from app.models.fault_simulation import MeasurementSignal

    faulted = apply_fault(NET, InjectionSpec(designator="Rs", mode="open_circuit"))
    decks = [Deck(0, "golden", NET), Deck(1, "Rs open", faulted)]
    signals = [MeasurementSignal(kind="v", a="nled")]

    out = LocalExecutor().execute(
        decks, tsettle=5e-4, signals=signals, workdir=tmp_path)

    assert out[0].status == "ok"
    assert out[1].status == "ok"
    golden_dc = out[0].measures["v(nled).dc"]
    open_dc = out[1].measures["v(nled).dc"]
    assert golden_dc > 0.5                      # the LED branch conducts
    assert open_dc < golden_dc / 10             # opening Rs kills it


def test_the_run_records_which_engine_produced_it(tmp_path):
    ex = LocalExecutor()
    ex.execute([Deck(0, "golden", NET)], tsettle=5e-4, signals=[],
               workdir=tmp_path)
    assert ex.provenance["simulator"] == "ltspice"
