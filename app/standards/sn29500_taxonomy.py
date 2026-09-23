# app/standards/sn29500_taxonomy.py
"""SN 29500 rows shaped for the taxonomy endpoints. Exposes the same
all_keys / lookup / override_candidates trio the base-taxonomy endpoint already
calls on engine/stages/base/iec62380, so the endpoint stays one code path."""

from __future__ import annotations

from typing import Optional

from app.engine.data import sn29500 as sn
from app.engine.standard_data import VoltageAbsoluteGroup

_BASIS_LABEL = {
    "capacitor_temperature": "Capacitor temperature",
    "resistor_element_temperature": "Resistor element temperature",
    "winding_temperature": "Average winding temperature",
    "junction_temperature": "Junction temperature",
    "virtual_junction_temperature": "Virtual junction temperature",
}

# theta_2 subscript per basis: capacitors/resistors/inductors keep the plain
# "theta_2" the model already used; discrete/IC junction bases get the
# standard's own subscripted symbol (SN 29500-3 theta_j,2 / SN 29500-2
# theta_vj,2).
_THETA2_SYMBOL = {
    "capacitor_temperature": "θ₂",
    "resistor_element_temperature": "θ₂",
    "winding_temperature": "θ₂",
    "junction_temperature": "θ_j,2",
    "virtual_junction_temperature": "θ_vj,2",
}


def all_keys() -> list[tuple[str, str, str]]:
    return sn.all_keys()


def _band(row) -> Optional[dict]:
    b = row.band
    return None if b is None else {"parameter": b.parameter, "op": b.op, "threshold": b.threshold, "unit": b.unit}


def lookup(component_class: str, technology: str, subtype: str) -> Optional[dict]:
    key = (component_class, technology, subtype)
    row, m = sn.base_row(key), sn.pivot(key)
    if row is None or m is None:
        return None
    return {
        "section": row.edition,
        "label": row.label,
        "lambda_base": row.lambda_ref,
        "maps_to": m.maps_to,
        "ambiguous": m.ambiguous,
        "alternatives": list(m.alternatives),
        "derives": dict(m.derives),
        "notes": [],
        "per_element": row.per_element,
        "band": _band(row),
        "codes": list(row.codes),
        "theta_ref": row.theta_1,
        "theta_basis": row.theta_basis,
        "u_ref_over_u_max": row.u_ref_over_u_max,
        "bracketed": row.bracketed,
    }


def override_candidates(component_class: str, technology: str, subtype: str) -> list[tuple[str, str, str]]:
    """Same rule as IEC 62380: any non-deprecated 61709 leaf of the default
    mapping's family."""
    from app.engine.taxonomy import _TAXONOMY

    m = sn.pivot((component_class, technology, subtype))
    if m is None:
        return []
    family = _TAXONOMY[m.maps_to]["family"]
    return [k for k, r in _TAXONOMY.items() if r.get("family") == family and not r.get("deprecated")]


def operating_subtype(key: tuple[str, str, str]) -> dict:
    """One leaf of the operating taxonomy: which inputs its model needs."""
    row, model, m = sn.base_row(key), sn.type_model(key), sn.pivot(key)
    factors: list[str] = []
    inputs: list[dict] = []
    if model.pi_T:
        factors.append("pi_T")
        inputs.append({"key": "theta_op",
                       "label": f"{_BASIS_LABEL[row.theta_basis]} {_THETA2_SYMBOL[row.theta_basis]} (°C)",
                       "required": True})
    if model.pi_U:
        factors.append("pi_U")
        if isinstance(sn.STRESS.pi_U[model.pi_U], VoltageAbsoluteGroup):
            # SN 29500-2 CMOS B: pi_U depends on the supply voltage in volts,
            # not on a ratio (the operating stage computes it from Task 23 on).
            inputs.append({"key": "u_op", "label": "Operating supply voltage U (V)", "required": True})
        else:
            inputs.append({"key": "u_op_over_u_max", "label": "U / U_max", "required": True})
    if model.pi_Q:
        factors.append("pi_Q")
        inputs.append({"key": "quality_grade", "label": "Quality grade", "required": True,
                       "options": list(sn.STRESS.pi_Q[model.pi_Q].values)})
    if model.pi_D:
        factors.append("pi_D")
        inputs.append({"key": "drift_sensitive", "label": "Drift-sensitive circuit",
                       "required": True, "options": ["no", "yes"]})
    return {
        "subtype": key[2],
        "label": row.label,
        "codes": list(row.codes),
        "factors": factors,
        "theta_ref": row.theta_1,
        "theta_basis": row.theta_basis,
        "u_ref_over_u_max": row.u_ref_over_u_max,
        "inputs": inputs,
        "duty_cycle_r": model.r,
        "band": _band(row),
        "per_element": row.per_element,
        "pivot_triple": m.maps_to,
    }
