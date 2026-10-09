"""`python -m runner` -- pair once, then serve campaigns.

First run prompts for the server URL and a pairing code from the web UI. After
that it long-polls for jobs, runs each on local LTspice, and posts the
measurements back.
"""
from __future__ import annotations

import argparse
import logging
import socket
import sys
import time
from pathlib import Path

from runner import (
    RUNNER_VERSION,
    config as rcfg,
    discovery,
    logsetup,
    pairing,
    paths,
    server_url,
    singleton,
)
from runner.client import RunnerClient
from runner.jobrunner import execute_job

log = logging.getLogger(logsetup.LOGGER_NAME)


def capabilities(cfg=None) -> dict:
    """What this machine advertises at pairing.

    `simulators` is what the server gates dispatch on -- a job is only offered
    to a machine that has the tool it needs, so the failure is reported before a
    campaign starts rather than after it has been queued. A machine with neither
    tool advertises an empty map and is simply never dispatched to.

    Delegates rather than rebuilding the payload: this module and pairing.py
    each had their own copy, they drifted, and the installed runner (which only
    ever uses pairing.py's) advertised the wrong thing for a whole release.
    """
    return pairing.build_capabilities(cfg)


def _can_prompt() -> bool:
    """Whether there is a console to ask questions on.

    A frozen build is windowless: stdin is closed, so input() raises EOFError
    and PyInstaller shows a raw traceback dialog. That is a crash the user
    cannot act on, in place of the pairing window they needed.
    """
    if paths.is_frozen():
        return False
    try:
        return sys.stdin is not None and sys.stdin.readable()
    except Exception:                                            # noqa: BLE001
        return False


def pair_interactive(cfg_path: Path) -> rcfg.RunnerConfig:
    if not _can_prompt():
        # No console to type into -- show the window instead of failing.
        from runner import pairdialog

        if pairdialog.run(cfg_path) != 0:
            raise SystemExit("pairing was cancelled")
        cfg = rcfg.load(cfg_path)
        if cfg is None or not cfg.runner_token:
            raise SystemExit("pairing did not complete")
        return cfg

    default = server_url.default_server_url()
    server = input(f"SLIKWORKS server URL [{default}]: ").strip() or default
    code = input("Pairing code: ").strip().upper()

    probe = rcfg.RunnerConfig(server_url=server, runner_id="", runner_token="")
    caps = capabilities(probe)
    if not caps["simulators"]:
        # Pairing with no simulator at all is allowed so the machine is at least
        # registered and visible in the UI, but it will never be dispatched to.
        print("warning: no simulator was found on this machine; it will be "
              "paired but never sent work until one is installed",
              file=sys.stderr)

    got = RunnerClient(server).pair(code, socket.gethostname(), caps)
    # Pin the default simulator's executable only when it is really installed.
    # This line previously read `ltspice_path=exe` against a name this function
    # never defines -- a NameError that would have aborted console pairing the
    # moment anyone used it.
    ltspice_path = None
    if discovery.DEFAULT_SIMULATOR in caps["simulators"]:
        try:
            ltspice_path = str(discovery.resolve(probe, discovery.DEFAULT_SIMULATOR))
        except discovery.SimulatorMissing:
            ltspice_path = None
    cfg = rcfg.RunnerConfig(
        server_url=server,
        runner_id=got["runnerId"],
        runner_token=got["runnerToken"],
        ltspice_path=ltspice_path,
        work_dir=str(paths.default_work_dir()),
    )
    rcfg.save(cfg_path, cfg)
    print(f"paired as {cfg.runner_id} -- config saved to {cfg_path}")
    return cfg


