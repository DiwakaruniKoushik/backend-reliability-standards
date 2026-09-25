# app/standards/factor_models.py
"""
Read-only descriptions of each part type's acceleration-factor model, for the
acceleration step's "From the standard" column (feature 7, D2).

Every number is read from the SAME tables the engine computes with -- SN 29500's
stress_models.yaml (via `sn.STRESS`) and the IEC 61709 family constant tables --
so a description can never disagree with a result, and no constant is typed
twice. Nothing here evaluates a factor: a description says what a type's model
is made of (reference conditions, constants, floors, the symbolic formula).

`describe(operating_norm, triple)` returns a dict shaped like
app.models.factor_model.FactorModelOut, or None when the norm has no factor
model (Custom) or the triple is unknown to it.
"""

from __future__ import annotations

from typing import Optional

from app.engine import stress_factors as sf
from app.engine.constants import BOLTZMANN_EV, T0_KELVIN
from app.engine.data import sn29500 as sn
from app.engine.families import (
    capacitor, discrete_semi, ic, inductor, lamp, optoelectronic, relay, resistor,
)
from app.engine.standard_data import VoltageAbsoluteGroup
from app.engine.taxonomy import lookup as iec_lookup
from app.standards.sn29500_taxonomy import _BASIS_LABEL

Triple = tuple[str, str, str]

#: Operating norms that have a factor model to describe.
SUPPORTED = ("SN29500", "IEC61709")

SYMBOL = {
    "pi_T": "π_T", "pi_U": "π_U", "pi_I": "π_I", "pi_Q": "π_Q", "pi_D": "π_D",
    "pi_ES": "π_ES", "pi_S": "π_S", "pi_W": "π_W",
}

# SN's reference-temperature symbol per basis (the theta_2 symbols live in
# sn29500_taxonomy._THETA2_SYMBOL).
_THETA1_SYMBOL = {
    "capacitor_temperature": "θ₁",
    "resistor_element_temperature": "θ₁",
    "winding_temperature": "θ₁",
    "junction_temperature": "θ_j,1",
    "virtual_junction_temperature": "θ_vj,1",
}

_TWO_EA = ("π_T = [A·e^(Ea₁·z) + (1−A)·e^(Ea₂·z)] / "
           "[A·e^(Ea₁·z_ref) + (1−A)·e^(Ea₂·z_ref)]")
_ONE_EA = "π_T = e^(Ea·(z − z_ref))"


def _fmt(v: float) -> str:
    """Shortest faithful text for a table constant: 0.999, 1.59, 313, 11605."""
    return f"{v:g}"


def _ref(label: str, value: str) -> dict:
    return {"label": label, "value": value}


def _factor(key: str, title: str, subtitle: str, reference: list[dict], formula: str,
            *, auto: bool = False, optional: bool = False) -> dict:
    return {"key": key, "symbol": SYMBOL[key], "title": title, "subtitle": subtitle,
            "reference": reference, "formula": formula, "auto": auto, "optional": optional}


def _model(triple: Triple, factors: list[dict], note: Optional[str] = None) -> dict:
    symbols = [SYMBOL[f["key"]] for f in factors if not f["optional"]]
    cc, tech, st = triple
    return {
        "component_class": cc, "technology": tech, "subtype": st, "found": True,
        "equation": "λ_op = λ_ref" + "".join(f" · {s}" for s in symbols),
        "note": note, "factors": factors,
    }


def _arrhenius_refs(a: float, ea1: float, ea2: Optional[float]) -> list[dict]:
    if ea2 is None:
        return [_ref("Model", "one activation energy"), _ref("Ea", f"{_fmt(ea1)} eV")]
    return [_ref("Model", "two activation energies"),
            _ref("A · Ea₁ · Ea₂", f"{_fmt(a)} · {_fmt(ea1)} eV · {_fmt(ea2)} eV")]


# --- SN 29500 ------------------------------------------------------------------

