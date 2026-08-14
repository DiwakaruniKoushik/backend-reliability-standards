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


def test_total_dpf_det_equals_the_sum_of_the_rows_own_dpf_detected():
    """The anti-drift guarantee: totalDpfDet is Sigma(row.dpfDetected), summed
    through the very fmeda_math.dpf_detected helper _apply_rates stores on each
    row -- so the metric and the per-row column cannot disagree. Two violating
    rows at different coverage bands plus one non-violating row (which must
    contribute nothing); a single row could not tell a sum from a coincidence.
    """
    from app.services.fmeda_math import dpf_detected as row_dpf

    rows = [
        row(residualSafetyViolation=True, residualCoverage="Medium",
            failureRateFm=100.0),                       # 100 x 0.9 = 90
        row(residualSafetyViolation=True, residualCoverage="Low",
            failureRateFm=40.0),                        # 40 x 0.6 = 24
        row(residualSafetyViolation=False, residualCoverage="High",
            failureRateFm=50.0),                        # no violation -> 0
    ]
    per_row_sum = sum(
        row_dpf(r["failureRateFm"], r["residualSafetyViolation"],
                r["residualCoverage"])
        for r in rows)
    m = compute_metrics(rows, EFFECTS, 10000)["systemEffectMetrics"][0]
    assert per_row_sum == pytest.approx(114.0)          # 90 + 24 + 0
    assert m["totalDpfDet"] == pytest.approx(per_row_sum)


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


# ---- pinning the two deliberate ISO deviations against a "fix" back to the
# standard -- a single-row fixture cannot tell these conventions apart from
# the ISO-correct ones, so these use two rows where they diverge ----

def test_spfm_uses_the_total_denominator_not_the_safety_related_one():
    """DELIBERATE copy of slikworks-fmeda-backend's convention (see the
    module docstring): SPFM divides by safety-related PLUS non-safety-
    related failure rate, not by the safety-related rate alone as ISO
    26262-5 defines it. A single safety-related row cannot distinguish the
    two conventions (the denominators are equal); two rows -- one safety-
    related, one not -- make them diverge: switching the denominator to
    safety_related alone would compute 0.9 here, not 0.95. If this ever
    starts asserting 0.9, the denominator was "fixed" toward ISO and must be
    reverted.
    """
    rows = [
        row(residualSafetyViolation=True, residualCoverage="Medium",
            residualFailureRate=10.0),
        row(),  # non-safety-related: counts toward the TOTAL denominator only
    ]
    m = compute_metrics(rows, EFFECTS, 10000)["systemEffectMetrics"][0]
    assert m["spfm"] == pytest.approx(0.95)   # 1 - 10/200, NOT 1 - 10/100


def test_pmhf_uses_the_aggregate_form_not_a_per_row_sum():
    """PMHF must use (Sigma dpfDet) x (Sigma latent) across every row in the
    effect, not Sigma(dpfDet_i x latent_i) computed row-by-row. A single row
    cannot distinguish the two forms (there is nothing to sum across); two
    rows make them diverge.
    """
    rows = [
        row(residualSafetyViolation=True, residualCoverage="Medium",
            residualFailureRate=10.0, latentSafetyViolation=True,
            latentFailureRate=20.0),
        row(residualSafetyViolation=True, residualCoverage="Low",
            residualFailureRate=5.0, latentSafetyViolation=True,
            latentFailureRate=5.0),
    ]
    m = compute_metrics(rows, EFFECTS, 10000)["systemEffectMetrics"][0]
    # dpfDet: 100x0.9=90 and 100x0.6=60 -> Sigma dpfDet=150; Sigma latent=25
    # aggregate (correct):  15 + (150 x 25 x 10000 x 1e-9)        = 15.0375
    # per-row (wrong):      15 + (90x20 + 60x5) x 10000 x 1e-9    = 15.021
    assert m["pmhf"] == pytest.approx(15.0375)


# ---- a row whose system effect was deleted after the sheet was generated ----

