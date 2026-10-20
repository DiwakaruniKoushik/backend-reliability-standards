"""
Run a deck through ngspice headlessly and measure it.

WHY A THIRD ENGINE
    ngspice is open source and runs without a desktop, so unlike LTspice and
    Altium it can run on the Linux container this service deploys to, or on a
    paired machine with nothing licensed installed. It has no netlist dialect
    of its own here: it executes Altium decks and LTspice-style decks (see
    registry.py's `accepts`).

THE DECK GOES THROUGH THE ALTIUM-TO-NGSPICE CONVERTER
    Every deck, whatever its dialect, is passed through altium2ngspice's
    `translate()` (vendored next to this module). For an Altium deck that is
    the whole point: Altium writes PSpice-flavoured SPICE that ngspice
    misreads or rejects (designator references such as `KK1 L1 L2` or an F
    source controlled by `V1` for the card `VV1`, `.PROBE`, `LIMIT()`/`IF()`,
    `VALUE {}` and `TABLE` sources, unit symbols like `1µF`). For a plain or
    LTspice-style deck the converter's rules are no-ops, so one path serves
    both. The converter was validated against Altium's own results (its
    validation report), so this engine does not re-implement any of it.

THE ENGINE WRITES ITS OWN CONTROL BLOCK
    The converter's command-line control block writes every probed signal of
    every analysis to CSV. A campaign needs only the measured signals of the
    transient, so this module writes:

        .control
        set filetype=binary
        save <only the vectors the signals are computed from>
        tran <the deck's own .tran arguments>
        let a2n_0 = <signal 0 as an ngspice expression>
        ...
        write run.raw a2n_0 a2n_1 ...
        .endc

    `save` keeps ngspice's memory to the measured vectors; `let` evaluates a
    differential voltage or a device current inside ngspice, so no expression
    is re-implemented here; `write` produces a small binary `.raw` that
    spicelib reads, exactly as for LTspice.

THE DECK OWNS ITS .TRAN, WITH ONE TRANSLATION
    As in ltspice.py, the user's directive is used as written. LTspice accepts
    `.tran 0 1m 0 10u` (a zero print step) and ngspice refuses it ("TSTEP is
    invalid"), so a zero step becomes the maximum step when there is one, else
    Tstop/1000 (close to LTspice's own default ceiling of Tstop/1024). LTspice-
    only modifiers ngspice does not know (`startup`, `steady`, `nodiscard`) are
    dropped and reported as a warning; `uic` is kept.

RUNAWAY GUARD: MEMORY, NOT FILE SIZE
    ngspice keeps every vector in memory until `write`, so a fault that sends
    the timestep into a spiral grows the PROCESS, not a file. The size budget
    the campaign passes (per_deck.py: the golden run's output size times a
    multiple, with a floor) is therefore applied to the growth of ngspice's
    resident memory over its own starting size. The time limit, the real
    "never finishes" detector, is per_deck.py's and applies unchanged.

ONE RETRY WITH GEAR INTEGRATION, AND IT IS SAID
    A faulted circuit can make ngspice's default trapezoidal method ring until
    the timestep collapses ("timestep too small"). On the PMIC example three of
    44 fault decks did; Gear integration got two of them through. So a deck
    that fails that way is run once more with `.options method=gear`, within
    the same time limit, and a result that only Gear produced carries
    GEAR_WARNING. Trapezoidal stays the first choice because it is what the
    converter was validated with against Altium; Gear is never used silently.

FAILURES ARE PER DECK AND EXPLICIT
    No `.raw`, an ngspice error in the log, or a signal missing from the
    `.raw` is a failed deck with the reason, never an "ok" with nothing
    measured: downstream, measured-nothing would read as fault-not-detected.

THE GOLDEN DECK'S OPERATING POINT (feature 10, F18)
    ngspice runs Altium and LTspice decks, so it cannot use either dialect's
    probe spellings (`R1[p]` is an Altium `.PLOT` expression). The names come
    from this engine instead (`op_point_names`, handed to `build_probes`):

        R, C        @card[i]          D      @card[id]
        L           card#branch       Q      @card[ic], @card[ib]
        M, J        @card[id]         X      a 0 V sense source per pin

    Card names survive the converter unchanged, so the Altium card `RR1` is
    the ngspice instance `rr1`. Power is v*i for every kind (one rule, shared
    with LTspice; ngspice's own @dev[p] agrees to 4 digits).

    A subcircuit pin has no current vector in ngspice, so on the golden deck
    only each IC pin is rewired through a 0 V source (`insert_sense_sources`):
    electrically identical, and its branch current is the pin current. That
    gives IC power, which Altium cannot measure at all.

    The probes are `save`d, copied to `fmeda_op_N` with `let` and written with
    the signals. A vector ngspice refuses is an error in its log and would
    fail the golden deck, so a golden deck that fails WITH probes is run once
    more without them: the operating point is a side measurement and must
    never cost the deck every fault is compared against.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional

import numpy as np
from spicelib import RawRead

from app.engine.injection.netlist import nodes_of, parse_cards
from app.models.fault_simulation import MeasurementSignal
from app.models.operating_point import OpProbe
from app.services.simulators import op_point as op_mod
from app.services.simulators.base import (
    MAX_RAW_BYTES,
    EngineCapabilities,
    MissingAnalysis,
    SimResult,
    SimulatorUnavailable,
    UnmeasurableSignal,
)
from app.services.simulators.ltspice import decimate, measure_signal
from app.services.simulators.ngspice import altium2ngspice as a2n
from app.services.simulators.per_deck import PerDeckEngine

try:                                    # optional: without it only the time limit applies
    import psutil
except ImportError:                     # pragma: no cover - psutil is in requirements
    psutil = None

_CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
POLL_SECONDS = 0.25

#: Same measurement params the other engines report.
PARAMS = ["dc", "pp", "rms"]

#: Lines in ngspice's log that mean the run did not do what was asked. ngspice
#: exits 0 even when a command inside the control block fails, so the log is
#: read as well as the exit code. Anchored to the shapes ngspice prints, so a
#: deck titled "Error amplifier" (echoed as "Circuit: Error amplifier") or a
#: node name containing "error" is not mistaken for a failure. The last line of
#: defence is not this pattern but the completeness check in _attempt: the
#: results must reach the deck's own stop time.
_ERROR = re.compile(r"(?i)^(?:error\b|doanalyses:|run simulation\(s\) aborted|"
                    r"simulation interrupted|.*\bfatal error\b)")
_WARNING = re.compile(r"(?i)^warning\b")
#: Lines the log echoes from the deck itself; never scanned for errors.
_ECHO = re.compile(r"(?i)^circuit:")

#: ngspice keeps every vector in memory, so its resident size per stored
#: point is several times the bytes the same point takes in the `.raw` (time,
#: the saved node vectors, the `let` copies, and allocation headroom). The
#: size budget per_deck.py passes is calibrated in `.raw` bytes; it is scaled
#: by this before it is compared with memory growth, so a healthy fault that
#: merely takes a few more steps than the golden run is not called a runaway.
MEMORY_PER_RAW_BYTE = 8

#: Prefix of the vectors this module writes; chosen so it cannot plausibly be a
#: node or vector of the user's deck (see build_deck, which also refuses one).
_SIG = "fmeda_sig_"
#: The golden deck's operating-point vectors, and the IC pin sense sources
#: and nodes (see the module docstring). Reserved like _SIG.
_OP = "fmeda_op_"
_SENSE = "fmeda_sense_"
_RESERVED = (_SIG, _OP, _SENSE)

#: Failures that can come from the operating-point probes themselves: the
#: deck did not translate, or ngspice refused something in it. A timeout, a
#: runaway or a short trace is the circuit's doing and is not retried.
_PROBE_REFUSAL = re.compile(r"^(?:could not translate this deck|ngspice could not simulate)")

#: `.include` / `.lib` targets that leave the deck's own folder. On a server,
#: ngspice would read any file the service can read and echo unparsable lines
#: back into the run's error text, so such includes are refused unless
#: NGSPICE_ALLOW_INCLUDES is set. The paired runner sets it: there the files
#: are the engineer's own model libraries on their own machine.
_INCLUDE = re.compile(r"(?im)^\s*\.(?:include|inc|lib)\s+[\"']?([^\"'\s]+)")

#: ngspice's transient stopped because its step shrank to nothing. The
#: default trapezoidal method is the one the converter was validated with
#: against Altium; Gear integration damps the ringing that often causes this
#: in a stiff faulted circuit, so a deck that fails this way is run once more
#: with it (see run_deck).
_TIMESTEP = re.compile(r"(?i)timestep too small")
GEAR_WARNING = (
    "ngspice's default (trapezoidal) integration stopped on this deck with "
    "'timestep too small', so it was simulated with Gear integration instead. "
    "Gear damps fast ringing: on a healthy circuit the two agree closely "
    "(on the PMIC example within 0.002% for most measures, 1.6% at worst), "
    "but compare small differences with that in mind.")

#: LTspice `.tran` modifiers ngspice has no equivalent for.
_LTSPICE_ONLY_TRAN = {"startup", "steady", "nodiscard"}

_CANDIDATES = (
    Path(r"C:\Spice64\bin\ngspice_con.exe"),
    Path(r"C:\Program Files\Spice64\bin\ngspice_con.exe"),
    Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Spice64" / "bin" / "ngspice_con.exe",
    Path("/usr/bin/ngspice"),
    Path("/usr/local/bin/ngspice"),
    Path("/opt/homebrew/bin/ngspice"),
)


def find_ngspice() -> Optional[str]:
    """Locate ngspice's console program.

    Order: an explicit path (NGSPICE_PATH, or NGSPICE as the converter's own
    command line uses), a copy bundled next to a frozen runner
    (`<runner>/ngspice/bin`), PATH, then common install folders. On Windows
    the console build `ngspice_con.exe` is preferred: `ngspice.exe` is the GUI
    build and opens a window even in batch mode.
    """
    for var in ("NGSPICE_PATH", "NGSPICE"):
        override = os.getenv(var)
        if override and Path(override).is_file():
            return override
    if getattr(sys, "frozen", False):
        bundled = Path(sys.executable).parent / "ngspice" / "bin"
        for exe in ("ngspice_con.exe", "ngspice"):
            if (bundled / exe).is_file():
                return str(bundled / exe)
    for name in ("ngspice_con", "ngspice"):
        found = shutil.which(name)
        if found:
            return found
    for c in _CANDIDATES:
        if str(c) and c.is_file():
            return str(c)
    return None


def ngspice_version(exe: str) -> Optional[str]:
    """`ngspice -v` prints e.g. "** ngspice-47 : Circuit level ..."; returns "47"."""
    try:
        out = subprocess.run([exe, "-v"], capture_output=True, text=True, timeout=15,
                             errors="replace", creationflags=_CREATE_NO_WINDOW)
    except Exception:                                            # noqa: BLE001
        return None
    m = re.search(r"ngspice-(\S+)", out.stdout + out.stderr)
    return m.group(1) if m else None


def tran_command(args: str) -> tuple[str, list[str]]:
    """The deck's `.tran` arguments as an ngspice `tran` command, plus warnings.

    See the module docstring: a zero print step is replaced (ngspice refuses
    it) and LTspice-only modifiers are dropped. Everything else is kept as
    written, in order.
    """
    warnings: list[str] = []
    toks = args.split()
    if any(c in args for c in "{}()'="):
        raise ValueError(
            f"the deck's '.tran {args}' uses parameters or expressions; the "
            "ngspice engine needs plain numbers there (for example "
            "'.tran 0 200u 0 1n')")
    numbers = [t for t in toks if a2n.spice_value(t) is not None]
    words = [t for t in toks if a2n.spice_value(t) is None]
    dropped = [w for w in words if w.lower() in _LTSPICE_ONLY_TRAN]
    if dropped:
        warnings.append(f"ngspice has no '.tran {' '.join(dropped)}'; it was ignored")
    words = [w for w in words if w.lower() not in _LTSPICE_ONLY_TRAN]
    if len(numbers) == 1:                       # LTspice short form: .tran <Tstop>
        numbers = ["0"] + numbers
    if len(numbers) >= 4 and a2n.spice_value(numbers[3]) == 0:
        numbers = numbers[:3]                   # a zero maximum step means "none"
    if len(numbers) >= 2 and a2n.spice_value(numbers[0]) == 0:
        stop = a2n.spice_value(numbers[1])
        step = numbers[3] if len(numbers) >= 4 else repr(stop / 1000)
        numbers = [step] + numbers[1:]
    if len(numbers) < 2 or not a2n.spice_value(numbers[1]) or a2n.spice_value(numbers[1]) < 0:
        raise ValueError(f"the deck's '.tran {args}' has no usable stop time")
    return "tran " + " ".join(numbers + words), warnings


def tran_stop(tran: str) -> float:
    """Tstop of a `tran` command as tran_command writes it."""
    return float(a2n.spice_value(tran.split()[2]))


def check_includes(netlist: str) -> None:
    """Refuse includes that leave the deck's folder, unless allowed (_INCLUDE)."""
    if os.getenv("NGSPICE_ALLOW_INCLUDES", "").strip().lower() in ("1", "true", "yes"):
        return
    for target in _INCLUDE.findall(netlist):
        t = target.replace("\\", "/")
        if t.startswith("/") or re.match(r"[A-Za-z]:", t) or ".." in t.split("/"):
            raise ValueError(
                f"the deck includes '{target}', a file outside its own folder. "
                "That is refused where ngspice runs on the server; run this "
                "campaign on a paired runner, or set NGSPICE_ALLOW_INCLUDES=1 "
                "on a machine whose files may be read")


