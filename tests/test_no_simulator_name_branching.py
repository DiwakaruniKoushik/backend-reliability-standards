# tests/test_no_simulator_name_branching.py
"""No code outside the registry and the plugin modules may branch on a
simulator's name (spec 5.4).

Without this test such comparisons accumulate in services, routes and
components, and adding the third simulator stops being a plugin change.
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

#: The only places allowed to name a simulator.
ALLOWED = {
    Path("app/services/simulators/registry.py"),
    Path("app/services/simulators/ltspice.py"),
    Path("app/services/simulators/dialects/ltspice_dialect.py"),
}

#: A comparison against a literal simulator name, in any of the shapes it
#: tends to take. Matching the NAMES rather than a keyword catches the ones
#: spelled as dict lookups and membership tests too.
_NAMES = r'"(?:ltspice|altium|ngspice)"|\'(?:ltspice|altium|ngspice)\''
_BRANCH = re.compile(
    rf"(?:==|!=|\bin\b|\bis\b)\s*(?:\[|\{{|\()?\s*(?:{_NAMES})", re.I)


def _python_files():
    for path in (ROOT / "app").rglob("*.py"):
        rel = path.relative_to(ROOT)
        if "__pycache__" in rel.parts or rel in ALLOWED:
            continue
        yield rel, path.read_text(encoding="utf-8", errors="replace")


def test_no_module_branches_on_a_simulator_name():
    offenders: list[str] = []
    for rel, text in _python_files():
        for n, line in enumerate(text.split("\n"), start=1):
            if line.lstrip().startswith("#"):
                continue
            if _BRANCH.search(line):
                offenders.append(f"{rel}:{n}: {line.strip()}")
    assert not offenders, (
        "Simulator names must not be compared outside the registry and plugin "
        "modules -- add a capability or a Dialect method instead:\n  "
        + "\n  ".join(offenders)
    )
