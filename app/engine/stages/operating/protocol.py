# app/engine/stages/operating/protocol.py
"""
The operating-norm interface (Stage 2).

Every operating norm (IEC61709 now; SN29500 / MIL-HDBK / IEC62380 later) is a
class satisfying this Protocol. The service holds a registry of them keyed by
the request's operating_norm selector and calls compute(). Structural typing:
IEC61709OperatingNorm satisfies this without importing it.
"""

from __future__ import annotations

from typing import Optional, Protocol

from app.engine.types import Breakdown, ThetaOpMethod, ThetaRefMethod


class OperatingNorm(Protocol):
    def compute(
        self,
        *,
        component_class: str,
        technology: str,
        subtype: str,
        lambda_ref: float,
        theta_op: float,
        theta_op_method: ThetaOpMethod,
        theta_ref_method: ThetaRefMethod,
        ref_ambient: Optional[float] = None,
        p_ref: Optional[float] = None,
        r_th_amb_ref: Optional[float] = None,
        u_op: Optional[float] = None,
        u_op_over_u_rat: Optional[float] = None,
        rated_junction_temp: Optional[float] = None,
        base_norm: str = "Custom",
        operating_norm: str = "IEC61709",
        modes_norm: str = "None",
    ) -> Breakdown:
        ...