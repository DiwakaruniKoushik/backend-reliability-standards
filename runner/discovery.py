"""Finding LTspice on this machine.

LTspice only. There is no ngspice fallback and deliberately so: a campaign that
silently ran on a different simulator would produce numbers that cannot be
compared with anyone else's, and the difference would not be visible anywhere in
the result.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Optional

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


def version(exe: Optional[str]) -> Optional[str]:
    """Best-effort LTspice version string.

    LTspice has no --version flag that prints and exits, so this reads the
    Windows file version resource and falls back to the executable's own name.
    Reported at pairing and stamped on every run: two engineers on different
    builds can legitimately disagree, and that has to be visible rather than
    inferred after the fact.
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
