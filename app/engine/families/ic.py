# app/engine/ic.py
"""
Integrated-circuit family plugin for IEC 61709:2017.

This is the FIRST family plugin and the TEMPLATE every future family
(capacitor.py, resistor.py, transistor.py, ...) copies. Everything
IC-specific lives here and ONLY here:
  - ICConditions      : this family's self-contained conditions type (choice b)
  - IC_CONSTANTS      : the general/special (A, Ea1, Ea2) tables
  - the voltage_spec -> pi_U form rule + its input requirement
  - the rated-junction-temperature flag
  - evaluate()        : pure ICConditions -> FamilyResult

Nothing above this file (service, stage, core) knows any of it. A new family
is a new file with the same shape; no shared code changes.

PURITY
    evaluate() is a pure function of ICConditions. No taxonomy port, no
    Pydantic, no I/O. The stage flattens the resolved row facts + resolved
    operating conditions into an ICConditions and calls this. The golden suite
    exercises evaluate() with a hand-built ICConditions -- that is the whole
    point of keeping it pure.

pi_U POLICY (absent factor == not applied)
    ICs use {pi_T (always), pi_U (conditional)}. When a row has no voltage
    spec, pi_U is simply NOT PLACED in the factors dict -- core multiplies only
    the factors present, so an omitted pi_U is an implicit x1. The detail still
    records pi_u_form="none" so the audit trail shows it was considered.

FIXED FACTORS (F16 O3, the contract in engine/types.py)
    ICs are the first family to opt in. A fixed pi_T is placed as given and
    releases theta_op, theta_ref and the rated-junction-temperature check (pi_T
    is their only consumer here, so the stage skips the theta resolution too). A
    fixed pi_U is placed as given and releases U_op or U_op/U_rat; it is placed
    only on rows whose model has pi_U (a voltage_spec), otherwise ignored, which
    is how the caller sees it as inactive.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Mapping, Optional

from app.engine.exceptions import MissingRequiredInput
from app.engine.constants import BOLTZMANN_EV
from app.engine.stress_factors import pi_t, pi_t_steps, pi_u_analog, pi_u_cmos
from app.engine.types import FamilyResult


# --- IC-specific vocabulary --------------------------------------------------
# "general"/"special" is IC memory physics (floating-gate vs not). It is NOT a
# shared concept, so it lives here, not in the generic contract.
ICConstantSet = Literal["general", "special"]
PiUForm = Literal["cmos_absolute", "analog_ratio", "none"]

# Table 13 constants. Special set = floating-gate memories (EPROM/OTPROM/
# EEPROM/EAROM/FLASH -- FLASH included per adopted interpretation). Values as
# (A, Ea1, Ea2).
IC_CONSTANTS: dict[str, tuple[float, float, float]] = {
    "general": (0.9, 0.3, 0.7),
    "special": (0.3, 0.3, 0.6),
}

# Lower bounds of the pi_U tables (Table 11 "<=3 V", Table 12 "<=0.3"). Below
# these the standard caps the column; our continuous formula extrapolates
# LOWER. Policy: compute the honest value and FLAG that it is below the
# tabulated range (compute-and-flag, matching the rated-temp handling). Never
# clamp -- a silently floored pi_U would understate derating benefit and hide
# that the input is outside the standard's basis.
_CMOS_U_OP_FLOOR: float = 3.0
_ANALOG_RATIO_FLOOR: float = 0.3

# Fixed-factor opt-in (engine/types.py, FIXED FACTORS).
SUPPORTS_FIXED: bool = True
THETA_FACTORS: frozenset[str] = frozenset({"pi_T"})

_FIXED_FORMULA = "{key} = {value} (fixed by the user; the standard formula is not used)"


# --- This family's self-contained conditions (choice b) ----------------------

@dataclass(frozen=True)
class ICConditions:
    """
    Everything the IC plugin needs -- taxonomy-derived facts flattened in by
    the stage (choice 1) PLUS the resolved operating conditions -- and nothing
    it doesn't. A current or switching-rate field is not here, so the IC plugin
    cannot receive one. Fully self-contained => evaluate() is a pure
    one-argument function.
    """
    # taxonomy-derived (flattened from the resolved row by the stage)
    constant_set: ICConstantSet
    voltage_spec: Optional[dict]   # {"kind":"absolute","u_ref":5.0} |
                                   # {"kind":"ratio","value":0.7} | None

    # resolved operating conditions (theta_op union collapsed, theta_ref
    # resolved table-or-custom -- both done upstream, before we get here).
    # None only when pi_T is fixed (nothing reads them then).
    theta_op: Optional[float]
    theta_ref: Optional[float]

    # raw voltage inputs; which one is REQUIRED depends on voltage_spec, so the
    # requirement is validated here, not at the request schema.
    u_op: Optional[float] = None
    u_op_over_u_rat: Optional[float] = None

    # optional rated-junction-temp check
    rated_junction_temp: Optional[float] = None

    # user-fixed factor values (F16), {"pi_T": 3.2, ...}; empty = compute all
    fixed: Mapping[str, float] = field(default_factory=dict)


# --- pi_U form resolution + computation --------------------------------------

# voltage_spec kind -> pi_U form, for the rows whose model has a pi_U.
_FORM_BY_KIND: dict[str, PiUForm] = {"absolute": "cmos_absolute", "ratio": "analog_ratio"}


def _resolve_pi_u(c: ICConditions) -> tuple[PiUForm, Optional[float], list[str]]:
    """
    Map the row's voltage_spec to a pi_U form and compute the value.

    Returns (form, value, warnings). value is None only when form == "none" (pi_U
    not applied). warnings carries a note when the voltage input is below the
    standard's tabulated range (compute-and-flag policy). Raises
    MissingRequiredInput if the form needs a voltage input that was not
    supplied.
    """
    spec = c.voltage_spec
    if spec is None:
        return "none", None, []

    warnings: list[str] = []
    kind = spec.get("kind")
    if kind == "absolute":
        if c.u_op is None:
            raise MissingRequiredInput(
                "u_op",
                "CMOS/absolute-voltage IC rows require the operating voltage "
                "U_op (V) to compute pi_U.",
            )
        if c.u_op < _CMOS_U_OP_FLOOR:
            warnings.append(
                f"U_op ({c.u_op} V) is below the pi_U table floor "
                f"({_CMOS_U_OP_FLOOR} V, Table 11); pi_U computed by "
                f"extrapolation below the standard's tabulated range."
            )
        return "cmos_absolute", pi_u_cmos(c.u_op), warnings

    if kind == "ratio":
        if c.u_op_over_u_rat is None:
            raise MissingRequiredInput(
                "u_op_over_u_rat",
                "analog/ratio IC rows require the ratio U_op/U_rat to compute "
                "pi_U.",
            )
        if c.u_op_over_u_rat < _ANALOG_RATIO_FLOOR:
            warnings.append(
                f"U_op/U_rat ({c.u_op_over_u_rat}) is below the pi_U table "
                f"floor ({_ANALOG_RATIO_FLOOR}, Table 12); pi_U computed by "
                f"extrapolation below the standard's tabulated range."
            )
        return "analog_ratio", pi_u_analog(c.u_op_over_u_rat), warnings

    # A voltage_spec with an unrecognised kind is a taxonomy/data defect, not a
    # user error -- fail loudly rather than silently dropping pi_U.
    raise MissingRequiredInput(
        "voltage_spec",
        f"unrecognised voltage_spec kind {kind!r}; expected "
        f"'absolute', 'ratio', or None.",
    )

# --- Conditions builder (the stage's family-blind construction seam) ---------

def build_conditions(row: dict, ctx: "OperatingInputs") -> ICConditions:
    """
    Flatten a resolved taxonomy row + resolved operating conditions into this
    family's self-contained ICConditions.

    This is HALF of the plugin's public interface (the other half is
    evaluate()); the operating stage calls build_conditions() then evaluate()
    via the family registry, and never constructs a Conditions object itself.
    That is what keeps the stage family-blind: it hands over the row dict and
    the resolved conditions, and each family extracts ONLY the row fields it
    understands.

    THE SIGNATURE IS UNIFORM ACROSS FAMILIES. Every family's build_conditions
    takes exactly these keyword args, even when a family ignores some of them
    (a diode family ignores both voltage inputs; a resistor family will ignore
    them and read a current field it adds to its own row instead). The stage
    passes the full set; the plugin decides what is relevant. Do NOT specialise
    this signature per family -- that would push family knowledge back up into
    the stage.

    IC decodes constant_set and voltage_spec off the row; a missing key here is
    a taxonomy data defect (KeyError, loud) -- the same posture evaluate() takes
    on an unknown constant_set.
    """
    return ICConditions(
        constant_set=row["constant_set"],
        voltage_spec=row["voltage_spec"],
        theta_op=ctx.theta_op,
        theta_ref=ctx.theta_ref,
        u_op=ctx.u_op,
        u_op_over_u_rat=ctx.u_op_over_u_rat,
        rated_junction_temp=ctx.rated_junction_temp,
        fixed=dict(ctx.fixed),
    )

# --- pi_T audit trail --------------------------------------------------------

def _pi_t_audit(conditions: ICConditions, A: float, ea1: float, ea2: float,
                pi_t_detail: dict) -> tuple[str, list[dict]]:
    """The pi_T formula string and its numbers-substituted step trail."""
    # Human-readable formula strings, built here (same place the values are
    # computed) so the audit trail can show HOW each factor was obtained and it
    # can never drift from the actual computation. Constants are substituted in.
    pi_t_formula = (
        f"pi_T = [A·exp(Ea1·z) + (1-A)·exp(Ea2·z)] / "
        f"[A·exp(Ea1·z_ref) + (1-A)·exp(Ea2·z_ref)]  "
        f"(IEC 61709 Eq 6, extended Arrhenius; A={A}, Ea1={ea1} eV, Ea2={ea2} eV, "
        f"'{conditions.constant_set}' constant set; pivot T0=313 K)"
    )

    # Structured, numbers-substituted step trail for pi_T. Each step is
    # {label, expr (with actual numbers), value}. z, z_ref, then pi_T.
    z = pi_t_detail["z"]
    z_ref = pi_t_detail["z_ref"]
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
        {
            "label": "pi_T",
            "expr": (
                f"[{A}·exp({ea1}·{z:.3f}) + {1.0 - A:.1f}·exp({ea2}·{z:.3f})] / "
                f"[{A}·exp({ea1}·{z_ref:.3f}) + {1.0 - A:.1f}·exp({ea2}·{z_ref:.3f})] = "
                f"{pi_t_detail['numerator']:.4f} / {pi_t_detail['denominator']:.4f}"
            ),
            "value": pi_t_detail["pi_T"],
        },
    ]
    return pi_t_formula, pi_t_step_list


# --- The plugin entry point --------------------------------------------------

def evaluate(conditions: ICConditions) -> FamilyResult:
    """
    Compute the IC operating stress factors and package them family-blind.

    factors always contains pi_T; pi_U is added only when the row applies it.
    detail carries the IC-specific audit fields. warnings carries the rated-temp
    extrapolation note when applicable. A factor in `conditions.fixed` is taken
    as given (see FIXED FACTORS above).
    """
    warnings: list[str] = []
    fixed = conditions.fixed
    pi_t_fixed = "pi_T" in fixed

    # pi_T -- always applies to ICs. Select the constant set first.
    try:
        A, ea1, ea2 = IC_CONSTANTS[conditions.constant_set]
    except KeyError:
        # Data defect: a row carried an unknown constant_set. Fail loudly.
        raise MissingRequiredInput(
            "constant_set",
            f"unknown IC constant_set {conditions.constant_set!r}; expected "
            f"'general' or 'special'.",
        )
    if pi_t_fixed:
        pi_t_detail = None
        pi_t_value = float(fixed["pi_T"])
    else:
        pi_t_detail = pi_t_steps(conditions.theta_op, conditions.theta_ref, A, ea1, ea2)
        pi_t_value = pi_t_detail["pi_T"]

    # pi_U -- conditional on the row's voltage spec. A fixed pi_U is placed
    # only when the row's model has one; its voltage input is then not needed.
    spec_kind = (conditions.voltage_spec or {}).get("kind")
    pi_u_fixed = "pi_U" in fixed and spec_kind in _FORM_BY_KIND
    if pi_u_fixed:
        form, pi_u_value = _FORM_BY_KIND[spec_kind], float(fixed["pi_U"])
    else:
        form, pi_u_value, pi_u_warnings = _resolve_pi_u(conditions)
        warnings.extend(pi_u_warnings)

    # Assemble the factor dict. Absent pi_U == implicit x1 (core multiplies only
    # what is present).
    factors: dict[str, float] = {"pi_T": pi_t_value}
    if form != "none":
        assert pi_u_value is not None  # guaranteed by _resolve_pi_u contract
        factors["pi_U"] = pi_u_value

    # Rated-junction-temp validity: pi_T is valid only up to the rated junction
    # temperature. If we know it and theta_op exceeds it, compute anyway but
    # flag loudly -- never clamp, never error. A fixed pi_T has no validity
    # range to check.
    if conditions.rated_junction_temp is not None and not pi_t_fixed:
        if conditions.theta_op > conditions.rated_junction_temp:
            warnings.append(
                f"theta_op ({conditions.theta_op} C) exceeds the rated junction "
                f"temperature ({conditions.rated_junction_temp} C); pi_T is "
                f"extrapolated beyond its validity range and may be optimistic."
            )

    if pi_t_fixed:
        pi_t_formula = _FIXED_FORMULA.format(key="pi_T", value=pi_t_value)
        pi_t_step_list: list[dict] = []
    else:
        pi_t_formula, pi_t_step_list = _pi_t_audit(conditions, A, ea1, ea2, pi_t_detail)

    if pi_u_fixed:
        pi_u_formula = _FIXED_FORMULA.format(key="pi_U", value=pi_u_value)
        pi_u_step_list = []
    elif form == "cmos_absolute":
        pi_u_formula = (
            f"pi_U = exp[0.1 · (U_op - 5)]  "
            f"(IEC 61709 Eq 3 absolute/CMOS form, Table 10: C1=0.1 V⁻¹, U_ref=5 V; "
            f"U_op={conditions.u_op} V)"
        )
        pi_u_step_list = [
            {
                "label": "pi_U",
                "expr": f"exp[0.1 · ({conditions.u_op} − 5)]",
                "value": pi_u_value,
            }
        ]
    elif form == "analog_ratio":
        pi_u_formula = (
            f"pi_U = exp[1.4 · ((U_op/U_rat)^4.4 - 0.7^4.4)]  "
            f"(IEC 61709 Eq 3 ratio/analog form, Table 10: C2=4.4, C3=1.4, U_ref/U_rat=0.7; "
            f"U_op/U_rat={conditions.u_op_over_u_rat})"
        )
        pi_u_step_list = [
            {
                "label": "pi_U",
                "expr": f"exp[1.4 · ({conditions.u_op_over_u_rat}^4.4 − 0.7^4.4)]",
                "value": pi_u_value,
            }
        ]
    else:
        pi_u_formula = "pi_U = 1 (no voltage dependence for this component type)"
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