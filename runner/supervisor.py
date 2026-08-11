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
        """Begin polling in a daemon thread.

        A no-op while unpaired, and a no-op if a loop is already running. To
        SWAP IN a freshly-paired token, call restart(), not start(): start()
        deliberately refuses to spawn a second loop beside a live one, so on its
        own it can never replace the token the running loop is already using.
        """
        cfg = self.reload_config()
        if cfg is None or not cfg.runner_token:
            self._set(RunnerState.UNPAIRED)
            return
        if self._thread is not None and self._thread.is_alive():
            return
        # A FRESH stop event per loop, handed to the thread explicitly rather
        # than read from self inside _run. restart() sets the previous loop's
        # event to end it; one shared flag would let the two loops race across a
        # restart -- clearing it for the new loop would un-stop the old one, and
        # setting it to stop the old one would stop the new one too.
        self._stopping = threading.Event()
        self._thread = threading.Thread(
            target=self._run, args=(cfg, self._stopping), daemon=True)
        self._thread.start()

    def restart(self) -> None:
        """Replace the running loop with one that uses the current config token.

        Called after re-pairing. start() alone sees the old thread still alive
        and returns, so without this the loop keeps polling with the previous
        (now-deleted) token and the machine never comes back online -- the exact
        failure a re-pair is meant to cure. The old loop is signalled and
        forgotten; it exits after its next poll (immediate once its stale token
        is rejected), while the new loop starts straight away on the reloaded
        token.
        """
        if self._thread is not None and self._thread.is_alive():
            self._stopping.set()
            self._thread = None
        self.start()

    def _run(self, cfg, stop) -> None:
        from runner.__main__ import run_loop

        try:
            run_loop(cfg, on_state=self._set, stop=stop)
        except Exception:                                        # noqa: BLE001
            log.exception("supervisor thread died")
            self._set(RunnerState.OFFLINE, "stopped after an error — see log")

    def stop(self) -> None:
        """Ask the loop to finish.

        The event is what run_loop waits on during backoff, so Quit takes effect
        promptly instead of sitting through a sixty-second retry.
        """
        self._stopping.set()
