# app/services/bom_parser.py

"""
BOM (Bill of Materials) Parser Service (reliability-standards)

Parses an uploaded Excel/CSV Bill of Materials into draft reliability
components -- the BOM-upload counterpart to app/services/netlist_parser.py.
Same hybrid design, same taxonomy hints, same classifier: deterministic where
a Part-Type column makes the answer unambiguous, LLM only where it does not.

WHAT IS DIFFERENT FROM A NETLIST
    A netlist enumerates SPICE elements with an unambiguous first-character
    type code (an 'R' can never be mis-typed). A BOM has no such guarantee: the
    only classification signal is whatever text a human put in a "Part Type" /
    "Category" column (or its absence), plus Description/MPN/Value. So instead
    of a first-character routing table, this module keys a deterministic
    synonym table on NORMALIZED PART-TYPE TEXT, and falls back to the SAME
    Anthropic classifier the netlist parser uses for anything the table does
    not recognize.

    A BOM also carries fields a netlist has no concept of: Quantity (which may
    mean "N distinct designators" or "N copies of one part", see EXPANSION
    below), Manufacturer and MPN (pure passthrough traceability metadata).

COLUMN MAPPING IS SUPPLIED, NOT AUTO-DETECTED HERE
    The frontend's guided-import modal auto-detects headers client-side and
    lets the user confirm/edit the mapping before the file is even uploaded
    (see docs/planning/feature-01-bom-upload.md). This service therefore takes
    the CONFIRMED mapping as an argument -- {our_field: their_column_header} --
    and simply applies it. It never guesses a header on its own; an unmapped
    field (empty entry) or a column absent from the file just yields no value
    for that field on every row.

EXPANSION (grouped / range designators, quantity multiplier)
    A raw RefDes cell is expanded into ONE OR MORE payloads before anything
    else happens to the row:
      "R1"          -> one payload, name="R1"
      "R1,R2,R3"    -> three payloads, one per designator
      "R1-R3"       -> three payloads (same as above; a range is sugar for the
                       comma-separated form)
      "R1, R2-R4"   -> four payloads (comma list of tokens, each independently
                       range-expanded)
    quantity is a MULTIPLIER, not a count of rows: a row that expands to MORE
    THAN ONE designator produces that many payloads, each quantity=1 (the
    designators already enumerate the individual parts -- multiplying would
    double-count). A row that expands to exactly ONE designator uses the
    mapped Quantity column instead, defaulting to 1: this is what lets a BOM
    line like "U7, Qty=1" and a line like "<generic cap>, Qty=100" both round-
    trip correctly without a schema that distinguishes the two cases up front.

CLASSIFICATION: DETERMINISTIC FIRST, LLM FOR THE REST
    DETERMINISTIC_PART_TYPE below is a small, deliberately CONSERVATIVE
    synonym table: every entry maps to a family/base_class pair this module is
    confident about (corroborated by netlist_parser.py's own classifier
    guidance, or a literal 1:1 name match against the live taxonomies). A part
    type NOT in the table -- an unusual category, a typo, a manufacturer's own
    jargon -- falls through to the classifier rather than getting a confident-
    looking wrong answer from a guessed synonym.

    The LLM path REUSES netlist_parser.py's classify infrastructure wholesale
    (`_build_classify_system`, `VALID_FAMILIES`/`VALID_BASE_CLASSES`, and
    `NetlistParser._coerce_classification`) rather than re-deriving a second
    prompt that could drift from the first: both parsers are answering the
    exact same two-axis question ("IEC 61709 family? IEC 62380 class?") about
    a physical part, and the classifier does not care whether the caller found
    the part in a netlist or a spreadsheet. Only the CALLER-side of the
    exchange differs -- what goes into the per-component payload the model
    sees (Part Type + Description + MPN + Value here, vs SPICE element type +
    model name for a netlist).

    No LLM call happens during preview -- only on import (i.e. only when
    `BomParser.parse()` is actually invoked), matching the decision recorded in
    docs/planning/feature-01-bom-upload.md.

DRAFT PAYLOAD SHAPE, AND WHY THIS PARSER BUILDS THE `request` DICT ITSELF
    netlist_parser.py returns flat family/base_class fields and leaves it to
    the ROUTE to assemble `draft_request` (parsed_family / parsed_base_class /
    source_kind). This parser instead returns the FULLY-ASSEMBLED draft
    payload per component -- {name, valueModel, quantity, manufacturer, mpn,
    request} -- because a BOM row already carries several more envelope fields
    (quantity/manufacturer/mpn) than a netlist row does, and building the
    complete payload here means the future import route only has to call
    `create_draft_component(**payload_minus_request, draft_request=payload["request"])`
    per row rather than re-deriving the same assembly the parser already did.

    `request` carries `parsed_family` / `parsed_base_class` (only when
    resolved -- an unresolved axis is simply absent, matching the netlist
    route's convention) plus an explicit `needs_review` boolean (always
    present, unlike the two hints): a BOM row's review state is a definite
    yes/no the moment classification finishes, so leaving it implicit would
    make the future route re-derive from hint presence what this parser
    already determined authoritatively.

THIS MODULE DOES NOT TOUCH THE DATABASE
    `parse()` / `parse_bom_content()` return data; they never create a
    component, never write a BomImport record. Wiring that up (the
    import-bom route, calling create_draft_component + record_bom_import per
    row) is a separate change -- this module is the parsing + classification
    layer underneath it, exactly as netlist_parser.py is underneath
    parse-netlist.

Carries over the Excel/CSV read skeleton (openpyxl for .xlsx, stdlib csv for
.csv) from slikworks-fmeda-backend/app/services/bom_parser.py. Dropped
entirely: that module's POC_COMPONENT_DATA (hardcoded MIL-HDBK-217F FIT
rates/failure modes) -- this module targets IEC 61709/62380 via the real
engine (app/engine/), not a MIL-HDBK point estimate.
"""

