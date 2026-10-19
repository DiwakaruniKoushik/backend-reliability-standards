# app/services/gerber_parser.py

"""
Gerber X3 / X2 component-layer parser (reliability-standards).

The Gerber-upload counterpart to app/services/netlist_parser.py and
app/services/bom_parser.py: reads an uploaded Gerber file (or a .zip of Gerber
files) and derives draft reliability components from the X3/X2 COMPONENT
attributes (%TO.C / .CVal / .CMfr / .CMPN / ...), one component per reference
designator.

WHAT GERBER GIVES, AND WHAT IT DOES NOT
    Gerber X3 attaches machine-readable component attributes to each placement:
    reference designator (.C), value (.CVal), manufacturer (.CMfr), MPN
    (.CMPN), footprint (.CFtp), package (.CPgN), mount (.CMnt), rotation
    (.CRot), plus the layer's mounting side (from FileFunction). This parser
    reads ONLY that attribute data -- it does NOT try to recover designators
    from a plain silkscreen layer, where text is drawn as pen strokes with no
    machine-readable string (that path was measured at ~0% recovery; see the
    gerber-poc spike). Whether a given upload carries value/mfr/mpn depends
    entirely on the exporter: many tools emit only .C (RefDes + placement) on
    the copper layer, so those fields simply come through EMPTY, exactly as an
    unmapped BOM column would -- never an error.

CLASSIFICATION REUSES bom_parser WHOLESALE
    A Gerber has no "part type" column, but a PCB reference-designator PREFIX is
    a strong deterministic type signal (R -> resistor, LED -> led, FB -> ferrite
    bead, ...). We map the prefix to the SAME part-type vocabulary bom_parser
    already classifies (DETERMINISTIC_PART_TYPE), then run bom_parser's own
    deterministic + LLM classification so a Gerber row and a BOM row for the
    same part resolve identically. Only prefixes NOT in the map fall to the LLM
    (fed value/mpn/footprint), matching bom_parser's "deterministic first, LLM
    for the rest". The result shape is bom_parser's BomParseResult, so the
    import-gerber route maps it exactly as it maps a BOM parse.

THIS MODULE DOES NOT TOUCH THE DATABASE
    parse()/parse_gerber_content() return data; the import-gerber route merges
    it (ReliabilityComponentService.merge_components) and records provenance,
    exactly as parse-netlist / import-bom do underneath their parsers.
"""

from __future__ import annotations

import io
import logging
import re
import zipfile
from typing import Any, Dict, List, Optional

from app.services.bom_parser import (
    DETERMINISTIC_PART_TYPE,
    BomParser,
    BomParseResult,
    ParsedBomComponent,
    _lookup_deterministic,
)

logger = logging.getLogger(__name__)


# ============================================================================
# ERRORS
# ============================================================================


class GerberParseError(Exception):
    """Raised when the upload cannot be parsed at all (empty / unreadable /
    unsupported) -- mirrors NetlistParseError / BomParseError."""

    def __init__(self, message: str, filename: Optional[str] = None):
        self.message = message
        self.filename = filename
        super().__init__(message)


# ============================================================================
# PCB REFERENCE-DESIGNATOR PREFIX -> bom_parser PART-TYPE WORD
# ============================================================================

# Leading alpha run of a RefDes -> a key that EXISTS in
# bom_parser.DETERMINISTIC_PART_TYPE, so classification is shared with the BOM
# importer rather than re-derived. A prefix not listed here yields no part_type,
# and the row falls to the LLM classifier (fed value/mpn/footprint), exactly as
# an unrecognised BOM Part-Type does. Deliberately conservative: an ambiguous
# prefix (e.g. VR = varistor or voltage-regulator) is left OUT rather than
# guessed.
PREFIX_TO_PARTTYPE: Dict[str, str] = {
    "R": "resistor",
    "RN": "resistor",
    "C": "capacitor",
    "L": "inductor",
    "FB": "ferrite bead",
    "T": "transformer",
    "TR": "transformer",
    "D": "diode",
    "LED": "led",
    "Q": "transistor",
    "U": "ic",
    "IC": "ic",
    "J": "connector",
    "P": "connector",
    "CN": "connector",
    "CON": "connector",
    "Y": "crystal",
    "X": "crystal",
    "XTAL": "crystal",
    "F": "fuse",
    "SW": "switch",
    "S": "switch",
    "K": "relay",
    "RLY": "relay",
    "BT": "battery",
    "BAT": "battery",
    "MOV": "varistor",
    "RV": "varistor",
}

