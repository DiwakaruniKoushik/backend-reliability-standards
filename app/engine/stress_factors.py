# app/engine/stress_factors.py
"""
Pure stress-factor math for IEC 61709:2017.

No taxonomy, no Pydantic, no I/O. Numbers in, numbers out. This module is
the thing the golden suite (Tables 11/12/14/15) exists to verify. Nothing
here is trustworthy until that suite is green AND the table transcription
has been eyeballed against the standard.

The one non-stdlib dependency beyond constants is StressFactorDomainError,
which is framework-free by design (app/engine/exceptions.py imports nothing
but __future__), so "numbers in, numbers out" still holds: this module raises
the engine's domain error rather than a bare ValueError, because a bare
ValueError matches nothing in the router's exception tuple and reaches the
client as an unhandled 500.

Equations implemented:
  - pi_T : Eq (6), the two-activation-energy extended Arrhenius model.
  - pi_U : Eq (3), voltage dependence, in BOTH forms:
             * CMOS/absolute form (U_ref given as an absolute voltage)
             * analog/ratio form  (U_ref given as a ratio U_ref/U_rat)
  - theta_op : Eq (11), junction temperature from ambient + self-heating.

We compute pi_T and pi_U from these closed forms directly. We never look
up Tables 11/12/14/15 at runtime -- those tables are only the standard's
own ROUNDED output of these same equations, so they carry no information
the equations don't, and lookup would force interpolation error. They
survive only as golden test vectors.
"""

from __future__ import annotations

import math
import sys

from app.engine.constants import BOLTZMANN_EV, KELVIN_OFFSET, T0_KELVIN
from app.engine.exceptions import StressFactorDomainError


# The largest argument math.exp can evaluate without overflowing a float64.
# DERIVED, not hard-coded: exp(x) exceeds sys.float_info.max above this.
_EXP_MAX_ARG: float = math.log(sys.float_info.max)   # 709.782712893384


def _exp_or_raise(arg: float, *, factor: str, inputs: str) -> float:
    """math.exp(arg), or a StressFactorDomainError naming the factor and the
    input that blew it.

    WHY THIS EXISTS: every exp-form factor here (Eq 3, Eq 4) has an UNBOUNDED
    argument, so one out-of-range input pushes the exponent past float64 range
    and math.exp raises a bare OverflowError carrying no indication of which
    factor or which input caused it -- surfacing as an opaque 500. The tightest
    cases are the C=8.0 ratio forms (pi_u_transistor, pi_i), which overflow at a
    ratio of only 2.178; a unit mismatch (I_op in mA against I_rat in A) reaches
    that immediately.

    NOT A CLAMP, and not a change to the tabulated-range policy. Ratios above
    the standard's tabulated maximum are still COMPUTED here and FLAGGED by the
    plugins, exactly as before. This raises only where the result is not
    representable as a float at all -- i.e. where there is no honest value to
    return, so substituting one would mean inventing it.

    pi_T is deliberately NOT routed through this: its exponent is bounded above
    by Ea * 1/(k0*T0) = 25.95 for any T_op > 0, so it cannot overflow on
    physical input. Its real domain edge is theta_op <= -273 (T_op zero or
    negative), which is an input-validation matter and not fixed here.
    """
    if arg > _EXP_MAX_ARG:
        raise StressFactorDomainError(
            factor,
            f"exponent {arg:.6g} exceeds the maximum representable value "
            f"{_EXP_MAX_ARG:.6g} for {inputs}. The factor overflows float range "
            f"-- almost always a wrong-unit or out-of-range input rather than a "
            f"real operating point. IEC 61709 does not tabulate this domain and "
            f"no value is substituted.",
        )
    try:
        return math.exp(arg)
    except OverflowError as exc:   # boundary rounding; same domain error
        raise StressFactorDomainError(
            factor,
            f"exponent {arg:.6g} overflows float range for {inputs}.",
        ) from exc


def celsius_to_kelvin(theta_celsius: float) -> float:
    """theta (degrees C) -> T (K), per the standard: T = theta + 273."""
    return theta_celsius + KELVIN_OFFSET


