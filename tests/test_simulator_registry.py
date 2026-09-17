# tests/test_simulator_registry.py
"""Detection is a scored vote, not a chain of conditionals, so it still works
at five dialects. The file is evidence; the project setting is a memory."""
from __future__ import annotations

import pytest

from app.services.simulators.registry import REGISTRY, detect_dialect, get

LT = "* board.asc\nV1 vcc 0 DC 5\n.tran 0 1m 0 1u\n.backanno\n.end\n"
UNKNOWN = "V1 vcc 0 DC 5\nR1 vcc out 1k\n.end\n"


def test_ltspice_is_registered_under_a_stable_name():
    assert "ltspice" in REGISTRY
    assert get("ltspice").label == "LTspice"


def test_an_unknown_name_raises_rather_than_defaulting():
    with pytest.raises(KeyError):
        get("spectre")


def test_an_ltspice_deck_is_detected_confidently():
    got = detect_dialect(LT)
    assert got.name == "ltspice"
    assert got.confident is True


def test_an_unmarked_deck_falls_back_to_the_project_default():
    got = detect_dialect(UNKNOWN, default="ltspice")
    assert got.name == "ltspice"
    assert got.confident is False       # a fallback, and it says so


def test_an_unmarked_deck_with_no_default_names_nothing():
    got = detect_dialect(UNKNOWN)
    assert got.name is None
    assert got.confident is False
