# tests/test_fault_sim_binary_and_guards.py
"""Binary `.raw` reader and the runaway size/rate guards.

These run WITHOUT LTspice. The end-to-end campaign in test_fault_simulation.py
needs a real LTspice to prove the whole chain; these prove the two pieces that
changed underneath it in isolation:

  1. parse_raw now reads LTspice's BINARY `.raw` via spicelib. spicelib's
     RawWrite authors a real binary file here, so the parse is exercised against
     the actual byte format, not a mock -- names, arrays, the case-insensitive
     `wanted` filter, the always-kept time axis, and the AC/complex refusal.

  2. The runaway decision (_runaway_reason) and run()'s poll loop: a `.raw` that
     crosses its size budget is killed with the right wording (fault vs golden),
     a genuinely fast-growing file trips the rate backstop, and a large-but-slow
     or plateauing file does NOT -- the false-positive that this whole change
     exists to prevent.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from app.models.fault_simulation import MeasurementSignal
from app.services.executors import (
    RUNAWAY_FLOOR_BYTES,
    RUNAWAY_GOLDEN_MULTIPLE,
    Deck,
    LocalExecutor,
)
from app.services.simulators import ltspice
from app.services.simulators.base import EngineCapabilities
from app.services.simulators.ltspice import (
    MAX_RAW_BYTES,
    RUNAWAY_MB_PER_S,
    LTspiceSimulator,
    SimResult,
    _runaway_reason,
    measure_signal,
    parse_raw,
)
from app.services.simulators.per_deck import PerDeckEngine

# spicelib is a hard dependency of ltspice.parse_raw, so importing it here for
# the WRITE side cannot newly skip these tests -- collection would already have
# failed if it were missing. RawWrite is the reference authoring tool.
from spicelib.raw.raw_write import RawWrite, Trace

MB = 1024 * 1024

_NET = """* guard test
V1 a 0 DC 5
R1 a 0 1k
.tran 0 1m 0 1u
.end
"""
_SIGNALS = [MeasurementSignal(kind="v", a="a")]


def _write_binary_raw(path, traces, *, plot_name="Transient Analysis"):
    """Author a real binary LTspice-format `.raw`. First trace is the axis.

    `traces` is a list of (name, data, whattype). RawWrite defaults to the
    fast-access binary layout, exactly what LTspice writes without `-ascii`.
    """
    w = RawWrite(plot_name=plot_name)
    for name, data, kind in traces:
        w.add_trace(Trace(name, np.asarray(data, dtype=float), whattype=kind))
    w.save(str(path))
    return path


# ---- the binary parser ------------------------------------------------------

def test_binary_raw_round_trips_names_arrays_and_wanted_filter(tmp_path):
    t = [0.0, 1e-6, 2e-6, 3e-6]
    v = [0.0, 1.0, 2.0, 3.0]
    i = [0.0, -0.1, -0.2, -0.3]
    other = [9.0, 9.0, 9.0, 9.0]
    raw = _write_binary_raw(tmp_path / "run.raw", [
        ("time", t, "time"),
        ("V(n1)", v, "voltage"),
        ("I(r1)", i, "current"),
        ("V(n2)", other, "voltage"),
    ])

    out = parse_raw(raw, wanted=["V(n1)", "I(r1)"])

    # Names exactly as written; time is always kept; the unrequested V(n2) is
    # dropped by the filter.
    assert set(out) == {"time", "V(n1)", "I(r1)"}
    assert all(isinstance(a, np.ndarray) for a in out.values())
    # Binary current/voltage traces round-trip at float32 precision.
    np.testing.assert_allclose(out["time"], t, rtol=1e-6, atol=1e-12)
    np.testing.assert_allclose(out["V(n1)"], v, rtol=1e-6, atol=1e-6)
    np.testing.assert_allclose(out["I(r1)"], i, rtol=1e-6, atol=1e-6)


def test_binary_raw_wanted_is_case_insensitive_and_always_keeps_time(tmp_path):
    raw = _write_binary_raw(tmp_path / "run.raw", [
        ("time", [0.0, 1.0, 2.0], "time"),
        ("V(OUT)", [1.0, 2.0, 3.0], "voltage"),
    ])
    # Asked for in the wrong case; must still match, and time comes back unasked.
    out = parse_raw(raw, wanted=["v(out)"])
    assert set(out) == {"time", "V(OUT)"}


def test_binary_raw_with_no_filter_returns_every_trace(tmp_path):
    raw = _write_binary_raw(tmp_path / "run.raw", [
        ("time", [0.0, 1.0], "time"),
        ("V(a)", [1.0, 2.0], "voltage"),
        ("I(b)", [0.0, 1.0], "current"),
    ])
    assert set(parse_raw(raw)) == {"time", "V(a)", "I(b)"}


def test_measure_signal_on_a_parsed_binary_trace_is_exact(tmp_path):
    # A ramp whose trapezoidal dc/rms and pp are hand-computable, and whose
    # integer samples are exact even in the binary float32 encoding.
    t = [0.0, 1.0, 2.0, 3.0]
    y = [0.0, 1.0, 2.0, 3.0]
    raw = _write_binary_raw(tmp_path / "run.raw",
                            [("time", t, "time"), ("V(n1)", y, "voltage")])

    out = parse_raw(raw, wanted=["V(n1)"])
    m = measure_signal(out["time"], out["V(n1)"], ["dc", "pp", "rms"], tsettle=0.0)

    assert m["dc"] == pytest.approx(1.5)                 # trapz(y,x)/span = 4.5/3
    assert m["pp"] == pytest.approx(3.0)                 # max - min = 3 - 0
    assert m["rms"] == pytest.approx((9.5 / 3) ** 0.5)   # sqrt(trapz(y^2,x)/span)


def test_an_ac_complex_raw_is_refused(tmp_path):
    raw = tmp_path / "ac.raw"
    w = RawWrite(plot_name="AC Analysis")
    w.add_trace(Trace("frequency", np.array([1e3, 2e3, 3e3]),
                      whattype="frequency", numerical_type="complex"))
    w.add_trace(Trace("V(n1)", np.array([1 + 2j, 3 + 4j, 5 + 6j]),
                      whattype="voltage", numerical_type="complex"))
    w.save(str(raw))

    with pytest.raises(ValueError, match="transient only"):
        parse_raw(raw)


# ---- the runaway decision (pure, no LTspice) --------------------------------

def test_size_budget_trips_with_fault_wording():
    reason = _runaway_reason([(0.0, 500 * MB)], 400 * MB, is_golden=False)
    assert reason and "runaway" in reason and "400 MB" in reason


def test_size_budget_trips_with_golden_wording():
    reason = _runaway_reason([(0.0, 500 * MB)], 400 * MB, is_golden=True)
    assert reason and "fault-free" in reason
    # A golden run has no injected fault, so it must not be blamed on one.
    assert "the fault drove" not in reason


def test_size_budget_uses_the_narrowed_fault_budget_not_the_absolute_cap():
    # 80 MB is fine under the 400 MB cap but over a golden-relative 64 MB budget.
    assert _runaway_reason([(0.0, 80 * MB)], MAX_RAW_BYTES, is_golden=False) is None
    assert _runaway_reason([(0.0, 80 * MB)], 64 * MB, is_golden=False) is not None


def test_sustained_growth_rate_trips_the_backstop():
    # ~60 MB/s averaged across a >3 s window, well under the size cap.
    samples = [(0.0, 0), (1.0, 60 * MB), (2.0, 120 * MB), (3.5, 210 * MB)]
    reason = _runaway_reason(samples, MAX_RAW_BYTES, is_golden=False)
    assert reason and str(RUNAWAY_MB_PER_S) in reason and "runaway" in reason


def test_sustained_rate_on_the_golden_uses_golden_wording():
    samples = [(0.0, 0), (1.0, 60 * MB), (2.0, 120 * MB), (3.5, 210 * MB)]
    reason = _runaway_reason(samples, MAX_RAW_BYTES, is_golden=True)
    assert reason and "fault-free" in reason


def test_slow_steady_growth_does_not_trip_the_rate_backstop():
    # ~10 MB/s across the window: a large-but-healthy run, must survive.
    samples = [(0.0, 0), (1.0, 10 * MB), (2.0, 20 * MB), (3.5, 35 * MB)]
    assert _runaway_reason(samples, MAX_RAW_BYTES, is_golden=False) is None


def test_a_fast_burst_shorter_than_the_window_does_not_trip():
    # A large instantaneous jump but < RUNAWAY_WINDOW of history: no anchor yet,
    # so the rate guard holds fire (the size cap still backstops it).
    samples = [(0.0, 0), (1.0, 300 * MB)]
    assert _runaway_reason(samples, MAX_RAW_BYTES, is_golden=False) is None


def test_growth_that_plateaus_is_not_a_runaway():
    # Grew early, then flat across the whole window: average rate ~0.
    samples = [(0.0, 0), (1.0, 200 * MB), (4.5, 200 * MB)]
    assert _runaway_reason(samples, MAX_RAW_BYTES, is_golden=False) is None


def test_no_samples_is_never_a_runaway():
    assert _runaway_reason([], MAX_RAW_BYTES, is_golden=False) is None


# ---- run()'s poll loop, with a faked LTspice process ------------------------

class _FakeProc:
    """Stands in for a launched LTspice: scripted poll() values, no real kill."""

    def __init__(self, poll_values):
        self.pid = -1
        self._values = list(poll_values)
        self._i = 0

    def poll(self):
        if self._i < len(self._values):
            v = self._values[self._i]
            self._i += 1
            return v
        return self._values[-1] if self._values else 0

    def wait(self, timeout=None):
        return 0


def _install_fake_ltspice(monkeypatch, popen):
    """Point the ltspice module at a fake process and a no-op killer."""
    monkeypatch.setattr(ltspice.subprocess, "Popen", popen)
    monkeypatch.setattr(ltspice, "_kill", lambda proc: None)


def test_run_kills_a_fault_raw_that_blows_the_budget(tmp_path, monkeypatch):
    budget = 8 * 1024   # tiny, so the test writes almost nothing

    def fake_popen(cmd, cwd=None, **kw):
        (Path(cwd) / "run.raw").write_bytes(b"\0" * (budget + 4096))
        return _FakeProc([None])          # "runs" until killed
    _install_fake_ltspice(monkeypatch, fake_popen)

    res = LTspiceSimulator(exe="X:/fake-ltspice.exe").run_deck(
        _NET, tsettle=0.0, signals=_SIGNALS, workdir=tmp_path,
        raw_budget=budget, is_golden=False)

    assert res.status == "failed"
    assert "runaway" in res.error
    assert res.raw_bytes >= budget


def test_run_kills_a_golden_budget_blow_with_golden_wording(tmp_path, monkeypatch):
    budget = 8 * 1024

    def fake_popen(cmd, cwd=None, **kw):
        (Path(cwd) / "run.raw").write_bytes(b"\0" * (budget + 4096))
        return _FakeProc([None])
    _install_fake_ltspice(monkeypatch, fake_popen)

    res = LTspiceSimulator(exe="X:/fake-ltspice.exe").run_deck(
        _NET, tsettle=0.0, signals=_SIGNALS, workdir=tmp_path,
        raw_budget=budget, is_golden=True)

    assert res.status == "failed"
    assert "fault-free" in res.error
    assert "the fault drove" not in res.error


def test_run_parses_a_bounded_binary_raw_that_stops_growing(tmp_path, monkeypatch):
    def fake_popen(cmd, cwd=None, **kw):
        _write_binary_raw(Path(cwd) / "run.raw", [
            ("time", [0.0, 1.0, 2.0, 3.0], "time"),
            ("V(a)", [0.0, 1.0, 2.0, 3.0], "voltage"),
        ])
        return _FakeProc([None, 0])       # one poll running, then it exits
    _install_fake_ltspice(monkeypatch, fake_popen)

    res = LTspiceSimulator(exe="X:/fake-ltspice.exe").run_deck(
        _NET, tsettle=0.0, signals=_SIGNALS, workdir=tmp_path,
        raw_budget=MAX_RAW_BYTES, is_golden=False)

    assert res.status == "ok"
    assert res.raw_bytes > 0
    assert res.measures["v(a).dc"] == pytest.approx(1.5)


# ---- the golden -> fault budget calibration in the executor -----------------

@pytest.mark.parametrize("golden_mb, expected_budget", [
    (40, RUNAWAY_GOLDEN_MULTIPLE * 40 * MB),   # 160 MB: 4x the golden beats floor
    (1, RUNAWAY_FLOOR_BYTES),                  # 4 MB < floor -> 64 MB floor wins
])
def test_local_executor_calibrates_fault_budget_from_the_golden(
        tmp_path, golden_mb, expected_budget):
    """The golden run's `.raw` size sets the faults' budget, the same way its
    runtime sets their timeout. Golden itself always gets the absolute cap."""
    calls: list[tuple[bool, int]] = []

    class StubEngine(PerDeckEngine):
        name = "stub"
        capabilities = EngineCapabilities(
            signal_kinds=frozenset({"v", "vdiff", "i"}),
            analyses=frozenset({"tran"}),
        )

        def run_deck(self, netlist, *, tsettle, signals, workdir, timeout,
                     raw_budget, is_golden):
            calls.append((is_golden, raw_budget))
            size = golden_mb * MB if is_golden else 0
            return SimResult("ok", seconds=1.0, raw_bytes=size)

    decks = [Deck(0, "golden", _NET), Deck(1, "f1", _NET), Deck(2, "f2", _NET)]
    StubEngine().run_campaign(
        decks, tsettle=0.0, signals=_SIGNALS, workdir=tmp_path)

    assert calls[0] == (True, MAX_RAW_BYTES)         # golden: absolute cap
    assert calls[1] == (False, expected_budget)      # faults: calibrated budget
    assert calls[2] == (False, expected_budget)