def theta_op_from(theta_amb: float, p_op: float, r_th_amb: float) -> float:
    """
    Junction (virtual equivalent) operating temperature, Eq (11):

        theta_op = theta_amb + P_op * R_th,amb    [degrees C]

    where
        theta_amb  : actual operating ambient temperature (deg C)
        p_op       : operating power dissipation (W)
        r_th_amb   : thermal resistance to the environment (K/W)

    This is the "compute from ambient + self-heating" path. The other path
    -- user supplies theta_op directly -- does not go through this function.
    """
    return theta_amb + p_op * r_th_amb


def _arrhenius_numerator(
    z: float, A: float, ea1: float, ea2: float | None
) -> float:
    """A*exp(Ea1*z) + (1-A)*exp(Ea2*z) -- shared shape of Eq (6) num/denom.

    ea2 is None for the single-activation-energy families (Table 22 "group 2":
    diodes without reference/microwave, and power semiconductors), which the
    standard gives with A=1.0 and no Ea2. When ea2 is None the second Arrhenius
    term is DROPPED ENTIRELY, not evaluated and multiplied by (1-A): the algebra
    collapses to A*exp(Ea1*z), but math.exp(None*z) would raise TypeError before
    (1-A)=0 could zero it. This branch is correct for ANY A, not just A=1.0 --
    with ea2 None both numerator and denominator lose the second term, so A
    cancels in the pi_T ratio and the result is exp(Ea1*(z - z_ref)), i.e.
    exactly the single-energy Eq (5).

    NOT routed through _exp_or_raise, deliberately: z = (1/k0)*(1/T0 - 1/T_op)
    is bounded above by 1/(k0*T0) = 37.08 for every T_op > 0, so the largest
    reachable exponent is Ea2*37.08 = 25.95 and this expression cannot overflow
    on any physical temperature. The real domain edge here is theta_op <= -273,
    which gives T_op = 0 (ZeroDivisionError) or a negative Kelvin temperature;
    that belongs in a theta_op input check, not in an exp guard, where it would
    produce a misleading "overflow" message.
    """
    first = A * math.exp(ea1 * z)
    if ea2 is None:
        return first
    return first + (1.0 - A) * math.exp(ea2 * z)

def pi_t(
    theta_op: float,
    theta_ref: float,
    A: float,
    ea1: float,
    ea2: float | None,
) -> float:
    """
    Temperature dependence factor pi_T, Eq (6) -- extended (two activation
    energy) Arrhenius model, standardized on the fixed pivot T0 = 313 K:

        z     = (1/k0) * (1/T0 - 1/T_op)
        z_ref = (1/k0) * (1/T0 - 1/T_ref)
        pi_T  = [A*exp(Ea1*z)     + (1-A)*exp(Ea2*z)]
                / [A*exp(Ea1*z_ref) + (1-A)*exp(Ea2*z_ref)]

    Args:
        theta_op  : operating junction temperature (deg C)
        theta_ref : reference junction temperature (deg C) -- the Table 5-9
                    value for the component's type
        A, ea1, ea2 : constants from Table 13. Two sets exist:
                    general {A=0.9, Ea1=0.3, Ea2=0.7} and memory-special
                    {A=0.3, Ea1=0.3, Ea2=0.6} for EPROM/OTPROM/EEPROM/
                    EAROM/FLASH. Selection is the caller's job (ic.py),
                    not this function's.

    Properties (used as sanity checks in tests):
        - pi_T == 1 exactly when theta_op == theta_ref (z == z_ref).
        - The T0 pivot makes the result independent of how theta_ref was
          chosen, which is the whole point of Eq (6) over Eq (5).

    Note: the standard says pi_T is valid only up to the rated junction
    temperature. This function does NOT clamp or check that -- it will
    happily extrapolate. The rated-temp flag is enforced upstream (ic.py),
    where the optional rated-temp input lives.
    """
    t_op = celsius_to_kelvin(theta_op)
    t_ref = celsius_to_kelvin(theta_ref)

    inv_k0 = 1.0 / BOLTZMANN_EV
    z = inv_k0 * (1.0 / T0_KELVIN - 1.0 / t_op)
    z_ref = inv_k0 * (1.0 / T0_KELVIN - 1.0 / t_ref)

    return _arrhenius_numerator(z, A, ea1, ea2) / _arrhenius_numerator(
        z_ref, A, ea1, ea2
    )


