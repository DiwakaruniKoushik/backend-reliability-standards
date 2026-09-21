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

from app.services.simulators.registry import DEFAULT_SIMULATOR, all_specs
from runner import RUNNER_VERSION, config as rcfg, discovery, logsetup, paths, startup
from runner.client import PairingRejected, RunnerClient

log = logging.getLogger(logsetup.LOGGER_NAME)


@dataclass
class PairResult:
    ok: bool
    message: str
    runner_id: Optional[str] = None


def build_capabilities(cfg=None) -> dict:
    """What this machine advertises, in ONE place.

    There are two pairing paths -- this module (used by the pairing dialog, and
    so by every INSTALLED runner, which is windowless and cannot prompt) and
    runner/__main__.py's console prompt. They each built this payload, and only
    the console one was updated when the runner learned about more than one
    simulator. The installed runner therefore went on advertising the default
    simulator alone: a machine with Altium reported LTspice, the web app said
    Altium was unavailable, and re-pairing changed nothing because re-pairing
    sent the same wrong payload. Hence one definition, used by both.
    """
    found = discovery.discover(cfg)
    caps: dict = {
        "simulators": found,
        "agentVersion": RUNNER_VERSION,
        "platform": platform.platform(),
        "cpuCount": os.cpu_count(),
    }
    if DEFAULT_SIMULATOR in found:
        # The pre-map shape, sent ALONGSIDE the map. A runner may be pointed at
        # a server older than the simulator map; sending only the new shape
        # would register no simulator at all there. Only ever sent when the
        # tool is genuinely present, so this never claims a tool that is not.
        caps["ltspice"] = True
        caps["ltspiceVersion"] = found[DEFAULT_SIMULATOR]
    return caps


def pair(server_url: str, code: str, cfg_path, start_at_login: bool) -> PairResult:
    """Validate the inputs, pair with the server, and persist the config."""
    server_url = (server_url or "").strip().rstrip("/")
    code = (code or "").strip().upper()
    if not server_url:
        return PairResult(False, "Enter the SLIKWORKS server URL.")
    if not code:
        return PairResult(False, "Enter the pairing code from the web app.")

    probe = rcfg.RunnerConfig(server_url=server_url, runner_id="", runner_token="")

    caps = build_capabilities(probe)
    found = caps["simulators"]
    if not found:
        # Refused rather than paired-but-useless: a machine that appears in the
        # UI and can never take a job is worse than a clear failure here. The
        # tools are named from the registry, so this sentence keeps naming all
        # of them as more are added.
        known = ", ".join(spec.label for spec in all_specs())
        return PairResult(
            False,
            f"No supported simulator was found on this machine. Install one of "
            f"{known}, or set <name>_path in the runner config to the "
            f"executable you want used.")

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

    # Pin the default simulator's path only when it is actually installed.
    # Every other simulator is located by its own engine at run time; writing
    # some other tool's executable into this field would point the default
    # simulator at the wrong program.
    ltspice_path = None
    if DEFAULT_SIMULATOR in found:
        try:
            ltspice_path = str(discovery.resolve(probe, DEFAULT_SIMULATOR))
        except discovery.SimulatorMissing:                       # pragma: no cover
            ltspice_path = None

    cfg = rcfg.RunnerConfig(
        server_url=server_url,
        runner_id=got["runnerId"],
        runner_token=got["runnerToken"],
        ltspice_path=ltspice_path,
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
