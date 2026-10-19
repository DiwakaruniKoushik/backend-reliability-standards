"""
SN 29500-4:2004-03 operating norm (Stage 2), spec sections 5C and 5D.

Spec-driven: which factors a type gets, and their constants, come from
engine/data/sn29500 (stress_models.yaml). This module applies the SN policies
around the shared forms:
  eq. 4.1  capacitors             lambda = lambda_ref * pi_U * pi_T * pi_Q
  eq. 4.2  resistors / inductors  lambda = lambda_ref * pi_T
  eq. 4.3  other passives         lambda = lambda_ref
  eq. 4.6  intermittent operation lambda_W = lambda * pi_W   (optional, D17)
Out-of-range policy (spec 5C.4, D16): hold at SN's "<=" floors and flag;
otherwise compute and flag. Those findings, and inputs supplied but not used,
go in `warnings` (shown to the user, Q27); method notes go in `flags`. Reference reconciliation against a DIFFERENT base
standard (D19): lambda_ref' = lambda_ref / pi_T(theta_ref,base ; theta_1).

pi_W is placed IN `factors`, so core.assemble's invariant
lambda_op == lambda_ref * prod(factors) still holds.

FIXED FACTORS (F16 O3, contract in engine/types.py)
    `fixed` maps a factor key to a user-fixed value. A fixed factor the type's
    model has is placed as given, in its usual position, and the inputs only it
    reads stop being required: pi_T releases theta_op (theta_2) and the rated
    temperature check, pi_U the voltage, pi_Q the quality grade, pi_D the drift
    sensitivity, pi_W the duty cycle. pi_W belongs to every SN type (eq. 4.6
    is optional for all of them), so a fixed pi_W is always placed. A fixed
    factor the model lacks is ignored (the caller lists it as inactive). A
    computed pi_W still uses the other factors' values, fixed or not, because
    lambda in eq. 4.6 is the operating rate actually used. The reference
    reconciliation (D19) concerns lambda_ref, not the operating point, so it
    runs whether or not pi_T is fixed.
"""

from __future__ import annotations

import math
from typing import Mapping, Optional

from app.engine.core import assemble
from app.engine.data import sn29500 as sn
from app.engine.exceptions import MissingRequiredInput
from app.engine.forms import arrhenius_2ea_steps, categorical, voltage_absolute, voltage_ratio
from app.engine.standard_data import ArrheniusGroup, VoltageAbsoluteGroup
from app.engine.types import Breakdown, FamilyResult, ReferenceConditions, ThetaOpMethod

#: Canonical factor order for the `detail["model"]` audit string -- NOT
#: computation order (pi_T is computed before pi_U below, spec order Table 5
#: before Table 6/8, but the model string reads U*T*Q*D per the brief).
_FACTOR_ORDER = ("pi_U", "pi_T", "pi_Q", "pi_D")

_BASIS_TEXT = {
    "capacitor_temperature": "capacitor temperature",
    "resistor_element_temperature": "average resistor element (surface) temperature",
    "winding_temperature": "average winding temperature",
    "junction_temperature": "junction temperature",
    "virtual_junction_temperature": "virtual junction temperature",
}


def _cite(edition: str, eq: Optional[str] = None) -> str:
    """Cite a row's own SN 29500 part and edition, e.g. "SN 29500-4:2004-03".

    The Arrhenius (pi_T) and voltage-ratio (pi_U) forms are shared across
    Parts 2, 3 and 4, but the eq./Table numbers stamped on them (eq. 4.4,
    eq. 4.5, Table 5, Table 8, ...) are Part 4's own numbering. An equation
    number is only appended when `edition` IS Part 4 -- citing "eq. 4.5"
    against a Part 2 (IC) or Part 3 (discrete) row would be its own wrong
    citation, which is the bug this helper exists to prevent (spec D10/D36).
    """
    if eq and edition.startswith("SN 29500-4"):
        return f"{edition} eq. {eq}"
    return edition


