"""Tk pairing window.

Runs in its OWN PROCESS (see __main__ --pair-dialog). Tk and pystray both expect
to own the main thread, and mixing them on Windows hangs.

ONE FIELD, NOT TWO
    The user types a pairing code. They do not type a server address: the build
    already knows which deployment it belongs to, and asking makes them
    responsible for a detail they cannot get right. The address is shown only
    under Advanced, and only as an escape hatch for a self-hosted instance.
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from runner import pairing, paths, server_url


def run(cfg_path=None) -> int:
    """Show the dialog. Returns 0 if paired, 1 otherwise."""
    cfg_path = cfg_path or paths.default_config_path()
    result = {"code": 1}

    root = tk.Tk()
    root.title("Pair SLIKWORKS Runner")
    root.resizable(False, False)

    frm = ttk.Frame(root, padding=16)
    frm.grid(sticky="nsew")

    ttk.Label(frm, text="Connect this machine to SLIKWORKS so it can run "
                        "LTspice simulations.",
              wraplength=420).grid(column=0, row=0, columnspan=2, sticky="w",
                                   pady=(0, 4))
    ttk.Label(frm, text="Open the Machines panel in SLIKWORKS and create a "
                        "pairing code.", wraplength=420,
              foreground="#666").grid(column=0, row=1, columnspan=2, sticky="w",
                                      pady=(0, 12))

    ttk.Label(frm, text="Pairing code").grid(column=0, row=2, sticky="w")
    code = tk.StringVar()
    code_entry = ttk.Entry(frm, textvariable=code, width=24, font=("Consolas", 14))
    code_entry.grid(column=1, row=2, sticky="w", padx=(8, 0))

    autostart = tk.BooleanVar(value=True)
    ttk.Checkbutton(frm, text="Start automatically when I sign in",
                    variable=autostart).grid(
        column=1, row=3, sticky="w", padx=(8, 0), pady=(10, 0))

    # -- advanced: the server address, hidden unless asked for ----------------
    url = tk.StringVar(value=server_url.default_server_url())
    advanced = ttk.Frame(frm)
    adv_shown = {"on": False}

    ttk.Label(advanced, text="Server address").grid(column=0, row=0, sticky="w")
    ttk.Entry(advanced, textvariable=url, width=40).grid(
        column=1, row=0, sticky="ew", padx=(8, 0))
    ttk.Label(advanced, text="Only change this for a self-hosted SLIKWORKS.",
              foreground="#666").grid(column=1, row=1, sticky="w", padx=(8, 0))

    def toggle_advanced() -> None:
        adv_shown["on"] = not adv_shown["on"]
        if adv_shown["on"]:
            advanced.grid(column=0, row=5, columnspan=2, sticky="ew", pady=(10, 0))
            adv_btn.configure(text="Hide advanced")
        else:
            advanced.grid_forget()
            adv_btn.configure(text="Advanced")
        root.update_idletasks()

    adv_btn = ttk.Button(frm, text="Advanced", command=toggle_advanced,
                         width=14)
    adv_btn.grid(column=0, row=4, sticky="w", pady=(12, 0))

    status = ttk.Label(frm, text="", wraplength=420, foreground="#a33")
    status.grid(column=0, row=6, columnspan=2, sticky="w", pady=(12, 0))

    def submit() -> None:
        status.configure(text="Pairing…", foreground="#555")
        root.update_idletasks()
        got = pairing.pair(url.get(), code.get(), cfg_path, autostart.get())
        if got.ok:
            result["code"] = 0
            root.destroy()
        else:
            status.configure(text=got.message, foreground="#a33")
            # Open Advanced ONLY when the server could not be reached at all --
            # that is the one failure the address field can fix. A rejected code
            # must not send the user editing an address that was already right.
            if not adv_shown["on"] and got.message.startswith("Could not reach"):
                toggle_advanced()

    buttons = ttk.Frame(frm)
    buttons.grid(column=0, row=7, columnspan=2, sticky="e", pady=(14, 0))
    ttk.Button(buttons, text="Cancel", command=root.destroy).grid(column=0, row=0)
    ttk.Button(buttons, text="Pair", command=submit).grid(column=1, row=0,
                                                          padx=(8, 0))

    root.bind("<Return>", lambda _e: submit())
    code_entry.focus_set()
    root.mainloop()
    return result["code"]
