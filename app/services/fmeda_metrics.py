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

from app.services.fmeda_math import dpf_detected as row_dpf_detected


def _metrics_for_effect(rows: list[dict[str, Any]], effect_id: str,
                        title: str, lifetime_hours: float) -> dict[str, Any]:
    mine = [r for r in rows if r.get("systemEffectId") == effect_id]

    safety_related = 0.0
    non_safety_related = 0.0
    # The share of the base rate the RESIDUAL measure catches -- the detected
    # dual-point contribution PMHF needs. Summed through the SAME helper that
    # _apply_rates stores on each row as dpfDetected (fmeda_math.dpf_detected),
    # so this total and Sigma(row.dpfDetected) cannot drift apart -- they are
    # the same arithmetic run over the same rows. FMEDA computes this in the
    # browser (FMEDAMetricsTab.tsx:120); doing it here keeps one number from
    # disagreeing with itself across two views.
    dpf_det_total = 0.0
    for r in mine:
        distributed = float(r.get("failureRateFm") or 0.0)
        if r.get("residualSafetyViolation") or r.get("latentSafetyViolation"):
            safety_related += distributed
        else:
            non_safety_related += distributed
        # An `incomplete` placeholder row stands in for a component nobody has
        # analysed, so it must NEVER read as detected/covered. Its distributed
        # rate is 0, so it already adds nothing to the safety/residual sums (it
        # flows through them "like any row"); the detected share is guarded
        # explicitly so the invariant survives even a future non-zero rate on
        # such a row.
        if not r.get("incomplete"):
            dpf_det_total += row_dpf_detected(
                distributed,
                bool(r.get("residualSafetyViolation")),
                r.get("residualCoverage"),
            )

    total = safety_related + non_safety_related
    # Floored at 0: a failure rate can never be negative, so a negative sum
    # here is corrupted input, not a real reading. Left unfloored it pushes
    # the SPFM/LFM ratio above 1 -- caught by the clamp below -- but it also
    # feeds PMHF's formula directly, which has NO clamp of its own, so it
    # would pull PMHF below what the valid rows justify instead of leaving
    # the corrupted row inert.
    residual = max(0.0, sum(float(r.get("residualFailureRate") or 0.0) for r in mine))
    latent = max(0.0, sum(float(r.get("latentFailureRate") or 0.0) for r in mine))

    spfm = 1 - (residual / total) if total > 0 else 0
    denominator = total - residual
    lfm = 1 - (latent / denominator) if denominator > 0 else 0

    # Clamped: a sheet mid-edit can briefly produce a residual rate above the
    # total, and a negative metric on screen reads as a bug rather than a
    # transient.
    spfm = max(0, min(1, spfm))
    lfm = max(0, min(1, lfm))

    pmhf = residual + (dpf_det_total * latent * lifetime_hours * 1e-9)

    return {
        "systemEffectId": effect_id,
        "systemEffectTitle": title,
        "totalFailureRate": round(total, 6),
        "totalSafetyRelatedFailureRate": round(safety_related, 6),
        "totalNonSafetyRelatedFailureRate": round(non_safety_related, 6),
        "totalResidualFailureRate": round(residual, 6),
        "totalLatentFailureRate": round(latent, 6),
        "totalDpfDet": round(dpf_det_total, 6),
        "spfm": round(spfm, 4),
        "lfm": round(lfm, 4),
        "pmhf": round(pmhf, 9),
        "hasData": len(mine) > 0,
    }


def compute_metrics(rows: list[dict[str, Any]], effects: list[dict[str, Any]],
                    lifetime_hours: float = 10000.0) -> dict[str, Any]:
    """One metric block per system effect, plus the lifetime they used.

    A row's systemEffectId can outlive the effect it named -- the effect was
    deleted after the sheet was generated. Such a row is excluded from every
    effect's totals (reassigning it to some other effect would misattribute
    a failure rate that was never really that effect's) and instead counted
    under `orphanedRows`, so a shrinking rollup can be told apart from a
    design that actually got safer.

    `incompleteRows` mirrors `orphanedRows`: it surfaces the placeholder rows
    for components that are in the sheet but not yet analysed (fmeda_sheet_service
    emits one per effect, marked `incomplete`). They carry zero rate, so they do
    not move any metric, but the UI needs the count -- and which components -- to
    show the analysis gap honestly. An incomplete row is never counted as
    detected/covered (see _metrics_for_effect).

    External-source rows (feature batch 13-17, F15 D15-1) are taken out
    FIRST, before any total: a bench supply or the vehicle battery is outside
    the item, so its faults are robustness evidence, not hardware metrics.
    They are never coverage, never a gap (not incomplete, not orphaned), and
    are only counted under `externalRows` so the UI can say they were left
    out on purpose.
    """
    external = [r for r in rows if r.get("external")]
    rows = [r for r in rows if not r.get("external")]
    known_ids = {str(e.get("id", "")) for e in effects}
    orphaned = [r for r in rows if r.get("systemEffectId") not in known_ids]
    incomplete = [r for r in rows if r.get("incomplete")]

    return {
        "lifetimeHours": lifetime_hours,
        "systemEffectMetrics": [
            _metrics_for_effect(rows, str(e.get("id", "")),
                                str(e.get("title", "")), lifetime_hours)
            for e in effects
        ],
        "orphanedRows": {
            "count": len(orphaned),
            "failureRate": round(
                sum(float(r.get("failureRateFm") or 0.0) for r in orphaned), 6),
        },
        "incompleteRows": {
            "count": len(incomplete),
            "componentIds": sorted({
                str(r.get("componentId")) for r in incomplete
                if r.get("componentId")}),
        },
        "externalRows": {
            "count": len(external),
            "componentIds": sorted({
                str(r.get("componentId")) for r in external
                if r.get("componentId")}),
        },
    }
