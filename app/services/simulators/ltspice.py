# app/services/simulators/ltspice.py
"""
Run a deck through LTspice headlessly and measure it.

LTspice ONLY. It is a native Windows/macOS binary, so it cannot run on the Linux
container this service is deployed to -- execution has to happen somewhere that
has it. This module is that execution, kept behind a narrow interface so the
same code serves a local run today and a dispatched one later.

FOUR THINGS HERE EXIST BECAUSE THEY WERE BUGS
    1. Device currents are `I(R1)`. The ngspice form `@R1[i]` is a SYNTAX ERROR
       to LTspice -- no .raw appears, the run reads as non-convergent, and a
       non-convergent run is classified as a DETECTED fault. A measurement
       mistake therefore inflated coverage.
    2. Differential voltages have no vector. LTspice ACCEPTS `.save V(a,b)` but
       stores V(a) and V(b) separately, so nothing is ever named `v(a,b)` and the
       requested signal silently vanished. Both nodes are saved and the
       difference computed after parsing.
    3. Multi-terminal parts have no single branch current: `.save I(Q1)` expands
       to Ib/Ic/Ie/Is(Q1) and no plain I(Q1) exists. Asking for one is refused
       rather than guessed at.
    4. Log warnings are carried back. LTspice will relax its tolerance to get
       through a stiff transient and report success; reading only "did a .raw
       appear" cannot tell that apart from a clean solve.

THE DECK OWNS ITS OWN .TRAN
    This module used to delete the user's `.tran` and write `.tran <tstep>
    <tstop>` from two numbers typed into the UI. That is a two-field directive,
    and LTspice's is four: `.tran <Tstep> <Tstop> [<Tstart> [<Tmaxstep>]]`
    [modifiers]. The field that bounds the integrator is the FOURTH one --
    Tmaxstep. The second is a plotting increment LTspice does not step to.

    So the regenerated line set no maximum timestep at all and LTspice fell back
    to its own default ceiling of Tstop/1024. Measured against LTspice 26.0.2 at
    the UI's old default tstop=1ms (ceiling 976ns): a 5.5MHz Clapp oscillator
    came back with pp=0.000V -- a flat DC line -- and a 2.25MHz Colpitts still
    oscillated but read 3.71V DC against a true 11.80V. The failure therefore
    scales with the circuit's speed relative to Tstop/1024, and it is silent:
    LTspice exits 0 and logs no warning, so nothing downstream could tell a
    flattened run from a healthy one.

    `uic` and `startup` were lost to the same rewrite and are preserved for the
    same reason, but they are not the mechanism and adding one is not the fix --
    appending `startup` to the regenerated line flattened BOTH oscillators. Nor
    do these circuits need one: with the ceiling restored they start unaided
    from the DC operating point, exactly as they do in the LTspice GUI.

    The user's directive is therefore passed through verbatim and the run
    carries no tstep/tstop of its own. Only `.save` and `.end` are managed here.
    `tsettle` stays a RUN setting rather than a deck one: it selects the window
    that gets MEASURED, and changing it must not change what was simulated.

RUNAWAY GUARDS
    A fault that breaks a circuit sends LTspice's adaptive timestep into a
    spiral: it churns indefinitely and balloons the .raw. Output is BINARY
    (LTspice's default `.raw`, ~5-10x smaller than `-ascii`) and read back with
    spicelib, so the cap can be generous without meaning "a few MB". Three
    size/rate guards bound the file, layered so a large-but-HEALTHY circuit is
    never mistaken for a runaway:
      * an absolute 400 MB cap on every run (MAX_RAW_BYTES);
      * a golden-relative budget the CALLER sets from the fault-free run's own
        size, so a fault whose `.raw` balloons past a few times the healthy
        circuit's is caught in seconds -- and a big healthy `.raw`, having no
        fault to blow it up, never trips it (see per_deck.py's PerDeckEngine);
      * a growth-RATE backstop (RUNAWAY_MB_PER_S sustained over RUNAWAY_WINDOW)
        for the rare spiral that would reach the cap only after a long time.
    These three are heuristics; the real "never finishes" detector is the
    golden-relative TIME limit in per_deck.py's PerDeckEngine, left untouched.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Iterable, Optional

import numpy as np
from spicelib import RawRead

from app.services.simulators.base import (      # re-exported: these names are
    MAX_RAW_BYTES,                              # imported from this module by
    RUNAWAY_MB_PER_S,                           # executors.py, the tests and
    RUNAWAY_WINDOW,                             # simulators/__init__.py
    EngineCapabilities,
    MissingAnalysis,
    SimResult,
    SimulatorUnavailable,
    UnmeasurableSignal,
    file_version,
)
from app.services.simulators.per_deck import PerDeckEngine

_CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

POLL_SECONDS = 0.25

#: Elements LTspice reports a single branch current for, as I(<designator>).
_SINGLE_CURRENT = set("RCLDVIEGHFB")


def can_measure_current(designator: str) -> bool:
    """Whether LTspice can report ONE branch current for this element.

    Multi-terminal parts cannot: `.save I(Q1)` expands to Ib/Ic/Ie/Is(Q1) and no
    plain I(Q1) exists. A current picker must not offer those, or the user
    chooses something that can only fail.
    """
    return bool(designator) and designator[0].upper() in _SINGLE_CURRENT

_LOG_WARNING = re.compile(r"^\s*(?:warning|error|fatal)\b.*$",
                          re.IGNORECASE | re.MULTILINE)
_TRAN = re.compile(r"^\s*\.tran\b.*$", re.IGNORECASE | re.MULTILINE)
_END = re.compile(r"^\s*\.end\s*$", re.IGNORECASE | re.MULTILINE)

_LTSPICE_CANDIDATES = (
    Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "ADI" / "LTspice" / "LTspice.exe",
    Path(r"C:\Program Files\ADI\LTspice\LTspice.exe"),
    Path(r"C:\Program Files\LTC\LTspiceXVII\XVIIx64.exe"),
    Path("/Applications/LTspice.app/Contents/MacOS/LTspice"),
)


def find_ltspice() -> Optional[str]:
    """Locate LTspice. Never bundled -- it is Analog Devices' binary."""
    override = os.getenv("LTSPICE_PATH") or os.getenv("FAULTLAB_LTSPICE")
    if override and Path(override).exists():
        return override
    for c in _LTSPICE_CANDIDATES:
        if str(c) and c.exists():
            return str(c)
    return shutil.which("LTspice") or shutil.which("ltspice")


