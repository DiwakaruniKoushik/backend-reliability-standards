# tests/test_fmeda_math.py
"""The residual and latent failure-rate arithmetic.

Copied verbatim from slikworks-fmeda-backend so the two modules cannot report
different numbers for the same input. The values below are the FMEDA coverage
maps; changing them here changes every SPFM in the product.
"""
from __future__ import annotations

import pytest

from app.services.fmeda_math import (
    COVERAGE_LATENT,
    COVERAGE_RESIDUAL,
    row_failure_rates,
)


def test_the_coverage_maps_match_fmeda_exactly():
    """These four numbers each are the whole diagnostic story. If they drift
    from the FMEDA module, one document reports 0.9 where the other reports
    0.99 for the same word."""
    assert COVERAGE_RESIDUAL == {"None": 0, "Low": 0.6, "Medium": 0.9, "High": 0.99}
    assert COVERAGE_LATENT == {"None": 0, "Low": 0.6, "Medium": 0.8, "High": 0.9}


def test_no_residual_violation_means_both_rates_are_zero():
    """A mode that cannot violate the safety goal contributes nothing, and
    latent cascades from residual -- there is no latent without a residual."""
    assert row_failure_rates(100.0, False, "High", True, "High") == (0.0, 0.0)


def test_residual_only():
    residual, latent = row_failure_rates(100.0, True, "Medium", False, "None")
    assert residual == pytest.approx(10.0)          # 100 x (1 - 0.9)
    assert latent == 0.0


def test_residual_and_latent():
    residual, latent = row_failure_rates(100.0, True, "Medium", True, "Low")
    assert residual == pytest.approx(10.0)          # 100 x (1 - 0.9)
    assert latent == pytest.approx(36.0)            # 100 x 0.9 x (1 - 0.6)


def test_an_unknown_coverage_word_is_treated_as_no_coverage():
    """Conservative on purpose: an unrecognised value must never be read as
    better diagnostics than None."""
    residual, _ = row_failure_rates(100.0, True, "Excellent", False, "None")
    assert residual == pytest.approx(100.0)


def test_none_residual_coverage_falls_back_to_no_coverage():
    """residual_coverage is typed str | None. The `or "None"` fallback must
    handle the literal Python None -- a row whose coverage word was never
    set is None, not the string "None" -- and not just an unrecognised word."""
    residual, _ = row_failure_rates(100.0, True, None, False, "None")
    assert residual == pytest.approx(100.0)


def test_none_latent_coverage_falls_back_to_no_coverage():
    """Same fallback, exercised on the latent side. cov_r is real here (0.9)
    so a latent_coverage of None must still zero out cov_l -- not error, and
    not silently inherit the residual coverage."""
    _, latent = row_failure_rates(100.0, True, "Medium", True, None)
    assert latent == pytest.approx(90.0)             # 100 x 0.9 x (1 - 0)