def _save_vectors(expr: str) -> list[str]:
    """The vectors an ngspice expression reads: v(x), x#branch, @dev[param], i(vx)."""
    found = re.findall(r"(?i)\bv\([^()]+\)|@[\w.#:]+\[\w+\]|[\w.:]+#branch|\bi\([^()]+\)", expr)
    out = []
    for f in found:
        m = re.fullmatch(r"(?i)i\(([^()]+)\)", f)
        out.append(f"{m.group(1)}#branch" if m else f)
    return out


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_]", "_", name).lower()


def sense_source(card: str, pin: int) -> tuple[str, str]:
    """(source name, inner node) of the 0 V sense source on pin `pin` of the
    subcircuit instance `card`. The source runs from the outside net to the
    inner node, so its branch current is the current INTO the pin."""
    return f"v{_SENSE}{_safe(card)}_{pin}", f"{_SENSE}{_safe(card)}_{pin}"


def op_point_names(kind: str, card: str, pin_labels: list[str],
                   pin_names_known: bool) -> dict:
    """ngspice's vector names for one probe (see the module docstring); the
    same contract as `Dialect.op_point_names`. Every current is also a request:
    it has to be `save`d before the transient runs."""
    del pin_names_known                  # sense sources need no pin names
    low = card.lower()
    if kind == "two":
        vec = a2n.current_vector(card)
        cur = {"a": vec} if vec else {}
    elif kind == "bjt":
        cur = {"c": f"@{low}[ic]", "b": f"@{low}[ib]"}
    elif kind == "fet":
        cur = {"d": f"@{low}[id]"}
    else:                                # ic
        cur = {lab: f"{sense_source(card, k)[0]}#branch" for k, lab in enumerate(pin_labels)}
    return {"requests": list(cur.values()), "currents": cur, "power": None}