def test_a_row_pointing_at_a_deleted_effect_is_reported_not_dropped():
    """A row's systemEffectId can outlive the effect it named. It must not
    vanish silently from every total -- a sheet-wide rollup shrinking for
    that reason is indistinguishable from the design having actually gotten
    safer unless the orphan is surfaced somewhere.
    """
    rows = [row(systemEffectId="se-deleted", failureRateFm=42.0)]
    m = compute_metrics(rows, EFFECTS, 10000)
    assert m["orphanedRows"]["count"] == 1
    assert m["orphanedRows"]["failureRate"] == pytest.approx(42.0)
    # and it must not have been folded into the one real effect either
    assert m["systemEffectMetrics"][0]["hasData"] is False


# ---- a negative residual/latent rate is corrupted input (a rate can never
# be negative); PMHF has no clamp of its own, so it is the one that would
# silently read as "better than any real row justifies" without a floor ----

def test_a_negative_residual_rate_cannot_pull_pmhf_below_what_the_valid_rows_justify():
    rows = [row(residualSafetyViolation=True, residualFailureRate=-50.0)]
    m = compute_metrics(rows, EFFECTS, 10000)["systemEffectMetrics"][0]
    assert m["pmhf"] == 0          # floored to 0, not -50


def test_a_negative_latent_rate_cannot_pull_pmhf_below_what_the_valid_rows_justify():
    rows = [row(residualSafetyViolation=True, residualCoverage="Medium",
                residualFailureRate=10.0, latentFailureRate=-30.0)]
    m = compute_metrics(rows, EFFECTS, 10000)["systemEffectMetrics"][0]
    assert m["pmhf"] == pytest.approx(10.0)   # latent floored to 0, not -30


# ---- incomplete placeholder rows: a component in the sheet but not yet
# analysed. Surfaced under incompleteRows (mirroring orphanedRows) so the UI can
# show the gap, they carry zero rate so they move no total, and -- the safety
# invariant -- they are NEVER counted as detected/covered. ----

def test_incomplete_rows_are_surfaced_and_do_not_move_the_metrics():
    """A doc with an uncomputed component: its placeholder row is counted under
    incompleteRows (count > 0, and it names the component), while the real,
    assessed row alone drives every total -- the metrics stay honest."""
    rows = [
        row(residualSafetyViolation=True, residualCoverage="Medium",
            failureRateFm=100.0, residualFailureRate=10.0),   # real, assessed
        row(componentId="c9", incomplete=True, failureRateFm=0.0,
            failureModeDistribution=0.0, componentFailureRate=0.0,
            residualSafetyViolation=True, residualCoverage="None"),
    ]
    m = compute_metrics(rows, EFFECTS, 10000)
    assert m["incompleteRows"]["count"] == 1
    assert m["incompleteRows"]["componentIds"] == ["c9"]

    eff = m["systemEffectMetrics"][0]
    assert eff["totalFailureRate"] == pytest.approx(100.0)      # placeholder adds 0
    assert eff["totalResidualFailureRate"] == pytest.approx(10.0)
    assert eff["spfm"] == pytest.approx(0.9)                    # 1 - 10/100


def test_an_incomplete_row_is_never_counted_as_detected_even_with_a_rate():
    """The safety guard, made explicit: even given a (hypothetical, bad-data)
    non-zero rate AND a coverage word, an incomplete row's detected share is
    excluded from totalDpfDet -- the quantity that feeds PMHF -- so a not-yet-
    analysed component can never make the numbers read safer than they are."""
    real = row(residualSafetyViolation=True, residualCoverage="Medium",
               failureRateFm=100.0)                    # 100 x 0.9 = 90 detected
    bad_incomplete = row(componentId="c9", incomplete=True,
                         residualSafetyViolation=True, residualCoverage="High",
                         failureRateFm=100.0)          # would add 99 if counted
    m = compute_metrics([real, bad_incomplete], EFFECTS, 10000)
    eff = m["systemEffectMetrics"][0]
    assert eff["totalDpfDet"] == pytest.approx(90.0)   # only the real row's 90
    assert m["incompleteRows"]["count"] == 1


def test_no_incomplete_rows_reports_an_empty_gap():
    """The channel stays quiet when every row is real: count 0, no component
    ids -- so a real gap is not lost in noise."""
    m = compute_metrics([row(residualSafetyViolation=True,
                             residualFailureRate=10.0)], EFFECTS, 10000)
    assert m["incompleteRows"]["count"] == 0
    assert m["incompleteRows"]["componentIds"] == []