from __future__ import annotations

import csv
import io
import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from openpyxl import load_workbook

from app.services.llm_client import LLMNotConfiguredError, complete_json
from app.services.netlist_parser import (
    VALID_BASE_CLASSES,
    VALID_FAMILIES,
    NetlistParser,
    _build_classify_system,
)

logger = logging.getLogger(__name__)


# ============================================================================
# COLUMN MAPPING
# ============================================================================

# OUR fields, in the order they read most naturally in a mapping panel. The
# caller's `mapping` dict may supply any subset of these keys; a field with no
# entry (or whose header is not found in the file) simply has no value on
# every row. Only "name" is required -- enforced per-row in parse(), not here.
MAPPABLE_FIELDS: Tuple[str, ...] = (
    "name",
    "valueModel",
    "partType",
    "description",
    "manufacturer",
    "mpn",
    "quantity",
    # Optional rating columns read by the BOM prefill's rules (feature 8, D9).
    "ratedVoltage",
    "ratedPower",
    "ratedTemperature",
    "dielectric",
    "package",
    "lambdaRef",
)

#: MAPPABLE_FIELDS key -> ParsedBomComponent attribute, for the rating columns.
_RATING_COLUMNS: Dict[str, str] = {
    "ratedVoltage": "rated_voltage",
    "ratedPower": "rated_power",
    "ratedTemperature": "rated_temperature",
    "dielectric": "dielectric",
    "package": "package",
    "lambdaRef": "lambda_ref",
}


# ============================================================================
# DETERMINISTIC PART-TYPE -> IEC CLASSIFICATION
# ============================================================================

