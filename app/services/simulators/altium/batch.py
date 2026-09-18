"""Simulate many netlists in ONE Altium session.

WHY BATCHING IS THE WHOLE GAME
    A deck costs about 33 seconds, of which roughly 30 is Altium starting up.
    Per-deck launching therefore spends ~90% of a campaign on splash screens,
    and a 20-fault campaign takes 11 minutes to do about 60 seconds of actual
    solving. Opening every deck in one session turns startup into a fixed cost
    paid once.

HOW
    Altium only runs a -R script at startup, before Application.Run, so there
    is exactly one chance to tell it anything. That one script therefore opens
    EVERY deck up front; afterwards each is brought to the front with Ctrl+Tab
    and simulated in turn, driven from Python against a live message loop.

    Each deck lives in its own directory so that its .sdf lands somewhere
    unambiguous, and so the Save As dialog is already pointing at the right
    place when it appears.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from app.services.simulators.altium import ui
from app.services.simulators.altium.driver import AltiumDriver

#: Altium opens documents by kind; a netlist is 'NSX'.
OPEN_ALL = """{ Open every deck in the batch, then return.

  This is the only code that runs inside Altium. It must not wait for
  anything: -R actions execute before Application.Run, so a script that sleeps
  here blocks the message loop it is waiting on. Python drives from outside
  once Altium is actually alive. }

Procedure Main;
Var
    L     : TStringList;
    Doc   : IServerDocument;
    Opened: Integer;
Begin
    L := TStringList.Create;
    Opened := 0;

{{OPEN_CALLS}}

    L.Add('{"ok": true, "opened": ' + IntToStr(Opened) + '}');
    L.SaveToFile('{{SENTINEL}}');
    L.Free;
End;
"""

_OPEN_ONE = """    Try
        Doc := Client.OpenDocument('NSX', '{path}');
        If Doc <> Nil Then
        Begin
            Client.ShowDocument(Doc);
            Opened := Opened + 1;
        End;
    Except
    End;