def pi_t_steps(
    theta_op: float,
    theta_ref: float,
    A: float,
    ea1: float,
    ea2: float | None,
) -> dict:
    """Same computation as pi_t(), but also returns the intermediate values so
    the audit trail can show z, z_ref, the numerator/denominator, and the final
    pi_T. Single source of truth: pi_t() delegates here, so the reported steps
    always match the value used.

    Returns a dict of the key intermediates (all floats) plus 'pi_T'.
    """
    t_op = celsius_to_kelvin(theta_op)
    t_ref = celsius_to_kelvin(theta_ref)

    inv_k0 = 1.0 / BOLTZMANN_EV
    z = inv_k0 * (1.0 / T0_KELVIN - 1.0 / t_op)
    z_ref = inv_k0 * (1.0 / T0_KELVIN - 1.0 / t_ref)

    numerator = _arrhenius_numerator(z, A, ea1, ea2)
    denominator = _arrhenius_numerator(z_ref, A, ea1, ea2)

    return {
        "t_op_K": t_op,
        "t_ref_K": t_ref,
        "z": z,
        "z_ref": z_ref,
        "numerator": numerator,
        "denominator": denominator,
        "pi_T": numerator / denominator,
    }


# --- pi_U, Eq (3), two forms -------------------------------------------------
#
# Which form applies is decided by the reference-voltage spec on the
# component's taxonomy row (our adopted interpretation: the table column is
# authoritative over the Eq (9) prose):
#   - absolute U_ref (e.g. 5 V)  -> CMOS form   -> pi_u_cmos
#   - ratio U_ref/U_rat (= 0.7)  -> analog form -> pi_u_analog
#   - neither                    -> pi_U = 1    (caller returns 1.0, no call)
#
# The form-selection logic is ic.py's job. These functions just compute.

# Constants from Table 10.
# Digital CMOS-family: C1 = 0.1 V^-1, C2 = 1, U_ref = 5 V (absolute).
_CMOS_C1: float = 0.1
_CMOS_C2: float = 1.0
_CMOS_U_REF: float = 5.0
# Analog: U_ref/U_rat = 0.7, C2 = 4.4, C3 = 1.4.
_ANALOG_C2: float = 4.4
_ANALOG_C3: float = 1.4
_ANALOG_U_REF_RATIO: float = 0.7

# Transistor ratio form (Table 20): C2 = 8.0, C3 = 1.4, U_ref/U_rat = 0.5.
# Same ratio SHAPE as the analog IC form, different constants -- NOT
# interchangeable with pi_u_analog.
_TRANSISTOR_C2: float = 8.0
_TRANSISTOR_C3: float = 1.4
_TRANSISTOR_U_REF_RATIO: float = 0.5

def pi_u_cmos(u_op: float) -> float:
    """
    Voltage dependence for digital CMOS-family ICs (absolute-voltage form).

    Table 10 gives U_ref = 5 V, C1 = 0.1 V^-1, C2 = 1. The NOTE under Eq (3)
    gives the absolute-voltage variant pi_U = exp{C1 * (U_op^C2 - U_ref^C2)},
    which with C2 = 1 collapses to:

        pi_U = exp{0.1 * (U_op - 5)}

    Reproduces Table 11 exactly to the rounding.

    Args:
        u_op : operating voltage (V).
    """
    return _exp_or_raise(
        _CMOS_C1 * (u_op ** _CMOS_C2 - _CMOS_U_REF ** _CMOS_C2),
        factor="pi_U (CMOS absolute form, Eq 3)",
        inputs=f"U_op={u_op}",
    )


