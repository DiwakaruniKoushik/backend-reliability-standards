# tests/test_bom_candidates.py
"""Feature 8: the leaves a BOM row may become, per document base norm."""
from app.services.bom_enrichment.candidates import candidates_for


def test_each_base_norm_offers_its_own_leaves():
    assert len(candidates_for("SN29500").items) == 247
    assert len(candidates_for("IEC62380").items) == 151
    # Custom picks IEC 61709 leaves; the two deprecated ones are not offered.
    assert len(candidates_for("Custom").items) == 238
    assert candidates_for("MILHDBK").items == ()


def test_an_sn_leaf_carries_its_codes_and_default_mapping():
    mkt = candidates_for("SN29500").get("capacitor/metallized_film/pet")
    assert mkt.codes == ("MKT",)
    assert mkt.mapping == ("capacitor", "film", "paper_metallized")
    assert mkt.family == "capacitor"
    assert mkt.label == "Metallized film, polyethylene terephthalate (MKT)"


def test_mode_input_and_derives_come_through_the_mapping():
    mdc = candidates_for("SN29500").get(("capacitor", "ceramic", "mdc"))
    assert mdc.mode_input == "ceramic_class"
    assert mdc.derives == {"ceramic_class": "class2_3"}
    elco = candidates_for("SN29500").get("capacitor/aluminium_electrolytic/non_solid")
    assert elco.mode_input == "nominal_voltage_v"


def test_bands_per_element_and_ambiguity():
    sn = candidates_for("SN29500")
    le = sn.get("resistor/carbon_film/le_100k")
    assert le.band == {"parameter": "resistance", "op": "le", "threshold": 100000.0, "unit": "Ω"}
    assert [c.key[2] for c in sn.siblings(le)] == ["le_100k", "gt_100k"]
    assert sn.get("resistor/network/standard").per_element is True
    assert sn.get("transistor/igbt_power/standard").ambiguous is True
    assert sn.get("capacitor/metallized_film/pet").ambiguous is False


def test_iec62380_integrated_circuits_need_die_and_package_rates():
    c = candidates_for("IEC62380").get("ic/mos_standard/linear")
    assert c.user_base_rate is True
    assert c.mapping == ("analog", "cmos", "opamp_comparator_voltage_monitor")
    assert candidates_for("IEC62380").get("capacitor/aluminium/non_solid").user_base_rate is False


def test_custom_leaves_are_their_own_mapping():
    led = candidates_for("Custom").get("opto_emitter/led/standard")
    assert led.mapping == led.key
    assert led.family == "optoelectronic"
    assert led.led_current is True
    assert led.mode_input == "package_type"
    assert candidates_for("Custom").get("other_passive/thermistor/standard") is None  # deprecated


def test_unknown_keys_are_none():
    sn = candidates_for("SN29500")
    assert sn.get("capacitor/nope/nope") is None
    assert sn.get("not-a-triple") is None
    assert sn.get(None) is None
