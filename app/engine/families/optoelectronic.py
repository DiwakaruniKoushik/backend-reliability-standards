# app/engine/optoelectronic.py
"""
Optoelectronic-component family plugin for IEC 61709:2017 -- Tables 25-35. The
THIRD family plugin; mirrors discrete_semi.py's shape so the registry dispatches
to it without the operating stage knowing which family it is.

TWO THINGS THAT MAKE OPTO DIFFERENT FROM ICs / DISCRETES
  1. pi_T is SINGLE-energy. Table 34 gives only Ea1 (no A, no Ea2). So opto pi_T
     is Eq (5): pi_T = exp(Ea1*(z - z_ref)). We reuse the SAME stress_factors.
     pi_t with A=1.0, ea2=None -- the Ea2=None branch of _arrhenius_numerator
     collapses it to exactly Eq (5) (A cancels). No new pi_T math.
  2. pi_I (current) is a REAL factor here (Eq 4), used by LEDs/IREDs. No prior
     family used it. It needs the I_op/I_rat input, threaded like u_op_over_u_rat.

FOUR SUB-FORMS (Eq 17-20), decided by what the row carries:
  - phototransistor:            lambda = lambda_ref * pi_U * pi_T   (Eq 17)
        row has a transistor-ratio voltage_spec (reuses pi_u_transistor);
        NO current_spec.
  - LED / IRED:                 lambda = lambda_ref * pi_I * pi_T   (Eq 19)
        row has a current_spec; NO voltage_spec.
  - signal receivers (non-phototransistor), optocouplers, light barriers,
    waveguide connectors, fibre pigtails, transceivers, transponders:
                                lambda = lambda_ref * pi_T          (Eq 18)
        neither voltage_spec nor current_spec.
  - passive optical (fibre, isolators, attenuators, switches, ...):
                                lambda = lambda_ref                 (Eq 20)
        NO derating at all -- factors={} (product=1). Distinguished by the row
        carrying constant_set=None (no pi_T group => no temperature dependence).
        core.assemble already handles an empty factors dict (product==1).

pi_T CONSTANT SET (Table 34), keyed by device+material via the row's
constant_set tag. Value is Ea1 (eV); A=1.0 and Ea2=None are implied for every
opto row (single-energy). MATERIAL IS THE SUBTYPE -- e.g. a photodiode row is
keyed (optoelectronic, photodiode, si) and tags constant_set="rx_si". The four
parts Table 25 gives no material for (phototransistor, photo_element,
detector_module, solar_component) let the USER pick material via the subtype, so
they too resolve to rx_si/rx_inp/rx_ge.

NO CLAMP on pi_U / pi_I -- compute the honest Eq (3)/(4) value, FLAG inputs below
the Table 31/33 floor. Same policy as every other family.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Optional

from app.engine.constants import BOLTZMANN_EV
from app.engine.exceptions import MissingRequiredInput
from app.engine.stress_factors import pi_i, pi_t_steps, pi_u_transistor
from app.engine.types import FamilyResult


# --- Opto-specific vocabulary ------------------------------------------------
# constant_set names an Ea1 value (Table 34). None => Eq-20 passive (no pi_T).
OptoConstantSet = Optional[
    Literal[
        "rx_si", "rx_inp", "rx_ge",      # signal-receiver materials (0.3/0.7/0.6)
        "led", "ired_algaas", "ired_inp",  # LED 0.65 / IRED (Al)GaAs 0.65 / InP 1.0
        "laser_gaas", "laser_inp",       # 0.6 / 0.8
        "optocoupler", "waveguide", "transceiver",  # 0.5 / 0.3 / 0.4
    ]
]

# Table 34: Ea1 (eV) per device+material. A=1.0, Ea2=None for ALL (Eq 5).
OPTO_EA1: dict[str, float] = {
    "rx_si": 0.3,
    "rx_inp": 0.7,
    "rx_ge": 0.6,
    "led": 0.65,
    "ired_algaas": 0.65,
    "ired_inp": 1.0,
    "laser_gaas": 0.6,
    "laser_inp": 0.8,
    "optocoupler": 0.5,
    "waveguide": 0.3,
    "transceiver": 0.4,
}

PiUForm = Literal["transistor_ratio", "none"]
PiIForm = Literal["led_ratio", "none"]

_RATIO_FLOOR: float = 0.6  # Table 31/33 tabulated floor (<=0.6 -> table caps at 1)


@dataclass(frozen=True)
class OptoConditions:
    """Self-contained opto conditions. A row is exactly one sub-form:
    phototransistor (voltage_spec set), LED/IRED (current_spec set), plain-pi_T
    (both None, constant_set present), or passive Eq-20 (constant_set None)."""
    constant_set: OptoConstantSet          # Ea1 key, or None for passive Eq-20
    voltage_spec: Optional[dict]           # {"kind":"ratio_transistor","value":0.5} | None
    current_spec: Optional[dict]           # {"kind":"ratio_led","value":0.5} | None

    theta_op: float
    theta_ref: float

    u_op_over_u_rat: Optional[float] = None
    i_op_over_i_rat: Optional[float] = None
    rated_junction_temp: Optional[float] = None


def _resolve_pi_u(c: OptoConditions) -> tuple[PiUForm, Optional[float], list[str]]:
    """pi_U for phototransistors only (transistor ratio form). None otherwise."""
    spec = c.voltage_spec
    if spec is None:
        return "none", None, []
    if spec.get("kind") == "ratio_transistor":
        if c.u_op_over_u_rat is None:
            raise MissingRequiredInput(
                "u_op_over_u_rat",
                "phototransistor rows require U_op/U_rat to compute pi_U.",
            )
        warnings: list[str] = []
        if c.u_op_over_u_rat < _RATIO_FLOOR:
            warnings.append(
                f"U_op/U_rat ({c.u_op_over_u_rat}) is below the pi_U table floor "
                f"({_RATIO_FLOOR}, Table 31); pi_U computed by extrapolation "
                f"below the standard's tabulated range."
            )
        return "transistor_ratio", pi_u_transistor(c.u_op_over_u_rat), warnings
    raise MissingRequiredInput(
        "voltage_spec",
        f"unrecognised opto voltage_spec kind {spec.get('kind')!r}; expected "
        f"'ratio_transistor' or None.",
    )


def _resolve_pi_i(c: OptoConditions) -> tuple[PiIForm, Optional[float], list[str]]:
    """pi_I for LEDs / IREDs only (current ratio form). None otherwise."""
    spec = c.current_spec
    if spec is None:
        return "none", None, []
    if spec.get("kind") == "ratio_led":
        if c.i_op_over_i_rat is None:
            raise MissingRequiredInput(
                "i_op_over_i_rat",
                "LED/IRED rows require I_op/I_rat to compute pi_I.",
            )
        warnings: list[str] = []
        if c.i_op_over_i_rat < _RATIO_FLOOR:
            warnings.append(
                f"I_op/I_rat ({c.i_op_over_i_rat}) is below the pi_I table floor "
                f"({_RATIO_FLOOR}, Table 33); pi_I computed by extrapolation "
                f"below the standard's tabulated range."
            )
        return "led_ratio", pi_i(c.i_op_over_i_rat), warnings
    raise MissingRequiredInput(
        "current_spec",
        f"unrecognised opto current_spec kind {spec.get('kind')!r}; expected "
        f"'ratio_led' or None.",
    )


def build_conditions(row: dict, ctx: "OperatingInputs") -> OptoConditions:
    """Flatten a resolved taxonomy row + operating conditions into OptoConditions.
    Signature is uniform across families; opto additionally reads
    i_op_over_i_rat (the first family to need it) and current_spec off the row.
    A passive Eq-20 row carries constant_set=None and no voltage/current spec."""
    return OptoConditions(
        constant_set=row["constant_set"],
        voltage_spec=row["voltage_spec"],
        current_spec=row.get("current_spec"),
        theta_op=ctx.theta_op,
        theta_ref=ctx.theta_ref,
        u_op_over_u_rat=ctx.u_op_over_u_rat,
        i_op_over_i_rat=ctx.i_op_over_i_rat,
        rated_junction_temp=ctx.rated_junction_temp,
    )


def evaluate(conditions: OptoConditions) -> FamilyResult:
    """Compute optoelectronic stress factors, family-blind."""
    flags: list[str] = []
    warnings: list[str] = []
    factors: dict[str, float] = {}
    detail: dict = {}

    # --- pi_T -- present for every opto type EXCEPT passive Eq-20 -----------
    if conditions.constant_set is None:
        # Eq (20): passive optical component -- no temperature dependence.
        # lambda_op = lambda_ref (product of empty factors == 1).
        flags.append(
            "No temperature or stress dependence per IEC 61709 Eq (20) "
            "(passive optical component); lambda_op = lambda_ref."
        )
        detail = {
            "pi_u_form": "none",
            "pi_i_form": "none",
            "constant_set": None,
            "eq": "Eq 20 (no derating)",
            "pi_T_formula": "pi_T not applied (no temperature dependence)",
            "pi_U_formula": "pi_U = 1 (not applicable)",
            "pi_I_formula": "pi_I = 1 (not applicable)",
            "pi_T_steps": [],
            "pi_U_steps": [],
            "pi_I_steps": [],
        }
        return FamilyResult(factors=factors, detail=detail, flags=flags)

    try:
        ea1 = OPTO_EA1[conditions.constant_set]
    except KeyError:
        raise MissingRequiredInput(
            "constant_set",
            f"unknown opto constant_set {conditions.constant_set!r}; expected "
            f"one of {sorted(OPTO_EA1)} or None (passive Eq-20).",
        )

    # Single-energy pi_T (Eq 5): A=1.0, Ea2=None -> collapses in pi_t_steps.
    A = 1.0
    ea2 = None
    pi_t_detail = pi_t_steps(conditions.theta_op, conditions.theta_ref, A, ea1, ea2)
    pi_t_value = pi_t_detail["pi_T"]
    factors["pi_T"] = pi_t_value

    # --- pi_U (phototransistors) and pi_I (LEDs/IREDs) ----------------------
    u_form, pi_u_value, u_warnings = _resolve_pi_u(conditions)
    warnings.extend(u_warnings)
    if u_form != "none":
        assert pi_u_value is not None
        factors["pi_U"] = pi_u_value

    i_form, pi_i_value, i_warnings = _resolve_pi_i(conditions)
    warnings.extend(i_warnings)
    if i_form != "none":
        assert pi_i_value is not None
        factors["pi_I"] = pi_i_value

    # A row must not carry BOTH pi_U and pi_I (no opto type uses both).
    if u_form != "none" and i_form != "none":
        raise MissingRequiredInput(
            "voltage_spec/current_spec",
            "an optoelectronic row carries both a voltage and a current spec; "
            "no opto type uses both pi_U and pi_I.",
        )

    # Rated-junction-temp validity (compute-and-flag).
    if conditions.rated_junction_temp is not None:
        if conditions.theta_op > conditions.rated_junction_temp:
            warnings.append(
                f"theta_op ({conditions.theta_op} C) exceeds the rated junction "
                f"temperature ({conditions.rated_junction_temp} C); pi_T is "
                f"extrapolated beyond its validity range and may be optimistic."
            )

    # --- audit strings (single-energy pi_T; Eq 5) --------------------------
    z = pi_t_detail["z"]
    z_ref = pi_t_detail["z_ref"]
    pi_t_formula = (
        f"pi_T = exp[Ea1 * (z - z_ref)]  "
        f"(IEC 61709 Eq 5, single activation energy; Ea1={ea1} eV, "
        f"'{conditions.constant_set}' material/device; pivot T0=313 K)"
    )
    pi_t_step_list = [
        {
            "label": "z",
            "expr": f"(1/{BOLTZMANN_EV:.3e})·(1/313 − 1/{pi_t_detail['t_op_K']:.2f})",
            "value": z,
        },
        {
            "label": "z_ref",
            "expr": f"(1/{BOLTZMANN_EV:.3e})·(1/313 − 1/{pi_t_detail['t_ref_K']:.2f})",
            "value": z_ref,
        },
        {
            "label": "pi_T",
            "expr": f"exp[{ea1}·({z:.3f} − {z_ref:.3f})]",
            "value": pi_t_value,
        },
    ]

    if u_form == "transistor_ratio":
        pi_u_formula = (
            f"pi_U = exp[1.4 · ((U_op/U_rat)^8.0 - 0.5^8.0)]  "
            f"(IEC 61709 Eq 3, Table 30: C2=8.0, C3=1.4, U_ref/U_rat=0.5; "
            f"U_op/U_rat={conditions.u_op_over_u_rat})"
        )
        pi_u_step_list = [{
            "label": "pi_U",
            "expr": f"exp[1.4 · ({conditions.u_op_over_u_rat}^8.0 − 0.5^8.0)]",
            "value": pi_u_value,
        }]
    else:
        pi_u_formula = "pi_U = 1 (voltage dependence applies to phototransistors only)"
        pi_u_step_list = []

    if i_form == "led_ratio":
        pi_i_formula = (
            f"pi_I = exp[1.4 · ((I_op/I_rat)^8.0 - 0.5^8.0)]  "
            f"(IEC 61709 Eq 4, Table 32: C4=1.4, C5=8.0, I_ref/I_rat=0.5; "
            f"I_op/I_rat={conditions.i_op_over_i_rat})"
        )
        pi_i_step_list = [{
            "label": "pi_I",
            "expr": f"exp[1.4 · ({conditions.i_op_over_i_rat}^8.0 − 0.5^8.0)]",
            "value": pi_i_value,
        }]
    else:
        pi_i_formula = "pi_I = 1 (current dependence applies to LEDs / IREDs only)"
        pi_i_step_list = []

    detail = {
        "pi_u_form": u_form,
        "pi_i_form": i_form,
        "constant_set": conditions.constant_set,
        "ea1": ea1,
        "pi_T_formula": pi_t_formula,
        "pi_U_formula": pi_u_formula,
        "pi_I_formula": pi_i_formula,
        "pi_T_steps": pi_t_step_list,
        "pi_U_steps": pi_u_step_list,
        "pi_I_steps": pi_i_step_list,
    }

    return FamilyResult(factors=factors, detail=detail, flags=flags, warnings=warnings)