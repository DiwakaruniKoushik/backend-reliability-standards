# app/services/netlist_parser.py

"""
Netlist Parser Service (reliability-standards)

Parses SPICE / LTSpice .net files into draft reliability components. Hybrid
design -- deterministic where we can be, LLM only where knowledge is
irreducible:

  * spicelib does the DETERMINISTIC extraction (refdes, value/model string).
  * A fixed first-char -> family map covers the unambiguous families
    (R/C/L -> passives; Q/M/J/Z -> discrete_semi). No LLM, no misclassification
    surface -- an 'R' can never be mis-typed.
  * Claude classifies ONLY the model-name-dependent element types (X
    subcircuits, D diodes), where a regex genuinely can't know the answer
    (OP2177 -> ic; 1N4148 -> discrete_semi; an LED model -> optoelectronic).
    Batched into a single call.
  * Independent sources (V/I) can be a real supply/battery, so they are
    surfaced as reviewable draft rows (family=None, needs_review) -- the user
    keeps-and-classifies or deletes. Never silently dropped.
  * Dependent/behavioral sources (E/F/G/H/B) and coupling statements (K) are
    pure simulation constructs -> reported in `skipped` (still visible), not
    emitted as components.
  * Anything else (behavioral switches S/W, transmission lines T/O/U, unknown
    prefixes) -> family=None, needs_review -> the user picks. We never fabricate
    a family the netlist doesn't justify.

Output per component is exactly {name, family, value_model} plus review
metadata; the user completes class/technology/subtype + operating inputs in
Phase 1/2 exactly as with a manual add.

VALID_FAMILIES is derived from the live taxonomy (single source of truth) so it
can never drift from app/engine/taxonomy.py.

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

from app.engine.taxonomy import _TAXONOMY
from app.services.llm_client import (
    LLMNotConfiguredError,
    complete_json,
)

logger = logging.getLogger(__name__)


# ============================================================================
# FAMILY SET (single source of truth = live taxonomy)
# ============================================================================

VALID_FAMILIES = frozenset(row["family"] for row in _TAXONOMY.values())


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

# Unambiguous first char -> taxonomy family. No LLM; cannot be wrong.
DETERMINISTIC_FAMILY = {
    "R": "resistor",
    "C": "capacitor",
    "L": "inductor",
    "Q": "discrete_semi",
    "J": "discrete_semi",
    "M": "discrete_semi",
    "Z": "discrete_semi",
}

# Model-name-dependent -> classified by Claude (batched into one call).
LLM_PREFIXES = frozenset({"D", "X"})

# Independent sources -> not a standard failure-rate component, BUT a V/I can be
# a real battery / supply, so we surface them as reviewable draft rows the user
# can keep (and classify) or delete -- their discretion, never silently dropped.
SOURCE_PREFIXES = frozenset({"V", "I"})

# Dependent/behavioral sources (E/F/G/H/B) and coupling statements (K) are pure
# simulation constructs / relationships, never physical parts -> reported in
# `skipped` (still visible), not emitted as components.
EXCLUDED_PREFIXES = frozenset({"E", "F", "G", "H", "B", "K"})

# Fail-loud at import: the deterministic map must reference only real families.
# If a family string is renamed in taxonomy.py this crashes on import with a
# clear message rather than silently mis-mapping every resistor.
_bad = set(DETERMINISTIC_FAMILY.values()) - VALID_FAMILIES
assert not _bad, (
    "netlist_parser DETERMINISTIC_FAMILY references families absent from "
    f"taxonomy: {sorted(_bad)}. Did the family strings change in taxonomy.py?"
)


def _build_classify_system() -> str:
    """System prompt for subcircuit/diode classification.

    The allowed set is injected from VALID_FAMILIES so prompt and validation
    share one source of truth.
    """
    families = ", ".join(sorted(VALID_FAMILIES))
    return (
        "You are an expert electronics reliability engineer. You classify "
        "components into IEC 61709 reliability families. For each component "
        "(reference designator, SPICE element type, model name), return the "
        "single best-matching family, chosen ONLY from this exact set:\n"
        f"{families}\n\n"
        "Guidance:\n"
        "- Operational amplifiers, logic, microcontrollers, memory, ADC/DAC, "
        "voltage regulators, and any other integrated circuit -> 'ic'.\n"
        "- Rectifier / switching / Zener / Schottky diodes and transistors -> "
        "'discrete_semi'.\n"
        "- LEDs, IREDs, photodiodes, phototransistors, optocouplers -> "
        "'optoelectronic'.\n"
        "- If you cannot confidently determine the family from the model "
        'name, return "unknown". Do NOT guess.\n\n'
        "Return ONLY a JSON array (no prose, no markdown) of objects:\n"
        '[{"name": "<refdes>", "family": "<family-or-unknown>"}]'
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
    """One physical component resolved from the netlist."""

    name: str
    family: Optional[str]        # one of VALID_FAMILIES, or None if unresolved
    value_model: Optional[str]   # raw value text ("10K") or model name ("OP2177")
    spice_type: str              # display label (e.g. "resistor", "subcircuit")
    family_source: str           # "deterministic" | "llm" | "unresolved"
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
                    "value_model": c.value_model,
                    "spice_type": c.spice_type,
                    "family_source": c.family_source,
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
                # Keep as a reviewable draft: family unset, user decides whether
                # to classify (e.g. a real battery/supply) or delete the row.
                components.append(
                    ParsedComponent(
                        name=name,
                        family=None,
                        value_model=value_model,
                        spice_type=spice_type,
                        family_source="unresolved",
                        needs_review=True,
                        review_reason=(
                            "independent source -- not a standard IEC 61709 "
                            "failure-rate component; delete it, or keep and set "
                            "a family if modeling a real supply/battery"
                        ),
                    )
                )
                continue

            if first_char in DETERMINISTIC_FAMILY:
                components.append(
                    ParsedComponent(
                        name=name,
                        family=DETERMINISTIC_FAMILY[first_char],
                        value_model=value_model,
                        spice_type=spice_type,
                        family_source="deterministic",
                        needs_review=False,
                    )
                )
                continue

            if first_char in LLM_PREFIXES:
                comp = ParsedComponent(
                    name=name,
                    family=None,
                    value_model=value_model,
                    spice_type=spice_type,
                    family_source="unresolved",
                    needs_review=True,
                    review_reason="pending classification",
                )
                components.append(comp)
                llm_pending.append(comp)
                llm_models[name] = value_model or ""
                continue

            # Behavioral switches (S/W), transmission lines (T/O/U), unknown:
            # never auto-classify -> flag for manual family selection.
            components.append(
                ParsedComponent(
                    name=name,
                    family=None,
                    value_model=value_model,
                    spice_type=spice_type,
                    family_source="unresolved",
                    needs_review=True,
                    review_reason=(
                        f"unrecognized or unsupported SPICE element "
                        f"'{first_char}' -- set family manually"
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
            "Classify each of these components into an IEC 61709 family:\n"
            + json.dumps(payload, indent=2)
        )

        try:
            result = await complete_json(
                prompt,
                system=_build_classify_system(),
                max_tokens=4096,
            )
        except LLMNotConfiguredError:
            # Degrade-and-flag: deterministic components still classify; only
            # subcircuits/diodes fall back to manual. Never a silent drop.
            for c in pending:
                c.review_reason = (
                    "LLM classification unavailable (ANTHROPIC_API_KEY not "
                    "set) -- set family manually"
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
                    "LLM classification failed -- set family manually"
                )
            warnings.append(f"Subcircuit/diode classification failed: {e}")
            return

        family_map = self._coerce_family_map(result)

        for c in pending:
            fam = family_map.get(c.name)
            if fam in VALID_FAMILIES:
                c.family = fam
                c.family_source = "llm"
                c.needs_review = False
                c.review_reason = None
            else:
                # "unknown", missing, or a hallucinated family -> flag, never
                # accept a family that isn't a real taxonomy marker.
                c.family = None
                c.family_source = "unresolved"
                c.needs_review = True
                c.review_reason = (
                    f"model '{models.get(c.name) or '?'}' could not be "
                    "confidently classified -- set family manually"
                )

    @staticmethod
    def _coerce_family_map(result: Any) -> Dict[str, str]:
        """Accept either a [{name, family}] list or a {name: family} dict.

        Normalizes families to lowercase (VALID_FAMILIES are all lowercase).
        """
        mapping: Dict[str, str] = {}
        if isinstance(result, dict):
            for k, v in result.items():
                if isinstance(k, str) and isinstance(v, str):
                    mapping[k] = v.strip().lower()
        elif isinstance(result, list):
            for item in result:
                if isinstance(item, dict):
                    n = item.get("name")
                    f = item.get("family")
                    if isinstance(n, str) and isinstance(f, str):
                        mapping[n] = f.strip().lower()
        return mapping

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
                f"{review_n} component(s) need a family set manually before use."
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