"""Q27: per-component WARNINGS are separate from method NOTES.

`breakdown.warnings` carries findings about THIS component's inputs -- a value
held at a tabulated floor, a value outside the tabulated range, a rated
temperature exceeded, a custom reference temperature, an input supplied but not
used. The UI renders every one. `breakdown.flags` keeps the audit/method notes
that read the same for every component of a type, which the UI does not render.
A message lives in exactly one of the two lists."""

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)
URL = "/api/v1/failure-rate"


def T(cc, tech, st):
    return {"component_class": cc, "technology": tech, "subtype": st}


def _post(body):
    r = client.post(URL, json=body)
    assert r.status_code == 200, r.text
    return r.json()["breakdown"]


def _sn(base_component, **extra):
    return _post({"base_norm": "SN29500", "operating_norm": "SN29500", "modes_norm": "Custom",
                  "base_component": base_component, **extra})


def _has(msgs, needle):
    return any(needle in m for m in msgs)


# --- SN 29500 operating: hold-and-flag cases are warnings ---------------------

def test_sn_voltage_held_at_floor_is_a_warning():
    b = _sn(T("logic", "cmos_b_logic", "ssi_msi"),
            theta_op={"method": "direct", "theta_op": 60}, voltage={"u_op": 2.5})
    assert _has(b["warnings"], "held at U = 3")
    assert not _has(b["flags"], "held at U = 3")


def test_sn_ratio_held_at_floor_is_a_warning():
    b = _sn(T("capacitor", "metallized_film", "pet"),
            theta_op={"method": "direct", "theta_op": 70},
            voltage={"u_op_over_u_rat": 0.05}, quality_grade="GP")
    assert _has(b["warnings"], "below the lowest tabulated ratio")
    assert not _has(b["flags"], "below the lowest tabulated ratio")


def test_sn_temperature_held_at_floor_is_a_warning():
    b = _sn(T("resistor", "metal_film", "standard"),
            theta_op={"method": "direct", "theta_op": 10})
    assert _has(b["warnings"], "below the lowest tabulated temperature")
    assert not _has(b["flags"], "below the lowest tabulated temperature")


def test_sn_ignored_input_is_a_warning():
    b = _sn(T("resistor", "metal_film", "standard"),
            theta_op={"method": "direct", "theta_op": 80}, quality_grade="GP")
    assert _has(b["warnings"], "quality_grade ignored")
    assert not _has(b["flags"], "quality_grade ignored")


def test_sn_element_count_ignored_is_a_warning():
    b = _sn(T("resistor", "metal_film", "standard"),
            theta_op={"method": "direct", "theta_op": 80}, element_count=4)
    assert _has(b["warnings"], "element_count (4) ignored")
    assert not _has(b["flags"], "element_count (4) ignored")


def test_sn_in_range_component_has_no_warnings_but_keeps_its_notes():
    b = _sn(T("resistor", "metal_film", "standard"),
            theta_op={"method": "direct", "theta_op": 80})
    assert b["warnings"] == []
    assert _has(b["flags"], "Base failure rate")


def test_sn_no_stress_factor_note_stays_a_flag():
    b = _sn(T("other_passive", "fuse", "standard"))
    assert b["warnings"] == []
    assert _has(b["flags"], "no stress factors")


# --- IEC 61709 operating: the two per-component cases are warnings ------------

_FLASH_61709 = {
    "base_norm": "Custom", "operating_norm": "IEC61709", "modes_norm": "Custom",
    "component": T("memory", "mos_cmos_bicmos", "flash"), "lambda_ref": 10.0,
    "theta_op": {"method": "direct", "theta_op": 85}, "theta_ref": {"method": "table"},
}


def test_iec61709_rated_temp_exceeded_is_a_warning():
    b = _post({**_FLASH_61709, "theta_op": {"method": "direct", "theta_op": 150},
               "rated_junction_temp": 125})
    assert _has(b["warnings"], "exceeds the rated junction temperature")
    assert not _has(b["flags"], "exceeds the rated junction temperature")


def test_iec61709_custom_theta_ref_is_a_warning():
    b = _post({**_FLASH_61709, "theta_ref": {"method": "custom", "ref_ambient": 40,
                                             "p_ref": 0.5, "r_th_amb": 30}})
    assert _has(b["warnings"], "custom reference")
    assert not _has(b["flags"], "custom reference")


def test_iec61709_pi_u_below_table_floor_is_a_warning():
    b = _post({**_FLASH_61709, "component": T("logic", "cmos", "bus_driver_receiver"),
               "voltage": {"u_op": 1.0}})
    assert _has(b["warnings"], "below the pi_U table floor")
    assert not _has(b["flags"], "below the pi_U table floor")


def test_iec61709_unused_input_is_a_warning():
    b = _post({**_FLASH_61709, "quality_grade": "GP"})
    assert _has(b["warnings"], "quality_grade ignored")
    assert not _has(b["flags"], "quality_grade ignored")


def test_iec61709_ordinary_component_has_no_warnings():
    assert _post(_FLASH_61709)["warnings"] == []


def test_custom_operating_unused_input_is_a_warning():
    b = _post({"base_norm": "Custom", "operating_norm": "Custom", "modes_norm": "Custom",
               "lambda_ref": 1.0, "custom_operating": {"lambda_op": 3.0},
               "drift_sensitive": True})
    assert _has(b["warnings"], "drift_sensitive ignored")
    assert _has(b["flags"], "supplied directly")
