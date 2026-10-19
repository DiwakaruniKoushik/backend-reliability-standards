# app/services/effective_components.py
"""Feature 9, D9: components as the fault planner should see them.

A draft has no breakdown, so its modes come from its type (FailureModesService
.view) with lambda 0 -- detection does not use lambda, and coverage is
re-weighted when a run is read (D10). The planner itself stays pure and unchanged.

Feature batch 13-17 (F13 D6, D4a): the view already applies the user's mode
overlay, so a draft's synthetic breakdown carries the effective modes in the C1
shape, including `simulate_as` and `params`. A draft whose standard split is
empty (Custom modes norm, no type, a source, a missing mode input) is planned
from its custom modes alone, instead of being skipped. A computed row is passed
through: its stored modes already carry the overlay.
"""
from __future__ import annotations

from typing import Any, Optional

from app.services.failure_modes_service import FailureModesService

_SVC = FailureModesService()


def effective_components(components: list[dict[str, Any]], *, environment: Optional[str],
                         modes_norm: str) -> tuple[list[dict[str, Any]], int]:
    out: list[dict[str, Any]] = []
    pending = 0
    for c in components:
        if c.get("status") == "computed" and c.get("breakdown"):
            out.append(c)
            continue
        v = _SVC.view(c, environment=environment, modes_norm=modes_norm)
        modes = [m for m in v.modes if not m.removed]
        if not modes:
            out.append(c)
            continue
        pending += len({m.mode for m in modes})
        out.append({**c, "breakdown": {
            "lambda_op": 0.0,
            # The view's simulate_as is already resolved (mode_simulate_as), so
            # it is written explicitly here: null means "not simulated".
            "modes": [{"mode": m.mode, "label": m.label, "percent": m.percent,
                       "lambda_mode": 0.0, "source": m.source,
                       "standard_percent": m.standard_percent, "simulate_as": m.simulate_as,
                       "params": dict(m.params), "note": m.note,
                       "description": m.description} for m in modes],
            "modes_detail": {"status": "computed", "mode_group": v.mode_group or "",
                             "lambda_pending": True},
        }})
    return out, pending