def pi_u_analog(u_op_over_u_rat: float) -> float:
    """
    Voltage dependence for bipolar-analog (and, per our adopted table-driven
    interpretation, CMOS-analog) ICs -- the ratio form of Eq (3):

        pi_U = exp{C3 * [ (U_op/U_rat)^C2 - (U_ref/U_rat)^C2 ]}
             = exp{1.4 * [ (U_op/U_rat)^4.4 - 0.7^4.4 ]}

    with U_ref/U_rat = 0.7, C2 = 4.4, C3 = 1.4 from Table 10. Reproduces
    Table 12 exactly to the rounding.

    Args:
        u_op_over_u_rat : the ratio U_op / U_rat (dimensionless).
    """
    return _exp_or_raise(
        _ANALOG_C3
        * (u_op_over_u_rat ** _ANALOG_C2 - _ANALOG_U_REF_RATIO ** _ANALOG_C2),
        factor="pi_U (analog ratio form, Eq 3)",
        inputs=f"U_op/U_rat={u_op_over_u_rat}",
    )
    
def pi_u_transistor(u_op_over_u_rat: float) -> float:
    """
    Voltage dependence for TRANSISTORS -- ratio form of Eq (3), Table 20:

        pi_U = exp{C3 * [ (U_op/U_rat)^C2 - (U_ref/U_rat)^C2 ]}
             = exp{1.4 * [ (U_op/U_rat)^8.0 - 0.5^8.0 ]}

    with U_ref/U_rat = 0.5, C2 = 8.0, C3 = 1.4. Reproduces Table 21 to the
    rounding for U_op/U_rat >= 0.65.

    NO CLAMP. Table 21 tabulates pi_U = 1 for U_op/U_rat <= 0.6, but that is the
    standard capping its own TABLE, not the formula: Eq (3) at r=0.6 gives
    ~1.018 and dips below 1 for r<0.5. Per the compute-and-flag policy (see
    ic.py), return the honest value; the discrete plugin FLAGS inputs below the
    tabulated floor. Never silently floor to 1.

    Args:
        u_op_over_u_rat : the ratio U_op / U_rat (dimensionless).
    """
    return _exp_or_raise(
        _TRANSISTOR_C3
        * (
            u_op_over_u_rat ** _TRANSISTOR_C2
            - _TRANSISTOR_U_REF_RATIO ** _TRANSISTOR_C2
        ),
        factor="pi_U (transistor ratio form, Eq 3, Table 20)",
        inputs=f"U_op/U_rat={u_op_over_u_rat} (overflows above 2.178)",
    )
    
    
# LED / IRED current form (Table 32): C4 = 1.4, C5 = 8.0, I_ref/I_rat = 0.5.
# Same exp-ratio SHAPE as pi_u_transistor with C4<->C3, C5<->C2 -- so Table 33
# is numerically identical to Table 31 (transistor pi_U). Distinct function,
# not aliased, so the physics reads correctly at the call site.
_LED_C4: float = 1.4
_LED_C5: float = 8.0
_LED_I_REF_RATIO: float = 0.5

def pi_i(i_op_over_i_rat: float) -> float:
    """
    Current dependence for LEDs / IREDs -- ratio form of Eq (4), Table 32:

        pi_I = exp{C4 * [ (I_op/I_rat)^C5 - (I_ref/I_rat)^C5 ]}
             = exp{1.4 * [ (I_op/I_rat)^8.0 - 0.5^8.0 ]}

    with I_ref/I_rat = 0.5, C4 = 1.4, C5 = 8.0. Reproduces Table 33 to the
    rounding for I_op/I_rat >= 0.65. Table 33 is numerically identical to
    Table 31 (transistor pi_U) because it is the same exp-ratio form with the
    same constant magnitudes.

    NO CLAMP. Table 33 caps pi_I = 1 for I_op/I_rat <= 0.6, but that is the
    standard capping its own TABLE, not the formula: Eq (4) at r=0.6 gives
    ~1.018 and dips below 1 for r<0.5. Per the compute-and-flag policy, return
    the honest value; the optoelectronic plugin FLAGS inputs below the tabulated
    floor. Never silently floor to 1.

    Args:
        i_op_over_i_rat : the ratio I_op / I_rat (dimensionless).
    """
    return _exp_or_raise(
        _LED_C4
        * (
            i_op_over_i_rat ** _LED_C5
            - _LED_I_REF_RATIO ** _LED_C5
        ),
        factor="pi_I (LED/IRED current form, Eq 4, Table 32)",
        inputs=f"I_op/I_rat={i_op_over_i_rat} (overflows above 2.178)",
    )


