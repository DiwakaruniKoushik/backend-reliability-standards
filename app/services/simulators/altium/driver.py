"""Drive Altium Designer from Python via its scripting system.

Altium has no headless mode. The ONLY batch entry point is:

    X2.EXE -RScriptingSystem:RunScript(ProjectName="<x.PrjScr>"|ProcName="<f.pas>Proc")

which boots the full GUI, runs the script, and (if the script says so) quits.
Two consequences shape everything in this module:

  * RunScript propagates NO exit code. A script that crashed and a script that
    succeeded both leave X2.EXE exiting 0, so completion is detected by the
    script writing a SENTINEL file as its last act. No sentinel means failure,
    whatever the process said.
  * RunScript accepts no user parameters beyond ProjectName/ProcName, so every
    path a script needs is BAKED INTO the generated source at launch time. The
    script is generated per run into its own directory; nothing is shared or
    reused between runs.
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

#: THIS MODULE MUST IMPORT ON LINUX -- see the same heading in ui.py.
#:
#: `winreg` is a Windows-only stdlib module: importing it on Linux raises
#: ModuleNotFoundError, and because the registry imports every plugin at load
#: time to list what exists, that took the deployed API down. It is needed by
#: exactly one function, so it is imported there rather than here.
_IS_WINDOWS = sys.platform == "win32"

_CREATE_NO_WINDOW = 0x08000000

#: Bounds the whole invocation, not the simulation inside it. Altium can sit on
#: a splash screen or a licence check for a long time on a cold start.
DEFAULT_TIMEOUT = 300.0


class AltiumMissing(RuntimeError):
    """No Altium Designer on this machine."""


def find_altium() -> Optional[str]:
    """Locate X2.EXE.

    Prefers the DXP protocol handler in the registry, which points at the
    install Altium itself considers current -- the same entry Altium 365 Web
    uses to decide which version opens a project. Falls back to scanning
    Program Files.

    Off Windows the answer is None, not an error: Altium does not run there, so
    "no Altium on this machine" is the truth, and discovery is built to hear it.
    """
    if not _IS_WINDOWS:                                      # pragma: no cover
        return None

    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"SOFTWARE\Classes\DXP\shell\open\command") as key:
            raw = winreg.QueryValueEx(key, "")[0]
        exe = raw.split('"')[1] if raw.lstrip().startswith('"') else raw.split()[0]
        if Path(exe).exists():
            return exe
    except OSError:
        pass

    found: list[Path] = []
    for root in (r"C:\Program Files\Altium", r"C:\Program Files (x86)\Altium"):
        base = Path(root)
        if base.is_dir():
            found.extend(p for p in base.glob("*/X2.[Ee][Xx][Ee]"))
    if not found:
        return None
    return str(sorted(found, key=lambda p: p.parent.name)[-1])


@dataclass
class ScriptRun:
    """What one Altium invocation produced."""

    ok: bool
    seconds: float
    sentinel: dict = field(default_factory=dict)
    stdout: str = ""
    stderr: str = ""
    run_dir: Optional[Path] = None
    timed_out: bool = False
    #: Whether the caller's done_when() ever became true. Distinguishes "the
    #: script ran fine but the thing it triggered never landed" from "the
    #: script itself failed" -- different bugs, different fixes.
    satisfied: bool = True
    #: Text of every dialog Altium had up when the run ended. A modal box is
    #: the usual reason a run times out, and its title alone ("Error") names
    #: nothing -- this is what turns a timeout into a diagnosis.
    dialogs: list = field(default_factory=list)

    @property
    def error(self) -> str:
        if self.timed_out:
            return f"Altium did not finish within the timeout ({self.seconds:.0f}s)"
        if not self.sentinel:
            return ("Altium exited without writing a result file -- the script "
                    "never ran, or it raised before it could report")
        return str(self.sentinel.get("error") or "")


class AltiumDriver:
    def __init__(self, exe: Optional[str] = None, work_root: Optional[Path] = None):
        self.exe = exe or find_altium()
        if not self.exe:
            raise AltiumMissing(
                "Altium Designer (X2.EXE) was not found. Install it, or pass an "
                "explicit path as AltiumDriver(exe=...).")
        # ABSOLUTE, always. The generated script's path goes into the -R command
        # line, and Altium resolves a relative path against its OWN install
        # directory, not ours -- so a relative work_root makes Altium show a
        # modal "cannot open file" error, the script never runs, and the run
        # times out. A test harness passing Path("work/...") did exactly that.
        self.work_root = Path(work_root or (Path.cwd() / "work")).resolve()
        self.work_root.mkdir(parents=True, exist_ok=True)

    def _stage(self, name: str, source: str,
               subs: Optional[dict] = None) -> tuple[Path, Path, Path]:
        """Write the .pas and .PrjScr for one run.

        A FRESH directory per run: Altium caches compiled scripts against the
        script-project path, and reusing one path across edits can re-run the
        previous version of a script.
        """
        run_dir = self.work_root / f"{name}_{int(time.time() * 1000)}"
        run_dir.mkdir(parents=True, exist_ok=True)
        sentinel = run_dir / "result.json"

        text = source.replace("{{SENTINEL}}", str(sentinel))
        text = text.replace("{{RUNDIR}}", str(run_dir))
        for key, value in (subs or {}).items():
            text = text.replace("{{" + key + "}}", str(value))

        pas = run_dir / f"{name}.pas"
        pas.write_text(text, encoding="utf-8")

        prjscr = run_dir / f"{name}.PrjScr"
        prjscr.write_text(
            "[Design]\r\n"
            "Version=1.0\r\n"
            "HierarchyMode=0\r\n"
            "\r\n"
            "[Document1]\r\n"
            "DocumentPath=" + pas.name + "\r\n",
            encoding="utf-8")
        return run_dir, prjscr, sentinel

    def build_command(self, script: Path, proc: str) -> str:
        """The RunScriptFile command line, as ONE pre-quoted string.

        subprocess.list2cmdline escapes the embedded double quotes as \\" ,
        and Altium then fails to parse the -R command, boots to the Home Page
        and silently ignores it -- which looks exactly like "the script ran
        and did nothing". Extracted out of run_script so this exact string is
        reachable by a test without opening Altium.
        """
        inner = ('RunScriptFile(FileName="' + str(script) + '"|'
                 'ProcName="' + proc + '")')
        return '"' + self.exe + '" -RScriptingSystem:' + inner

    def run_script(self, name: str, source: str, proc: str = "Main",
                   timeout: float = DEFAULT_TIMEOUT,
                   subs: Optional[dict] = None,
                   mode: str = "file",
                   linger: float = 0.0,
                   done_when=None,
                   after_trigger=None) -> ScriptRun:
        """Run one DelphiScript inside Altium and wait for its sentinel.

        Waits on the SENTINEL rather than on the process: Altium often lingers
        after a script finishes (a dialog, a slow shutdown), and killing it once
        the result is on disk is both faster and safer than waiting it out.

        TRIGGER, THEN OBSERVE
            Altium executes -R command-line actions at "Execute actions from
            command line", which its own startup log places BEFORE
            Application.Run -- that is, before the message loop exists. A script
            that fires an asynchronous command and then Sleeps blocks the very
            thread that would have run it, so the command never happens and the
            run looks like a silently wrong process name.

            So a script should TRIGGER and return. `linger` keeps Altium alive
            afterwards, once the loop is running, and `done_when()` says when
            the work it triggered has actually landed -- polled here, in Python,
            where waiting is free.
        """
        run_dir, prjscr, sentinel = self._stage(name, source, subs)
        pas_name = prjscr.stem + ".pas"

        # ONE STRING, NOT AN ARGV LIST. subprocess.list2cmdline escapes the
        # embedded double quotes as \" , and Altium then fails to parse the
        # -R command, boots to the Home Page and silently ignores it -- which
        # looks exactly like "the script ran and did nothing".
        #
        # Two invocations exist. RunScriptFile takes a bare .pas and is the
        # smaller target -- no script project to be mis-parsed -- so it is the
        # default; RunScript is kept because it is the documented one.
        if mode == "file":
            cmdline = self.build_command(run_dir / pas_name, proc)
        else:
            inner = ('RunScript(ProjectName="' + str(prjscr) + '"|'
                     'ProcName="' + pas_name + ">" + proc + '")')
            cmdline = '"' + self.exe + '" -RScriptingSystem:' + inner
        (run_dir / "command.txt").write_text(cmdline, encoding="utf-8")

        # X2.EXE is a LAUNCHER: it hands off to a detached instance and exits
        # within a few seconds, so its own exit says nothing about the script.
        # Snapshot the instances that existed BEFORE we start, so afterwards we
        # can kill ours and leave any session the user already had open alone.
        before = _x2_pids()
        # X2.EXE is single-instance: with Altium already running, this launch
        # hands the script to THAT instance -- including one stuck behind a
        # modal error from an earlier run -- and nothing this run starts can be
        # killed to clear it. Record it so a hang here is explainable.
        preexisting = sorted(before)

        started = time.monotonic()
        handle = subprocess.Popen(cmdline, cwd=str(run_dir),
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  creationflags=_CREATE_NO_WINDOW)
        timed_out = False
        seen_altium = bool(before)
        while True:
            if sentinel.exists():
                time.sleep(0.4)          # let the script finish flushing
                break
            alive = _x2_pids()
            if alive:
                seen_altium = True
            elif seen_altium:
                # Altium was up and is now gone with nothing written. The
                # script raised, or a dialog was dismissed, or it crashed.
                time.sleep(1.5)
                break
            if time.monotonic() - started > timeout:
                timed_out = True
                break
            time.sleep(0.5)

        # The script has reported. Whatever it TRIGGERED is now running in a
        # message loop that only exists while Altium does, so keep it alive
        # until the work lands or the linger budget runs out.
        satisfied = done_when is None
        if not timed_out and after_trigger is not None:
            # Runs while Altium is UP and its message loop is going -- the only
            # window in which the UI can be driven or a dialog can be seen.
            try:
                after_trigger(_x2_pids() - before)
            except Exception as exc:                             # noqa: BLE001
                payload_note = f"after_trigger raised: {exc}"
                (run_dir / "after_trigger_error.txt").write_text(
                    payload_note, encoding="utf-8")
        if not timed_out and linger > 0:
            deadline = time.monotonic() + linger
            while time.monotonic() < deadline:
                if done_when is not None and done_when():
                    satisfied = True
                    break
                if not _x2_pids():
                    break
                time.sleep(0.5)
            else:
                if done_when is not None:
                    satisfied = bool(done_when())

        seconds = time.monotonic() - started
        out, err = b"", b""
        try:
            out, err = handle.communicate(timeout=5)
        except Exception:                                        # noqa: BLE001
            pass
        from . import ui as _ui          # local import: ui has no driver deps
        captured = [_ui.dialog_text(h)
                    for h, t in _ui.dialog_handles(_x2_pids())
                    if t != "StartUpWindow"]
        if captured:
            (run_dir / "dialogs.txt").write_text(
                "\n".join(captured), encoding="utf-8")
        if preexisting:
            (run_dir / "preexisting_altium.txt").write_text(
                f"Altium already running before launch: pids {preexisting}",
                encoding="utf-8")
        _kill_new(before)

        payload: dict = {}
        if sentinel.exists():
            raw = sentinel.read_text(encoding="utf-8-sig", errors="replace")
            try:
                payload = json.loads(raw)
            except Exception as exc:                             # noqa: BLE001
                payload = {"ok": False,
                           "error": "unreadable result file: " + str(exc),
                           "raw": raw[:2000]}

        return ScriptRun(
            ok=bool(payload.get("ok")) and not timed_out and satisfied,
            seconds=seconds, sentinel=payload,
            stdout=out.decode(errors="replace"),
            stderr=err.decode(errors="replace"),
            run_dir=run_dir, timed_out=timed_out, satisfied=satisfied,
            dialogs=captured)


def _x2_pids() -> set[int]:
    """PIDs of every running Altium instance."""
    pids: set[int] = set()
    try:
        out = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq X2.exe", "/NH", "/FO", "CSV"],
            capture_output=True, text=True, timeout=15,
            creationflags=_CREATE_NO_WINDOW).stdout
    except Exception:                                            # noqa: BLE001
        return pids
    for line in out.splitlines():
        parts = [p.strip('" ') for p in line.split('","')]
        if len(parts) >= 2 and parts[0].lower().startswith("x2"):
            try:
                pids.add(int(parts[1]))
            except ValueError:
                continue
    return pids


def _kill_new(before: set[int]) -> None:
    """Kill the Altium instances THIS run started, and only those.

    Killing by image name would take down a session the user already had open,
    which is both rude and a good way to lose their unsaved work. Anything that
    was running before we launched is left strictly alone.
    """
    for pid in _x2_pids() - before:
        try:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)],
                           capture_output=True, timeout=30,
                           creationflags=_CREATE_NO_WINDOW)
        except Exception:                                        # noqa: BLE001
            pass