def _sensed(probe: OpProbe) -> bool:
    return (probe.kind == "ic" and bool(probe.currents)
            and all(v.lower().startswith(f"v{_SENSE}") for v in probe.currents.values()))


def insert_sense_sources(netlist: str, probes: list[OpProbe]) -> str:
    """The deck with every probed IC pin rewired through a 0 V source.

    Only top-level instance lines are rewritten (a `.subckt` body is left
    alone), with any `+` continuation folded into the one rewritten line. A
    probe whose card is not found, or whose pins no longer match, is left
    unsensed: `reduce_op_point` then notes the missing currents.
    """
    wanted = {p.card.lower(): p for p in probes if _sensed(p)}
    if not wanted:
        return netlist
    cards = {c.designator.lower(): c for c in parse_cards(netlist)}
    rewired: dict[str, str] = {}
    sources: list[str] = []
    for key, p in wanted.items():
        card = cards.get(key)
        if card is None or nodes_of(card) != list(p.nodes.values()):
            continue
        toks = card.tokens[:]
        for k, net in enumerate(nodes_of(card)):
            src, inner = sense_source(p.card, k)
            toks[1 + k] = inner
            sources.append(f"{src} {net} {inner} 0")
        rewired[key] = " ".join(toks)

    out: list[str] = []
    depth, skipping, placed = 0, False, False
    for index, line in enumerate(netlist.replace("\r\n", "\n").split("\n")):
        s = line.strip()
        low = s.lower()
        if skipping and s.startswith("+"):
            continue                         # folded into the rewritten line
        skipping = False
        if index > 0 and low.startswith(".subckt"):
            depth += 1
        elif low.startswith(".ends"):
            depth = max(0, depth - 1)
        elif index > 0 and depth == 0 and s and low.split()[0] in rewired:
            out.append(rewired[low.split()[0]])
            skipping = True
            continue
        if depth == 0 and low == ".end" and not placed:
            out += sources
            placed = True
        out.append(line)
    if not placed:
        out += sources
    return "\n".join(out)


