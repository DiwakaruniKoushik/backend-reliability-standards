"""Where the runner keeps its state.

An installed build lives in a read-only-ish install directory and keeps ALL
mutable state -- the pairing token, scratch decks, logs -- under %LOCALAPPDATA%.
That split is what lets an upgrade replace the program without touching the
user's pairing.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "SlikworksRunner"
CONFIG_NAME = "runner_config.json"


def is_frozen() -> bool:
    """True when running from a PyInstaller build."""
    return bool(getattr(sys, "frozen", False))


def app_data_dir() -> Path:
    """Root of all mutable runner state.

    SLIKWORKS_RUNNER_HOME overrides everything, which is what the tests and any
    portable install use.
    """
    override = os.getenv("SLIKWORKS_RUNNER_HOME")
    if override:
        return Path(override)
    local = os.getenv("LOCALAPPDATA")
    if local:
        return Path(local) / APP_NAME
    return Path.home() / f".{APP_NAME.lower()}"


def default_config_path() -> Path:
    """Config location.

    A development run honours ./runner_config.json if one is sitting there, so
    working from a checkout stays convenient. An installed build never does: it
    can be launched from the Start Menu, a sign-in shortcut or a shell, so the
    working directory is not something to resolve credentials against.
    """
    if not is_frozen():
        legacy = Path.cwd() / CONFIG_NAME
        if legacy.exists():
            return legacy
    return app_data_dir() / CONFIG_NAME


def default_work_dir() -> Path:
    """Scratch decks. Emptied per job -- a circuit is someone's IP and has no
    business outliving the campaign that needed it."""
    return app_data_dir() / "work"


def log_dir() -> Path:
    return app_data_dir() / "logs"
