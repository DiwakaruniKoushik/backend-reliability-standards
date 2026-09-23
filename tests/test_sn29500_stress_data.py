"""SN 29500-4 stress constants, type->group assignment, R, pi_Q and the pivot
mapping, against spec Appendix B / C. Plus the cross-file invariants."""

import dataclasses

import pytest

from app.engine.data import sn29500 as sn
from app.engine.standard_data import StandardDataError
from app.engine.taxonomy import _TAXONOMY

PI_U = {  # Table 5: (C2, C3, U_ref/U_max)
    "film_paper_metallized": (1.07, 3.45, 0.5), "film_polycarbonate": (1.5, 4.56, 0.5),
    "film_ks_kp_kt": (1.29, 4, 0.5), "glass": (1.11, 4.33, 0.5), "mica": (1.12, 2.98, 0.5),
    "ceramic": (1, 4, 0.5), "al_non_solid": (1, 1.36, 0.8), "al_solid": (1.9, 3, 0.8),
    "ta_non_solid": (1, 1.05, 0.5), "ta_solid": (1.04, 9.80, 0.5),
}
PI_T = {  # Tables 6/7: (A, Ea1, Ea2, max tabulated theta)
    "cap_paper_group": (0.999, 0.5, 1.59, 125), "cap_polycarbonate": (0.998, 0.57, 1.63, 125),
    "cap_glass_mica": (0.86, 0.27, 0.84, 85), "cap_ceramic": (1, 0.35, None, 125),
    "cap_al_non_solid": (0.87, 0.5, 0.95, 125), "cap_al_solid": (0.4, 0.14, 0, 125),
    "cap_ta_non_solid": (0.35, 0.54, 0, 85), "cap_ta_solid": (0.961, 0.27, 1.1, 125),
    "cap_variable": (1, 0.15, None, 125),
    "resistor": (0.873, 0.16, 0.44, 125), "inductor": (0.996, 0.06, 1.13, 125),
}
# Appendix B.5: key -> (pi_U group, pi_T group, has pi_Q, R)
C = "capacitor"
ASSIGN = {
    (C, "metal_foil", "polystyrene"): ("film_ks_kp_kt", "cap_paper_group", True, 0.10),
    (C, "metal_foil", "polypropylene"): ("film_ks_kp_kt", "cap_paper_group", True, 0.10),
    (C, "metal_foil", "polycarbonate"): ("film_polycarbonate", "cap_polycarbonate", True, 0.10),
    (C, "metal_foil", "pet"): ("film_ks_kp_kt", "cap_paper_group", True, 0.10),
    (C, "metallized_film", "pet"): ("film_paper_metallized", "cap_paper_group", True, 0.10),
    (C, "metallized_film", "polycarbonate"): ("film_polycarbonate", "cap_polycarbonate", True, 0.10),
    (C, "metallized_film", "polypropylene"): ("film_paper_metallized", "cap_paper_group", True, 0.10),
    (C, "metallized_film", "acetyl_cellulose"): ("film_paper_metallized", "cap_paper_group", True, 0.10),
    (C, "metallized_paper", "standard"): ("film_paper_metallized", "cap_paper_group", True, 0.10),
    (C, "mica", "standard"): ("mica", "cap_glass_mica", True, 0.10),
    (C, "glass", "standard"): ("glass", "cap_glass_mica", True, 0.10),
    (C, "ceramic", "ldc"): ("ceramic", "cap_ceramic", True, 0.10),
    (C, "ceramic", "mdc"): ("ceramic", "cap_ceramic", True, 0.10),
    (C, "ceramic", "hdc"): ("ceramic", "cap_ceramic", True, 0.10),
    (C, "aluminium_electrolytic", "non_solid"): ("al_non_solid", "cap_al_non_solid", True, 0.50),
    (C, "aluminium_electrolytic", "solid"): ("al_solid", "cap_al_solid", True, 0.50),
    (C, "tantalum_electrolytic", "non_solid"): ("ta_non_solid", "cap_ta_non_solid", True, 0.50),
    (C, "tantalum_electrolytic", "solid"): ("ta_solid", "cap_ta_solid", True, 0.50),
    (C, "variable", "standard"): (None, "cap_variable", True, 0.10),
}


def test_constants():
    assert (sn.STRESS.inv_k, sn.STRESS.kelvin_offset, sn.STRESS.theta_u_ref) == (11605, 273, 40)


@pytest.mark.parametrize("name", sorted(PI_U))
def test_pi_u_groups(name):
    g = sn.STRESS.pi_U[name]
    assert (g.c2, g.c3, g.u_ref_over_u_max) == pytest.approx(PI_U[name])
    assert g.hold_below == 0.1


@pytest.mark.parametrize("name", sorted(PI_T))
def test_pi_t_groups(name):
    A, e1, e2, hi = PI_T[name]
    g = sn.STRESS.pi_T[name]
    assert (g.A, g.ea1, g.max_tabulated_theta) == pytest.approx((A, e1, hi))
    assert g.ea2 == e2
    assert g.hold_below == (25 if name in ("resistor", "inductor") else None)
    assert g.min_tabulated_theta == (25 if name in ("resistor", "inductor") else 20)


def test_ta_non_solid_keeps_the_constant_term():
    # spec 5E: Ea2 = 0, NOT None
    assert sn.STRESS.pi_T["cap_ta_non_solid"].ea2 == 0.0


