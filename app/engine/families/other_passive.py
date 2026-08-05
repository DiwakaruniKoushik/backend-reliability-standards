# app/engine/other_passive.py
"""
"Other passive components" family plugin for IEC 61709:2017 -- Table 48 /
clause 13.2. The EIGHTH family; same no-stress-model shape as microwave.

lambda = lambda_ref   (no pi_T, no pi_U, no pi_I)

The standard is explicit (13.2): "No models are currently known from experience
in applying temperature and electrical stresses," and Table 48's note states
"Temperature and electrical stress have no impact on the failure rates." So the
operating failure rate is simply the reference rate -- nothing to derate. This
is the same case as microwave devices (clause 12.2) and the optoelectronic
passive path (Eq 20): factors={} and lambda_op = lambda_ref.

Covers (Table 48, 11 rows): varistors; PTC/NTC thermistors; surge arresters;
ceramic resonators; filters; SAW / SAW-oscillators / VCO; piezoelectric
transducers/sensors; crystals; crystal oscillators (XO/VCXO/TCXO/OCXO);
feed-through capacitors/filters; fuses.

theta_ref (Table 48) is 40 C for every type, but UNUSED (no pi_T -> no reference
temperature to compare against). theta_op is likewise irrelevant to lambda. Both
are carried for a uniform request shape and the audit record only.

NO CLAMP / NO FABRICATION: factors is empty by design (the standard declines to
give a model), not by omission.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from app.engine.types import FamilyResult


@dataclass(frozen=True)
class OtherPassiveConditions:
    """Other passive components carry no stress inputs. theta_op / theta_ref are
    kept for the audit record only; neither affects lambda."""
    constant_set: Optional[str]     # None -- no constant set (no pi_T)
    theta_op: float
    theta_ref: float                # 40 (Table 48), unused in the computation


def build_conditions(row: dict, ctx: "OperatingInputs") -> OtherPassiveConditions:
    """Flatten a resolved row + conditions. Other passive components ignore
    every stress input (there are no stress factors); temperatures are recorded
    but not used."""
    return OtherPassiveConditions(
        constant_set=row.get("constant_set"),
        theta_op=ctx.theta_op,
        theta_ref=ctx.theta_ref,
    )


def evaluate(conditions: OtherPassiveConditions) -> FamilyResult:
    """lambda = lambda_ref: return an EMPTY factors dict (no derating) with a
    flag documenting that the standard defines no stress model. Mirrors the
    microwave and opto-passive cases."""
    flags = [
        "No stress model: per IEC 61709 Table 48 / clause 13.2, temperature and "
        "electrical stress have no impact on the failure rate of these passive "
        "components. lambda_op = lambda_ref (no pi_T / pi_U / pi_I applied)."
    ]

    detail = {
        "constant_set": conditions.constant_set,
        "pi_T_formula": "no temperature model (IEC 61709 13.2)",
        "pi_U_formula": "no voltage model (IEC 61709 13.2)",
        "pi_T_steps": [],
        "pi_U_steps": [],
        "note": "lambda_op = lambda_ref; these passive components have no stress factors.",
    }

    # Empty factors -> assembler multiplies lambda_ref by nothing -> lambda_op = lambda_ref.
    return FamilyResult(factors={}, detail=detail, flags=flags)