# Fail-loud at import: every part-type word above must be a real key in
# bom_parser's table, so a Gerber row and a BOM row for the same part always
# classify the same way. If the table ever drops a word, this crashes on import
# with a clear message rather than silently mis-typing every such prefix.
_bad_words = {w for w in PREFIX_TO_PARTTYPE.values() if w not in DETERMINISTIC_PART_TYPE}
assert not _bad_words, (
    "gerber_parser PREFIX_TO_PARTTYPE references part-type words absent from "
    f"bom_parser.DETERMINISTIC_PART_TYPE: {sorted(_bad_words)}."
)

_PREFIX_RE = re.compile(r"^([A-Za-z]+)")


def _part_type_for(refdes: str) -> Optional[str]:
    """RefDes -> the bom_parser part-type word implied by its leading alpha run,
    or None if the prefix is not in PREFIX_TO_PARTTYPE (caller -> LLM)."""
    m = _PREFIX_RE.match(refdes or "")
    if not m:
        return None
    return PREFIX_TO_PARTTYPE.get(m.group(1).upper())


# ============================================================================
# LOW-LEVEL GERBER X2/X3 EXTRACTION
# ============================================================================
# Gerber is 2D vector graphics: extended commands wrapped in %...*% (format,
# units, apertures, ATTRIBUTES) interleaved with *-terminated coordinate/D-op
# words. A component is one graphics object (D03 flash -- or, on real KiCad
# copper layers, a D01 draw) that carries an active %TO.C attribute; its x/y is
# the placement. Object attributes persist until reset by %TD*%.

_EXT_RE = re.compile(r"%(.*?)\*%", re.DOTALL)          # %...*%  (extended command)
_COORD_RE = re.compile(
    r"(?:X([+-]?\d+))?(?:Y([+-]?\d+))?(?:I[+-]?\d+)?(?:J[+-]?\d+)?D0?([123])\*"
)
_FS_RE = re.compile(r"FSLA?X(\d)(\d)Y(\d)(\d)")
_MO_RE = re.compile(r"MO(MM|IN)")
_FF_RE = re.compile(r"TF\.FileFunction,([^*]*)")
_ESCAPE_RE = re.compile(r"\\([0-9A-Fa-f]{4})")

_GERBER_EXTS = {".gbr", ".gto", ".gbo", ".cmp", ".gtp", ".gbp", ".g1", ".g2",
                ".gtl", ".gbl", ".gerber", ".pho", ".art"}
_SKIP_EXTS = {".zip", ".svg", ".png", ".jpg", ".pdf", ".drl", ".xln", ".txt",
              ".json", ".md", ".py", ".gbrjob", ".xls", ".xlsx", ".csv"}

# Object-attribute name -> the extracted field it drives.
_ATTR_FIELDS = {
    "CVal": "value",
    "CMfr": "manufacturer",
    "CMPN": "mpn",
    "CFtp": "footprint",
    "CPgN": "package",
    "CMnt": "mount",
}


class _CoordFormat:
    """The active coordinate format (%FS%) and units (%MO%). Only enough to turn
    a coordinate token into millimetres for the placement location."""

    def __init__(self) -> None:
        self.x_int = self.x_dec = 2
        self.y_int = self.y_dec = 6
        self.units = "mm"

    def to_mm(self, tok: Optional[str], is_y: bool) -> Optional[float]:
        if tok is None:
            return None
        dec = self.y_dec if is_y else self.x_dec
        try:
            raw = int(tok)
        except (TypeError, ValueError):
            return None
        val = raw / (10 ** dec)            # leading-zero-omitted absolute form
        if self.units == "in":
            val *= 25.4
        return val


def _decode_field(value: Optional[str]) -> Optional[str]:
    """Gerber attribute value -> plain text: strip surrounding quotes and decode
    the \\XXXX hex escapes real tools use for reserved chars (KiCad writes a
    comma inside a net/value as \\002C)."""
    if value is None:
        return None
    s = value.strip()
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        s = s[1:-1]
    s = _ESCAPE_RE.sub(lambda m: chr(int(m.group(1), 16)), s)
    return s or None


