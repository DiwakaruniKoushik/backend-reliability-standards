# app/engine/stages/base/custom.py
"""
Custom base norm (Phase 1): the user supplies lambda_ref directly.

Trivial by construction -- there is no data book to consult. The reference
temperature is None here because, for the Custom base, lambda_ref is taken to
be defined at whatever theta_ref the operating stage resolves from the user's
theta_ref choice (table or custom). See the operating stage docstring.
"""

from __future__ import annotations

from typing import Optional, Tuple


class CustomBaseNorm:
    def reference_rate(self, *, lambda_ref: float) -> Tuple[float, Optional[float]]:
        return lambda_ref, None