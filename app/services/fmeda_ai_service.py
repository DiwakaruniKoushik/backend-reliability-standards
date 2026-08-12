# app/services/fmeda_ai_service.py
"""
Fill a row's residual safety columns with Claude.

WHAT IT MAY DECIDE, AND WHAT IT MAY NOT
    Four columns: residual safety violation, the rationale for it, which safety
    measure applies, and that measure's coverage band. It may not touch the
    latent columns (the user's, as in FMEDA) or the failure rates (arithmetic).
    Anything else in the reply is discarded rather than trusted.

IT CHOOSES FROM THE USER'S VOCABULARY
    The measure must be one the user supplied; an id that is not in the list is
    dropped. A model inventing a plausible-sounding diagnostic that does not
    exist is exactly the failure this guards against.

THE SIMULATION IS EVIDENCE, NOT THE ANSWER
    The local effect is given to the model as observed behaviour. It does NOT
    set coverage: the measured node is an observation point, not a declared
    safety mechanism, and coverage is judged against the real measure.

A FAILURE LEAVES THE ROW UNDECIDED, NOT SAFE
    If the call fails, residualSafetyViolation stays at FmedaRow's pessimistic
    default, True ("needs evaluation" -- the same ruling that makes an
    unassessed row default True instead of False). residualCoverage is forced
    to "None" (no measure was identified, so none may be claimed), and
    residualSource becomes "unavailable" with a rationale saying the row
    needs manual review. row_failure_rates() only ever sees violation and
    coverage, never residualSource -- so this is what makes an unassessed row
    carry its FULL failure rate into SPFM/LFM rather than zero. A broken call
    makes the metrics look WORSE, never better. Setting violation False here
    -- which reads identically to "assessed, no violation" to every caller
    downstream of this module -- would instead let a network error quietly
    improve the numbers.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from app.models.fmeda_sheet import FmedaRow
from app.services.fmeda_math import COVERAGE_RESIDUAL
from app.services.llm_client import complete_json

logger = logging.getLogger(__name__)

#: Rows in flight at once. Enough to keep a large sheet moving, small enough
#: not to hit provider rate limits on a 60-row document.
CONCURRENCY = 4

_SYSTEM = (
    "You are a functional-safety engineer completing an FMEDA for automotive "
    "electronics under ISO 26262. You answer only with JSON."
)


def _prompt(row: FmedaRow, measures: list[dict[str, Any]]) -> str:
    measure_lines = "\n".join(
        f'  - id="{m.get("id")}" name="{m.get("name")}" '
        f'description="{m.get("description", "")}"'
        for m in measures) or "  (none defined)"

    return f"""A single FMEDA row. Decide whether this failure mode can cause this
system effect, and if so which safety measure would detect it.

COMPONENT      {row.component_name}
FAILURE MODE   {row.failure_mode}
FAILURE RATE   {row.failure_rate_fm} FIT ({row.failure_mode_distribution}% of {row.component_failure_rate} FIT)

LOCAL EFFECT (what circuit simulation observed for this fault)
  {row.local_effect}

SYSTEM EFFECT being considered for this row
  {row.system_effect_title}

SAFETY MEASURES available (you may only choose one of these, by id):
{measure_lines}

Answer with JSON only:
{{
  "residualSafetyViolation": true or false,
  "rationale": "one or two sentences explaining the decision",
  "safetyMeasureId": "the id of the measure that would detect it, or null",
  "coverage": "None" | "Low" | "Medium" | "High"
}}

Guidance:
- residualSafetyViolation is true only if THIS failure mode can plausibly cause
  THIS system effect. If it cannot, answer false and say why.
- coverage describes how well the chosen SAFETY MEASURE detects this fault.
  It is not about the simulation. If no measure applies, coverage is "None".
- The local effect is evidence of what the circuit does, not proof that a
  diagnostic exists."""


class FmedaAiService:
    async def fill_rows(
        self,
        rows: list[FmedaRow],
        effects: list[dict[str, Any]],
        measures: list[dict[str, Any]],
    ) -> list[FmedaRow]:
        by_id = {str(m.get("id")): m for m in measures}
        semaphore = asyncio.Semaphore(CONCURRENCY)

        async def one(row: FmedaRow) -> None:
            async with semaphore:
                await self._fill(row, by_id, measures)

        await asyncio.gather(*(one(r) for r in rows))
        return rows

    async def _fill(self, row: FmedaRow, by_id: dict[str, dict],
                    measures: list[dict[str, Any]]) -> None:
        try:
            reply = await complete_json(_prompt(row, measures), system=_SYSTEM,
                                        max_tokens=600)
        except Exception as exc:                                 # noqa: BLE001
            logger.warning("AI assessment failed for row %s: %s", row.id, exc)
            # Pessimistic, not silent: violation stays True (FmedaRow's own
            # "needs evaluation" default) so row_failure_rates() still counts
            # this row's full rate. Setting it False here would look exactly
            # like an assessed "no violation" to every downstream caller.
            row.residual_safety_violation = True
            row.residual_rationale = (
                "This row could not be assessed automatically -- the assistant "
                "was unavailable. Review it by hand.")
            row.residual_coverage = "None"
            row.residual_source = "unavailable"
            return

        if not isinstance(reply, dict):
            # Same reasoning as the exception branch above -- an unusable
            # reply is unassessed, not "no violation".
            row.residual_safety_violation = True
            row.residual_rationale = (
                "This row could not be assessed automatically -- the reply was "
                "not usable. Review it by hand.")
            row.residual_coverage = "None"
            row.residual_source = "unavailable"
            return

        row.residual_safety_violation = bool(reply.get("residualSafetyViolation"))
        row.residual_rationale = str(reply.get("rationale") or "").strip()

        measure_id = reply.get("safetyMeasureId")
        measure = by_id.get(str(measure_id)) if measure_id else None
        row.residual_safety_measure_id = str(measure["id"]) if measure else None
        row.residual_safety_measure_name = str(measure["name"]) if measure else ""

        coverage = str(reply.get("coverage") or "None")
        row.residual_coverage = coverage if coverage in COVERAGE_RESIDUAL else "None"
        row.residual_source = "ai"
