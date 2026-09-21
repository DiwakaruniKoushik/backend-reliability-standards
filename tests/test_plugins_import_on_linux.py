"""Every simulator plugin must IMPORT on Linux, even if it cannot RUN there.

WHY THIS TEST EXISTS
    The registry imports every plugin at module load so it can list what exists.
    That makes each plugin's import mandatory on every platform the SERVICE
    deploys to -- not just the platform the plugin executes on. The service
    deploys to a Linux container; Altium is Windows-only.

    This was not a hypothetical. Two separate Windows-only imports reached
    production and took the whole API down with a 502 each time, one after the
    other: `ctypes.windll` in altium/ui.py, then `winreg` in altium/driver.py.
    A service that cannot import cannot answer anything -- including the CORS
    preflight, so the browser reported it as a CORS error and the real cause
    was two stack frames out of sight.

    The first fix was verified by hand and shipped. The second import was still
    sitting behind it, and nothing would have caught it before the next deploy.
    Hence a test, not a habit.

HOW IT WORKS
    Faking the platform mutates interpreter-global state (sys.platform,
    sys.modules, ctypes), so it runs in a SUBPROCESS -- doing it in-process
    would poison every test that ran afterwards.

    numpy reads os.uname() at import and raises if sys.platform lies to it on
    Windows, so the third-party stack is loaded BEFORE the platform is faked.
    That is a limitation of simulating Linux from Windows, not of the app.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

_CHILD = r'''
import ctypes, importlib, pkgutil, sys
sys.path.insert(0, sys.argv[1])

# Load the heavy third-party stack while the platform is still honest.
import numpy, pydantic, fastapi                                    # noqa: F401

BLOCKED = {"winreg", "_winreg", "msvcrt", "win32api", "win32con", "win32gui",
           "win32process", "pywintypes", "ctypes.wintypes"}

for name in [n for n in sys.modules if n in BLOCKED or n.startswith("app.")]:
    del sys.modules[name]

sys.platform = "linux"
for attr in ("windll", "WINFUNCTYPE", "oledll"):
    if hasattr(ctypes, attr):
        delattr(ctypes, attr)

class _BlockWindowsOnly:
    def find_spec(self, fullname, path=None, target=None):
        if fullname in BLOCKED:
            raise ModuleNotFoundError("No module named %r" % fullname)
        return None

sys.meta_path.insert(0, _BlockWindowsOnly())

failures = []

# The exact chain that crashed in production, innermost last.
for mod in ("app.services.simulators.registry",
            "app.services.executors",
            "app.api.v1.fault_simulation"):
    try:
        importlib.import_module(mod)
    except Exception as exc:
        failures.append("%s: %s: %s" % (mod, type(exc).__name__, exc))

# ...and every plugin module, so a NEW plugin is covered without editing this.
import app.services.simulators as pkg
for info in pkgutil.walk_packages(pkg.__path__, pkg.__name__ + "."):
    try:
        importlib.import_module(info.name)
    except Exception as exc:
        failures.append("%s: %s: %s" % (info.name, type(exc).__name__, exc))

if failures:
    print("\n".join(failures))
    sys.exit(1)

# Importing is not enough: a Windows-only engine must also report itself
# ABSENT rather than raising, or dispatch cannot route around it.
from app.services.simulators.registry import get
eng = get("altium").engine
eng = eng() if isinstance(eng, type) else eng
found = eng.discover()
if found is not None:
    print("altium.discover() returned %r on linux; expected None" % (found,))
    sys.exit(1)

print("OK")
'''


def test_every_simulator_plugin_imports_under_linux_semantics():
    """No plugin may import a Windows-only module at module scope."""
    # Force UTF-8 on the CHILD's stdout. Importing the app prints a startup
    # banner containing an emoji, and a piped stdout defaults to the locale
    # encoding -- cp1252 on a stock Windows shell -- so that banner raised
    # UnicodeEncodeError inside the child and was reported here as an import
    # failure. Measured: this test passed from one shell and failed from
    # another on the same machine, for that reason and no other.
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    proc = subprocess.run(
        [sys.executable, "-c", _CHILD, str(REPO_ROOT)],
        capture_output=True, text=True, timeout=300,
        encoding="utf-8", errors="replace", env=env,
    )
    assert proc.returncode == 0, (
        "A simulator plugin would crash the Linux container on import:\n"
        f"{proc.stdout}\n{proc.stderr}"
    )