def _tokenize(text: str):
    """Linearise the stream into ordered ('ext', body) / ('op', word) events,
    preserving the interleaving so an attribute set before a placement is
    correctly associated with it."""
    pos = 0
    for m in _EXT_RE.finditer(text):
        gap = text[pos:m.start()]
        for cm in _COORD_RE.finditer(gap):
            yield ("op", cm.group(0))
        yield ("ext", m.group(1))
        pos = m.end()
    for cm in _COORD_RE.finditer(text[pos:]):
        yield ("op", cm.group(0))


def _merge_fill(dst: Dict[str, Any], src: Dict[str, Any]) -> None:
    """Fill only the fields dst is missing from src (first occurrence wins for a
    value already present)."""
    for k, v in src.items():
        if v is not None and dst.get(k) is None:
            dst[k] = v


def _parse_one(text: str) -> Dict[str, Dict[str, Any]]:
    """Extract components from one Gerber file's text, keyed by RefDes. Never
    raises -- whatever was recovered before any error is kept."""
    out: Dict[str, Dict[str, Any]] = {}
    try:
        fmt = _CoordFormat()
        side: Optional[str] = None
        cur_x: Optional[float] = None
        cur_y: Optional[float] = None

        cur_ref: Optional[str] = None
        cur = {"value": None, "manufacturer": None, "mpn": None,
               "footprint": None, "package": None, "mount": None,
               "rotation": None}

        def _record() -> None:
            if not cur_ref:
                return
            loc = ([round(cur_x, 6), round(cur_y, 6)]
                   if cur_x is not None and cur_y is not None else None)
            comp = {"name": cur_ref, "side": side, "location": loc, **cur}
            existing = out.get(cur_ref)
            if existing is None:
                out[cur_ref] = comp
            else:
                _merge_fill(existing, comp)

        for kind, body in _tokenize(text):
            if kind == "ext":
                fs = _FS_RE.search(body)
                if fs:
                    fmt.x_int, fmt.x_dec = int(fs.group(1)), int(fs.group(2))
                    fmt.y_int, fmt.y_dec = int(fs.group(3)), int(fs.group(4))
                    continue
                mo = _MO_RE.search(body)
                if mo:
                    fmt.units = "mm" if mo.group(1) == "MM" else "in"
                    continue
                ff = _FF_RE.search(body)
                if ff:
                    payload = ff.group(1)
                    if "Component" in payload:
                        if re.search(r",Bot\b", payload):
                            side = "bottom"
                        elif re.search(r",Top\b", payload):
                            side = "top"
                    continue

                if body.startswith("TD"):
                    name = body[2:]
                    if name == "":                     # %TD*% clears ALL object attrs
                        cur_ref = None
                        cur = {k: None for k in cur}
                    else:                              # %TD<name>*% clears one
                        n = name.lstrip(".")
                        if n == "C":
                            cur_ref = None
                        elif n == "CRot":
                            cur["rotation"] = None
                        elif n in _ATTR_FIELDS:
                            cur[_ATTR_FIELDS[n]] = None
                    continue

                if body.startswith("TO."):
                    rest = body[3:]
                    if "," in rest:
                        nm, _, val = rest.partition(",")
                    else:
                        nm, val = rest, ""
                    nm = nm.strip()
                    dval = _decode_field(val)
                    if nm == "C":
                        # F17: uppercase like the netlist and BOM imports, so
                        # the merge matches a part across all three sources.
                        cur_ref = dval.upper() if dval else None
                    elif nm == "CRot":
                        try:
                            cur["rotation"] = float(dval)
                        except (TypeError, ValueError):
                            cur["rotation"] = None
                    elif nm in _ATTR_FIELDS:
                        cur[_ATTR_FIELDS[nm]] = dval or None
                    continue
                # any other extended command (apertures, polarity, %TA...) -> ignore

            else:  # 'op'
                cm = _COORD_RE.match(body)
                if not cm:
                    continue
                nx = fmt.to_mm(cm.group(1), is_y=False)
                ny = fmt.to_mm(cm.group(2), is_y=True)
                if nx is not None:
                    cur_x = nx
                if ny is not None:
                    cur_y = ny
                _record()
    except Exception as e:  # never let one malformed file abort the import
        logger.warning("gerber_parser: partial parse (%s)", e)
    return out


# ============================================================================
# FILE / ZIP READING
# ============================================================================


def _decode(raw: bytes) -> str:
    for enc in ("utf-8", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="ignore")