def _sn_model(key: Triple) -> Optional[dict]:
    row, model = sn.base_row(key), sn.type_model(key)
    if row is None or model is None:
        return None
    s = sn.STRESS
    factors: list[dict] = []

    if model.pi_T:
        g = s.pi_T[model.pi_T]
        basis = _BASIS_LABEL.get(row.theta_basis, "Component temperature")
        sym = _THETA1_SYMBOL.get(row.theta_basis, "θ₁")
        t_ref = s.theta_u_ref + s.kelvin_offset
        refs = [_ref(f"Reference {sym}", f"{_fmt(row.theta_1)} °C"),
                *_arrhenius_refs(g.A, g.ea1, g.ea2),
                _ref("Tabulated range",
                     f"{_fmt(g.min_tabulated_theta)} – {_fmt(g.max_tabulated_theta)} °C")]
        if g.hold_below is not None:
            refs.append(_ref(f"Below {_fmt(g.hold_below)} °C", f"held at {_fmt(g.hold_below)} °C"))
        refs.append(_ref("T_U,ref · 1/k", f"{_fmt(t_ref)} K · {_fmt(s.inv_k)} 1/eV"))
        formula = ((_ONE_EA if g.ea2 is None else _TWO_EA)
                   + f", z = {_fmt(s.inv_k)}·(1/{_fmt(t_ref)} − 1/T)")
        factors.append(_factor(
            "pi_T", "Temperature",
            f"{basis} against the reference {sym} = {_fmt(row.theta_1)} °C", refs, formula))

    if model.pi_U:
        g = s.pi_U[model.pi_U]
        if isinstance(g, VoltageAbsoluteGroup):
            refs = [_ref("U_ref", f"{_fmt(g.u_ref)} V"),
                    _ref("C₁ · C₂", f"{_fmt(g.c1)} · {_fmt(g.c2)}")]
            if g.hold_below is not None:
                refs.append(_ref(f"Below {_fmt(g.hold_below)} V", f"held at {_fmt(g.hold_below)} V"))
            factors.append(_factor(
                "pi_U", "Supply voltage",
                f"absolute supply voltage against U_ref = {_fmt(g.u_ref)} V",
                refs, "π_U = exp[C₁·(U^C₂ − U_ref^C₂)]"))
        else:
            refs = [_ref("Reference U_ref / U_max", _fmt(g.u_ref_over_u_max)),
                    _ref("C₂ · C₃", f"{_fmt(g.c2)} · {_fmt(g.c3)}")]
            if g.hold_below is not None:
                refs.append(_ref(f"Below {_fmt(g.hold_below)}", f"held at {_fmt(g.hold_below)}"))
            factors.append(_factor(
                "pi_U", "Voltage",
                f"operating voltage against U_ref / U_max = {_fmt(g.u_ref_over_u_max)}",
                refs, "π_U = exp[C₃·((U/U_max)^C₂ − (U_ref/U_max)^C₂)]"))

    if model.pi_Q:
        values = s.pi_Q[model.pi_Q].values
        refs = [_ref(grade, f"π_Q = {_fmt(v)}") for grade, v in values.items()]
        refs.append(_ref("Source", "SN 29500-4 Table 9"))
        factors.append(_factor(
            "pi_Q", "Quality grade", "long life / encapsulated (LL) or general purpose (GP)",
            refs, "π_Q = table value for the grade"))

    if model.pi_D:
        values = s.pi_D[model.pi_D].values
        factors.append(_factor(
            "pi_D", "Drift sensitivity", "is the circuit sensitive to this part's parameter drift?",
            [_ref("Not drift-sensitive", f"π_D = {_fmt(values['no'])}"),
             _ref("Drift-sensitive", f"π_D = {_fmt(values['yes'])}")],
            "π_D = table value for the choice"))

    note = None if factors else "SN 29500 gives this type no stress factors: λ_op = λ_ref."
    # pi_W (eq. 4.6) is optional for every SN type: it applies only when the
    # user says the part is switched off part of the time. lambda and lambda_0
    # are spelled out for THIS type: lambda is the operating rate from the
    # factors above; lambda_0 is the rate at the wait-state temperature theta_0.
    lam = "λ_ref" + "".join(f" · {SYMBOL[f['key']]}" for f in factors)
    lam_0 = "λ_ref · π_T(θ₀)" if model.pi_T else "λ_ref"
    factors.append(_factor(
        "pi_W", "Intermittent operation", "optional · continuous operation unless set",
        [_ref("λ (operating)", lam), _ref("λ₀ (wait state, θ₀)", lam_0),
         _ref("R (this type)", _fmt(model.r))],
        "π_W = W + R·(λ₀/λ)·(1 − W)", optional=True))
    return _model(key, factors, note)


# --- IEC 61709 -------------------------------------------------------------------

_NO_MODEL_NOTE = {
    "microwave": "IEC 61709 §12.2 gives this type no stress model: λ_op = λ_ref.",
    "other_passive": "IEC 61709 §13.2 gives this type no stress model: λ_op = λ_ref.",
    "electrical_connection": "IEC 61709 §14.2 gives this type no stress model: λ_op = λ_ref.",
    "connector": "IEC 61709 §15.2 gives this type no stress model: λ_op = λ_ref.",
    "energy_device": ("IEC 61709 has no stress model for this part: λ_op = λ_ref "
                      "(the base rate is carried through unchanged)."),
}
_WARNED = "computed, with a warning"
_RELAY_TABLE = {"low_current": "Table 52", "general_purpose": "Table 53", "automotive": "Table 54"}
_SWITCH_TABLE = {"light_current": "Table 58", "higher_load": "Table 59"}