@pytest.mark.parametrize("key", sorted(ASSIGN))
def test_capacitor_assignment(key):
    pu, pt, has_q, r = ASSIGN[key]
    t = sn.type_model(key)
    assert (t.pi_U, t.pi_T, t.pi_Q is not None, t.r) == (pu, pt, has_q, r)


def test_resistor_inductor_other_assignment():
    for key in sn.all_keys():
        t = sn.type_model(key)
        if key[0] == "resistor":
            assert (t.pi_U, t.pi_T, t.pi_Q, t.r) == (None, "resistor", None, 0.05)
        elif key[0] == "inductor":
            assert (t.pi_U, t.pi_T, t.pi_Q, t.r) == (None, "inductor", None, 0.05)
        elif key[0] == "other_passive":
            r = 1.00 if key == ("other_passive", "surge_arrester", "standard") else 0.08
            assert (t.pi_U, t.pi_T, t.pi_Q, t.r) == (None, None, None, r)


def test_pi_q():
    g = sn.STRESS.pi_Q["capacitor"]
    assert g.input == "quality_grade" and g.values == {"LL": 1.0, "GP": 2.0}


PIVOT = {  # Appendix C (non-trivial rows)
    (C, "metal_foil", "polystyrene"): (C, "film", "polystyrene_pp_pet"),
    (C, "metal_foil", "polycarbonate"): (C, "film", "polycarbonate"),
    (C, "metallized_film", "polycarbonate"): (C, "film", "polycarbonate"),
    (C, "metallized_film", "pet"): (C, "film", "paper_metallized"),
    (C, "metallized_paper", "standard"): (C, "film", "paper_metallized"),
    (C, "ceramic", "hdc"): (C, "ceramic", "standard"),
    ("resistor", "carbon_film", "gt_100k"): ("resistor", "carbon_film", "standard"),
    ("resistor", "network", "custom"): ("resistor", "network_film", "standard"),
    ("inductor", "signal", "low_frequency"): ("inductor", "low_frequency", "standard"),
    ("inductor", "power_transformer", "standard"): ("inductor", "mains_smps_transformer", "standard"),
    ("other_passive", "ptc_thermistor", "heating_starting"): ("other_passive", "thermistor", "ptc"),
    ("other_passive", "ntc_thermistor", "standard"): ("other_passive", "thermistor", "ntc"),
    ("other_passive", "oscillator", "vco"): ("other_passive", "saw_vco", "standard"),
    ("other_passive", "crystal_oscillator", "ocxo"): ("other_passive", "crystal_oscillator", "standard"),
    ("other_passive", "feed_through", "capacitor"): ("other_passive", "feedthrough", "capacitor"),
    ("other_passive", "saw", "filter"): ("other_passive", "filter", "standard"),
}


@pytest.mark.parametrize("key", sorted(PIVOT))
def test_pivot_targets(key):
    assert sn.pivot(key).maps_to == PIVOT[key]


def test_every_type_has_a_pivot_that_resolves():
    for key in sn.all_keys():
        target = sn.pivot(key).maps_to
        assert target in _TAXONOMY and not _TAXONOMY[target].get("deprecated")


def test_ceramic_derives_class():
    assert sn.pivot((C, "ceramic", "ldc")).derives == {"ceramic_class": "class1"}
    assert sn.pivot((C, "ceramic", "mdc")).derives == {"ceramic_class": "class2_3"}
    assert sn.pivot((C, "ceramic", "hdc")).derives == {"ceramic_class": "class2_3"}


def test_saw_filter_is_the_only_ambiguous_row():
    # Restricted to Part 4 rows: Part 3's IGBT pivots are ambiguous too
    # (tests/test_sn29500_part3.py::test_igbt_types_are_the_only_part3_ambiguous_rows).
    amb = [k for k in sn.all_keys()
           if sn.base_row(k).edition == sn.EDITIONS["4"] and sn.pivot(k).ambiguous]
    assert amb == [("other_passive", "saw", "filter")]
    assert sn.pivot(amb[0]).alternatives == (("other_passive", "saw_vco", "standard"),)


def test_cross_validate_rejects_table1_table5_disagreement():
    key = (C, "ceramic", "ldc")
    bad_row = dataclasses.replace(sn.BASE_RATES[key], u_ref_over_u_max=0.8)
    with pytest.raises(StandardDataError, match="Table 1"):
        sn.cross_validate({**sn.BASE_RATES, key: bad_row}, sn.STRESS, sn.PIVOT, _TAXONOMY)


def test_cross_validate_rejects_pi_t_without_theta_1():
    key = ("resistor", "metal_film", "standard")
    bad_row = dataclasses.replace(sn.BASE_RATES[key], theta_1=None, theta_basis=None)
    with pytest.raises(StandardDataError, match="theta_1"):
        sn.cross_validate({**sn.BASE_RATES, key: bad_row}, sn.STRESS, sn.PIVOT, _TAXONOMY)


def test_cross_validate_rejects_missing_type():
    base = dict(sn.BASE_RATES)
    base.pop(("other_passive", "fuse", "standard"))
    with pytest.raises(StandardDataError, match="keys"):
        sn.cross_validate(base, sn.STRESS, sn.PIVOT, _TAXONOMY)


def test_cross_validate_rejects_unknown_pivot_target():
    key = ("other_passive", "fuse", "standard")
    bad = dataclasses.replace(sn.PIVOT[key], maps_to=("other_passive", "nope", "nope"))
    with pytest.raises(StandardDataError, match="IEC 61709"):
        sn.cross_validate(sn.BASE_RATES, sn.STRESS, {**sn.PIVOT, key: bad}, _TAXONOMY)