# Normalized (lowercased, stripped) Part-Type text -> (family, base_class).
# Deliberately CONSERVATIVE: only entries this module is confident about (see
# the module docstring). Anything not listed here -> the LLM classifier, never
# a guessed mapping. Either element of a tuple may be None when only one axis
# is confidently implied by the part type text.
DETERMINISTIC_PART_TYPE: Dict[str, Tuple[Optional[str], Optional[str]]] = {
    # -- resistor family -------------------------------------------------
    "resistor": ("resistor", "resistor"),
    "res": ("resistor", "resistor"),
    "resistors": ("resistor", "resistor"),
    "potentiometer": ("resistor", "potentiometer"),
    "pot": ("resistor", "potentiometer"),
    "trimmer": ("resistor", "potentiometer"),
    "thermistor": ("resistor", "thermistor"),
    "ntc": ("resistor", "thermistor"),
    "ptc": ("resistor", "thermistor"),
    # -- capacitor family -------------------------------------------------
    "capacitor": ("capacitor", "capacitor"),
    "cap": ("capacitor", "capacitor"),
    "capacitors": ("capacitor", "capacitor"),
    # -- inductor family ----------------------------------------------------
    "inductor": ("inductor", "inductor"),
    "coil": ("inductor", "inductor"),
    "choke": ("inductor", "inductor"),
    "ferrite bead": ("inductor", "inductor"),
    "transformer": ("inductor", "transformer"),
    # -- discrete_semi family -------------------------------------------
    "diode": ("discrete_semi", "diode"),
    "rectifier": ("discrete_semi", "diode"),
    "zener": ("discrete_semi", "diode"),
    "zener diode": ("discrete_semi", "diode"),
    "schottky diode": ("discrete_semi", "diode"),
    "transistor": ("discrete_semi", "transistor"),
    "bjt": ("discrete_semi", "transistor"),
    "mosfet": ("discrete_semi", "transistor"),
    "fet": ("discrete_semi", "transistor"),
    "jfet": ("discrete_semi", "transistor"),
    "thyristor": ("discrete_semi", "thyristor"),
    "triac": ("discrete_semi", "thyristor"),
    "scr": ("discrete_semi", "thyristor"),
    # -- ic family ------------------------------------------------------
    "ic": ("ic", "ic"),
    "integrated circuit": ("ic", "ic"),
    "microcontroller": ("ic", "ic"),
    "mcu": ("ic", "ic"),
    # -- optoelectronic family -------------------------------------------
    "led": ("optoelectronic", "optoelectronic"),
    "optocoupler": ("optoelectronic", "optocoupler"),
    "opto-isolator": ("optoelectronic", "optocoupler"),
    "optoisolator": ("optoelectronic", "optocoupler"),
    # -- connector family -------------------------------------------------
    "connector": ("connector", "connector"),
    "conn": ("connector", "connector"),
    "header": ("connector", "connector"),
    # -- relay family -----------------------------------------------------
    "relay": ("relay", "relay"),
    # -- switch family ----------------------------------------------------
    "switch": ("switch", "switch"),
    "pushbutton": ("switch", "switch"),
    "push button": ("switch", "switch"),
    # -- energy_device family ---------------------------------------------
    "battery": ("energy_device", "energy_device"),
    "fan": ("energy_device", "energy_device"),
    "dc-dc converter": ("energy_device", "energy_device"),
    "dc/dc converter": ("energy_device", "energy_device"),
    # -- protection device (62380-only: no matching 61709 family) --------
    "fuse": ("other_passive", "protection_device"),
    "varistor": ("other_passive", "protection_device"),
    "tvs": ("other_passive", "protection_device"),
    "tvs diode": ("other_passive", "protection_device"),
    # -- piezoelectric (62380-only) ----------------------------------------
    "crystal": ("other_passive", "piezoelectric"),
    "oscillator": ("other_passive", "piezoelectric"),
    "resonator": ("other_passive", "piezoelectric"),
    "xtal": ("other_passive", "piezoelectric"),
    # -- lamp family (61709-only: 62380 has no dedicated lamp class) -----
    "lamp": ("lamp", None),
    "bulb": ("lamp", None),
}

