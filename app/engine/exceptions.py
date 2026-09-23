# app/engine/exceptions.py
"""
Domain exceptions for the failure-rate engine.

These are raised by the engine/service layers, NOT by the pure math or the
taxonomy lookup (which returns None rather than raising -- the "unresolved
triple is a hard error" policy is applied here, one layer up from the lookup).

The API layer maps each of these to an HTTP response; the mapping lives in the
router, not here, so these stay framework-free.
"""

from __future__ import annotations

from typing import Optional


class FailureRateError(Exception):
    """Base for all failure-rate domain errors."""


class TaxonomyMiss(FailureRateError):
    """
    A (component_class, technology, subtype) triple did not resolve to any
    known taxonomy row. This is a hard error by policy -- we never guess a
    row. Carries the offending triple for a useful message.
    """

    def __init__(self, component_class: str, technology: str, subtype: str):
        self.component_class = component_class
        self.technology = technology
        self.subtype = subtype
        super().__init__(
            f"No IEC 61709 taxonomy row for "
            f"(class={component_class!r}, technology={technology!r}, "
            f"subtype={subtype!r}). The typed triple must match a known row; "
            f"triples are never inferred."
        )


class ReferenceConditionMismatch(FailureRateError):
    """
    The lambda_ref supplied by the Base stage is defined at a reference
    temperature that does not match the Operating norm's reference temperature
    for this type, and no renormalization path is available.

    In Phase 1 (Custom base -> IEC61709 operating) this is latent: the user's
    lambda_ref is TAKEN to be at the type's Table 5-9 theta_ref, so the
    handshake is satisfied by construction. This exception exists so the seam
    is real -- when SN29500/MIL-HDBK bases arrive with their own reference
    conditions, the renormalization boundary raises this if it cannot
    reconcile them rather than silently double-shifting temperature.
    """

    def __init__(self, message: str):
        super().__init__(message)


class UnsupportedNorm(FailureRateError):
    """
    A norm was selected on one of the three axes (base / operating / modes)
    that is recognised as a valid future option but is not implemented in this
    build. Distinct from an unknown/garbage norm value (a plain validation
    error): this says "yes, that's a real norm, we just haven't wired it yet."
    """

    def __init__(self, axis: str, norm: str, supported: Optional[list[str]] = None):
        self.axis = axis
        self.norm = norm
        tail = f" Supported on this axis: {', '.join(supported)}." if supported else ""
        super().__init__(
            f"Norm {norm!r} on the {axis!r} axis is not supported in this build.{tail}"
        )


class MissingRequiredInput(FailureRateError):
    """
    A family plugin needs an input to compute a factor, and it was not
    supplied. Generic across families: an IC on a CMOS row needs U_op, an IC
    on an analog row needs U_op/U_rat, a resistor needs current, etc. This is
    the post-resolution validation the request schema cannot do, because which
    input is REQUIRED depends on the resolved taxonomy row -- so it is raised
    by the plugin, at the point the requirement becomes known.
    """

    def __init__(self, field_name: str, reason: str):
        self.field_name = field_name
        self.reason = reason
        super().__init__(f"Missing required input {field_name!r}: {reason}")
        
        

class StressFactorDomainError(FailureRateError, ValueError):
    """
    A stress-factor input is outside the domain where its equation or table
    defines a value, so no number can be returned honestly.

    THIS IS NOT "outside the tabulated range". Per the compute-and-flag policy,
    inputs beyond a table's last column are still COMPUTED from the closed form
    and FLAGGED by the plugin -- Table 21 capping pi_U at 1 below a ratio of 0.6
    is the standard capping its own table, not the formula. This exception is for
    the strictly narrower case where there is no value at all: an exponent past
    float64 range, a switching rate below the standard's 0.01 floor, a lamp
    voltage ratio outside its type's defined span or inside a "-" gap.

    WHY IT ALSO SUBCLASSES ValueError. The pure-math layer raised bare
    ValueError before this existed, and bare ValueError matches nothing in the
    router's exception tuple -- so every one of those raises reached the client
    as an unhandled 500. Subclassing ValueError keeps all existing callers and
    tests working unchanged while making the error catchable as a domain error,
    so the router can map it to 422 alongside MissingRequiredInput.

    Deliberately NOT achieved by widening the router to catch bare ValueError:
    that would also swallow ValueErrors from genuine defects (a bad float(), a
    malformed unpack) and report them as clean 422s, hiding real bugs.

    Carries the factor name so the audit trail can say WHICH factor rejected the
    input, not merely that something did.
    """

    def __init__(self, factor: str, reason: str):
        self.factor = factor
        self.reason = reason
        super().__init__(f"{factor}: {reason}")