def _label(key: str) -> str:
    return key.replace("_", " ")


def _theta_ref_text(theta_ref: Optional[float]) -> str:
    return (f"{_fmt(theta_ref)} °C" if theta_ref is not None
            else "none — consult the manufacturer, or use Custom")


def _k0_ref() -> dict:
    return _ref("T₀ · k₀", f"{_fmt(T0_KELVIN)} K · {_fmt(BOLTZMANN_EV)} eV/K")


def _iec_formula(ea2: Optional[float]) -> str:
    return (_ONE_EA if ea2 is None else _TWO_EA) + f", z = (1/k₀)·(1/{_fmt(T0_KELVIN)} − 1/T)"


def _iec_pi_t(a: float, ea1: float, ea2: Optional[float], theta_ref: Optional[float]) -> dict:
    subtitle = (f"θ_op against θ_ref = {_fmt(theta_ref)} °C" if theta_ref is not None
                else "θ_op against a custom θ_ref")
    refs = [_ref("θ_ref (table)", _theta_ref_text(theta_ref)),
            *_arrhenius_refs(a, ea1, ea2), _k0_ref()]
    return _factor("pi_T", "Temperature", subtitle, refs, _iec_formula(ea2))


def _iec_ratio_u(u_ref: float, c2: float, c3: float, floor: float) -> dict:
    return _factor(
        "pi_U", "Voltage", f"operating voltage against U_ref / U_rat = {_fmt(u_ref)}",
        [_ref("U_ref / U_rat", _fmt(u_ref)), _ref("C₂ · C₃", f"{_fmt(c2)} · {_fmt(c3)}"),
         _ref(f"Below {_fmt(floor)}", _WARNED)],
        "π_U = exp[C₃·((U_op/U_rat)^C₂ − (U_ref/U_rat)^C₂)]")


