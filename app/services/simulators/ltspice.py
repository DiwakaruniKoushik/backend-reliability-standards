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
    spiral: it churns indefinitely and balloons the .raw to hundreds of MB. Two
    guards are needed, not one -- a size cap catches it in seconds, and a
    golden-relative time limit catches the case where output stays small.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Optional

import numpy as np

_CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

#: A legitimate run of these circuits is a few MB. Past this it is a runaway.
MAX_RAW_BYTES = 40 * 1024 * 1024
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


@dataclass
class SimResult:
    status: str                                   # "ok" | "failed"
    measures: dict[str, float] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    error: str = ""
    seconds: float = 0.0
    #: signal key -> (t, y), downsampled. Kept so a fault can be plotted against
    #: the golden run; the full .raw is megabytes and is discarded.
    waves: dict[str, tuple[list[float], list[float]]] = field(default_factory=dict)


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


def prepare_deck(netlist: str, signals) -> str:
    """Save the measured signals. The deck's own `.tran` is left alone.

    Device lines, models, subcircuits AND the analysis directive are left
    exactly as written -- only `.save` and `.end` are managed. See the module
    docstring for why the `.tran` is no longer rewritten.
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
    net = _END.sub("", netlist).rstrip("\n")
    save_line = ".save " + " ".join(vectors) if vectors else ""
    return "\n".join(x for x in [net, save_line, ".end"] if x) + "\n"


def parse_raw(path: Path, wanted: Optional[list[str]] = None) -> dict[str, np.ndarray]:
    """Parse an LTspice ASCII .raw into {vector_name: array}."""
    lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    nvars = npoints = None
    names: list[str] = []
    complex_data = False
    i = 0
    while i < len(lines):
        line = lines[i]
        low = line.lower()
        if low.startswith("no. variables"):
            nvars = int(line.split()[-1])
        elif low.startswith("no. points"):
            npoints = int(line.split()[-1])
        elif low.startswith("flags:"):
            complex_data = "complex" in low
        elif line.startswith("Variables:"):
            for j in range(1, (nvars or 0) + 1):
                parts = [p for p in lines[i + j].split("\t") if p != ""]
                names.append(parts[1] if len(parts) >= 2 else parts[-1])
            i += nvars
        elif line.startswith("Values:"):
            i += 1
            break
        i += 1

    if complex_data:
        raise ValueError("complex (AC) .raw is not supported; transient only")
    if nvars is None or npoints is None or len(names) != nvars:
        raise ValueError("malformed LTspice .raw header")

    data = np.empty((npoints, nvars), dtype=np.float64)
    p, seen = -1, 0
    for line in lines[i:]:
        if not line.strip():
            continue
        val = float(line.split("\t")[-1])
        if not line.startswith("\t"):
            p += 1
            if p >= npoints:
                break
            data[p, 0] = val
            seen = 1
        else:
            data[p, seen] = val
            seen += 1

    out = {name: data[:, k].copy() for k, name in enumerate(names)}
    if wanted is not None:
        keep = {v.lower() for v in wanted} | {"time"}
        out = {k: v for k, v in out.items() if k.lower() in keep}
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


class LTspiceSimulator:
    """Runs decks through a local LTspice."""

    PARAMS = ["dc", "pp", "rms"]

    def __init__(self, exe: Optional[str] = None):
        self.exe = exe or find_ltspice()

    @property
    def available(self) -> bool:
        return bool(self.exe)

    def run(self, netlist: str, *, tsettle: float, signals, workdir: Path,
            timeout: float = 600.0, capture_waves: bool = True) -> SimResult:
        if not self.exe:
            raise SimulatorUnavailable(
                "LTspice was not found. Set LTSPICE_PATH, or run this campaign "
                "on a machine that has LTspice installed."
            )
        workdir = Path(workdir)
        workdir.mkdir(parents=True, exist_ok=True)
        deck = workdir / "run.net"
        deck.write_text(prepare_deck(netlist, signals), encoding="utf-8")
        raw, log = deck.with_suffix(".raw"), deck.with_suffix(".log")

        started = time.monotonic()
        proc = subprocess.Popen(
            [self.exe, "-b", "-ascii", str(deck)], cwd=str(workdir),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            creationflags=_CREATE_NO_WINDOW)

        deadline = started + timeout
        while proc.poll() is None:
            if raw.exists() and raw.stat().st_size > MAX_RAW_BYTES:
                _kill(proc)
                return SimResult("failed", error=(
                    f"output exceeded {MAX_RAW_BYTES // (1024 * 1024)} MB: the "
                    "fault drove the circuit into a non-converging runaway"),
                    seconds=time.monotonic() - started)
            if time.monotonic() > deadline:
                _kill(proc)
                return SimResult("failed", error=(
                    f"exceeded the {timeout:.0f}s limit for this run"),
                    seconds=time.monotonic() - started)
            time.sleep(POLL_SECONDS)

        elapsed = time.monotonic() - started
        log_text = log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""
        warns = log_warnings(log_text)

        if not raw.exists():
            tail = "; ".join(warns[:2]) or log_text.strip()[-300:]
            return SimResult("failed", warnings=warns, seconds=elapsed,
                             error=f"LTspice produced no output. {tail}".strip())

        try:
            vectors, derived = save_vectors(signals)
            data = {k.lower(): v for k, v in parse_raw(raw, vectors).items()}
        except Exception as exc:                              # noqa: BLE001
            return SimResult("failed", warnings=warns, seconds=elapsed,
                             error=f"{type(exc).__name__}: {exc}")

        for key, (a, b) in derived.items():
            if a in data and b in data:
                data[key] = data[a] - data[b]

        x = data.get("time")
        if x is None or len(x) == 0:
            return SimResult("failed", warnings=warns, seconds=elapsed,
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
        return SimResult("ok", measures=measures, warnings=warns, seconds=elapsed,
                         waves=waves)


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
