"""Which nets are supply rails, and which pins a mode applies to."""
from pathlib import Path

import pytest

from app.engine.injection import build_inventory
from app.engine.injection.netlist import parse_cards
from app.services.pin_targets import PinTarget, pin_targets, positive_rail, supply_rails

PMIC = (Path(__file__).parent / "fixtures" / "altium" / "pmic_top.nsx").read_text(encoding="utf-8")


def rails_of(net_text, supply_net=None):
    return supply_rails(parse_cards(net_text), supply_net)


def test_a_dc_source_to_ground_makes_a_rail_with_its_voltage():
    r = rails_of("* t\nV1 a 0 DC 5\nVV+ N4 0 5 AC 0 0\nVV- N5 0 -5 AC 0 0\n.end\n")
    assert r["a"] == 5.0 and r["n4"] == 5.0 and r["n5"] == -5.0 and r["0"] == 0.0


@pytest.mark.parametrize("card", [
    "V2 b 0 PULSE(0 5 0 1n 1n 1u 2u)", "V3 b 0 SIN(0 1 1k)", "V4 b 0 AC 1",
    "V5 b 0 PWL(0 0 1m 5)",
])
def test_a_source_with_a_waveform_is_a_stimulus_not_a_rail(card):
    assert "b" not in rails_of(f"* t\n{card}\n.end\n")


def test_a_dc_source_stacked_on_a_rail_is_a_rail_too():
    r = rails_of("* t\nV2 b a 3\nV1 a 0 5\n.end\n")     # order must not matter
    assert r["b"] == 8.0


def test_rails_without_any_source_fall_back_to_names_and_the_supply_net():
    r = rails_of("* t\nR1 vdd x 1k\nR2 x gnd 1k\nR3 x rail5 1k\n.end\n", supply_net="RAIL5")
    assert set(r) >= {"0", "gnd", "vdd", "rail5"}
    assert "x" not in r
    assert r["vdd"] is None                       # a rail by name, voltage unknown


def test_the_pmic_rails_are_found_from_its_sources():
    r = rails_of(PMIC)
    assert r["l1"] == 12.0 and r["n4"] == 5.0 and r["n5"] == -5.0
    assert "n7" not in r                          # driven by a SIN stimulus
    assert "n2" not in r and "n3" not in r


def test_the_positive_rail_is_the_highest_positive_voltage_among_the_pins():
    r = rails_of(PMIC)
    assert positive_rail(["N7", "N2", "N4", "N5", "N3"], r) == "N4"
    assert positive_rail(["L1", "L2", "L3", "0", "L1"], r) == "L1"
    assert positive_rail(["N7", "N2"], r) is None


def _element(name):
    inv = build_inventory(PMIC)
    return inv.by_designator(name)


def test_stuck_at_goes_to_signal_pins_only():
    r = rails_of(PMIC)
    op = _element("XOP2177_1")
    for mode in ("fixed_to_0", "fixed_to_1"):
        assert pin_targets(mode, op, "ic_digital", r) == [
            PinTarget(0, "N7"), PinTarget(1, "N2"), PinTarget(4, "N3")]


def test_open_circuit_goes_to_every_pin_of_an_ic():
    r = rails_of(PMIC)
    assert [t.pin for t in pin_targets("open_circuit", _element("XLDO_1"), "ic_digital", r)] == [0, 1, 2, 3, 4]


@pytest.mark.parametrize("mode,designator,group", [
    ("open_circuit", "RR_X1", "a6_resistor_film"),   # two-terminal part
    ("open_circuit", "XOP2177_1", "thyristor"),      # a group that declares pin roles
    ("drift", "RR_X1", "a6_resistor_film"),
    ("short_circuit", "CCin1", "a6_capacitor_ceramic"),
])
def test_modes_that_stay_one_part_level_fault(mode, designator, group):
    assert pin_targets(mode, _element(designator), group, rails_of(PMIC)) is None
