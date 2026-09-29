# app/standards/inputs.py
"""Request -> primitive helpers shared by operating adapters. Moved verbatim
from FailureRateService so every operating standard collapses inputs the same
way (the only arithmetic here is Eq 11 / Eq 24 / Eq 27, family-agnostic)."""

from __future__ import annotations

from typing import Optional

from app.engine.stress_factors import theta_op_from
from app.engine.types import ThetaOpMethod


def collapse_theta_op(req) -> tuple[Optional[float], ThetaOpMethod]:
    top = req.theta_op
    if top is None:
        return None, "direct"
    if top.method == "direct":
        return top.theta_op, "direct"
    if top.method == "computed":
        return theta_op_from(top.theta_amb, top.p_op, top.r_th_amb), "computed"
    if top.method == "delta_t":   # theta_op = theta_amb + delta_T (Eq 24, capacitors)
        return top.theta_amb + top.delta_t, "delta_t"
    if top.method == "derating":   # SN 29500-4 4.2, feature 10 D13
        return top.theta_amb + (top.theta_max - top.theta_br) * (top.p_op / top.p_rat), "derating"
    # "resistor_computed" -- Eq 27: delta_T = (theta_max - 40)*(P_op/P_rat)
    delta_t = (top.theta_max - 40.0) * (top.p_op / top.p_rat)
    return top.theta_amb + delta_t, "resistor_computed"


def resolve_voltage(req) -> tuple[Optional[float], Optional[float]]:
    """(u_op, U_op/U_rat). The ratio is derived from u_op / u_rat when only the
    two voltages are given (lamps) -- family-blind, unchanged from before."""
    voltage = req.voltage
    u_op = getattr(voltage, "u_op", None) if voltage else None
    ratio = getattr(voltage, "u_op_over_u_rat", None) if voltage else None
    u_rat = getattr(voltage, "u_rat", None) if voltage else None
    if ratio is None and u_op is not None and u_rat is not None and u_rat > 0:
        ratio = u_op / u_rat
    return u_op, ratio
