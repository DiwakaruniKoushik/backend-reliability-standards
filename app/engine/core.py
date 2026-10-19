# app/engine/core.py
"""
Family-blind, norm-agnostic assembler.

core takes what a family plugin produced (a FamilyResult: named factors +
opaque detail + flags) and the generic context (resolved temperatures, their
methods, the three norm labels), and produces the final Breakdown:

    lambda_op = lambda_ref * product(factors.values())

It knows NO factor by name and NO family's physics -- it multiplies whatever
factors dict it is handed via math.prod, so an IC's {pi_T, pi_U} and a future
capacitor's factor set assemble through the exact same code path. This is the
single choke point where lambda is formed and the audit record is built.

THE ONE EXCEPTION: A USER-FIXED lambda_op (feature batch 13-17, F16 D16-2)
    A user may fix the final lambda_op. It then wins over lambda_ref *
    prod(factors), and the invariant above no longer holds for that breakdown.
    override_lambda_op() below is the only place that happens, so the exception
    is as easy to find as the rule. Fixed FACTORS need no exception: the family
    places their values in `factors` and assemble multiplies them as usual.

WHAT core IS NOT
    core is not the pipeline. It does not decide which base/operating/modes
    norm runs -- that wiring lives in the operating stage (and, when base norms
    become real, generalises there). core is called once, at the end, by the
    operating stage, with everything already resolved.
"""

from __future__ import annotations

import math
from typing import Optional

from app.engine.types import (
    Breakdown,
    FamilyResult,
    ThetaOpMethod,
    ThetaRefMethod,
)


def assemble(
    *,
    lambda_ref: float,
    family_result: FamilyResult,
    theta_op: float,
    theta_op_method: ThetaOpMethod,
    theta_ref: float,
    theta_ref_method: ThetaRefMethod,
    base_norm: str,
    operating_norm: str,
    modes_norm: str,
    extra_flags: Optional[list[str]] = None,
    extra_warnings: Optional[list[str]] = None,
) -> Breakdown:
    """
    Form lambda_op and pack the Breakdown.

    Keyword-only: there are enough context fields that positional calls would
    be error-prone, and every caller is the operating stage which knows the
    names.

    extra_flags: notes the STAGE contributes (e.g. "theta_ref computed per
    Eq 31"), merged after the family's own flags. The family's flags come first because they are closer to the
    physics.

    extra_warnings: per-component findings the STAGE contributes (e.g. "custom
    theta_ref used"), merged after the family's own warnings in the same way.

    An empty factors dict yields product == 1 (lambda_op == lambda_ref): no
    factors means no derating, which is the correct degenerate case rather than
    an error.
    """
    product = math.prod(family_result.factors.values())
    lambda_op = lambda_ref * product

    flags = list(family_result.flags)
    if extra_flags:
        flags.extend(extra_flags)
    warnings = list(family_result.warnings)
    if extra_warnings:
        warnings.extend(extra_warnings)

    return Breakdown(
        lambda_op=lambda_op,
        lambda_ref=lambda_ref,
        factors=dict(family_result.factors),
        theta_op=theta_op,
        theta_op_method=theta_op_method,
        theta_ref=theta_ref,
        theta_ref_method=theta_ref_method,
        base_norm=base_norm,
        operating_norm=operating_norm,
        modes_norm=modes_norm,
        detail=dict(family_result.detail),
        flags=flags,
        warnings=warnings,
    )


def override_lambda_op(breakdown: Breakdown, value: float) -> float:
    """Replace breakdown.lambda_op with a user-fixed value, in place.

    Returns the lambda_op the formula gave (lambda_ref * prod(factors), with
    any fixed lambda_ref or factors), which the caller records as the
    override's "calc" value. Everything else in the breakdown is left as the
    formula produced it, so the audit still shows how "calc" was obtained.
    """
    computed = breakdown.lambda_op
    breakdown.lambda_op = value
    return computed