def tran_directive(netlist: str) -> Optional[str]:
    """The deck's `.tran` line, or None.

    The LAST one wins if a deck somehow carries several: that is what a reader
    scanning top to bottom would take as the effective directive.
    """
    found = _TRAN.findall(netlist or "")
    return found[-1].strip() if found else None


#: Target buckets per stored waveform. Two points per bucket (the min and the
#: max sample in it), so ~4000 points per trace.
#:
#: Raised from 400 (~800 points) so the stored trace survives ZOOM, not just a
#: full-width view. At 400 buckets a whole run is legible but zooming into a
#: window has nothing finer to reveal; at 2000, a window a few percent of the
#: run wide still resolves individual cycles of a fast oscillator. The full
#: .raw is still discarded -- this is ~4000 floats per signal, a few tens of KB,
#: not the megabytes of the raw -- so the storage cost stays negligible while
#: the client-side zoom (FaultWaveChart) becomes worth having.
WAVE_BUCKETS = 2000


def decimate(x: np.ndarray, y: np.ndarray,
             buckets: int = WAVE_BUCKETS) -> tuple[list[float], list[float]]:
    """Downsample for plotting, preserving the envelope.

    Min/max decimation, not stride sampling: taking every Nth point drops
    narrow spikes entirely, and a spike is often the whole point of a faulted
    waveform. Keeping the min AND max sample of each bucket -- at their real
    timestamps, in time order -- makes the rendered line match the full trace
    even where it is changing far faster than the bucket width.
    """
    n = len(x)
    if n <= buckets * 2:
        return [float(v) for v in x], [float(v) for v in y]

    edges = np.linspace(0, n, buckets + 1, dtype=int)
    tx: list[float] = []
    ty: list[float] = []
    for a, b in zip(edges[:-1], edges[1:]):
        if b <= a:
            continue
        seg = y[a:b]
        lo = a + int(np.argmin(seg))
        hi = a + int(np.argmax(seg))
        for i in sorted((lo, hi)):
            tx.append(float(x[i]))
            ty.append(float(y[i]))
    return tx, ty


