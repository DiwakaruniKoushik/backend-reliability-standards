# app/standards/ic_scope.py
"""
Which rows take user rate overrides, and which inputs a fixed factor releases
(feature batch 13-17, F16 D16-1 and O3).

D16-1 limits rate overrides (a fixed lambda_ref, lambda_op or factor) to
integrated circuits. The component service calls validate_rate_overrides at the
PATCH (a non-IC row gets a 422) and the failure-rate service calls is_ic at
every compute (a non-IC row computes as if no override were set and lists them
as inactive, so a row whose type changed keeps the user's values for a switch
back, D16-3). Both read the SAME test, below, so the two can never disagree.

WHAT COUNTS AS AN IC (pinned to the engine's own dispatch, not to names)
    The test follows the operating norm, because each operating norm keys on
    its own part vocabulary:
      - IEC61709 : the request's `component` (the IEC 61709 pivot triple)
                   resolves in app.engine.taxonomy to a row whose family is
                   "ic". That is exactly the row the operating stage dispatches
                   to engine/families/ic.py.
      - SN29500  : the SN triple the operating stage reads (`operating_component`,
                   or `base_component` when the base is SN 29500 too, which the
                   request validator copies across) is an SN 29500-2 row. Part 2
                   is the IC part; every one of its rows pivots to IEC 61709
                   family "ic" (checked in tests/test_rate_overrides_scope.py).
      - Custom   : nothing is computed, so the row's own type decides: an IEC
                   61709 `component` of family "ic", or a base triple that is an
                   IC in its base norm (an SN 29500-2 row, or an IEC 62380 row
                   whose default IEC 61709 mapping is family "ic": its section
                   7 "ic" class).
      - anything else (an unwired norm): not an IC.
    Independent V/I sources (`manual_source` or `source_kind`) are never ICs:
    their k already is a manual factor (F16 edge cases).

INPUTS A FIXED FACTOR RELEASES (O3)
    FACTOR_INPUTS maps each factor of the IC paths to the request fields that
    only it reads. When the factor is fixed those fields stop being required by
    the engine, and when they are supplied anyway the service warns that they
    are not used. It mirrors the operating stages (engine/families/ic.py and
    engine/stages/operating/sn29500.py) and the input lists of
    app.standards.sn29500_taxonomy.operating_subtype, which a test cross-checks.

Pure: no I/O, no Pydantic. The request is a plain dict (the stored `request`
or a model_dump of FailureRateRequest).
"""

from __future__ import annotations

from enum import Enum
from typing import Any, Optional

from app.engine.data import sn29500 as sn
from app.engine.stages.base import iec62380
from app.engine.taxonomy import lookup as iec61709_lookup
from app.standards.factor_models import SYMBOL

#: The factor keys an override may name (every factor the engine computes).
KNOWN_FACTOR_KEYS: frozenset[str] = frozenset(SYMBOL)

#: Request fields each factor of the IC paths is the only reader of.
FACTOR_INPUTS: dict[str, tuple[str, ...]] = {
    "pi_T": ("theta_op", "theta_ref", "rated_junction_temp"),
    "pi_U": ("voltage",),
    "pi_Q": ("quality_grade",),
    "pi_D": ("drift_sensitive",),
    "pi_W": ("duty_cycle",),
}

#: Request fields only the base axis reads, released by a fixed lambda_ref.
LAMBDA_REF_INPUTS: tuple[str, ...] = ("lambda_die", "lambda_package", "element_count")

IC_ONLY_REASON = "overrides apply to integrated circuits only"

_SN_IC_EDITION = sn.EDITIONS["2"]


def _val(norm: Any) -> str:
    return norm.value if isinstance(norm, Enum) else str(norm)


def _triple(value: Any) -> Optional[tuple[str, str, str]]:
    """A (class, technology, subtype) key from a request triple, or None."""
    if not value:
        return None
    if isinstance(value, dict):
        parts = (value.get("component_class"), value.get("technology"), value.get("subtype"))
    else:
        parts = (getattr(value, "component_class", None), getattr(value, "technology", None),
                 getattr(value, "subtype", None))
    return parts if all(isinstance(p, str) and p for p in parts) else None


def _iec61709_is_ic(key: Optional[tuple[str, str, str]]) -> bool:
    row = iec61709_lookup(*key) if key else None
    return bool(row) and row.get("family") == "ic"


def _sn_is_ic(key: Optional[tuple[str, str, str]]) -> bool:
    row = sn.base_row(key) if key else None
    return row is not None and row.edition == _SN_IC_EDITION