def _looks_like_gerber(name: str, head: str) -> bool:
    ext = ("." + name.rsplit(".", 1)[1].lower()) if "." in name else ""
    if ext in _GERBER_EXTS:
        return True
    if ext in _SKIP_EXTS:
        return False
    # extensionless / unknown: sniff for a Gerber signature
    return any(sig in head for sig in ("%FS", "%MO", "%TF", "G04"))


def _extract_all(file_bytes: bytes, filename: str) -> Dict[str, Dict[str, Any]]:
    """Return every component found across the upload (a single Gerber file or a
    .zip of them), deduped by RefDes across files."""
    merged: Dict[str, Dict[str, Any]] = {}

    def _absorb(comps: Dict[str, Dict[str, Any]]) -> None:
        for name, comp in comps.items():
            if name in merged:
                _merge_fill(merged[name], comp)
            else:
                merged[name] = comp

    lower = (filename or "").lower()
    if lower.endswith(".zip"):
        try:
            zf = zipfile.ZipFile(io.BytesIO(file_bytes))
        except zipfile.BadZipFile:
            raise GerberParseError(
                f"'{filename}' is not a readable .zip archive.", filename
            )
        with zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                try:
                    raw = zf.read(info)
                except Exception:
                    continue
                text = _decode(raw)
                if _looks_like_gerber(info.filename, text[:4096]):
                    _absorb(_parse_one(text))
    else:
        _absorb(_parse_one(_decode(file_bytes)))

    return merged


# ============================================================================
# PARSER (public)
# ============================================================================


class GerberParser:
    """Parse an uploaded Gerber file / .zip into draft reliability components,
    classifying each by RefDes prefix (deterministic) then LLM for the rest --
    the Gerber analog of BomParser."""

    async def parse(self, file_bytes: bytes, filename: str) -> BomParseResult:
        logger.info("Parsing Gerber: %s", filename)

        if not file_bytes:
            raise GerberParseError("Uploaded file is empty.", filename)

        found = _extract_all(file_bytes, filename)

        warnings: List[str] = []
        components: List[ParsedBomComponent] = []
        for name in sorted(found):
            c = found[name]
            components.append(
                ParsedBomComponent(
                    name=name,
                    value_model=c.get("value"),
                    quantity=1,                       # one placement = one instance
                    manufacturer=c.get("manufacturer"),
                    mpn=c.get("mpn"),
                    part_type=_part_type_for(name),   # prefix -> bom_parser word
                    description=c.get("footprint") or c.get("package"),
                )
            )

        if not components:
            warnings.append(
                "No component attributes (%TO.C) were found. This is normal for a "
                "plain silkscreen/copper Gerber without X2/X3 assembly data -- "
                "export a component/assembly layer (Gerber X3) to import parts."
            )

        # -- classification: deterministic (by prefix) first, LLM for the rest --
        # Reuses bom_parser wholesale so a Gerber row and a BOM row for the same
        # part resolve identically (see the module docstring).
        pending: List[ParsedBomComponent] = []
        for comp in components:
            hit = _lookup_deterministic(comp.part_type)
            if hit is not None:
                fam, base = hit
                comp.family, comp.base_class = fam, base
                comp.family_source = "deterministic" if fam else "unresolved"
                comp.base_class_source = "deterministic" if base else "unresolved"
                comp.needs_review = fam is None or base is None
                comp.review_reason = (
                    None if not comp.needs_review else
                    f"RefDes '{comp.name}' resolved on only one taxonomy axis -- "
                    "set the other manually"
                )
            else:
                comp.needs_review = True
                comp.review_reason = "pending classification"
                pending.append(comp)

        if pending:
            await BomParser()._classify(pending, warnings)

        review_n = sum(1 for c in components if c.needs_review)
        if review_n:
            warnings.append(
                f"{review_n} component(s) need a component type set manually "
                "before use."
            )

        return BomParseResult(components=components, skipped=[], warnings=warnings)


async def parse_gerber_content(file_bytes: bytes, filename: str) -> Dict[str, Any]:
    """Parse Gerber bytes -> JSON-serializable dict (async). The Gerber analog of
    parse_netlist_content; returns BomParseResult.to_dict() so the
    import-gerber route consumes it exactly like a BOM parse."""
    result = await GerberParser().parse(file_bytes, filename)
    return result.to_dict()