def _fixed_text(key: str, value: float) -> str:
    return f"{key} = {value} (fixed by the user; the standard formula is not used)"


def _theta_policy(
    theta: float, g: ArrheniusGroup, rated_temp: Optional[float], label: str, edition: str,
) -> tuple[float, list[str]]:
    warnings: list[str] = []
    used = theta
    if g.hold_below is not None and theta < g.hold_below:
        used = g.hold_below
        warnings.append(
            f"{label} = {theta} C is below the lowest tabulated temperature; pi_T "
            f"held at {g.hold_below} C, as {edition} tabulates '<= {g.hold_below}'."
        )
    elif theta < g.min_tabulated_theta:
        warnings.append(
            f"{label} = {theta} C is below the tabulated range (from "
            f"{g.min_tabulated_theta} C); pi_T computed from {_cite(edition, '4.5')}."
        )
    if theta > g.max_tabulated_theta:
        warnings.append(
            f"{label} = {theta} C is above the highest tabulated temperature for this "
            f"type ({g.max_tabulated_theta} C); pi_T computed from {_cite(edition, '4.5')}, "
            f"which is valid only up to the rated component temperature."
        )
    if rated_temp is not None and theta > rated_temp:
        warnings.append(
            f"{label} = {theta} C exceeds the rated component temperature "
            f"({rated_temp} C): beyond the validity of {_cite(edition, '4.5')}; pi_T may "
            f"be optimistic."
        )
    return used, warnings


