"""Read Altium's Simulation Data File (.sdf).

FORMAT, as determined from files Altium produced for circuits with known
answers (a 5V resistive divider, whose V(MID) must be 2.5V):

    SDF: 1.0
    TotalPoints: <across every wave in the file, not per wave>
    #ChartSetupsBegin ... #ChartSetupsEnd      <- display settings, ignorable
    ...
    Wave: <name>
    WaveYUnitStr: V
    WavePoints: <N>                            <- the count that matters
    WaveIsXComplex: FALSE
    WaveIsYComplex: FALSE
    ...
    @
    WaveDataStart
    <N interleaved little-endian float64 pairs: x0 y0 x1 y1 ...>

TWO TRAPS
    `TotalPoints` is a file-level total and is NOT the length of any wave;
    using it to size a read walks off the end of one wave and into the next.
    `WavePoints` is the per-wave count and is the one to trust.

    Wave names are lower-cased by Altium on the way in -- a netlist asking to
    plot V(MID) yields a wave called `v(mid)`. Lookups here are therefore
    case-insensitive, because matching what the user wrote would silently find
    nothing.
"""
from __future__ import annotations

import cmath
import math
import re
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

_WAVE = re.compile(rb"Wave:\s*([^\r\n]+)")
_POINTS = re.compile(rb"WavePoints:\s*(\d+)")
_XCOMPLEX = re.compile(rb"WaveIsXComplex:\s*(TRUE|FALSE)")
_YCOMPLEX = re.compile(rb"WaveIsYComplex:\s*(TRUE|FALSE)")
_DATA_START = b"WaveDataStart\n"


def _is_text(byte: int) -> bool:
    """Printable ASCII or ordinary whitespace."""
    return 32 <= byte <= 126 or byte in (9, 10, 13)


class SdfError(ValueError):
    """The file is not a readable .sdf."""


@dataclass
class Wave:
    """One trace: x (time or frequency) against y."""

    name: str
    x: list[float]
    #: Real-valued trace. For an AC phasor wave this is the MAGNITUDE.
    y: list[float]
    #: The complex values when the wave is a phasor (AC analysis), else None.
    phasor: Optional[list[complex]] = None

    def __len__(self) -> int:
        return len(self.y)

    @property
    def is_phasor(self) -> bool:
        return self.phasor is not None

    @property
    def phase_deg(self) -> Optional[list[float]]:
        if self.phasor is None:
            return None
        return [math.degrees(cmath.phase(z)) for z in self.phasor]

    @property
    def final(self) -> float:
        """Value at the last point -- the settled value of a transient."""
        if not self.y:
            raise SdfError(f"wave {self.name!r} has no points")
        return self.y[-1]

    @property
    def minimum(self) -> float:
        return min(self.y)

    @property
    def maximum(self) -> float:
        return max(self.y)

    @property
    def peak_to_peak(self) -> float:
        return self.maximum - self.minimum

    def mean(self) -> float:
        return sum(self.y) / len(self.y)


@dataclass
class SimData:
    """Every wave in one .sdf."""

    path: Path
    waves: dict[str, Wave]

    def get(self, name: str) -> Optional[Wave]:
        return self.waves.get(name.strip().lower())

    def require(self, name: str) -> Wave:
        wave = self.get(name)
        if wave is None:
            raise SdfError(
                f"{name!r} is not in this file. Present: "
                f"{', '.join(sorted(self.waves)) or '(none)'}")
        return wave

    @property
    def names(self) -> list[str]:
        return sorted(self.waves)

    @property
    def analysis(self) -> str:
        """"ac" when the sweep axis is frequency, otherwise "tran".

        Read from the file, not from the netlist: the axis Altium actually
        wrote is what the numbers are plotted against.
        """
        return "ac" if "frequency" in self.waves else "tran"

    @property
    def signal_names(self) -> list[str]:
        """Every wave except the shared sweep axis itself."""
        return [n for n in self.names if n not in ("time", "frequency")]


def read_sdf(path: Path) -> SimData:
    """Parse a .sdf into its waves."""
    path = Path(path)
    raw = path.read_bytes()
    if not raw.startswith(b"SDF:"):
        raise SdfError(f"{path.name} does not start with an SDF header")

    waves: dict[str, Wave] = {}

    # Walk the wave declarations in order. Each one's samples live at the next
    # WaveDataStart that follows it, so the blocks are read strictly forward
    # and a malformed wave cannot steal the next wave's data.
    for match in _WAVE.finditer(raw):
        name = match.group(1).decode("ascii", "replace").strip().lower()
        # The chart-setup section also carries `Wave:`-like keys for display;
        # a real wave block is the one followed by WavePoints and data.
        window = raw[match.end():match.end() + 600]
        points_match = _POINTS.search(window)
        if not points_match:
            continue
        count = int(points_match.group(1))

        # A wave's samples begin where its ASCII metadata stops. Searching for
        # the next "WaveDataStart" instead looks right and is wrong: that
        # marker does not precede every block, so the search runs past the
        # wave's own data and lands in the NEXT wave's, yielding numbers that
        # are the correct shape and completely meaningless.
        start = match.end()
        while start < len(raw) and _is_text(raw[start]):
            start += 1

        x_complex = (_XCOMPLEX.search(window) or [None, b"FALSE"])[1] == b"TRUE"
        y_complex = (_YCOMPLEX.search(window) or [None, b"FALSE"])[1] == b"TRUE"
        # A complex component occupies two doubles rather than one. Assuming
        # otherwise would halve the stride and interleave real and imaginary
        # parts into nonsense that still looks like a waveform.
        x_width = 2 if x_complex else 1
        y_width = 2 if y_complex else 1

        # Not every wave stores an x value per sample. A signal wave holds
        # interleaved (x, y) pairs, but the shared sweep axis -- the wave
        # literally called `time` or `frequency` -- stores only its own
        # values. Assuming pairs everywhere overruns the file by exactly a
        # factor of two, which is how this first showed up.
        available = len(raw) - start
        paired_bytes = count * (x_width + y_width) * 8
        solo_bytes = count * y_width * 8

        if paired_bytes <= available:
            paired = True
        elif solo_bytes <= available:
            paired = False
        else:
            # Neither layout fits. Skip this wave rather than failing the file:
            # the wave the caller actually wants may well have parsed fine.
            continue

        # AC layout, verified against hand-calculated RRR and RLC results:
        # each sample is [x.re, x.im, y.re, y.im]. x is the frequency (its
        # imaginary part is always 0). y is a PHASOR: the real part alone is not
        # the signal -- for V(Y) at 1 kHz it is -6.9e-9 while the magnitude is
        # 5.2e-7 -- so both parts are kept and `y` carries the magnitude, which
        # is what Altium's AC chart plots by default.
        xs: list[float] = []
        ys: list[float] = []
        phasors: list[complex] = []
        offset = start
        for i in range(count):
            if paired:
                x = struct.unpack_from("<d", raw, offset)[0]
                offset += 8 * x_width
            else:
                x = float(i)
            re_part = struct.unpack_from("<d", raw, offset)[0]
            im_part = (struct.unpack_from("<d", raw, offset + 8)[0]
                       if y_complex else 0.0)
            offset += 8 * y_width
            xs.append(x)
            if y_complex:
                z = complex(re_part, im_part)
                phasors.append(z)
                ys.append(abs(z))
            else:
                ys.append(re_part)

        if name not in waves:
            waves[name] = Wave(name, xs, ys, phasors if y_complex else None)

    if not waves:
        raise SdfError(f"no wave data found in {path.name}")
    return SimData(path=path, waves=waves)
