"""Runner state machine driving the poll loop on a background thread.

Deliberately free of UI imports: this is the half of the tray application that
can be unit-tested on a headless machine.
"""
from __future__ import annotations

import logging
import threading
from pathlib import Path

from runner import config as rcfg, logsetup

log = logging.getLogger(logsetup.LOGGER_NAME)


class RunnerState:
    UNPAIRED = "unpaired"
    CONNECTING = "connecting"
    IDLE = "idle"
    RUNNING = "running"
    OFFLINE = "offline"


_LABEL = {
    RunnerState.UNPAIRED: "not connected — choose Pair… to set up",
    RunnerState.CONNECTING: "connecting…",
    RunnerState.IDLE: "ready — waiting for work",
    RunnerState.RUNNING: "running a simulation",
    RunnerState.OFFLINE: "offline",
}


class Supervisor:
    """Owns runner state and the worker thread."""

    def __init__(self, cfg_path, on_change=None):
        self.cfg_path = Path(cfg_path)
        self.on_change = on_change
        self.detail = ""
        self._thread = None
        self._stopping = threading.Event()
        cfg = rcfg.load(self.cfg_path)
        paired = cfg is not None and bool(cfg.runner_token)
        self.state = RunnerState.CONNECTING if paired else RunnerState.UNPAIRED

    # -- state ----------------------------------------------------------------

    def _set(self, state: str, detail: str = "") -> None:
        if state == self.state and detail == self.detail:
            return                       # do not repaint the icon on every poll
        self.state, self.detail = state, detail
        log.info("state: %s %s", state, detail)
        if self.on_change is not None:
            self.on_change(state, detail)

    def status_text(self) -> str:
        base = _LABEL.get(self.state, self.state)
        return f"{base} ({self.detail})" if self.detail else base

    def reload_config(self):
        return rcfg.load(self.cfg_path)

    # -- lifecycle ------------------------------------------------------------

    def start(self) -> None:
        """Begin polling in a daemon thread. A no-op while unpaired."""
        cfg = self.reload_config()
        if cfg is None or not cfg.runner_token:
            self._set(RunnerState.UNPAIRED)
            return
        if self._thread is not None and self._thread.is_alive():
            return
        self._stopping.clear()
        self._thread = threading.Thread(target=self._run, args=(cfg,), daemon=True)
        self._thread.start()

    def _run(self, cfg) -> None:
        from runner.__main__ import run_loop

        try:
            run_loop(cfg, on_state=self._set, stop=self._stopping)
        except Exception:                                        # noqa: BLE001
            log.exception("supervisor thread died")
            self._set(RunnerState.OFFLINE, "stopped after an error — see log")

    def stop(self) -> None:
        """Ask the loop to finish.

        The event is what run_loop waits on during backoff, so Quit takes effect
        promptly instead of sitting through a sixty-second retry.
        """
        self._stopping.set()
