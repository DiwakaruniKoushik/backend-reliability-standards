# app/models/part_data.py
"""Per-part data a BOM import found for one component (feature 8, D4).

Stored on the component ENVELOPE as `partData`, outside `request`, because a
compute replaces `request` and drops every key the engine does not know:

    partData = {<key>: {value, source, evidence, confidence, note?, conflict?}}
      source      "rule" (the row's text states it) | "ai" | "user"
      note        why this field needs review; absent when there is no doubt
      conflict    the losing value when rule and AI disagreed (D2)

Pure: the keys, the ranges rules and AI are checked against (D3), and the two
merge rules -- a user patch (D4) and a same-value re-import (D10).
"""
from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, field_validator

PartSource = Literal["rule", "ai", "user"]

PART_FIELD_KEYS: tuple[str, ...] = (
    "leaf",               # the base norm's own triple (Custom: the IEC 61709 triple)
    "mapping",            # the IEC 61709 mapping, only when auto-confirmed (D6)
    "elementCount", "lambdaRef",
    "ratedVoltage", "ratedPower", "ratedTemperature",
    "ceramicClass", "qualityGrade", "package",
    "ledCurrent", "contactVoltage", "contactCurrent", "relayConstruction",
    "packageType", "material",
)

#: Inclusive bounds (spec section 5); a value outside is dropped, rule or AI.
PART_RANGES: dict[str, tuple[float, float]] = {
    "elementCount": (1, 64),
    "lambdaRef": (1e-9, 999_999.0),       # > 0 and < 1e6 FIT
    "ratedVoltage": (0.5, 20_000.0),
    "ratedPower": (0.001, 1_000.0),
    "ratedTemperature": (40.0, 400.0),
    "ledCurrent": (0.0001, 10.0),
    "contactVoltage": (1.0, 1_000.0),
    "contactCurrent": (0.001, 100.0),
}

PART_ENUMS: dict[str, tuple[str, ...]] = {
    "ceramicClass": ("class1", "class2_3"),
    "qualityGrade": ("LL",),
    "relayConstruction": ("plastic", "metal_glass_ceramic"),
    "packageType": ("window", "fibre"),
    "material": ("si", "gaas"),
}

USER_EVIDENCE = "Entered by the user"


def in_range(key: str, value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    lo, hi = PART_RANGES[key]
    return value == value and lo <= value <= hi   # value == value rejects NaN


class PartFieldPatch(BaseModel):
    """One field of a partData PATCH; the server sets source and confidence."""
    value: Any
    evidence: Optional[str] = Field(None, max_length=200)

    @field_validator("value")
    @classmethod
    def _value_present(cls, v: Any) -> Any:
        if v is None:
            raise ValueError("value is required; send the field as null to delete it")
        return v


def apply_user_patch(stored: Optional[dict[str, Any]],
                     patch: dict[str, Optional[dict[str, Any]]]) -> dict[str, Any]:
    """key -> None deletes; key -> {...} sets it as the user's own value (no
    note, no conflict: the user has decided); an absent key is left alone."""
    out = {k: dict(v) for k, v in (stored or {}).items() if isinstance(v, dict)}
    for key, p in patch.items():
        if p is None:
            out.pop(key, None)
        else:
            out[key] = {"value": p["value"], "source": "user",
                        "evidence": p.get("evidence") or USER_EVIDENCE, "confidence": "high"}
    return out


def preserve_user_fields(old: Optional[dict[str, Any]], new: dict[str, Any]) -> dict[str, Any]:
    """D10: the new BOM's fields, except every field the user entered is kept."""
    kept = {k: v for k, v in (old or {}).items() if isinstance(v, dict) and v.get("source") == "user"}
    return {**new, **kept}
