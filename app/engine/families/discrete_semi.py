# app/engine/discrete_semi.py
"""
Discrete-semiconductor family plugin for IEC 61709:2017 -- transistors, diodes,
and power semiconductors (Tables 16-24). The SECOND family plugin; it mirrors
ic.py's shape one-for-one so the family registry can dispatch to either without
the operating stage knowing which.

WHAT'S DISCRETE-SPECIFIC (and lives ONLY here)
  - DiscreteSemiConditions : this family's self-contained conditions
  - DISCRETE_CONSTANTS      : Table 22's (A, Ea1, Ea2) sets, keyed by the row's
                              pi_T group. Ea2 is None for the power/plain-diode
                              group (single-activation-energy; see below).
  - the transistor-only pi_U rule + its input requirement
  - evaluate()              : pure DiscreteSemiConditions -> FamilyResult

THE TWO EQUATION FORMS (Eq 13/14), decided by the row's pi_U applicability:
  - transistors:                 lambda = lambda_ref * pi_U * pi_T   (Eq 13)
  - diodes & power semis:        lambda = lambda_ref * pi_T          (Eq 14)
pi_U is applied iff the row carries a transistor-ratio voltage_spec; otherwise
it is simply not placed in the factors dict (implicit x1), exactly like ic.py.

THE pi_T CONSTANT GROUP IS CROSS-CUTTING (Table 22) -- the trap:
  - "transistor_hf_diode" (A=0.9, Ea1=0.3, Ea2=0.7, Table 23): ALL transistors,
    PLUS reference diodes and ALL microwave diodes. Full two-energy Eq (6).
  - "diode_power" (A=1.0, Ea1=0.4, Ea2=None, Table 24): every OTHER diode
    (universal, Schottky, suppressor, Zener, HV rectifier) and ALL power
    semiconductors. Single-energy: with Ea2 None the second Arrhenius term is
    dropped and pi_T collapses to exp(Ea1*(z - z_ref)) == Eq (5). (See
    stress_factors._arrhenius_numerator: the None branch makes this exact for
    any A, and A=1.0 here means it is literally Eq 5.)
  The group is NOT the same partition as the equation form: a reference or
  microwave diode uses Eq (14) (no pi_U) but the TRANSISTOR pi_T constants.
  Both facts are carried independently on the taxonomy row (voltage_spec drives
  pi_U; constant_set drives the pi_T group), so the plugin never has to infer
  one from the other.

pi_U POLICY (no clamp -- compute and flag)
  Table 21 caps pi_U = 1 for U_op/U_rat <= 0.6, but that is the standard capping
  its own TABLE, not the formula. Per the house policy (ic.py), we compute the
  honest Eq (3) value and FLAG inputs below the tabulated floor; we never floor
  to 1.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Optional

from app.engine.constants import BOLTZMANN_EV
from app.engine.exceptions import MissingRequiredInput
from app.engine.stress_factors import pi_t_steps, pi_u_transistor
from app.engine.types import FamilyResult


# --- Discrete-specific vocabulary --------------------------------------------
DiscreteConstantSet = Literal["transistor_hf_diode", "diode_power"]
PiUForm = Literal["transistor_ratio", "none"]

# Table 22 constants, keyed by pi_T group. (A, Ea1, Ea2); Ea2 None => the
# single-activation-energy form (Table 24 / Eq 5).
DISCRETE_CONSTANTS: dict[str, tuple[float, float, Optional[float]]] = {
    "transistor_hf_diode": (0.9, 0.3, 0.7),   # Table 23, full Eq (6)
    "diode_power": (1.0, 0.4, None),          # Table 24, collapses to Eq (5)
}

# Lower bound of the transistor pi_U table (Table 21 "<= 0.6"). Below this the
# standard caps the column; our continuous formula extrapolates. Policy:
# compute-and-flag (never clamp), matching ic.py's _CMOS_U_OP_FLOOR.
_TRANSISTOR_RATIO_FLOOR: float = 0.6


# --- This family's self-contained conditions ---------------------------------

@dataclass(frozen=True)
class DiscreteSemiConditions:
    """Everything the discrete plugin needs and nothing it doesn't. A diode row
    carries voltage_spec=None and no ratio input, so it cannot receive a pi_U;
    a transistor row carries the transistor-ratio spec and needs the ratio."""
    # taxonomy-derived (flattened from the resolved row by the stage)
    constant_set: DiscreteConstantSet
    voltage_spec: Optional[dict]   # {"kind":"ratio_transistor","value":0.5} | None

    # resolved operating conditions
    theta_op: float
    theta_ref: float

    # raw voltage input; required only when voltage_spec is transistor-ratio.
    u_op_over_u_rat: Optional[float] = None

    # optional rated-junction-temp check
    rated_junction_temp: Optional[float] = None


# --- pi_U form resolution + computation --------------------------------------

def _resolve_pi_u(
    c: DiscreteSemiConditions,
) -> tuple[PiUForm, Optional[float], list[str]]:
    """Map the row's voltage_spec to a pi_U form and compute it. Diodes and
    power semis have voltage_spec=None -> ("none", None, []). Transistors carry
    a transistor-ratio spec and require the ratio input. Raises
    MissingRequiredInput if a transistor row lacks the ratio; raises on an
    unrecognised kind (taxonomy data defect), mirroring ic.py."""
    spec = c.voltage_spec
    if spec is None:
        return "none", None, []

    kind = spec.get("kind")
    if kind == "ratio_transistor":
        if c.u_op_over_u_rat is None:
            raise MissingRequiredInput(
                "u_op_over_u_rat",
                "transistor rows require the ratio U_op/U_rat to compute pi_U.",
            )
        warnings: list[str] = []
        if c.u_op_over_u_rat < _TRANSISTOR_RATIO_FLOOR:
            warnings.append(
                f"U_op/U_rat ({c.u_op_over_u_rat}) is below the pi_U table floor "
                f"({_TRANSISTOR_RATIO_FLOOR}, Table 21); pi_U computed by "
                f"extrapolation below the standard's tabulated range."
            )
        return "transistor_ratio", pi_u_transistor(c.u_op_over_u_rat), warnings

    # A diode/power row must never carry a voltage_spec; a transistor row must
    # carry exactly the transistor-ratio kind. Anything else is a data defect.
    raise MissingRequiredInput(
        "voltage_spec",
        f"unrecognised discrete voltage_spec kind {kind!r}; expected "
        f"'ratio_transistor' or None.",
    )


# --- Conditions builder (family-blind construction seam) ---------------------

def build_conditions(row: dict, ctx: "OperatingInputs") -> DiscreteSemiConditions:
    """Flatten a resolved taxonomy row + resolved operating conditions into
    DiscreteSemiConditions. Signature is UNIFORM across families (see ic.py):
    the stage passes the full operating-input set; this family reads only what
    it needs and IGNORES u_op (discretes have no absolute-voltage form -- only
    transistors, via the ratio). A missing row key is a taxonomy data defect
    (KeyError, loud)."""
    return DiscreteSemiConditions(
        constant_set=row["constant_set"],
        voltage_spec=row["voltage_spec"],
        theta_op=ctx.theta_op,
        theta_ref=ctx.theta_ref,
        u_op_over_u_rat=ctx.u_op_over_u_rat,
        rated_junction_temp=ctx.rated_junction_temp,
    )


# --- The plugin entry point --------------------------------------------------

def evaluate(conditions: DiscreteSemiConditions) -> FamilyResult:
    """Compute discrete-semiconductor stress factors, family-blind. factors
    always contains pi_T; pi_U only when a transistor row applies it."""
    warnings: list[str] = []

    # pi_T -- always applies. Select the constant group first.
    try:
        A, ea1, ea2 = DISCRETE_CONSTANTS[conditions.constant_set]
    except KeyError:
        raise MissingRequiredInput(
            "constant_set",
            f"unknown discrete constant_set {conditions.constant_set!r}; "
            f"expected 'transistor_hf_diode' or 'diode_power'.",
        )
    pi_t_detail = pi_t_steps(conditions.theta_op, conditions.theta_ref, A, ea1, ea2)
    pi_t_value = pi_t_detail["pi_T"]

    # pi_U -- conditional on the row's voltage spec (transistors only).
    form, pi_u_value, pi_u_warnings = _resolve_pi_u(conditions)
    warnings.extend(pi_u_warnings)

    factors: dict[str, float] = {"pi_T": pi_t_value}
    if form != "none":
        assert pi_u_value is not None  # guaranteed by _resolve_pi_u contract
        factors["pi_U"] = pi_u_value

    # Rated-junction-temp validity (compute-and-flag, never clamp) -- as ic.py.
    if conditions.rated_junction_temp is not None:
        if conditions.theta_op > conditions.rated_junction_temp:
            warnings.append(
                f"theta_op ({conditions.theta_op} C) exceeds the rated junction "
                f"temperature ({conditions.rated_junction_temp} C); pi_T is "
                f"extrapolated beyond its validity range and may be optimistic."
            )

    # --- audit: pi_T formula string, group-aware ----------------------------
    # Group "diode_power" has Ea2=None and renders the SINGLE-energy Eq (5)
    # form; the two-energy group renders full Eq (6). Never print exp(None*z).
    z = pi_t_detail["z"]
    z_ref = pi_t_detail["z_ref"]
    if ea2 is None:
        pi_t_formula = (
            f"pi_T = exp[Ea1 * (z - z_ref)]  "
            f"(IEC 61709 Eq 5, single activation energy; A={A}, Ea1={ea1} eV, "
            f"'{conditions.constant_set}' group; pivot T0=313 K)"
        )
        pi_t_expr = (
            f"exp[{ea1}·({z:.3f} − {z_ref:.3f})] = "
            f"{pi_t_detail['numerator']:.4f} / {pi_t_detail['denominator']:.4f}"
        )
    else:
        pi_t_formula = (
            f"pi_T = [A·exp(Ea1·z) + (1-A)·exp(Ea2·z)] / "
            f"[A·exp(Ea1·z_ref) + (1-A)·exp(Ea2·z_ref)]  "
            f"(IEC 61709 Eq 6, extended Arrhenius; A={A}, Ea1={ea1} eV, "
            f"Ea2={ea2} eV, '{conditions.constant_set}' group; pivot T0=313 K)"
        )
        pi_t_expr = (
            f"[{A}·exp({ea1}·{z:.3f}) + {1.0 - A:.1f}·exp({ea2}·{z:.3f})] / "
            f"[{A}·exp({ea1}·{z_ref:.3f}) + {1.0 - A:.1f}·exp({ea2}·{z_ref:.3f})] = "
            f"{pi_t_detail['numerator']:.4f} / {pi_t_detail['denominator']:.4f}"
        )

    pi_t_step_list = [
        {
            "label": "z",
            "expr": f"(1/{BOLTZMANN_EV:.3e})·(1/313 − 1/{pi_t_detail['t_op_K']:.2f})  [T_op={pi_t_detail['t_op_K']:.2f} K]",
            "value": z,
        },
        {
            "label": "z_ref",
            "expr": f"(1/{BOLTZMANN_EV:.3e})·(1/313 − 1/{pi_t_detail['t_ref_K']:.2f})  [T_ref={pi_t_detail['t_ref_K']:.2f} K]",
            "value": z_ref,
        },
        {"label": "pi_T", "expr": pi_t_expr, "value": pi_t_value},
    ]

    if form == "transistor_ratio":
        pi_u_formula = (
            f"pi_U = exp[1.4 · ((U_op/U_rat)^8.0 - 0.5^8.0)]  "
            f"(IEC 61709 Eq 3 ratio form, Table 20: C2=8.0, C3=1.4, "
            f"U_ref/U_rat=0.5; U_op/U_rat={conditions.u_op_over_u_rat})"
        )
        pi_u_step_list = [
            {
                "label": "pi_U",
                "expr": f"exp[1.4 · ({conditions.u_op_over_u_rat}^8.0 − 0.5^8.0)]",
                "value": pi_u_value,
            }
        ]
    else:
        pi_u_formula = "pi_U = 1 (no voltage dependence for diodes / power semiconductors)"
        pi_u_step_list = []

    detail = {
        "pi_u_form": form,
        "constant_set": conditions.constant_set,
        "A": A,
        "ea1": ea1,
        "ea2": ea2,
        "pi_T_formula": pi_t_formula,
        "pi_U_formula": pi_u_formula,
        "pi_T_steps": pi_t_step_list,
        "pi_U_steps": pi_u_step_list,
    }

    return FamilyResult(factors=factors, detail=detail, warnings=warnings)