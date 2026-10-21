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

NO EXPLICIT VERDICT IS A FAILURE, NOT A "NO"
    "The call failed" is not the only way to come back without an answer.
    complete_json does no schema validation, so a reply can arrive that is a
    well-formed dict and still contain no verdict: the key missing entirely
    (a truncated or chatty answer), or present as null. Those are the SAME
    situation as a network error -- nobody assessed the row -- and are routed
    to the same unavailable path, because the alternative is the exact
    inversion this module exists to prevent: the row would read False, drop
    out of the safety-related total, IMPROVE SPFM, and be badged "AI" as
    though a safety engineer's assistant had cleared it.

    The verdict must be a JSON boolean and nothing else. `true` and `false`
    are both real answers -- "false" is how a row records that this mode
    cannot cause this effect, which is a legitimate and common outcome. The
    string "false", or 0/1, is a model formatting an answer rather than
    giving one, and is rejected: guessing at intent here is guessing at a
    safety verdict. (Python's isinstance(1, bool) is False, so integers fall
    through to the same branch.)

IEC 61508 DOCUMENTS (feature 19)
    A document whose safetyStandard is IEC61508 gets its own system prompt and
    task (_SYSTEM_61508, _prompt_61508): the verdict is a failure class, "safe"
    | "dangerous" | "noEffect" per IEC 61508-4, instead of a boolean. The same
    rules hold. The class must be one of those three strings or the row is
    unassessed, which under 61508 means dangerous with DC "None" (its full
    rate lands in lambda_DU, the pessimistic side of the SFF). A safety
    measure and a DC band are only claimed on a dangerous row, and only with a
    measure from the user's list: a safe or no-effect row, or a dangerous row
    whose measure id is unknown, gets no measure and DC "None". The rationale,
    measure, band and provenance reuse the residual fields, and
    residualSafetyViolation is set to class == "dangerous" so every reader of
    that field stays correct. The ISO 26262 prompt and path are untouched.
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


def _prompt(row: FmedaRow, measures: list[dict[str, Any]],
           simulated: bool = True) -> str:
    """Build the per-row prompt. `simulated` selects between two evidence
    bases, not two schemas -- the JSON asked for, the measure vocabulary, and
    the rest of the guidance are identical either way, because what the
    assistant may decide and how a bad reply is handled (see _mark_unassessed)
    must not depend on where the row came from.

    simulated=True (default -- the historical, and still the only, path when
    a document runs SPICE fault simulation): the row carries a LOCAL EFFECT --
    what the campaign actually observed for this fault -- and the model judges
    against that observation, per the file header's "evidence, not the
    answer" rule.

    simulated=False (a "standards" document, e.g. built from a BOM alone: see
    app/models/reliability_document.py's analysisMode): there is no circuit
    evidence to give the model at all, so the LOCAL EFFECT block is dropped
    entirely rather than filled with a placeholder string, and the task is
    reframed accordingly -- reason from the failure mode straight to its
    plausible system effect, then to whether a listed measure would catch it
    and at what coverage band. The one guidance line that presupposes an
    observation (the local effect) is dropped with it; nothing else changes.
    """
    measure_lines = "\n".join(
        f'  - id="{m.get("id")}" name="{m.get("name")}" '
        f'description="{m.get("description", "")}"'
        for m in measures) or "  (none defined)"

    if simulated:
        task = ("A single FMEDA row. Decide whether this failure mode can cause this\n"
                "system effect, and if so which safety measure would detect it.")
        local_effect_section = (
            f"\nLOCAL EFFECT (what circuit simulation observed for this fault)\n"
            f"  {row.local_effect}\n")
        local_effect_guidance = (
            "\n- The local effect is evidence of what the circuit does, not proof that a\n"
            "  diagnostic exists.")
    else:
        task = ("A single FMEDA row, assessed WITHOUT circuit simulation (a\n"
                "standards-only analysis -- there is no observed circuit behaviour for\n"
                "this fault). Reason from the failure mode to its plausible system\n"
                "effect, then decide whether any listed safety measure would detect\n"
                "it, and at what coverage band.")
        local_effect_section = ""
        local_effect_guidance = ""

    # The mode's label is what the engineer named it; a custom mode's meaning
    # often lives in its description (feature batch 13-17), so the model gets
    # both. Omitted, not left blank, when there is none.
    description_line = (f"\nDESCRIPTION    {row.mode_description.strip()}"
                        if (row.mode_description or "").strip() else "")

    return f"""{task}

COMPONENT      {row.component_name}
FAILURE MODE   {row.failure_mode}{description_line}
FAILURE RATE   {row.failure_rate_fm} FIT ({row.failure_mode_distribution}% of {row.component_failure_rate} FIT)
{local_effect_section}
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
  It is not about the simulation. If no measure applies, coverage is "None".{local_effect_guidance}"""


_SYSTEM_61508 = (
    "You are a functional-safety engineer completing an FMEDA under IEC 61508. "
    "You answer only with JSON."
)

#: The IEC 61508-4 failure classes the 61508 reply may carry, in the exact
#: spelling FmedaRow.failure_class stores.
FAILURE_CLASSES = ("safe", "dangerous", "noEffect")