def log_warnings(log_text: str, limit: int = 20) -> list[str]:
    """Warning/error lines from an LTspice log, de-duplicated in order."""
    seen: list[str] = []
    for m in _LOG_WARNING.finditer(log_text or ""):
        line = m.group(0).strip()[:300]
        if line not in seen:
            seen.append(line)
        if len(seen) >= limit:
            break
    return seen


def save_vectors(signals: Iterable) -> tuple[list[str], dict[str, tuple[str, str]]]:
    """LTspice `.save` names, plus differential pairs to synthesise afterwards.

    Returns (names, derived) where `derived` maps a signal key to the two parsed
    vectors whose difference produces it.
    """
    save: list[str] = []
    derived: dict[str, tuple[str, str]] = {}
    for s in signals:
        if s.kind == "v":
            save.append(f"V({s.a})")
        elif s.kind == "vdiff":
            save.extend([f"V({s.a})", f"V({s.b})"])
            derived[s.key().lower()] = (f"v({s.a})".lower(), f"v({s.b})".lower())
        else:
            ref = s.device or s.a
            if ref[:1].upper() not in _SINGLE_CURRENT:
                raise UnmeasurableSignal(
                    f"LTspice has no single branch current for {ref!r}: a "
                    f"'{ref[:1].upper()}' element reports per-terminal currents "
                    f"(Ic({ref}), Ie({ref}), ...). Measure one of those, or a "
                    "series sense voltage source, instead of the device."
                )
            save.append(f"I({ref})")
    seen: set[str] = set()
    ordered = [v for v in save if not (v.lower() in seen or seen.add(v.lower()))]
    return ordered, derived


def prepare_deck(netlist: str, signals, extra: Iterable[str] = (),
                 save_all: bool = False) -> str:
    """Save the measured signals. The deck's own `.tran` is left alone.

    Device lines, models, subcircuits AND the analysis directive are left
    exactly as written -- only `.save` and `.end` are managed. See the module
    docstring for why the `.tran` is no longer rewritten.

    `extra` adds feature 10's operating-point vectors (probe_vectors) to the
    `.save` line, deduplicated against the detection signals. `save_all`
    (feature 10, D3): LTspice cannot `.save` a subcircuit pin current by name
    and writes Ix(card:pin) only when nothing restricts it, so a probe that
    needs pin currents drops the `.save` line entirely instead.
    """
    if tran_directive(netlist) is None:
        raise MissingAnalysis(
            "this netlist has no .tran directive, so there is no analysis to "
            "run. Add one to the deck before uploading it -- for example "
            "'.tran 0 200u 0 1n', where the fourth field is the maximum "
            "timestep. LTspice writes this line into the .net it exports when "
            "you set a simulation command on the schematic."
        )
    vectors, _ = save_vectors(signals)
    seen = {v.lower() for v in vectors}
    vectors += [v for v in extra if v.lower() not in seen]
    net = _END.sub("", netlist).rstrip("\n")
    save_line = "" if save_all else (".save " + " ".join(vectors) if vectors else "")
    return "\n".join(x for x in [net, save_line, ".end"] if x) + "\n"