def op_vectors(probes: list[OpProbe]) -> list[str]:
    """Every vector the reduction reads, in the order they are written as
    `fmeda_op_0`, `fmeda_op_1`, ...: node voltages, then device currents."""
    return op_mod.parse_vectors(probes)


def _altium_expr(signal: MeasurementSignal) -> str:
    """A signal as the probe expression the converter translates."""
    if signal.kind == "vdiff":
        return f"V({signal.a},{signal.b})"
    if signal.kind == "i":
        return f"I({signal.device or signal.a})"
    return f"V({signal.a})"


def build_deck(netlist: str, signals: list[MeasurementSignal], workdir: Path,
               raw_name: str = "run.raw",
               options: Optional[list[str]] = None,
               op_point: Optional[list[OpProbe]] = None) -> tuple[str, list[str]]:
    """The netlist ngspice runs, plus the warnings the translation produced.

    `op_point` (golden deck only): the probes whose vectors are written as
    `fmeda_op_N` in `op_vectors` order, with IC pins sensed.

    Raises MissingAnalysis without a `.tran`, UnmeasurableSignal for a current
    of a device with no single branch current, and ValueError for a deck the
    converter cannot read (e.g. a non-ASCII character in a value).
    """
    check_includes(netlist)                     # before translate(): it reads includes too
    used = next((r for r in _RESERVED if r in netlist.lower()), None)
    if used:
        raise ValueError(f"the deck uses the name '{used}...', which the ngspice "
                         "engine reserves for its own result vectors")
    if op_point:
        netlist = insert_sense_sources(netlist, op_point)
    tr = a2n.translate(netlist, srcdir=str(workdir), outdir=str(workdir))
    trans = [a for a in tr.analyses if a.kind == "tran"]
    if not trans:
        raise MissingAnalysis(
            "this netlist has no .tran directive, so there is no analysis to "
            "run. Add one to the deck before uploading it, for example "
            "'.tran 0 200u 0 1n' (the fourth field is the maximum timestep).")
    tran, warnings = tran_command(trans[-1].args)
    warnings += [msg for _, msg in tr.report.warnings]

    exprs: list[str] = []
    for s in signals:
        if s.kind == "i":
            device = tr.resolve(s.device or s.a)
            if a2n.current_vector(device) is None:
                raise UnmeasurableSignal(
                    f"ngspice has no single branch current for {s.device or s.a!r}: "
                    "a transistor or subcircuit reports per-terminal currents. "
                    "Measure a series sense source or a two-terminal part instead.")
        exprs.append(tr.expr(_altium_expr(s)))

    # Probe vectors: a node voltage goes through the converter like a signal;
    # a device vector is already ngspice's own spelling (op_point_names).
    op_exprs = [tr.expr(v) if re.fullmatch(r"(?i)v\([^()]+\)", v) else v
                for v in (op_vectors(op_point) if op_point else [])]

    saves: list[str] = []
    for e in exprs + op_exprs:
        for v in _save_vectors(e) or [e]:
            if v.lower() not in {x.lower() for x in saves}:
                saves.append(v)
    names = [f"{_SIG}{k}" for k in range(len(exprs))]
    op_names = [f"{_OP}{k}" for k in range(len(op_exprs))]
    control = [f".options {' '.join(options)}"] if options else []
    control += [".control", "set filetype=binary"]
    if saves:
        control.append("save " + " ".join(saves))
    control.append(tran)
    control += [f"let {n} = {e}" for n, e in zip(names + op_names, exprs + op_exprs)]
    control.append(f"write {raw_name} " + " ".join(names + op_names))
    control.append(".endc")
    deck = tr.circuit() + "\n" + "\n".join(control) + "\n.end\n"
    return deck, warnings


