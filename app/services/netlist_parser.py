# app/services/netlist_parser.py

"""
Netlist Parser Service (reliability-standards)

Parses SPICE / LTSpice .net files into draft reliability components. Hybrid
design -- deterministic where we can be, LLM only where knowledge is
irreducible:

  * spicelib does the DETERMINISTIC extraction (refdes, value/model string).
  * A fixed first-char map covers the unambiguous element types. No LLM, no
    misclassification surface -- an 'R' can never be mis-typed.
  * Claude classifies ONLY the model-name-dependent element types (X
    subcircuits, D diodes), where a regex genuinely can't know the answer
    (OP2177 -> ic; 1N4148 -> diode; an LED model -> optoelectronic).
    Batched into a single call.
  * Independent sources (V/I) can be a real supply/battery, so they are
    surfaced as reviewable draft rows (unclassified, needs_review) -- the user
    keeps-and-classifies or deletes. Never silently dropped.
  * Dependent/behavioral sources (E/F/G/H/B) and coupling statements (K) are
    pure simulation constructs -> reported in `skipped` (still visible), not
    emitted as components.
  * Anything else (behavioral switches S/W, transmission lines T/O/U, unknown
    prefixes) -> unclassified, needs_review -> the user picks. We never
    fabricate a type the netlist doesn't justify.

TWO TAXONOMY AXES, BOTH HINTED
    A document's Phase 1 cascade is in the vocabulary of its BASE norm, and the
    two vocabularies are different:

      * base = Custom / operating = IEC61709 -> the user picks an IEC 61709
        FAMILY (ic / discrete_semi / resistor / ...), then class/tech/subtype.
      * base = IEC 62380                     -> the user picks a 62380 CLASS
        (capacitor / transistor / protection_device / ...), then its own
        technology/subtype; the 61709 leaf is proposed later by the mapping step
        and is not chosen in Phase 1 at all.

    This parser therefore emits BOTH hints for every component: `family` (61709)
    and `base_class` (62380). It deliberately does NOT look at the document's
    configured norms -- staying stateless about document config means the same
    parse result is correct for any document, and the frontend simply reads
    whichever axis its cascade is currently showing. Emitting only the 61709
    family, as this service originally did, left a 62380 document with a hint in
    a vocabulary its UI never displays.

    CLASS ONLY, NOT THE FULL TRIPLE. 62380's second level splits on ratings a
    netlist does not state -- low_power vs power for diodes and transistors,
    film type for resistors -- so only the class is hinted. Technology and
    subtype stay manual, exactly as `family` never implied class/tech/subtype on
    the 61709 side.

    The 62380 map is the MORE precise of the two: 62380 has distinct `diode`,
    `transistor` and `thyristor` classes, so Q/M/J/Z resolve deterministically,
    where the 61709 axis can only lump them into `discrete_semi`.

Output per component is {name, family, base_class, value_model} plus review
metadata; the user completes the remaining levels + operating inputs in
Phase 1/2 exactly as with a manual add.

VALID_FAMILIES and VALID_BASE_CLASSES are derived from the live taxonomies
(single source of truth) so they can never drift from app/engine/taxonomy.py or
app/engine/stages/base/iec62380.py.

Ported/trimmed from the FMEDA backend's netlist_parser.py (same spicelib
version, 1.4.7). Dropped as inapplicable here: node-dependency graph, MIL-HDBK
attention reasons, description requirements, unknown-model placeholder naming.

DIALECT-AWARE, NOT JUST LTSPICE
    spicelib was written against LTspice's dialect and enforces two things an
    Altium export does not satisfy: a title line starting with '*'/'.title',
    and micro signs it can decode. Before content reaches spicelib this module
    now (1) detects the dialect (`detect_dialect`) and runs its `normalize()`
    -- for Altium this rewrites the literal micro sign that spicelib would
    otherwise mangle into 'Âµ'; a no-op for LTspice -- and (2) comments out
    line 1 when it is neither '*' nor '.title'. That second fix is not
    Altium-specific: line 1 IS the SPICE title by definition, so making it a
    valid comment preserves its text while satisfying spicelib's own format
    check, for any dialect that ever writes a bare one.

    Card names are then translated through the dialect's `to_schematic`:
    Altium doubles the device letter onto the card name (R1 -> RR1, IC ->
    XIC), so the raw spicelib refdes is not what the engineer who drew the
    schematic would recognise, and BOM matching by name would miss. `name` on
    every ParsedComponent is therefore the SCHEMATIC designator; the original
    netlist card name is kept alongside as `card_name` (identical to `name`
    for LTspice) because fault injection matches against the STORED netlist
    text, which still has the raw, undoubled card spelling.
"""

import json
import logging
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import spicelib as sl

from app.engine.stages.base import iec62380
from app.engine.taxonomy import _TAXONOMY
from app.services.llm_client import (
    LLMNotConfiguredError,
    complete_json,
)
from app.services.simulators.base import Dialect
from app.services.simulators.registry import DEFAULT_DIALECT, detect_dialect, get_dialect

