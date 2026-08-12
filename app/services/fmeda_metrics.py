# app/services/fmeda_metrics.py
"""
SPFM, LFM and PMHF per system effect.

COPIED FROM slikworks-fmeda-backend, INCLUDING ITS DENOMINATOR
    SPFM here divides by the TOTAL failure rate -- safety-related plus
    non-safety-related -- rather than by the safety-related rate alone as
    ISO 26262-5 Annex C defines it. That is what the FMEDA module does and it
    is intentional. Two modules in one product reporting different SPFM for the
    same sheet would be worse than either convention on its own, because the
    disagreement is invisible until someone compares two documents.
"""

from __future__ import annotations

from typing import Any

from app.services.fmeda_math import COVERAGE_RESIDUAL


def _metrics_for_effect(rows: list[dict[str, Any]], effect_id: str,
                        title: str, lifetime_hours: float) -> dict[str, Any]:
    mine = [r for r in rows if r.get("systemEffectId") == effect_id]

    safety_related = 0.0
    non_safety_related = 0.0
    # The share of the base rate the RESIDUAL measure catches -- the detected
    # dual-point contribution PMHF needs. FMEDA computes this in the browser
    # (FMEDAMetricsTab.tsx:120); doing it here keeps one number from disagreeing
    # with itself across two views.
    dpf_detected = 0.0
    for r in mine:
        distributed = float(r.get("failureRateFm") or 0.0)
        if r.get("residualSafetyViolation") or r.get("latentSafetyViolation"):
            safety_related += distributed
        else:
            non_safety_related += distributed
        if r.get("residualSafetyViolation"):
            cov_r = COVERAGE_RESIDUAL.get(r.get("residualCoverage") or "None", 0)
            dpf_detected += distributed * cov_r

    total = safety_related + non_safety_related
    residual = sum(float(r.get("residualFailureRate") or 0.0) for r in mine)
    latent = sum(float(r.get("latentFailureRate") or 0.0) for r in mine)

    spfm = 1 - (residual / total) if total > 0 else 0
    denominator = total - residual
    lfm = 1 - (latent / denominator) if denominator > 0 else 0

    # Clamped: a sheet mid-edit can briefly produce a residual rate above the
    # total, and a negative metric on screen reads as a bug rather than a
    # transient.
    spfm = max(0, min(1, spfm))
    lfm = max(0, min(1, lfm))

    pmhf = residual + (dpf_detected * latent * lifetime_hours * 1e-9)

    return {
        "systemEffectId": effect_id,
        "systemEffectTitle": title,
        "totalFailureRate": round(total, 6),
        "totalSafetyRelatedFailureRate": round(safety_related, 6),
        "totalNonSafetyRelatedFailureRate": round(non_safety_related, 6),
        "totalResidualFailureRate": round(residual, 6),
        "totalLatentFailureRate": round(latent, 6),
        "totalDpfDet": round(dpf_detected, 6),
        "spfm": round(spfm, 4),
        "lfm": round(lfm, 4),
        "pmhf": round(pmhf, 9),
        "hasData": len(mine) > 0,
    }


def compute_metrics(rows: list[dict[str, Any]], effects: list[dict[str, Any]],
                    lifetime_hours: float = 10000.0) -> dict[str, Any]:
    """One metric block per system effect, plus the lifetime they used."""
    return {
        "lifetimeHours": lifetime_hours,
        "systemEffectMetrics": [
            _metrics_for_effect(rows, str(e.get("id", "")),
                                str(e.get("title", "")), lifetime_hours)
            for e in effects
        ],
    }
