"""
The standards CATALOGUE -- pure metadata, no engine imports.

Answers, in ONE place, every question the models, service, API and frontend
used to answer by comparing norm names (spec section 3, P1-P14):
  - which axes (base / operating / modes) a standard implements in this build
  - which part vocabulary its providers key on (None = no part selection)
  - whether its modes axis needs the document environment
  - which operating-input form the UI renders ("iec61709" = the existing
    family-specific form; "spec" = inputs derived from factor specs)
  - which axes must be chosen together (fused, FIDES-style; spec D23)

Enum values that are real future norms but absent here (MILHDBK, or SN29500 on
the modes axis) stay valid API values; the service answers them with 501.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Optional

AXES: tuple[str, ...] = ("base", "operating", "modes")

#: Every vocabulary maps to this one (spec D22). It is also the vocabulary the
#: IEC 61709 operating and modes providers key on (the request's `component`).
PIVOT_VOCABULARY = "IEC61709"


@dataclass(frozen=True)
class StandardInfo:
    id: str
    label: str
    edition: Optional[str]
    axes: frozenset[str]
    vocabulary: Optional[str]
    fused: frozenset[str] = frozenset()
    modes_requires_environment: bool = False
    operating_inputs: Optional[Literal["iec61709", "spec"]] = None
    theta_op_always_required: bool = False
    capabilities: frozenset[str] = frozenset()
    axis_summaries: dict[str, str] = field(default_factory=dict)


_CATALOGUE: dict[str, StandardInfo] = {
    "Custom": StandardInfo(
        id="Custom", label="Custom", edition=None,
        axes=frozenset({"base", "operating", "modes"}), vocabulary=None,
        axis_summaries={
            "base": "enter λ_ref directly",
            "operating": "enter λ_op directly",
            "modes": "no failure-mode split",
        },
    ),
    "IEC62380": StandardInfo(
        id="IEC62380", label="IEC TR 62380", edition=None,
        axes=frozenset({"base"}), vocabulary="IEC62380",
        axis_summaries={"base": "tabulated base rates"},
    ),
    "IEC61709": StandardInfo(
        id="IEC61709", label="IEC 61709", edition="IEC 61709:2017",
        axes=frozenset({"operating", "modes"}), vocabulary="IEC61709",
        modes_requires_environment=True, operating_inputs="iec61709",
        theta_op_always_required=True,
        axis_summaries={
            "operating": "compute π factors",
            "modes": "Annex A failure modes",
        },
    ),
    "SN29500": StandardInfo(
        id="SN29500", label="SN 29500",
        edition="SN 29500-2:2010-09 / -3:2009-06 / -4:2004-03",
        axes=frozenset({"base", "operating"}), vocabulary="SN29500",
        operating_inputs="spec",
        capabilities=frozenset({
            "element_count", "quality_grade", "duty_cycle", "drift_sensitive",
        }),
        axis_summaries={
            "base": "tabulated base rates (ICs, discretes, passives)",
            "operating": "compute π factors (ICs, discretes, passives)",
        },
    ),
}


def get(standard_id: str) -> Optional[StandardInfo]:
    return _CATALOGUE.get(standard_id)


def implements(standard_id: str, axis: str) -> bool:
    info = _CATALOGUE.get(standard_id)
    return info is not None and axis in info.axes


def providers_for(axis: str) -> list[StandardInfo]:
    """Standards implementing `axis`, in catalogue order (stable for UIs)."""
    return [s for s in _CATALOGUE.values() if axis in s.axes]


def all_standards() -> list[StandardInfo]:
    return list(_CATALOGUE.values())


def vocabulary_of(standard_id: str) -> Optional[str]:
    info = _CATALOGUE.get(standard_id)
    return info.vocabulary if info else None


def modes_requires_environment(standard_id: str) -> bool:
    info = _CATALOGUE.get(standard_id)
    return bool(info and "modes" in info.axes and info.modes_requires_environment)


def validate_combination(base: str, operating: str, modes: str) -> None:
    """Raise ValueError if a fused standard is chosen on only some of its fused
    axes. Every other combination is legal (spec D2: free mixing)."""
    chosen = {"base": base, "operating": operating, "modes": modes}
    for info in _CATALOGUE.values():
        if not info.fused:
            continue
        on = {axis for axis in info.fused if chosen[axis] == info.id}
        if on and on != set(info.fused):
            missing = sorted(set(info.fused) - on)
            raise ValueError(
                f"{info.id} provides {sorted(info.fused)} only together; it is "
                f"selected on {sorted(on)} but not on {missing}."
            )
