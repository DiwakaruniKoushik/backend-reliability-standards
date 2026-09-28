# app/services/bom_enrichment/pipeline.py
"""Run the BOM prefill over a parsed BOM (feature 8): rules on every row, one
AI proposal per DISTINCT row (a 100-line resistor range is asked about once),
then the per-row merge. Returns one RowPrefill per parsed component, in order,
plus the import summary (D12) and any warnings."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Sequence

from app.services.bom_enrichment import ai
from app.services.bom_enrichment.candidates import candidates_for
from app.services.bom_enrichment.merge import BomRow, RowPrefill, merge_row
from app.services.bom_enrichment.rules import RowText, extract
from app.services.bom_parser import ParsedBomComponent


@dataclass
class EnrichmentResult:
    rows: list[RowPrefill]
    summary: dict[str, Any]
    warnings: list[str] = field(default_factory=list)
    ok: bool = True          # False: the prefill itself failed; rows carry nothing


def skipped(n: int, error: str) -> EnrichmentResult:
    """The result when the prefill itself fails: the import goes on without it
    (D11 -- never a 500 over the prefill)."""
    empty = [RowPrefill(request_set={}, request_drop=(), part_data={}, mapping_confirmed=False,
                        review_reasons=[], leaf_found=False, ratings_filled=0) for _ in range(n)]
    summary = {"rows": n, "typesFound": 0, "ratingsFilled": 0, "needsReview": 0,
               "aiUsed": False, "aiError": f"BOM prefill failed: {error}", "aiDropped": 0}
    return EnrichmentResult(rows=empty, summary=summary, ok=False,
                            warnings=[f"BOM prefill failed ({error}); rows were imported without it."])


def to_bom_row(c: ParsedBomComponent) -> BomRow:
    return BomRow(
        name=c.name,
        text=RowText(value=c.value_model, description=c.description,
                     voltage_col=c.rated_voltage, power_col=c.rated_power,
                     temperature_col=c.rated_temperature, dielectric_col=c.dielectric,
                     package_col=c.package, lambda_ref_col=c.lambda_ref),
        part_type=c.part_type,
        part_type_family=c.family if c.family_source == "deterministic" else None,
    )


_PREFIX = re.compile(r"[A-Za-z_]+")

#: Cap on each text field sent to the AI (final review, item 5): a BOM
#: description/manufacturer/etc. field is free text and could be arbitrarily
#: long, which would bloat the prompt for no gain -- nothing this pipeline
#: reads needs more than a couple of sentences.
_AI_FIELD_MAX_CHARS = 300


def _ai_payload(c: ParsedBomComponent) -> dict[str, str]:
    """What Claude sees for a row; blanks left out. Also the dedupe key, so it
    carries the designator's letters ("R", "Q") but not its number."""
    prefix = _PREFIX.match(c.name)
    pairs = {
        "designator": prefix.group(0) if prefix else None,
        "value": c.value_model, "part_type": c.part_type, "description": c.description,
        "manufacturer": c.manufacturer, "mpn": c.mpn, "voltage": c.rated_voltage,
        "power": c.rated_power, "temperature": c.rated_temperature,
        "dielectric": c.dielectric, "package": c.package,
    }
    return {k: v[:_AI_FIELD_MAX_CHARS] for k, v in pairs.items() if v}


async def enrich(components: Sequence[ParsedBomComponent], *, base_norm: str) -> EnrichmentResult:
    cands = candidates_for(base_norm)
    rows = [to_bom_row(c) for c in components]
    facts = [extract(r.text) for r in rows]

    ids: dict[tuple, str] = {}
    asks: list[dict[str, Any]] = []
    row_ids: list[str] = []
    for c in components:
        payload = _ai_payload(c)
        key = tuple(sorted(payload.items()))
        if key not in ids:
            ids[key] = f"r{len(ids)}"
            asks.append({"id": ids[key], **payload})
        row_ids.append(ids[key])
    outcome = await ai.propose(asks, cands) if cands.items else ai.AiOutcome({}, used=False)

    prefills = [
        merge_row(r, f, outcome.proposals.get(rid), cands, base_norm=base_norm)
        for r, f, rid in zip(rows, facts, row_ids)
    ]
    summary = {
        "rows": len(prefills),
        "typesFound": sum(1 for p in prefills if p.leaf_found),
        "ratingsFilled": sum(p.ratings_filled for p in prefills),
        "needsReview": sum(1 for p in prefills if p.review_reasons),
        "aiUsed": outcome.used,
        "aiError": outcome.error,
        "aiDropped": outcome.dropped + sum(len(p.dropped) for p in prefills),
    }
    warnings: list[str] = []
    if not outcome.used and asks and cands.items:
        warnings.append(f"BOM prefill ran on rules only ({outcome.error or 'AI unavailable'}); "
                        "rows without a type need review.")
    elif outcome.used and outcome.error:
        # Some batches succeeded (aiUsed=True) but at least one failed
        # (aiError set): the rows in the failed batch(es) still need a
        # warning, not just a fully-failed prefill (D11).
        missing = sum(1 for rid in row_ids if rid not in outcome.proposals)
        warnings.append(f"AI answered only part of the BOM ({outcome.error}): "
                        f"{missing} rows got rules only.")
    return EnrichmentResult(rows=prefills, summary=summary, warnings=warnings)
