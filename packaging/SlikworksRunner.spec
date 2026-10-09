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
        "app.services.executors", "app.models.fault_simulation",
        # Every simulator plugin. The runner reaches these through the REGISTRY,
        # which resolves them by name at runtime -- PyInstaller's static analysis
        # cannot follow that, and a missing one produces a build that pairs
        # happily, advertises the tool, and then fails the first job it is sent.
        # Listing the registry alone is not enough: it imports its members, but
        # the Altium engine pulls in a Win32 UI module and a binary result reader
        # that are only reachable that way.
        "app.services.simulators.registry",
        "app.services.simulators.base",
        "app.services.simulators.per_deck",
        "app.services.simulators.ltspice",
        "app.services.simulators.dialects.ltspice_dialect",
        "app.services.simulators.dialects.altium_dialect",
        "app.services.simulators.altium.engine",
        "app.services.simulators.altium.driver",
        "app.services.simulators.altium.batch",
        "app.services.simulators.altium.sdf",
        "app.services.simulators.altium.ui",
        # ngspice: the engine, and the vendored converter it translates Altium
        # decks with.
        "app.services.simulators.ngspice",
        "app.services.simulators.ngspice.engine",
        "app.services.simulators.ngspice.altium2ngspice",
        # find_altium() imports winreg INSIDE the function, so the module can
        # import on the Linux service. PyInstaller does read function-level
        # imports, so this is belt-and-braces -- but the failure it guards
        # against is "the runner cannot find Altium at all", which is worth a
        # line of insurance rather than a bet on static analysis.
        "winreg",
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