def _iec_model(key: Triple) -> Optional[dict]:
    row = iec_lookup(*key)
    if row is None:
        return None
    fam = row["family"]
    if fam in _NO_MODEL_NOTE:
        return _model(key, [], _NO_MODEL_NOTE[fam])
    cs = row.get("constant_set")
    theta_ref = row.get("theta_ref")
    vkind = (row.get("voltage_spec") or {}).get("kind")
    ikind = (row.get("current_spec") or {}).get("kind")
    factors: list[dict] = []

    if fam == "ic":
        factors.append(_iec_pi_t(*ic.IC_CONSTANTS[cs], theta_ref))
        if vkind == "absolute":
            factors.append(_factor(
                "pi_U", "Supply voltage",
                f"absolute supply voltage against U_ref = {_fmt(sf._CMOS_U_REF)} V",
                [_ref("U_ref", f"{_fmt(sf._CMOS_U_REF)} V"),
                 _ref("C₁ · C₂", f"{_fmt(sf._CMOS_C1)} · {_fmt(sf._CMOS_C2)}"),
                 _ref(f"Below {_fmt(ic._CMOS_U_OP_FLOOR)} V", _WARNED)],
                "π_U = exp[C₁·(U_op^C₂ − U_ref^C₂)]"))
        elif vkind == "ratio":
            factors.append(_iec_ratio_u(sf._ANALOG_U_REF_RATIO, sf._ANALOG_C2,
                                        sf._ANALOG_C3, ic._ANALOG_RATIO_FLOOR))
    elif fam == "discrete_semi":
        factors.append(_iec_pi_t(*discrete_semi.DISCRETE_CONSTANTS[cs], theta_ref))
        if vkind == "ratio_transistor":
            factors.append(_iec_ratio_u(sf._TRANSISTOR_U_REF_RATIO, sf._TRANSISTOR_C2,
                                        sf._TRANSISTOR_C3, discrete_semi._TRANSISTOR_RATIO_FLOOR))
    elif fam == "capacitor":
        factors.append(_iec_pi_t(*capacitor.CAP_PI_T[cs], theta_ref))
        if vkind == "ratio_cap" and cs in capacitor.CAP_PI_U:
            c2, c3, u_ref = capacitor.CAP_PI_U[cs]
            factors.append(_iec_ratio_u(u_ref, c2, c3, capacitor._PI_U_FLOOR))
    elif fam == "resistor":
        factors.append(_iec_pi_t(resistor._RESISTOR_A, resistor._RESISTOR_EA1,
                                 resistor._RESISTOR_EA2, theta_ref))
    elif fam == "inductor":
        factors.append(_iec_pi_t(inductor._INDUCTOR_A, inductor._INDUCTOR_EA1,
                                 inductor._INDUCTOR_EA2, theta_ref))
    elif fam == "optoelectronic":
        if cs is None:
            return _model(key, [], "IEC 61709 Eq (20): a passive optical component has no "
                                   "temperature or stress dependence: λ_op = λ_ref.")
        factors.append(_iec_pi_t(1.0, optoelectronic.OPTO_EA1[cs], None, theta_ref))
        if vkind == "ratio_transistor":
            factors.append(_iec_ratio_u(sf._TRANSISTOR_U_REF_RATIO, sf._TRANSISTOR_C2,
                                        sf._TRANSISTOR_C3, optoelectronic._RATIO_FLOOR))
        if ikind == "ratio_led":
            factors.append(_factor(
                "pi_I", "Current",
                f"operating current against I_ref / I_rat = {_fmt(sf._LED_I_REF_RATIO)}",
                [_ref("I_ref / I_rat", _fmt(sf._LED_I_REF_RATIO)),
                 _ref("C₄ · C₅", f"{_fmt(sf._LED_C4)} · {_fmt(sf._LED_C5)}"),
                 _ref(f"Below {_fmt(optoelectronic._RATIO_FLOOR)}", _WARNED)],
                "π_I = exp[C₄·((I_op/I_rat)^C₅ − (I_ref/I_rat)^C₅)]"))
    elif fam == "lamp":
        lamp_type = row["lamp_type"]
        points = lamp._LAMP_PI_U[lamp_type]
        refs = [_ref("Table 61", " · ".join(f"{_fmt(r)}→{_fmt(p)}" for r, p in points))]
        floor = lamp._LAMP_FLOOR.get(lamp_type)
        if floor is not None:
            refs.append(_ref(f"At or below {_fmt(floor[0])}", f"π_U = {_fmt(floor[1])}"))
        factors.append(_factor("pi_U", "Voltage", "U_op / U_rat, interpolated in Table 61",
                               refs, "π_U = Table 61 at U_op / U_rat (linear between points)"))
    elif fam == "relay":
        cls = row["relay_class"]
        a_p, ea_p, _ = relay.RELAY_PI_T["plastic"]
        a_m, ea1_m, ea2_m = relay.RELAY_PI_T["metal_glass_ceramic"]
        factors.append(_factor(
            "pi_T", "Temperature", "ambient temperature θ_amb (entered as θ_op), Table 56",
            [_ref("θ_ref (table)", _theta_ref_text(theta_ref)),
             _ref("Plastic construction", f"A {_fmt(a_p)} · Ea {_fmt(ea_p)} eV"),
             _ref("Metal / glass / ceramic",
                  f"A {_fmt(a_m)} · Ea₁ {_fmt(ea1_m)} eV · Ea₂ {_fmt(ea2_m)} eV"),
             _k0_ref()],
            _TWO_EA + ", constants by supporting construction"))
        factors.append(_factor(
            "pi_ES", "Electrical stress",
            "stress region from the rated U / I (Figure 2) and the load type",
            [_ref("Relay class", _label(cls)),
             _ref("Stress region", "1–4, from U_rat and I_rat (Figure 2)"),
             _ref("Lookup", _RELAY_TABLE[cls])],
            "π_ES = table value for the region and load type"))
        factors.append(_factor(
            "pi_S", "Switching rate", "operating cycles per hour against S_ref",
            [_ref("S ≤ S_ref", "π_S = 1 (Eq 7)"), _ref("S > S_ref", "π_S = S / S_ref (Eq 8)")],
            "π_S = 1 for S ≤ S_ref, otherwise S / S_ref"))
    elif fam == "switch":
        cat = row["switch_category"]
        if cat == "dip_fix_coding_foil":
            factors.append(_factor(
                "pi_ES", "Electrical stress",
                "π_ES = 1 for dip-fix / coding switches / foil push-buttons (§17.2.2 a)",
                [_ref("Value", "π_ES = 1")], "π_ES = 1", auto=True))
        else:
            factors.append(_factor(
                "pi_ES", "Electrical stress",
                "stress region from the rated U / I (Figure 3) and the load type",
                [_ref("Category", _label(cat)),
                 _ref("Stress region", "1–4, from U_rat and I_rat (Figure 3)"),
                 _ref("Lookup", _SWITCH_TABLE[cat])],
                "π_ES = table value for the region and load type"))
    else:
        return _model(key, [], f"No factor model is described for the {fam!r} family.")
    return _model(key, factors)


def describe(operating_norm: str, triple) -> Optional[dict]:
    """The factor model of one part type under an operating norm, or None."""
    key = tuple(triple)
    if operating_norm == "SN29500":
        return _sn_model(key)
    if operating_norm == "IEC61709":
        return _iec_model(key)
    return None
