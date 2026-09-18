# tests/test_altium_sdf.py
"""Altium writes results as a .sdf: ASCII header, then interleaved binary
float64. This parser is what lets Altium traces be measured by exactly the same
code that measures LTspice's, which is what keeps the two simulators' verdicts
comparable."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from app.services.simulators.altium.sdf import read_sdf
from app.services.simulators.ltspice import decimate, measure_signal

FIXTURE = Path(__file__).parent / "fixtures" / "altium" / "rlc_tran.sdf"


def test_it_reads_a_transient_and_names_its_signals():
    d = read_sdf(FIXTURE)
    assert d.analysis == "tran"
    assert d.signal_names                      # at least one wave
    assert "time" not in d.signal_names        # the sweep axis is not a signal


def test_every_wave_has_matching_x_and_y_lengths():
    d = read_sdf(FIXTURE)
    for name in d.signal_names:
        w = d.require(name)
        assert len(w.x) == len(w.y) > 1


def test_a_trace_feeds_sbfmedas_own_measurement_code_unchanged():
    """The whole point: one measurement implementation, two simulators."""
    d = read_sdf(FIXTURE)
    w = d.require(d.signal_names[0])
    x, y = np.asarray(w.x, dtype=float), np.asarray(w.y, dtype=float)
    m = measure_signal(x, y, ["dc", "pp", "rms"], tsettle=0.0)
    assert set(m) == {"dc", "pp", "rms"}
    assert m["pp"] == pytest.approx(w.peak_to_peak, rel=1e-12)


def test_decimation_preserves_the_envelope():
    d = read_sdf(FIXTURE)
    w = d.require(d.signal_names[0])
    x, y = np.asarray(w.x, dtype=float), np.asarray(w.y, dtype=float)
    _, dy = decimate(x, y)
    assert max(dy) == pytest.approx(max(y))
    assert min(dy) == pytest.approx(min(y))


def test_an_unknown_signal_raises_rather_than_returning_empty():
    with pytest.raises(Exception):
        read_sdf(FIXTURE).require("v(nosuchnode)")
