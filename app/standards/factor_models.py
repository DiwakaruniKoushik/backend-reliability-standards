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

from app.engine.data import sn29500 as sn
from app.engine.standard_data import VoltageAbsoluteGroup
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
    # user says the part is switched off part of the time.
    factors.append(_factor(
        "pi_W", "Intermittent operation", "optional · continuous operation unless set",
        [_ref("R (this type)", _fmt(model.r))], "π_W = W + R·(λ₀/λ)·(1 − W)", optional=True))
    return _model(key, factors, note)


def describe(operating_norm: str, triple) -> Optional[dict]:
    """The factor model of one part type under an operating norm, or None."""
    key = tuple(triple)
    if operating_norm == "SN29500":
        return _sn_model(key)
    return None
