"""PyInstaller entry point -- a thin shim over `python -m runner`.

Kept separate from runner/__main__.py so the frozen build and the module
invocation share one implementation rather than drifting apart.
"""
from __future__ import annotations

import multiprocessing
import sys

from runner.__main__ import guarded_main

if __name__ == "__main__":
    # numpy and its BLAS can spawn helpers, and a frozen build re-runs its own
    # startup in every child without this -- which fork-bombs the machine
    # instead of running a simulation.
    multiprocessing.freeze_support()
    # guarded_main, not main: a windowless build must report a failure as a
    # sentence and a log path, not as PyInstaller's raw traceback dialog.
    sys.exit(guarded_main())