# Fail-loud at import: every entry must reference only real taxonomy markers,
# mirroring netlist_parser.py's own assertions. If a family/class string ever
# drifts from the live taxonomy this crashes on import with a clear message,
# rather than silently mis-hinting every resistor.
_bad_families = {
    fam for fam, _base in DETERMINISTIC_PART_TYPE.values()
    if fam is not None and fam not in VALID_FAMILIES
}
assert not _bad_families, (
    "bom_parser DETERMINISTIC_PART_TYPE references families absent from the "
    f"live taxonomy: {sorted(_bad_families)}."
)
_bad_classes = {
    base for _fam, base in DETERMINISTIC_PART_TYPE.values()
    if base is not None and base not in VALID_BASE_CLASSES
}
assert not _bad_classes, (
    "bom_parser DETERMINISTIC_PART_TYPE references IEC 62380 classes absent "
    f"from the live taxonomy: {sorted(_bad_classes)}."
)


def _lookup_deterministic(part_type: Optional[str]) -> Optional[Tuple[Optional[str], Optional[str]]]:
    """Normalized Part-Type text -> (family, base_class), or None if the text
    is blank or not in the synonym table (caller routes to the LLM)."""
    if not part_type:
        return None
    key = part_type.strip().lower()
    return DETERMINISTIC_PART_TYPE.get(key)


# ============================================================================
# DESIGNATOR EXPANSION
# ============================================================================

# A single designator token: one-or-more letters/underscore followed by
# digits ("R1", "C12", "U_3"). Anchored full-match so "R1" matches but
# "Resistor 1" does not.
_DESIGNATOR_RE = re.compile(r"^([A-Za-z_]+)(\d+)$")

# Sanity guard: refuse to expand a range wider than this. A typo like
# "R1-R9999999" must not try to materialize ten million rows.
_MAX_RANGE_SPAN = 2000


def _expand_range_token(token: str) -> List[str]:
    """Expand ONE comma-separated token if it is a range ("R1-R3" or "R1-3");
    otherwise return it unchanged as a single-element list.

    Both sides must share the same alpha prefix (case-insensitively) when the
    right side carries one ("R1-R3"); a bare numeric right side ("R1-3") is
    also accepted. Anything that does not parse as a clean range (mismatched
    prefixes, a non-numeric side, end < start, or a span so wide it is almost
    certainly not a real designator range) is returned as a single literal
    token rather than raising -- an unparseable dash is far more likely to be
    part of a value string that leaked into the wrong column than a genuine
    range, and this parser never fabricates a guess it is not confident in.
    """
    if "-" not in token:
        return [token]
    left, _, right = token.partition("-")
    left, right = left.strip(), right.strip()
    left_match = _DESIGNATOR_RE.match(left)
    if not left_match:
        return [token]
    prefix, start_s = left_match.groups()

    if right.isdigit():
        end_s = right
    else:
        right_match = _DESIGNATOR_RE.match(right)
        if not right_match or right_match.group(1).upper() != prefix.upper():
            return [token]
        end_s = right_match.group(2)

    start, end = int(start_s), int(end_s)
    if end < start or (end - start) > _MAX_RANGE_SPAN:
        return [token]
    return [f"{prefix}{n}" for n in range(start, end + 1)]


def _expand_designators(raw: str) -> List[str]:
    """RefDes cell text -> list of individual designators.

        "R1"           -> ["R1"]
        "R1,R2,R3"     -> ["R1", "R2", "R3"]
        "R1-R3"        -> ["R1", "R2", "R3"]
        "R1, R2-R4"    -> ["R1", "R2", "R3", "R4"]

    A blank/whitespace-only input returns an empty list; parse() treats that
    as a missing name and skips the row before this is ever called with one.
    """
    tokens = [t.strip() for t in raw.split(",") if t.strip()]
    if not tokens:
        return []
    result: List[str] = []
    for token in tokens:
        result.extend(_expand_range_token(token))
    return result


# ============================================================================
# QUANTITY / CELL HELPERS
# ============================================================================


def _cell(row: tuple, idx: Optional[int]) -> Any:
    if idx is None or idx >= len(row):
        return None
    return row[idx]


