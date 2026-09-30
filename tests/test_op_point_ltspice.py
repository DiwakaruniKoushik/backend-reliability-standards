from pathlib import Path

import pytest

from app.services.operating_point.probes import build_probes
from app.services.simulators.ltspice import LTspiceEngine, prepare_deck
from app.services.simulators.per_deck import PerDeckEngine
from app.services.simulators.registry import get
from app.services.simulators.base import SimResult

NET = (Path(__file__).parent / "fixtures" / "op_point_demo.net").read_text()


def test_prepare_deck_adds_the_probe_vectors_or_saves_everything():
    deck = prepare_deck(NET, [], extra=["V(vcc)", "I(R1)"])
    assert ".save V(vcc) I(R1)" in deck
    assert ".save" not in prepare_deck(NET, [], extra=["V(vcc)"], save_all=True)


def test_only_the_golden_deck_receives_the_probes():
    seen = []

    class Fake(PerDeckEngine):
        def run_deck(self, netlist, *, tsettle, signals, workdir, timeout, raw_budget, is_golden, **kw):
            seen.append((is_golden, kw.get("op_point")))
            return SimResult("ok", measures={"x": 1.0}, seconds=0.1)

    from app.services.executors import Deck
    Fake().run_campaign([Deck(0, "g", NET), Deck(1, "f", NET)], tsettle=0.0, signals=[],
                        workdir=Path("."), op_point=["P"], op_point_save_all=False)
    assert seen == [(True, ["P"]), (False, None)]


def test_ltspice_declares_operating_point_support():
    assert LTspiceEngine.capabilities.op_point is True


LT = LTspiceEngine()


@pytest.mark.skipif(not LT.exe, reason="LTspice is not installed")
def test_the_golden_run_measures_the_fixture_like_the_hand_check(tmp_path):
    probes, save_all = build_probes(NET, get("ltspice").dialect)
    res = LT.run_deck(NET, tsettle=1e-3, signals=[], workdir=tmp_path, op_point=probes,
                      op_point_save_all=save_all, is_golden=True)
    assert res.status == "ok", res.error
    op = res.op_point
    assert op["R1"]["q"]["p.avg"] == pytest.approx(0.0896, rel=0.03)
    assert op["C1"]["q"]["u.peak"] == pytest.approx(12.0, rel=1e-3)
    assert op["Q1"]["q"]["p.avg"] == pytest.approx(0.0145, rel=0.05)
    assert op["M1"]["q"]["p.avg"] == pytest.approx(0.0409, rel=0.03)
    assert op["XU1"]["q"]["p.avg"] == pytest.approx(0.144, rel=1e-3)
    assert op["XU1"]["q"]["supply.avg"] == pytest.approx(12.0, rel=1e-3)


@pytest.mark.skipif(not LT.exe, reason="LTspice is not installed")
def test_save_all_still_parses_only_the_wanted_vectors(tmp_path, monkeypatch):
    import app.services.simulators.ltspice as lt
    asked = {}
    real = lt.parse_raw

    def spy(path, wanted=None):
        asked["wanted"] = wanted
        return real(path, wanted)

    monkeypatch.setattr(lt, "parse_raw", spy)
    probes, _ = build_probes(NET, get("ltspice").dialect)
    LT.run_deck(NET, tsettle=0.0, signals=[], workdir=tmp_path, op_point=probes,
                op_point_save_all=True, is_golden=True)
    assert asked["wanted"] is not None and "Ix(xu1:vcc)" in asked["wanted"]


@pytest.mark.skipif(not LT.exe, reason="LTspice is not installed")
def test_a_failing_op_point_reduction_never_fails_the_golden_deck(tmp_path, monkeypatch):
    """The reduction is a side step on deck 0: a bug in it costs only the
    operating point (an empty result plus a warning), never the deck."""
    import app.services.simulators.op_point as op_mod

    def boom(*args, **kwargs):
        raise ValueError("bad probe")

    monkeypatch.setattr(op_mod, "reduce_op_point", boom)
    probes, save_all = build_probes(NET, get("ltspice").dialect)
    res = LT.run_deck(NET, tsettle=1e-3, signals=[], workdir=tmp_path, op_point=probes,
                      op_point_save_all=save_all, is_golden=True)
    assert res.status == "ok", res.error
    assert res.op_point == {}
    assert any("operating point" in w and "bad probe" in w for w in res.warnings)