def parse_raw(path: Path, wanted: Optional[list[str]] = None) -> dict[str, np.ndarray]:
    """Read an LTspice BINARY `.raw` into {vector_name: float64 array}.

    LTspice's default `.raw` (i.e. no `-ascii`) is binary and ~5-10x smaller.
    spicelib's `RawRead` is the reference reader for that format, used here
    rather than a hand-rolled binary parser so the byte layout -- fast vs normal
    access, the per-trace block sizes, and the sign encoding of the time axis --
    is handled by the library that tracks LTspice's format.

    The contract is byte-for-byte what the old ASCII parser returned, because
    everything downstream consumes this dict and not the file:
      * keys are the vector names exactly as LTspice writes them ("V(n001)",
        "I(R1)", "time");
      * values are `np.float64` arrays;
      * `wanted` filters case-insensitively and ALWAYS keeps "time";
      * an AC / complex `.raw` is refused -- this path is transient only.

    Call sequence: RawRead(...).get_raw_properties()["Flags"] to reject complex,
    get_trace_names() to enumerate, get_time_axis() for the axis (it applies the
    LTspice time-sign correction) and get_wave(name) for every other trace.
    """
    raw = RawRead(str(path), verbose=False)

    # Reject AC: a complex `.raw` carries "complex" in its Flags. get_time_axis
    # and the trapezoidal measures assume a real transient, so this must fail
    # loudly rather than silently coerce complex magnitudes to floats.
    flags = str(raw.get_raw_properties().get("Flags", "")).lower()
    if "complex" in flags:
        raise ValueError("complex (AC) .raw is not supported; transient only")

    keep: Optional[set[str]] = None
    if wanted is not None:
        keep = {v.lower() for v in wanted} | {"time"}

    out: dict[str, np.ndarray] = {}
    for name in raw.get_trace_names():
        low = name.lower()
        if keep is not None and low not in keep:
            continue
        # The time axis goes through get_time_axis so its LTspice sign encoding
        # is corrected to a plain monotonic vector, matching what the ASCII
        # export used to hand back; every other trace is read straight.
        arr = raw.get_time_axis() if low == "time" else raw.get_wave(name)
        out[name] = np.asarray(arr, dtype=np.float64)
    return out


def measure_signal(x: np.ndarray, y: np.ndarray, params: list[str],
                   tsettle: float = 0.0) -> dict[str, float]:
    """Transient measurements over samples with x >= tsettle.

    `dc` and `rms` are time-weighted (trapezoidal), not sample means: LTspice
    steps non-uniformly, so a plain mean would over-weight densely sampled
    regions -- exactly the fast transitions a fault tends to create.
    """
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    if len(x) == 0 or len(y) == 0 or len(x) != len(y):
        raise ValueError("measure_signal: empty or mismatched arrays")
    mask = x >= tsettle
    if mask.sum() < 2:
        mask = np.ones_like(x, dtype=bool)
    x, y = x[mask], y[mask]

    trapz = np.trapezoid if hasattr(np, "trapezoid") else np.trapz
    span = x[-1] - x[0] if len(x) > 1 else 0.0
    out: dict[str, float] = {}
    if "dc" in params:
        out["dc"] = float(trapz(y, x) / span) if span > 0 else float(y.mean())
    if "rms" in params:
        out["rms"] = (float(np.sqrt(trapz(y * y, x) / span)) if span > 0
                      else float(np.sqrt((y * y).mean())))
    if "min" in params:
        out["min"] = float(y.min())
    if "max" in params:
        out["max"] = float(y.max())
    if "pp" in params:
        out["pp"] = float(y.max() - y.min())
    return out


def _too_large_message(limit_bytes: int, is_golden: bool) -> str:
    """Why a `.raw` that crossed its size budget was killed.

    The wording turns on whether this is the fault-free (golden) deck: a golden
    run has no injected fault, so blaming one would be a lie -- it was simply too
    large or non-converging on its own.
    """
    n = limit_bytes // (1024 * 1024)
    if is_golden:
        return (f"the fault-free circuit's output exceeded {n} MB before it "
                "finished (too large or non-converging)")
    return (f"output exceeded {n} MB: the fault drove the circuit into a "
            "non-converging runaway")


def _runaway_rate_message(is_golden: bool) -> str:
    """Why a `.raw` growing faster than the rate backstop was killed."""
    if is_golden:
        return (f"the fault-free circuit's output grew past {RUNAWAY_MB_PER_S} "
                "MB/s before it finished (too large or non-converging)")
    return ("the fault drove the circuit into a non-converging runaway "
            f"(output sustained above {RUNAWAY_MB_PER_S} MB/s)")