"""


@dataclass
class DeckResult:
    """What one deck did inside a batch.

    `deck_id`/`netlist` are the runner's own bookkeeping; the public contract
    (what a caller matches against) is `status`, `seconds`, `error` and
    `sdf_path`. `ran` is a declared field so the failure path -- which reads
    it on a deck that never succeeded -- always has a value to read: absent
    and failed must never look alike.
    """

    deck_id: int = 0
    netlist: Optional[Path] = None
    ran: bool = False
    status: str = "pending"
    sdf_path: Optional[Path] = None
    seconds: float = 0.0
    error: str = ""

    @property
    def ok(self) -> bool:
        return (self.ran and self.sdf_path is not None
                and self.sdf_path.exists())


@dataclass
class BatchResult:
    results: dict[int, DeckResult] = field(default_factory=dict)
    total_seconds: float = 0.0
    startup_seconds: float = 0.0
    opened: int = 0
    error: str = ""

    def get(self, fault_id: int) -> Optional[DeckResult]:
        return self.results.get(fault_id)

    @property
    def ok_count(self) -> int:
        return sum(1 for d in self.results.values() if d.ok)

    @property
    def simulate_seconds(self) -> float:
        return sum(d.seconds for d in self.results.values())


def _run_session(driver: AltiumDriver, netlists: dict[int, Path], *,
                   per_deck_timeout: float = 120.0,
                   #: A solved RLC deck renames itself within a second or two.
                   #: Waiting a minute before suspecting a lost keystroke turns
                   #: one flaky deck into two wasted minutes, so the wait is
                   #: short and the RETRY is what provides the tolerance.
                   sim_wait: float = 30.0,
                   attempts: int = 3,
                   save_timeout: float = 45.0,
                   progress: Optional[Callable[[int, int, DeckResult], None]] = None,
                   log: Optional[Callable[[str], None]] = None,
                   ) -> BatchResult:
    """Run every netlist in one Altium session, in deck-id order."""
    say = log or (lambda _msg: None)
    result = BatchResult()
    # ABSOLUTE paths, always. The paths are baked into a script Altium runs
    # from its OWN working directory, so a relative path silently opens
    # nothing: no document ever appears, and every deck fails without a
    # single line saying why.
    netlists = {k: Path(v).resolve() for k, v in netlists.items()}
    order = sorted(netlists)
    for deck_id in order:
        result.results[deck_id] = DeckResult(deck_id, Path(netlists[deck_id]))

    if not order:
        result.error = "no decks to run"
        return result

    opens = "".join(_OPEN_ONE.format(path=str(netlists[d])) for d in order)
    source = OPEN_ALL.replace("{{OPEN_CALLS}}", opens)

    batch_started = time.monotonic()
    ready_at: list[float] = []

    def drive(pids: set[int]) -> None:
        # Wait for ANY deck to be showing, not specifically the first.
        # The window title names only the ACTIVE document, and the document
        # left active is the LAST one opened -- so waiting for deck 0 by name
        # waits for something that will never be true until we go and select
        # it ourselves.
        if not ui.wait_for_title(pids, ".nsx", timeout=per_deck_timeout):
            result.error = ("Altium never showed a netlist -- the decks "
                            "may not have opened")
            return
        ready_at.append(time.monotonic())
        # The opened-count from the script is only read once the run
        # finishes, so report what we ASKED for rather than a field that is
        # still zero at this point and reads as "nothing opened".
        say(f"Altium ready after {ready_at[0] - batch_started:.0f}s "
            f"({len(order)} decks requested)")
        time.sleep(3.0)

        for index, deck_id in enumerate(order, start=1):
            deck = result.results[deck_id]
            started = time.monotonic()
            name = deck.netlist.name
            expected = deck.netlist.with_suffix(".sdf")
            if expected.exists():
                expected.unlink()

            # Activating and firing are retried as a UNIT. A keystroke can be
            # lost to a focus race -- anything else on the desktop can take the
            # foreground at the wrong moment -- and a lost F9 is SILENT: the
            # deck never simulates while every log line says it was told to.
            # That is exactly how a browser being automated alongside Altium
            # quietly cost one deck its result.
            for _attempt in range(attempts):
                if not ui.activate_document(pids, name):
                    deck.error = f"could not bring {name} to the front"
                    continue

                hwnd = ui.main_window(pids) or 0
                if not ui.ensure_foreground(hwnd):
                    deck.error = ("Altium would not come to the foreground; "
                                  "another window is holding focus")
                    continue

                # Re-read the active document AFTER taking the foreground.
                # Activation and focus are separate operations and the second
                # can disturb the first; F9 lands on whatever is actually in
                # front, so that is what has to be checked -- not what we
                # asked for a moment ago.
                active = ui.active_document(pids)
                if name.lower() not in active.lower():
                    deck.error = (f"wrong document in front: expected {name}, "
                                  f"found {active!r}")
                    time.sleep(1.0)
                    continue

                deck.error = ""
                ui.press(ui.VK_F9)

                # A finished run renames the document to .sdf. Nothing reaches
                # disk until it is saved, so the title is the only signal that
                # the simulation happened at all.
                if ui.wait_for_title(pids, expected.name,
                                     timeout=sim_wait):
                    deck.ran = True
                    break
                blocking = ui.dialogs(pids)
                deck.error = (f"no results; dialogs={blocking}" if blocking
                              else "simulation produced no results document")
                if blocking:
                    break                   # a dialog will not clear itself
                say(f"  deck {deck_id}: no response to F9 "
                    f"(active={ui.active_document(pids)!r}), retrying")
                time.sleep(1.5)

            if not deck.ran:
                deck.status = "failed"
                deck.seconds = time.monotonic() - started
                say(f"  deck {deck_id}: {deck.error}")
                if progress:
                    progress(index, len(order), deck)
                continue

            time.sleep(1.0)
            ui.ensure_foreground(ui.main_window(pids) or 0)
            ui.press_ctrl(ui.VK_S)

            # Saving is two keystrokes that can each be lost: Ctrl+S, then
            # Enter on the "Save [x.sdf] As..." box it raises. Both are
            # re-sent if nothing happens, and the DIALOG -- not the main
            # window -- is the thing that must hold focus for Enter to reach
            # its default button.
            deadline = time.monotonic() + save_timeout
            dismissed = 0
            last_ctrl_s = time.monotonic()
            seen_dialog = ""
            while time.monotonic() < deadline:
                if expected.exists() and expected.stat().st_size > 0:
                    deck.sdf_path = expected
                    break

                handles = ui.dialog_handles(pids)
                known = [(h, t) for h, t in handles
                         if t.lower().startswith("save ")
                         or "confirm" in t.lower()
                         or "already exists" in t.lower()]
                if known and dismissed < 6:
                    dlg_hwnd, dlg_title = known[0]
                    seen_dialog = dlg_title
                    ui.ensure_foreground(dlg_hwnd, attempts=4, pause=0.4)
                    ui.press(ui.VK_RETURN)
                    dismissed += 1
                    time.sleep(1.2)
                    continue
                if handles and not known:
                    deck.error = (f"save blocked by an unrecognised dialog: "
                                  f"{[t for _, t in handles]}")
                    break
                if not handles and time.monotonic() - last_ctrl_s > 6.0:
                    # No dialog and no file: the Ctrl+S never landed. Take the
                    # foreground properly and send it again rather than
                    # waiting out the timeout for a keystroke that was lost.
                    ui.ensure_foreground(ui.main_window(pids) or 0)
                    ui.press_ctrl(ui.VK_S)
                    last_ctrl_s = time.monotonic()
                time.sleep(0.4)

            if deck.sdf_path is None and not deck.error:
                deck.error = (
                    "simulation ran but the .sdf was never written"
                    + (f" (last dialog: {seen_dialog!r})" if seen_dialog else
                       " and no save dialog ever appeared"))

            deck.status = "ok" if deck.ok else "failed"
            deck.seconds = time.monotonic() - started
            say(f"  deck {deck_id}: {'ok' if deck.ok else deck.error} "
                f"({deck.seconds:.1f}s)")
            if progress:
                progress(index, len(order), deck)

    run = driver.run_script(
        "batch", source, proc="Main",
        timeout=per_deck_timeout + 120,
        linger=per_deck_timeout * len(order) + save_timeout * len(order) + 120,
        after_trigger=drive,
        done_when=lambda: all(d.ok or d.error for d in result.results.values()),
    )
    result.opened = int(run.sentinel.get("opened") or 0)
    if run.dialogs:
        say(f"Altium had dialog(s) up: {run.dialogs}")
        if not result.error:
            result.error = f"blocked by Altium dialog: {run.dialogs}"
        for deck in result.results.values():
            if not deck.ok and not deck.error:
                deck.error = f"blocked by Altium dialog: {run.dialogs}"
    if run.timed_out and not result.error:
        result.error = ("Altium never finished opening the decks"
                        + (f"; dialogs: {run.dialogs}" if run.dialogs else ""))
    result.total_seconds = time.monotonic() - batch_started
    result.startup_seconds = (ready_at[0] - batch_started) if ready_at else 0.0
    if not run.sentinel and not result.error:
        result.error = "Altium did not report opening the decks"
    return result


def simulate_batch(driver: AltiumDriver, netlists: dict[int, Path], *,
                   retry_rounds: int = 1,
                   progress: Optional[Callable[[int, int, DeckResult], None]] = None,
                   log: Optional[Callable[[str], None]] = None,
                   **kwargs) -> BatchResult:
    """Run every netlist, retrying stragglers in a FRESH Altium session.

    WHY A RETRY ROUND RATHER THAN A MORE RELIABLE FIRST PASS
        Driving Altium means synthesising keystrokes at a GUI, and roughly one
        deck in seven loses one -- a different deck each time, with no pattern
        to fix. Verifying focus and re-sending within a session helps but does
        not close it, because a session can also get into a state where the
        document simply stops responding to F9.

        Starting a clean session for the few that failed does close it, and
        costs only Altium's startup for a handful of decks rather than for all
        of them. A campaign that silently drops a fault is far worse than one
        that takes another twenty seconds: a missing deck is an unmeasured
        fault, and an unmeasured fault must never be quietly counted as
        anything at all.
    """
    say = log or (lambda _m: None)
    result = _run_session(driver, netlists, progress=progress, log=log, **kwargs)

    for round_no in range(1, retry_rounds + 1):
        failed = {d: netlists[d] for d, deck in result.results.items()
                  if not deck.ok}
        if not failed:
            break
        say(f"retry round {round_no}: {len(failed)} deck(s) in a fresh "
            f"Altium session -> {sorted(failed)}")
        retry = _run_session(driver, failed, progress=progress, log=log,
                             **kwargs)
        for deck_id, deck in retry.results.items():
            # Only ever replace a failure with a success. A retry that also
            # fails must not overwrite the first attempt's error message with
            # its own, or the report loses the original diagnosis.
            if deck.ok:
                result.results[deck_id] = deck
        result.total_seconds += retry.total_seconds

    return result