def _prompt_61508(row: FmedaRow, measures: list[dict[str, Any]],
                  simulated: bool = True) -> str:
    """The per-row prompt for an IEC 61508 document. Same structure and the
    same two evidence bases as _prompt (see there for what `simulated`
    changes); what differs is the question: a failure class against the
    safety function instead of a yes/no violation of a safety goal, with the
    IEC 61508-4 definitions spelled out so "safe" is not used for a failure
    that simply has no effect (that would inflate the SFF)."""
    measure_lines = "\n".join(
        f'  - id="{m.get("id")}" name="{m.get("name")}" '
        f'description="{m.get("description", "")}"'
        for m in measures) or "  (none defined)"

    if simulated:
        task = ("A single FMEDA row. Classify this failure mode against this safety\n"
                "function as safe, dangerous or no effect, and if it is dangerous,\n"
                "decide which safety measure would detect it.")
        local_effect_section = (
            f"\nLOCAL EFFECT (what circuit simulation observed for this fault)\n"
            f"  {row.local_effect}\n")
        local_effect_guidance = (
            "\n- The local effect is evidence of what the circuit does, not proof that a\n"
            "  diagnostic exists.")
    else:
        task = ("A single FMEDA row, assessed WITHOUT circuit simulation (a\n"
                "standards-only analysis: there is no observed circuit behaviour for\n"
                "this fault). Reason from the failure mode to its plausible effect on\n"
                "the safety function, classify it as safe, dangerous or no effect, and\n"
                "if it is dangerous decide whether any listed safety measure would\n"
                "detect it, and at what diagnostic coverage band.")
        local_effect_section = ""
        local_effect_guidance = ""

    description_line = (f"\nDESCRIPTION    {row.mode_description.strip()}"
                        if (row.mode_description or "").strip() else "")

    return f"""{task}

COMPONENT      {row.component_name}
FAILURE MODE   {row.failure_mode}{description_line}
FAILURE RATE   {row.failure_rate_fm} FIT ({row.failure_mode_distribution}% of {row.component_failure_rate} FIT)
{local_effect_section}
SAFETY FUNCTION (the system effect being considered for this row)
  {row.system_effect_title}

SAFETY MEASURES available (you may only choose one of these, by id):
{measure_lines}

Answer with JSON only:
{{
  "failureClass": "safe" | "dangerous" | "noEffect",
  "rationale": "one or two sentences explaining the classification",
  "safetyMeasureId": "the id of the measure that would detect it, or null",
  "coverage": "None" | "Low" | "Medium" | "High"
}}

Definitions (IEC 61508-4):
- "dangerous": the failure can put THIS safety function in a failed state, or
  prevent it from acting on demand.
- "safe": the failure results in a spurious trip of THIS safety function, or
  moves the system to its safe state.
- "noEffect": neither of the above; the failure plays no part in THIS safety
  function. Do NOT call such a failure "safe": that would inflate the safe
  failure fraction.

Guidance:
- safetyMeasureId and coverage apply only to a dangerous failure. For a safe or
  noEffect failure answer null and "None".
- coverage is the diagnostic coverage of the chosen SAFETY MEASURE for this
  fault: "Low" 60 %, "Medium" 90 %, "High" 99 %. It is not about the
  simulation. If no listed measure detects the failure, answer null and "None".{local_effect_guidance}"""


def _mark_unassessed(row: FmedaRow, because: str) -> None:
    """Record that nobody assessed this row -- the one shape that state takes.

    Every "we did not get an answer" branch funnels through here so they
    cannot drift apart: violation True (FmedaRow's "needs evaluation"
    default, which keeps the row's FULL rate in SPFM/LFM), coverage "None"
    and no measure (none was ever identified, so none may be claimed), and
    residualSource "unavailable" so the editor badges the row unassessed
    instead of attributing a verdict to the assistant.
    """
    row.residual_safety_violation = True
    row.residual_rationale = (
        f"This row could not be assessed automatically -- {because}. "
        "Review it by hand.")
    row.residual_safety_measure_id = None
    row.residual_safety_measure_name = ""
    row.residual_coverage = "None"
    row.residual_source = "unavailable"


def _mark_unassessed_61508(row: FmedaRow, because: str) -> None:
    """The IEC 61508 shape of "nobody assessed this row": everything
    _mark_unassessed writes, plus failureClass "dangerous". With DC "None"
    that puts the row's full rate in lambda_DU, so a failed call can only
    lower the SFF, never raise it."""
    _mark_unassessed(row, because)
    row.failure_class = "dangerous"