logger = logging.getLogger(__name__)

#: A designator spicelib can tokenize: a leading UPPERCASE letter, then only
#: what its `\w+` allows. Deliberately expressed as what IS acceptable rather
#: than as a blacklist of awkward characters -- the set of characters a
#: schematic tool can put in a designator is not ours to enumerate, but the
#: set spicelib accepts is fixed and small. A lowercase first letter ("rload")
#: is NOT acceptable: spicelib matches the device letter case-sensitively and
#: rejects the whole file. See NetlistParser._alias_awkward_designators.
_SPICELIB_SAFE_DESIGNATOR = re.compile(r"^[A-Z]\w*$")


# ============================================================================
# TAXONOMY SETS (single source of truth = the live taxonomies)
# ============================================================================

# IEC 61709 families -- the axis a Custom-base document selects on.
VALID_FAMILIES = frozenset(row["family"] for row in _TAXONOMY.values())

# IEC 62380 top-level classes -- the axis a data-book-base document selects on.
# Derived from the 62380 mapping table's own keys, so a section added there (as
# section 18/19 were) shows up here with no edit.
VALID_BASE_CLASSES = frozenset(key[0] for key in iec62380.all_keys())


# ============================================================================
# SPICE FIRST-CHAR ROUTING
# ============================================================================

# Human-readable type label per SPICE first char (display only).
SPICE_ELEMENT_TYPES = {
    "R": "resistor",
    "C": "capacitor",
    "L": "inductor",
    "K": "coupled_inductor",
    "S": "voltage_controlled_switch",
    "W": "current_controlled_switch",
    "V": "voltage_source",
    "I": "current_source",
    "G": "vccs",
    "E": "vcvs",
    "F": "cccs",
    "H": "ccvs",
    "B": "nonlinear_source",
    "T": "transmission_line",
    "O": "lossy_transmission_line",
    "U": "distributed_rc_line",
    "D": "diode",
    "Q": "bjt",
    "J": "jfet",
    "M": "mosfet",
    "Z": "mesfet",
    "X": "subcircuit",
}

# Unambiguous first char -> IEC 61709 family. No LLM; cannot be wrong.
DETERMINISTIC_FAMILY = {
    "R": "resistor",
    "C": "capacitor",
    "L": "inductor",
    "Q": "discrete_semi",
    "J": "discrete_semi",
    "M": "discrete_semi",
    "Z": "discrete_semi",
}

# Unambiguous first char -> IEC 62380 class. Same prefixes as the 61709 map, but
# FINER: 62380 gives transistors their own class, so the four transistor
# prefixes resolve to `transistor` rather than collapsing into `discrete_semi`.
#
# D is deliberately ABSENT from both maps and left to the LLM: a SPICE 'D' is a
# rectifier/zener/Schottky (-> 62380 `diode`) or an LED/photodiode (-> 62380
# `optoelectronic`), and only the model name distinguishes them.
DETERMINISTIC_BASE_CLASS = {
    "R": "resistor",
    "C": "capacitor",
    "L": "inductor",
    "Q": "transistor",
    "J": "transistor",
    "M": "transistor",
    "Z": "transistor",
}

# Model-name-dependent -> classified by Claude (batched into one call, which
# answers BOTH axes for every pending component).
LLM_PREFIXES = frozenset({"D", "X"})

# Independent sources -> not a standard failure-rate component, BUT a V/I can be
# a real battery / supply, so we surface them as reviewable draft rows the user
# can keep (and classify) or delete -- their discretion, never silently dropped.
SOURCE_PREFIXES = frozenset({"V", "I"})

# Dependent/behavioral sources (E/F/G/H/B) and coupling statements (K) are pure
# simulation constructs / relationships, never physical parts -> reported in
# `skipped` (still visible), not emitted as components.
EXCLUDED_PREFIXES = frozenset({"E", "F", "G", "H", "B", "K"})

# Fail-loud at import: both deterministic maps must reference only real taxonomy
# markers. If a family string is renamed in taxonomy.py, or a class in
# iec62380.py, this crashes on import with a clear message rather than silently
# mis-mapping every resistor.
_bad_families = set(DETERMINISTIC_FAMILY.values()) - VALID_FAMILIES
assert not _bad_families, (
    "netlist_parser DETERMINISTIC_FAMILY references families absent from "
    f"taxonomy: {sorted(_bad_families)}. Did the family strings change in "
    "taxonomy.py?"
)
_bad_classes = set(DETERMINISTIC_BASE_CLASS.values()) - VALID_BASE_CLASSES
assert not _bad_classes, (
    "netlist_parser DETERMINISTIC_BASE_CLASS references classes absent from "
    f"the IEC 62380 table: {sorted(_bad_classes)}. Did the class strings change "
    "in stages/base/iec62380.py?"
)
# The two maps must cover the same prefixes: a component that resolves
# deterministically on one axis but not the other would be half-classified, and
# needs_review would depend on which document it landed in.
assert set(DETERMINISTIC_FAMILY) == set(DETERMINISTIC_BASE_CLASS), (
    "netlist_parser deterministic maps cover different SPICE prefixes: "
    f"{sorted(set(DETERMINISTIC_FAMILY) ^ set(DETERMINISTIC_BASE_CLASS))}"
)


