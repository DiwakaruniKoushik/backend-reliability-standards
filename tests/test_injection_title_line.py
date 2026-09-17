"""Line 1 of a SPICE deck is the TITLE, never an element.

LTspice writes it as a comment so the bug never showed; Altium writes a bare
title ("RLC circuit"), which was tokenized into a resistor named RLC whose
only node was the word "circuit".

The tests below (test_title_beginning_with_a_bare_command_word_survives and
test_title_line_is_preserved_verbatim_in_the_stripped_deck) cover a second,
later regression on the same line: strip_simulation_directives() started
scanning line 1 like any other line, so a title beginning with a word in
_STRIP_BARE ("print", "write", "plot", ...) was removed as a bare control
command. On its own, composed with parse_cards() -- which correctly and
unconditionally skips index 0 as the title -- that silently ate the deck's
first real component: with the title gone, the line that used to be the
first component shifted up into the skipped index-0 slot.

Production composes the two calls in exactly this order (strip, then derive
the inventory) in app/services/fault_plan_service.py and
app/services/fault_simulation_service.py, so a board whose title happened to
start with one of those words would silently lose its first component from
the fault plan -- with the reported coverage figure looking complete while
actually covering less.
"""
from __future__ import annotations

import pytest

from app.engine.injection import build_inventory
from app.engine.injection.netlist import strip_simulation_directives

BARE_TITLE = """RLC circuit
VV W 0 DC 5
RR W X 12k
.end
"""

COMMENT_TITLE = """* RLC circuit
VV W 0 DC 5
RR W X 12k
.end
"""


def test_a_bare_title_line_is_not_a_component():
    names = [c.designator for c in build_inventory(BARE_TITLE).components]
    assert names == ["RR", "VV"]


def test_a_commented_title_still_works():
    names = [c.designator for c in build_inventory(COMMENT_TITLE).components]
    assert names == ["RR", "VV"]


def test_the_title_word_does_not_become_a_node():
    assert "circuit" not in build_inventory(BARE_TITLE).nodes


_BODY = """C1 a b 1u
R1 a b 1k
V1 b 0 5
.tran 1u 1m
.end
"""


def _deck(title: str) -> str:
    return f"{title}\n{_BODY}"


@pytest.mark.parametrize("title", [
    "print head driver",
    "write enable test board",
    "plot twist circuit",
    "run to failure sensor",
    "shell mount assembly",
    "Print Head Driver",   # case must not matter either
])
def test_title_beginning_with_a_bare_command_word_survives(title):
    deck = _deck(title)

    expected = sorted(c.designator for c in build_inventory(deck).components)
    assert expected == ["C1", "R1", "V1"]

    stripped, removed = strip_simulation_directives(deck)
    got = sorted(c.designator for c in build_inventory(stripped).components)

    assert got == expected, (
        f"stripping simulation directives from a deck titled {title!r} must "
        f"not change its component inventory -- got {got}"
    )
    assert not any(title.lower() in r.lower() for r in removed), (
        f"the title must never be reported as a removed directive: {removed}"
    )


def test_title_line_is_preserved_verbatim_in_the_stripped_deck():
    deck = _deck("print head driver")
    stripped, _ = strip_simulation_directives(deck)
    assert stripped.split("\n", 1)[0] == "print head driver"