def _runaway_reason(samples: list[tuple[float, int]], raw_budget: int,
                    *, is_golden: bool) -> Optional[str]:
    """Whether a growing `.raw` should be killed, and why -- or None to wait on.

    `samples` is (monotonic_time, size_bytes) in time order. Two independent
    triggers, both heuristics documented at the module constants:

      * SIZE -- the latest size crossed `raw_budget` (the absolute MAX_RAW_BYTES
        for a golden run, or the golden-relative budget the caller passed for a
        fault). Catches the common blow-up in seconds.
      * RATE -- the file sustained more than RUNAWAY_MB_PER_S AVERAGED over a
        full RUNAWAY_WINDOW-second span. Averaging over the window (not two
        adjacent polls) is what keeps a brief burst from tripping it, so a large
        healthy run that writes steadily but slower than the threshold passes.

    Pure and side-effect free, so the decision is unit-testable without LTspice.
    """
    if not samples:
        return None
    now, size = samples[-1]
    if size > raw_budget:
        return _too_large_message(raw_budget, is_golden)

    # Anchor = the newest sample that is at least a full window old. Absent
    # until RUNAWAY_WINDOW of history has accumulated, so the rate check simply
    # does not fire early. Samples are time-ordered, so the last one satisfying
    # (now - t >= window) is the tightest anchor for the average.
    anchor: Optional[tuple[float, int]] = None
    for t, s in samples:
        if now - t >= RUNAWAY_WINDOW:
            anchor = (t, s)
        else:
            break
    if anchor is not None:
        dt = now - anchor[0]
        if dt > 0 and (size - anchor[1]) / dt > RUNAWAY_MB_PER_S * 1024 * 1024:
            return _runaway_rate_message(is_golden)
    return None


