"""
Standard-agnostic stress-factor FORMS (spec D8, D14).

A form is an equation shape with its constants passed IN. A standard's data
file names the form and supplies the constants; the engine never hard-codes a
standard's numbers here. SN 29500-4 and IEC 61709 share eqs. 4.4/4.5 == Eq 3/6
(spec 5C.2); these wrappers exist so the SN path can pass SN's own constants
(11605, 273, theta_U,ref) without touching the IEC 61709 functions in
stress_factors.py, which stay exactly as they are (spec D20).
"""

from __future__ import annotations

from typing import Mapping, Optional

from app.engine.exceptions import MissingRequiredInput, StressFactorDomainError
from app.engine.stress_factors import _arrhenius_numerator, _exp_or_raise


def arrhenius_2ea_steps(
    theta_2: float,
    theta_1: float,
    *,
    A: float,
    ea1: float,
    ea2: Optional[float],
    inv_k: float,
    theta_u_ref: float,
    kelvin_offset: float,
) -> dict:
    """Two-activation-energy Arrhenius ratio (SN 29500-4 eq. 4.5):

        z     = inv_k * (1/T_U,ref - 1/T_2)
        z_ref = inv_k * (1/T_U,ref - 1/T_1)
        pi_T  = [A e^(Ea1 z) + (1-A) e^(Ea2 z)] / [A e^(Ea1 z_ref) + (1-A) e^(Ea2 z_ref)]

    ea2 None drops the second term (single-energy); ea2 0 keeps it as (1-A).
    Returns the intermediates for the audit trail plus 'pi_T'.
    """
    t_2 = theta_2 + kelvin_offset
    t_1 = theta_1 + kelvin_offset
    t_u = theta_u_ref + kelvin_offset
    if t_2 <= 0 or t_1 <= 0:
        raise StressFactorDomainError(
            "pi_T",
            f"temperature at or below absolute zero (theta_2={theta_2}, "
            f"theta_1={theta_1} degC); no value is defined.",
        )
    z = inv_k * (1.0 / t_u - 1.0 / t_2)
    z_ref = inv_k * (1.0 / t_u - 1.0 / t_1)
    numerator = _arrhenius_numerator(z, A, ea1, ea2)
    denominator = _arrhenius_numerator(z_ref, A, ea1, ea2)
    return {
        "t_2_K": t_2,
        "t_1_K": t_1,
        "z": z,
        "z_ref": z_ref,
        "numerator": numerator,
        "denominator": denominator,
        "pi_T": numerator / denominator,
    }


def voltage_ratio(ratio: float, *, c2: float, c3: float, u_ref_ratio: float, label: str) -> float:
    """pi_U = exp(C3 * (ratio^C2 - u_ref_ratio^C2)) (SN 29500-4 eq. 4.4).
    No clamp here: floors are the caller's per-standard policy."""
    if ratio < 0:
        raise StressFactorDomainError("pi_U", f"negative voltage ratio {ratio}")
    return _exp_or_raise(
        c3 * (ratio ** c2 - u_ref_ratio ** c2),
        factor=f"pi_U ({label})",
        inputs=f"U/U_max={ratio}, C2={c2}, C3={c3}",
    )


def voltage_absolute(u: float, *, c1: float, c2: float, u_ref: float, label: str) -> float:
    """pi_U = exp(C1 * (U^C2 - U_ref^C2)), U in volts (SN 29500-2 eqs. 4.5/4.6,
    Table 6/7 CMOS B). No clamp here: floors are the caller's per-standard
    policy."""
    if u < 0:
        raise StressFactorDomainError("pi_U", f"negative voltage {u}")
    return _exp_or_raise(
        c1 * (u ** c2 - u_ref ** c2),
        factor=f"pi_U ({label})",
        inputs=f"U={u}, C1={c1}, C2={c2}, U_ref={u_ref}",
    )


def categorical(
    value: Optional[str], *, values: Mapping[str, float], input_name: str, label: str
) -> float:
    """A factor looked up by a categorical input (e.g. pi_Q by quality grade).
    Never defaulted: a missing value raises (spec D15)."""
    if value is None:
        raise MissingRequiredInput(
            input_name,
            f"{label} requires {input_name} (one of {sorted(values)}); it is never "
            f"defaulted, because the choice changes the failure rate.",
        )
    if value not in values:
        raise MissingRequiredInput(
            input_name, f"{value!r} is not a valid {input_name}; expected one of {sorted(values)}."
        )
    return float(values[value])