def read_raw(path: Path, count: int) -> tuple[np.ndarray, dict[int, np.ndarray]]:
    """time and signal k -> values from the `.raw` build_deck asked for.

    ngspice decorates a written vector's name with its type (`v(fmeda_sig_0)`,
    `i(fmeda_sig_2)`, or bare for a computed one), so the index is matched,
    not the whole name.
    """
    return _read_indexed(path, _SIG, count)


def read_op(path: Path, names: list[str]) -> dict[str, np.ndarray]:
    """The operating-point vectors build_deck wrote, keyed by the lower-case
    name `reduce_op_point` looks them up by (`op_vectors` order)."""
    _, found = _read_indexed(path, _OP, len(names))
    return {names[k].lower(): y for k, y in found.items()}


def _read_indexed(path: Path, prefix: str, count: int) -> tuple[np.ndarray, dict[int, np.ndarray]]:
    raw = RawRead(str(path), verbose=False)
    if "complex" in str(raw.get_raw_properties().get("Flags", "")).lower():
        raise ValueError("complex (AC) .raw is not supported; transient only")
    time_axis = np.asarray(raw.get_time_axis(), dtype=np.float64)
    out: dict[int, np.ndarray] = {}
    for name in raw.get_trace_names():
        m = re.fullmatch(rf"(?i)(?:[vi]\()?{prefix}(\d+)\)?", name)
        if m and int(m.group(1)) < count:
            out[int(m.group(1))] = np.asarray(raw.get_wave(name), dtype=np.float64)
    return time_axis, out


