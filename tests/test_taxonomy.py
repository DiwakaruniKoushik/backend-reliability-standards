# tests/test_taxonomy.py
"""
Taxonomy structural guards. These do NOT check numeric golden values (that is
test_pi_t_golden.py etc.) -- they check that every row is well-formed and that
family-local fields carry only values that family's plugin can decode.

The row-shape guard is FAMILY-DISPATCHED: each family has its own explicit
branch, so a mistagged constant_set (or a new family's rows falling into the
wrong bucket) fails loudly here rather than being silently accepted.
"""

from __future__ import annotations

import pytest

from app.engine.taxonomy import all_keys, lookup

ALL_KEYS = all_keys()

# Expected total: 58 IC + 35 discrete + 54 optoelectronic = 147.
_EXPECTED_ROW_COUNT = 225

# Family-local constant_set value spaces (must match each plugin's decoder).
_IC_CONSTANT_SETS = {"general", "special"}
_DISCRETE_CONSTANT_SETS = {"transistor_hf_diode", "diode_power"}
_OPTO_CONSTANT_SETS = {
    "rx_si", "rx_inp", "rx_ge",
    "led", "ired_algaas", "ired_inp",
    "laser_gaas", "laser_inp",
    "optocoupler", "waveguide", "transceiver",
}
_CAP_CONSTANT_SETS = {
    "cap_paper_metallized_film", "cap_polycarbonate", "cap_polystyrene_pp_pet",
    "cap_glass", "cap_mica", "cap_ceramic", "cap_hybrid_deposited",
    "cap_alu_nonsolid", "cap_alu_solid", "cap_tantalum_nonsolid",
    "cap_tantalum_solid", "cap_variable",
}
_RESISTOR_CONSTANT_SETS = {"resistor"}
_INDUCTOR_CONSTANT_SETS = {"inductor"}

# Rows legitimately carrying theta_ref=None (no tabulated reference temp):
#   - discrete: the specialized/custom power-semi leaf (consult manufacturer)
#   - opto: consult-manufacturer rows (transmitter modules, LCD/VFD displays,
#     EDFA, and the Table-29 consult-mfr sub-equipment)
# Passive opto Eq-20 rows may also carry None (theta_ref is moot for them).
_ALLOWED_NONE_THETA_REF = {
    ("power_semiconductor", "specialized", "standard"),
    ("opto_emitter", "transmitter_module", "gaas"),
    ("opto_emitter", "transmitter_module", "inp"),
    ("opto_emitter", "display_lcd_vfd", "standard"),
    ("opto_emitter", "fibre_edfa", "standard"),
    ("opto_transceiver", "transceiver", "xponder_long_haul"),
    ("opto_transceiver", "osa", "standard"),
    ("opto_transceiver", "dispersion_compensator", "standard"),
    ("opto_transceiver", "wavelength_switch", "standard"),
    ("opto_transceiver", "wavelength_blocker", "standard"),
}


def test_taxonomy_nonempty():
    assert len(ALL_KEYS) == _EXPECTED_ROW_COUNT, (
        f"expected {_EXPECTED_ROW_COUNT} rows "
        f"(58 IC + 35 discrete + 54 opto), got {len(ALL_KEYS)}"
    )


