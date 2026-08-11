# tests/test_runner_supervisor.py
"""Supervisor.restart() swaps in a freshly-paired token.

THE BUG THIS GUARDS
    Re-pairing while the runner was already polling called start(), which saw
    the live thread and returned -- so the loop kept using the PREVIOUS (by then
    deleted) token and the machine stayed offline with 401s, which is the exact
    thing a re-pair is supposed to cure. restart() must end the old loop and
    begin a new one on the reloaded token, and the two loops must not share a
    stop flag or ending one would disturb the other.

No network here: run_loop is stubbed with a fake that records the token it was
handed and blocks on its own stop event, so the threading contract is what's
under test.
"""
from __future__ import annotations

import threading
import time
from pathlib import Path

import runner.config as rcfg
from runner.supervisor import Supervisor


def _write_cfg(path: Path, token: str) -> None:
    rcfg.save(path, rcfg.RunnerConfig(
        server_url="http://example.invalid", runner_id="r", runner_token=token))


def test_restart_replaces_the_loop_with_the_new_token(tmp_path, monkeypatch):
    cfg_path = tmp_path / "runner_config.json"
    _write_cfg(cfg_path, "TOKEN_A")

    calls: list[tuple[str, threading.Event]] = []
    started = threading.Event()

    def fake_run_loop(cfg, once=False, on_state=None, stop=None):
        calls.append((cfg.runner_token, stop))
        started.set()
        while not stop.is_set():
            time.sleep(0.005)

    monkeypatch.setattr("runner.__main__.run_loop", fake_run_loop)

    sup = Supervisor(cfg_path)
    sup.start()
    assert started.wait(2.0), "first loop never started"
    started.clear()
    assert calls[0][0] == "TOKEN_A"
    first_stop = calls[0][1]

    # Idempotent: a second start() beside a live loop must not spawn another.
    sup.start()
    assert not started.wait(0.2), "start() spawned a second loop"

    # Re-pair: the fresh token lands on disk, then restart() must pick it up.
    _write_cfg(cfg_path, "TOKEN_B")
    sup.restart()
    assert started.wait(2.0), "restart() did not start a new loop"

    # Old loop ended; new loop runs the NEW token on its OWN stop event.
    assert first_stop.is_set(), "the old loop was not signalled to stop"
    assert calls[-1][0] == "TOKEN_B", "new loop is not using the re-paired token"
    assert calls[-1][1] is not first_stop, "new loop shares the old stop event"
    assert len(calls) == 2, "expected exactly the two loop invocations"

    sup.stop()
    time.sleep(0.05)


def test_restart_with_nothing_running_just_starts(tmp_path, monkeypatch):
    """restart() when no loop is alive behaves like a plain start()."""
    cfg_path = tmp_path / "runner_config.json"
    _write_cfg(cfg_path, "TOKEN_A")
    started = threading.Event()

    def fake_run_loop(cfg, once=False, on_state=None, stop=None):
        started.set()
        while not stop.is_set():
            time.sleep(0.005)

    monkeypatch.setattr("runner.__main__.run_loop", fake_run_loop)

    sup = Supervisor(cfg_path)
    sup.restart()
    assert started.wait(2.0), "restart() from stopped did not start a loop"
    sup.stop()
    time.sleep(0.05)


def test_start_is_a_no_op_while_unpaired(tmp_path, monkeypatch):
    """No token on disk -> no loop, state UNPAIRED."""
    called = threading.Event()
    monkeypatch.setattr(
        "runner.__main__.run_loop",
        lambda *a, **k: called.set())

    sup = Supervisor(tmp_path / "runner_config.json")   # no config written
    sup.start()
    assert not called.wait(0.2), "started a loop with no token"
    from runner.supervisor import RunnerState
    assert sup.state == RunnerState.UNPAIRED
