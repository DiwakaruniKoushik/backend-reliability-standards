# tests/test_no_simulator_name_branching.py
"""No code outside the registry and the plugin modules may name a simulator
as a string literal (spec 5.4).

The rule is "no simulator names in app/ at all", not "no comparisons". The
first version of this guard only matched a name compared with `==`/`!=`/
`in`/`is`, and it missed its own motivating offender -- a dict VALUE
(`"simulator": "LTspice"`), not a comparison. Without a rule this broad,
literal simulator names accumulate quietly in services, routes and
components, and adding a third simulator stops being a plugin change.

Scope, deliberately:
- This scans `app/` only, not `runner/`. `runner/` is the paired-machine
  client and currently hardcodes `"ltspice"` in `pairing.py:47` and
  `__main__.py:41` -- a real, known exclusion, not an oversight. When the
  runner learns to discover more than one simulator, this scan should
  extend to cover it too.
- The check is a regex over quoted literals. A name assembled by
  concatenation (`"lt" + "spice"`) or built via an f-string bypasses it.
  This guard catches the literal-hardcoding failure mode it was written
  for; it is not a general taint check.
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
    Path("app/services/simulators/altium/engine.py"),
    Path("app/services/simulators/dialects/altium_dialect.py"),
    Path("app/services/simulators/ngspice/engine.py"),
    Path("app/services/simulators/ngspice/altium2ngspice.py"),
    #: Not a plugin, but the one place the PRE-MAP capability shape is
    #: translated. Machines paired before `simulators` existed send
    #: `{"ltspice": true, ...}` and cannot be upgraded in lockstep, so that
    #: legacy name has to be written down somewhere. Here, once, rather than
    #: wherever a reader happens to need it.
    Path("app/models/runner.py"),
}

#: A simulator named as a string literal in code. Deliberately broader than a
#: comparison: the offender this guard was written for was a dict VALUE
#: (`"simulator": "LTspice"`), not an `==`, and a rule that only catches
#: comparisons would have passed it. Docstring prose naming a simulator is
#: unquoted and so is untouched.
#:
#: The backreference matters: a plain ['"] on each end also matches
#: `"Altium's`, i.e. an opening quote and a possessive apostrophe, so ordinary
#: prose in a docstring tripped the guard. A guard that fires on English is
#: one people silence by rewording English.
_LITERAL = re.compile(r"""(['"])(?:ltspice|altium|ngspice)\1""", re.I)


def _python_files():
    for path in (ROOT / "app").rglob("*.py"):
        rel = path.relative_to(ROOT)
        if "__pycache__" in rel.parts or rel in ALLOWED:
            continue
        yield rel, path.read_text(encoding="utf-8", errors="replace")


def test_no_module_branches_on_a_simulator_name():
    offenders: list[str] = []
    scanned: list[Path] = []
    for rel, text in _python_files():
        scanned.append(rel)
        for n, line in enumerate(text.split("\n"), start=1):
            # Drop a trailing "# ..." comment before scanning, rather than
            # skipping the whole line, so code preceding an explanatory
            # comment (e.g. `exe = find_it()  # only "ngspice" needs this`)
            # is still checked while the comment text itself is not. Naive
            # splitting on the first "#" is wrong for a "#" inside a string
            # literal -- acceptable here since the failure mode is a missed
            # scan on that odd line, not a false alarm.
            code = line.split("#", 1)[0]
            if _LITERAL.search(code):
                offenders.append(f"{rel}:{n}: {line.strip()}")
    # A guard that can trivially pass by scanning nothing is a guard that can
    # rot silently (a moved test, a miscomputed ROOT). Sanity-check the walk
    # actually found a plausible slice of the codebase.
    assert len(scanned) > 50, (
        f"expected to scan a substantial number of files under app/, only "
        f"found {len(scanned)} -- the walk may be broken"
    )
    assert not offenders, (
        "Simulator names must not appear as string literals outside the "
        "registry and plugin modules -- reach for a declared capability, a "
        "Dialect method, or a registry lookup instead:\n  "
        + "\n  ".join(offenders)
    )


def test_prose_naming_a_simulator_does_not_trip_the_guard():
    """A docstring saying "Altium's main frame" is English, not a hardcode.
    The apostrophe used to close an opening double quote and match."""
    assert not _LITERAL.search('''"""Altium\'s main frame, identified by title.''')
    assert not _LITERAL.search("# LTspice's binary lives here")


def test_a_real_literal_is_still_caught_in_every_shape():
    for text in ('x == "altium"', "x == 'altium'", '{"simulator": "Altium"}',
                 'name = "ngspice"'):
        assert _LITERAL.search(text), text