def _rss(proc) -> Optional[int]:
    if psutil is None:
        return None
    try:
        return psutil.Process(proc.pid).memory_info().rss
    except Exception:                                            # noqa: BLE001
        return None


def _memory_message(limit: int, is_golden: bool) -> str:
    n = limit // (1024 * 1024)
    if is_golden:
        return (f"the fault-free circuit held more than {n} MB of results before "
                "it finished (too large or non-converging)")
    return (f"ngspice held more than {n} MB of results: the fault drove the "
            "circuit into a non-converging runaway")


class NgspiceEngine(PerDeckEngine):
    """Runs decks through a local ngspice, one subprocess each."""

    name = "ngspice"
    PARAMS = PARAMS
    capabilities = EngineCapabilities(
        signal_kinds=frozenset({"v", "vdiff", "i"}),
        analyses=frozenset({"tran"}),
        exclusive=False,
        headless=True,
        op_point=True,
    )
    #: Probe names for `build_probes`: this engine reads no dialect's own.
    op_point_names = staticmethod(op_point_names)

    def __init__(self, exe: Optional[str] = None):
        self.exe = exe or find_ngspice()

    @property
    def available(self) -> bool:
        return bool(self.exe)

    def discover(self) -> Optional[str]:
        return find_ngspice()

    def version(self, exe: str) -> Optional[str]:
        return ngspice_version(exe)

    def run_deck(self, netlist: str, *, tsettle: float, signals, workdir: Path,
                 timeout: float = 600.0, capture_waves: bool = True,
                 raw_budget: int = MAX_RAW_BYTES, is_golden: bool = False,
                 op_point: Optional[list[OpProbe]] = None,
                 op_point_save_all: bool = False) -> SimResult:
        """Run one deck. `op_point` (golden deck only) measures each part's
        operating point into `SimResult.op_point`; `op_point_save_all` is
        LTspice's save-all flag and means nothing here."""
        del op_point_save_all
        if not self.exe:
            raise SimulatorUnavailable(
                "ngspice was not found. Set NGSPICE_PATH to ngspice_con.exe (or "
                "ngspice on Linux), or run this campaign on a machine that has it.")
        # Absolute: ngspice runs with cwd=workdir and is handed the log path,
        # so a relative path would point at workdir/workdir/run.log.
        workdir = Path(workdir).resolve()
        started = time.monotonic()
        deadline = started + timeout
        run = dict(signals=signals, tsettle=tsettle, deadline=deadline, timeout=timeout,
                   raw_budget=raw_budget, is_golden=is_golden, capture_waves=capture_waves)
        res = self._run(netlist, workdir, op_point=op_point, **run)
        if (op_point and res.status == "failed" and _PROBE_REFUSAL.match(res.error)
                and time.monotonic() < deadline):
            # The probes may be what ngspice refused (module docstring): the
            # deck without them decides whether the deck itself is at fault.
            plain = self._run(netlist, workdir / "no_op", op_point=None, **run)
            if plain.status == "ok":
                plain.op_point = {}
                plain.warnings.insert(0, "operating point not measured: ngspice could "
                                         f"not run the deck with its probes ({res.error})")
                res = plain
            res.seconds = time.monotonic() - started
        return res

    def _run(self, netlist, workdir: Path, *, signals, tsettle: float, deadline: float,
             timeout: float, raw_budget: int, is_golden: bool, capture_waves: bool,
             op_point: Optional[list[OpProbe]]) -> SimResult:
        """The deck with ngspice's default method, then once with Gear if the
        timestep collapsed (module docstring)."""
        started = time.monotonic()
        res = self._attempt(netlist, signals, workdir, tsettle, deadline, timeout,
                            raw_budget, is_golden, capture_waves, options=None,
                            op_point=op_point)
        if (res.status == "failed" and _TIMESTEP.search(res.error)
                and time.monotonic() < deadline):
            first = res
            res = self._attempt(netlist, signals, workdir / "gear", tsettle, deadline,
                                timeout, raw_budget, is_golden, capture_waves,
                                options=["method=gear"], op_point=op_point)
            if res.status == "ok":
                res.warnings.insert(0, GEAR_WARNING)
            else:
                res = first                     # report the default method's failure
            res.seconds = time.monotonic() - started
        return res

    def _attempt(self, netlist, signals, workdir: Path, tsettle: float, deadline: float,
                 timeout: float, raw_budget: int, is_golden: bool, capture_waves: bool,
                 options: Optional[list[str]],
                 op_point: Optional[list[OpProbe]] = None) -> SimResult:
        """One ngspice run of the deck; see run_deck for the retries around it."""
        workdir.mkdir(parents=True, exist_ok=True)
        deck = workdir / "run.cir"
        raw, log = workdir / "run.raw", workdir / "run.log"
        for stale in (raw, log):
            stale.unlink(missing_ok=True)
        try:
            deck_text, warns = build_deck(netlist, list(signals), workdir, options=options,
                                          op_point=op_point)
            deck.write_text(deck_text, encoding="ascii", newline="\n")
            tstop = tran_stop(next(l for l in deck_text.splitlines()
                                   if l.startswith("tran ")))
        except MissingAnalysis:
            raise                            # a deck problem PerDeckEngine reports itself
        except Exception as exc:                                 # noqa: BLE001
            # Anything else about one deck is that deck's failure, never the
            # campaign's: one odd fault deck must not discard the rest.
            return SimResult("failed", error=f"could not translate this deck for "
                                             f"ngspice: {exc}")

        started = time.monotonic()
        # stdin closed and stderr to a file: a pipe nobody reads until exit can
        # fill and block the simulator, which would read as a timeout.
        with open(workdir / "run.err", "wb") as err:
            proc = subprocess.Popen(
                [self.exe, "-b", "-o", str(log), deck.name], cwd=str(workdir),
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=err,
                creationflags=_CREATE_NO_WINDOW)
        base_rss: Optional[int] = None
        while proc.poll() is None:
            now = time.monotonic()
            rss = _rss(proc)
            if rss is not None:
                base_rss = rss if base_rss is None else min(base_rss, rss)
                if rss - base_rss > raw_budget * MEMORY_PER_RAW_BYTE:
                    _kill(proc)
                    return SimResult("failed", error=_memory_message(raw_budget, is_golden),
                                     warnings=warns, seconds=now - started)
            if now > deadline:
                _kill(proc)
                return SimResult("failed", error=f"exceeded the {timeout:.0f}s limit for this run",
                                 warnings=warns, seconds=now - started)
            try:
                proc.wait(timeout=POLL_SECONDS)
            except subprocess.TimeoutExpired:
                pass

        elapsed = time.monotonic() - started
        stderr = (workdir / "run.err").read_text(encoding="utf-8", errors="replace")
        log_text = log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""
        lines = [l.strip() for l in (log_text + "\n" + stderr).splitlines()
                 if l.strip() and not _ECHO.match(l.strip())]
        errors = _dedupe([l for l in lines if _ERROR.search(l)])
        warns = _dedupe(warns + [l for l in lines if _WARNING.search(l)])[:20]

        raw_size = raw.stat().st_size if raw.exists() else 0
        if errors or not raw.exists() or proc.returncode != 0:
            reason = ("; ".join(_explain(lines, errors)[:3]) or
                      (f"ngspice exited with code {proc.returncode}" if proc.returncode
                       else "no results were written"))
            return SimResult("failed", warnings=warns, seconds=elapsed, raw_bytes=raw_size,
                             error=f"ngspice could not simulate this deck: {reason}")
        try:
            x, data = read_raw(raw, len(signals))
        except Exception as exc:                                 # noqa: BLE001
            return SimResult("failed", warnings=warns, seconds=elapsed, raw_bytes=raw_size,
                             error=f"could not read ngspice's results: {type(exc).__name__}: {exc}")
        if len(x) == 0:
            return SimResult("failed", warnings=warns, seconds=elapsed, raw_bytes=raw_size,
                             error="ngspice wrote no time points")
        # Completeness, independent of any log wording: an analysis ngspice
        # aborted still lets the control block go on and write what it had, so
        # a short trace must never be measured as if it were the whole run.
        if x[-1] < tstop * (1 - 1e-6):
            return SimResult("failed", warnings=warns, seconds=elapsed, raw_bytes=raw_size,
                             error=(f"ngspice stopped at t = {x[-1]:.4g} s, before the "
                                    f"deck's stop time of {tstop:.4g} s"))

        measures: dict[str, float] = {}
        waves: dict[str, tuple[list[float], list[float]]] = {}
        missing: list[str] = []
        for k, s in enumerate(signals):
            y = data.get(k)
            if y is None or len(y) != len(x):
                missing.append(s.key())
                continue
            got = measure_signal(x, y, PARAMS, tsettle)
            if not all(np.isfinite(got.get(p, np.nan)) for p in PARAMS):
                missing.append(s.key())     # NaN/inf: not a measurement
                continue
            measures.update({f"{s.key()}.{p}": float(got[p]) for p in PARAMS})
            if capture_waves:
                waves[s.key()] = decimate(x, y)
        if missing:
            return SimResult("failed", warnings=warns, seconds=elapsed, raw_bytes=raw_size,
                             error=("ngspice's results have no finite data for "
                                    f"{', '.join(missing)}"))
        op = None
        if op_point:
            # A side measurement on deck 0, as in ltspice.py: a bug in reducing
            # it costs only the operating point, never the golden deck.
            try:
                vectors = {k: y for k, y in read_op(raw, op_vectors(op_point)).items()
                           if len(y) == len(x)}
                op = op_mod.reduce_op_point(x, vectors, op_point, tsettle)
            except Exception as exc:                             # noqa: BLE001
                op = {}
                warns = [*warns, f"operating point not measured: {type(exc).__name__}: {exc}"]
        return SimResult("ok", measures=measures, warnings=warns, seconds=elapsed,
                         raw_bytes=raw_size, waves=waves, op_point=op)


def _dedupe(lines: list[str]) -> list[str]:
    seen: list[str] = []
    for l in lines:
        l = l[:300]
        if l not in seen:
            seen.append(l)
    return seen


def _explain(lines: list[str], errors: list[str]) -> list[str]:
    """Error lines with the line ngspice prints after "Error on line N", which
    names the offending netlist line and is the useful part."""
    out: list[str] = []
    for e in errors:
        out.append(e)
        if re.match(r"(?i)error on line", e) and e in lines:
            i = lines.index(e)
            out += lines[i + 1:i + 3]
    return _dedupe([l for l in out if not re.fullmatch(r"(?i)simulation interrupted.*", l)]
                   or out)


def _kill(proc) -> None:
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                           capture_output=True, creationflags=_CREATE_NO_WINDOW)
        else:
            proc.kill()
        proc.wait(timeout=10)
    except Exception:                                            # noqa: BLE001
        pass
