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
    dpf_detected,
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


# ---- dpf_detected: the DETECTED dual-point share of a row's base rate --------
#
# base x cov_residual for a violating row, zero otherwise. It is the part the
# residual diagnostic CATCHES -- base x (1 - cov) is the residual rate that
# ESCAPES it (row_failure_rates) -- and the per-row quantity fmeda_metrics sums
# into totalDpfDet, so it must match row_failure_rates and the metrics exactly.

def test_dpf_detected_is_base_times_residual_coverage():
    """The worked example the plan pins: base (lambda x alpha) 4.0 at High
    residual coverage with a residual violation -> 4.0 x 0.99 = 3.96 FIT
    detected by the residual measure."""
    assert dpf_detected(4.0, True, "High") == pytest.approx(3.96)   # 4.0 x 0.99
    assert dpf_detected(4.0, True, "Medium") == pytest.approx(3.6)  # 4.0 x 0.90
    assert dpf_detected(100.0, True, "Low") == pytest.approx(60.0)  # 100 x 0.60


def test_dpf_detected_is_zero_without_a_residual_violation():
    """No violation means there is nothing for a residual measure to catch:
    zero, not base x cov, however high the coverage word claims to be. Mirrors
    row_failure_rates, which returns (0, 0) on the same condition."""
    assert dpf_detected(4.0, False, "High") == 0.0


def test_dpf_detected_treats_unknown_or_missing_coverage_as_none():
    """Conservative, exactly like row_failure_rates: an unrecognised word, a
    coverage that was never set (None), or the explicit "None" band all catch
    nothing rather than being read as better diagnostics than stated."""
    assert dpf_detected(4.0, True, "Excellent") == 0.0   # unknown word -> 0
    assert dpf_detected(4.0, True, None) == 0.0          # never set -> 0
    assert dpf_detected(4.0, True, "None") == 0.0        # explicit None band


def test_dpf_detected_and_the_residual_rate_partition_the_base_rate():
    """The property that ties the two together: for a violating row, what the
    diagnostic catches (dpf_detected = base x cov) plus what escapes it
    (residual = base x (1 - cov)) must sum back to the full base rate. Getting
    the sign wrong -- base x (1 - cov) here -- would double-count or drop the
    diagnostic's share and quietly desync the metrics from the row."""
    base = 4.0
    detected = dpf_detected(base, True, "High")
    residual, _ = row_failure_rates(base, True, "High", False, "None")
    assert detected == pytest.approx(3.96)               # 4.0 x 0.99
    assert residual == pytest.approx(0.04)               # 4.0 x (1 - 0.99)
    assert detected + residual == pytest.approx(base)    # 3.96 + 0.04 == 4.0
