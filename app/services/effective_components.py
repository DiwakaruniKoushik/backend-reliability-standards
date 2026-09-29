# app/services/effective_components.py
"""Feature 9, D9: components as the fault planner should see them.

A draft has no breakdown, so its modes come from its type (FailureModesService
.view) with lambda 0 -- detection does not use lambda, and coverage is
re-weighted when a run is read (D10). The planner itself stays pure and unchanged.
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
        if not v.modes or v.status not in ("split", "not_tabulated"):
            out.append(c)
            continue
        pending += len({m.mode for m in v.modes})
        out.append({**c, "breakdown": {
            "lambda_op": 0.0,
            "modes": [{"mode": m.mode, "label": m.label, "percent": m.percent,
                       "lambda_mode": 0.0} for m in v.modes],
            "modes_detail": {"status": "computed", "mode_group": v.mode_group or "",
                             "lambda_pending": True},
        }})
    return out, pending
