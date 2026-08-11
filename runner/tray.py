"""pystray adapter — icon, menu and their bindings.

Intentionally thin: everything decidable lives in supervisor.py and pairing.py,
which are testable without a display.
"""
from __future__ import annotations

import logging
import os
import subprocess
import sys
from pathlib import Path

import pystray

from runner import icons, logsetup, paths, startup
from runner.supervisor import Supervisor

log = logging.getLogger(logsetup.LOGGER_NAME)

APP_TITLE = "SLIKWORKS Runner"
_CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


class TrayApp:
    def __init__(self, cfg_path=None):
        self.cfg_path = Path(cfg_path) if cfg_path else paths.default_config_path()
        self.sup = Supervisor(self.cfg_path, on_change=self._on_state)
        self.icon = None

    # -- menu -----------------------------------------------------------------

    def _is_paired(self) -> bool:
        cfg = self.sup.reload_config()
        return cfg is not None and bool(cfg.runner_token)

    def _server_url(self) -> str:
        cfg = self.sup.reload_config()
        return cfg.server_url if cfg else ""

    def build_menu(self) -> pystray.Menu:
        pair_label = "Re-pair…" if self._is_paired() else "Pair…"
        return pystray.Menu(
            pystray.MenuItem(self.sup.status_text(), None, enabled=False),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(pair_label, self._on_pair),
            pystray.MenuItem("Open SLIKWORKS in browser", self._on_open_web,
                             enabled=bool(self._server_url())),
            pystray.MenuItem("Start when I sign in", self._on_toggle_startup,
                             checked=lambda _i: startup.shortcut_path().exists()),
            pystray.MenuItem("View log", self._on_view_log),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit", self._on_quit),
        )

    # -- callbacks ------------------------------------------------------------

    def _on_state(self, state: str, detail: str) -> None:
        if self.icon is None:
            return
        self.icon.icon = icons.make(state)
        self.icon.title = f"{APP_TITLE} — {self.sup.status_text()}"
        self.icon.update_menu()

    def _on_pair(self) -> None:
        """Spawn the dialog as a CHILD PROCESS.

        Tk and pystray each expect to own the main thread, and sharing one on
        Windows hangs the whole application.
        """
        cmd = ([sys.executable, "--pair-dialog"] if getattr(sys, "frozen", False)
               else [sys.executable, "-m", "runner", "--pair-dialog"])
        cmd += ["--config", str(self.cfg_path)]
        try:
            rc = subprocess.run(cmd, creationflags=_CREATE_NO_WINDOW).returncode
        except Exception:                                        # noqa: BLE001
            log.exception("could not launch the pairing dialog")
            return
        if rc == 0:
            # restart(), not start(): a loop may already be running with the
            # PREVIOUS token (a re-pair after the old machine was deleted), and
            # start() would see it alive and never pick up the new token.
            log.info("paired; restarting the poll loop with the new token")
            self.sup.restart()
        self._on_state(self.sup.state, self.sup.detail)

    def _on_open_web(self) -> None:
        import webbrowser

        url = self._server_url()
        if url:
            webbrowser.open(url)

    def _on_toggle_startup(self) -> None:
        if startup.shortcut_path().exists():
            startup.remove()
        else:
            startup.install()

    def _on_view_log(self) -> None:
        p = logsetup.log_path()
        if p.exists():
            os.startfile(p)                                      # noqa: S606

    def _on_quit(self) -> None:
        self.sup.stop()
        if self.icon is not None:
            self.icon.stop()

    # -- lifecycle ------------------------------------------------------------

    def run(self) -> int:
        self.icon = pystray.Icon(
            "slikworks_runner",
            icons.make(self.sup.state),
            f"{APP_TITLE} — {self.sup.status_text()}",
            menu=self.build_menu(),
        )
        self.icon.run(setup=self._setup)
        return 0

    def _setup(self, icon) -> None:
        """Runs once the icon exists.

        Starting the supervisor HERE rather than in run() matters: a state
        change fired before the icon is constructed would have nowhere to paint
        and _on_state would silently drop it.
        """
        icon.visible = True
        if self._is_paired():
            self.sup.start()
        else:
            self._on_pair()
