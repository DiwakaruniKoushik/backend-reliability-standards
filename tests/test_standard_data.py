"""Schema validation for standard data files. Every invariant here stops the
app at IMPORT time, so a transcription slip can never become a wrong number."""

import pytest

from app.engine.standard_data import (
    StandardDataError,
    VoltageAbsoluteGroup,
    VoltageRatioGroup,
    merge_base_rates,
    parse_base_rates,
    parse_pivot_mapping,
    parse_stress_models,
)


def _base(rows, edition="ED"):
    return {"edition": edition, "rows": rows}


CAP = {
    "key": ["capacitor", "ceramic", "ldc"], "label": "Ceramic LDC", "lambda_ref": 1,
    "theta_1": 40, "theta_basis": "capacitor_temperature", "u_ref_over_u_max": 0.5,
    "codes": ["C0G"],
}


def test_base_rates_happy_path():
    edition, rows = parse_base_rates(_base([CAP]))
    assert edition == "ED"
    row = rows[("capacitor", "ceramic", "ldc")]
    assert row.lambda_ref == 1.0 and row.theta_1 == 40.0
    assert row.theta_basis == "capacitor_temperature"
    assert row.u_ref_over_u_max == 0.5 and row.codes == ("C0G",)
    assert row.per_element is False and row.band is None
    assert row.edition == "ED" and row.bracketed is False and row.notes == ()


def test_base_rate_bracketed_and_notes():
    _, rows = parse_base_rates(
        _base([{**CAP, "bracketed": True, "notes": ["estimated, not measured"]}])
    )
    row = rows[("capacitor", "ceramic", "ldc")]
    assert row.bracketed is True
    assert row.notes == ("estimated, not measured",)


def test_bracketed_must_be_bool():
    with pytest.raises(StandardDataError, match="bracketed"):
        parse_base_rates(_base([{**CAP, "bracketed": "yes"}]))


@pytest.mark.parametrize("patch, match", [
    ({"lambda_ref": 0}, "lambda_ref"),
    ({"lambda_ref": -1}, "lambda_ref"),
    ({"theta_basis": None}, "together"),
    ({"theta_basis": "ambient"}, "theta_basis"),
    ({"u_ref_over_u_max": 1.5}, "u_ref_over_u_max"),
    ({"key": ["capacitor", "ceramic"]}, "three"),
    ({"per_element": "yes"}, "per_element"),
])
def test_base_rate_row_invariants(patch, match):
    with pytest.raises(StandardDataError, match=match):
        parse_base_rates(_base([{**CAP, **patch}]))


def test_duplicate_key_rejected():
    with pytest.raises(StandardDataError, match="duplicate"):
        parse_base_rates(_base([CAP, CAP]))


def test_merge_base_rates_combines_parts():
    other = {**CAP, "key": ["capacitor", "ceramic", "hdc"]}
    part_a = parse_base_rates(_base([CAP], edition="A"))
    part_b = parse_base_rates(_base([other], edition="B"))
    merged = merge_base_rates([part_a, part_b])
    assert set(merged) == {("capacitor", "ceramic", "ldc"), ("capacitor", "ceramic", "hdc")}
    assert merged[("capacitor", "ceramic", "ldc")].edition == "A"
    assert merged[("capacitor", "ceramic", "hdc")].edition == "B"


def test_merge_base_rates_rejects_shared_key():
    part_a = parse_base_rates(_base([CAP], edition="A"))
    part_b = parse_base_rates(_base([CAP], edition="B"))
    with pytest.raises(StandardDataError, match="more than one part"):
        merge_base_rates([part_a, part_b])


def _banded(sub, op):
    return {
        "key": ["resistor", "carbon_film", sub], "label": sub, "lambda_ref": 1,
        "theta_1": 55, "theta_basis": "resistor_element_temperature",
        "band": {"parameter": "resistance", "op": op, "threshold": 100000, "unit": "Ω"},
    }


def test_band_family_ok_and_contains():
    _, rows = parse_base_rates(_base([_banded("le_100k", "le"), _banded("gt_100k", "gt")]))
    le = rows[("resistor", "carbon_film", "le_100k")].band
    assert le.contains(100000) is True       # boundary belongs to the <= band
    gt = rows[("resistor", "carbon_film", "gt_100k")].band
    assert gt.contains(100000) is False and gt.contains(100001) is True


def test_band_family_needs_le_and_gt():
    with pytest.raises(StandardDataError, match="band family"):
        parse_base_rates(_base([_banded("le_100k", "le")]))


def test_band_family_cannot_mix_unbanded():
    plain = {**_banded("standard", "le")}
    plain.pop("band")
    with pytest.raises(StandardDataError, match="mixes"):
        parse_base_rates(_base([_banded("le_100k", "le"), _banded("gt_100k", "gt"), plain]))


def _stress(**over):
    doc = {
        "constants": {"boltzmann_inv_ev": 11605, "kelvin_offset": 273, "theta_u_ref": 40},
        "pi_T": {"g": {"A": 0.9, "Ea1": 0.3, "Ea2": 0.7,
                       "min_tabulated_theta": 20, "max_tabulated_theta": 125}},
        "pi_U": {"u": {"C2": 1, "C3": 4, "u_ref_over_u_max": 0.5, "hold_below": 0.1}},
        "pi_Q": {"q": {"input": "quality_grade", "values": {"LL": 1, "GP": 2}}},
        "types": [{"key": ["capacitor", "ceramic", "ldc"], "pi_T": "g", "pi_U": "u",
                   "pi_Q": "q", "R": 0.1}],
    }
    doc.update(over)
    return doc


