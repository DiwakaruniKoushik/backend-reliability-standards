# tests/test_injection_is_dialect_aware.py
"""A second dialect is only real if the planning path uses it.

Stripping .PROBE is correct for LTspice and wrong for Altium, where .PROBE is
the only way to ask for output. If planning always strips, an Altium campaign
simulates a deck that reports nothing.
"""
from __future__ import annotations

from app.services.simulators.registry import detect_dialect, get

ALTIUM = """RLC circuit
.options MixedSimGenerated
RR W X 12k TC1=0 TC2=0
VV W 0 DC 5
.PROBE {V(X)} =PLOT(1) =AXIS(1) =UNITS(V)
.TRAN 400.0u 50.00m 0 400.0u
.END
"""


def test_the_altium_deck_is_detected():
    assert detect_dialect(ALTIUM).name == "altium"


def test_planning_keeps_probe_directives_for_an_altium_deck():
    dialect = get(detect_dialect(ALTIUM).name).dialect
    kept, _ = dialect.strip_analyses(ALTIUM)
    assert ".PROBE" in kept


def test_components_are_reported_by_their_schematic_names():
    """A user looking at RR1 in the FMEDA sheet would not recognise it; the
    schematic says R1, and the BOM is matched by that name."""
    dialect = get("altium").dialect
    assert dialect.to_schematic("RR1") == "R1"
