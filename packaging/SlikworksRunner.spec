# -*- mode: python ; coding: utf-8 -*-
"""onedir build of the SLIKWORKS Runner.

NO SIMULATOR PAYLOAD
    Unlike FaultLab's runner, nothing is staged into this build. LTspice is
    Analog Devices' binary and is not ours to redistribute, so the runner finds
    the one already installed on the machine and refuses the job if there is
    none. That also keeps the download small.

onedir, NOT onefile
    onefile unpacks the whole tree to a temp directory on every launch, which
    for a program meant to sit in the notification area all day is a cost paid
    over and over for nothing.

WHAT MUST NOT BE EXCLUDED
    numpy and pydantic. The runner imports the SERVER's measurement code so the
    numbers are computed by one implementation rather than two -- and that code
    measures with numpy and validates its job payload with pydantic. tkinter
    (pairing dialog) and PIL (tray icons) are likewise required despite their
    size. Excluding any of them produces an exe that starts and then fails on
    the first job, which is the worst possible time to find out.
"""
from pathlib import Path

ROOT = Path(SPECPATH).parent

a = Analysis(
    [str(ROOT / "packaging" / "runner_entry.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=[],
    hiddenimports=[
        "runner", "runner.__main__", "runner.tray", "runner.pairdialog",
        "runner.supervisor", "runner.icons", "runner.server_url",
        # Written by build_runner.ps1 -ServerUrl. Imported dynamically inside a
        # try/except, so PyInstaller cannot see it by static analysis and would
        # silently leave it out -- producing a build that points at localhost.
        *(["runner._baked"] if (ROOT / "runner" / "_baked.py").exists() else []),
        # Imported through the server package, not directly by the runner.
        "app.services.executors", "app.services.simulators.ltspice",
        "app.models.fault_simulation",
        "pystray._win32",
    ],
    hookspath=[],
    runtime_hooks=[],
    # The web stack is NOT needed on a runner: it executes decks, it does not
    # serve anything. Leaving these out is most of the size saving.
    excludes=[
        "fastapi", "uvicorn", "starlette", "motor", "pymongo", "bson",
        "supabase", "matplotlib", "numpy.testing", "pytest", "setuptools",
    ],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="SlikworksRunner",
    debug=False,
    strip=False,
    upx=False,
    console=False,         # a background agent: no terminal, ever
)

coll = COLLECT(
    exe, a.binaries, a.datas,
    strip=False, upx=False,
    name="SlikworksRunner",
)