class FmedaAiService:
    async def fill_rows(
        self,
        rows: list[FmedaRow],
        effects: list[dict[str, Any]],
        measures: list[dict[str, Any]],
        simulated: bool = True,
        standard: str = "ISO26262",
    ) -> list[FmedaRow]:
        """Assess every row concurrently (bounded by CONCURRENCY).

        `simulated` selects the prompt's evidence base (see _prompt) for
        EVERY row in this call -- it is a document-level choice (analysisMode
        on app/models/reliability_document.py), not a per-row one, so callers
        pass one flag for the whole batch. Defaults True: the historical
        behaviour for every existing caller that has not been updated to read
        a document's analysisMode.

        `standard` is the document's safetyStandard, also document-level.
        "IEC61508" routes every row through _fill_61508 (failure class
        instead of a violation verdict, see the file header); anything else
        is the ISO 26262 path, unchanged.
        """
        by_id = {str(m.get("id")): m for m in measures}
        semaphore = asyncio.Semaphore(CONCURRENCY)
        fill = self._fill_61508 if standard == "IEC61508" else self._fill

        async def one(row: FmedaRow) -> None:
            async with semaphore:
                await fill(row, by_id, measures, simulated)

        await asyncio.gather(*(one(r) for r in rows))
        return rows

    async def _fill(self, row: FmedaRow, by_id: dict[str, dict],
                    measures: list[dict[str, Any]], simulated: bool = True) -> None:
        try:
            reply = await complete_json(_prompt(row, measures, simulated),
                                        system=_SYSTEM, max_tokens=600)
        except Exception as exc:                                 # noqa: BLE001
            logger.warning("AI assessment failed for row %s: %s", row.id, exc)
            # Pessimistic, not silent: violation stays True (FmedaRow's own
            # "needs evaluation" default) so row_failure_rates() still counts
            # this row's full rate. Setting it False here would look exactly
            # like an assessed "no violation" to every downstream caller.
            _mark_unassessed(row, "the assistant was unavailable")
            return

        if not isinstance(reply, dict):
            # Same reasoning as the exception branch above -- an unusable
            # reply is unassessed, not "no violation".
            _mark_unassessed(row, "the reply was not usable")
            return

        # A dict is not yet an answer. complete_json validates no schema, so
        # the verdict key can be missing (truncated or chatty reply) or null,
        # and bool() turned every one of those into False -- an assessed "this
        # mode cannot violate the safety goal", which zeroes the row's
        # contribution, raises SPFM and badges the row "AI". A verdict is an
        # explicit JSON boolean or it is not a verdict; see the file header for
        # why "false"/0/1 are rejected rather than coerced.
        verdict = reply.get("residualSafetyViolation")
        if not isinstance(verdict, bool):
            logger.warning(
                "AI reply for row %s carried no boolean verdict (%r)",
                row.id, verdict)
            _mark_unassessed(
                row, "the assistant returned no explicit safety verdict")
            return

        row.residual_safety_violation = verdict
        row.residual_rationale = str(reply.get("rationale") or "").strip()

        measure_id = reply.get("safetyMeasureId")
        measure = by_id.get(str(measure_id)) if measure_id else None
        row.residual_safety_measure_id = str(measure["id"]) if measure else None
        row.residual_safety_measure_name = str(measure["name"]) if measure else ""

        coverage = str(reply.get("coverage") or "None")
        row.residual_coverage = coverage if coverage in COVERAGE_RESIDUAL else "None"
        row.residual_source = "ai"

    async def _fill_61508(self, row: FmedaRow, by_id: dict[str, dict],
                          measures: list[dict[str, Any]],
                          simulated: bool = True) -> None:
        """_fill for an IEC 61508 document. Same failure handling (every "no
        answer" branch is unassessed, here dangerous with DC None), a failure
        class in place of the boolean verdict."""
        try:
            reply = await complete_json(_prompt_61508(row, measures, simulated),
                                        system=_SYSTEM_61508, max_tokens=600)
        except Exception as exc:                                 # noqa: BLE001
            logger.warning("AI assessment failed for row %s: %s", row.id, exc)
            _mark_unassessed_61508(row, "the assistant was unavailable")
            return

        if not isinstance(reply, dict):
            _mark_unassessed_61508(row, "the reply was not usable")
            return

        # The class is one of the three exact strings or it is no answer. A
        # missing, null or misspelled class must not be guessed into "safe"
        # (that would raise the SFF on a row nobody classified).
        failure_class = reply.get("failureClass")
        if not isinstance(failure_class, str) or failure_class not in FAILURE_CLASSES:
            logger.warning(
                "AI reply for row %s carried no valid failure class (%r)",
                row.id, failure_class)
            _mark_unassessed_61508(
                row, "the assistant returned no valid failure class")
            return

        row.failure_class = failure_class
        row.residual_safety_violation = failure_class == "dangerous"
        row.residual_rationale = str(reply.get("rationale") or "").strip()

        # A measure and its DC are only claimed on a dangerous row, and only
        # with a measure from the user's list: DC without a real diagnostic
        # behind it would move rate from lambda_DU to lambda_DD on nothing.
        measure_id = reply.get("safetyMeasureId")
        measure = (by_id.get(str(measure_id))
                   if measure_id and failure_class == "dangerous" else None)
        row.residual_safety_measure_id = str(measure["id"]) if measure else None
        row.residual_safety_measure_name = str(measure["name"]) if measure else ""

        coverage = str(reply.get("coverage") or "None")
        row.residual_coverage = (
            coverage if measure and coverage in COVERAGE_RESIDUAL else "None")
        row.residual_source = "ai"
