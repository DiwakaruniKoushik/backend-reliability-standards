# tests/test_no_simulator_name_branching.py
"""No code outside the registry and the plugin modules may name a simulator
as a string literal (spec 5.4).

The rule is "no simulator names in app/ at all", not "no comparisons". The
first version of this guard only matched a name compared with `==`/`!=`/
`in`/`is`, and it missed its own motivating offender -- a dict VALUE
(`"simulator": "LTspice"`), not a comparison. Without a rule this broad,
literal simulator names accumulate quietly in services, routes and
components, and adding a third simulator stops being a plugin change.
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

#: A simulator named as a string literal in code. Deliberately broader than a
#: comparison: the offender this guard was written for was a dict VALUE
#: (`"simulator": "LTspice"`), not an `==`, and a rule that only catches
#: comparisons would have passed it. Docstring prose naming a simulator is
#: unquoted and so is untouched.
_LITERAL = re.compile(r"""['"](?:ltspice|altium|ngspice)['"]""", re.I)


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
            if _LITERAL.search(line):
                offenders.append(f"{rel}:{n}: {line.strip()}")
    assert not offenders, (
        "Simulator names must not appear as string literals outside the "
        "registry and plugin modules -- reach for a declared capability, a "
        "Dialect method, or a registry lookup instead:\n  "
        + "\n  ".join(offenders)
    )
