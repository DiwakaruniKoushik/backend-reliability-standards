"""Feature 10: the golden run's per-part operating point (spec D2-D4, D10)."""
from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

GOLDEN_KEYS: tuple[str, ...] = ("uOp", "iOp", "pOp")
USER_KEYS: tuple[str, ...] = ("thetaAmb", "rTh", "thetaBr")
OP_FIELD_KEYS: tuple[str, ...] = GOLDEN_KEYS + USER_KEYS
OP_RANGES: dict[str, tuple[float, float]] = {
    "uOp": (0.0, 20000.0), "iOp": (0.0, 100.0), "pOp": (0.0, 10000.0),
    "thetaAmb": (-60.0, 250.0), "rTh": (0.0, 5000.0), "thetaBr": (-60.0, 400.0),
}


class OpProbe(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    ref: str                                   # the BOM-facing designator
    card: str                                  # the netlist card name
    kind: Literal["two", "bjt", "fet", "ic"]
    nodes: dict[str, str]                      # role or pin label -> net
    currents: dict[str, str] = Field(default_factory=dict)   # role -> wave name as written
    power: Optional[str] = None                # the simulator's own power wave, if any
    requests: list[str] = Field(default_factory=list)       # output requests for currents/power
    supply: Optional[list[str]] = None         # [pos, neg] pin labels, when named
    pin_names_known: bool = Field(False, alias="pinNamesKnown")


class OpResult(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    kind: str
    q: dict[str, float] = Field(default_factory=dict)
    pair: Optional[list[str]] = None
    pair_by: Optional[Literal["names", "extremes"]] = Field(None, alias="pairBy")
    notes: list[str] = Field(default_factory=list)


def apply_op_patch(stored: Optional[dict[str, Any]],
                   patch: dict[str, Optional[dict[str, Any]]]) -> dict[str, Any]:
    """A user's edit: key -> None deletes, key -> {value} sets it as source 'user'.

    Any key may be set -- a golden field (uOp/iOp/pOp) the user corrects
    becomes theirs, and a later golden run leaves it alone (merge_golden).
    Every rejection is a ValueError naming the field, which the PATCH route
    maps to 422: an unknown key, a field that is not `{value: <number>}`
    (`{}`, a null, a string or a boolean value), or a value out of range.
    """
    out = {k: dict(v) for k, v in (stored or {}).items() if isinstance(v, dict)}
    for key, p in patch.items():
        if key not in OP_FIELD_KEYS:
            raise ValueError(f"unknown operatingPoint field {key!r}")
        if p is None:
            out.pop(key, None)
            continue
        raw = p.get("value") if isinstance(p, dict) else None
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            raise ValueError(f"{key} needs a numeric value ({{\"value\": <number>}}), "
                             f"or null to clear it; got {p!r}")
        v = float(raw)
        lo, hi = OP_RANGES[key]
        if not (lo <= v <= hi):
            raise ValueError(f"{key}={v} is outside {lo}..{hi}")
        out[key] = {"value": v, "source": "user", "evidence": "entered by the user"}
    return out


def merge_golden(stored: Optional[dict[str, Any]], golden: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """D11: golden fields replaced, user fields never touched, a golden field
    the new run no longer measures is dropped."""
    out = {k: dict(v) for k, v in (stored or {}).items()
           if isinstance(v, dict) and v.get("source") == "user"}
    for key, f in golden.items():
        if key in out:          # the user's own value wins
            continue
        out[key] = f
    return out
