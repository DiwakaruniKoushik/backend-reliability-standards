# app/engine/electrical_connection.py
"""
Electrical connections family plugin for IEC 61709:2017 -- Table 49 /
clause 14.2. A no-stress-model family (same shape as microwave, other_passive).

lambda = lambda_ref   (no pi_T, no pi_U, no pi_I)

Per 14.2: "No models are currently known from experience in applying
temperature and electrical stresses." Table 49's note gives a reference current
ratio (I_ref/I_rat = 0.5) and theta_ref = 40 C, but with no model defined none
of these enters a computation. lambda_op = lambda_ref.

Covers (Table 49, 9 rows): solder (manual/machine); wire bond (Al, Au); wire-
wrap; crimp (manual/machine); termi-point; press in; insulation displacement;
screw; clamp (elastic force).

CONDUCTOR CROSS-SECTION: Table 49 gives a conductor cross-section range per
connection type (e.g. crimp 0.05-300 mm^2). This is DESCRIPTIVE row metadata
(stored as cross_section_mm2 on the taxonomy row for potential future
failure-mode use); it is NOT a computation input here -- like theta_ref, the
plugin ignores it. Solder and wire bond have no cross-section (None).

theta_ref (Table 49) is 40 C, UNUSED (no pi_T). theta_op is irrelevant to lambda.
Both are carried for a uniform request shape and the audit record only.

NO CLAMP / NO FABRICATION: factors is empty by design (the standard declines a
model), not by omission.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from app.engine.types import FamilyResult


@dataclass(frozen=True)
class ElectricalConnectionConditions:
    """No stress inputs. theta_op / theta_ref are recorded for the audit only;
    neither affects lambda. Conductor cross-section is row metadata, not needed
    here."""
    constant_set: Optional[str]     # None -- no constant set (no pi_T)
    theta_op: float
    theta_ref: float                # 40 (Table 49), unused


def build_conditions(row: dict, ctx: "OperatingInputs") -> ElectricalConnectionConditions:
    """Flatten a resolved row + conditions. Electrical connections ignore every
    stress input (no stress factors); temperatures recorded but not used. The
    conductor cross-section on the row is intentionally not read here."""
    return ElectricalConnectionConditions(
        constant_set=row.get("constant_set"),
        theta_op=ctx.theta_op,
        theta_ref=ctx.theta_ref,
    )


def evaluate(conditions: ElectricalConnectionConditions) -> FamilyResult:
    """lambda = lambda_ref: EMPTY factors dict (no derating) + a flag citing
    14.2. Mirrors microwave / other_passive."""
    flags = [
        "No stress model: per IEC 61709 Table 49 / clause 14.2, temperature and "
        "electrical stress have no impact on the failure rate of electrical "
        "connections. lambda_op = lambda_ref (no pi_T / pi_U / pi_I applied)."
    ]

    detail = {
        "constant_set": conditions.constant_set,
        "pi_T_formula": "no temperature model (IEC 61709 14.2)",
        "pi_U_formula": "no voltage model (IEC 61709 14.2)",
        "pi_T_steps": [],
        "pi_U_steps": [],
        "note": "lambda_op = lambda_ref; electrical connections have no stress factors.",
    }

    return FamilyResult(factors={}, detail=detail, flags=flags)