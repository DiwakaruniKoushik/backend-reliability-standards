# tests/test_ltspice_engine.py
"""LTspice as a plugin. Behaviour is unchanged; only its shape is."""
from __future__ import annotations

from app.services.simulators.ltspice import LTspiceEngine, LTspiceSimulator
from app.services.simulators.per_deck import PerDeckEngine


def test_it_is_a_per_deck_engine():
    assert issubclass(LTspiceEngine, PerDeckEngine)


def test_it_declares_its_name_and_the_signals_it_supports():
    caps = LTspiceEngine.capabilities
    assert LTspiceEngine.name == "ltspice"
    assert caps.signal_kinds == frozenset({"v", "vdiff", "i"})
    assert caps.analyses == frozenset({"tran"})


def test_it_is_not_exclusive_and_is_not_headless():
    caps = LTspiceEngine.capabilities
    assert caps.exclusive is False      # several may run at once
    assert caps.headless is False       # a native binary, not in the container


def test_the_old_name_still_resolves():
    assert LTspiceSimulator is LTspiceEngine
