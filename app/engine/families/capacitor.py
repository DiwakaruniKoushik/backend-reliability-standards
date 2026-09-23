# app/engine/capacitor.py
"""
Capacitor family plugin for IEC 61709:2017 -- Tables 36-40. The FOURTH family;
mirrors the discrete/opto plugin shape so the registry dispatches to it
family-blind.

EQUATION FORM (Eq 23), uniform across all capacitors:
    lambda = lambda_ref * pi_U * pi_T
Every FIXED capacitor gets both factors. VARIABLE capacitors have pi_U = 1
(Eq 3 note), so effectively lambda = lambda_ref * pi_T for them.

WHAT'S CAPACITOR-SPECIFIC (and lives only here)
  - CAP_PI_U : per-type (C2, C3, U_ref/U_rat) for the voltage factor (Table 37).
               Unlike the transistor/LED forms (one fixed constant set each),
               capacitors have ~12 DISTINCT triples, so pi_U is computed via the
               PARAMETERIZED stress_factors.pi_u_ratio(ratio, c2, c3, u_ref) --
               the plugin looks the triple up by constant_set and passes it in.
  - CAP_PI_T : per-type (A, Ea1, Ea2) for the temperature factor (Table 39),
               fed to the SAME stress_factors.pi_t used by every family. Ea2 is
               None for the single-activation-energy types (ceramic, hybrid,
               tantalum-non-solid, variable) -> Eq (5) collapse. Ea2 is a literal
               0.0 for aluminium-solid (NOT None): with A=0.40 the second term is
               0.6*exp(0*z)=0.6, a real constant contribution -- do not confuse
               0.0 with None.

pi_T CONSTANT GROUP vs pi_U GROUP are BOTH keyed off the single constant_set tag
(two dict lookups), so the taxonomy row stays the standard shape (family +
theta_ref + constant_set + voltage_spec-kind). Glass and mica SHARE pi_T
(A=0.86, Ea1=0.27, Ea2=0.84) but have different pi_U (C3 4.33 vs 2.98) -> two
leaves, shared pi_T. Paper and polystyrene groups likewise share pi_T
(0.999/0.5/1.59), different pi_U.

theta_ref is 40 C for EVERY capacitor (Table 36). theta_op is either supplied
directly or as theta_amb + delta_T (Eq 24; delta_T user-supplied) -- resolved by
the service before this plugin sees it; the plugin only receives the final
theta_op float.

NO CLAMP on pi_U (compute-and-flag): Table 38 caps pi_U=1 at the low end, that is
the standard capping its table. Honest value returned; sub-floor inputs flagged.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from app.engine.constants import BOLTZMANN_EV
from app.engine.exceptions import MissingRequiredInput
from app.engine.stress_factors import pi_t_steps, pi_u_ratio
from app.engine.types import FamilyResult


# --- Table 37: per-type voltage constants (C2, C3, U_ref/U_rat) -------------
# Verified against Table 38 output for ceramic and tantalum-solid.
CAP_PI_U: dict[str, tuple[float, float, float]] = {
    # constant_set:               (C2,   C3,   U_ref/U_rat)
    "cap_paper_metallized_film":  (1.07, 3.45, 0.5),
    "cap_polycarbonate":          (1.50, 4.56, 0.5),
    "cap_polystyrene_pp_pet":     (1.29, 4.0,  0.5),
    "cap_glass":                  (1.11, 4.33, 0.5),
    "cap_mica":                   (1.12, 2.98, 0.5),
    "cap_ceramic":                (1.0,  4.0,  0.5),
    "cap_hybrid_deposited":       (1.0,  4.0,  0.5),
    "cap_alu_nonsolid":           (1.0,  1.36, 0.8),
    "cap_alu_solid":              (1.9,  3.0,  0.8),
    "cap_tantalum_nonsolid":      (1.0,  1.05, 0.5),
    "cap_tantalum_solid":         (1.04, 9.8,  0.5),
    # cap_variable has NO entry -> pi_U = 1 (handled explicitly).
}

# --- Table 39: per-type temperature constants (A, Ea1, Ea2) -----------------
# Ea2 None => single-energy Eq (5) collapse. Ea2 0.0 (aluminium-solid) is a
# LITERAL zero, not None -- kept as a real constant term.
CAP_PI_T: dict[str, tuple[float, float, Optional[float]]] = {
    # constant_set:               (A,     Ea1,  Ea2)
    "cap_paper_metallized_film":  (0.999, 0.5,  1.59),
    "cap_polycarbonate":          (0.998, 0.57, 1.63),
    "cap_polystyrene_pp_pet":     (0.999, 0.5,  1.59),
    "cap_glass":                  (0.86,  0.27, 0.84),
    "cap_mica":                   (0.86,  0.27, 0.84),
    "cap_ceramic":                (1.0,   0.35, None),
    "cap_hybrid_deposited":       (1.0,   0.15, None),
    "cap_alu_nonsolid":           (0.87,  0.5,  0.95),
    "cap_alu_solid":              (0.40,  0.14, 0.0),   # Ea2 is literal 0.0
    "cap_tantalum_nonsolid":      (0.35,  0.54, None),
    "cap_tantalum_solid":         (0.961, 0.27, 1.1),
    "cap_variable":               (1.0,   0.15, None),
}

# Lower bound of the pi_U table (Table 38 "0.1"..."1"): below the tabulated
# range we still compute (no clamp) but flag. Matches the semiconductor floors.
_PI_U_FLOOR: float = 0.1


@dataclass(frozen=True)
class CapacitorConditions:
    """Everything the capacitor plugin needs. A fixed cap carries a
    voltage_spec {"kind":"ratio_cap"} and needs the ratio; a variable cap
    carries voltage_spec=None and gets pi_U=1."""
    constant_set: str
    voltage_spec: Optional[dict]   # {"kind":"ratio_cap"} | None (variable)

    theta_op: float
    theta_ref: float               # always 40 for capacitors

    u_op_over_u_rat: Optional[float] = None
    rated_temp: Optional[float] = None


def _resolve_pi_u(
    c: CapacitorConditions,
) -> tuple[str, Optional[float], list[str]]:
    """pi_U for fixed capacitors (ratio form, per-type constants). Variable caps
    (voltage_spec None) -> ("none", None, []). Raises if a fixed cap lacks the
    ratio, or on an unrecognised voltage_spec kind (data defect)."""
    spec = c.voltage_spec
    if spec is None:
        return "none", None, []

    if spec.get("kind") == "ratio_cap":
        if c.u_op_over_u_rat is None:
            raise MissingRequiredInput(
                "u_op_over_u_rat",
                "fixed-capacitor rows require the ratio U_op/U_rat for pi_U.",
            )
        try:
            c2, c3, u_ref_ratio = CAP_PI_U[c.constant_set]
        except KeyError:
            raise MissingRequiredInput(
                "constant_set",
                f"no capacitor pi_U constants for {c.constant_set!r}; expected "
                f"one of {sorted(CAP_PI_U)}.",
            )
        warnings: list[str] = []
        if c.u_op_over_u_rat < _PI_U_FLOOR:
            warnings.append(
                f"U_op/U_rat ({c.u_op_over_u_rat}) is below the pi_U table floor "
                f"({_PI_U_FLOOR}, Table 38); pi_U extrapolated below the "
                f"standard's tabulated range."
            )
        value = pi_u_ratio(c.u_op_over_u_rat, c2, c3, u_ref_ratio)
        return "ratio_cap", value, warnings

    raise MissingRequiredInput(
        "voltage_spec",
        f"unrecognised capacitor voltage_spec kind {spec.get('kind')!r}; "
        f"expected 'ratio_cap' or None (variable).",
    )


def build_conditions(row: dict, ctx: "OperatingInputs") -> CapacitorConditions:
    """Flatten a resolved taxonomy row + resolved conditions into
    CapacitorConditions. Signature uniform across families; capacitors read only
    u_op_over_u_rat (fixed caps) and ignore u_op / i_op_over_i_rat."""
    return CapacitorConditions(
        constant_set=row["constant_set"],
        voltage_spec=row["voltage_spec"],
        theta_op=ctx.theta_op,
        theta_ref=ctx.theta_ref,
        u_op_over_u_rat=ctx.u_op_over_u_rat,
        rated_temp=ctx.rated_junction_temp,
    )


def evaluate(conditions: CapacitorConditions) -> FamilyResult:
    """Compute capacitor stress factors, family-blind. factors always contains
    pi_T; pi_U only for fixed capacitors (variable -> pi_U = 1, omitted)."""
    warnings: list[str] = []

    # pi_T -- always applies. Select the (A, Ea1, Ea2) set.
    try:
        A, ea1, ea2 = CAP_PI_T[conditions.constant_set]
    except KeyError:
        raise MissingRequiredInput(
            "constant_set",
            f"unknown capacitor constant_set {conditions.constant_set!r}; "
            f"expected one of {sorted(CAP_PI_T)}.",
        )
    pi_t_detail = pi_t_steps(conditions.theta_op, conditions.theta_ref, A, ea1, ea2)
    pi_t_value = pi_t_detail["pi_T"]

    # pi_U -- fixed caps only.
    u_form, pi_u_value, u_warnings = _resolve_pi_u(conditions)
    warnings.extend(u_warnings)

    factors: dict[str, float] = {"pi_T": pi_t_value}
    if u_form != "none":
        assert pi_u_value is not None
        factors["pi_U"] = pi_u_value

    # Rated-temp validity (compute-and-flag, never clamp).
    if conditions.rated_temp is not None and conditions.theta_op > conditions.rated_temp:
        warnings.append(
            f"theta_op ({conditions.theta_op} C) exceeds the rated capacitor "
            f"temperature ({conditions.rated_temp} C); pi_T extrapolated beyond "
            f"its validity range and may be optimistic."
        )

    # --- audit strings ------------------------------------------------------
    z = pi_t_detail["z"]
    z_ref = pi_t_detail["z_ref"]
    if ea2 is None:
        pi_t_formula = (
            f"pi_T = exp[Ea1 * (z - z_ref)]  (IEC 61709 Eq 5, single activation "
            f"energy; A={A}, Ea1={ea1} eV, '{conditions.constant_set}'; T0=313 K)"
        )
    else:
        pi_t_formula = (
            f"pi_T = [A*exp(Ea1*z)+(1-A)*exp(Ea2*z)] / "
            f"[A*exp(Ea1*z_ref)+(1-A)*exp(Ea2*z_ref)]  (IEC 61709 Eq 6; A={A}, "
            f"Ea1={ea1} eV, Ea2={ea2} eV, '{conditions.constant_set}'; T0=313 K)"
        )
    pi_t_step_list = [
        {"label": "z", "expr": f"(1/{BOLTZMANN_EV:.3e})*(1/313 - 1/{pi_t_detail['t_op_K']:.2f})", "value": z},
        {"label": "z_ref", "expr": f"(1/{BOLTZMANN_EV:.3e})*(1/313 - 1/{pi_t_detail['t_ref_K']:.2f})", "value": z_ref},
        {"label": "pi_T", "expr": pi_t_formula, "value": pi_t_value},
    ]

    if u_form == "ratio_cap":
        c2, c3, u_ref_ratio = CAP_PI_U[conditions.constant_set]
        pi_u_formula = (
            f"pi_U = exp[{c3} * ((U_op/U_rat)^{c2} - {u_ref_ratio}^{c2})]  "
            f"(IEC 61709 Eq 3, Table 37, '{conditions.constant_set}'; "
            f"U_op/U_rat={conditions.u_op_over_u_rat})"
        )
        pi_u_step_list = [{
            "label": "pi_U",
            "expr": f"exp[{c3} * ({conditions.u_op_over_u_rat}^{c2} - {u_ref_ratio}^{c2})]",
            "value": pi_u_value,
        }]
    else:
        pi_u_formula = "pi_U = 1 (variable capacitor; no voltage dependence)"
        pi_u_step_list = []

    detail = {
        "pi_u_form": u_form,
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