"""Rotating file logging.

A windowless build has no console, so an unhandled error would otherwise vanish
without trace -- worse than the terminal it replaced. Everything goes to a file
the tray menu can open.
"""
from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

from runner import paths

LOGGER_NAME = "slikworks_runner"
_FMT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"


def log_path() -> Path:
    return paths.log_dir() / "runner.log"


def _has_plain_stream(handlers) -> bool:
    return any(
        isinstance(h, logging.StreamHandler) and not isinstance(h, RotatingFileHandler)
        for h in handlers
    )


def configure(console: bool = False) -> Path:
    """Attach handlers to the package logger. Safe to call more than once."""
    p = log_path()
    p.parent.mkdir(parents=True, exist_ok=True)

    log = logging.getLogger(LOGGER_NAME)
    log.setLevel(logging.INFO)
    log.propagate = False

    if not any(isinstance(h, RotatingFileHandler) for h in log.handlers):
        fh = RotatingFileHandler(p, maxBytes=1_000_000, backupCount=3,
                                 encoding="utf-8")
        fh.setFormatter(logging.Formatter(_FMT))
        log.addHandler(fh)

    if console and not _has_plain_stream(log.handlers):
        sh = logging.StreamHandler()
        sh.setFormatter(logging.Formatter(_FMT))
        log.addHandler(sh)

    return p
