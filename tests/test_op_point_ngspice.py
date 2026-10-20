# tests/test_op_point_ngspice.py
"""F18: ngspice measures the golden deck's operating point (feature 10).

The live tests run the two feature 10 fixtures on a real ngspice and compare
with the numbers already verified on the other simulators:
  - tests/fixtures/altium/op_point_demo.nsx against Altium's own results
    (tests/test_op_point_altium.py), plus the IC power Altium cannot measure;
  - tests/fixtures/op_point_demo.net against LTspice's (test_op_point_ltspice.py).
The IC there is a 1k load across 12 V (500 + 500 ohm), so P = 144 mW by hand.
Skipped when ngspice is not installed (set NGSPICE_PATH).
"""
from __future__ import annotations

from pathlib import Path

import pytest

from app.models.operating_point import OpProbe
from app.services.executors import Deck, LocalExecutor
from app.services.operating_point.probes import build_probes
from app.services.simulators.base import SimResult
from app.services.simulators.ngspice import engine as eng
from app.services.simulators.ngspice.engine import (
    NgspiceEngine, build_deck, find_ngspice, insert_sense_sources, op_point_names, op_vectors)
from app.services.simulators.op_point import reduce_op_point
from app.services.simulators.registry import get_dialect

FIX = Path(__file__).parent / "fixtures"
NSX = (FIX / "altium" / "op_point_demo.nsx").read_text()
NET = (FIX / "op_point_demo.net").read_text()

needs_ngspice = pytest.mark.skipif(find_ngspice() is None, reason="ngspice is not installed here")


def ng_probes(netlist: str, dialect: str = "altium"):
    return build_probes(netlist, get_dialect(dialect), namer=NgspiceEngine.op_point_names)


# --- names and probes -------------------------------------------------------

def test_ngspice_declares_operating_point_support_and_its_own_names():
    assert NgspiceEngine.capabilities.op_point is True
    assert NgspiceEngine.op_point_names is op_point_names


def test_ngspice_names_every_probe_kind_in_its_own_spelling():
    assert op_point_names("two", "RR1", ["a", "b"], False)["currents"] == {"a": "@rr1[i]"}
    assert op_point_names("two", "CC1", ["a", "b"], False)["currents"] == {"a": "@cc1[i]"}
    assert op_point_names("two", "LL1", ["a", "b"], False)["currents"] == {"a": "ll1#branch"}
    assert op_point_names("two", "DD1", ["a", "b"], False)["currents"] == {"a": "@dd1[id]"}
    assert op_point_names("bjt", "QQ1", ["c", "b", "e"], False)["currents"] == {
        "c": "@qq1[ic]", "b": "@qq1[ib]"}
    assert op_point_names("fet", "JJ1", ["d", "g", "s"], False)["currents"] == {"d": "@jj1[id]"}
    ic = op_point_names("ic", "XU1", ["p1", "p2"], False)
    assert ic["currents"] == {"p1": "vfmeda_sense_xu1_0#branch", "p2": "vfmeda_sense_xu1_1#branch"}
    # Every current is saved before the transient; power is always v*i.
    assert ic["requests"] == list(ic["currents"].values()) and ic["power"] is None


def test_an_altium_deck_gets_ngspice_names_not_altium_plot_expressions():
    probes, save_all = ng_probes(NSX)
    by = {p.ref: p for p in probes}
    assert by["R1"].card == "RR1" and by["R1"].currents == {"a": "@rr1[i]"}
    assert not any("[p]" in r for p in probes for r in p.requests)
    assert save_all is False                    # LTspice's flag, never set for ngspice
    # The dialect's own names are unchanged when no engine names are given.
    altium, _ = build_probes(NSX, get_dialect("altium"))
    assert "R1[p]" in {r for p in altium for r in p.requests}


# --- the golden deck ---------------------------------------------------------