def _build_classify_system() -> str:
    """System prompt for subcircuit/diode classification, BOTH axes.

    Both allowed sets are injected from the live taxonomies so prompt and
    validation share one source of truth. One call returns one object per
    component carrying both answers -- the axes are independent judgements about
    the same part, so splitting them into two calls would only double the cost
    and let them disagree.
    """
    families = ", ".join(sorted(VALID_FAMILIES))
    base_classes = ", ".join(sorted(VALID_BASE_CLASSES))
    return (
        "You are an expert electronics reliability engineer. For each component "
        "(reference designator, SPICE element type, model name) you classify it "
        "on TWO INDEPENDENT axes.\n\n"
        "AXIS 1 -- 'family': the IEC 61709 reliability family. Choose ONLY "
        "from this exact set:\n"
        f"{families}\n\n"
        "AXIS 2 -- 'base_class': the IEC TR 62380 component class. Choose ONLY "
        "from this exact set:\n"
        f"{base_classes}\n\n"
        "Guidance for 'family' (IEC 61709):\n"
        "- Operational amplifiers, logic, microcontrollers, memory, ADC/DAC, "
        "voltage regulators, and any other integrated circuit -> 'ic'.\n"
        "- Rectifier / switching / Zener / Schottky diodes and transistors -> "
        "'discrete_semi'.\n"
        "- LEDs, IREDs, photodiodes, phototransistors, optocouplers -> "
        "'optoelectronic'.\n\n"
        "Guidance for 'base_class' (IEC 62380 -- note it is FINER than the "
        "61709 family, so do not simply mirror axis 1):\n"
        "- Any integrated circuit -> 'ic'.\n"
        "- Rectifier / switching / Zener / Schottky / suppressor diodes -> "
        "'diode'.\n"
        "- Bipolar, MOS and FET transistors -> 'transistor'.\n"
        "- Thyristors and triacs -> 'thyristor'.\n"
        "- LEDs, IREDs, photodiodes, laser modules, optical parts -> "
        "'optoelectronic'.\n"
        "- Optocouplers -> 'optocoupler' (its own class, NOT 'optoelectronic').\n"
        "- Batteries, fans, thermo-electric coolers, disk drives and DC-DC "
        "converters -> 'energy_device'.\n"
        "- Fuses, varistors, PTC thermistors and surge arrestors -> "
        "'protection_device'.\n"
        "- LCD / CRT display modules -> 'display'.\n\n"
        "If you cannot confidently determine a value from the model name, "
        'return "unknown" for THAT axis. Do NOT guess. The two axes are judged '
        "separately: it is fine to answer one and return \"unknown\" for the "
        "other.\n\n"
        "Return ONLY a JSON array (no prose, no markdown) of objects:\n"
        '[{"name": "<refdes>", "family": "<family-or-unknown>", '
        '"base_class": "<class-or-unknown>"}]'
    )


# ============================================================================
# DATA CLASSES
# ============================================================================


class NetlistParseError(Exception):
    """Raised when the netlist cannot be parsed at all (bad/empty file)."""

    def __init__(self, message: str, filename: Optional[str] = None):
        self.message = message
        self.filename = filename
        super().__init__(message)


@dataclass
class ParsedComponent:
    """One physical component resolved from the netlist.

    Carries a hint on BOTH taxonomy axes; either may be None when it could not
    be resolved, independently of the other.
    """

    name: str
    family: Optional[str]        # IEC 61709 family, or None if unresolved
    base_class: Optional[str]    # IEC 62380 class, or None if unresolved
    value_model: Optional[str]   # raw value text ("10K") or model name ("OP2177")
    spice_type: str              # display label (e.g. "resistor", "subcircuit")
    family_source: str           # "deterministic" | "llm" | "unresolved"
    base_class_source: str       # "deterministic" | "llm" | "unresolved"
    needs_review: bool
    review_reason: Optional[str] = None
    #: The refdes exactly as it appears in the netlist card (e.g. Altium's
    #: doubled "RR1"), kept alongside the schematic `name` ("R1") because
    #: fault injection matches against the STORED netlist text, which still
    #: has the raw card spelling. Equal to `name` for LTspice.
    card_name: Optional[str] = None


@dataclass
class NetlistParseResult:
    """Full parse output: components, skipped elements, warnings."""

    components: List[ParsedComponent]
    skipped: List[Dict[str, str]]
    warnings: List[str]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "components": [
                {
                    "name": c.name,
                    "family": c.family,
                    "base_class": c.base_class,
                    "value_model": c.value_model,
                    "spice_type": c.spice_type,
                    "family_source": c.family_source,
                    "base_class_source": c.base_class_source,
                    "needs_review": c.needs_review,
                    "review_reason": c.review_reason,
                    "card_name": c.card_name,
                }
                for c in self.components
            ],
            "skipped": self.skipped,
            "warnings": self.warnings,
            "statistics": {
                "total": len(self.components),
                "needs_review": sum(1 for c in self.components if c.needs_review),
                "skipped": len(self.skipped),
            },
        }


