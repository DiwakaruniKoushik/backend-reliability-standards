"""Drive Altium's UI when the scripting system will not do the job.

WHY THIS EXISTS
    Altium registers its simulation commands at run time, so the process name
    behind "Simulate > Run Simulation" cannot be read out of the install and
    cannot be discovered by trying: neither Client.SendMessage nor RunProcess
    reports an unknown process, so a wrong name and a right-name-that-did-
    nothing are indistinguishable. Thirteen candidates across two sweeps
    produced no output and no information.

    The keyboard shortcut, by contrast, is documented: Altium's own KB says to
    open the .nsx and "run simulation from menu command Simulate > Run
    Simulation (or just press F9)". F9 is a fact about the product rather than
    a guess about its internals, so that is what this drives.

    This is the least pleasant part of the prototype and the first thing that
    should be replaced if a real process name ever turns up.
"""
from __future__ import annotations

import ctypes
import sys
import time
from typing import Optional

#: THIS MODULE MUST IMPORT ON LINUX.
#:
#: Altium only runs on Windows, but the registry imports every plugin at module
#: load so it can list what exists, and the service itself deploys to a Linux
#: container. `ctypes.wintypes` raises on import there and `ctypes.windll` does
#: not exist at all -- which took the whole deployed API down with a 502, since
#: a service that cannot import cannot answer anything, CORS preflight included.
#:
#: So the bindings are bound only on Windows. Everywhere else this module
#: imports cleanly and every function that needs a window raises a clear error
#: if it is ever called -- which it will not be, because discovery finds no
#: Altium and dispatch never selects it.
_IS_WINDOWS = sys.platform == "win32"

if _IS_WINDOWS:
    import ctypes.wintypes as wt

    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
else:                                                    # pragma: no cover
    wt = None
    WNDENUMPROC = None

    class _Unavailable:
        """Fails loudly if Windows-only UI automation is somehow reached."""

        def __getattr__(self, name: str):
            raise RuntimeError(
                f"Altium is driven through the Windows UI ({name}), which is "
                f"not available on {sys.platform}. Run this campaign on a "
                "paired Windows machine that has Altium installed."
            )

    user32 = kernel32 = _Unavailable()

VK_F9 = 0x78
VK_S = 0x53
VK_TAB = 0x09
VK_CONTROL = 0x11
VK_RETURN = 0x0D
KEYEVENTF_KEYUP = 0x0002


def _title(hwnd) -> str:
    n = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def top_windows(pids: set[int]) -> list[tuple[int, str]]:
    """Visible top-level windows belonging to the given processes."""
    out: list[tuple[int, str]] = []

    def cb(hwnd, _):
        pid = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value in pids and user32.IsWindowVisible(hwnd):
            out.append((hwnd, _title(hwnd)))
        return True

    user32.EnumWindows(WNDENUMPROC(cb), 0)
    return out


def main_window(pids: set[int]) -> Optional[int]:
    """Altium's main frame, identified by its title.

    A modal dialog is also a visible top-level window of the same process, so
    picking "the first visible window" would happily send F9 to an error box.
    The main frame is the one whose title names the product.
    """
    for hwnd, title in top_windows(pids):
        if "Altium Designer" in title:
            return hwnd
    return None


def dialog_handles(pids: set[int]) -> list[tuple[int, str]]:
    """(hwnd, title) for visible windows that are not the main frame."""
    return [(h, t) for h, t in top_windows(pids)
            if t and "Altium Designer" not in t]


def dialogs(pids: set[int]) -> list[str]:
    """Titles of visible windows that are NOT the main frame.

    Anything here is blocking the scripting engine and is the real reason a run
    "hung"; naming it turns a timeout into a diagnosis.
    """
    return [t for _, t in top_windows(pids)
            if t and "Altium Designer" not in t]


def focus(hwnd: int) -> bool:
    """Bring a window to the foreground.

    Windows refuses SetForegroundWindow to a process that does not own the
    current foreground, unless the calling thread is attached to the target's
    input queue -- which is what the AttachThreadInput dance is for. Without
    it, synthesized keystrokes land in whatever the user was doing instead.
    """
    if not hwnd:
        return False
    try:
        fg = user32.GetForegroundWindow()
        target_thread = user32.GetWindowThreadProcessId(hwnd, None)
        current_thread = kernel32.GetCurrentThreadId()
        fg_thread = user32.GetWindowThreadProcessId(fg, None) if fg else 0

        for t in {target_thread, fg_thread} - {0, current_thread}:
            user32.AttachThreadInput(current_thread, t, True)
        user32.ShowWindow(hwnd, 9)              # SW_RESTORE
        user32.BringWindowToTop(hwnd)
        ok = bool(user32.SetForegroundWindow(hwnd))
        for t in {target_thread, fg_thread} - {0, current_thread}:
            user32.AttachThreadInput(current_thread, t, False)
        return ok
    except Exception:                                            # noqa: BLE001
        return False


