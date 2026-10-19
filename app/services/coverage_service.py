"""Feature 9, D10: a run's coverage weighed by the rows' CURRENT lambda.

Detection verdicts do not depend on lambda, so a campaign run before the
Acceleration step still has valid verdicts; only the weights were unknown.
Each pin counts its share, as FaultSimulationService._tally does (feature 11):
a stuck-at mode detected on some pins and not others is credited only for
the pins that were, each weighted by 1/pinCount of the mode's lambda.

The stored figures on the run document are never rewritten here -- this
produces a fresh copy of the run with the coverage fields recomputed from
whatever the components' failure rate is RIGHT NOW, for READS only.
"""
from __future__ import annotations

import re
from typing import Any, Optional

#: How an older run (stored before B1 added `pin`/`pinCount` fields) still
#: carries its pin: baked into the label, e.g. "XU1:pin2_fixed_to_0".
_PIN_IN_LABEL = re.compile(r":pin(\d+)_")


def _lambda_index(components: list[dict[str, Any]]) -> dict[tuple[str, str], float]:
    """(designator lower-cased, mode) -> that mode's current lambda_mode.

    Only a computed row with a breakdown has a real lambda; a draft (or a
    component deleted since the run was made, which simply will not appear
    here) contributes nothing and its pairs fall through to `pending`.
    """
    from app.services.fault_plan_service import is_external

    idx: dict[tuple[str, str], float] = {}
    for c in components:
        bd = c.get("breakdown") or {}
        if c.get("status") != "computed" or not bd:
            continue
        # An external supply's faults are evidence, never weight (F15 D15-1),
        # even when the row itself carries a lambda.
        external = is_external(c)
        for m in bd.get("modes") or []:
            idx[((c.get("name") or "").strip().lower(), str(m.get("mode")))] = (
                0.0 if external else float(m.get("lambda_mode") or 0.0))
    return idx


def _entry_pin(entry: dict[str, Any]) -> Optional[int]:
    """The pin an entry (a run or an exclusion) was injected at: the `pin`
    field when present, else parsed from the label, else None for a
    part-level mode that never had one."""
    pin = entry.get("pin")
    if pin is not None:
        return int(pin)
    m = _PIN_IN_LABEL.search(str(entry.get("label") or ""))
    return int(m.group(1)) if m else None


def _pair_key(entry: dict[str, Any]) -> tuple[str, str]:
    return (str(entry.get("designator", "")).strip().lower(), str(entry.get("mode", "")))


def reweight(run: dict[str, Any], components: list[dict[str, Any]]) -> dict[str, Any]:
    """A copy of `run` with totalLambda/detectedLambda/excludedLambda/coverage/
    pendingModes recomputed from `components`' current lambda.

    Matching is by (designator, mode, pin), case-insensitive on the
    designator -- the same (designator, mode) key `fmeda_sheet_service.
    _index_simulation` and `FaultSimulationService._tally` use, refined by
    pin (feature 11). A triple with a pin is credited 1/pinCount of the
    mode's lambda; a part-level entry with no pin (pin is None) still gets
    the mode's full lambda, unsplit. `pinCount` comes from the entry's own
    field, else from the number of distinct pins recorded for that
    (designator, mode) across both `runs` and `excluded` -- the only way an
    older run (stored before B1) can be reweighted at all.
    """
    idx = _lambda_index(components)
    computed_names = {(c.get("name") or "").strip().lower()
                       for c in components if c.get("status") == "computed"}

    all_entries = list(run.get("runs") or []) + list(run.get("excluded") or [])
    pins_by_pair: dict[tuple[str, str], set[int]] = {}
    pin_count_field: dict[tuple[str, str], int] = {}
    for e in all_entries:
        key = _pair_key(e)
        pin = _entry_pin(e)
        if pin is not None:
            pins_by_pair.setdefault(key, set()).add(pin)
        count = e.get("pinCount")
        if count is not None:
            pin_count_field[key] = int(count)

    def pin_count_of(key: tuple[str, str]) -> Optional[int]:
        if key in pin_count_field:
            return pin_count_field[key]
        pins = pins_by_pair.get(key)
        return len(pins) if pins else None

    def triple_lambda(key: tuple[str, str], pin: Optional[int]) -> float:
        base = idx.get(key, 0.0)
        if pin is None:
            return base
        count = pin_count_of(key)
        return base / count if count else base

    # Sweep variants (feature 14) share a triple: it is detected only if EVERY
    # variant ran OK and detected (D14-1), and not when any variant of it was
    # excluded. Runs without a variant keep the older "any run" reading.
    detected: dict[tuple[str, str, Optional[int]], bool] = {}
    for r in run.get("runs") or []:
        key = _pair_key(r)
        triple = (key[0], key[1], _entry_pin(r))
        this = r.get("status", "ok") == "ok" and bool(r.get("detected"))
        if triple not in detected:
            detected[triple] = this
        elif r.get("variant") is not None:
            detected[triple] = detected[triple] and this
        else:
            detected[triple] = detected[triple] or this
    for e in run.get("excluded") or []:
        triple = (*_pair_key(e), _entry_pin(e))
        if e.get("variant") is not None and triple in detected:
            detected[triple] = False
    excluded = {(*_pair_key(e), _entry_pin(e)) for e in run.get("excluded") or []}
    triples = set(detected) | excluded
    # A pair (not a pin) is pending only while its designator has no computed
    # row at all -- a computed row's own exclusions (a V/I source, a
    # no-split/untabulated type, recorded with the "-" placeholder mode)
    # already have their answer: no lambda to weight, not "lambda not known
    # yet". pendingModes counts distinct (designator, mode) pairs, not pins.
    pairs = {(d, m) for (d, m, _pin) in triples}
    pending = sum(1 for (d, m) in pairs if d not in computed_names)
    det = sum(triple_lambda((d, m), p) for (d, m, p), is_det in detected.items() if is_det)
    exc = sum(triple_lambda((d, m), p) for (d, m, p) in excluded - set(detected))
    total = sum(triple_lambda((d, m), p) for (d, m, p) in triples)
    out = dict(run)
    out.update(totalLambda=round(total, 12), detectedLambda=round(det, 12),
               excludedLambda=round(exc, 12), coverage=(det / total) if total else 0.0,
               pendingModes=pending)
    return out
