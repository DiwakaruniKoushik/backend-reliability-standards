# tests/test_fmeda_row_defaults.py
"""FmedaRow's assessment-state defaults, checked against the arithmetic they
drive rather than eyeballed on the field declaration alone.

row_failure_rates() gates entirely on residual_safety_violation: a row where
it is False reports (0.0, 0.0) regardless of every other field. That makes
the default a safety-relevant choice, not a cosmetic one -- it decides what
an unassessed sheet claims, for every row nobody has evaluated yet. This is
the test that would have caught it being wired up the wrong way round.
"""
from __future__ import annotations

import pytest

from app.models.fmeda_sheet import FmedaRow
from app.services.fmeda_math import row_failure_rates


def _bare_row() -> FmedaRow:
    """A row with nothing but its required, non-defaultable fields set -- the
    shape a row has the instant it is generated, before any assessment."""
    return FmedaRow(
        id="r1",
        rowNumber=1,
        componentId="c1",
        componentName="R1",
        componentFailureRate=1e-9,
        failureMode="open",
        failureModeDistribution=0.5,
        failureRateFm=100.0,
        systemEffectId="se1",
    )


def test_an_unassessed_row_does_not_report_zero():
    """The safe default is the pessimistic one. Defaulting to False would let
    an ungenerated or unassessed sheet report a perfect SPFM -- every row
    would silently read as "cannot violate the safety goal" until a human (or
    the AI, with a rationale) actually says so. Mirrors slikworks-fmeda-
    backend's FormSheetRow, which defaults the same field True: "needs
    evaluation"."""
    row = _bare_row()
    assert row.residual_safety_violation is True

    residual, latent = row_failure_rates(
        row.failure_rate_fm,
        row.residual_safety_violation,
        row.residual_coverage,
        row.latent_safety_violation,
        row.latent_coverage,
    )
    assert (residual, latent) != (0.0, 0.0)
    assert residual == pytest.approx(row.failure_rate_fm)
