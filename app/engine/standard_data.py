"""
Generic loader + validators for a standard's declarative data files (spec D7,
D8). One loader for every standard: SN 29500 now, FIDES / MIL-HDBK later.

WHY DATA FILES
    The tables are transcriptions a reliability engineer must be able to review
    without reading Python, diff cleanly, and version with the code so a result
    is reproducible from a commit. Every invariant below is checked at IMPORT
    time: a transcription slip stops the app from starting rather than
    producing a wrong number at request time (same policy as
    engine/stages/base/iec62380._validate).

WHAT THIS MODULE DOES NOT KNOW
    Any standard's numbers, or any cross-file rule (e.g. "a type has pi_T iff it
    has theta_1"). Those live in the standard's own data package
    (engine/data/<standard>/__init__.py), which calls these parsers.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Mapping, Optional

import yaml

Triple = tuple[str, str, str]


class StandardDataError(ValueError):
    """A standard's data file violates its schema."""


def load_yaml(path: Path) -> dict:
    with path.open(encoding="utf-8") as fh:
        doc = yaml.safe_load(fh)
    if not isinstance(doc, dict):
        raise StandardDataError(f"{path.name}: the top level must be a mapping")
    return doc


# --- primitives --------------------------------------------------------------

def _triple(value: Any, where: str) -> Triple:
    if (
        not isinstance(value, list)
        or len(value) != 3
        or not all(isinstance(p, str) and p for p in value)
    ):
        raise StandardDataError(
            f"{where}: a key must be a list of three non-empty strings, got {value!r}"
        )
    return (value[0], value[1], value[2])