class SN29500OperatingNorm:
    def _pi_t(self, g: ArrheniusGroup, theta_2: float, theta_1: float) -> dict:
        s = sn.STRESS
        return arrhenius_2ea_steps(
            theta_2, theta_1, A=g.A, ea1=g.ea1, ea2=g.ea2,
            inv_k=s.inv_k, theta_u_ref=s.theta_u_ref, kelvin_offset=s.kelvin_offset,
        )

    def compute(
        self,
        *,
        component_class: str,
        technology: str,
        subtype: str,
        lambda_ref: float,
        theta_op: Optional[float],
        theta_op_method: ThetaOpMethod = "direct",
        u_op_over_u_max: Optional[float] = None,
        u_op: Optional[float] = None,
        quality_grade: Optional[str] = None,
        drift_sensitive: Optional[bool] = None,
        duty_cycle_w: Optional[float] = None,
        theta_0: Optional[float] = None,
        rated_temp: Optional[float] = None,
        base_reference: ReferenceConditions = ReferenceConditions(),
        base_is_same_standard: bool = True,
        base_norm: str = "SN29500",
        operating_norm: str = "SN29500",
        modes_norm: str = "Custom",
        fixed: Optional[Mapping[str, float]] = None,
    ) -> Breakdown:
        fixed = dict(fixed or {})
        key = (component_class, technology, subtype)
        model = sn.type_model(key)
        row = sn.base_row(key)
        if model is None or row is None:
            raise MissingRequiredInput(
                "operating_component",
                f"no SN 29500 stress model for (class={component_class!r}, "
                f"technology={technology!r}, subtype={subtype!r}). Stress models are "
                f"never inferred.",
            )
        s = sn.STRESS
        factors: dict[str, float] = {}
        flags: list[str] = []
        warnings: list[str] = []
        detail: dict = {
            "standard": "SN29500",
            "edition": row.edition,
            "type": list(key),
            "theta_basis": row.theta_basis,
        }

        # --- pi_T (eq. 4.5) -------------------------------------------------
        g_t: Optional[ArrheniusGroup] = s.pi_T[model.pi_T] if model.pi_T else None
        if g_t is not None and "pi_T" in fixed:
            factors["pi_T"] = float(fixed["pi_T"])
            detail.update(pi_T_group=model.pi_T, pi_T_formula=_fixed_text("pi_T", factors["pi_T"]),
                          pi_T_steps=[])
        elif g_t is not None:
            basis = _BASIS_TEXT.get(row.theta_basis, "component temperature")
            if theta_op is None:
                raise MissingRequiredInput(
                    "theta_op",
                    f"{_cite(row.edition, '4.5')} needs the actual {basis} (theta_2).",
                )
            used, t_warnings = _theta_policy(theta_op, g_t, rated_temp, "theta_2", row.edition)
            warnings.extend(t_warnings)
            steps = self._pi_t(g_t, used, row.theta_1)
            factors["pi_T"] = steps["pi_T"]
            ea2_txt = "single energy" if g_t.ea2 is None else f"Ea2={g_t.ea2} eV"
            detail.update(
                pi_T_group=model.pi_T, A=g_t.A, ea1=g_t.ea1, ea2=g_t.ea2,
                theta_2_used=used,
                pi_T_formula=(
                    f"pi_T = [A*exp(Ea1*z)+(1-A)*exp(Ea2*z)] / [A*exp(Ea1*z_ref)+"
                    f"(1-A)*exp(Ea2*z_ref)]  ({_cite(row.edition, '4.5')}; A={g_t.A}, "
                    f"Ea1={g_t.ea1} eV, {ea2_txt}; T_U,ref={s.theta_u_ref + s.kelvin_offset:.0f} K, "
                    f"{s.inv_k:.0f} 1/eV)"
                ),
                pi_T_steps=[
                    {"label": "z", "expr": f"{s.inv_k:.0f}*(1/{s.theta_u_ref + s.kelvin_offset:.0f} - 1/{steps['t_2_K']:.2f})", "value": steps["z"]},
                    {"label": "z_ref", "expr": f"{s.inv_k:.0f}*(1/{s.theta_u_ref + s.kelvin_offset:.0f} - 1/{steps['t_1_K']:.2f})", "value": steps["z_ref"]},
                    {"label": "pi_T", "expr": "numerator / denominator", "value": steps["pi_T"]},
                ],
            )
        elif theta_op is not None:
            warnings.append(
                f"theta_op was supplied but is not used: {_cite(row.edition, '4.3')} gives "
                f"this type no temperature dependence."
            )

        # --- pi_U (eq. 4.4, or eq. 4.5/4.6 absolute-voltage groups) ---------
        if model.pi_U is not None:
            g_u = s.pi_U[model.pi_U]
            if "pi_U" in fixed:
                factors["pi_U"] = float(fixed["pi_U"])
                detail.update(
                    pi_U_group=model.pi_U,
                    pi_u_form=("voltage_absolute" if isinstance(g_u, VoltageAbsoluteGroup)
                               else "voltage_ratio"),
                    pi_U_formula=_fixed_text("pi_U", factors["pi_U"]), pi_U_steps=[],
                )
            elif isinstance(g_u, VoltageAbsoluteGroup):
                if u_op is None:
                    raise MissingRequiredInput(
                        "voltage.u_op",
                        "SN 29500-2 needs the operating supply voltage U (volts), "
                        "not a ratio, for this type's pi_U model.",
                    )
                u_used = u_op
                if g_u.hold_below is not None and u_used < g_u.hold_below:
                    warnings.append(
                        f"U = {u_used} V is below the lowest tabulated voltage; pi_U "
                        f"held at U = {g_u.hold_below} V, as SN 29500-2 tabulates "
                        f"'<= {g_u.hold_below}' V."
                    )
                    u_used = g_u.hold_below
                pi_u = voltage_absolute(u_used, c1=g_u.c1, c2=g_u.c2, u_ref=g_u.u_ref,
                                        label="SN 29500-2")
                factors["pi_U"] = pi_u
                detail.update(
                    pi_U_group=model.pi_U, pi_u_form="voltage_absolute",
                    C1=g_u.c1, C2=g_u.c2, U_ref=g_u.u_ref, u_used=u_used,
                    pi_U_formula=(
                        f"pi_U = exp[{g_u.c1} * (U^{g_u.c2} - {g_u.u_ref}^{g_u.c2})]  "
                        f"(SN 29500-2, group '{model.pi_U}')"
                    ),
                    pi_U_steps=[{
                        "label": "pi_U",
                        "expr": f"exp[{g_u.c1} * ({u_used}^{g_u.c2} - {g_u.u_ref}^{g_u.c2})]",
                        "value": pi_u,
                    }],
                )
            else:
                if u_op_over_u_max is None:
                    raise MissingRequiredInput(
                        "voltage.u_op_over_u_rat",
                        f"{_cite(row.edition, '4.4')} needs the voltage ratio U/U_max "
                        f"(operating voltage over maximum permissible operating voltage).",
                    )
                ratio = u_op_over_u_max
                if g_u.hold_below is not None and ratio < g_u.hold_below:
                    warnings.append(
                        f"U/U_max = {ratio} is below the lowest tabulated ratio; pi_U held "
                        f"at U/U_max = {g_u.hold_below}, as {row.edition} tabulates "
                        f"'<= {g_u.hold_below}'."
                    )
                    ratio = g_u.hold_below
                if ratio > 1.0:
                    warnings.append(
                        f"U/U_max = {ratio} exceeds 1: the component is operated above its "
                        f"maximum permissible voltage; pi_U is extrapolated beyond the "
                        f"tabulated range."
                    )
                pi_u = voltage_ratio(ratio, c2=g_u.c2, c3=g_u.c3,
                                     u_ref_ratio=g_u.u_ref_over_u_max, label=_cite(row.edition, "4.4"))
                factors["pi_U"] = pi_u
                detail.update(
                    pi_U_group=model.pi_U, pi_u_form="voltage_ratio", C2=g_u.c2, C3=g_u.c3,
                    u_ref_over_u_max=g_u.u_ref_over_u_max, ratio_used=ratio,
                    pi_U_formula=(
                        f"pi_U = exp[{g_u.c3} * ((U/U_max)^{g_u.c2} - {g_u.u_ref_over_u_max}^{g_u.c2})]  "
                        f"({_cite(row.edition, '4.4')}, group '{model.pi_U}')"
                    ),
                    pi_U_steps=[{
                        "label": "pi_U",
                        "expr": f"exp[{g_u.c3} * ({ratio}^{g_u.c2} - {g_u.u_ref_over_u_max}^{g_u.c2})]",
                        "value": pi_u,
                    }],
                )
        else:
            detail.setdefault("pi_u_form", "none")

        # --- pi_Q (Table 9) -------------------------------------------------
        if model.pi_Q is not None and "pi_Q" in fixed:
            factors["pi_Q"] = float(fixed["pi_Q"])
        elif model.pi_Q is not None:
            g_q = s.pi_Q[model.pi_Q]
            factors["pi_Q"] = categorical(quality_grade, values=g_q.values,
                                          input_name="quality_grade",
                                          label="SN 29500-4 Table 9 (pi_Q)")
            detail["quality_grade"] = quality_grade
        elif quality_grade is not None:
            warnings.append("quality_grade ignored: SN 29500-4 applies pi_Q to capacitors only.")

        # --- pi_D (SN 29500-3 eq. 4.3 / SN 29500-2, drift sensitivity, D35) -
        if model.pi_D is not None and "pi_D" in fixed:
            factors["pi_D"] = float(fixed["pi_D"])
        elif model.pi_D is not None:
            if drift_sensitive is None:
                raise MissingRequiredInput(
                    "drift_sensitive",
                    f"this type's model applies pi_D ({model.pi_D!r}); drift "
                    f"sensitivity (yes/no) is required and is never defaulted.",
                )
            factors["pi_D"] = 2.0 if drift_sensitive else 1.0
            detail["drift_sensitive"] = drift_sensitive
        elif drift_sensitive is not None:
            warnings.append("drift_sensitive ignored: this type's model has no pi_D factor.")

        applied = [f for f in _FACTOR_ORDER if f in factors]
        detail["model"] = "*".join(applied)
        if not applied:
            flags.append("SN 29500: lambda = lambda_ref (no stress factors).")

        # --- reference reconciliation (D19) ---------------------------------
        lam_ref = lambda_ref
        if not base_is_same_standard and base_reference.theta_ref is not None:
            if g_t is None:
                flags.append(
                    f"The base standard states a reference temperature, but {row.edition} "
                    f"gives this type no temperature dependence; no conversion needed."
                )
            elif base_reference.theta_ref == row.theta_1:
                flags.append(
                    f"Reference temperatures agree (base theta_ref = SN theta_1 = "
                    f"{row.theta_1} C); lambda_ref used as given."
                )
            else:
                conv = self._pi_t(g_t, base_reference.theta_ref, row.theta_1)["pi_T"]
                lam_ref = lambda_ref / conv
                detail["reference_conversion"] = {
                    "from_theta_ref": base_reference.theta_ref,
                    "to_theta_ref": row.theta_1,
                    "pi_T": conv,
                    "lambda_ref_in": lambda_ref,
                    "lambda_ref_out": lam_ref,
                }
                flags.append(
                    f"lambda_ref re-expressed from the base standard's theta_ref "
                    f"{base_reference.theta_ref} C to SN theta_1 {row.theta_1} C: "
                    f"{lambda_ref} / pi_T({base_reference.theta_ref}) = {lam_ref} FIT."
                )

        # --- pi_W intermittent operation (eq. 4.6, D17) ---------------------
        if "pi_W" in fixed:
            factors["pi_W"] = float(fixed["pi_W"])
            detail["duty_cycle"] = {"pi_W": factors["pi_W"],
                                    "pi_W_formula": _fixed_text("pi_W", factors["pi_W"])}
        elif duty_cycle_w is not None and duty_cycle_w < 1.0:
            if g_t is not None:
                if theta_0 is None:
                    raise MissingRequiredInput(
                        "duty_cycle.theta_0",
                        f"intermittent operation ({_cite(row.edition, '4.6')}) needs the "
                        f"wait-state component temperature theta_0.",
                    )
                used0, t0_warnings = _theta_policy(theta_0, g_t, None, "theta_0", row.edition)
                warnings.extend(t0_warnings)
                pi_t_0 = self._pi_t(g_t, used0, row.theta_1)["pi_T"]
            else:
                pi_t_0 = 1.0
            # lambda_0 / lambda == pi_T(theta_0) / prod(factors): lambda_ref cancels,
            # so a zero lambda_ref cannot divide by zero.
            ratio_0 = pi_t_0 / math.prod(factors.values())
            pi_w = duty_cycle_w + model.r * ratio_0 * (1.0 - duty_cycle_w)
            factors["pi_W"] = pi_w
            detail["duty_cycle"] = {
                "W": duty_cycle_w, "theta_0": theta_0, "R": model.r,
                "lambda_0_over_lambda": ratio_0, "pi_W": pi_w,
            }
            flags.append(
                f"Intermittent operation ({_cite(row.edition, '4.6')}): pi_W = "
                f"{duty_cycle_w} + {model.r} * {ratio_0:.6g} * (1 - {duty_cycle_w}) = "
                f"{pi_w:.6g}."
            )

        return assemble(
            lambda_ref=lam_ref,
            family_result=FamilyResult(factors=factors, detail=detail, flags=flags,
                                       warnings=warnings),
            theta_op=theta_op if theta_op is not None else 0.0,
            theta_op_method=theta_op_method,
            theta_ref=row.theta_1 if row.theta_1 is not None else 0.0,
            theta_ref_method="table",
            base_norm=base_norm,
            operating_norm=operating_norm,
            modes_norm=modes_norm,
        )
