"""Which SLIKWORKS this runner talks to.

WHY THIS IS NOT A QUESTION THE USER ANSWERS
    Asking an engineer to type a server address makes them responsible for a
    detail they have no way to get right, and gets it wrong in both directions:
    a typo looks like a broken installer, and printing the production hostname
    in a dialog hands out infrastructure nobody needed to know. The build knows
    which deployment it is for, so the build decides.

HOW IT IS SET
    Baked in when the installer is built:

        powershell packaging\\build_runner.ps1 -ServerUrl https://reliability.example.com

    which writes _baked.py before freezing. A source checkout has no _baked.py
    and falls back to localhost, which is what a developer wants anyway.

    SLIKWORKS_SERVER_URL still overrides at runtime -- for a self-hosted
    customer pointing one build at their own instance, without rebuilding.
"""
from __future__ import annotations

import os

#: Used when nothing else is set: a developer running against their own machine.
#: 5011, not 5010 -- this service runs on 5011 locally (which is what the
#: frontend's NEXT_PUBLIC_RELIABILITY_STANDARDS_API_URL points at), while 5010
#: belongs to the RAG service in the workspace port map. A runner falling back
#: to 5010 would quietly try to pair with a different service entirely.
FALLBACK = "http://localhost:5011"


def default_server_url() -> str:
    """The server this build points at, most specific source winning."""
    env = os.getenv("SLIKWORKS_SERVER_URL")
    if env:
        return env.strip().rstrip("/")
    try:
        from runner._baked import SERVER_URL          # type: ignore[attr-defined]

        if SERVER_URL:
            return str(SERVER_URL).strip().rstrip("/")
    except Exception:                                            # noqa: BLE001
        pass
    return FALLBACK


def is_configured() -> bool:
    """Whether the address came from the build rather than the fallback.

    Drives whether the pairing window shows the address field at all: when the
    build knows where to connect, showing it is noise the user can only break.
    """
    return default_server_url() != FALLBACK