def test_sense_sources_rewire_only_the_top_level_ic_pins():
    probes, _ = ng_probes(NSX)
    out = insert_sense_sources(NSX, probes)
    assert "XU1 fmeda_sense_xu1_0 fmeda_sense_xu1_1 fmeda_sense_xu1_2 LOAD" in out
    for k, net in enumerate(["VCC", "0", "A"]):
        assert f"vfmeda_sense_xu1_{k} {net} fmeda_sense_xu1_{k} 0" in out
    # Inside the .SUBCKT body nothing changes, and the sources sit before .END.
    assert "RL VCC OUT 500" in out and "RO OUT GND 500" in out
    lines = out.split("\n")
    assert lines.index(next(l for l in lines if l.startswith("vfmeda_sense_xu1_2"))) < \
        lines.index(".END")


def test_a_continued_instance_line_is_folded_and_a_changed_card_left_alone():
    net = "t\nV1 a 0 5\nXU1 a\n+ 0 b LOAD\nR1 b 0 1k\n.subckt LOAD x y z\nR9 x z 1\n.ends\n.end\n"
    probes, _ = ng_probes(net, "ltspice")
    out = insert_sense_sources(net, probes)
    assert "XU1 fmeda_sense_xu1_0 fmeda_sense_xu1_1 fmeda_sense_xu1_2 LOAD" in out
    assert "+ 0 b LOAD" not in out
    stale = [p.model_copy(update={"nodes": {"x": "a", "y": "0", "z": "OTHER"}}) for p in probes
             if p.kind == "ic"]
    assert insert_sense_sources(net, stale) == net


def test_build_deck_saves_and_writes_the_probe_vectors(tmp_path):
    probes, _ = ng_probes(NSX)
    deck, _ = build_deck(NSX, [], tmp_path, op_point=probes)
    vectors = op_vectors(probes)
    save = next(l for l in deck.splitlines() if l.startswith("save "))
    assert "@qq1[ic]" in save and "vfmeda_sense_xu1_0#branch" in save and "V(VCC)" in save
    assert f"let fmeda_op_{len(vectors) - 1} = " in deck
    write = next(l for l in deck.splitlines() if l.startswith("write "))
    assert write.split()[2:] == [f"fmeda_op_{k}" for k in range(len(vectors))]
    # A fault deck (no probes) is exactly what it was before F18.
    plain, _ = build_deck(NSX, [], tmp_path)
    assert "fmeda_op_" not in plain and "fmeda_sense_" not in plain


@pytest.mark.parametrize("name", ["fmeda_op_0", "vfmeda_sense_x"])
def test_the_new_reserved_names_are_refused_in_a_users_deck(tmp_path, name):
    with pytest.raises(ValueError, match="reserves"):
        build_deck(NSX.replace("RR4 DK 0 2K", f"RR4 DK {name} 2K"), [], tmp_path)


def test_ic_power_needs_every_pin_current_not_the_pin_names():
    import numpy as np
    x = np.linspace(0, 1e-3, 11)
    probe = OpProbe(ref="U1", card="XU1", kind="ic", nodes={"p1": "a", "p2": "0"},
                    currents={"p1": "ia", "p2": "ib"}, pin_names_known=False)
    data = {"v(a)": np.full(11, 12.0), "ia": np.full(11, 0.01), "ib": np.full(11, -0.01)}
    got = reduce_op_point(x, data, [probe], 0.0)["U1"]
    assert got["q"]["p.avg"] == pytest.approx(0.12) and got["pairBy"] == "extremes"
    data.pop("ib")
    assert "p.avg" not in reduce_op_point(x, data, [probe], 0.0)["U1"]["q"]


# --- the fallback when ngspice refuses a probe -------------------------------

def _fake_attempts(monkeypatch, with_probes: SimResult):
    calls = []

    def attempt(self, netlist, signals, workdir, tsettle, deadline, timeout, raw_budget,
                is_golden, capture_waves, options, op_point=None):
        calls.append(bool(op_point))
        return with_probes if op_point else SimResult("ok", measures={"m": 1.0}, seconds=0.1)

    monkeypatch.setattr(NgspiceEngine, "_attempt", attempt)
    return calls


