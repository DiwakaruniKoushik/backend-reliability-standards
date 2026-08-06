# app/services/simulators/__init__.py
"""
Simulator backends.

One member today: a local LTspice. The seam exists because LTspice is a native
Windows/macOS binary and cannot run on the Linux container this service deploys
to, so execution will eventually be dispatched to a machine that has it. Keeping
the interface narrow -- deck in, measurements out -- means that change swaps a
backend rather than reworking the campaign logic.
"""

from app.services.simulators.ltspice import (
    LTspiceSimulator,
    SimResult,
    SimulatorUnavailable,
    UnmeasurableSignal,
    find_ltspice,
)

__all__ = [
    "LTspiceSimulator",
    "SimResult",
    "SimulatorUnavailable",
    "UnmeasurableSignal",
    "find_ltspice",
]