def test_stress_models_happy_path():
    s = parse_stress_models(_stress())
    assert s.inv_k == 11605 and s.kelvin_offset == 273 and s.theta_u_ref == 40
    t = s.types[("capacitor", "ceramic", "ldc")]
    assert (t.pi_T, t.pi_U, t.pi_Q, t.r) == ("g", "u", "q", 0.1)
    assert s.pi_T["g"].ea2 == 0.7 and s.pi_U["u"].hold_below == 0.1
    assert s.pi_Q["q"].values == {"LL": 1.0, "GP": 2.0}


def test_single_energy_needs_a_equal_one():
    bad = _stress(pi_T={"g": {"A": 0.35, "Ea1": 0.54, "Ea2": None,
                              "min_tabulated_theta": 20, "max_tabulated_theta": 85}})
    with pytest.raises(StandardDataError, match="A cancels"):
        parse_stress_models(bad)


def test_ea2_zero_is_allowed_and_kept():
    ok = _stress(pi_T={"g": {"A": 0.35, "Ea1": 0.54, "Ea2": 0,
                             "min_tabulated_theta": 20, "max_tabulated_theta": 85}})
    assert parse_stress_models(ok).pi_T["g"].ea2 == 0.0


def test_type_references_unknown_group():
    bad = _stress(types=[{"key": ["a", "b", "c"], "pi_T": "missing", "R": 0.1}])
    with pytest.raises(StandardDataError, match="unknown pi_T group"):
        parse_stress_models(bad)


def test_type_needs_r():
    bad = _stress(types=[{"key": ["a", "b", "c"], "pi_T": "g"}])
    with pytest.raises(StandardDataError, match="R"):
        parse_stress_models(bad)


def test_voltage_absolute_group_happy_path():
    doc = _stress(pi_U={
        "u": {"C2": 1, "C3": 4, "u_ref_over_u_max": 0.5, "hold_below": 0.1},
        "u_abs": {"form": "voltage_absolute", "C1": 0.1, "C2": 1, "U_ref": 5, "hold_below": 2},
    })
    s = parse_stress_models(doc)
    g = s.pi_U["u"]
    assert isinstance(g, VoltageRatioGroup)
    g_abs = s.pi_U["u_abs"]
    assert isinstance(g_abs, VoltageAbsoluteGroup)
    assert (g_abs.c1, g_abs.c2, g_abs.u_ref, g_abs.hold_below) == (0.1, 1.0, 5.0, 2.0)


def test_voltage_absolute_rejects_zero_c1():
    bad = _stress(pi_U={
        "u_abs": {"form": "voltage_absolute", "C1": 0, "C2": 1, "U_ref": 5},
    })
    with pytest.raises(StandardDataError, match="C1"):
        parse_stress_models(bad)


def test_pi_d_group_happy_path():
    doc = _stress(
        pi_D={"d": {"input": "drift_sensitive", "values": {"true": 2, "false": 1}}},
        types=[{"key": ["capacitor", "ceramic", "ldc"], "pi_T": "g", "pi_U": "u",
                "pi_Q": "q", "pi_D": "d", "R": 0.1}],
    )
    s = parse_stress_models(doc)
    t = s.types[("capacitor", "ceramic", "ldc")]
    assert t.pi_D == "d"
    assert s.pi_D["d"].values == {"true": 2.0, "false": 1.0}


def test_type_references_unknown_pi_d_group():
    bad = _stress(
        pi_D={"d": {"input": "drift_sensitive", "values": {"true": 2, "false": 1}}},
        types=[{"key": ["capacitor", "ceramic", "ldc"], "pi_T": "g", "pi_U": "u",
                "pi_Q": "q", "pi_D": "missing", "R": 0.1}],
    )
    with pytest.raises(StandardDataError, match="unknown pi_D group"):
        parse_stress_models(bad)


def test_pivot_mapping():
    doc = {"rows": [
        {"key": ["x", "y", "z"], "maps_to": ["capacitor", "ceramic", "standard"],
         "derives": {"ceramic_class": "class1"}},
        {"key": ["x", "y", "w"], "maps_to": ["other_passive", "filter", "standard"],
         "alternatives": [["other_passive", "saw_vco", "standard"]], "ambiguous": True},
    ]}
    m = parse_pivot_mapping(doc)
    assert m[("x", "y", "z")].derives == {"ceramic_class": "class1"}
    assert m[("x", "y", "w")].ambiguous is True
    assert m[("x", "y", "w")].alternatives == (("other_passive", "saw_vco", "standard"),)


def test_pivot_ambiguous_iff_alternatives():
    doc = {"rows": [{"key": ["x", "y", "z"], "maps_to": ["a", "b", "c"], "ambiguous": True}]}
    with pytest.raises(StandardDataError, match="ambiguous"):
        parse_pivot_mapping(doc)
