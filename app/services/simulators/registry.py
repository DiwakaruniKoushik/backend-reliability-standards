# app/services/simulators/registry.py
"""The one place that knows which simulators exist.

Registration is EXPLICIT -- no entry points, no import-time scanning. For a
safety tool the installed set should be readable in one file rather than
assembled by magic.

This module and the plugin modules are the only places allowed to name a
simulator; see tests/test_no_simulator_name_branching.py.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional

from app.services.simulators.base import Dialect, Engine
from app.services.simulators.altium.engine import AltiumEngine
from app.services.simulators.dialects.altium_dialect import AltiumDialect
from app.services.simulators.dialects.ltspice_dialect import LTspiceDialect
from app.services.simulators.ltspice import LTspiceEngine


@dataclass(frozen=True)
class SimulatorSpec:
    #: Stable identifier, persisted on every run. Never rename once shipped.
    name: str
    #: Display only; safe to change.
    label: str
    dialect: Dialect
    engine: Callable[[], Engine]
    file_extensions: tuple[str, ...]


@dataclass(frozen=True)
class DetectionResult:
    """`confident` separates "the file says so" from "nothing said, so I used
    the default" -- the caller needs to tell a user which happened."""

    name: Optional[str]
    confident: bool
    considered: dict[str, int]


LTSPICE = SimulatorSpec(
    name="ltspice",
    label="LTspice",
    dialect=LTspiceDialect(),
    engine=LTspiceEngine,
    file_extensions=(".net", ".cir", ".sp", ".txt"),
)

ALTIUM = SimulatorSpec(
    name="altium",
    label="Altium",
    dialect=AltiumDialect(),
    engine=AltiumEngine,
    file_extensions=(".nsx",),
)

REGISTRY: dict[str, SimulatorSpec] = {s.name: s for s in (LTSPICE, ALTIUM)}

#: The simulator assumed when nothing says otherwise. Lives here rather than
#: in a caller, so no module outside this one needs to name a simulator.
DEFAULT_SIMULATOR = "ltspice"


def get(name: str) -> SimulatorSpec:
    return REGISTRY[name]


def all_specs() -> list[SimulatorSpec]:
    return list(REGISTRY.values())


def accepted_extensions() -> tuple[str, ...]:
    seen: list[str] = []
    for spec in REGISTRY.values():
        for ext in spec.file_extensions:
            if ext not in seen:
                seen.append(ext)
    return tuple(seen)


def detect_dialect(netlist: str, default: Optional[str] = None) -> DetectionResult:
    """Which dialect wrote this netlist.

    Every dialect scores it and the highest wins. A tie or an all-zero result is
    not a guess: it falls back to `default` and reports that it did.
    """
    scores = {s.name: s.dialect.detect(netlist) for s in REGISTRY.values()}
    best = max(scores.values(), default=0)
    winners = [n for n, v in scores.items() if v == best and v > 0]
    if len(winners) == 1:
        return DetectionResult(winners[0], True, scores)
    return DetectionResult(default, False, scores)
