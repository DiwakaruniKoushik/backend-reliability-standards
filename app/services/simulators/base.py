# app/services/simulators/base.py
"""What a simulator plugin is.

TWO AXES, NOT ONE
    A DIALECT is a netlist language -- how a deck is written, how outputs are
    requested, how a designator is spelled. An ENGINE is a program that executes
    a deck. They are 1:1 today and will not stay that way: ngspice reads broadly
    LTspice's dialect with a completely different engine, and unlike either
    current engine it runs headless on Linux. Fusing the two would make that a
    duplication instead of a plugin.

CAPABILITIES ARE DATA
    Everything that differs behaviourally is declared, so generic code acts on it
    without knowing which engine it holds. Altium refusing device currents is a
    set-membership test here, not an `if altium` somewhere in a service.

THE SHARED CONTRACT LIVES HERE, NOT IN ltspice.py
    `SimResult`, the exception classes and the size/rate budget constants below
    are what every engine returns and raises -- not LTspice's property. They
    used to live in ltspice.py, but a later module (per_deck.py) needs them and
    ltspice.py needs this module's protocols, which would make the import graph
    circular. This module imports nothing from ltspice.py or per_deck.py so the
    dependency order stays one-directional: base.py <- per_deck.py <- ltspice.py.
"""
from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional, Protocol, runtime_checkable

from app.models.fault_simulation import MeasurementSignal

#: Absolute cap on any `.raw`, healthy or faulted -- the backstop under the
#: golden-relative budget the caller passes. A BINARY transient of a real
#: circuit is far smaller than this; crossing it means the run is not
#: converging. (Deliberately generous: the file is binary now, so this is a
#: "clearly broken" threshold, not a "typical size" one.)
MAX_RAW_BYTES = 4000 * 1024 * 1024
#: Growth-rate backstop (heuristic). 50 MB/s of BINARY `.raw` is far more
#: computed points per second than a real transient emits; only a degenerate
#: timestep spiral sustains it. Measured as an AVERAGE over RUNAWAY_WINDOW
#: seconds, so a single fast poll cannot trip it and a large-but-healthy run
#: that writes steadily-but-slower (or simply finishes) is never false-killed.
RUNAWAY_MB_PER_S = 50
RUNAWAY_WINDOW = 3.0


class SimulatorUnavailable(RuntimeError):
    """LTspice is not installed where this code is running."""


class UnmeasurableSignal(ValueError):
    """A requested measurement LTspice cannot express."""


class MissingAnalysis(ValueError):
    """The deck carries no `.tran`, so there is nothing to run.

    Raised rather than defaulted. A guessed time window is not a neutral choice
    -- it is the single setting that decides whether a circuit's behaviour is
    resolved at all -- and a guess that silently produced a flat trace is
    exactly the failure this module now exists to prevent.
    """


@dataclass
class SimResult:
    status: str                                   # "ok" | "failed"
    measures: dict[str, float] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    error: str = ""
    seconds: float = 0.0
    #: Final size of the `.raw` this run produced, in bytes. Zero when nothing
    #: was written. The fault-free run's value calibrates the size budget for
    #: the faults (per_deck.py's PerDeckEngine), the same way `seconds`
    #: calibrates their time budget.
    raw_bytes: int = 0
    #: signal key -> (t, y), downsampled. Kept so a fault can be plotted against
    #: the golden run; the full .raw is megabytes and is discarded.
    waves: dict[str, tuple[list[float], list[float]]] = field(default_factory=dict)
    #: Feature 10 D6/D7: the golden deck's per-part operating point, ref ->
    #: OpResult (as a dict). None when no probes were passed; {} when probes
    #: were passed but nothing was measured. Always None on a fault deck.
    op_point: Optional[dict[str, dict]] = None


def file_version(exe: str | None) -> str | None:
    """Best-effort product version of an executable.

    Neither simulator has a --version flag that prints and exits, so this reads
    the Windows file version resource and falls back to the executable's own
    name. Reported at pairing and stamped on every run: two engineers on
    different builds can legitimately disagree, and that has to be visible
    rather than inferred after the fact.
    """
    if not exe or not Path(exe).exists():
        return None
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             f"(Get-Item '{exe}').VersionInfo.ProductVersion"],
            capture_output=True, text=True, timeout=15,
        )
        got = (out.stdout or "").strip()
        if got and re.search(r"\d", got):
            return got
    except Exception:                                            # noqa: BLE001
        pass
    return Path(exe).stem


