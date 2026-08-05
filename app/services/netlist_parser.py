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

logger = logging.getLogger(__name__)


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

        cleaned = self._preprocess(file_content)
        raw = self._extract_raw(cleaned, filename)

        components: List[ParsedComponent] = []
        skipped: List[Dict[str, str]] = []
        warnings: List[str] = []
        llm_pending: List[ParsedComponent] = []
        llm_models: Dict[str, str] = {}

        for name, first_char, value_model in raw:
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
    ) -> List[Tuple[str, str, Optional[str]]]:
        """Return (refdes, first_char, value_model) for every element."""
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

            out: List[Tuple[str, str, Optional[str]]] = []
            for name in names:
                first_char = name[0].upper() if name else ""
                value_model = self._value_of(editor, name)
                out.append((name, first_char, value_model))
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