@pytest.mark.parametrize("key", ALL_KEYS)
def test_row_shape(key):
    row = lookup(*key)
    family = row["family"]
    assert family in ("ic", "discrete_semi", "optoelectronic", "capacitor", "resistor", "inductor", "microwave", "other_passive", "electrical_connection", "connector", "relay", "switch", "lamp")

    # --- theta_ref: a real temperature, OR None for a known consult-mfr /
    #     passive leaf. Any OTHER None is a transcription slip -> fail loud.
    theta_ref = row["theta_ref"]
    if theta_ref is None:
        assert key in _ALLOWED_NONE_THETA_REF, (
            f"{key} has theta_ref=None but is not a known consult-manufacturer "
            f"/ passive leaf"
        )
    else:
        assert isinstance(theta_ref, (int, float))
        # Discrete microwave/power types reach 160 C; opto tops out at 75.
        assert 30 <= theta_ref <= 160

    # --- constant_set: family-local value space. Dispatch by family so a
    #     cross-family leak (e.g. an IC row carrying an opto tag) is caught.
    cs = row["constant_set"]
    if family == "ic":
        assert cs in _IC_CONSTANT_SETS, f"{key} IC constant_set {cs!r} invalid"
    elif family == "discrete_semi":
        assert cs in _DISCRETE_CONSTANT_SETS, f"{key} discrete constant_set {cs!r} invalid"
    elif family == "optoelectronic":
        # Opto passive (Eq-20) rows carry constant_set=None; all others name an
        # OPTO_EA1 key.
        assert cs is None or cs in _OPTO_CONSTANT_SETS, (
            f"{key} opto constant_set {cs!r} invalid (expected an OPTO_EA1 key or None)"
        )
    elif family == "capacitor":
        assert cs in _CAP_CONSTANT_SETS, (
            f"{key} capacitor constant_set {cs!r} invalid"
        )
    elif family == "resistor":
        assert cs in _RESISTOR_CONSTANT_SETS, (
            f"{key} resistor constant_set {cs!r} invalid"
        )
    elif family == "inductor":
        assert cs in _INDUCTOR_CONSTANT_SETS, (
            f"{key} inductor constant_set {cs!r} invalid"
        )
    elif family == "microwave":
        # Microwave devices have NO stress model (Table 47 / 12.2): constant_set
        # is None and there is no voltage/current spec.
        assert cs is None, f"{key} microwave constant_set must be None, got {cs!r}"
        assert row.get("voltage_spec") is None, f"{key} microwave must carry no voltage_spec"
    elif family == "other_passive":
        # Other passive components have NO stress model (Table 48 / 13.2): same
        # shape as microwave -- constant_set None, no voltage/current spec.
        assert cs is None, f"{key} other_passive constant_set must be None, got {cs!r}"
        assert row.get("voltage_spec") is None, f"{key} other_passive must carry no voltage_spec"
    elif family == "electrical_connection":
        # No stress model (Table 49 / 14.2). constant_set None, no voltage spec.
        # cross_section_mm2 is per-type metadata: either None (solder, wire bond)
        # or a {"min", "max"} range (descriptive; not used in the computation).
        assert cs is None, f"{key} electrical_connection constant_set must be None, got {cs!r}"
        assert row.get("voltage_spec") is None, f"{key} electrical_connection must carry no voltage_spec"
        xs = row.get("cross_section_mm2", "MISSING")
        assert xs is None or (isinstance(xs, dict) and set(xs) == {"min", "max"}), (
            f"{key} cross_section_mm2 must be None or {{'min','max'}}, got {xs!r}"
        )
    elif family == "connector":
        # Connectors and sockets have NO stress model (Table 50 / 15.2).
        assert cs is None, f"{key} connector constant_set must be None, got {cs!r}"
        assert row.get("voltage_spec") is None, f"{key} connector must carry no voltage_spec"
    elif family == "relay":
        # Relays: lambda = lambda_ref * pi_ES * pi_S * pi_T (Eq 32). constant_set
        # is the family marker "relay"; voltage_spec None (no pi_U). relay_class
        # must be present, a known class, and match the technology.
        assert cs == "relay", f"{key} relay constant_set must be 'relay', got {cs!r}"
        assert row.get("voltage_spec") is None, f"{key} relay must carry no voltage_spec"
        rc = row.get("relay_class", "MISSING")
        assert rc in ("low_current", "general_purpose", "automotive"), (
            f"{key} relay_class must be a known class, got {rc!r}"
        )
        assert rc == key[1], f"{key} relay_class {rc!r} must match technology {key[1]!r}"
    elif family == "switch":
        # Switches and push-buttons: lambda = lambda_ref * pi_ES (Eq 35), pi_ES
        # only. constant_set is the family marker "switch"; voltage_spec None.
        # switch_category must be present, a known category, matching technology.
        assert cs == "switch", f"{key} switch constant_set must be 'switch', got {cs!r}"
        assert row.get("voltage_spec") is None, f"{key} switch must carry no voltage_spec"
        sc = row.get("switch_category", "MISSING")
        assert sc in ("dip_fix_coding_foil", "light_current", "higher_load"), (
            f"{key} switch_category must be a known category, got {sc!r}"
        )
        assert sc == key[1], f"{key} switch_category {sc!r} must match technology {key[1]!r}"
    else:  # lamp
        # Signal and pilot lamps: lambda = lambda_ref * pi_U (Eq 36), pi_U only.
        # constant_set is the family marker "lamp"; voltage_spec "ratio" (lamps
        # use U_op/U_rat). lamp_type must be present, a known type, matching
        # technology.
        assert cs == "lamp", f"{key} lamp constant_set must be 'lamp', got {cs!r}"
        vs = row.get("voltage_spec")
        assert isinstance(vs, dict) and vs.get("kind") == "ratio", (
            f"{key} lamp voltage_spec must be {{'kind': 'ratio'}}, got {vs!r}"
        )
        lt = row.get("lamp_type", "MISSING")
        assert lt in ("incandescent_signal", "halogen", "incandescent_hv_traffic", "glow"), (
            f"{key} lamp_type must be a known type, got {lt!r}"
        )
        assert lt == key[1], f"{key} lamp_type {lt!r} must match technology {key[1]!r}"

    # --- opto passive rows (constant_set None) must NOT carry a stress factor:
    #     no voltage/current spec (they are Eq-20, lambda_op = lambda_ref).
    if family == "optoelectronic" and cs is None:
        assert row.get("voltage_spec") is None, f"{key} passive opto must not carry pi_U"
        assert row.get("current_spec") is None, f"{key} passive opto must not carry pi_I"


def test_lookup_miss_returns_none():
    assert lookup("nonexistent", "x", "y") is None


def test_all_keys_are_triples():
    for key in ALL_KEYS:
        assert isinstance(key, tuple) and len(key) == 3