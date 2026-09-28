# app/services/bom_enrichment/candidates.py
"""The leaves a BOM row may become, for a document's BASE norm (feature 8).

SN 29500 / IEC 62380 pick from their own data book; Custom picks an IEC 61709
leaf. Built from the modules /failure-rate/base-taxonomy reads, so a candidate
never names a leaf the endpoint does not offer. Each carries what the prompt
and the merge need, plus (via its default IEC 61709 mapping) the family, the
Annex A mode input and whether it has an LED current ratio.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from typing import Optional, Union

from app.engine import taxonomy as iec61709
from app.engine.stages.base import iec62380
from app.engine.stages.modes.iec61709_failuremode import required_mode_input
from app.standards import sn29500_taxonomy

Triple = tuple[str, str, str]


@dataclass(frozen=True)
class Candidate:
    key: Triple                        # the base norm's own triple (Custom: IEC 61709)
    label: str
    mapping: Triple                    # default IEC 61709 leaf (Custom: == key)
    family: str                        # IEC 61709 family of `mapping`
    codes: tuple[str, ...] = ()
    band: Optional[dict] = None        # {"parameter", "op", "threshold", "unit"}
    per_element: bool = False
    ambiguous: bool = False
    derives: dict = field(default_factory=dict)
    mode_input: Optional[str] = None   # Annex A input of `mapping`, e.g. "ceramic_class"
    led_current: bool = False          # `mapping` has an LED/IRED current ratio
    user_base_rate: bool = False       # IEC 62380 IC: lambda_die + lambda_package entered

    @property
    def key_str(self) -> str:
        return "/".join(self.key)


@dataclass(frozen=True)
class CandidateSet:
    norm: str
    items: tuple[Candidate, ...]
    by_key: dict = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "by_key", {c.key: c for c in self.items})

    def get(self, key: Union[str, Triple, None]) -> Optional[Candidate]:
        """A candidate by triple or by its "class/technology/subtype" string."""
        if key is None:
            return None
        if isinstance(key, str):
            key = tuple(p.strip() for p in key.split("/"))  # type: ignore[assignment]
        return self.by_key.get(tuple(key))  # type: ignore[arg-type]

    def siblings(self, c: Candidate) -> list[Candidate]:
        """Candidates sharing c's class and technology (c included), in order."""
        return [x for x in self.items if x.key[:2] == c.key[:2]]


def _mapped_facts(mapping: Triple) -> tuple[str, Optional[str], bool]:
    row = iec61709.lookup(*mapping) or {}
    current = (row.get("current_spec") or {}).get("kind")
    return row.get("family", ""), required_mode_input(*mapping), current == "ratio_led"


def _from_base_module(module) -> tuple[Candidate, ...]:
    out = []
    for key in module.all_keys():
        row = module.lookup(*key)
        mapping = tuple(row["maps_to"])
        family, mode_input, led = _mapped_facts(mapping)
        out.append(Candidate(
            key=tuple(key), label=row["label"], mapping=mapping, family=family,
            codes=tuple(row.get("codes", ())),
            band=dict(row["band"]) if row.get("band") else None,
            per_element=bool(row.get("per_element", False)),
            ambiguous=bool(row.get("ambiguous", False)),
            derives=dict(row.get("derives", {})),
            mode_input=mode_input, led_current=led,
            user_base_rate=row.get("base_rate_source") == "user_die_package",
        ))
    return tuple(out)


def _from_iec61709() -> tuple[Candidate, ...]:
    out = []
    for key in iec61709.all_keys():
        row = iec61709.lookup(*key)
        if row is None or row.get("deprecated"):
            continue
        family, mode_input, led = _mapped_facts(key)
        label = " / ".join(k.replace("_", " ") for k in key)
        out.append(Candidate(key=tuple(key), label=label, mapping=tuple(key), family=family,
                             mode_input=mode_input, led_current=led))
    return tuple(out)


@lru_cache(maxsize=None)
def candidates_for(base_norm: str) -> CandidateSet:
    """The candidate leaves for a document's base norm; empty for a norm with
    no selectable taxonomy (MILHDBK)."""
    if base_norm == "SN29500":
        return CandidateSet(base_norm, _from_base_module(sn29500_taxonomy))
    if base_norm == "IEC62380":
        return CandidateSet(base_norm, _from_base_module(iec62380))
    if base_norm == "Custom":
        return CandidateSet(base_norm, _from_iec61709())
    return CandidateSet(base_norm, ())