def _clean(value: Any) -> Optional[str]:
    """Cell value -> stripped string, or None for blank/absent. Handles
    openpyxl's native types (int/float/datetime) via str() same as the FMEDA
    carry-over did."""
    if value is None:
        return None
    s = str(value).strip()
    return s or None


def _parse_qty(value: Any) -> Optional[int]:
    """Quantity cell -> a positive int, or None if absent/blank/unparseable/
    non-positive. float(...) first so "5.0" and 5.0 (openpyxl often returns
    numeric cells as float) both parse; a genuinely non-numeric cell (or 0 /
    negative) is treated as "no quantity stated" rather than raising."""
    if value is None:
        return None
    s = str(value).strip()
    if not s:
        return None
    try:
        qty = int(float(s))
    except (TypeError, ValueError):
        return None
    return qty if qty > 0 else None


def _index_headers(headers: List[str]) -> Dict[str, int]:
    """header text -> column index, normalized (stripped, lowercased). The
    FIRST occurrence of a duplicate header wins, matching how a human reading
    the sheet left-to-right would resolve the ambiguity."""
    index: Dict[str, int] = {}
    for i, h in enumerate(headers):
        if not h:
            continue
        key = h.strip().lower()
        if key and key not in index:
            index[key] = i
    return index


# ============================================================================
# ERRORS / DATA CLASSES
# ============================================================================


class BomParseError(Exception):
    """Raised when the BOM cannot be parsed at all (bad/empty/unsupported
    file) -- mirrors NetlistParseError."""

    def __init__(self, message: str, filename: Optional[str] = None):
        self.message = message
        self.filename = filename
        super().__init__(message)


@dataclass
class ParsedBomComponent:
    """One draft component derived from a BOM row (post-expansion: one
    instance per physical designator, or one instance carrying a quantity
    multiplier -- see the module docstring)."""

    name: str
    value_model: Optional[str]
    quantity: int
    manufacturer: Optional[str]
    mpn: Optional[str]
    part_type: Optional[str]
    description: Optional[str]
    family: Optional[str] = None
    base_class: Optional[str] = None
    family_source: str = "unresolved"       # "deterministic" | "llm" | "unresolved"
    base_class_source: str = "unresolved"   # "deterministic" | "llm" | "unresolved"
    needs_review: bool = True
    review_reason: Optional[str] = None
    # Raw text of the optional rating columns (feature 8, D9). Read only by the
    # BOM prefill's rules; never stored on the component as such.
    rated_voltage: Optional[str] = None
    rated_power: Optional[str] = None
    rated_temperature: Optional[str] = None
    dielectric: Optional[str] = None
    package: Optional[str] = None
    lambda_ref: Optional[str] = None

    def to_draft_payload(self) -> Dict[str, Any]:
        """This component -> the draft-component payload the (future) import
        route hands to ReliabilityComponentService.create_draft_component:
        {name, valueModel, quantity, manufacturer, mpn, request}. See the
        module docstring for why `request` is fully assembled here rather than
        left to the caller."""
        request: Dict[str, Any] = {}
        if self.family:
            request["parsed_family"] = self.family
        if self.base_class:
            request["parsed_base_class"] = self.base_class
        # Always present (unlike the two hints above, which are simply absent
        # when unresolved): a BOM row's review state is a definite yes/no the
        # moment classification finishes, so it is never left implicit.
        request["needs_review"] = self.needs_review

        # The row's free-text Description, kept as a HINT beside the two above.
        # The acceleration step reads a rated voltage ("63V") and "long life"
        # from it (feature 7, D10). Not an engine input: FailureRateRequest
        # ignores it, so it is dropped the first time the row is computed --
        # by which time any voltage taken from it is in the stored request.
        if self.description:
            request["bom_description"] = self.description

        return {
            "name": self.name,
            "valueModel": self.value_model,
            "quantity": self.quantity,
            "manufacturer": self.manufacturer,
            "mpn": self.mpn,
            "request": request,
        }


