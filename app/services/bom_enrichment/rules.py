# app/services/bom_enrichment/rules.py
"""Deterministic BOM-text extractors (feature 8, D1, D8, D9).

Each reads the row's Value and Description plus its optional rating column,
column first, and returns the value with the text it came from. A rule only
reports what the text says; merge.py decides whether it applies to the part
("5V" on a relay is its coil). Pure.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, Optional


@dataclass(frozen=True)
class Found:
    value: object
    evidence: str


@dataclass(frozen=True)
class Source:
    label: str      # "Value", "Description", "Voltage", ...
    text: str


@dataclass(frozen=True)
class RowText:
    value: Optional[str] = None
    description: Optional[str] = None
    voltage_col: Optional[str] = None
    power_col: Optional[str] = None
    temperature_col: Optional[str] = None
    dielectric_col: Optional[str] = None
    package_col: Optional[str] = None
    lambda_ref_col: Optional[str] = None

    def texts(self) -> list[Source]:
        out = []
        if self.value and self.value.strip():
            out.append(Source("Value", self.value.strip()))
        if self.description and self.description.strip():
            out.append(Source("Description", self.description.strip()))
        return out


@dataclass(frozen=True)
class RuleFacts:
    rated_voltage: Optional[Found]
    voltages: tuple[float, ...]          # every voltage printed in Value/Description
    rated_power: Optional[Found]
    rated_temperature: Optional[Found]
    ceramic_class: Optional[Found]
    long_life: Optional[Found]
    element_count: Optional[Found]
    package: Optional[Found]
    resistance_ohms: Optional[float]
    rated_current: Optional[Found]
    contact: Optional[Found]             # value = (U_rat volts, I_rat amps)
    lambda_ref: Optional[Found]
    code_tokens: dict[str, str]          # token -> evidence, for SN code matching


def _num(s: str) -> float:
    return float(s.replace(",", "."))


def _tidy(x: float) -> float:
    return float(f"{x:.6g}")             # 0.35000000000000003 -> 0.35


def _col(label: str, text: Optional[str]) -> Optional[Source]:
    return Source(label, text.strip()) if text and text.strip() else None


_BARE = re.compile(r"^\s*(\d+(?:[.,]\d+)?)\s*$")

# "3V3" is 3.3 V; the lookbehind keeps part numbers ("BZX84C3V3") out.
_VOLT_RKM = re.compile(r"(?<![\w.])(\d+)V(\d+)(?![\w.])")
_VOLT = re.compile(r"(?<![\w.])(\d+(?:[.,]\d+)?)\s*([km]?)V(?:DC|AC|RMS)?(?![A-Za-z])", re.I)


def _volts_in(text: str) -> list[tuple[float, str]]:
    out: list[tuple[int, float, str]] = []
    for m in _VOLT_RKM.finditer(text):
        out.append((m.start(), float(f"{m.group(1)}.{m.group(2)}"), m.group(0)))
    for m in _VOLT.finditer(text):
        if any(s <= m.start() < s + len(t) for s, _, t in out):
            continue
        prefix = m.group(2).lower()
        scale = 1000.0 if prefix == "k" else 0.001 if prefix == "m" else 1.0
        out.append((m.start(), _tidy(_num(m.group(1)) * scale), m.group(0)))
    return [(v, t) for _, v, t in sorted(out)]


def rated_voltage(row: RowText) -> Optional[Found]:
    col = _col("Voltage", row.voltage_col)
    if col:
        hits = _volts_in(col.text)
        if hits:
            return Found(hits[0][0], f"Voltage: {hits[0][1]}")
        m = _BARE.match(col.text)
        if m:
            return Found(_num(m.group(1)), f"Voltage: {col.text}")
    for src in row.texts():
        hits = _volts_in(src.text)
        if hits:
            return Found(hits[0][0], f"{src.label}: {hits[0][1]}")
    return None


def voltages(row: RowText) -> tuple[float, ...]:
    return tuple(v for src in row.texts() for v, _ in _volts_in(src.text))


_POWER_FRAC = re.compile(r"(?<![\w./])(\d+)\s*/\s*(\d+)\s*W(?![A-Za-z])")
_POWER = re.compile(r"(?<![\w./])(\d+(?:[.,]\d+)?)\s*([mk]?)W(?![A-Za-z])")


def _watts_in(text: str) -> Optional[tuple[float, str]]:
    m = _POWER_FRAC.search(text)
    if m and int(m.group(2)) > 0:
        return _tidy(int(m.group(1)) / int(m.group(2))), m.group(0)
    m = _POWER.search(text)
    if m:
        scale = 0.001 if m.group(2) == "m" else 1000.0 if m.group(2) == "k" else 1.0
        return _tidy(_num(m.group(1)) * scale), m.group(0)
    return None


def rated_power(row: RowText) -> Optional[Found]:
    col = _col("Power", row.power_col)
    if col:
        hit = _watts_in(col.text)
        if hit:
            return Found(hit[0], f"Power: {hit[1]}")
        m = _BARE.match(col.text)
        if m:
            return Found(_num(m.group(1)), f"Power: {col.text}")
    for src in row.texts():
        hit = _watts_in(src.text)
        if hit:
            return Found(hit[0], f"{src.label}: {hit[1]}")
    return None


_DEG = r"(?:°\s?C|ºC|℃|deg\s?C)"
_TEMP_RANGE = re.compile(
    r"([-−–]\s?\d{1,3}|\d{1,3})\s*" + _DEG + r"?\s*(?:~|\.\.\.?|…|to|/|[-−–])\s*\+?(\d{2,3})\s*" + _DEG,
    re.I)
_TEMP_SINGLE = re.compile(r"(?<![\w.\-−–~/])\+?(\d{2,3})\s*" + _DEG + r"(?![A-Za-z])", re.I)
_COL_RANGE = re.compile(r"([-−–]?\s?\d{1,3})\s*(?:°\s?C)?\s*(?:~|\.\.\.?|…|to|/|[-−–])\s*\+?(\d{2,3})", re.I)


def _max_temp_in(text: str) -> Optional[tuple[float, str]]:
    m = _TEMP_RANGE.search(text)
    if m:
        return float(m.group(2)), m.group(0)
    m = _TEMP_SINGLE.search(text)
    return (float(m.group(1)), m.group(0)) if m else None


def rated_temperature(row: RowText) -> Optional[Found]:
    """The upper end of a range ("-55~125°C" -> 125) or a single "105 °C". A
    lone negative ("-55°C") is a minimum and never matches."""
    col = _col("Temperature", row.temperature_col)
    if col:
        hit = _max_temp_in(col.text)
        if hit:
            return Found(hit[0], f"Temperature: {hit[1]}")
        m = _COL_RANGE.search(col.text) or _BARE.match(col.text)
        if m:
            return Found(_num(m.group(m.lastindex or 1)), f"Temperature: {col.text}")
    for src in row.texts():
        hit = _max_temp_in(src.text)
        if hit:
            return Found(hit[0], f"{src.label}: {hit[1]}")
    return None


_CLASS1 = {"C0G", "COG", "NP0", "NPO"}
_CLASS2_3 = {"X7R", "X5R", "X6S", "X7S", "X8R", "X7T", "Y5V", "Z5U", "Y5U", "Y4T"}
_TOKEN = re.compile(r"[A-Za-z0-9]+")


def ceramic_class(row: RowText) -> Optional[Found]:
    for src in [s for s in [_col("Dielectric", row.dielectric_col)] if s] + row.texts():
        for tok in _TOKEN.findall(src.text):
            if tok.upper() in _CLASS1:
                return Found("class1", f"{src.label}: {tok}")
            if tok.upper() in _CLASS2_3:
                return Found("class2_3", f"{src.label}: {tok}")
    return None


_LONG_LIFE = re.compile(r"\blong[\s-]?life\b", re.I)
_LL = re.compile(r"(?<![A-Za-z])LL(?![A-Za-z])")        # case-sensitive on purpose


def long_life(row: RowText) -> Optional[Found]:
    for src in row.texts():
        m = _LONG_LIFE.search(src.text) or _LL.search(src.text)
        if m:
            return Found("LL", f"{src.label}: {m.group(0)}")
    return None


_ELEMENTS = re.compile(r"(?<![\w.])(\d{1,2})\s*(?:elements?|resistors?)\b", re.I)
_ARRAY_OF = re.compile(r"\barray\s+of\s+(\d{1,2})\b", re.I)
_TIMES = re.compile(r"(?<![\w.])(\d{1,2})\s*[x×X](?=\s|,|$)")    # "4x", never "1x4"


def element_count(row: RowText) -> Optional[Found]:
    for src in row.texts():
        for rx in (_ELEMENTS, _ARRAY_OF, _TIMES):
            m = rx.search(src.text)
            if m:
                return Found(int(m.group(1)), f"{src.label}: {m.group(0).strip()}")
    return None


_PKG_CHIP = re.compile(r"(?<![\w.])(01005|0201|0402|0603|0805|1206|1210|1812|2010|2512)(?![\w.])")
_PKG_NAMED = re.compile(
    r"(?<![\w-])((?:SOT|SOD|TO|SOIC|SOP|SSOP|TSSOP|MSOP|QFN|DFN|LQFP|TQFP|QFP|BGA|PDIP|DIP|SC)"
    r"-?\d{1,3}(?:-\d{1,2})?|D2PAK|DPAK|SMA|SMB|SMC|MINIMELF|MELF)(?![\w])",
    re.I)


def package(row: RowText) -> Optional[Found]:
    col = _col("Package", row.package_col)
    if col:
        return Found(col.text[:24], f"Package: {col.text[:24]}")
    for src in row.texts():
        m = _PKG_CHIP.search(src.text) or _PKG_NAMED.search(src.text)
        if m:
            return Found(m.group(1), f"{src.label}: {m.group(1)}")
    return None


_MULT = {"": 1.0, "R": 1.0, "K": 1e3, "MEG": 1e6, "G": 1e9}
_RES = re.compile(r"^(\d+(?:\.\d+)?)(MEG|[RKG])?(\d+)?$", re.I)


def resistance_ohms(value: Optional[str]) -> Optional[float]:
    """ "220K", "4K7", "1MEG", "100", "0R5", "10k Ohm" -> ohms. A bare "M" is
    ambiguous (milli or mega) and, like "600R@100MHz", gives None."""
    if not value:
        return None
    s = re.sub(r"(ohms?|Ω)$", "", re.sub(r"\s+", "", value.strip()), flags=re.I)
    m = _RES.match(s)
    if not m:
        return None
    whole, suffix, frac = m.group(1), (m.group(2) or "").upper(), m.group(3) or ""
    if frac and ("." in whole or not suffix):
        return None
    return float(f"{whole}.{frac}" if frac else whole) * _MULT[suffix]


_AMPS = re.compile(r"(?<![\w.])(\d+(?:[.,]\d+)?)\s*(m|µ|u)?A(?![A-Za-z])")


def rated_current(row: RowText) -> Optional[Found]:
    for src in row.texts():
        m = _AMPS.search(src.text)
        if m:
            scale = 0.001 if m.group(2) == "m" else 1e-6 if m.group(2) in ("µ", "u") else 1.0
            return Found(_tidy(_num(m.group(1)) * scale), f"{src.label}: {m.group(0).strip()}")
    return None


_CONTACT_IV = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)\s*A\s*[,/@]?\s*(\d+(?:\.\d+)?)\s*V(?:AC|DC)?(?![A-Za-z])", re.I)
_CONTACT_VI = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)\s*V(?:AC|DC)?\s*[,/@]?\s*(\d+(?:\.\d+)?)\s*A(?![A-Za-z])", re.I)
_COIL = re.compile(r"coil", re.I)


def contact_rating(row: RowText) -> Optional[Found]:
    """A current and a voltage written together ("5A 250VAC", "30VDC/2A"). A
    lone voltage ("5V SPDT", a coil) is not one; a pair after "coil" is skipped."""
    for src in row.texts():
        for rx, amps_first in ((_CONTACT_IV, True), (_CONTACT_VI, False)):
            for m in rx.finditer(src.text):
                if _COIL.search(src.text[max(0, m.start() - 8):m.start()]):
                    continue
                a, b = float(m.group(1)), float(m.group(2))
                volts, amps = (b, a) if amps_first else (a, b)
                return Found((volts, amps), f"{src.label}: {m.group(0).strip()}")
    return None


_FIT = re.compile(r"^\s*(\d+(?:[.,]\d+)?(?:[eE][-+]?\d+)?)\s*(?:FIT)?\s*$", re.I)


def lambda_ref(row: RowText) -> Optional[Found]:
    col = _col("λ_ref", row.lambda_ref_col)
    m = _FIT.match(col.text) if col else None
    return Found(_num(m.group(1)), f"λ_ref: {col.text}") if m else None


_ALIASES = {"COG": "C0G", "NPO": "NP0"}


def code_tokens(row: RowText) -> dict[str, str]:
    out: dict[str, str] = {}
    for src in row.texts() + [s for s in [_col("Dielectric", row.dielectric_col)] if s]:
        for tok in _TOKEN.findall(src.text):
            out.setdefault(tok, f"{src.label}: {tok}")
    return out


def match_codes(tokens: dict[str, str], codes: Iterable[str]) -> Optional[str]:
    """Evidence for the first of `codes` among `tokens`. Two-letter codes (KS,
    MP, XO ...) must match exactly in upper case; longer ones in any case."""
    upper: dict[str, str] = {}
    for tok, ev in tokens.items():
        upper.setdefault(_ALIASES.get(tok.upper(), tok.upper()), ev)
    for code in codes:
        if len(code) <= 2:
            if code in tokens:
                return tokens[code]
        elif code.upper() in upper:
            return upper[code.upper()]
    return None


def extract(row: RowText) -> RuleFacts:
    return RuleFacts(
        rated_voltage=rated_voltage(row), voltages=voltages(row), rated_power=rated_power(row),
        rated_temperature=rated_temperature(row), ceramic_class=ceramic_class(row),
        long_life=long_life(row), element_count=element_count(row), package=package(row),
        resistance_ohms=resistance_ohms(row.value), rated_current=rated_current(row),
        contact=contact_rating(row), lambda_ref=lambda_ref(row), code_tokens=code_tokens(row),
    )
