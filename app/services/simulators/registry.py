# app/services/simulators/registry.py
"""The one place that knows which simulators exist.

Registration is EXPLICIT -- no entry points, no import-time scanning. For a
safety tool the installed set should be readable in one file rather than
assembled by magic.

This module and the plugin modules are the only places allowed to name a
simulator; see tests/test_no_simulator_name_branching.py.

DIALECTS AND SIMULATORS ARE SEPARATE TABLES
    A dialect is the language a netlist is written in; a simulator is the
    program that executes it. They used to be one table, because each dialect
    had exactly one engine, so "which dialect wrote this file" also answered
    "which program runs it" and detection simply won over the user's choice.
    ngspice broke that: it has no netlist language of its own and executes both
    Altium and LTspice decks. So dialects are detected from the file
    (DIALECTS), each simulator declares which dialects it can execute
    (`accepts`), and `resolve_simulator` combines the two with the request.

    Dialect names equal their native simulator's name, so older code doing
    `get(detect_dialect(x).name).dialect` still lands on the right dialect.
    New code should use `get_dialect`, which does not route through a
    simulator at all.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional

from app.services.simulators.base import Dialect, Engine
from app.services.simulators.altium.engine import AltiumEngine
from app.services.simulators.dialects.altium_dialect import AltiumDialect
from app.services.simulators.dialects.ltspice_dialect import LTspiceDialect
from app.services.simulators.ltspice import LTspiceEngine
from app.services.simulators.ngspice.engine import NgspiceEngine


@dataclass(frozen=True)
class SimulatorSpec:
    #: Stable identifier, persisted on every run. Never rename once shipped.
    name: str
    #: Display only; safe to change.
    label: str
    #: The dialect this simulator writes natively, or None for an engine with
    #: no netlist language of its own (ngspice). None rather than a borrowed
    #: dialect: borrowing one would give that dialect two native simulators,
    #: and "what runs an Altium deck when nobody asked" would stop having a
    #: single answer.
    dialect: Optional[Dialect]
    engine: Callable[..., Engine]
    file_extensions: tuple[str, ...]
    #: Dialect names this engine can execute. Read by `resolve_simulator` to
    #: decide whether a requested simulator can run the netlist at all.
    accepts: tuple[str, ...]


@dataclass(frozen=True)
class DetectionResult:
    """`confident` separates "the file says so" from "nothing said, so I used
    the default" -- the caller needs to tell a user which happened.

    `name` is a DIALECT name (a key of DIALECTS), not a simulator name."""

    name: Optional[str]
    confident: bool
    considered: dict[str, int]


@dataclass(frozen=True)
class Resolution:
    """Which simulator runs a netlist, and which dialect it is read in.

    Both are carried because they are no longer the same thing: an Altium
    netlist run on ngspice is read with Altium's rules and executed by
    ngspice. `mismatch` is the sentence a user reads when their request could
    not be honoured; None when it was, or when nothing was requested.
    """

    simulator: str
    dialect: str
    confident: bool
    mismatch: Optional[str]


_LTSPICE_DIALECT = LTspiceDialect()
_ALTIUM_DIALECT = AltiumDialect()

#: Every netlist language this build can read, by name. Detection scores these.
DIALECTS: dict[str, Dialect] = {
    d.name: d for d in (_LTSPICE_DIALECT, _ALTIUM_DIALECT)
}

LTSPICE = SimulatorSpec(
    name="ltspice",
    label="LTspice",
    dialect=_LTSPICE_DIALECT,
    engine=LTspiceEngine,
    file_extensions=(".net", ".cir", ".sp", ".txt"),
    accepts=("ltspice",),
)

ALTIUM = SimulatorSpec(
    name="altium",
    label="Altium",
    dialect=_ALTIUM_DIALECT,
    engine=AltiumEngine,
    file_extensions=(".nsx",),
    accepts=("altium",),
)

NGSPICE = SimulatorSpec(
    name="ngspice",
    label="ngspice",
    dialect=None,
    engine=NgspiceEngine,
    file_extensions=(".nsx", ".net", ".cir", ".sp", ".txt"),
    accepts=("altium", "ltspice"),
)

REGISTRY: dict[str, SimulatorSpec] = {
    s.name: s for s in (LTSPICE, ALTIUM, NGSPICE)
}

#: The simulator assumed when nothing says otherwise. Lives here rather than
#: in a caller, so no module outside this one needs to name a simulator.
DEFAULT_SIMULATOR = "ltspice"
#: The dialect assumed for a netlist that carries no marker. Plain SPICE reads
#: the same in LTspice's dialect, which is why it is the fallback.
DEFAULT_DIALECT = "ltspice"


def _check_tables() -> None:
    """Fail at import, not at the first campaign, if the tables disagree.

    Every accepted dialect must exist, and every dialect must have exactly one
    native simulator. Otherwise `native_simulator` has no answer, or two, and
    a netlist nobody asked about would run on whichever happened to be listed
    first.
    """
    for spec in REGISTRY.values():
        unknown = [d for d in spec.accepts if d not in DIALECTS]
        if unknown:
            raise RuntimeError(f"{spec.name} accepts unknown dialect(s) {unknown}")
        if spec.dialect is not None and spec.dialect.name not in spec.accepts:
            raise RuntimeError(f"{spec.name} does not accept its own dialect")
    for name in DIALECTS:
        natives = [s.name for s in REGISTRY.values()
                   if s.dialect is not None and s.dialect.name == name]
        if len(natives) != 1:
            raise RuntimeError(
                f"dialect {name} needs exactly one native simulator, has {natives}")
    if DEFAULT_DIALECT not in DIALECTS or DEFAULT_SIMULATOR not in REGISTRY:
        raise RuntimeError("the defaults must name a registered dialect and simulator")


_check_tables()


def get(name: str) -> SimulatorSpec:
    return REGISTRY[name]


def get_dialect(name: str) -> Dialect:
    """The dialect registered under `name`. KeyError if there is none.

    Named `get_dialect` rather than `dialect` because nearly every caller
    already holds a local variable called `dialect`, which would shadow it.
    """
    return DIALECTS[name]


def all_specs() -> list[SimulatorSpec]:
    return list(REGISTRY.values())


def accepted_extensions() -> tuple[str, ...]:
    seen: list[str] = []
    for spec in REGISTRY.values():
        for ext in spec.file_extensions:
            if ext not in seen:
                seen.append(ext)
    return tuple(seen)


def native_simulator(dialect_name: str) -> str:
    """The simulator that writes `dialect_name` natively.

    What runs a netlist when nobody asked for anything, and what a request that
    cannot run the netlist falls back to. `_check_tables` guarantees exactly
    one; KeyError for a dialect that is not registered.
    """
    for spec in REGISTRY.values():
        if spec.dialect is not None and spec.dialect.name == dialect_name:
            return spec.name
    raise KeyError(dialect_name)


def detect_dialect(netlist: str, default: Optional[str] = None) -> DetectionResult:
    """Which dialect wrote this netlist.

    Every dialect scores it and the highest wins. A tie or an all-zero result is
    not a guess: it falls back to `default` and reports that it did.
    """
    scores = {name: d.detect(netlist) for name, d in DIALECTS.items()}
    best = max(scores.values(), default=0)
    winners = [n for n, v in scores.items() if v == best and v > 0]
    if len(winners) == 1:
        return DetectionResult(winners[0], True, scores)
    return DetectionResult(default, False, scores)


def _fallback_dialect(spec: Optional[SimulatorSpec]) -> str:
    """The dialect an unmarked netlist is read in, given what was requested.

    The requested simulator's own dialect when it has one: asking for Altium
    on a deck with no markers means "read it as Altium". An engine with no
    dialect of its own reads it in the global default, provided it can
    execute that, so the fallback never lands on a dialect it cannot run.
    """
    if spec is None:
        return DEFAULT_DIALECT
    if spec.dialect is not None:
        return spec.dialect.name
    if DEFAULT_DIALECT in spec.accepts:
        return DEFAULT_DIALECT
    return spec.accepts[0]


def resolve_simulator(netlist: str, requested: Optional[str] = None) -> Resolution:
    """Decide which simulator runs `netlist`, and which dialect it is read in.

    THE NETLIST IS EVIDENCE; THE REQUEST IS A PREFERENCE
        The dialect always comes from the file's own markers. The request picks
        the engine only among those that can execute that dialect: asking for
        ngspice on an Altium deck is honoured, asking for LTspice on one is
        not, because LTspice would read it with the wrong rules and report
        wrong designators. That refusal is not silent -- `mismatch` carries
        the sentence the user reads.

    The capability endpoint and the campaign start both call this, so what the
    badge shows and what actually runs cannot drift apart.

    KeyError for an unregistered `requested`; callers turn that into a 422.
    """
    spec = get(requested) if requested is not None else None
    detection = detect_dialect(netlist, default=_fallback_dialect(spec))
    # Never None: a fallback was always supplied.
    dialect_name = str(detection.name)

    if spec is None:
        return Resolution(native_simulator(dialect_name), dialect_name,
                          detection.confident, None)
    if dialect_name in spec.accepts:
        return Resolution(spec.name, dialect_name, detection.confident, None)

    native = get(native_simulator(dialect_name))
    mismatch = (
        f"This netlist looks like {native.label}, but the campaign asked for "
        f"{spec.label}. Running on {native.label} - the netlist's own markers "
        "take precedence over a remembered setting."
    )
    return Resolution(native.name, dialect_name, detection.confident, mismatch)


def compatibility(netlist: str) -> dict[str, bool]:
    """For every simulator: would choosing it actually run this netlist on it?

    Answered by asking `resolve_simulator` rather than by comparing `accepts`
    with the default detection. The two differ on an unmarked deck: asking for
    Altium there reads it as Altium, so Altium IS a working choice, although
    detection without a request calls the deck LTspice. A picker that disabled
    Altium would disagree with what a campaign started from it really does.
    """
    return {
        name: resolve_simulator(netlist, name).simulator == name
        for name in REGISTRY
    }
