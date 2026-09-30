# tests/test_op_point_altium.py
"""Feature 10, Task 4A: Altium measures the operating point on the golden deck.

Mirrors test_op_point_ltspice.py's shape: a unit test that fakes the batch so
no GUI starts, plus integration tests (skipped without Altium) that run the
real fixture and check the verified numbers from the task brief.
"""
from pathlib import Path

import pytest

from app.services.operating_point.probes import build_probes
from app.services.simulators.altium.driver import find_altium
from app.services.simulators.altium.engine import AltiumEngine
from app.services.simulators.registry import get

NSX = (Path(__file__).parent / "fixtures" / "altium" / "op_point_demo.nsx").read_text()


def test_altium_declares_operating_point_support():
    assert AltiumEngine.capabilities.op_point is True


def test_only_deck_0_is_given_the_probe_requests(tmp_path, monkeypatch):
    """Fake the batch so no GUI starts: capture the netlists Altium would open."""
    import app.services.simulators.altium.engine as eng
    written = {}

    def fake_batch(driver, netlists, progress=None, **kw):
        for d, path in netlists.items():
            written[d] = Path(path).read_text()

        class R:
            results = {}

            def get(self, fault_id):
                return None

        return R()

    monkeypatch.setattr(eng, "simulate_batch", fake_batch)
    monkeypatch.setattr(eng, "AltiumDriver", lambda **kw: object())
    e = AltiumEngine(exe="X2.exe", work_root=tmp_path)
    monkeypatch.setattr(e, "_measure", lambda *a, **kw: None)
    probes, _ = build_probes(NSX, get("altium").dialect)
    from app.services.executors import Deck
    e.run_campaign([Deck(0, "g", NSX), Deck(1, "f", NSX)], tsettle=0.0, signals=[],
                   workdir=tmp_path, op_point=probes)
    assert "{Q1[ic]}" in written[0] and "{R1[p]}" in written[0]
    assert "[ic]" not in written[1]


ALT = find_altium()


@pytest.mark.skipif(ALT is None, reason="Altium Designer is not installed here")
def test_the_golden_run_measures_the_fixture_on_altium(tmp_path):
    from app.services.executors import Deck, LocalExecutor
    probes, save_all = build_probes(NSX, get("altium").dialect)
    res = LocalExecutor(AltiumEngine()).execute(
        [Deck(0, "golden", NSX)], tsettle=1e-4, signals=[], workdir=tmp_path,
        op_point=probes, op_point_save_all=save_all)[0]
    assert res.status == "ok", res.error
    op = res.op_point
    assert op["R1"]["q"]["p.avg"] == pytest.approx(0.124621, rel=1e-3)
    assert op["Q1"]["q"]["p.avg"] == pytest.approx(0.009433, rel=1e-3)
    assert op["M1"]["q"]["p.avg"] == pytest.approx(0.040875, rel=1e-3)
    assert op["D1"]["q"]["i.avg"] == pytest.approx(0.00565, rel=1e-3)
    assert op["C1"]["q"]["u.peak"] == pytest.approx(12.0, rel=1e-4)


@pytest.mark.skipif(ALT is None, reason="Altium Designer is not installed here")
def test_altium_ic_gets_supply_but_no_power(tmp_path):
    from app.services.executors import Deck, LocalExecutor
    probes, _ = build_probes(NSX, get("altium").dialect)
    res = LocalExecutor(AltiumEngine()).execute(
        [Deck(0, "golden", NSX)], tsettle=1e-4, signals=[], workdir=tmp_path, op_point=probes)[0]
    u1 = res.op_point["U1"]
    assert u1["q"]["supply.avg"] == pytest.approx(12.0, rel=1e-4) and "p.avg" not in u1["q"]
    assert any("IC power" in n for n in u1["notes"])
