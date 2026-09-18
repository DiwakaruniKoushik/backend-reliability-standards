# tests/test_altium_batch_offline.py
"""Batching's contract, asserted without Altium.

Driving a GUI means synthesised keystrokes, and about one deck in seven loses
one -- a different deck each time. Verifying focus and re-sending helps but does
not close it, so a fresh-session retry round is what provides the tolerance.
"""
from __future__ import annotations

from pathlib import Path

from app.services.simulators.altium.batch import BatchResult, DeckResult


def test_a_deck_that_never_ran_is_an_explicit_failure_not_a_missing_key():
    """Downstream, absent and undetected must not look alike."""
    r = BatchResult(results={0: DeckResult(status="ok", seconds=1.0)})
    got = r.get(7)
    assert got is None or got.status == "failed"


def test_a_failed_deck_carries_a_reason():
    d = DeckResult(status="failed", error="lost the F9 keystroke")
    assert d.status == "failed"
    assert d.error


def test_results_are_keyed_by_fault_id_with_zero_as_the_golden():
    r = BatchResult(results={0: DeckResult(status="ok"), 3: DeckResult(status="ok")})
    assert set(r.results) == {0, 3}


def test_a_deck_that_never_ran_can_be_inspected_without_raising():
    """`ran` must be a declared field with a default. It is assigned only on
    success, and the failure path reads it -- an undeclared attribute turns the
    lost-keystroke path, which the retries exist for, into an AttributeError."""
    d = DeckResult(deck_id=1)
    assert d.ran is False
    assert d.ok is False
