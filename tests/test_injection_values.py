"""SPICE value tokens carry a scale prefix and an optional unit that must be
ignored. Reading the whole letter run as the scale silently dropped the
multiplier: '100nF' parsed as 100, so a drift fault on a 100 nF capacitor
injected 100 farads."""
from __future__ import annotations

import pytest

from app.engine.injection.netlist import parse_value


@pytest.mark.parametrize("token, expected", [
    ("100n", 100e-9),
    ("100nF", 100e-9),       # the unit must not eat the prefix
    ("1u", 1e-6),
    ("1uF", 1e-6),
    ("2.2uF", 2.2e-6),
    ("10m", 10e-3),
    ("10mH", 10e-3),
    ("4.7k", 4700.0),
    ("4.7kOhm", 4700.0),
    ("1Meg", 1e6),           # 'meg' must beat 'm'
    ("1MegOhm", 1e6),
    ("1meg", 1e6),           # lowercase 'meg' must still beat plain 'm'
    ("1mil", 25.4e-6),       # SPICE 'mil' = one thousandth of an inch
    ("2.5mil", 2.5 * 25.4e-6),
    ("1µF", 1e-6),           # U+00B5 MICRO SIGN
    ("1μF", 1e-6),      # U+03BC GREEK SMALL LETTER MU
    ("10", 10.0),
    ("1Ohm", 1.0),           # no scale prefix at all
    ("-2.5k", -2500.0),
])
def test_scale_prefix_survives_a_trailing_unit(token, expected):
    assert parse_value(token) == pytest.approx(expected, rel=1e-12)


def test_an_unparseable_token_still_raises():
    with pytest.raises(ValueError):
        parse_value("not-a-number")
