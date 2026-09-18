"""What can be asserted about the Altium driver without opening Altium.

Everything that actually drives the GUI is exercised by the end-to-end test in
task 10; this file guards the parts that must not break silently -- discovery,
and the command line, which is where the hardest-won bug lives.
"""
from __future__ import annotations

from pathlib import Path

from app.services.simulators.altium.driver import AltiumDriver, find_altium


def test_discovery_returns_a_path_or_none_without_raising():
    got = find_altium()
    assert got is None or Path(got).exists()


def test_the_work_root_is_resolved_absolute(tmp_path):
    """A relative script path made Altium report 'cannot open file'. The fix was
    resolving it; this pins that so it cannot regress."""
    d = AltiumDriver("X:/fake/X2.exe", work_root=Path("relative/dir"))
    assert Path(d.work_root).is_absolute()


def test_the_run_command_is_one_string_not_an_argv_list():
    """subprocess.list2cmdline escapes the quotes inside
    -RScriptingSystem:RunScriptFile(FileName="...") as \\" and Altium then
    ignores the whole -R argument, launching an empty IDE. The command must be
    passed as ONE pre-quoted string."""
    d = AltiumDriver("X:/fake/X2.exe", work_root=Path("."))
    cmd = d.build_command(Path("X:/fake/script.pas"), "Main")
    assert isinstance(cmd, str)
    assert '\\"' not in cmd
    assert "RunScriptFile" in cmd
