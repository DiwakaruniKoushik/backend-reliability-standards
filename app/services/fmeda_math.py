# app/services/fmeda_math.py
"""
The FMEDA failure-rate arithmetic, copied from slikworks-fmeda-backend.

WHY IT IS COPIED RATHER THAN REINVENTED
    Two modules in one product reporting different SPFM for the same inputs is
    worse than either being wrong on its own, because the disagreement is
    invisible until someone compares two documents. Every constant and formula
    here matches app/services/fmeda_metrics_service.py in that repository. If
    one changes, both must.

COVERAGE IS A WORD, NOT A NUMBER
    The user picks None/Low/Medium/High and the map turns it into a factor.
    That quantisation is deliberate in the source module and is preserved here.
"""

from __future__ import annotations

#: Diagnostic coverage of the RESIDUAL safety measure.
COVERAGE_RESIDUAL: dict[str, float] = {
    "None": 0, "Low": 0.6, "Medium": 0.9, "High": 0.99}

#: Diagnostic coverage of the LATENT safety measure. Deliberately lower at the
#: top end than the residual map -- detecting a dormant failure of a diagnostic
#: is harder than detecting the failure it was watching for.
COVERAGE_LATENT: dict[str, float] = {
    "None": 0, "Low": 0.6, "Medium": 0.8, "High": 0.9}


def row_failure_rates(
    base: float,
    residual_violation: bool,
    residual_coverage: str | None,
    latent_violation: bool,
    latent_coverage: str | None,
) -> tuple[float, float]:
    """(residual, latent) failure rates for one row.

    `base` is lambda x alpha. An unrecognised coverage word maps to zero, which
    is the conservative reading: never assume better diagnostics than stated.
    """
    if not residual_violation:
        # No residual violation means no safety-related contribution at all,
        # and latent cascades from residual -- there is nothing to be latent
        # about if the fault cannot violate the goal in the first place.
        return 0.0, 0.0

    cov_r = COVERAGE_RESIDUAL.get(residual_coverage or "None", 0)
    residual = base * (1 - cov_r)

    latent = 0.0
    if latent_violation:
        cov_l = COVERAGE_LATENT.get(latent_coverage or "None", 0)
        latent = base * cov_r * (1 - cov_l)

    return round(residual, 6), round(latent, 6)


def dpf_detected(
    base: float,
    residual_violation: bool,
    residual_coverage: str | None,
) -> float:
    """The residual measure's DETECTED share of one row's base rate.

    `base` is lambda x alpha. Returns base x cov_residual when the row carries
    a residual safety violation, else 0.0. An unrecognised or missing coverage
    word maps to zero -- the same conservative reading as row_failure_rates:
    never assume better diagnostics than stated.

    This is base x cov -- the part the diagnostic CATCHES -- NOT base x (1-cov),
    which is the residual rate that ESCAPES it and is what row_failure_rates
    returns. The two partition the base rate of a violating row. This is the
    per-row quantity fmeda_metrics sums into totalDpfDet and feeds to PMHF, so
    it lives here, computed once, rather than being open-coded in two places.
    """
    if not residual_violation:
        return 0.0
    cov_r = COVERAGE_RESIDUAL.get(residual_coverage or "None", 0)
    return round(base * cov_r, 6)