def _iec62380_is_ic(key: Optional[tuple[str, str, str]]) -> bool:
    row = iec62380.lookup(*key) if key else None
    return row is not None and _iec61709_is_ic(row["maps_to"])


def ic_verdict(request: dict, operating_norm: Any, base_norm: Any) -> tuple[bool, str]:
    """(is an IC, why not). The reason is "" for an IC; otherwise it says what
    the row is missing or is, for the 422 message and the inactive list."""
    op, base = _val(operating_norm), _val(base_norm)
    if request.get("manual_source") is not None or request.get("source_kind"):
        return False, "an independent source takes its factor k instead"
    component = _triple(request.get("component"))
    base_key = _triple(request.get("base_component"))
    if op == "IEC61709":
        if component is None:
            return False, "the row has no IEC 61709 part type"
        if _iec61709_is_ic(component):
            return True, ""
        return False, "its IEC 61709 part type is not an integrated circuit"
    if op == "SN29500":
        key = _triple(request.get("operating_component"))
        if key is None and base == "SN29500":
            key = base_key
        if key is None:
            return False, "the row has no SN 29500 part type"
        if _sn_is_ic(key):
            return True, ""
        return False, "its SN 29500 part type is not an integrated circuit (SN 29500-2)"
    if op == "Custom":
        if (_iec61709_is_ic(component)
                or (base == "SN29500" and _sn_is_ic(base_key))
                or (base == "IEC62380" and _iec62380_is_ic(base_key))):
            return True, ""
        return False, "its part type is not an integrated circuit"
    return False, f"operating norm {op!r} computes no IC rates in this build"


def is_ic(request: dict, operating_norm: str, base_norm: str) -> bool:
    """True when rate overrides apply to this row (see the module docstring)."""
    return ic_verdict(request, operating_norm, base_norm)[0]


def _number(value: Any, key: str) -> float:
    if isinstance(value, dict):
        value = value.get("value")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"rate override {key!r} must be a number, got {value!r}")
    return float(value)


def active_overrides(overrides: Optional[dict]) -> dict[str, float]:
    """The set overrides as {key: value}, keys 'lambda_ref', 'lambda_op' or a
    factor key. Accepts every shape that carries them: the engine's
    RateOverridesInput dump ({"lambda_ref": 3.0, "factors": {"pi_T": 2.0}}),
    the envelope ({"lambdaRef": {"value": 3.0, ...}, "factors": {...}}) and the
    PATCH body (null = reset, skipped). Raises ValueError on a non-number."""
    if not overrides:
        return {}
    out: dict[str, float] = {}
    for key, aliases in (("lambda_ref", ("lambda_ref", "lambdaRef")),
                         ("lambda_op", ("lambda_op", "lambdaOp"))):
        for alias in aliases:
            raw = overrides.get(alias)
            if raw is not None and not (isinstance(raw, dict) and raw.get("value") is None):
                out[key] = _number(raw, key)
    for key, raw in (overrides.get("factors") or {}).items():
        if raw is not None and not (isinstance(raw, dict) and raw.get("value") is None):
            out[key] = _number(raw, key)
    return out


def validate_rate_overrides(request: dict, operating_norm: str, base_norm: str,
                            overrides: dict) -> None:
    """Raise ValueError (naming the problem) unless `overrides` may be stored on
    this row: values in range (a rate >= 0, a factor > 0, since 0 would silently
    zero lambda), factor keys the engine knows, and, when anything is set, the
    row is an IC (D16-1). Clearing every override is always allowed. A factor the
    row's current standard lacks is allowed: it is kept and listed as inactive
    (D16-3)."""
    active = active_overrides(overrides)
    for key, value in active.items():
        if key in ("lambda_ref", "lambda_op"):
            if value < 0:
                raise ValueError(f"rate override {key!r} must be >= 0, got {value}")
        elif key not in KNOWN_FACTOR_KEYS:
            raise ValueError(
                f"unknown factor {key!r} in rate overrides; expected one of "
                f"{sorted(KNOWN_FACTOR_KEYS)}")
        elif not value > 0:
            raise ValueError(
                f"factor override {key!r} must be > 0 (0 would silently zero lambda), got {value}")
    if not active:
        return
    ok, why = ic_verdict(request, operating_norm, base_norm)
    if not ok:
        raise ValueError(f"rate overrides apply to integrated circuits only: {why}.")
