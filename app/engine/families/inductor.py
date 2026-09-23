# app/engine/inductor.py
"""
Inductor / transformer / coil family plugin for IEC 61709:2017 -- Tables 44-46.
The SIXTH family; mirrors resistor.py (the other pi_T-only family).

pi_T ONLY (Eq 29): lambda = lambda_ref * pi_T. No pi_U, no pi_I -- like
resistors, the power/voltage dependence is folded into the winding TEMPERATURE
(self-heating delta_T), not a separate stress factor.

ONE CONSTANT SET (Table 45), for ALL inductor/transformer/coil types:
    A = 0.996, Ea1 = 0.06 eV, Ea2 = 1.13 eV   (two-energy Eq 6; Ea2 real).
    Verified against the ENTIRE Table 46 (theta_ref rows 55, 60, 85, all
    theta_op columns to 125 C). Rows differ ONLY in theta_ref (Table 44):
      55 -> low- and high-frequency inductors/transformers
      60 -> EMC inductors <= 3 A
      85 -> EMC inductors > 3 A; mains + SMPS transformers

theta_op (Eq 30): theta_op = theta_amb + delta_T, delta_T given directly
(user-supplied operating rise). Resolved by the SERVICE before this plugin sees
it; reuses the capacitor "delta_t" theta_op method. The plugin receives only the
final theta_op float.

theta_ref (Eq 31): theta_ref = 40 + delta_T_ref at 0.5*P_rat. The tabulated
55/60/85 (Table 44) ARE this pre-computed for typical parts, so the common
"table" path uses them directly. An inductor-specific "inductor_ref" theta_ref
method (in the service) also lets a user compute theta_ref = 40 + 0.5*P_rat*R_th
with the 0.5 and 40 fixed per Eq 31 -- but that resolves in the service too;
this plugin only ever receives the final theta_ref float.

NO CLAMP on pi_T (compute-and-flag): valid up to the max winding temperature;
compute the honest value and flag if theta_op exceeds a supplied rating.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from app.engine.constants import BOLTZMANN_EV
from app.engine.exceptions import MissingRequiredInput
from app.engine.stress_factors import pi_t_steps
from app.engine.types import FamilyResult


# --- Table 45: the single temperature constant set for ALL inductors --------
_INDUCTOR_A: float = 0.996
_INDUCTOR_EA1: float = 0.06
_INDUCTOR_EA2: float = 1.13

_INDUCTOR_CONSTANT_SET = "inductor"


@dataclass(frozen=True)
class InductorConditions:
    """Resolved temperatures + the constant_set tag (must be the single
    inductor set). No voltage/current fields: inductors have no pi_U/pi_I."""
    constant_set: str
    theta_op: float
    theta_ref: float               # 55 / 60 / 85 (Table 44), from the row
    rated_temp: Optional[float] = None


def build_conditions(row: dict, ctx: "OperatingInputs") -> InductorConditions:
    """Flatten a resolved taxonomy row + resolved conditions into
    InductorConditions. Uniform signature; inductors read only the temperatures
    and ignore every stress input (pi_T is the only resistor/inductor factor)."""
    return InductorConditions(
        constant_set=row["constant_set"],
        theta_op=ctx.theta_op,
        theta_ref=ctx.theta_ref,
        rated_temp=ctx.rated_junction_temp,
    )


def evaluate(conditions: InductorConditions) -> FamilyResult:
    """Compute the inductor stress factor, family-blind. Always exactly {pi_T}
    (Eq 29); no pi_U, no pi_I."""
    if conditions.constant_set != _INDUCTOR_CONSTANT_SET:
        raise MissingRequiredInput(
            "constant_set",
            f"unknown inductor constant_set {conditions.constant_set!r}; the "
            f"only inductor set is {_INDUCTOR_CONSTANT_SET!r} (Table 45).",
        )

    pi_t_detail = pi_t_steps(
        conditions.theta_op, conditions.theta_ref,
        _INDUCTOR_A, _INDUCTOR_EA1, _INDUCTOR_EA2,
    )
    pi_t_value = pi_t_detail["pi_T"]

    warnings: list[str] = []
    if conditions.rated_temp is not None and conditions.theta_op > conditions.rated_temp:
        warnings.append(
            f"theta_op ({conditions.theta_op} C) exceeds the rated winding "
            f"temperature ({conditions.rated_temp} C); pi_T extrapolated beyond "
            f"its validity range and may be optimistic."
        )

    z = pi_t_detail["z"]
    z_ref = pi_t_detail["z_ref"]
    pi_t_formula = (
        f"pi_T = [A*exp(Ea1*z)+(1-A)*exp(Ea2*z)] / "
        f"[A*exp(Ea1*z_ref)+(1-A)*exp(Ea2*z_ref)]  (IEC 61709 Eq 6; "
        f"A={_INDUCTOR_A}, Ea1={_INDUCTOR_EA1} eV, Ea2={_INDUCTOR_EA2} eV; "
        f"T0=313 K)"
    )
    pi_t_step_list = [
        {"label": "z", "expr": f"(1/{BOLTZMANN_EV:.3e})*(1/313 - 1/{pi_t_detail['t_op_K']:.2f})", "value": z},
        {"label": "z_ref", "expr": f"(1/{BOLTZMANN_EV:.3e})*(1/313 - 1/{pi_t_detail['t_ref_K']:.2f})", "value": z_ref},
        {"label": "pi_T", "expr": pi_t_formula, "value": pi_t_value},
    ]

    detail = {
        "constant_set": conditions.constant_set,
        "A": _INDUCTOR_A,
        "ea1": _INDUCTOR_EA1,
        "ea2": _INDUCTOR_EA2,
        "pi_T_formula": pi_t_formula,
        "pi_U_formula": "pi_U = 1 (inductors have no voltage dependence; Eq 29)",
        "pi_T_steps": pi_t_step_list,
        "pi_U_steps": [],
    }

    return FamilyResult(factors={"pi_T": pi_t_value}, detail=detail, warnings=warnings)