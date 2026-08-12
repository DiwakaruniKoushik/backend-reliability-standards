# tests/test_fmeda_metrics.py
"""SPFM, LFM and PMHF, per system effect.

Copied from slikworks-fmeda-backend, including its denominator choice: SPFM
divides by TOTAL failure rate (safety-related plus non-safety-related), not by
the safety-related rate alone as ISO 26262-5 defines it. That is intentional in
the source module and is preserved deliberately -- two modules in one product
must not report different SPFM for the same sheet.
"""
from __future__ import annotations

import pytest

from app.services.fmeda_metrics import compute_metrics

EFFECTS = [{"id": "se1", "title": "Loss of output"}]


def row(**kw):
    base = {
        "systemEffectId": "se1", "componentFailureRate": 100.0,
        "failureModeDistribution": 100.0, "failureRateFm": 100.0,
        "residualSafetyViolation": False, "latentSafetyViolation": False,
        "residualFailureRate": 0.0, "latentFailureRate": 0.0,
    }
    base.update(kw)
    return base


def test_a_row_with_no_violation_is_non_safety_related():
    m = compute_metrics([row()], EFFECTS, 10000)["systemEffectMetrics"][0]
    assert m["totalNonSafetyRelatedFailureRate"] == pytest.approx(100.0)
    assert m["totalSafetyRelatedFailureRate"] == 0.0
    assert m["totalFailureRate"] == pytest.approx(100.0)


def test_either_violation_makes_the_row_safety_related():
    m = compute_metrics([row(latentSafetyViolation=True)], EFFECTS,
                        10000)["systemEffectMetrics"][0]
    assert m["totalSafetyRelatedFailureRate"] == pytest.approx(100.0)


def test_spfm_divides_by_total_failure_rate():
    """Deliberately the FMEDA module's denominator, not the standard's."""
    rows = [row(residualSafetyViolation=True, residualFailureRate=10.0)]
    m = compute_metrics(rows, EFFECTS, 10000)["systemEffectMetrics"][0]
    assert m["spfm"] == pytest.approx(0.9)          # 1 - 10/100


def test_lfm_excludes_the_residual_rate_from_its_denominator():
    rows = [row(residualSafetyViolation=True, latentSafetyViolation=True,
                residualFailureRate=10.0, latentFailureRate=18.0)]
    m = compute_metrics(rows, EFFECTS, 10000)["systemEffectMetrics"][0]
    assert m["lfm"] == pytest.approx(1 - 18.0 / 90.0)


def test_metrics_are_clamped_to_the_unit_interval():
    rows = [row(residualSafetyViolation=True, residualFailureRate=500.0)]
    m = compute_metrics(rows, EFFECTS, 10000)["systemEffectMetrics"][0]
    assert m["spfm"] == 0


def test_dpf_detected_is_the_share_the_residual_measure_catches():
    """lambda x alpha x cov_r, and zero without a residual violation.

    Matches FMEDAMetricsTab.tsx:120 exactly -- computed here rather than in the
    browser so one number cannot disagree with itself across two views.
    """
    rows = [row(residualSafetyViolation=True, residualCoverage="Medium",
                residualFailureRate=10.0)]
    m = compute_metrics(rows, EFFECTS, 10000)["systemEffectMetrics"][0]
    assert m["totalDpfDet"] == pytest.approx(90.0)      # 100 x 0.9

    none = compute_metrics([row(residualCoverage="High")], EFFECTS,
                           10000)["systemEffectMetrics"][0]
    assert none["totalDpfDet"] == 0.0                   # no violation -> 0


def test_pmhf_uses_dpf_detected_and_the_lifetime():
    rows = [row(residualSafetyViolation=True, residualCoverage="Medium",
                latentSafetyViolation=True,
                residualFailureRate=10.0, latentFailureRate=20.0)]
    m = compute_metrics(rows, EFFECTS, 10000)["systemEffectMetrics"][0]
    # residual + (dpfDet x latent x lifetime x 1e-9), dpfDet = 100 x 0.9
    assert m["pmhf"] == pytest.approx(10.0 + 90.0 * 20.0 * 10000 * 1e-9)


def test_an_effect_with_no_rows_reports_no_data_rather_than_a_perfect_score():
    """Zero rows must not read as 100% coverage."""
    m = compute_metrics([], EFFECTS, 10000)["systemEffectMetrics"][0]
    assert m["hasData"] is False
    assert m["spfm"] == 0
