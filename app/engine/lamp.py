# app/engine/lamp.py
"""
Signal and pilot lamps family plugin for IEC 61709:2017 -- clause 18,
Tables 60-61. Simple structure: ONE stress factor.

    lambda = lambda_ref * pi_U           (Eq 36)

  - pi_U : voltage-dependence factor -- a DISCRETE TABLE (Table 61) read against
           the voltage ratio U_op/U_rat, per lamp type. Between tabulated ratio
           points we linearly interpolate; outside a lamp type's defined span we
           fail loud.

WHY THE TABLE, NOT THE FORMULA: clause 5.2.2 gives a general voltage model
(Eq 3, pi_u_ratio). We fit Eq 3 to Table 61 and it does NOT reproduce it: for
signal/pilot lamps the best fit is ~33 % off at the extremes (predicts 22.5 vs
the table's 17.0 at ratio 1.30), and glow lamps ~13 % off. Halogen and high-
voltage-traffic lamps happen to fit Eq 3 well, but signal and glow do not, so
Table 61 is authoritative for ALL lamp types and pi_U is read from it directly.
There is NO pi_T for lamps (Eq 36 has no temperature term; Table 60's theta_ref
is unused).

LAMP TYPES (taxonomy leaves), from Table 61:
  - incandescent_signal    : signal/pilot, railway-signalling, low-voltage
                             traffic-light lamps. Defined 0.70..1.30, with an
                             explicit "<= 0.70" floor of pi_U = 0.02.
  - halogen                : incandescent halogen. Defined 0.95..1.10 only.
  - incandescent_hv_traffic: high-voltage traffic-light lamps. 0.95..1.10 only.
  - glow                   : glow lamps (with necessary series resistance).
                             Defined 0.90..1.15.

FAIL LOUD: a ratio above a lamp's last defined column, below its first defined
point (where there is no floor), or inside a "-" gap raises MissingRequiredInput
-- the standard does not define pi_U there (no extrapolation, no fabrication).

INPUT (via ctx.u_op_over_u_rat): the voltage ratio U_op / U_rat. The user enters
U_op and U_rat separately; the service computes the ratio (as it does for other
ratio-based pi_U families) and threads it here.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from app.engine.exceptions import MissingRequiredInput
from app.engine.stress_factors import pi_u_lamp_interp
from app.engine.types import FamilyResult

# --- Table 61: pi_U defined points per lamp type ----------------------------
# Sorted [(U_op/U_rat, pi_U), ...] for the DEFINED cells only ("-" omitted).
# Verified against Table 61 (exact-column values reproduced; see test_lamp).
_LAMP_PI_U = {
    "incandescent_signal": [
        (0.70, 0.02), (0.80, 0.10), (0.85, 0.20), (0.90, 0.30), (0.95, 0.60),
        (1.00, 1.00), (1.05, 1.70), (1.10, 3.00), (1.15, 4.50), (1.20, 7.00), (1.30, 17.00),
    ],
    "halogen": [
        (0.95, 0.60), (1.00, 1.00), (1.05, 1.70), (1.10, 3.00),
    ],
    "incandescent_hv_traffic": [
        (0.95, 0.60), (1.00, 1.00), (1.05, 2.00), (1.10, 4.00),
    ],
    "glow": [
        (0.90, 0.50), (0.95, 0.70), (1.00, 1.00), (1.05, 1.30), (1.10, 1.60), (1.15, 2.00),
    ],
}

# Explicit "<= X" floors from Table 61 (only signal lamps have one).
_LAMP_FLOOR = {
    "incandescent_signal": (0.70, 0.02),
}


@dataclass(frozen=True)
class LampConditions:
    lamp_type: str                  # incandescent_signal | halogen | incandescent_hv_traffic | glow
    theta_op: float                 # recorded for the audit only (no pi_T)
    theta_ref: float
    u_op_over_u_rat: Optional[float] = None


def build_conditions(row: dict, ctx: "OperatingInputs") -> LampConditions:
    """Flatten a resolved lamp row + the voltage ratio. theta_op/theta_ref are
    recorded but unused (Eq 36 has no pi_T)."""
    return LampConditions(
        lamp_type=row["lamp_type"],
        theta_op=ctx.theta_op,
        theta_ref=ctx.theta_ref,
        u_op_over_u_rat=ctx.u_op_over_u_rat,
    )


def evaluate(conditions: LampConditions) -> FamilyResult:
    """lambda = lambda_ref * pi_U, pi_U from Table 61 (interpolated)."""
    lamp_type = conditions.lamp_type
    if lamp_type not in _LAMP_PI_U:
        raise MissingRequiredInput(
            "lamp_type",
            f"unknown lamp type {lamp_type!r}; expected one of "
            f"{sorted(_LAMP_PI_U)}.",
        )

    ratio = conditions.u_op_over_u_rat
    if ratio is None:
        raise MissingRequiredInput(
            "u_op_over_u_rat",
            "signal/pilot lamp pi_U requires the voltage ratio U_op/U_rat "
            "(enter operating and rated voltage).",
        )

    points = _LAMP_PI_U[lamp_type]
    floor = _LAMP_FLOOR.get(lamp_type)
    floor_ratio, floor_value = floor if floor else (None, None)

    try:
        pi_u_value = pi_u_lamp_interp(ratio, points, floor_ratio, floor_value)
    except ValueError as e:
        # Out of the lamp's defined range -> fail loud with a clear message.
        raise MissingRequiredInput("pi_U", str(e))

    factors = {"pi_U": pi_u_value}

    lo, hi = points[0][0], points[-1][0]
    detail = {
        "lamp_type": lamp_type,
        "u_op_over_u_rat": ratio,
        "pi_U_source": {
            "table": "61",
            "defined_range": [lo, hi],
            "floor": {"ratio": floor_ratio, "pi_U": floor_value} if floor else None,
            "method": "linear interpolation between tabulated ratio points",
        },
        "pi_T_formula": "n/a (lamps use pi_U only; Eq 36 has no pi_T)",
        "pi_U_formula": (
            "Table 61 lookup (interpolated); Eq 3 does not reproduce Table 61 "
            "for signal/glow lamps, so the table is authoritative"
        ),
        "pi_T_steps": [],
        "pi_U_steps": [
            {"label": "U_op/U_rat", "expr": "operating / rated voltage", "value": ratio},
            {"label": "pi_U", "expr": f"Table 61 [{lamp_type}] interpolated", "value": pi_u_value},
        ],
    }

    return FamilyResult(factors=factors, detail=detail, flags=[])