@dataclass
class BomParseResult:
    """Full parse output: draft-component payloads, skipped rows, warnings."""

    components: List[ParsedBomComponent] = field(default_factory=list)
    skipped: List[Dict[str, Any]] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        deterministic = sum(
            1 for c in self.components
            if c.family_source == "deterministic" or c.base_class_source == "deterministic"
        )
        llm = sum(
            1 for c in self.components
            if c.family_source == "llm" or c.base_class_source == "llm"
        )
        return {
            "components": [c.to_draft_payload() for c in self.components],
            "skipped": self.skipped,
            "warnings": self.warnings,
            "statistics": {
                "total": len(self.components),
                "needs_review": sum(1 for c in self.components if c.needs_review),
                "skipped": len(self.skipped),
                "classified_deterministic": deterministic,
                "classified_llm": llm,
            },
        }


# ============================================================================
# PARSER
# ============================================================================


class BomParser:
    """Parse an uploaded BOM (.xlsx / .csv) into draft reliability
    components, applying a caller-confirmed column mapping."""

    async def parse(
        self,
        file_bytes: bytes,
        filename: str,
        mapping: Dict[str, str],
        *,
        classify_with_llm: bool = True,
    ) -> BomParseResult:
        """classify_with_llm=False skips the class-level Claude classifier
        (the BOM prefill's own AI call picks the full leaf instead, feature 8
        D1), and with it the "N need a component type" summary warning, which
        the prefill summary replaces."""
        logger.info("Parsing BOM: %s", filename)

        headers, data_rows = self._read(file_bytes, filename)
        header_index = _index_headers(headers)

        col_for: Dict[str, int] = {}
        for our_field in MAPPABLE_FIELDS:
            header_name = mapping.get(our_field)
            if not header_name:
                continue
            idx = header_index.get(header_name.strip().lower())
            if idx is not None:
                col_for[our_field] = idx

        warnings: List[str] = []
        if "name" not in col_for:
            warnings.append(
                "Column mapping has no usable 'name' (RefDes) column -- "
                "every row will be skipped."
            )

        skipped: List[Dict[str, Any]] = []
        expanded: List[ParsedBomComponent] = []

        for row_idx, row in enumerate(data_rows, start=2):  # header is row 1
            raw_name = _clean(_cell(row, col_for.get("name")))
            if not raw_name:
                skipped.append({"row": row_idx, "reason": "missing RefDes/name"})
                continue

            designators = _expand_designators(raw_name)
            if not designators:
                # Shouldn't happen (raw_name is non-blank), but stay defensive
                # rather than silently drop a row with no payload at all.
                skipped.append({"row": row_idx, "reason": "missing RefDes/name"})
                continue

            value_model = _clean(_cell(row, col_for.get("valueModel")))
            part_type = _clean(_cell(row, col_for.get("partType")))
            description = _clean(_cell(row, col_for.get("description")))
            manufacturer = _clean(_cell(row, col_for.get("manufacturer")))
            mpn = _clean(_cell(row, col_for.get("mpn")))
            qty = _parse_qty(_cell(row, col_for.get("quantity")))
            ratings = {
                attr: _clean(_cell(row, col_for.get(our_field)))
                for our_field, attr in _RATING_COLUMNS.items()
            }

            if len(designators) > 1:
                # Grouped/range designators: one payload PER designator,
                # quantity=1 each -- the designators already enumerate the
                # individual parts, so a Qty column here is not applied (it
                # would double-count against the explicit list).
                for name in designators:
                    expanded.append(
                        ParsedBomComponent(
                            name=name,
                            value_model=value_model,
                            quantity=1,
                            manufacturer=manufacturer,
                            mpn=mpn,
                            part_type=part_type,
                            description=description,
                            **ratings,
                        )
                    )
            else:
                # A single designator: Qty (if any) becomes a MULTIPLIER on
                # this one row, per the "Auto (both)" decision in
                # docs/planning/feature-01-bom-upload.md.
                expanded.append(
                    ParsedBomComponent(
                        name=designators[0],
                        value_model=value_model,
                        quantity=qty if qty else 1,
                        manufacturer=manufacturer,
                        mpn=mpn,
                        part_type=part_type,
                        description=description,
                        **ratings,
                    )
                )

        # -- classification: deterministic first, LLM for the rest --------
        pending: List[ParsedBomComponent] = []
        for comp in expanded:
            hit = _lookup_deterministic(comp.part_type)
            if hit is not None:
                fam, base = hit
                comp.family, comp.base_class = fam, base
                comp.family_source = "deterministic" if fam else "unresolved"
                comp.base_class_source = "deterministic" if base else "unresolved"
                comp.needs_review = fam is None or base is None
                if comp.needs_review:
                    comp.review_reason = (
                        f"Part Type '{comp.part_type}' resolved on only one "
                        "taxonomy axis -- set the other manually"
                    )
                else:
                    comp.review_reason = None
            else:
                comp.needs_review = True
                comp.review_reason = "pending classification"
                pending.append(comp)

        if pending and classify_with_llm:
            await self._classify(pending, warnings)

        self._add_summary_warnings(expanded, skipped, warnings,
                                   include_review=classify_with_llm)

        return BomParseResult(components=expanded, skipped=skipped, warnings=warnings)

    # ------------------------------------------------------------------ #
    # LLM classification (ambiguous/unknown Part-Type rows only)
    # ------------------------------------------------------------------ #

    async def _classify(
        self,
        pending: List[ParsedBomComponent],
        warnings: List[str],
    ) -> None:
        """Classify every row the deterministic table could not resolve, via
        the SAME Anthropic classifier infrastructure netlist_parser.py uses
        (see the module docstring for why this is a reuse, not a re-
        derivation). Fed Part Type + Description + MPN + Value per row, per
        docs/planning/feature-01-bom-upload.md.
        """
        payload = [
            {
                "name": c.name,
                "part_type": c.part_type or "",
                "description": c.description or "",
                "mpn": c.mpn or "",
                "value": c.value_model or "",
            }
            for c in pending
        ]
        prompt = (
            "Classify each of these BOM components on both axes:\n"
            + json.dumps(payload, indent=2)
        )

        try:
            result = await complete_json(
                prompt,
                system=_build_classify_system(),
                max_tokens=4096,
            )
        except LLMNotConfiguredError:
            # Degrade-and-flag: deterministic rows already classified above are
            # unaffected; only the LLM-dependent rows fall back to manual.
            # Never a silent drop.
            for c in pending:
                c.review_reason = (
                    "LLM classification unavailable (ANTHROPIC_API_KEY not "
                    "set) -- set the component type manually"
                )
            warnings.append(
                "BOM Part-Type classification skipped: ANTHROPIC_API_KEY not "
                "configured."
            )
            return
        except Exception as e:  # network, rate limit, truncation, bad JSON
            logger.error("BOM LLM classification failed: %s", e)
            for c in pending:
                c.review_reason = (
                    "LLM classification failed -- set the component type "
                    "manually"
                )
            warnings.append(f"BOM Part-Type classification failed: {e}")
            return

        # Reuse netlist_parser's own coercion rather than re-implementing it:
        # both classifiers answer the identical {name: (family, base_class)}
        # shape from the identical system prompt.
        classified = NetlistParser._coerce_classification(result)

        for c in pending:
            fam, base = classified.get(c.name, (None, None))

            # The two axes are validated INDEPENDENTLY, exactly as in
            # netlist_parser._classify: a model that can place a part on one
            # axis but not the other yields a half-hinted row rather than
            # discarding the answer it did give. Only a value present in the
            # live taxonomy is ever accepted, so a hallucinated marker can
            # never reach the document.
            if fam in VALID_FAMILIES:
                c.family, c.family_source = fam, "llm"
            else:
                c.family, c.family_source = None, "unresolved"

            if base in VALID_BASE_CLASSES:
                c.base_class, c.base_class_source = base, "llm"
            else:
                c.base_class, c.base_class_source = None, "unresolved"

            if c.family is not None and c.base_class is not None:
                c.needs_review = False
                c.review_reason = None
            else:
                c.needs_review = True
                label = c.part_type or c.description or c.value_model or "?"
                c.review_reason = (
                    f"'{label}' could not be confidently classified -- set "
                    "the component type manually"
                )

    # ------------------------------------------------------------------ #
    # File reading (carried over from slikworks-fmeda-backend's bom_parser,
    # POC FIT/type data dropped entirely -- see the module docstring)
    # ------------------------------------------------------------------ #

    def _read(self, file_bytes: bytes, filename: str) -> Tuple[List[str], List[tuple]]:
        lower = (filename or "").lower()
        if lower.endswith((".xlsx", ".xlsm")):
            return self._read_excel(file_bytes, filename)
        if lower.endswith(".csv"):
            return self._read_csv(file_bytes, filename)
        raise BomParseError(
            f"Unsupported file type for '{filename}' -- expected .xlsx or "
            ".csv.",
            filename,
        )

    @staticmethod
    def _read_excel(file_bytes: bytes, filename: str) -> Tuple[List[str], List[tuple]]:
        try:
            wb = load_workbook(
                filename=io.BytesIO(file_bytes), read_only=True, data_only=True
            )
            ws = wb.active
            if ws is None:
                raise BomParseError(
                    f"No active worksheet found in '{filename}'.", filename
                )
            rows = list(ws.iter_rows(values_only=True))
            wb.close()
        except BomParseError:
            raise
        except Exception as e:
            logger.error("Failed to read BOM Excel file %s: %s", filename, e)
            raise BomParseError(
                f"Failed to read Excel file '{filename}': {e}", filename
            )

        if len(rows) < 2:
            raise BomParseError(
                f"'{filename}' has no data rows (only a header, or empty).",
                filename,
            )

        headers = [str(c).strip() if c is not None else "" for c in rows[0]]
        data_rows = [tuple(r) for r in rows[1:]]
        return headers, data_rows

    @staticmethod
    def _read_csv(file_bytes: bytes, filename: str) -> Tuple[List[str], List[tuple]]:
        try:
            text = file_bytes.decode("utf-8")
        except UnicodeDecodeError:
            try:
                text = file_bytes.decode("latin-1")  # tolerate non-UTF-8 BOMs,
                # same fallback encoding parse-netlist uses.
            except UnicodeDecodeError:
                raise BomParseError(
                    f"Could not decode '{filename}' (tried UTF-8 and "
                    "latin-1).",
                    filename,
                )

        reader = csv.reader(io.StringIO(text))
        all_rows = [tuple(r) for r in reader]

        if len(all_rows) < 2:
            raise BomParseError(
                f"'{filename}' has no data rows (only a header, or empty).",
                filename,
            )

        headers = [c.strip() if c else "" for c in all_rows[0]]
        data_rows = all_rows[1:]
        return headers, data_rows

    @staticmethod
    def _add_summary_warnings(
        components: List[ParsedBomComponent],
        skipped: List[Dict[str, Any]],
        warnings: List[str],
        *,
        include_review: bool = True,
    ) -> None:
        review_n = sum(1 for c in components if c.needs_review)
        if review_n and include_review:
            warnings.append(
                f"{review_n} component(s) need a component type set manually "
                "before use."
            )
        if skipped:
            warnings.append(
                f"{len(skipped)} row(s) skipped (missing RefDes/name)."
            )


# ============================================================================
# CONVENIENCE FUNCTION
# ============================================================================


async def parse_bom_content(
    file_bytes: bytes,
    filename: str,
    mapping: Dict[str, str],
) -> Dict[str, Any]:
    """Parse BOM bytes -> JSON-serializable dict (async). Mirrors
    parse_netlist_content's role as the module's single external entry
    point."""
    parser = BomParser()
    result = await parser.parse(file_bytes, filename, mapping)
    return result.to_dict()