def pi_u_ratio(ratio: float, c2: float, c3: float, u_ref_ratio: float) -> float:
    """
    GENERALIZED voltage-dependence ratio form of Eq (3), with the constants
    passed IN rather than baked in:

        pi_U = exp{c3 * [ ratio^c2 - u_ref_ratio^c2 ]}

    Why this exists (vs the fixed pi_u_analog / pi_u_transistor): CAPACITORS
    (Table 37) give a DIFFERENT (C2, C3, U_ref/U_rat) triple PER capacitor type
    -- ~13 distinct sets (C2 from 1.0 to 1.9, C3 from 1.05 to 9.8, U_ref/U_rat
    0.5 or 0.8). So capacitor pi_U cannot be a single fixed-constant function
    the way the transistor/analog/LED forms are; the capacitor plugin looks up
    the per-type triple (CAP_PI_U) and calls this. pi_u_analog / pi_u_transistor
    are left as-is (their constants are fixed and their call sites read clearly);
    this is the parameterized sibling for families whose constants vary by row.

    NO CLAMP (compute-and-flag policy): Table 38 caps pi_U = 1 at the low end,
    but that is the standard capping its own TABLE, not the formula. Returns the
    honest Eq (3) value; the plugin flags out-of-tabulated-range inputs.

    OVERFLOW IS GUARDED (see _exp_or_raise): a ratio far above the tabulated max
    (Table 38 stops at U_op/U_rat = 1.0) drives the exponent past float range
    and now raises StressFactorDomainError instead of a bare OverflowError. Note
    this form is the LEAST fragile of the exp factors, not the most -- its
    Table 37 exponents are 1.0 to 1.9, so overflow needs a ratio of ~9.5 at the
    worst constant set (C2=1.9, C3=9.8) and ~676 at the mildest. The C=8.0 forms
    (pi_u_transistor, pi_i) overflow at 2.178. Ratios between 1.0 and the
    overflow point are still computed and flagged by the plugin.

    Args:
        ratio        : U_op / U_rat (dimensionless).
        c2, c3       : Table 37 constants for the capacitor type.
        u_ref_ratio  : U_ref / U_rat for the type (0.5 for most; 0.8 aluminium
                       electrolytic).
    """
    return _exp_or_raise(
        c3 * (ratio ** c2 - u_ref_ratio ** c2),
        factor="pi_U (capacitor ratio form, Eq 3, Table 37)",
        inputs=f"U_op/U_rat={ratio}, C2={c2}, C3={c3}",
    )


def pi_s(s: float, s_ref: float) -> float:
    """
    Switching-rate dependence factor for relays (IEC 61709 Eq 7/8, clause 16.2.2):

        pi_S = 1          for 0.01 <= S <= S_ref   (Eq 7)
        pi_S = S / S_ref  for S > S_ref            (Eq 8)
        undefined         for S < 0.01

    S is the number of operating cycles per hour; S_ref is the reference number
    of operating cycles per hour (both from the relay's data sheet / usage).
    Below 0.01 cycles/hour the standard does not define pi_S, so we RAISE rather
    than fabricate a value (fail-loud; compute-and-flag).

    NO CLAMP: above S_ref the factor rises linearly with no ceiling (the NOTE
    that pi_S "can be as much as 100" is descriptive of typical ranges, not a cap).
    """
    if s_ref <= 0:
        raise StressFactorDomainError("pi_S", f"S_ref must be > 0, got {s_ref}")
    if s < 0.01:
        raise StressFactorDomainError(
            "pi_S",
            f"switching rate S={s} cycles/hour is below 0.01; IEC 61709 does "
            f"not define pi_S in this range.",
        )
    return 1.0 if s <= s_ref else s / s_ref