# ============================================================================
# PARSER
# ============================================================================


class NetlistParser:
    """Parse SPICE .net content into draft reliability components."""

    async def parse(
        self,
        file_content: str,
        filename: str = "netlist.net",
    ) -> NetlistParseResult:
        logger.info("Parsing netlist: %s", filename)

        # Which language wrote this deck. Detected on the ORIGINAL text -- the
        # markers (.options MixedSimGenerated, .backanno, section signs, ...)
        # sit on lines the preprocessing below never rewrites, and every other
        # caller of detect_dialect in this service (fault_plan_service,
        # fault_simulation_service) detects on the raw stored netlist too, so
        # the same file resolves to the same dialect everywhere.
        dialect = get_dialect(
            detect_dialect(file_content, default=DEFAULT_DIALECT).name)

        # normalize() is a no-op for LTspice; for Altium it rewrites the literal
        # micro sign BEFORE spicelib's own encoding detection can turn it into
        # 'Âµ'. Run first so downstream array-expansion / comment-stripping see
        # the corrected text.
        normalized = dialect.normalize(file_content)
        cleaned = self._preprocess(normalized)
        raw = self._extract_raw(cleaned, filename, dialect)

        components: List[ParsedComponent] = []
        skipped: List[Dict[str, str]] = []
        warnings: List[str] = []
        llm_pending: List[ParsedComponent] = []
        llm_models: Dict[str, str] = {}

        for name, first_char, value_model, card_name in raw:
            spice_type = SPICE_ELEMENT_TYPES.get(first_char, "unknown")

            if first_char in EXCLUDED_PREFIXES:
                skipped.append(
                    {
                        "name": name,
                        "spice_type": spice_type,
                        "reason": (
                            "dependent/behavioral source or coupling statement "
                            "-- a simulation construct, not a physical component"
                        ),
                    }
                )
                continue

            if first_char in SOURCE_PREFIXES:
                # Keep as a reviewable draft: unclassified on both axes, user
                # decides whether to classify or delete the row. Note IEC 62380
                # DOES have a home for a real supply -- energy_device/battery or
                # energy_device/converter -- so the reason names it rather than
                # implying the row is useless.
                components.append(
                    ParsedComponent(
                        name=name,
                        family=None,
                        base_class=None,
                        value_model=value_model,
                        spice_type=spice_type,
                        family_source="unresolved",
                        base_class_source="unresolved",
                        needs_review=True,
                        review_reason=(
                            "independent source -- not a standard failure-rate "
                            "component; delete it, or keep and classify it if it "
                            "models a real supply or battery (under IEC 62380 "
                            "that is energy_device / battery or converter)"
                        ),
                        card_name=card_name,
                    )
                )
                continue

            if first_char in DETERMINISTIC_FAMILY:
                # Both maps cover the same prefixes (asserted at import), so
                # reaching here means BOTH axes resolve without an LLM call.
                components.append(
                    ParsedComponent(
                        name=name,
                        family=DETERMINISTIC_FAMILY[first_char],
                        base_class=DETERMINISTIC_BASE_CLASS[first_char],
                        value_model=value_model,
                        spice_type=spice_type,
                        family_source="deterministic",
                        base_class_source="deterministic",
                        needs_review=False,
                        card_name=card_name,
                    )
                )
                continue

            if first_char in LLM_PREFIXES:
                comp = ParsedComponent(
                    name=name,
                    family=None,
                    base_class=None,
                    value_model=value_model,
                    spice_type=spice_type,
                    family_source="unresolved",
                    base_class_source="unresolved",
                    needs_review=True,
                    review_reason="pending classification",
                    card_name=card_name,
                )
                components.append(comp)
                llm_pending.append(comp)
                llm_models[name] = value_model or ""
                continue

            # Behavioral switches (S/W), transmission lines (T/O/U), unknown:
            # never auto-classify -> flag for manual selection on both axes.
            components.append(
                ParsedComponent(
                    name=name,
                    family=None,
                    base_class=None,
                    value_model=value_model,
                    spice_type=spice_type,
                    family_source="unresolved",
                    base_class_source="unresolved",
                    needs_review=True,
                    review_reason=(
                        f"unrecognized or unsupported SPICE element "
                        f"'{first_char}' -- set the component type manually"
                    ),
                    card_name=card_name,
                )
            )

        if llm_pending:
            await self._classify(llm_pending, llm_models, warnings)

        self._add_summary_warnings(components, skipped, warnings)

        return NetlistParseResult(
            components=components,
            skipped=skipped,
            warnings=warnings,
        )

    # ------------------------------------------------------------------ #
    # LLM classification (subcircuits + diodes only)
    # ------------------------------------------------------------------ #

    async def _classify(
        self,
        pending: List[ParsedComponent],
        models: Dict[str, str],
        warnings: List[str],
    ) -> None:
        payload = [
            {
                "name": c.name,
                "spice_type": c.spice_type,
                "model": models.get(c.name, ""),
            }
            for c in pending
        ]
        prompt = (
            "Classify each of these components on both axes:\n"
            + json.dumps(payload, indent=2)
        )

        try:
            result = await complete_json(
                prompt,
                system=_build_classify_system(),
                max_tokens=4096,
            )
        except LLMNotConfiguredError:
            # Degrade-and-flag: deterministic components still classify on both
            # axes; only subcircuits/diodes fall back to manual. Never a silent
            # drop.
            for c in pending:
                c.review_reason = (
                    "LLM classification unavailable (ANTHROPIC_API_KEY not "
                    "set) -- set the component type manually"
                )
            warnings.append(
                "Subcircuit/diode classification skipped: ANTHROPIC_API_KEY "
                "not configured."
            )
            return
        except Exception as e:  # network, rate limit, truncation, bad JSON
            logger.error("Netlist LLM classification failed: %s", e)
            for c in pending:
                c.review_reason = (
                    "LLM classification failed -- set the component type "
                    "manually"
                )
            warnings.append(f"Subcircuit/diode classification failed: {e}")
            return

        classified = self._coerce_classification(result)

        for c in pending:
            fam, base = classified.get(c.name, (None, None))

            # The two axes are validated INDEPENDENTLY: a model the LLM can place
            # on one axis but not the other yields a half-hinted row, which is
            # strictly better than discarding the answer it did give. Only a
            # value present in the live taxonomy is ever accepted, so a
            # hallucinated marker can never reach the document.
            if fam in VALID_FAMILIES:
                c.family = fam
                c.family_source = "llm"
            else:
                c.family = None
                c.family_source = "unresolved"

            if base in VALID_BASE_CLASSES:
                c.base_class = base
                c.base_class_source = "llm"
            else:
                c.base_class = None
                c.base_class_source = "unresolved"

            if c.family is not None and c.base_class is not None:
                c.needs_review = False
                c.review_reason = None
            else:
                c.needs_review = True
                model = models.get(c.name) or "?"
                if c.family is None and c.base_class is None:
                    c.review_reason = (
                        f"model '{model}' could not be confidently classified "
                        "-- set the component type manually"
                    )
                elif c.base_class is None:
                    c.review_reason = (
                        f"model '{model}' was classified for IEC 61709 but not "
                        "for IEC 62380 -- set the component type manually if "
                        "this document uses a data-book base norm"
                    )
                else:
                    c.review_reason = (
                        f"model '{model}' was classified for IEC 62380 but not "
                        "for IEC 61709 -- set the family manually if this "
                        "document uses base = Custom"
                    )

    @staticmethod
    def _coerce_classification(
        result: Any,
    ) -> Dict[str, Tuple[Optional[str], Optional[str]]]:
        """Normalize the model's output to {name: (family, base_class)}.

        Accepts the documented [{name, family, base_class}] list and, for
        robustness, a {name: family} dict or a [{name, family}] list from a model
        that answered only the first axis -- in which case base_class is None and
        the caller flags the row rather than failing the whole import.

        Values are lowercased (both taxonomies are all-lowercase).
        """

        def norm(v: Any) -> Optional[str]:
            return v.strip().lower() if isinstance(v, str) else None

        out: Dict[str, Tuple[Optional[str], Optional[str]]] = {}

        if isinstance(result, dict):
            for k, v in result.items():
                if not isinstance(k, str):
                    continue
                if isinstance(v, dict):
                    out[k] = (norm(v.get("family")), norm(v.get("base_class")))
                else:
                    out[k] = (norm(v), None)
        elif isinstance(result, list):
            for item in result:
                if not isinstance(item, dict):
                    continue
                name = item.get("name")
                if isinstance(name, str):
                    out[name] = (
                        norm(item.get("family")),
                        norm(item.get("base_class")),
                    )
        return out

    # ------------------------------------------------------------------ #
    # spicelib extraction
    # ------------------------------------------------------------------ #

    def _extract_raw(
        self,
        content: str,
        filename: str,
        dialect: Dialect,
    ) -> List[Tuple[str, str, Optional[str], str]]:
        """Return (schematic_name, first_char, value_model, card_name) per element.

        `card_name` is the refdes exactly as spicelib read it off the netlist
        card (e.g. Altium's doubled "RR1"); `schematic_name` is that name
        translated through the dialect (e.g. "R1"). They are identical for
        LTspice.
        """
        self._check_is_a_spice_netlist(content, filename)
        content = self._ensure_title_line(content)
        self._check_unannotated_designators(content, filename)
        content, alias_to_card = self._alias_awkward_designators(content)
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".net", delete=False, encoding="utf-8"
        ) as tf:
            tf.write(content)
            temp_path = tf.name

        try:
            editor = sl.SpiceEditor(temp_path)
            names = editor.get_components()
            if not names:
                raise NetlistParseError(
                    "No components found in netlist. Please check the file "
                    "format.",
                    filename,
                )

            out: List[Tuple[str, str, Optional[str], str]] = []
            for alias in names:
                # The value must be read with the name spicelib knows (the
                # alias); everything handed onwards must be the name really on
                # the card, or injection would later look for a card that does
                # not exist.
                value_model = self._value_of(editor, alias)
                card_name = alias_to_card.get(alias.upper(), alias)
                first_char = card_name[0].upper() if card_name else ""
                # Designators are stored uppercase on every import (F17), so a
                # BOM "Rload" and a netlist "RLOAD" merge into one row. spicelib
                # already uppercases what it reads; this covers the aliased
                # names (e.g. LTspice "D§Led1"), whose case survives. Only the
                # schematic name changes: `card_name` stays as written on the
                # card because injection edits that exact line.
                schematic_name = dialect.to_schematic(card_name).upper()
                out.append((schematic_name, first_char, value_model, card_name))
            return out

        except NetlistParseError:
            raise
        except Exception as e:
            raise NetlistParseError(
                self._friendly_error(str(e), filename), filename
            )
        finally:
            Path(temp_path).unlink(missing_ok=True)

    @staticmethod
    def _check_unannotated_designators(content: str, filename: str) -> None:
        """Refuse a deck with an un-annotated part, with an actionable message.

        Altium writes a literal '?' in place of a designator for a schematic
        part that was never annotated (e.g. 'VV?' instead of 'VV1'). Left
        alone, that token reaches spicelib's own designator regex and fails
        there with a raw regex dump that names no problem and no fix -- and
        even if it matched, a '?' is not a usable identity: an un-annotated
        part cannot carry a failure rate, match a BOM row, or be referenced by
        a fault, so it has no place in an FMEDA regardless of whether spicelib
        can tokenize it. Detected by the designator containing '?' -- NOT by
        matching spicelib's regex text, which is that library's own
        implementation detail and free to change.

        Reports EVERY offending designator, not just the first, so a deck with
        several un-annotated parts is fixed in one annotation pass.
        """
        offenders: List[Tuple[int, str]] = []
        lines = content.split("\n")
        for index, raw_line in enumerate(lines):
            if index == 0:
                continue  # line 1 is the title, never an element
            s = raw_line.strip()
            if not s or s.startswith("*") or s.startswith("."):
                continue
            designator = s.split()[0] if s.split() else ""
            if "?" in designator:
                offenders.append((index + 1, designator))

        if not offenders:
            return

        if len(offenders) == 1:
            line_no, designator = offenders[0]
            named = f"a component whose designator was never assigned: {designator!r} on line {line_no}"
        else:
            listed = "; ".join(f"{d!r} on line {n}" for n, d in offenders)
            named = (
                f"{len(offenders)} components whose designators were never "
                f"assigned: {listed}"
            )

        raise NetlistParseError(
            f"'{filename}' contains {named}. Altium writes '?' for a part "
            "that has not been annotated. Annotate the schematic (Tools → "
            "Annotation) and re-export the netlist. An un-annotated part "
            "cannot be included in an FMEDA, because it has no designator to "
            "carry a failure rate or match against the BOM.",
            filename,
        )

    @staticmethod
    def _check_is_a_spice_netlist(content: str, filename: str) -> None:
        """Refuse a file that is a netlist, but not a SPICE one.

        A `.net` extension says nothing about the format. A schematic tool can
        export an ExpressPCB netlist for PCB layout -- a tabular format of
        quoted fields, whose second line names the tool that wrote it. Fed to a
        SPICE parser, that line fails as an unrecognised command, and because
        the line IS the tool's name the message reads as though the simulator
        itself, or this parser, were broken. A real user hit exactly this,
        could not act on the message, and set the file aside undiagnosed.

        The two table headers are required TOGETHER with the quoted first line,
        rather than trusting the quotes alone: a SPICE title line may legally
        be a quoted string, and rejecting a valid deck over its title would be
        a worse bug than the one being fixed.
        """
        lines = [ln.strip() for ln in content.split("\n") if ln.strip()]
        if not lines:
            return
        first = lines[0]
        if not (first.startswith('"') and first.endswith('"')):
            return
        head = "\n".join(lines[:40])
        if not ("Part IDs Table" in head and "Net Connections Table" in head):
            return

        # The tool's name is read OUT OF THE FILE rather than hardcoded: this
        # format records whichever schematic tool exported it, and naming a
        # particular simulator here would be both wrong for the others and a
        # simulator-specific branch in shared code.
        tool = lines[1].strip('"') if len(lines) > 1 else ""
        drawn_with = f" (exported by {tool})" if tool else ""
        raise NetlistParseError(
            f"'{filename}' is an ExpressPCB netlist{drawn_with}, not a SPICE "
            "netlist. It lists the board's parts and connections for PCB "
            "layout, and carries no component values or simulation "
            "directives, so it cannot be simulated. Re-export the schematic "
            "as a SPICE (simulation) netlist -- a different export from the "
            "PCB layout netlist -- and upload that instead.",
            filename,
        )

    @staticmethod
    def _alias_awkward_designators(
        content: str,
    ) -> Tuple[str, Dict[str, str]]:
        """Rename designators spicelib cannot tokenize; report the mapping.

        WHY
            spicelib builds every element pattern as `<device letter>` + `\\w+`,
            so after its first character a designator may only contain letters,
            digits and underscore. SPICE itself just wants a whitespace-
            delimited token, and both tools export names outside that set: a
            dual supply drawn as `V+`/`V-` reaches us as `VV+`/`VV-` (Altium)
            or `V+`/`V-` (LTspice). Such a card made the WHOLE upload fail with
            spicelib's raw regex printed at the user.

            Measured on both dialects, which is why this lives in the shared
            parser rather than in AltiumDialect.normalize(): handling it there
            would have left LTspice broken in the same way.

        WHY RENAME RATHER THAN REFUSE
            `?` is refused on purpose -- an un-annotated part has no identity
            (see _check_unannotated_designators, which runs BEFORE this and so
            keeps its own message). `V+` is the opposite: legal, annotated, and
            unambiguous. Refusing it would reject a valid board.

        THE ALIAS NEVER ESCAPES
            It exists only so spicelib can tokenize the card. The caller maps
            every name back before anything is stored, because `card_name` is
            what injection later matches against the netlist -- an alias
            leaking into it would turn a parse error into "no element named
            ..." much later and much more confusingly.

            The device letter is preserved, because spicelib picks which
            element grammar to apply from the first character, and the rest of
            this parser reads the component's type from it too.
        """
        lines = content.split("\n")

        def designator_of(index: int, line: str) -> str:
            """The refdes on an element line, or '' if this is not one."""
            if index == 0:
                return ""                      # line 1 is the title
            s = line.strip()
            # '+' starts a continuation, ';' and '*' comments, '.' a directive.
            if not s or s[0] in "*.+;":
                return ""
            parts = s.split()
            return parts[0] if parts else ""

        taken = {
            designator_of(i, line).upper()
            for i, line in enumerate(lines)
            if designator_of(i, line)
        }

        alias_to_card: Dict[str, str] = {}
        counter = 0
        for i, line in enumerate(lines):
            card = designator_of(i, line)
            if not card or _SPICELIB_SAFE_DESIGNATOR.match(card):
                continue
            if not card[0].isalpha():
                # Not an element card at all. Every SPICE element is named by
                # its device letter, so a token starting with anything else is
                # a line from a different file format entirely -- AD822.net in
                # the wild is an ExpressPCB export whose rows read `"V1" "15"
                # ""`. Aliasing it would invent a designator for a line that
                # has none and bury the real problem: measured, it turned a
                # readable complaint into `""SLIKALIAS1 1SLIKALIAS2 ...`.
                # Leave it untouched so it fails as the malformed card it is.
                continue
            # spicelib only recognises an UPPERCASE device letter, so a
            # lowercase-first card ("rload") is aliased with the capital.
            letter = card[0].upper()
            while True:
                counter += 1
                alias = f"{letter}SLIKALIAS{counter}"
                if alias.upper() not in taken:
                    break
            taken.add(alias.upper())
            alias_to_card[alias.upper()] = card
            # Replace only the first occurrence, which is the designator
            # itself: the same text may legitimately recur later on the line
            # (a node named after the part, a value, a parameter).
            lines[i] = line.replace(card, alias, 1)

        if not alias_to_card:
            return content, {}
        return "\n".join(lines), alias_to_card

    @staticmethod
    def _ensure_title_line(content: str) -> str:
        """Make line 1 satisfy spicelib's own format check.

        spicelib's SpiceEditor refuses any file whose first line does not
        start with '*' or '.title' -- Altium's export writes a BARE title
        there instead (no leading '*'), which spicelib rejects before parsing
        ever starts (EncodingDetectError: pattern "^(?:\\*|\\.title)" not
        found). Line 1 IS the SPICE title regardless of what dialect wrote it
        -- see app/engine/injection/netlist.py's own note that it is "never a
        command or directive, exactly as parse_cards() treats it" -- so
        commenting it out changes nothing about the circuit, only satisfies
        the check. A no-op for LTspice, whose exported title already starts
        with '*'.
        """
        if not content:
            return content
        lines = content.split("\n")
        first = lines[0]
        stripped = first.strip()
        if stripped.startswith("*") or stripped[:6].lower() == ".title":
            return content
        lines[0] = "*" + first
        return "\n".join(lines)

    @staticmethod
    def _value_of(editor: Any, name: str) -> Optional[str]:
        """Raw value/model string as written in the netlist ('10K', 'OP2177')."""
        try:
            val = editor.get_component_value(name)
            if val is None:
                return None
            s = str(val).strip()
            return s or None
        except Exception as e:
            logger.debug("No value/model for %s: %s", name, e)
            return None

    @staticmethod
    def _friendly_error(error_msg: str, filename: str) -> str:
        if "Expected pattern" in error_msg:
            return (
                f"'{filename}' does not appear to be a valid SPICE netlist. "
                "Expected LTSpice/PSpice/standard SPICE format starting with a "
                "title line (usually a comment beginning with '*')."
            )
        if "not found" in error_msg.lower():
            return (
                f"Unable to parse '{filename}'. The format may be unsupported "
                "-- use a standard SPICE netlist (.net, .cir, .sp)."
            )
        if "doesn't match regular expression" in error_msg:
            # spicelib reports a card it cannot tokenize by printing the line
            # AND its own compiled pattern. The pattern is the library's
            # internal business and tells a user nothing they can act on; a
            # real instance of this ("VV+ N4 0 5 AC 0 0") went weeks without a
            # diagnosis because the message read as though the whole parser
            # was broken rather than one line of one file. Name the line.
            line = ""
            marker = 'Line: "'
            if marker in error_msg:
                rest = error_msg.split(marker, 1)[1]
                line = rest.split('" doesn', 1)[0].strip()
            if line:
                designator = line.split()[0] if line.split() else line
                return (
                    f"'{filename}' has a component line this parser cannot "
                    f"read: \"{line}\". The designator is {designator!r}. "
                    "Check that line in the schematic -- an unusual character "
                    "in a designator, or a malformed card, is the usual cause."
                )
            return (
                f"'{filename}' contains a component line this parser cannot "
                "read. Check the netlist for a malformed component card."
            )
        return f"Error parsing netlist '{filename}': {error_msg}"

    # ------------------------------------------------------------------ #
    # Preprocessing (ported from FMEDA -- proven against this exact file)
    # ------------------------------------------------------------------ #

    def _preprocess(self, content: str) -> str:
        expanded = self._expand_component_arrays(content)
        return self._strip_inline_comments(expanded)

    def _expand_component_arrays(self, content: str) -> str:
        """Expand x<n> array notation: 'C1 a b 10u x4' -> C1_1..C1_4."""
        lines = content.split("\n")
        expanded_lines: List[str] = []

        for line in lines:
            if line.strip().startswith("*") or line.strip().startswith("."):
                expanded_lines.append(line)
                continue

            match = re.search(r"\s+x(\d+)(?:\s|$)", line, re.IGNORECASE)
            if match:
                count = int(match.group(1))
                base_line = line[: match.start()].strip()
                parts = base_line.split()
                if len(parts) < 1:
                    expanded_lines.append(line)
                    continue
                component_name = parts[0]
                for i in range(1, count + 1):
                    new_name = f"{component_name}_{i}"
                    expanded_lines.append(
                        base_line.replace(component_name, new_name, 1)
                    )
                logger.info(
                    "Expanded %s x%d -> %s_1..%s_%d",
                    component_name,
                    count,
                    component_name,
                    component_name,
                    count,
                )
            else:
                expanded_lines.append(line)

        return "\n".join(expanded_lines)

    def _strip_inline_comments(self, content: str) -> str:
        """Strip ';' / '$' inline comments spicelib's regex can't handle.

        Essential for LTSpice lines like:
            X§U1 IN N001 +V -V OUT OP2177  ;§pnba In+)In-)V+)V-)OUT
        Full-line comments (* ...) and directives (. ...) are left intact.
        """
        lines = content.split("\n")
        cleaned_lines: List[str] = []

        for line in lines:
            if not line.strip():
                cleaned_lines.append(line)
                continue
            stripped = line.strip()
            if stripped.startswith("*") or stripped.startswith("."):
                cleaned_lines.append(line)
                continue
            cleaned_lines.append(self._remove_inline_comment(line))

        return "\n".join(cleaned_lines)

    @staticmethod
    def _remove_inline_comment(line: str) -> str:
        """Remove a trailing ';' or '$' comment, respecting quotes."""
        in_single_quote = False
        in_double_quote = False
        result_chars: List[str] = []

        for char in line:
            if char == "'" and not in_double_quote:
                in_single_quote = not in_single_quote
            elif char == '"' and not in_single_quote:
                in_double_quote = not in_double_quote

            if not in_single_quote and not in_double_quote:
                if char == ";" or char == "$":
                    return "".join(result_chars).rstrip()

            result_chars.append(char)

        return line

    # ------------------------------------------------------------------ #
    # Warnings
    # ------------------------------------------------------------------ #

    @staticmethod
    def _add_summary_warnings(
        components: List[ParsedComponent],
        skipped: List[Dict[str, str]],
        warnings: List[str],
    ) -> None:
        review_n = sum(1 for c in components if c.needs_review)
        if review_n:
            warnings.append(
                f"{review_n} component(s) need a component type set manually "
                "before use."
            )
        if skipped:
            warnings.append(
                f"{len(skipped)} source/coupling element(s) skipped "
                "(not failure-rate components)."
            )


# ============================================================================
# CONVENIENCE FUNCTION
# ============================================================================


async def parse_netlist_content(
    content: str,
    filename: str = "netlist.net",
) -> Dict[str, Any]:
    """Parse netlist content -> JSON-serializable dict (async)."""
    parser = NetlistParser()
    result = await parser.parse(content, filename)
    return result.to_dict()