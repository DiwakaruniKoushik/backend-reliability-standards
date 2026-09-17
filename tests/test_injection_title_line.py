"""Line 1 of a SPICE deck is the TITLE, never an element.

LTspice writes it as a comment so the bug never showed; Altium writes a bare
title ("RLC circuit"), which was tokenized into a resistor named RLC whose
only node was the word "circuit".
"""
from __future__ import annotations

from app.engine.injection import build_inventory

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