def test_a_golden_deck_ngspice_refuses_with_probes_is_run_again_without(monkeypatch, tmp_path):
    calls = _fake_attempts(monkeypatch, SimResult(
        "failed", error="ngspice could not simulate this deck: Error: RHS \"@x[i]\" invalid"))
    probes, _ = ng_probes(NSX)
    res = NgspiceEngine(exe="ngspice").run_deck(NSX, tsettle=0.0, signals=[], workdir=tmp_path,
                                                is_golden=True, op_point=probes)
    assert calls == [True, False]
    assert res.status == "ok" and res.measures == {"m": 1.0} and res.op_point == {}
    assert "operating point not measured" in res.warnings[0] and "@x[i]" in res.warnings[0]


def test_a_timeout_with_probes_is_the_circuits_fault_and_not_retried(monkeypatch, tmp_path):
    calls = _fake_attempts(monkeypatch, SimResult("failed", error="exceeded the 600s limit"))
    probes, _ = ng_probes(NSX)
    res = NgspiceEngine(exe="ngspice").run_deck(NSX, tsettle=0.0, signals=[], workdir=tmp_path,
                                                is_golden=True, op_point=probes)
    assert calls == [True] and res.status == "failed"


# --- live ngspice ------------------------------------------------------------

@needs_ngspice
def test_the_altium_fixture_matches_altiums_own_operating_point(tmp_path):
    probes, _ = ng_probes(NSX)
    res = LocalExecutor(NgspiceEngine()).execute(
        [Deck(0, "golden", NSX)], tsettle=1e-4, signals=[], workdir=tmp_path, op_point=probes)[0]
    assert res.status == "ok", res.error
    op = res.op_point
    # The values tests/test_op_point_altium.py verified on Altium itself.
    assert op["R1"]["q"]["p.avg"] == pytest.approx(0.124621, rel=1e-3)
    assert op["Q1"]["q"]["p.avg"] == pytest.approx(0.009433, rel=1e-3)
    assert op["M1"]["q"]["p.avg"] == pytest.approx(0.040875, rel=1e-3)
    assert op["D1"]["q"]["i.avg"] == pytest.approx(0.00565, rel=1e-3)
    assert op["C1"]["q"]["u.peak"] == pytest.approx(12.0, rel=1e-4)
    assert op["Q1"]["q"]["uce.peak"] == pytest.approx(0.8366, rel=1e-3)
    # The IC: supply from its named pins, and the power Altium cannot measure.
    u1 = op["U1"]
    assert u1["q"]["supply.avg"] == pytest.approx(12.0, rel=1e-4) and u1["pairBy"] == "names"
    assert u1["q"]["p.avg"] == pytest.approx(0.144, rel=1e-4)
    assert not any(r["notes"] for r in op.values())


@needs_ngspice
def test_the_ltspice_fixture_matches_ltspices_operating_point(tmp_path):
    probes, _ = ng_probes(NET, "ltspice")
    res = NgspiceEngine().run_deck(NET, tsettle=1e-3, signals=[], workdir=tmp_path,
                                   op_point=probes, is_golden=True)
    assert res.status == "ok", res.error
    op = res.op_point
    # The tolerances and values of tests/test_op_point_ltspice.py.
    assert op["R1"]["q"]["p.avg"] == pytest.approx(0.0896, rel=0.03)
    assert op["C1"]["q"]["u.peak"] == pytest.approx(12.0, rel=1e-3)
    assert op["Q1"]["q"]["p.avg"] == pytest.approx(0.0145, rel=0.05)
    assert op["M1"]["q"]["p.avg"] == pytest.approx(0.0409, rel=0.03)
    assert op["XU1"]["q"]["p.avg"] == pytest.approx(0.144, rel=1e-3)
    assert op["XU1"]["q"]["supply.avg"] == pytest.approx(12.0, rel=1e-3)


