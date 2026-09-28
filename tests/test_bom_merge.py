# tests/test_bom_merge.py
"""Feature 8 (D2, D5-D8): the per-row merge. Real candidate sets; the AI
proposal is hand-built as ai.validate_response would return it."""
from app.services.bom_enrichment.ai import AiField, AiProposal
from app.services.bom_enrichment.candidates import candidates_for
from app.services.bom_enrichment.merge import BomRow, merge_row
from app.services.bom_enrichment.rules import RowText, extract


def T(cc, t, s):
    return {"component_class": cc, "technology": t, "subtype": s}


def run(value, desc, *, norm="SN29500", ai=None, part_type=None, family=None, **cols):
    row = BomRow(name="X1", text=RowText(value=value, description=desc, **cols),
                 part_type=part_type, part_type_family=family)
    return merge_row(row, extract(row.text), ai, candidates_for(norm), base_norm=norm)


def prop(leaf, confidence="high", **fields):
    return AiProposal(leaf=leaf, confidence=confidence, evidence="AI reason",
                      fields={k: AiField(v, f"AI: {v}") for k, v in fields.items()})


# --- the leaf ------------------------------------------------------------------

def test_an_sn_code_picks_the_leaf_and_confirms_the_mapping():
    out = run("100nF", "Film capacitor MKT 63V", family="capacitor")
    assert out.part_data["leaf"] == {"value": T("capacitor", "metallized_film", "pet"),
                                     "source": "rule", "evidence": "Description: MKT", "confidence": "high"}
    assert out.request_set["base_component"] == T("capacitor", "metallized_film", "pet")
    assert out.request_set["component"] == T("capacitor", "film", "paper_metallized")
    assert out.request_drop == ("parsed_family", "parsed_base_class", "parsed_base_technology")
    assert out.mapping_confirmed is True
    assert out.part_data["mapping"]["value"] == T("capacitor", "film", "paper_metallized")
    assert out.part_data["ratedVoltage"]["value"] == 63
    assert out.review_reasons == [] and out.request_set["needs_review"] is False


def test_an_x7r_mlcc_gets_its_class_and_the_derived_mode_input():
    out = run("10pF", "MLCC, 0603, X7R, 50V", family="capacitor")
    assert out.request_set["base_component"] == T("capacitor", "ceramic", "mdc")
    assert out.part_data["ceramicClass"]["value"] == "class2_3"
    assert out.part_data["package"]["value"] == "0603"
    assert out.request_set["failure_mode"] == {"ceramic_class": "class2_3"}   # P4
    assert out.ratings_filled == 2                                            # not type/package


def test_iec62380_picks_the_ceramic_leaf_from_the_dielectric():
    out = run("100nF 50V", "Ceramic capacitor X7R", norm="IEC62380", family="capacitor")
    assert out.request_set["base_component"] == T("capacitor", "ceramic", "class2_non_defined_tc")


def test_the_rule_leaf_beats_the_ai_and_flags_the_row():
    out = run("100nF", "Film capacitor MKT 63V", family="capacitor",
              ai=prop("capacitor/metallized_film/polypropylene"))
    assert out.part_data["leaf"]["value"] == T("capacitor", "metallized_film", "pet")
    assert out.part_data["leaf"]["conflict"]["value"] == T("capacitor", "metallized_film", "polypropylene")
    assert out.mapping_confirmed is False
    assert out.review_reasons == ["Part type: BOM text says 'Metallized film, polyethylene terephthalate "
                                  "(MKT)'; AI suggested 'Metallized film, polypropylene (MKP)'"]


def test_a_high_confidence_ai_leaf_is_written_in_and_confirmed():
    out = run("470uF", "Aluminium electrolytic non-solid 25V long life", family="capacitor",
              ai=prop("capacitor/aluminium_electrolytic/non_solid"))
    assert out.part_data["leaf"]["source"] == "ai" and out.mapping_confirmed is True
    assert out.part_data["qualityGrade"] == {"value": "LL", "source": "rule",
                                             "evidence": "Description: long life", "confidence": "high"}


def test_low_confidence_and_ambiguous_leaves_wait_for_the_user():
    low = run("LM358", "Analog / logic / power IC", ai=prop("analog/opamp_bipolar_bifet/t2_30_300", "medium"))
    assert low.mapping_confirmed is False
    assert low.review_reasons == ["Part type: AI picked this type with medium confidence"]
    amb = run("IKW40N120", "IGBT 1200V", ai=prop("transistor/igbt_power/standard"))
    assert amb.mapping_confirmed is False and amb.review_reasons == []


def test_the_value_band_fixes_the_subtype():
    out = run("220K", "Carbon film resistor 0.25W", family="resistor", ai=prop("resistor/carbon_film/le_100k"))
    assert out.request_set["base_component"] == T("resistor", "carbon_film", "gt_100k")
    assert out.part_data["leaf"]["conflict"]["value"] == T("resistor", "carbon_film", "le_100k")
    assert "puts it in 'Carbon film, > 100 kOhm'" in out.review_reasons[0]


def test_a_contradicting_part_type_is_flagged_but_a_tvs_diode_is_not():
    bad = run("10K", "Resistor", part_type="Resistor", family="resistor", ai=prop("capacitor/ceramic/mdc"))
    assert bad.review_reasons == ["Part type: Part Type 'Resistor' does not match "
                                  "'Ceramic, medium dielectric constant (MDK: X7R, X5R)'"]
    tvs = run("5V ESD", "Transient-voltage-suppression diode", part_type="TVS", family="other_passive",
              ai=prop("diode/limiting_suppressor/standard"))
    assert tvs.review_reasons == []


