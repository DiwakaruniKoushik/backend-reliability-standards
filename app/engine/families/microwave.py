# app/engine/microwave.py
"""
Microwave device family plugin for IEC 61709:2017 -- Table 47 / clause 12.2.
The SEVENTH family, and the simplest: NO stress factors at all.

lambda = lambda_ref   (no pi_T, no pi_U, no pi_I)

The standard is explicit (12.2): "No models are currently known from experience
in applying temperature and electrical stresses," and Table 47's note states
"Temperature and electrical stress have no impact on the failure rates." So the
operating failure rate is simply the reference rate -- there is nothing to
derate. This is the SAME shape as the optoelectronic passive path (Eq 20), which
also returns factors={} and lambda_op = lambda_ref; microwave devices are that
case as their own family.

theta_ref (Table 47) is 40 C for every type, but it is UNUSED: with no pi_T there
is no reference temperature to compare against. theta_op is likewise irrelevant
to lambda. Both are carried for a uniform request shape and the audit record,
but neither enters a computation. The plugin returns an empty factors dict and a
flag documenting that no stress model applies.

NO CLAMP / NO FABRICATION: we do not invent a temperature model the standard
declines to give. factors is empty by design, not by omission.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from app.engine.types import FamilyResult


@dataclass(frozen=True)
class MicrowaveConditions:
    """Microwave devices carry no stress inputs. theta_op / theta_ref are kept
    for the audit record only; neither affects lambda."""
    constant_set: Optional[str]     # None -- no constant set (no pi_T)
    theta_op: float
    theta_ref: float                # 40 (Table 47), unused in the computation


def build_conditions(row: dict, ctx: "OperatingInputs") -> MicrowaveConditions:
    """Flatten a resolved row + conditions. Microwave devices ignore every
    stress input (there are no stress factors); temperatures are recorded but
    not used."""
    return MicrowaveConditions(
        constant_set=row.get("constant_set"),
        theta_op=ctx.theta_op,
        theta_ref=ctx.theta_ref,
    )


def evaluate(conditions: MicrowaveConditions) -> FamilyResult:
    """lambda = lambda_ref: return an EMPTY factors dict (no derating) with a
    flag documenting that the standard defines no stress model for microwave
    devices. Mirrors the opto-passive Eq-20 case."""
    flags = [
        "No stress model: per IEC 61709 Table 47 / clause 12.2, temperature and "
        "electrical stress have no impact on the failure rate of microwave "
        "devices. lambda_op = lambda_ref (no pi_T / pi_U / pi_I applied)."
    ]

    detail = {
        "constant_set": conditions.constant_set,
        "pi_T_formula": "no temperature model (IEC 61709 12.2)",
        "pi_U_formula": "no voltage model (IEC 61709 12.2)",
        "pi_T_steps": [],
        "pi_U_steps": [],
        "note": "lambda_op = lambda_ref; microwave devices have no stress factors.",
    }

    # Empty factors -> the operating-stage assembler multiplies lambda_ref by
    # nothing -> lambda_op = lambda_ref.
    return FamilyResult(factors={}, detail=detail, flags=flags)