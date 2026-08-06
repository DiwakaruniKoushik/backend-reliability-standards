"""Single-instance guard backed by a named Windows mutex.

A sign-in shortcut, a Start Menu launch and a shell can each start a copy. Two
runners sharing one token would both long-poll and race to claim the same jobs,
so only one may run.
"""
from __future__ import annotations

import sys

MUTEX_NAME = "SlikworksRunner-singleton"

_ERROR_ALREADY_EXISTS = 183


class SingleInstance:
    """Context manager. Check `.acquired` after entering."""

    def __init__(self, name: str = MUTEX_NAME):
        self.name = name
        self.acquired = False
        self._handle = None
        self._lock = None

    def __enter__(self) -> "SingleInstance":
        if sys.platform == "win32":
            self._enter_windows()
        else:
            self._enter_posix()
        return self

    def _enter_windows(self) -> None:
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateMutexW.argtypes = [wintypes.LPCVOID, wintypes.BOOL,
                                     wintypes.LPCWSTR]
        k32.CreateMutexW.restype = wintypes.HANDLE

        handle = k32.CreateMutexW(None, True, f"Local\\{self.name}")
        err = ctypes.get_last_error()
        if not handle:
            self.acquired = False
            return
        if err == _ERROR_ALREADY_EXISTS:
            k32.CloseHandle(handle)
            self.acquired = False
            return
        self._handle = handle
        self.acquired = True

    def _enter_posix(self) -> None:
        import tempfile
        from pathlib import Path

        lock = Path(tempfile.gettempdir()) / f"{self.name}.lock"
        try:
            fh = open(lock, "x")
        except FileExistsError:
            self.acquired = False
            return
        self._lock = (fh, lock)
        self.acquired = True

    def __exit__(self, *exc) -> None:
        if self._handle is not None:
            import ctypes

            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.ReleaseMutex(self._handle)
            k32.CloseHandle(self._handle)
            self._handle = None
        if self._lock is not None:
            fh, lock = self._lock
            fh.close()
            lock.unlink(missing_ok=True)
            self._lock = None
        self.acquired = False