def relay_stress_region(u_rat: float, i_rat: float) -> int:
    """
    Relay electrical-stress region (1-4) from the rated switching voltage U_rat
    (V) and rated current I_rat (A), per IEC 61709 Figure 2:

        Region 1:  0 <= U_rat <= 0.5   and  0 <= I_rat <= 0.1
        Region 2:       U_rat >  0.5    and  0 <= I_rat <= 0.1
        Region 3:  0 <= U_rat <= 13     and       I_rat >  0.1
        Region 4:       U_rat >  13     and       I_rat >  0.1

    Split first on current at 0.1 A (left column I<=0.1 vs right column I>0.1),
    then on voltage. The region selects which pi_ES column applies (Tables 52-54).
    U_rat and I_rat are the relay's RATED values (from its detail specification),
    not the operating point -- per clause 16.2.3 and Figure 2's axes.
    """
    if u_rat < 0 or i_rat < 0:
        raise StressFactorDomainError(
            "pi_ES (relay stress region)",
            f"U_rat and I_rat must be >= 0, got U={u_rat}, I={i_rat}",
        )
    if i_rat <= 0.1:
        return 1 if u_rat <= 0.5 else 2
    else:
        return 3 if u_rat <= 13.0 else 4
    
    
def pi_u_lamp_interp(
    ratio: float,
    points: list[tuple[float, float]],
    floor_ratio: Optional[float] = None,
    floor_value: Optional[float] = None,
) -> float:
    """
    Signal/pilot lamp voltage factor pi_U (IEC 61709 Table 61, clause 18.2.2).

    Table 61 is a DISCRETE lookup of pi_U against the voltage ratio U_op/U_rat,
    per lamp type. It is NOT an Eq-3 curve: for signal/pilot and glow lamps the
    general voltage model (Eq 3) is off by 13-33 %, so the table is authoritative
    and pi_U is read directly from it. Between tabulated ratio points we linearly
    interpolate (the table samples a continuous degradation curve); outside a
    lamp type's defined span, or across a "-" gap, we FAIL LOUD (no
    extrapolation, no fabrication).

    points     : sorted [(ratio, pi_U), ...] for this lamp type's DEFINED cells.
    floor_ratio/floor_value : the table's explicit "<= X" floor, if any (signal
                 lamps: ratio <= 0.70 -> pi_U = 0.02). None for lamp types whose
                 first defined column is a point, not a range.

    NO CLAMP: a ratio above the last defined column, below the first defined
    point (where there is no floor), or inside a gap raises -- the standard does
    not define pi_U there. Unlike the Eq-3 families this is a TABLE-domain error
    rather than a float-range one, but it is the same class of failure (no honest
    value exists) and raises the same exception.
    """
    import bisect

    if ratio <= 0:
        raise StressFactorDomainError(
            "pi_U (lamp, Table 61)",
            f"ratio U_op/U_rat must be > 0, got {ratio}",
        )

    if floor_ratio is not None and ratio <= floor_ratio:
        return floor_value

    ratios = [r for r, _ in points]
    lo, hi = ratios[0], ratios[-1]
    if ratio < lo or ratio > hi:
        raise StressFactorDomainError(
            "pi_U (lamp, Table 61)",
            f"voltage ratio {ratio:.4g} is outside the range [{lo}, {hi}] "
            f"tabulated for this lamp type (IEC 61709 Table 61); the standard "
            f"does not define pi_U there (no extrapolation).",
        )

    # exact tabulated ratio -> exact value
    for r, p in points:
        if abs(r - ratio) < 1e-12:
            return p

    # linear interpolation between adjacent DEFINED points
    i = bisect.bisect_left(ratios, ratio)
    r0, p0 = points[i - 1]
    r1, p1 = points[i]
    frac = (ratio - r0) / (r1 - r0)
    return p0 + frac * (p1 - p0)