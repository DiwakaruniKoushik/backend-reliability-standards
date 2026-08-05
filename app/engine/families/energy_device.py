# app/engine/energy_device.py
"""
"Energy devices, thermal management, disk drive" family plugin -- the pass-through
home for IEC TR 62380 section 19 parts (primary/secondary batteries, fans,
thermoelectric coolers, disk drives, DC/DC converters) mapped onto IEC 61709.

lambda = lambda_ref   (no pi_T, no pi_U, no pi_I)

WHY THIS FAMILY EXISTS, AND WHY IT IS PASS-THROUGH
    IEC 61709:2017 has NO reference conditions and NO stress model for these
    parts at all -- they are not electronic components in the sense clauses 5-18
    cover. IEC TR 62380 section 19 DOES tabulate a base failure rate for each, so
    the 62380 base norm supplies lambda_ref and this family carries it through
    UNCHANGED: there is no defensible pi to apply, because 61709 provides no
    reference against which to derate. lambda_op = lambda_ref exactly.

    Structurally this is a copy of other_passive (Table 48 / clause 13.2): empty
    factors, temperatures recorded for the audit trail only. It differs ONLY in
    the flag text -- other_passive can cite a specific 61709 clause stating no
    stress model applies; here the reason is that 61709 does not cover the part
    at all, which is a weaker footing and is said so plainly.

    IMPORTANT CAVEAT surfaced by the flag, NOT enforced here: several of these
    parts (primary batteries, fans, disk drives) are wear-out-limited, for which
    a constant failure rate is a poor model. IEC TR 62380 itself caveats their
    life expectancy. The constant-hazard assumption is the price of having any
    number at all; it is flagged, never hidden.

theta_ref / theta_op are carried for a uniform request shape and the audit
record only; neither affects lambda (there is no pi_T).

NO CLAMP / NO FABRICATION: factors is empty by design, not by omission.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from app.engine.types import FamilyResult


@dataclass(frozen=True)
class EnergyDeviceConditions:
    """Energy devices carry no stress inputs. theta_op / theta_ref are kept for
    the audit record only; neither affects lambda."""
    constant_set: Optional[str]     # None -- no constant set (no pi_T)
    theta_op: float
    theta_ref: float                # 40, unused in the computation


def build_conditions(row: dict, ctx: "OperatingInputs") -> EnergyDeviceConditions:
    """Flatten a resolved row + conditions. Energy devices ignore every stress
    input (there are no stress factors); temperatures are recorded but not
    used. Mirrors other_passive.build_conditions."""
    return EnergyDeviceConditions(
        constant_set=row.get("constant_set"),
        theta_op=ctx.theta_op,
        theta_ref=ctx.theta_ref,
    )


def evaluate(conditions: EnergyDeviceConditions) -> FamilyResult:
    """lambda = lambda_ref: return an EMPTY factors dict (no derating) with a
    flag documenting that IEC 61709 provides no stress model for these parts
    because it does not cover them, and that several are wear-out-limited."""
    flags = [
        "No stress model: IEC 61709 does not cover energy devices, thermal "
        "management devices or disk drives, so no reference conditions or "
        "derating factors exist for them. The base rate is taken from IEC TR "
        "62380 section 19 and carried through unchanged: lambda_op = lambda_ref "
        "(no pi_T / pi_U / pi_I applied).",
        "Constant-hazard caveat: several of these parts (primary batteries, "
        "fans, disk drives) are wear-out-limited, and IEC TR 62380 caveats their "
        "life expectancy. A constant failure rate does not describe a part in "
        "wear-out; treat lambda_op as valid only within the part's rated life.",
    ]

    detail = {
        "constant_set": conditions.constant_set,
        "pi_T_formula": "no temperature model (IEC 61709 does not cover this part)",
        "pi_U_formula": "no voltage model (IEC 61709 does not cover this part)",
        "pi_T_steps": [],
        "pi_U_steps": [],
        "note": "lambda_op = lambda_ref; IEC 61709 provides no stress model for energy devices.",
    }

    # Empty factors -> assembler multiplies lambda_ref by nothing -> lambda_op = lambda_ref.
    return FamilyResult(factors={}, detail=detail, flags=flags)