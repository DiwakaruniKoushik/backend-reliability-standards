# app/engine/connector.py
"""
Connectors and sockets family plugin for IEC 61709:2017 -- Table 50 /
clause 15.2. A no-stress-model family (same shape as microwave, other_passive,
electrical_connection).

lambda = lambda_ref   (no pi_T, no pi_U, no pi_I)

Per 15.2: "No models are currently known from experience in applying
temperature and electrical stresses." Table 50 gives usage caveats (operating
current within data-sheet limits; duty cycle; plugging frequency <= 1 cycle per
1000 h; time period to 90 % survival) and theta_ref = 40 C, but with no model
defined none of these enters a computation. lambda_op = lambda_ref.

Covers (Table 50, 3 rows):
  - plug-in contacts to be inserted WITHOUT electrical load (gold / silver /
    tin / other corrosion-resistant; the note's limited-load-insertion case is
    part of this row)
  - plug-in contacts intended to be inserted UNDER electrical load
  - coaxial plugs

theta_ref (Table 50) is 40 C, UNUSED (no pi_T). theta_op is irrelevant to lambda.
Both are carried for a uniform request shape and the audit record only.

NO CLAMP / NO FABRICATION: factors is empty by design (the standard declines a
model), not by omission.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from app.engine.types import FamilyResult


@dataclass(frozen=True)
class ConnectorConditions:
    """No stress inputs. theta_op / theta_ref recorded for the audit only;
    neither affects lambda."""
    constant_set: Optional[str]     # None -- no constant set (no pi_T)
    theta_op: float
    theta_ref: float                # 40 (Table 50), unused


def build_conditions(row: dict, ctx: "OperatingInputs") -> ConnectorConditions:
    """Flatten a resolved row + conditions. Connectors ignore every stress
    input (no stress factors); temperatures recorded but not used."""
    return ConnectorConditions(
        constant_set=row.get("constant_set"),
        theta_op=ctx.theta_op,
        theta_ref=ctx.theta_ref,
    )


def evaluate(conditions: ConnectorConditions) -> FamilyResult:
    """lambda = lambda_ref: EMPTY factors dict (no derating) + a flag citing
    15.2. Mirrors microwave / other_passive / electrical_connection."""
    flags = [
        "No stress model: per IEC 61709 Table 50 / clause 15.2, temperature and "
        "electrical stress have no impact on the failure rate of connectors and "
        "sockets. lambda_op = lambda_ref (no pi_T / pi_U / pi_I applied)."
    ]

    detail = {
        "constant_set": conditions.constant_set,
        "pi_T_formula": "no temperature model (IEC 61709 15.2)",
        "pi_U_formula": "no voltage model (IEC 61709 15.2)",
        "pi_T_steps": [],
        "pi_U_steps": [],
        "note": "lambda_op = lambda_ref; connectors and sockets have no stress factors.",
    }

    return FamilyResult(factors={}, detail=detail, flags=flags)