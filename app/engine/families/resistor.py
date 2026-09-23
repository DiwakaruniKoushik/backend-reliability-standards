# app/engine/resistor.py
"""
Resistor family plugin for IEC 61709:2017 -- Tables 41-43. The FIFTH family;
mirrors the other plugins' shape so the registry dispatches to it family-blind.

THE SIMPLEST FAMILY: pi_T ONLY (Eq 26)
    lambda = lambda_ref * pi_T
There is NO pi_U and NO pi_I for resistors. The standard folds the power /
voltage dependence into the resistor element TEMPERATURE (via self-heating
delta_T), not into a separate stress factor. So this plugin has no
_resolve_pi_u / _resolve_pi_i -- it just computes pi_T and returns {pi_T}.

ONE CONSTANT SET (Table 42), for ALL resistor types:
    A = 0.873, Ea1 = 0.16 eV, Ea2 = 0.44 eV   (two-energy Eq 6; Ea2 is a real
    0.44, NOT None). Unlike capacitors (12 sets) or ICs (2), every resistor row
    uses this single set. Rows differ ONLY in theta_ref (Table 41): 55 C for
    most types; 85 C for metal-oxide and wire-wound.

theta_op: resolved by the SERVICE before this plugin sees it. Resistors offer
two theta_op methods -- "direct" (final element temp) and "resistor_computed"
(theta_op = theta_amb + delta_T, delta_T = (theta_max - 40)*(P_op/P_rat) per
Eq 27). Either way this plugin receives only the final theta_op float.

NO CLAMP on pi_T (compute-and-flag): the standard says pi_T is valid up to the
max element temperature; we compute the honest value and flag if theta_op
exceeds a supplied rating. Never floor/cap.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from app.engine.constants import BOLTZMANN_EV
from app.engine.exceptions import MissingRequiredInput
from app.engine.stress_factors import pi_t_steps
from app.engine.types import FamilyResult


# --- Table 42: the single temperature constant set for ALL resistors --------
# (A, Ea1, Ea2). Ea2 is a real 0.44 (two-energy form), not None.
_RESISTOR_A: float = 0.873
_RESISTOR_EA1: float = 0.16
_RESISTOR_EA2: float = 0.44

# Every resistor row tags this. Kept as a named constant_set (rather than
# inlined) so the taxonomy row shape matches every other family and the golden
# suite can key on it. There is only one because Table 42 has only one row.
_RESISTOR_CONSTANT_SET = "resistor"


@dataclass(frozen=True)
class ResistorConditions:
    """Everything the resistor plugin needs: the resolved temperatures and the
    constant_set tag (a sanity check -- it must be the single resistor set).
    No voltage/current fields: resistors have no pi_U/pi_I."""
    constant_set: str
    theta_op: float
    theta_ref: float               # 55 or 85 (Table 41), from the row
    rated_temp: Optional[float] = None


def build_conditions(row: dict, ctx: "OperatingInputs") -> ResistorConditions:
    """Flatten a resolved taxonomy row + resolved conditions into
    ResistorConditions. Signature uniform across families; resistors read only
    the temperatures and ignore every stress input (there are no resistor
    stress factors besides pi_T)."""
    return ResistorConditions(
        constant_set=row["constant_set"],
        theta_op=ctx.theta_op,
        theta_ref=ctx.theta_ref,
        rated_temp=ctx.rated_junction_temp,
    )


def evaluate(conditions: ResistorConditions) -> FamilyResult:
    """Compute the resistor stress factor, family-blind. Always exactly {pi_T}
    (Eq 26); no pi_U, no pi_I."""
    if conditions.constant_set != _RESISTOR_CONSTANT_SET:
        raise MissingRequiredInput(
            "constant_set",
            f"unknown resistor constant_set {conditions.constant_set!r}; the "
            f"only resistor set is {_RESISTOR_CONSTANT_SET!r} (Table 42).",
        )

    pi_t_detail = pi_t_steps(
        conditions.theta_op, conditions.theta_ref,
        _RESISTOR_A, _RESISTOR_EA1, _RESISTOR_EA2,
    )
    pi_t_value = pi_t_detail["pi_T"]

    warnings: list[str] = []
    if conditions.rated_temp is not None and conditions.theta_op > conditions.rated_temp:
        warnings.append(
            f"theta_op ({conditions.theta_op} C) exceeds the rated element "
            f"temperature ({conditions.rated_temp} C); pi_T extrapolated beyond "
            f"its validity range and may be optimistic."
        )

    # --- audit strings ------------------------------------------------------
    z = pi_t_detail["z"]
    z_ref = pi_t_detail["z_ref"]
    pi_t_formula = (
        f"pi_T = [A*exp(Ea1*z)+(1-A)*exp(Ea2*z)] / "
        f"[A*exp(Ea1*z_ref)+(1-A)*exp(Ea2*z_ref)]  (IEC 61709 Eq 6; "
        f"A={_RESISTOR_A}, Ea1={_RESISTOR_EA1} eV, Ea2={_RESISTOR_EA2} eV; "
        f"T0=313 K)"
    )
    pi_t_step_list = [
        {"label": "z", "expr": f"(1/{BOLTZMANN_EV:.3e})*(1/313 - 1/{pi_t_detail['t_op_K']:.2f})", "value": z},
        {"label": "z_ref", "expr": f"(1/{BOLTZMANN_EV:.3e})*(1/313 - 1/{pi_t_detail['t_ref_K']:.2f})", "value": z_ref},
        {"label": "pi_T", "expr": pi_t_formula, "value": pi_t_value},
    ]

    detail = {
        "constant_set": conditions.constant_set,
        "A": _RESISTOR_A,
        "ea1": _RESISTOR_EA1,
        "ea2": _RESISTOR_EA2,
        "pi_T_formula": pi_t_formula,
        "pi_U_formula": "pi_U = 1 (resistors have no voltage dependence; Eq 26)",
        "pi_T_steps": pi_t_step_list,
        "pi_U_steps": [],
    }

    return FamilyResult(factors={"pi_T": pi_t_value}, detail=detail, warnings=warnings)