class LTspiceEngine(PerDeckEngine):
    """Runs decks through a local LTspice, one subprocess each."""

    name = "ltspice"
    PARAMS = ["dc", "pp", "rms"]
    capabilities = EngineCapabilities(
        signal_kinds=frozenset({"v", "vdiff", "i"}),
        analyses=frozenset({"tran"}),
        exclusive=False,
        headless=False,
        op_point=True,
    )

    def __init__(self, exe: Optional[str] = None):
        self.exe = exe or find_ltspice()

    @property
    def available(self) -> bool:
        return bool(self.exe)

    def discover(self) -> Optional[str]:
        return find_ltspice()

    def version(self, exe: str) -> Optional[str]:
        return file_version(exe)

    def run_deck(self, netlist: str, *, tsettle: float, signals, workdir: Path,
            timeout: float = 600.0, capture_waves: bool = True,
            raw_budget: int = MAX_RAW_BYTES, is_golden: bool = False,
            op_point=None, op_point_save_all: bool = False) -> SimResult:
        """Run one deck. `raw_budget` caps the `.raw` (the caller narrows it from
        the golden run's size); `is_golden` only shapes the runaway message,
        since a fault-free deck has no fault to blame.

        `op_point` (feature 10, D2-D4): probes from `build_probes`, measured on
        this deck alongside the detection signals and returned as
        `SimResult.op_point`. `op_point_save_all` (D3) is the fixture-derived
        flag from `build_probes` when a subcircuit probe needs pin currents.
        """
        # Imported here, not at module level: op_point.py imports
        # measure_signal from this module, so a top-level import would cycle.
        from app.services.simulators.op_point import parse_vectors, probe_vectors, reduce_op_point

        if not self.exe:
            raise SimulatorUnavailable(
                "LTspice was not found. Set LTSPICE_PATH, or run this campaign "
                "on a machine that has LTspice installed."
            )
        workdir = Path(workdir)
        workdir.mkdir(parents=True, exist_ok=True)
        deck = workdir / "run.net"
        # `probe_vectors` is what the deck REQUESTS (a `.save` addition here);
        # `parse_vectors` is the wider set `parse_raw` must keep, including
        # read-back-only names such as a save-all IC's Ix(card:pin) (D3).
        extra = probe_vectors(op_point) if op_point else []
        wanted_extra = parse_vectors(op_point) if op_point else []
        deck.write_text(
            prepare_deck(netlist, signals, extra=extra, save_all=op_point_save_all),
            encoding="utf-8")
        raw, log = deck.with_suffix(".raw"), deck.with_suffix(".log")

        started = time.monotonic()
        # No `-ascii`: LTspice's default `.raw` is BINARY and is read back with
        # spicelib (see parse_raw and the module docstring).
        proc = subprocess.Popen(
            [self.exe, "-b", str(deck)], cwd=str(workdir),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            creationflags=_CREATE_NO_WINDOW)

        deadline = started + timeout
        samples: list[tuple[float, int]] = []
        while proc.poll() is None:
            now = time.monotonic()
            size = raw.stat().st_size if raw.exists() else 0
            samples.append((now, size))
            # Bound the history to a little over the rate window: the size guard
            # needs only the latest sample, the rate guard only the window.
            horizon = now - RUNAWAY_WINDOW * 2
            while len(samples) > 2 and samples[0][0] < horizon:
                samples.pop(0)

            reason = _runaway_reason(samples, raw_budget, is_golden=is_golden)
            if reason is not None:
                _kill(proc)
                return SimResult("failed", error=reason,
                                 seconds=now - started, raw_bytes=size)
            if now > deadline:
                _kill(proc)
                return SimResult("failed", error=(
                    f"exceeded the {timeout:.0f}s limit for this run"),
                    seconds=now - started, raw_bytes=size)
            time.sleep(POLL_SECONDS)

        elapsed = time.monotonic() - started
        raw_size = raw.stat().st_size if raw.exists() else 0
        log_text = log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""
        warns = log_warnings(log_text)

        if not raw.exists():
            tail = "; ".join(warns[:2]) or log_text.strip()[-300:]
            return SimResult("failed", warnings=warns, seconds=elapsed, raw_bytes=0,
                             error=f"LTspice produced no output. {tail}".strip())

        try:
            vectors, derived = save_vectors(signals)
            data = {k.lower(): v for k, v in parse_raw(raw, vectors + wanted_extra).items()}
        except Exception as exc:                              # noqa: BLE001
            return SimResult("failed", warnings=warns, seconds=elapsed,
                             raw_bytes=raw_size,
                             error=f"{type(exc).__name__}: {exc}")

        for key, (a, b) in derived.items():
            if a in data and b in data:
                data[key] = data[a] - data[b]

        x = data.get("time")
        if x is None or len(x) == 0:
            return SimResult("failed", warnings=warns, seconds=elapsed,
                             raw_bytes=raw_size,
                             error="no time vector in the .raw")

        measures: dict[str, float] = {}
        waves: dict[str, tuple[list[float], list[float]]] = {}
        for s in signals:
            arr = data.get(s.key().lower())
            if arr is None or len(arr) == 0:
                continue
            for p, v in measure_signal(x, arr, self.PARAMS, tsettle).items():
                if np.isfinite(v):
                    measures[f"{s.key()}.{p}"] = float(v)
            if capture_waves:
                waves[s.key()] = decimate(x, arr)
        op = None
        if op_point:
            # A side measurement on deck 0 (feature 10): a bug in reducing it
            # costs only the operating point -- an empty result and a warning
            # -- never the golden deck the whole campaign depends on.
            try:
                op = reduce_op_point(x, data, op_point, tsettle)
            except Exception as exc:                          # noqa: BLE001
                op = {}
                warns = [*warns, f"operating point not measured: {type(exc).__name__}: {exc}"]
        return SimResult("ok", measures=measures, warnings=warns, seconds=elapsed,
                         raw_bytes=raw_size, waves=waves, op_point=op)


#: The name three call sites and several tests already import.
LTspiceSimulator = LTspiceEngine


def _kill(proc) -> None:
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                           capture_output=True, creationflags=_CREATE_NO_WINDOW)
        else:
            proc.kill()
        proc.wait(timeout=10)
    except Exception:                                          # noqa: BLE001
        pass
