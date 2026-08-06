"""Register (or unregister) the runner in the Windows Startup folder.

Autostart is opt-in and this is the only path to it: a machine that silently
started polling for someone's circuits without being asked would be a surprise
nobody wants.

The .lnk is created through WScript.Shell via PowerShell so the runner does not
take a pywin32 dependency for one shortcut.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

SHORTCUT_NAME = "SLIKWORKS Runner.lnk"

_CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


def shortcut_path() -> Path:
    appdata = os.getenv("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return (Path(appdata) / "Microsoft" / "Windows" / "Start Menu"
            / "Programs" / "Startup" / SHORTCUT_NAME)


def _default_target() -> Path:
    """What to launch at sign-in: the frozen exe when frozen."""
    return Path(sys.executable).resolve()


def install(target=None) -> Path:
    """Create the Startup shortcut. Returns its path."""
    exe = Path(target) if target is not None else _default_target()
    if not exe.exists():
        raise FileNotFoundError(
            f"cannot create a startup shortcut for {exe}: not found")

    lnk = shortcut_path()
    lnk.parent.mkdir(parents=True, exist_ok=True)
    script = (
        f"$s = (New-Object -ComObject WScript.Shell).CreateShortcut('{lnk}');"
        f"$s.TargetPath = '{exe}';"
        f"$s.WorkingDirectory = '{exe.parent}';"
        "$s.Description = 'SLIKWORKS simulation runner';"
        "$s.Save()"
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        check=True, creationflags=_CREATE_NO_WINDOW,
    )
    return lnk


def remove() -> bool:
    """Delete the Startup shortcut. True if one was there."""
    lnk = shortcut_path()
    if lnk.exists():
        lnk.unlink()
        return True
    return False
