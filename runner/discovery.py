"""Finding the simulators installed on this machine.

Every simulator in the registry is looked for, and what is found is what this
machine advertises at pairing. A machine with one tool advertises one; a machine
with both advertises both; a job is only ever offered to a machine that has the
tool it needs.

WHAT IS STILL DELIBERATELY ABSENT
    There is no fallback from one simulator to another. A campaign that silently
    ran on a different simulator than the one asked for would produce numbers
    that cannot be compared with anyone else's, and the difference would not be
    visible anywhere in the result. Discovery reports what is here; the service
    decides what to dispatch.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from app.services.simulators.base import file_version as version
from app.services.simulators.registry import DEFAULT_SIMULATOR, all_specs, get

__all__ = ["DEFAULT_SIMULATOR", "LTspiceMissing", "SimulatorMissing",
           "discover", "resolve", "version", "version_of"]


class SimulatorMissing(RuntimeError):
    """This machine cannot execute decks for the simulator that was asked for."""


#: The name this module raised under before it knew about more than one
#: simulator. Kept so existing callers and tests keep working.
LTspiceMissing = SimulatorMissing


def _explicit_path(cfg, name: str) -> Optional[str]:
    """A path pinned in the runner config, if it points at something real.

    An explicit path wins over discovery so a machine with several versions
    installed can be pinned to the one whose results are being trusted.
    `<name>_path` generalises the original `ltspice_path` without breaking it.
    """
    for attr in (f"{name}_path", "ltspice_path" if name == DEFAULT_SIMULATOR else None):
        if not attr:
            continue
        got = getattr(cfg, attr, None)
        if got and Path(got).exists():
            return str(got)
    return None


def version_of(name: str, exe: str) -> Optional[str]:
    """The version of simulator `name` at `exe`, as its own engine reads it.

    Each engine knows how to ask its program: LTspice and Altium carry a
    Windows version resource, ngspice prints one with `-v` and has none. The
    generic file-version reader would report ngspice as just "ngspice", which
    traces a run to no build at all. Falls back to that reader if the engine
    cannot answer, because some version string beats none.
    """
    try:
        got = get(name).engine(exe=exe).version(exe)
    except Exception:                                            # noqa: BLE001
        got = None
    return got or version(exe)


def discover(cfg=None) -> dict[str, Optional[str]]:
    """Every simulator found here, as `name -> version`.

    This is exactly what gets advertised at pairing, so a machine never claims a
    tool it does not have -- a job offered to a machine that cannot run it would
    fail after dispatch rather than before it.
    """
    found: dict[str, Optional[str]] = {}
    for spec in all_specs():
        exe = _explicit_path(cfg, spec.name) if cfg is not None else None
        if exe is None:
            exe = spec.engine().discover()
        if exe:
            found[spec.name] = version_of(spec.name, exe)
    return found


def resolve(cfg, name: str = DEFAULT_SIMULATOR) -> str:
    """The executable this runner will use for `name`.

    Raises rather than falling back to another simulator: see the module
    docstring. The message names the tool that is missing, because "install a
    simulator" is not an actionable instruction when two are possible.
    """
    exe = _explicit_path(cfg, name) if cfg is not None else None
    if exe:
        return exe
    spec = get(name)
    exe = spec.engine().discover()
    if exe is None:
        raise SimulatorMissing(
            f"{spec.label} was not found on this machine. Install it, or set "
            f"{name}_path in the runner config to the executable you want used."
        )
    return exe