def foreground() -> int:
    """The window currently receiving keyboard input."""
    return int(user32.GetForegroundWindow() or 0)


def ensure_foreground(hwnd: int, attempts: int = 6,
                      pause: float = 0.6) -> bool:
    """Focus a window and VERIFY it took, retrying if not.

    SetForegroundWindow is advisory: Windows can refuse it outright, and it
    loses races against whatever else is being driven on the desktop. Firing
    F9 without checking sends the keystroke to whichever window actually has
    focus -- during development that was a browser, and the deck simply never
    simulated while every log line claimed it had been told to.

    So the check is not optional. A keystroke aimed at the wrong window is
    silent, and silence here reads as "this fault had no effect".
    """
    if not hwnd:
        return False
    for _ in range(attempts):
        if foreground() == hwnd:
            return True
        focus(hwnd)
        time.sleep(pause)
    return foreground() == hwnd


def press(vk: int = VK_F9) -> None:
    """Synthesize a real keypress into the foreground window.

    keybd_event rather than PostMessage: F9 is an ACCELERATOR, dispatched by
    TranslateAccelerator against the application's own message queue. A posted
    WM_KEYDOWN bypasses that path and is simply swallowed.
    """
    user32.keybd_event(vk, 0, 0, 0)
    time.sleep(0.05)
    user32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)


def press_ctrl(vk: int) -> None:
    """Ctrl+<key>, with the modifier released even if the key press throws.

    Leaving Ctrl logically down would poison every keystroke the user makes
    afterwards, on their own desktop, until they happened to press it again.
    """
    user32.keybd_event(VK_CONTROL, 0, 0, 0)
    try:
        time.sleep(0.03)
        user32.keybd_event(vk, 0, 0, 0)
        time.sleep(0.05)
        user32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)
    finally:
        time.sleep(0.03)
        user32.keybd_event(VK_CONTROL, 0, KEYEVENTF_KEYUP, 0)


def active_document(pids: set[int]) -> str:
    """The document Altium currently has in front.

    Altium puts the active document's name at the head of the main window
    title, so the title IS the answer to "what am I about to send a keystroke
    to" -- which is the only question that matters before pressing F9.
    """
    for _, title in top_windows(pids):
        if "Altium Designer" in title:
            return title.split(" - Altium Designer")[0].strip().rstrip("*").strip()
    return ""


def activate_document(pids: set[int], needle: str,
                      max_cycles: int = 40) -> bool:
    """Bring the open document whose name contains `needle` to the front.

    Ctrl+Tab cycles the MDI children. This is how a batch visits deck after
    deck inside ONE Altium session: the alternative is restarting Altium per
    deck, and startup is about thirty of the thirty-three seconds a deck costs.

    Cycling is bounded and verified after every step rather than counted
    blindly, because each simulation ADDS a document (its .sdf), so the number
    of tabs to traverse grows as the batch proceeds and any fixed count would
    drift out of step.
    """
    hwnd = main_window(pids)
    if not hwnd:
        return False
    needle = needle.lower()
    if needle in active_document(pids).lower():
        return True
    focus(hwnd)
    for _ in range(max_cycles):
        press_ctrl(VK_TAB)
        time.sleep(0.35)
        if needle in active_document(pids).lower():
            return True
    return False


def wait_for_title(pids: set[int], needle: str, timeout: float = 60.0,
                   poll: float = 0.5) -> Optional[str]:
    """Wait until some visible window's title contains `needle`.

    Altium reports progress by RENAMING the active document, so the title is
    the most reliable completion signal available -- more reliable than the
    filesystem, which stays empty while a result document sits unsaved.
    """
    deadline = time.monotonic() + timeout
    needle = needle.lower()
    while time.monotonic() < deadline:
        for _, title in top_windows(pids):
            if title and needle in title.lower():
                return title
        time.sleep(poll)
    return None


def dialog_text(hwnd: int) -> str:
    """Best-effort text of a dialog: its title plus every child control's text.

    A blocked run is only diagnosable if the dialog's MESSAGE is captured, not
    just its title -- Altium titles its errors plain "Error", which says
    nothing about which file or what went wrong.
    """
    parts: list[str] = []
    title = _title(hwnd)
    if title:
        parts.append(title)

    def cb(child, _):
        text = _title(child).strip()
        if text and text not in parts:
            parts.append(text)
        return True

    user32.EnumChildWindows(hwnd, WNDENUMPROC(cb), 0)
    return " | ".join(parts)
