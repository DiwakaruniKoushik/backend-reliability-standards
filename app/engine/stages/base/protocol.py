# app/engine/stages/base/protocol.py
"""
The base-norm interface (Stage 1): how lambda_ref is obtained.

A base norm yields the reference failure rate AND the reference temperature at
which it is defined (so the operating stage's pi_T reference is unambiguous).
Phase 1 ships only Custom (see custom.py). SN29500 / MIL-HDBK / IEC62380 base
norms implement this same shape later, emitting their own reference temperature
-- the point at which ReferenceConditionMismatch becomes reachable.
"""

from __future__ import annotations

from typing import Optional, Protocol, Tuple


class BaseNorm(Protocol):
    def reference_rate(self, **kwargs) -> Tuple[float, Optional[float]]:
        """Return (lambda_ref in FIT, reference temperature in deg C or None)."""
        ...