def _number(value: Any, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise StandardDataError(f"{where}: expected a finite number, got {value!r}")
    return float(value)


def _positive(value: Any, where: str, *, allow_zero: bool = False) -> float:
    n = _number(value, where)
    if n < 0 or (n == 0 and not allow_zero):
        raise StandardDataError(f"{where}: must be {'>= 0' if allow_zero else '> 0'}, got {value!r}")
    return n


def _string(value: Any, where: str) -> str:
    if not isinstance(value, str) or not value:
        raise StandardDataError(f"{where}: expected a non-empty string, got {value!r}")
    return value


def _mapping(value: Any, where: str) -> Mapping:
    if not isinstance(value, dict):
        raise StandardDataError(f"{where}: expected a mapping, got {value!r}")
    return value


def _rows(doc: Mapping, where: str) -> list:
    rows = doc.get("rows")
    if not isinstance(rows, list) or not rows:
        raise StandardDataError(f"{where}: 'rows' must be a non-empty list")
    return rows


# --- base rates --------------------------------------------------------------

THETA_BASES = frozenset({
    "capacitor_temperature",
    "resistor_element_temperature",
    "winding_temperature",
    "junction_temperature",
    "virtual_junction_temperature",
})
BAND_PARAMETERS = frozenset({"resistance", "current", "frequency"})


@dataclass(frozen=True)
class Band:
    parameter: Literal["resistance", "current", "frequency"]
    op: Literal["le", "gt"]
    threshold: float
    unit: str

    def contains(self, value: float) -> bool:
        """A value exactly on the threshold belongs to the 'le' band."""
        return value <= self.threshold if self.op == "le" else value > self.threshold


@dataclass(frozen=True)
class BaseRateRow:
    key: Triple
    label: str
    lambda_ref: float
    theta_1: Optional[float] = None
    theta_basis: Optional[str] = None
    u_ref_over_u_max: Optional[float] = None
    per_element: bool = False
    band: Optional[Band] = None
    codes: tuple[str, ...] = ()
    edition: str = ""
    bracketed: bool = False
    notes: tuple[str, ...] = ()


def _band(raw: Any, where: str) -> Band:
    b = _mapping(raw, where)
    parameter = b.get("parameter")
    if parameter not in BAND_PARAMETERS:
        raise StandardDataError(f"{where}.parameter: expected one of {sorted(BAND_PARAMETERS)}, got {parameter!r}")
    op = b.get("op")
    if op not in ("le", "gt"):
        raise StandardDataError(f"{where}.op: expected 'le' or 'gt', got {op!r}")
    return Band(
        parameter=parameter,
        op=op,
        threshold=_positive(b.get("threshold"), f"{where}.threshold"),
        unit=_string(b.get("unit"), f"{where}.unit"),
    )


def parse_base_rates(doc: Mapping) -> tuple[str, dict[Triple, BaseRateRow]]:
    edition = _string(doc.get("edition"), "base_rates.edition")
    out: dict[Triple, BaseRateRow] = {}
    for i, raw in enumerate(_rows(doc, "base_rates")):
        where = f"base_rates.rows[{i}]"
        r = _mapping(raw, where)
        key = _triple(r.get("key"), f"{where}.key")
        if key in out:
            raise StandardDataError(f"{where}: duplicate key {key}")

        theta_1 = r.get("theta_1")
        theta_basis = r.get("theta_basis")
        if (theta_1 is None) != (theta_basis is None):
            raise StandardDataError(f"{where}: theta_1 and theta_basis must be given together")
        if theta_1 is not None:
            theta_1 = _number(theta_1, f"{where}.theta_1")
            if theta_basis not in THETA_BASES:
                raise StandardDataError(
                    f"{where}.theta_basis: expected one of {sorted(THETA_BASES)}, got {theta_basis!r}"
                )

        u = r.get("u_ref_over_u_max")
        if u is not None:
            u = _positive(u, f"{where}.u_ref_over_u_max")
            if u > 1:
                raise StandardDataError(f"{where}.u_ref_over_u_max: must be <= 1, got {u}")

        per_element = r.get("per_element", False)
        if not isinstance(per_element, bool):
            raise StandardDataError(f"{where}.per_element: expected true/false, got {per_element!r}")

        codes = r.get("codes", [])
        if not isinstance(codes, list) or not all(isinstance(c, str) and c for c in codes):
            raise StandardDataError(f"{where}.codes: expected a list of strings")

        bracketed = r.get("bracketed", False)
        if not isinstance(bracketed, bool):
            raise StandardDataError(f"{where}.bracketed: expected true/false, got {bracketed!r}")

        notes = r.get("notes", [])
        if not isinstance(notes, list) or not all(isinstance(n, str) and n for n in notes):
            raise StandardDataError(f"{where}.notes: expected a list of strings")

        out[key] = BaseRateRow(
            key=key,
            label=_string(r.get("label"), f"{where}.label"),
            lambda_ref=_positive(r.get("lambda_ref"), f"{where}.lambda_ref"),
            theta_1=theta_1,
            theta_basis=theta_basis,
            u_ref_over_u_max=u,
            per_element=per_element,
            band=_band(r["band"], f"{where}.band") if "band" in r else None,
            codes=tuple(codes),
            edition=edition,
            bracketed=bracketed,
            notes=tuple(notes),
        )
    _check_band_families(out)
    return edition, out


def merge_base_rates(
    parts: list[tuple[str, dict[Triple, BaseRateRow]]]
) -> dict[Triple, BaseRateRow]:
    """Merge the per-part outputs of parse_base_rates into one table. A key
    duplicated across parts is a transcription/config error, not a silent
    override, so it raises."""
    out: dict[Triple, BaseRateRow] = {}
    for _edition, rows in parts:
        for key, row in rows.items():
            if key in out:
                raise StandardDataError(
                    f"base rates: key {key} is defined in more than one part "
                    f"({out[key].edition!r} and {row.edition!r})"
                )
            out[key] = row
    return out


def _check_band_families(rows: dict[Triple, BaseRateRow]) -> None:
    """Rows sharing (class, technology) whose subtypes are value bands must be
    exactly one 'le' and one 'gt' band on the same parameter and threshold, and
    must not be mixed with un-banded siblings. Otherwise a value could fall in
    no band, or in two."""
    families: dict[tuple[str, str], list[BaseRateRow]] = {}
    for row in rows.values():
        if row.band is not None:
            families.setdefault(row.key[:2], []).append(row)
    for fam, members in families.items():
        if any(r.key[:2] == fam and r.band is None for r in rows.values()):
            raise StandardDataError(f"{fam}: mixes banded and un-banded subtypes")
        params = {(m.band.parameter, m.band.threshold) for m in members}
        ops = sorted(m.band.op for m in members)
        if len(params) != 1 or ops != ["gt", "le"]:
            raise StandardDataError(
                f"{fam}: a band family needs exactly one 'le' and one 'gt' subtype on "
                f"the same parameter and threshold, got {sorted(params)} with ops {ops}"
            )


# --- stress models -----------------------------------------------------------

@dataclass(frozen=True)
class ArrheniusGroup:
    name: str
    A: float
    ea1: float
    ea2: Optional[float]           # None = single-energy model; 0 keeps (1-A) term
    min_tabulated_theta: float
    max_tabulated_theta: float
    hold_below: Optional[float] = None


@dataclass(frozen=True)
class VoltageRatioGroup:
    name: str
    c2: float
    c3: float
    u_ref_over_u_max: float
    hold_below: Optional[float] = None


@dataclass(frozen=True)
class VoltageAbsoluteGroup:
    name: str
    c1: float
    c2: float
    u_ref: float
    hold_below: Optional[float] = None


@dataclass(frozen=True)
class CategoricalGroup:
    name: str
    input: str
    values: dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class TypeModel:
    key: Triple
    pi_T: Optional[str]
    pi_U: Optional[str]
    pi_Q: Optional[str]
    r: float                       # intermittent-operation constant (Table 10)
    pi_D: Optional[str] = None


@dataclass(frozen=True)
class StressModels:
    inv_k: float
    kelvin_offset: float
    theta_u_ref: float
    pi_T: dict[str, ArrheniusGroup]
    pi_U: dict[str, "VoltageRatioGroup | VoltageAbsoluteGroup"]
    pi_Q: dict[str, CategoricalGroup]
    types: dict[Triple, TypeModel]
    pi_D: dict[str, CategoricalGroup] = field(default_factory=dict)


def _arrhenius(name: str, raw: Any) -> ArrheniusGroup:
    where = f"stress_models.pi_T.{name}"
    g = _mapping(raw, where)
    A = _positive(g.get("A"), f"{where}.A")
    if A > 1:
        raise StandardDataError(f"{where}.A: must be <= 1, got {A}")
    ea2_raw = g.get("Ea2")
    ea2 = None if ea2_raw is None else _positive(ea2_raw, f"{where}.Ea2", allow_zero=True)
    if ea2 is None and A != 1:
        raise StandardDataError(
            f"{where}: Ea2 is null (single-energy model) but A = {A} != 1. With the "
            f"second term dropped, A cancels in the pi_T ratio, so this row is almost "
            f"certainly a transcription slip. Use Ea2: 0 to keep the (1-A) term."
        )
    lo = _number(g.get("min_tabulated_theta"), f"{where}.min_tabulated_theta")
    hi = _number(g.get("max_tabulated_theta"), f"{where}.max_tabulated_theta")
    if lo >= hi:
        raise StandardDataError(f"{where}: min_tabulated_theta must be < max_tabulated_theta")
    hold = g.get("hold_below")
    return ArrheniusGroup(
        name=name, A=A, ea1=_positive(g.get("Ea1"), f"{where}.Ea1"), ea2=ea2,
        min_tabulated_theta=lo, max_tabulated_theta=hi,
        hold_below=None if hold is None else _number(hold, f"{where}.hold_below"),
    )


def _voltage_ratio(name: str, raw: Any) -> VoltageRatioGroup:
    where = f"stress_models.pi_U.{name}"
    g = _mapping(raw, where)
    u = _positive(g.get("u_ref_over_u_max"), f"{where}.u_ref_over_u_max")
    if u > 1:
        raise StandardDataError(f"{where}.u_ref_over_u_max: must be <= 1")
    hold = g.get("hold_below")
    return VoltageRatioGroup(
        name=name, c2=_positive(g.get("C2"), f"{where}.C2"),
        c3=_positive(g.get("C3"), f"{where}.C3"), u_ref_over_u_max=u,
        hold_below=None if hold is None else _positive(hold, f"{where}.hold_below"),
    )


def _voltage_absolute(name: str, raw: Any) -> VoltageAbsoluteGroup:
    where = f"stress_models.pi_U.{name}"
    g = _mapping(raw, where)
    hold = g.get("hold_below")
    return VoltageAbsoluteGroup(
        name=name, c1=_positive(g.get("C1"), f"{where}.C1"),
        c2=_positive(g.get("C2"), f"{where}.C2"),
        u_ref=_positive(g.get("U_ref"), f"{where}.U_ref"),
        hold_below=None if hold is None else _positive(hold, f"{where}.hold_below"),
    )


def _pi_u_group(name: str, raw: Any) -> "VoltageRatioGroup | VoltageAbsoluteGroup":
    where = f"stress_models.pi_U.{name}"
    g = _mapping(raw, where)
    form = g.get("form", "voltage_ratio")
    if form == "voltage_absolute":
        return _voltage_absolute(name, g)
    if form == "voltage_ratio":
        return _voltage_ratio(name, g)
    raise StandardDataError(
        f"{where}.form: expected 'voltage_ratio' or 'voltage_absolute', got {form!r}"
    )


def _categorical(table: str, name: str, raw: Any) -> CategoricalGroup:
    where = f"stress_models.{table}.{name}"
    g = _mapping(raw, where)
    values = _mapping(g.get("values"), f"{where}.values")
    if not values:
        raise StandardDataError(f"{where}.values: must not be empty")
    return CategoricalGroup(
        name=name, input=_string(g.get("input"), f"{where}.input"),
        values={str(k): _positive(v, f"{where}.values.{k}") for k, v in values.items()},
    )


def parse_stress_models(doc: Mapping) -> StressModels:
    c = _mapping(doc.get("constants"), "stress_models.constants")
    pi_T = {n: _arrhenius(n, g) for n, g in _mapping(doc.get("pi_T", {}), "stress_models.pi_T").items()}
    pi_U = {n: _pi_u_group(n, g) for n, g in _mapping(doc.get("pi_U", {}), "stress_models.pi_U").items()}
    pi_Q = {n: _categorical("pi_Q", n, g) for n, g in _mapping(doc.get("pi_Q", {}), "stress_models.pi_Q").items()}
    pi_D = {n: _categorical("pi_D", n, g) for n, g in _mapping(doc.get("pi_D", {}), "stress_models.pi_D").items()}
    groups = {"pi_T": pi_T, "pi_U": pi_U, "pi_Q": pi_Q, "pi_D": pi_D}

    raw_types = doc.get("types")
    if not isinstance(raw_types, list) or not raw_types:
        raise StandardDataError("stress_models.types: must be a non-empty list")
    types: dict[Triple, TypeModel] = {}
    for i, raw in enumerate(raw_types):
        where = f"stress_models.types[{i}]"
        t = _mapping(raw, where)
        key = _triple(t.get("key"), f"{where}.key")
        if key in types:
            raise StandardDataError(f"{where}: duplicate key {key}")
        refs: dict[str, Optional[str]] = {}
        for factor, table in groups.items():
            name = t.get(factor)
            if name is not None and name not in table:
                raise StandardDataError(f"{where}: unknown {factor} group {name!r}")
            refs[factor] = name
        if "R" not in t:
            raise StandardDataError(f"{where}: R (intermittent-operation constant) is required")
        types[key] = TypeModel(
            key=key, pi_T=refs["pi_T"], pi_U=refs["pi_U"], pi_Q=refs["pi_Q"],
            r=_positive(t["R"], f"{where}.R", allow_zero=True),
            pi_D=refs["pi_D"],
        )

    return StressModels(
        inv_k=_positive(c.get("boltzmann_inv_ev"), "stress_models.constants.boltzmann_inv_ev"),
        kelvin_offset=_positive(c.get("kelvin_offset"), "stress_models.constants.kelvin_offset"),
        theta_u_ref=_number(c.get("theta_u_ref"), "stress_models.constants.theta_u_ref"),
        pi_T=pi_T, pi_U=pi_U, pi_Q=pi_Q, types=types, pi_D=pi_D,
    )


# --- pivot mapping -----------------------------------------------------------

@dataclass(frozen=True)
class PivotMapping:
    key: Triple
    maps_to: Triple
    alternatives: tuple[Triple, ...] = ()
    ambiguous: bool = False
    derives: dict = field(default_factory=dict)


def parse_pivot_mapping(doc: Mapping) -> dict[Triple, PivotMapping]:
    out: dict[Triple, PivotMapping] = {}
    for i, raw in enumerate(_rows(doc, "pivot_mapping")):
        where = f"pivot_mapping.rows[{i}]"
        r = _mapping(raw, where)
        key = _triple(r.get("key"), f"{where}.key")
        if key in out:
            raise StandardDataError(f"{where}: duplicate key {key}")
        maps_to = _triple(r.get("maps_to"), f"{where}.maps_to")
        alts = tuple(_triple(a, f"{where}.alternatives") for a in r.get("alternatives", []))
        ambiguous = r.get("ambiguous", False)
        if not isinstance(ambiguous, bool) or ambiguous != bool(alts):
            raise StandardDataError(f"{where}: ambiguous must be true exactly when alternatives are given")
        if maps_to in alts:
            raise StandardDataError(f"{where}: maps_to must not repeat among alternatives")
        out[key] = PivotMapping(
            key=key, maps_to=maps_to, alternatives=alts, ambiguous=ambiguous,
            derives=dict(_mapping(r.get("derives", {}), f"{where}.derives")),
        )
    return out