def run_loop(cfg: rcfg.RunnerConfig, once: bool = False, on_state=None,
             stop=None) -> None:
    """Poll for jobs and execute them.

    `once` handles at most one poll, which is what the tests drive.
    `on_state(state, detail)` lets the tray paint its icon; console mode passes
    None and behaves exactly as before.
    `stop` is a threading.Event: checked between polls so the tray's Exit and a
    test's teardown can end the loop without killing the process mid-campaign.
    """
    def emit(state, detail=""):
        if on_state is not None:
            on_state(state, detail)

    def stopping() -> bool:
        return stop is not None and stop.is_set()

    client = RunnerClient(cfg.server_url, cfg.runner_token, cfg.timeout)
    work_root = Path(cfg.work_dir or paths.default_work_dir())
    backoff = 2.0
    emit("connecting")

    while not stopping():
        try:
            job = client.poll(cfg.poll_wait)
            backoff = 2.0
            if job is None:
                emit("idle")
                if once:
                    return
                continue

            job_id = job["jobId"]
            total = len(job.get("decks") or [])
            log.info("job %s: %d deck(s)", job_id, total)
            emit("running", job_id[:8])
            try:
                # The job names the simulator it needs; the server only offers a
                # job to a machine that advertised it, so a miss here is a bug
                # in dispatch rather than a normal condition.
                simulator = job.get("simulator") or discovery.DEFAULT_SIMULATOR
                exe = discovery.resolve(cfg, simulator)
                rows = execute_job(
                    job, exe, work_root, simulator=simulator,
                    on_progress=lambda done, tot: client.progress(job_id, done, tot))
                # Read once: on Windows it can start a PowerShell process.
                sim_version = discovery.version_of(simulator, exe)
                client.result(job_id, {
                    "results": rows,
                    "simulator": simulator,
                    "simulatorVersion": sim_version,
                    # Deprecated, kept for a server from before the map existed.
                    "ltspiceVersion": sim_version,
                    "agentVersion": RUNNER_VERSION,
                    "hostname": socket.gethostname(),
                })
                log.info("job %s: reported %d result(s)", job_id, len(rows))
            except Exception as exc:                             # noqa: BLE001
                # Report and keep serving. A job this machine cannot run must
                # not take the runner down with it.
                log.exception("job %s failed", job_id)
                client.fail(job_id, f"{type(exc).__name__}: {exc}")
            emit("idle")
            if once:
                return

        except Exception as exc:                                 # noqa: BLE001
            # Transport-level: server down, network dropped, laptop asleep.
            # Logged EVERY time with its real cause -- once backoff caps out,
            # every further failure looks identical to the state observer, which
            # de-duplicates them, and a windowless build would otherwise fall
            # silent exactly when it most needs to say what is wrong.
            log.warning("connection error: %s; retrying in %.0f s", exc, backoff)
            emit("offline", f"retrying in {backoff:.0f} s")
            if once:
                return
            # Wait on the stop event rather than sleeping, so shutting down does
            # not have to sit through a 60 s backoff.
            if stop is not None:
                stop.wait(backoff)
            else:
                time.sleep(backoff)
            backoff = min(backoff * 2, 60.0)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser("runner", description="SLIKWORKS simulation runner")
    ap.add_argument("--config", default=None,
                    help=r"config file (default: %%LOCALAPPDATA%%\SlikworksRunner\runner_config.json)")
    ap.add_argument("--once", action="store_true",
                    help="handle at most one poll then exit")
    ap.add_argument("--console", action="store_true",
                    help="log to the terminal as well as the log file")
    ap.add_argument("--tray", action="store_true",
                    help="run as a background tray application (default when frozen)")
    ap.add_argument("--pair-dialog", action="store_true",
                    help="show the pairing dialog and exit (used by the tray)")
    ap.add_argument("--install-startup", action="store_true",
                    help="run this runner automatically at sign-in, then exit")
    ap.add_argument("--remove-startup", action="store_true",
                    help="stop running automatically at sign-in, then exit")
    args = ap.parse_args(argv)

    logsetup.configure(console=args.console or not paths.is_frozen())

    if args.install_startup or args.remove_startup:
        from runner import startup
        if args.install_startup:
            print(f"startup shortcut created: {startup.install()}")
        else:
            print("startup shortcut removed" if startup.remove()
                  else "no startup shortcut")
        return 0

    if args.pair_dialog:
        from runner import pairdialog
        return pairdialog.run(args.config)

    # A frozen build has no console, so the tray is the only sensible default.
    if args.tray or (paths.is_frozen() and not args.console):
        with singleton.SingleInstance() as only:
            if not only.acquired:
                log.info("another instance is already running; exiting")
                _notify_already_running()
                return 0
            from runner.tray import TrayApp
            return TrayApp(args.config).run()

    cfg_path = Path(args.config) if args.config else paths.default_config_path()
    cfg = rcfg.load(cfg_path)
    if cfg is None or not cfg.runner_token:
        cfg = pair_interactive(cfg_path)
    print(f"runner {cfg.runner_id} polling {cfg.server_url} ...")
    run_loop(cfg, once=args.once)
    return 0


def guarded_main(argv=None) -> int:
    """main(), but a crash reaches the user as a sentence rather than a stack.

    A windowless build has nowhere to print, so PyInstaller pops its own
    unhandled-exception dialog full of file paths and line numbers -- which
    tells an engineer nothing they can act on and loses the traceback the
    moment they close it. This logs the real thing to the log file and shows
    them where to find it.
    """
    try:
        return main(argv)
    except SystemExit:
        raise
    except Exception as exc:                                     # noqa: BLE001
        try:
            log.exception("runner failed to start")
        except Exception:                                        # noqa: BLE001
            pass
        _message_box(
            f"The SLIKWORKS runner could not start.\n\n{type(exc).__name__}: {exc}"
            f"\n\nDetails were written to:\n{logsetup.log_path()}",
            icon=0x10)
        return 1


def _message_box(text: str, icon: int = 0x40) -> None:
    try:
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, text, "SLIKWORKS Runner", icon)
    except Exception:                                            # noqa: BLE001
        print(text, file=sys.stderr)


def _notify_already_running() -> None:
    """Say why a second launch did nothing, without a console to say it in."""
    _message_box("The SLIKWORKS runner is already running.\n\n"
                 "Look for its icon in the notification area.")


if __name__ == "__main__":
    raise SystemExit(guarded_main())
