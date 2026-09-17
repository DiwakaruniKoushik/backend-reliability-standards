"""Finding LTspice on this machine.

LTspice only. There is no ngspice fallback and deliberately so: a campaign that
silently ran on a different simulator would produce numbers that cannot be
compared with anyone else's, and the difference would not be visible anywhere in
the result.
"""
from __future__ import annotations

from pathlib import Path

from app.services.simulators.base import file_version as version
from app.services.simulators.ltspice import find_ltspice as _find_installed


class LTspiceMissing(RuntimeError):
    """This machine cannot execute decks."""


def resolve(cfg) -> str:
    """The LTspice this runner will use.

    An explicit path in the config wins, so a machine with several versions
    installed can be pinned to the one whose results are being trusted.
    """
    explicit = getattr(cfg, "ltspice_path", None)
    if explicit and Path(explicit).exists():
        return explicit
    exe = _find_installed()
    if exe is None:
        raise LTspiceMissing(
            "LTspice was not found on this machine. Install it from Analog "
            "Devices, or set ltspice_path in the runner config to the "
            "LTspice.exe you want used."
        )
    return exe
