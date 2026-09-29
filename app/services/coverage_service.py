"""Feature 9, D10: a run's coverage weighed by the rows' CURRENT lambda.

Detection verdicts do not depend on lambda, so a campaign run before the
Acceleration step still has valid verdicts; only the weights were unknown.
Each (designator, mode) pair counts once, as FaultSimulationService._tally does.

The stored figures on the run document are never rewritten here -- this
produces a fresh copy of the run with the coverage fields recomputed from
whatever the components' failure rate is RIGHT NOW, for READS only.
"""
from __future__ import annotations

from typing import Any


def _lambda_index(components: list[dict[str, Any]]) -> dict[tuple[str, str], float]:
    """(designator lower-cased, mode) -> that mode's current lambda_mode.

    Only a computed row with a breakdown has a real lambda; a draft (or a
    component deleted since the run was made, which simply will not appear
    here) contributes nothing and its pairs fall through to `pending`.
    """
    idx: dict[tuple[str, str], float] = {}
    for c in components:
        bd = c.get("breakdown") or {}
        if c.get("status") != "computed" or not bd:
            continue
        for m in bd.get("modes") or []:
            idx[((c.get("name") or "").strip().lower(), str(m.get("mode")))] = float(m.get("lambda_mode") or 0.0)
    return idx


def reweight(run: dict[str, Any], components: list[dict[str, Any]]) -> dict[str, Any]:
    """A copy of `run` with totalLambda/detectedLambda/excludedLambda/coverage/
    pendingModes recomputed from `components`' current lambda.

    Matching is by (designator, mode), case-insensitive on the designator --
    the same key `fmeda_sheet_service._index_simulation` and
    `FaultSimulationService._tally` use -- and each pair is counted once even
    where `runs` has it more than once (e.g. one entry per pin).
    """
    idx = _lambda_index(components)
    computed_names = {(c.get("name") or "").strip().lower()
                       for c in components if c.get("status") == "computed"}
    detected: dict[tuple[str, str], bool] = {}
    for r in run.get("runs") or []:
        key = (str(r.get("designator", "")).strip().lower(), str(r.get("mode", "")))
        ok = r.get("status", "ok") == "ok"
        detected[key] = detected.get(key, False) or (ok and bool(r.get("detected")))
    excluded = {(str(e.get("designator", "")).strip().lower(), str(e.get("mode", "")))
                for e in run.get("excluded") or []}
    pairs = set(detected) | excluded
    # A pair is pending only while its designator has no computed row at all --
    # a computed row's own exclusions (a V/I source, a no-split/untabulated type,
    # recorded with the "-" placeholder mode) already have their answer: no
    # lambda to weight, not "lambda not known yet".
    pending = sum(1 for (d, m) in pairs if d not in computed_names)
    det = sum(idx.get(k, 0.0) for k, d in detected.items() if d)
    exc = sum(idx.get(k, 0.0) for k in excluded - set(detected))
    total = sum(idx.get(k, 0.0) for k in pairs)
    out = dict(run)
    out.update(totalLambda=round(total, 12), detectedLambda=round(det, 12),
               excludedLambda=round(exc, 12), coverage=(det / total) if total else 0.0,
               pendingModes=pending)
    return out
