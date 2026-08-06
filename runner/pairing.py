"""Pair-and-validate, with no UI dependency.

Kept separate from pairdialog.py so the whole decision path is testable
headless; the Tk layer only collects strings and shows `PairResult.message`.
"""
from __future__ import annotations

import logging
import os
import platform
import socket
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from runner import RUNNER_VERSION, config as rcfg, discovery, logsetup, paths, startup
from runner.client import PairingRejected, RunnerClient

log = logging.getLogger(logsetup.LOGGER_NAME)


@dataclass
class PairResult:
    ok: bool
    message: str
    runner_id: Optional[str] = None


def pair(server_url: str, code: str, cfg_path, start_at_login: bool) -> PairResult:
    """Validate the inputs, pair with the server, and persist the config."""
    server_url = (server_url or "").strip().rstrip("/")
    code = (code or "").strip().upper()
    if not server_url:
        return PairResult(False, "Enter the SLIKWORKS server URL.")
    if not code:
        return PairResult(False, "Enter the pairing code from the web app.")

    probe = rcfg.RunnerConfig(server_url=server_url, runner_id="", runner_token="")
    try:
        exe = discovery.resolve(probe)
    except discovery.LTspiceMissing as exc:
        # Refused rather than paired-but-useless: a machine that appears in the
        # UI and can never take a job is worse than a clear failure here.
        return PairResult(False, str(exc))

    caps = {
        "ltspice": True,
        "ltspiceVersion": discovery.version(exe),
        "agentVersion": RUNNER_VERSION,
        "platform": platform.platform(),
        "cpuCount": os.cpu_count(),
    }
    try:
        got = RunnerClient(server_url).pair(code, socket.gethostname(), caps)
    except PairingRejected as exc:
        # The server explained itself; pass that through verbatim rather than
        # burying it under "Could not pair".
        log.warning("pairing refused by %s: %s", server_url, exc)
        return PairResult(False, str(exc))
    except Exception as exc:                                    # noqa: BLE001
        # Could not reach it at all -- wrong address, server down, no network.
        log.warning("pairing failed against %s: %s", server_url, exc)
        return PairResult(
            False, f"Could not reach SLIKWORKS at {server_url} -- {exc}")

    cfg = rcfg.RunnerConfig(
        server_url=server_url,
        runner_id=got["runnerId"],
        runner_token=got["runnerToken"],
        ltspice_path=str(exe),
        work_dir=str(paths.default_work_dir()),
    )
    rcfg.save(Path(cfg_path), cfg)
    log.info("paired as %s with %s", got["runnerId"], server_url)

    if start_at_login:
        try:
            startup.install()
        except Exception as exc:                                # noqa: BLE001
            log.warning("could not create the startup shortcut: %s", exc)
            # The token is written and the runner works; a missing shortcut
            # must not read as a failed pairing.
            return PairResult(True, f"Paired, but autostart failed: {exc}",
                              got["runnerId"])

    return PairResult(True, "Paired successfully.", got["runnerId"])