@dataclass(frozen=True)
class EngineCapabilities:
    """What an engine can actually do, declared rather than discovered.

    `unsupported_reason` carries the sentence a user reads when a signal kind is
    refused, so the refusal explains itself instead of naming a code path.
    """

    signal_kinds: frozenset[str]
    analyses: frozenset[str]
    #: A GUI-driven engine is a machine-wide singleton: two campaigns at once
    #: would fight over the foreground window.
    exclusive: bool = False
    #: True if it can run without a desktop session -- i.e. in the container.
    headless: bool = False
    unsupported_reason: dict[str, str] = field(default_factory=dict)
    #: Feature 10 D7: this engine can measure the golden deck's operating
    #: point (D2-D5). False for an engine that has not implemented it yet.
    #: An engine that runs another tool's dialect also defines
    #: `op_point_names` (same contract as `Dialect.op_point_names`), which
    #: `build_probes` then uses instead of the dialect's spellings (F18).
    op_point: bool = False


@runtime_checkable
class Dialect(Protocol):
    name: str

    def detect(self, netlist: str) -> int:
        """Confidence that this netlist is written in this dialect. 0 = not."""

    def normalize(self, netlist: str) -> str:
        """Make the deck safe for downstream parsers without changing meaning."""

    def to_schematic(self, card_name: str) -> str:
        """Netlist card name -> the designator a user would recognise."""

    def to_card(self, schematic_name: str, netlist: str) -> str:
        """Designator as the USER knows it -> the name on the netlist card.

        The inverse of to_schematic. Injection matches cards; the BOM and the UI
        carry schematic names. Without this the two halves disagree and every
        fault reports that the BOM and the circuit have diverged.
        """

    def request_outputs(self, netlist: str, signals) -> str:
        """Return the deck with the measured signals requested."""

    def strip_analyses(self, netlist: str) -> tuple[str, list[str]]:
        """Remove directives that must not survive injection; report them."""

    def op_point_names(self, kind: str, card: str, pin_labels: list[str],
                        pin_names_known: bool) -> dict:
        """Feature 10: the output-request expressions and wave names a golden
        run needs for one part's operating point, in this dialect's own
        spelling. `kind` is one of "two"/"bjt"/"fet"/"ic"; `pin_labels` are
        the probe's node roles (or pin labels, for an "ic" probe). Returns
        `{"requests": [...], "currents": {role: wave}, "power": wave | None}`
        -- `requests` are written into the deck, `currents`/`power` are the
        wave names the simulator's own output uses those requests to
        produce, compared lower-case."""


@runtime_checkable
class Engine(Protocol):
    name: str
    capabilities: EngineCapabilities

    def discover(self) -> Optional[str]: ...
    def version(self, exe: str) -> Optional[str]: ...
    def close(self) -> None: ...

    def run_campaign(self, decks, *, tsettle: float,
                     signals: list[MeasurementSignal], workdir: Path,
                     progress: Optional[Callable[[int, int], None]] = None,
                     ) -> dict[int, SimResult]: ...


def check_signals(engine, signals) -> None:
    """Refuse a signal the engine cannot measure, BEFORE anything runs.

    WHERE IT IS CALLED -- DO NOT REMOVE EITHER
        `api/v1/fault_simulation.py` (start_simulation), so a request is refused
        with a 422 before anything is dispatched, and `fault_simulation_service`
        (run_campaign) so a campaign arriving by any other path refuses before
        decks are built.

        It was written before it was wired in, and for a while this docstring
        still said nothing called it. A user then asked Altium for a device
        current, waited for it to open and run a whole campaign, and got a
        message about a missing wave from deep inside the result reader. A
        declared-but-uncalled safety check is worse than none: it reads as
        protection in review. Hence the loud heading.
    """
    kinds = engine.capabilities.signal_kinds
    for s in signals:
        if s.kind in kinds:
            continue
        reason = engine.capabilities.unsupported_reason.get(
            s.kind, f"{engine.name} cannot measure a '{s.kind}' signal")
        raise UnmeasurableSignal(f"{s.key()}: {reason}")
