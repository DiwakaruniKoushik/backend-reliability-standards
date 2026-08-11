# tests/test_deck_preparation.py
"""What the deck handed to LTspice actually contains.

THE BUG THESE EXIST FOR
    `prepare_deck` used to delete the user's `.tran` and write `.tran <tstep>
    <tstop>` from two numbers typed into the UI. LTspice's directive is
    `.tran <Tstep> <Tstop> [<Tstart> [<Tmaxstep>]] [modifiers]`, and the field
    that bounds the integrator is the FOURTH -- Tmaxstep -- not the second. The
    regenerated line therefore set no maximum timestep at all, LTspice fell back
    to its own coarse default, and a circuit whose behaviour lives below that
    ceiling was integrated flat. A Colpitts or Clapp oscillator came back as a
    straight DC line. The rewrite also discarded `uic` and `startup`, which is
    how such a circuit is told not to start from its DC equilibrium.

    So these tests are about PRESERVATION: whatever the deck says, LTspice sees.

No LTspice needed -- this is deck text, not physics.
"""
from __future__ import annotations

import pytest

from app.models.fault_simulation import MeasurementSignal
from app.services.simulators.ltspice import (
    MissingAnalysis,
    prepare_deck,
    tran_directive,
)

SIGNALS = [MeasurementSignal(kind="v", a="out")]

OSC = """* clapp oscillator
VCC vcc 0 DC 12
Q1 out base 0 QMOD
L1 vcc out 10u
C1 out base 100p
C2 base 0 470p
C3 out 0 22p
.model QMOD NPN(BF=200)
.tran 0 200u 0 100p startup
.end
"""


def test_the_decks_tran_reaches_ltspice_untouched():
    """Every field survives, in order. Tmaxstep is the whole point."""
    out = prepare_deck(OSC, SIGNALS)
    assert ".tran 0 200u 0 100p startup" in out
    # And nothing invented a second one.
    assert out.count(".tran") == 1


def test_modifiers_and_maximum_timestep_are_not_dropped():
    for line in (".tran 0 1m 0 1n",
                 ".tran 0 1m 0 1n uic",
                 ".tran 1n 1m 500u 10p",
                 ".TRAN 0 5u 0 1p startup"):
        deck = f"* t\nV1 a 0 1\nR1 a 0 1k\n{line}\n.end\n"
        assert line in prepare_deck(deck, SIGNALS)


def test_a_deck_with_no_analysis_is_refused_not_guessed():
    """A guessed time window is not a neutral default.

    It is the single setting that decides whether the circuit's behaviour is
    resolved at all, and a guess that quietly produced a flat trace is the
    failure this module exists to prevent.
    """
    deck = "* t\nV1 a 0 1\nR1 a 0 1k\n.end\n"
    with pytest.raises(MissingAnalysis) as exc:
        prepare_deck(deck, SIGNALS)
    assert ".tran" in str(exc.value)


def test_save_is_appended_before_end_and_end_is_not_duplicated():
    out = prepare_deck(OSC, SIGNALS)
    lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
    assert lines[-1] == ".end"
    assert sum(1 for ln in lines if ln == ".end") == 1
    assert lines[-2].lower().startswith(".save")
    assert "V(out)" in lines[-2]


def test_circuit_lines_and_models_are_left_exactly_as_written():
    out = prepare_deck(OSC, SIGNALS)
    for line in ("VCC vcc 0 DC 12", "Q1 out base 0 QMOD", "L1 vcc out 10u",
                 ".model QMOD NPN(BF=200)"):
        assert line in out


def test_tran_directive_finds_the_last_one_and_is_case_insensitive():
    assert tran_directive(OSC) == ".tran 0 200u 0 100p startup"
    assert tran_directive("* t\nR1 a 0 1\n.TRAN 0 1m 0 1n\n.end\n") == \
        ".TRAN 0 1m 0 1n"
    assert tran_directive("* t\nR1 a 0 1\n.end\n") is None
    # Several: the one a reader scanning top to bottom would take as effective.
    assert tran_directive(".tran 0 1m\n.tran 0 2m 0 1n\n") == ".tran 0 2m 0 1n"