def test_no_leaf_keeps_the_parser_hints_and_asks_for_review():
    out = run("TJA1051", "CAN transceiver module")
    assert out.leaf_found is False and out.request_drop == ()
    assert "base_component" not in out.request_set and out.request_set["needs_review"] is True
    assert out.review_reasons == ["No SN 29500 type found for this row"]


def test_element_count_lands_on_per_element_leaves_only():
    net = run("10K", "Thick-film resistor network 8 elements", family="resistor", ai=prop("resistor/network/standard"))
    assert net.request_set["element_count"] == 8
    one = run("10K", "Resistor 4x spare", family="resistor", ai=prop("resistor/metal_film/standard"))
    assert "element_count" not in one.request_set and "elementCount" not in one.part_data


# --- D8: a voltage is a rating only where it is one ----------------------------------

def test_a_relay_coil_voltage_is_never_a_rating():
    out = run("5V SPDT", "PCB signal relay", norm="Custom", family="relay", ai=prop("relay/general_purpose/standard"))
    assert "ratedVoltage" not in out.part_data and "contactVoltage" not in out.part_data


def test_a_regulator_output_is_refused_but_ai_maxima_are_kept():
    leaf = "analog/all_tech/power_amp_regulator_le_1w"
    out = run("LM7805", "5V LDO regulator", norm="Custom", ai=prop(leaf, ratedVoltage=5))
    assert "ratedVoltage" not in out.part_data and "printed on the row" in out.dropped[0]
    ok = run("LM7805", "5V LDO regulator", norm="Custom", ai=prop(leaf, ratedVoltage=35))
    assert ok.part_data["ratedVoltage"]["value"] == 35 and ok.part_data["ratedVoltage"]["source"] == "ai"
    bjt = run("BC847B", "NPN/PNP BJT, SOT-23 45V", family="discrete_semi",
              ai=prop("transistor/bipolar_universal/standard", ratedVoltage=45))
    assert bjt.part_data["ratedVoltage"]["source"] == "ai"        # a rule never reads it (D8)


def test_a_zener_power_and_a_fuse_current_go_nowhere():
    zener = run("BZX84C3V3", "Zener diode, 350mW", family="discrete_semi", ai=prop("diode/zener/voltage_protection"))
    assert "ratedPower" not in zener.part_data and "ratedVoltage" not in zener.part_data
    fuse = run("500mA", "Fast-blow fuse, 1206", family="other_passive", ai=prop("other_passive/fuse/standard"))
    assert set(fuse.part_data) == {"leaf", "mapping", "package"}


# --- D2 on a field; Custom; LEDs; relays ----------------------------------------------

def test_the_rule_value_wins_and_both_are_recorded():
    out = run("10pF", "MLCC, 0603, X7R, 50V", family="capacitor", ai=prop("capacitor/ceramic/mdc", ratedVoltage=63))
    assert out.part_data["ratedVoltage"]["value"] == 50
    assert out.part_data["ratedVoltage"]["conflict"] == {"value": 63, "source": "ai", "evidence": "AI: 63"}
    assert out.review_reasons == ["Rated voltage: BOM text says 50 V; AI says 63 V"]
    agree = run("10pF", "MLCC, 0603, X7R, 50V", family="capacitor", ai=prop("capacitor/ceramic/mdc", ratedVoltage=50.0))
    assert agree.review_reasons == []


def test_custom_writes_the_iec61709_leaf_and_the_lambda_ref_column():
    out = run("10K", "Metal film resistor", norm="Custom", family="resistor",
              ai=prop("resistor/metal_film/standard"), lambda_ref_col="0.2")
    assert out.request_set["component"] == T("resistor", "metal_film", "standard")
    assert out.request_set["lambda_ref"] == 0.2 and "base_component" not in out.request_set
    assert out.mapping_confirmed is False and "mapping" not in out.part_data


def test_led_current_and_package_type_apply_only_where_the_leaf_takes_them():
    led = run("Red", "SMD LED, 0603, 20 mA", norm="Custom", family="optoelectronic",
              ai=prop("opto_emitter/led/standard", packageType="window"))
    assert led.part_data["ledCurrent"]["value"] == 0.02 and led.part_data["packageType"]["value"] == "window"
    other = run("Red", "SMD LED", norm="Custom", ai=prop("resistor/metal_film/standard", packageType="window"))
    assert "packageType" not in other.part_data


def test_relay_contact_ratings_and_an_out_of_range_power():
    relay = run("G2R-1", "Power relay, contacts 5A 250VAC", norm="Custom", family="relay",
                ai=prop("relay/general_purpose/standard", relayConstruction="plastic"))
    assert (relay.part_data["contactVoltage"]["value"], relay.part_data["contactCurrent"]["value"]) == (250, 5)
    assert relay.part_data["relayConstruction"]["source"] == "ai"
    big = run("10K", "Resistor 5kW", family="resistor", ai=prop("resistor/metal_film/standard"))
    assert "ratedPower" not in big.part_data
    # Final review, item 6: an out-of-range RULE value must be counted/noted
    # (D3), not silently discarded like a merely out-of-scope field.
    assert any("Rated power" in d and "out of range" in d for d in big.dropped)
