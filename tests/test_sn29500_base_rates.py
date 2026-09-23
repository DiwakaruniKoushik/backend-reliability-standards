"""Every SN 29500-4 base rate against spec Appendix A (confirmed transcription)."""

import pytest

from app.engine.data import sn29500 as sn

# key: (lambda_ref FIT, theta_1 C or None, U_ref/U_max or None)
EXPECTED = {
    ("capacitor", "metal_foil", "polystyrene"): (1, 40, 0.5),
    ("capacitor", "metal_foil", "polypropylene"): (1, 40, 0.5),
    ("capacitor", "metal_foil", "polycarbonate"): (2, 40, 0.5),
    ("capacitor", "metal_foil", "pet"): (1, 40, 0.5),
    ("capacitor", "metallized_film", "pet"): (0.7, 40, 0.5),
    ("capacitor", "metallized_film", "polycarbonate"): (0.7, 40, 0.5),
    ("capacitor", "metallized_film", "polypropylene"): (0.7, 40, 0.5),
    ("capacitor", "metallized_film", "acetyl_cellulose"): (0.7, 40, 0.5),
    ("capacitor", "metallized_paper", "standard"): (2, 40, 0.5),
    ("capacitor", "mica", "standard"): (1, 40, 0.5),
    ("capacitor", "glass", "standard"): (2, 40, 0.5),
    ("capacitor", "ceramic", "ldc"): (1, 40, 0.5),
    ("capacitor", "ceramic", "mdc"): (2, 40, 0.5),
    ("capacitor", "ceramic", "hdc"): (5, 40, 0.5),
    ("capacitor", "aluminium_electrolytic", "non_solid"): (5, 40, 0.8),
    ("capacitor", "aluminium_electrolytic", "solid"): (3, 40, 0.8),
    ("capacitor", "tantalum_electrolytic", "non_solid"): (10, 40, 0.5),
    ("capacitor", "tantalum_electrolytic", "solid"): (1, 40, 0.5),
    ("capacitor", "variable", "standard"): (10, 40, None),
    ("resistor", "carbon_film", "le_100k"): (0.3, 55, None),
    ("resistor", "carbon_film", "gt_100k"): (1, 55, None),
    ("resistor", "metal_film", "standard"): (0.2, 55, None),
    ("resistor", "network", "standard"): (0.1, 55, None),
    ("resistor", "network", "custom"): (0.5, 55, None),
    ("resistor", "metal_oxide", "standard"): (5, 85, None),
    ("resistor", "wire_wound", "standard"): (5, 85, None),
    ("resistor", "variable", "standard"): (30, 55, None),
    ("inductor", "emc", "le_3a"): (1.5, 60, None),
    ("inductor", "emc", "gt_3a"): (3, 85, None),
    ("inductor", "signal", "low_frequency"): (3, 55, None),
    ("inductor", "signal", "high_frequency"): (5, 55, None),
    ("inductor", "power_transformer", "standard"): (10, 85, None),
    ("other_passive", "varistor", "standard"): (1, None, None),
    ("other_passive", "ptc_thermistor", "measuring"): (5, None, None),
    ("other_passive", "ptc_thermistor", "heating_starting"): (5, None, None),
    ("other_passive", "ntc_thermistor", "standard"): (3, None, None),
    ("other_passive", "surge_arrester", "standard"): (1, None, None),
    ("other_passive", "ceramic_resonator", "standard"): (5, None, None),
    ("other_passive", "filter", "standard"): (10, None, None),
    ("other_passive", "saw", "filter"): (20, None, None),
    ("other_passive", "saw", "oscillator"): (30, None, None),
    ("other_passive", "oscillator", "vco"): (40, None, None),
    ("other_passive", "piezoelectric", "transducer_sensor"): (30, None, None),
    ("other_passive", "crystal", "standard"): (15, None, None),
    ("other_passive", "crystal_oscillator", "xo"): (30, None, None),
    ("other_passive", "crystal_oscillator", "vcxo"): (60, None, None),
    ("other_passive", "crystal_oscillator", "tcxo"): (100, None, None),
    ("other_passive", "crystal_oscillator", "ocxo"): (200, None, None),
    ("other_passive", "feed_through", "capacitor"): (5, None, None),
    ("other_passive", "feed_through", "filter"): (5, None, None),
    ("other_passive", "fuse", "standard"): (25, None, None),
}

BASIS = {"capacitor": "capacitor_temperature", "resistor": "resistor_element_temperature",
         "inductor": "winding_temperature"}


def _part4_keys():
    return {k for k in sn.all_keys() if sn.base_row(k).edition == sn.EDITIONS["4"]}


def test_edition():
    assert sn.EDITIONS["4"] == "SN 29500-4:2004-03"
    for key in _part4_keys():
        assert sn.base_row(key).edition == "SN 29500-4:2004-03"


def test_exactly_the_51_appendix_rows():
    assert len(EXPECTED) == 51
    assert _part4_keys() == set(EXPECTED)


@pytest.mark.parametrize("key", sorted(k for k in EXPECTED if sn.base_row(k).edition == sn.EDITIONS["4"]))
def test_row_values(key):
    lam, theta_1, u_ref = EXPECTED[key]
    row = sn.base_row(key)
    assert row.lambda_ref == pytest.approx(lam)
    assert row.theta_1 == theta_1
    assert row.u_ref_over_u_max == u_ref
    assert row.theta_basis == (BASIS.get(key[0]) if theta_1 is not None else None)


def test_only_networks_are_per_element():
    per = {k for k in sn.all_keys() if sn.base_row(k).per_element}
    assert per == {("resistor", "network", "standard"), ("resistor", "network", "custom")}


def test_value_bands():
    le = sn.base_row(("resistor", "carbon_film", "le_100k")).band
    assert (le.parameter, le.op, le.threshold) == ("resistance", "le", 100000)
    gt3 = sn.base_row(("inductor", "emc", "gt_3a")).band
    assert (gt3.parameter, gt3.op, gt3.threshold) == ("current", "gt", 3)
    lf = sn.base_row(("inductor", "signal", "low_frequency")).band
    assert (lf.parameter, lf.op, lf.threshold) == ("frequency", "le", 25000)


def test_codes_for_bom_classification():
    assert sn.base_row(("capacitor", "metallized_film", "pet")).codes == ("MKT",)
    assert sn.base_row(("capacitor", "ceramic", "mdc")).codes == ("MDK", "MDC", "X7R", "X5R")


def test_unknown_key():
    assert sn.base_row(("capacitor", "nope", "nope")) is None
