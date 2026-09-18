# tests/test_altium_engine.py
"""Altium as an engine plugin. What can be asserted without opening Altium."""
from __future__ import annotations

import pytest

from app.models.fault_simulation import MeasurementSignal
from app.services.simulators.altium.engine import AltiumEngine
from app.services.simulators.base import check_signals
from app.services.simulators.ltspice import UnmeasurableSignal
from app.services.simulators.registry import REGISTRY, get


def test_it_is_registered_under_a_stable_name():
    assert "altium" in REGISTRY
    assert get("altium").label
    assert ".nsx" in get("altium").file_extensions


def test_it_declares_that_it_cannot_measure_device_currents():
    """Measured, not assumed: four probe syntaxes plus a 0 V sense source all
    returned no wave while the deck reported ok. Silence is the danger."""
    caps = AltiumEngine.capabilities
    assert "i" not in caps.signal_kinds
    assert {"v", "vdiff"} <= caps.signal_kinds
    assert "i" in caps.unsupported_reason


def test_a_current_signal_is_refused_before_anything_runs():
    with pytest.raises(UnmeasurableSignal):
        check_signals(AltiumEngine(exe="X:/fake/X2.exe"),
                      [MeasurementSignal(kind="i", a="RR1", device="RR1")])


def test_a_voltage_signal_is_accepted():
    check_signals(AltiumEngine(exe="X:/fake/X2.exe"),
                  [MeasurementSignal(kind="v", a="OUT")])


def test_it_is_exclusive_and_not_headless():
    """A GUI singleton driven through the foreground window: two campaigns at
    once on one machine would fight over focus."""
    caps = AltiumEngine.capabilities
    assert caps.exclusive is True
    assert caps.headless is False
