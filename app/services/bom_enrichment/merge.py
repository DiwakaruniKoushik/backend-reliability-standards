# app/services/bom_enrichment/merge.py
"""Per-row merge of rule facts and the AI proposal (feature 8, D2, D5-D8).

Decides the leaf (a rule pick beats the AI's; a value band fixes the subtype),
every part-data field (each scoped to the parts it applies to, D8), the
draft-request patch, the mapping auto-confirm (D6) and the review reasons.
Pure: pipeline.py runs the rules and the AI first.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from app.models.part_data import PART_ENUMS, PART_RANGES
from app.services.bom_enrichment.ai import AiField, AiProposal
from app.services.bom_enrichment.candidates import Candidate, CandidateSet
from app.services.bom_enrichment.rules import Found, RuleFacts, RowText, match_codes

DATA_BOOK_NORMS = ("SN29500", "IEC62380")
NORM_LABEL = {"SN29500": "SN 29500", "IEC62380": "IEC 62380", "Custom": "IEC 61709"}
HINT_KEYS = ("parsed_family", "parsed_base_class", "parsed_base_technology")
AI_VOLTAGE_CLASSES = {"transistor", "analog", "analog_hf"}

#: Part-Type family -> leaf families that do not contradict it. The Part-Type
#: table speaks IEC 62380 (a TVS is a protection device, an NTC a resistor).
COMPATIBLE_FAMILIES: dict[str, set[str]] = {
    "other_passive": {"discrete_semi"},     # TVS / suppressor diodes
    "resistor": {"other_passive"},          # thermistors
    "inductor": {"other_passive"},          # ferrite beads as filters
    "energy_device": {"ic"},                # DC-DC converters as regulators
}

PART_LABEL: dict[str, str] = {
    "leaf": "Part type", "mapping": "IEC 61709 mapping", "elementCount": "Element count",
    "lambdaRef": "λ_ref", "ratedVoltage": "Rated voltage", "ratedPower": "Rated power",
    "ratedTemperature": "Rated temperature", "ceramicClass": "Ceramic class",
    "qualityGrade": "Quality grade", "package": "Package", "ledCurrent": "LED rated current",
    "contactVoltage": "Contact voltage", "contactCurrent": "Contact current",
    "relayConstruction": "Relay construction", "packageType": "Package type",
    "material": "Material",
}
_UNIT = {"ratedVoltage": "V", "contactVoltage": "V", "ratedPower": "W", "ratedTemperature": "°C",
         "ledCurrent": "A", "contactCurrent": "A", "lambdaRef": "FIT"}


@dataclass(frozen=True)
class BomRow:
    name: str
    text: RowText
    part_type: Optional[str] = None
    part_type_family: Optional[str] = None    # from bom_parser's deterministic table


@dataclass
class RowPrefill:
    request_set: dict[str, Any]
    request_drop: tuple[str, ...]
    part_data: dict[str, dict[str, Any]]
    mapping_confirmed: bool
    review_reasons: list[str]
    leaf_found: bool
    ratings_filled: int
    dropped: list[str] = field(default_factory=list)


def fmt(key: str, value: Any) -> str:
    unit = _UNIT.get(key)
    shown = f"{value:g}" if isinstance(value, float) else str(value)
    return f"{shown} {unit}" if unit else shown


def _triple(t: tuple[str, str, str]) -> dict[str, str]:
    return {"component_class": t[0], "technology": t[1], "subtype": t[2]}


def _same(a: Any, b: Any) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
        return abs(a - b) <= 0.01 * max(abs(a), abs(b))
    return a == b


def _valid(key: str, value: Any) -> bool:
    if key in PART_RANGES:
        lo, hi = PART_RANGES[key]
        return isinstance(value, (int, float)) and not isinstance(value, bool) and lo <= value <= hi
    if key in PART_ENUMS:
        return value in PART_ENUMS[key]
    return value is not None


def _field(value: Any, source: str, evidence: str, confidence: str) -> dict[str, Any]:
    return {"value": value, "source": source, "evidence": evidence, "confidence": confidence}


def _rule_leaf(facts: RuleFacts, cands: CandidateSet) -> Optional[tuple[Candidate, str]]:
    hits = [(c, ev) for c in cands.items if c.codes
            for ev in [match_codes(facts.code_tokens, c.codes)] if ev]
    if len(hits) == 1:
        return hits[0]
    if not hits and facts.ceramic_class:
        derived = [c for c in cands.items if c.derives.get("ceramic_class") == facts.ceramic_class.value]
        if len(derived) == 1:
            return derived[0], facts.ceramic_class.evidence
    return None


def _band_value(c: Candidate, facts: RuleFacts) -> Optional[float]:
    param = (c.band or {}).get("parameter")
    if param == "resistance":
        return facts.resistance_ohms
    if param == "current" and facts.rated_current is not None:
        return float(facts.rated_current.value)  # type: ignore[arg-type]
    return None


def _in_band(band: dict, v: float) -> bool:
    return v <= band["threshold"] if band["op"] == "le" else v > band["threshold"]


def _rule_values(facts: RuleFacts) -> dict[str, Optional[Found]]:
    u = i = None
    if facts.contact is not None:
        volts, amps = facts.contact.value  # type: ignore[misc]
        u, i = Found(volts, facts.contact.evidence), Found(amps, facts.contact.evidence)
    return {
        "ratedVoltage": facts.rated_voltage, "ratedPower": facts.rated_power,
        "ratedTemperature": facts.rated_temperature, "ceramicClass": facts.ceramic_class,
        "qualityGrade": facts.long_life, "elementCount": facts.element_count,
        "package": facts.package, "ledCurrent": facts.rated_current,
        "contactVoltage": u, "contactCurrent": i, "lambdaRef": facts.lambda_ref,
    }


def _scope(key: str, family: Optional[str], leaf: Optional[Candidate], base_norm: str, *, ai: bool) -> bool:
    """Does field `key` apply to this part? (D8, spec section 5.)"""
    if key == "ratedVoltage":
        return family == "capacitor" or (ai and leaf is not None and (
            leaf.mapping[0] in AI_VOLTAGE_CLASSES or leaf.key[0] in AI_VOLTAGE_CLASSES))
    rules = {
        "ratedPower": family == "resistor",
        "ratedTemperature": family is not None,
        "ceramicClass": family == "capacitor",
        "qualityGrade": family == "capacitor",
        "elementCount": leaf is not None and leaf.per_element,
        "package": True,
        "ledCurrent": leaf is not None and leaf.led_current,
        "contactVoltage": family in ("relay", "switch"),
        "contactCurrent": family in ("relay", "switch"),
        "relayConstruction": family == "relay",
        "packageType": leaf is not None and leaf.mode_input == "package_type",
        "material": leaf is not None and leaf.mode_input == "material",
        "lambdaRef": base_norm == "Custom" and not ai,
    }
    return rules.get(key, False)


def merge_row(row: BomRow, facts: RuleFacts, ai: Optional[AiProposal],
              cands: CandidateSet, *, base_norm: str) -> RowPrefill:
    part: dict[str, dict[str, Any]] = {}
    dropped: list[str] = []
    notes: list[str] = []
    leaf_field: dict[str, Any] = {}

    # -- leaf: rule beats AI (D2); the value band fixes the subtype (D5) ------
    rule_pick = _rule_leaf(facts, cands)
    ai_leaf = cands.get(ai.leaf) if ai and ai.leaf else None
    leaf: Optional[Candidate] = None
    if rule_pick:
        leaf, ev = rule_pick
        leaf_field = _field(_triple(leaf.key), "rule", ev, "high")
        if ai_leaf and ai_leaf.key != leaf.key:
            notes.append(f"BOM text says '{leaf.label}'; AI suggested '{ai_leaf.label}'")
            leaf_field["conflict"] = {"value": _triple(ai_leaf.key), "source": "ai", "evidence": ai.evidence}
    elif ai_leaf:
        leaf = ai_leaf
        leaf_field = _field(_triple(leaf.key), "ai", ai.evidence or "AI", ai.confidence)
        if ai.confidence != "high":
            notes.append(f"AI picked this type with {ai.confidence} confidence")
    if leaf is not None and leaf.band:
        v = _band_value(leaf, facts)
        hit = next((s for s in cands.siblings(leaf) if s.band and _in_band(s.band, v)), None) \
            if v is not None else None
        if hit is not None and hit.key != leaf.key:
            by = "AI" if leaf_field["source"] == "ai" else "the BOM text"
            notes.append(f"The value '{row.text.value}' puts it in '{hit.label}'; {by} picked '{leaf.label}'")
            leaf_field = {**_field(_triple(hit.key), "rule", f"Value: {row.text.value} (value band)", "high"),
                          "conflict": {"value": _triple(leaf.key), "source": leaf_field["source"],
                                       "evidence": leaf_field["evidence"]}}
            leaf = hit
    if leaf is not None and row.part_type_family and leaf.family != row.part_type_family \
            and leaf.family not in COMPATIBLE_FAMILIES.get(row.part_type_family, set()):
        notes.append(f"Part Type '{row.part_type}' does not match '{leaf.label}'")
    if leaf is not None:
        if notes:
            leaf_field["note"] = "; ".join(notes)
        part["leaf"] = leaf_field

    # -- fields: rule beats AI, each scoped to the parts it applies to --------
    family = leaf.family if leaf else row.part_type_family
    rules = _rule_values(facts)
    ai_fields: dict[str, AiField] = ai.fields if ai else {}
    for key in list(rules) + [k for k in ai_fields if k not in rules]:
        r = rules.get(key)
        if r is not None and not _scope(key, family, leaf, base_norm, ai=False):
            r = None
        elif r is not None and not _valid(key, r.value):
            # D3: an out-of-range rule value is untrusted input too -- it must
            # be dropped AND noted/counted, not silently discarded (unlike a
            # plain out-of-scope field, which is simply not applicable here).
            dropped.append(f"{row.name}: BOM {PART_LABEL.get(key, key)} {fmt(key, r.value)} "
                           "is out of range and was dropped")
            r = None
        a = ai_fields.get(key)
        if a is not None and not (_scope(key, family, leaf, base_norm, ai=True) and _valid(key, a.value)):
            a = None
        if a is not None and key == "ratedVoltage" and r is None and leaf is not None \
                and leaf.family == "ic" and any(_same(a.value, v) for v in facts.voltages):
            dropped.append(f"{row.name}: AI voltage {fmt(key, a.value)} is printed on the row "
                           "(an output or nominal voltage, not a maximum)")
            a = None
        if r is not None:
            f = _field(r.value, "rule", r.evidence, "high")
            if a is not None and not _same(r.value, a.value):
                f["note"] = f"BOM text says {fmt(key, r.value)}; AI says {fmt(key, a.value)}"
                f["conflict"] = {"value": a.value, "source": "ai", "evidence": a.evidence}
            part[key] = f
        elif a is not None:
            part[key] = _field(a.value, "ai", a.evidence or "AI", ai.confidence if ai else "low")

    # -- mapping auto-confirm (D6) and the draft-request patch (D5) -----------
    data_book = base_norm in DATA_BOOK_NORMS
    auto = bool(data_book and leaf is not None and not leaf.ambiguous
                and part["leaf"]["confidence"] == "high" and "note" not in part["leaf"])
    if auto:
        part["mapping"] = _field(_triple(leaf.mapping), part["leaf"]["source"],
                                 "Auto-confirmed: unambiguous type, high-confidence pick", "high")
    req: dict[str, Any] = {}
    drop: tuple[str, ...] = ()
    if leaf is not None:
        if data_book:
            req["base_component"] = _triple(leaf.key)
            req["component"] = _triple(leaf.mapping)
        else:
            req["component"] = _triple(leaf.key)
        drop = HINT_KEYS
        if leaf.per_element and "elementCount" in part:
            req["element_count"] = int(part["elementCount"]["value"])
        if auto and leaf.derives:
            req["failure_mode"] = dict(leaf.derives)      # as MappingReview's Confirm does
    if base_norm == "Custom" and "lambdaRef" in part:
        req["lambda_ref"] = float(part["lambdaRef"]["value"])

    reasons = [f"{PART_LABEL[k]}: {f['note']}" for k, f in part.items() if f.get("note")]
    if leaf is None:
        reasons.insert(0, f"No {NORM_LABEL.get(base_norm, base_norm)} type found for this row")
    req["needs_review"] = bool(reasons)
    return RowPrefill(
        request_set=req, request_drop=drop, part_data=part, mapping_confirmed=auto,
        review_reasons=reasons, leaf_found=leaf is not None,
        ratings_filled=sum(1 for k in part if k not in ("leaf", "mapping", "package")),
        dropped=dropped,
    )