@needs_ngspice
def test_sense_sources_do_not_move_the_detection_signals_and_faults_get_no_probes(tmp_path):
    from app.models.fault_simulation import MeasurementSignal
    sigs = [MeasurementSignal(kind="v", a="A"), MeasurementSignal(kind="v", a="C")]
    probes, _ = ng_probes(NSX)
    fault = NSX.replace("RR4 DK 0 2K", "RR4 DK 0 1K")
    ex = LocalExecutor(NgspiceEngine())
    got = ex.execute([Deck(0, "golden", NSX), Deck(1, "fault", fault)], tsettle=1e-4,
                     signals=sigs, workdir=tmp_path / "with", op_point=probes)
    plain = ex.execute([Deck(0, "golden", NSX)], tsettle=1e-4, signals=sigs,
                       workdir=tmp_path / "without")[0]
    assert got[0].status == "ok" and got[1].status == "ok", (got[0].error, got[1].error)
    for key, value in plain.measures.items():
        assert got[0].measures[key] == pytest.approx(value, rel=1e-9, abs=1e-12), key
    assert got[0].op_point and got[1].op_point is None


@needs_ngspice
def test_a_probe_ngspice_refuses_costs_only_the_operating_point(tmp_path):
    probes, _ = ng_probes(NSX)
    bad = [p.model_copy(update={"currents": {"a": "@rr1[nosuchparam]"},
                                "requests": ["@rr1[nosuchparam]"]}) if p.ref == "R1" else p
           for p in probes]
    from app.models.fault_simulation import MeasurementSignal
    res = NgspiceEngine().run_deck(NSX, tsettle=1e-4, workdir=tmp_path, is_golden=True,
                                   signals=[MeasurementSignal(kind="v", a="A")], op_point=bad)
    assert res.status == "ok", res.error
    assert res.op_point == {}
    assert res.measures["v(A).dc"] == pytest.approx(6.0, rel=1e-6)
    assert "operating point not measured" in res.warnings[0]


@needs_ngspice
def test_the_runner_returns_the_operating_point_for_an_ngspice_job(tmp_path):
    from runner.jobrunner import execute_job
    probes, save_all = ng_probes(NSX)
    job = {"jobId": "ngspice-op", "decks": [{"faultId": 0, "label": "golden", "netlist": NSX},
                                            {"faultId": 1, "label": "f", "netlist": NSX}],
           "tsettle": 1e-4, "signals": [{"kind": "v", "a": "A"}], "simulator": "ngspice",
           "opPoint": [p.model_dump(by_alias=True) for p in probes], "opPointSaveAll": save_all}
    rows = {r["faultId"]: r for r in execute_job(job, find_ngspice(), tmp_path, simulator="ngspice")}
    assert rows[0]["status"] == "ok", rows[0].get("error")
    assert rows[0]["opPoint"]["U1"]["q"]["p.avg"] == pytest.approx(0.144, rel=1e-4)
    assert "opPoint" not in rows[1]


@needs_ngspice
def test_an_old_runner_without_the_capability_reads_runner_outdated(tmp_path, monkeypatch):
    """A 1.3.0 runner's ngspice engine has no op_point capability: it drops the
    probes, returns no opPoint, and the server says to update the runner."""
    import dataclasses

    from app.api.v1.fault_simulation import op_point_status
    from app.services.fault_simulation_service import CampaignOutcome
    from runner.jobrunner import execute_job

    monkeypatch.setattr(NgspiceEngine, "capabilities",
                        dataclasses.replace(NgspiceEngine.capabilities, op_point=False))
    probes, _ = ng_probes(NSX)
    job = {"jobId": "old", "decks": [{"faultId": 0, "label": "golden", "netlist": NSX}],
           "tsettle": 1e-4, "signals": [{"kind": "v", "a": "A"}],
           "opPoint": [p.model_dump(by_alias=True) for p in probes]}
    row = execute_job(job, find_ngspice(), tmp_path, simulator="ngspice")[0]
    assert row["status"] == "ok" and "opPoint" not in row
    outcome = CampaignOutcome(golden=SimResult("ok"), runs=[], total_lambda=0.0,
                              detected_lambda=0.0, excluded_lambda=0.0, failed_runs=0,
                              waves={}, op_point=row.get("opPoint"))
    assert op_point_status(probes, True, outcome) == "runner_outdated"
