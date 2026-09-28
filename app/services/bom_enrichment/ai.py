# app/services/bom_enrichment/ai.py
"""The Claude half of the hybrid BOM prefill (feature 8, D1, D3, D8, D11).

One call per BATCH_SIZE distinct rows: Claude picks a leaf from the document's
own candidates and reads ratings from the text and its MPN knowledge. The
answer is untrusted (D3) and validated field by field. propose() never raises:
no key or a failed call reports used=False and the error (D11).
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
from dataclasses import dataclass, field
from typing import Any, Optional

from app.models.part_data import PART_ENUMS, PART_RANGES
from app.services.bom_enrichment.candidates import CandidateSet
from app.services.llm_client import LLMNotConfiguredError, complete_json

logger = logging.getLogger(__name__)

BATCH_SIZE = 20          # rows per call (D1 caps it at 60; a batch this size plus ~8000
                         # output tokens was sitting close to llm_client's 90 s client
                         # timeout -- final review, item 4)
MAX_CONCURRENCY = 8
MAX_TOKENS = 8000
MAX_EVIDENCE = 200
#: Overall wall-clock budget for a whole import's AI prefill (final review,
#: item 4). Past this, unfinished batches are cancelled and their rows fall
#: back to rules-only; the cancellation is recorded as the outcome's error so
#: the "partly failed" warning (pipeline.py) fires for them.
OVERALL_DEADLINE_SECONDS = 150.0

#: The fields Claude may propose, as the prompt describes them. No lambdaRef:
#: a base rate is typed, never inferred.
AI_FIELDS: dict[str, str] = {
    "ratedVoltage": "V. Capacitor rated voltage; transistor U_CE,max or V_DS,max; analog IC maximum "
                    "supply voltage from the MPN's datasheet. NEVER a relay coil voltage, a regulator's "
                    "output voltage, or a Zener/TVS working voltage.",
    "ratedPower": "W. Resistor rated power only.",
    "ratedTemperature": "°C. Maximum rated or operating temperature (the upper end of a range).",
    "ceramicClass": "\"class1\" (C0G/NP0) or \"class2_3\" (X7R, X5R, X6S, Y5V, Z5U). Ceramic capacitors only.",
    "qualityGrade": "\"LL\" only when the text says long life / LL, or the MPN is a known long-life "
                    "series; the evidence must name it. Never \"GP\".",
    "elementCount": "Integer. Number of resistor elements in a network or array.",
    "package": "Package or case code as written, e.g. \"0603\", \"SOT-23\", \"TO-220\".",
    "ledCurrent": "A. LED rated forward current.",
    "contactVoltage": "V. Relay or switch CONTACT rated voltage (not the coil).",
    "contactCurrent": "A. Relay or switch CONTACT rated current.",
    "relayConstruction": "\"plastic\" or \"metal_glass_ceramic\". Relay body.",
    "packageType": "\"window\" or \"fibre\". Optoelectronic package.",
    "material": "\"si\" or \"gaas\". Microwave diode semiconductor material.",
}
_INT_FIELDS = {"elementCount"}


@dataclass(frozen=True)
class AiField:
    value: Any
    evidence: str


@dataclass(frozen=True)
class AiProposal:
    leaf: Optional[str]                 # "class/technology/subtype", validated
    confidence: str                     # "high" | "medium" | "low"
    evidence: str
    fields: dict[str, AiField] = field(default_factory=dict)


@dataclass
class AiOutcome:
    proposals: dict[str, AiProposal]    # row id -> proposal
    used: bool                          # at least one call succeeded
    error: Optional[str] = None
    dropped: int = 0                    # values validation threw away


def build_system(cands: CandidateSet) -> str:
    lines = []
    for c in cands.items:
        extra = []
        if c.codes:
            extra.append("codes " + ",".join(c.codes))
        if c.band:
            b = c.band
            extra.append(f"{b['parameter']} {'<=' if b['op'] == 'le' else '>'} {b['threshold']:g} {b['unit']}")
        if c.per_element:
            extra.append("per element")
        lines.append(f"{c.key_str} | {c.label}" + (f" | {'; '.join(extra)}" if extra else ""))
    fields = "\n".join(f"- {k}: {hint}" for k, hint in AI_FIELDS.items())
    return (
        "You read rows of an electronics Bill of Materials and prepare them for a "
        f"reliability prediction under {cands.norm}.\n\n"
        "For EACH row:\n"
        "1. Pick the ONE best-matching component type from the list below, by its key "
        "(class/technology/subtype), or null when none fits. Use the value, part type, "
        "description, manufacturer and MPN. Give a confidence: \"high\" only when the row "
        "clearly identifies the type, else \"medium\" or \"low\".\n"
        "2. Fill only the fields you can support, each with a short evidence string "
        "(the words you read, or the MPN fact you know). Leave a field out rather than guess.\n\n"
        f"Fields:\n{fields}\n\n"
        "Component types (key | label | notes):\n" + "\n".join(lines) + "\n\n"
        "Answer with JSON only, no prose:\n"
        "{\"rows\": [{\"id\": \"r0\", \"leaf\": \"capacitor/ceramic/mdc\", \"confidence\": \"high\", "
        "\"evidence\": \"MLCC X7R\", \"fields\": {\"ratedVoltage\": {\"value\": 50, \"evidence\": \"50V\"}}}]}"
    )


def build_prompt(rows: list[dict[str, Any]]) -> str:
    return "BOM rows:\n" + json.dumps(rows, ensure_ascii=False)


def _evidence(v: Any) -> str:
    return v.strip()[:MAX_EVIDENCE] if isinstance(v, str) else ""


def _number(v: Any) -> Optional[float]:
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        return None
    try:
        n = float(v.strip().replace(",", ".")) if isinstance(v, str) else float(v)
    except ValueError:
        return None
    return n if math.isfinite(n) else None


def _validate_field(key: str, raw: Any) -> Optional[AiField]:
    value, evidence = (raw.get("value"), _evidence(raw.get("evidence"))) if isinstance(raw, dict) else (raw, "")
    if key in PART_RANGES:
        n = _number(value)
        if n is None or (key in _INT_FIELDS and n != int(n)):
            return None
        lo, hi = PART_RANGES[key]
        return AiField(int(n) if key in _INT_FIELDS else n, evidence) if lo <= n <= hi else None
    if key in PART_ENUMS:
        match = next((a for a in PART_ENUMS[key]
                      if isinstance(value, str) and a.lower() == value.strip().lower()), None)
        if match is None or (key == "qualityGrade" and not evidence):     # D3/D7: LL cites evidence
            return None
        return AiField(match, evidence)
    if key == "package" and isinstance(value, str) and 0 < len(value.strip()) <= 24:
        return AiField(value.strip(), evidence)
    return None


def validate_response(raw: Any, cands: CandidateSet, row_ids: set[str]) -> tuple[dict[str, AiProposal], int]:
    """Keep only what D3 allows: (proposals by row id, number of values dropped)."""
    items = raw.get("rows") if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        return {}, 0
    out: dict[str, AiProposal] = {}
    dropped = 0
    for item in items:
        if not isinstance(item, dict):
            continue
        row_id = item.get("id")
        if not isinstance(row_id, str) or row_id not in row_ids:
            continue
        leaf = item.get("leaf")
        if leaf is not None:
            cand = cands.get(leaf) if isinstance(leaf, str) else None
            dropped += cand is None
            leaf = cand.key_str if cand else None
        conf = str(item.get("confidence") or "").strip().lower()
        fields: dict[str, AiField] = {}
        raw_fields = item.get("fields") if isinstance(item.get("fields"), dict) else {}
        for key, val in raw_fields.items():
            ok = _validate_field(key, val) if key in AI_FIELDS else None
            if ok is None:
                dropped += 1
            else:
                fields[key] = ok
        out[row_id] = AiProposal(leaf=leaf, confidence=conf if conf in ("high", "medium", "low") else "low",
                                 evidence=_evidence(item.get("evidence")), fields=fields)
    return out, dropped


async def propose(rows: list[dict[str, Any]], cands: CandidateSet) -> AiOutcome:
    """Ask Claude about `rows` (dicts with a unique "id"), BATCH_SIZE at a time."""
    if not rows:
        return AiOutcome({}, used=False)
    system = build_system(cands)
    gate = asyncio.Semaphore(MAX_CONCURRENCY)

    async def one(batch: list[dict[str, Any]]):
        async with gate:
            try:
                raw = await complete_json(build_prompt(batch), system=system, max_tokens=MAX_TOKENS)
                # Validation runs inside the try too: a malformed reply shape
                # (e.g. an "id" that is a list) must only drop THIS batch, not
                # blow up the whole gather -> enrich -> route chain (D11).
                return validate_response(raw, cands, {r["id"] for r in batch}), None
            except LLMNotConfiguredError:
                return None, "ANTHROPIC_API_KEY is not configured"
            except Exception as e:  # network, rate limit, truncation, bad JSON, malformed response
                logger.error("BOM prefill AI batch failed: %s", e)
                return None, f"AI call failed: {e}"

    batches = [rows[i:i + BATCH_SIZE] for i in range(0, len(rows), BATCH_SIZE)]
    tasks = [asyncio.ensure_future(one(b)) for b in batches]
    outcome = AiOutcome({}, used=False)

    # asyncio.wait_for's own cancel-and-raise would lose whatever batches DID
    # finish inside the deadline; asyncio.wait with a timeout gives back the
    # done/pending split directly, so the completed batches' proposals still
    # count and only the still-running ones are cancelled.
    done, pending = await asyncio.wait(tasks, timeout=OVERALL_DEADLINE_SECONDS)
    if pending:
        for t in pending:
            t.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        outcome.error = (f"AI prefill timed out after {OVERALL_DEADLINE_SECONDS:g}s "
                         f"({len(pending)} of {len(tasks)} batches unfinished)")

    for t in done:
        ok, err = t.result()
        if ok is None:
            outcome.error = outcome.error or err
            continue
        outcome.used = True
        outcome.proposals.update(ok[0])
        outcome.dropped += ok[1]
    return outcome
