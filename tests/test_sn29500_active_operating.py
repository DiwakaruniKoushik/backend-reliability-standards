# tests/test_sn29500_active_operating.py
"""Task 23: SN 29500-2/-3 active-component operating factors -- absolute-
voltage pi_U (VoltageAbsoluteGroup, eq. 4.5/4.6 CMOS B), pi_D drift
sensitivity (eq. 4.3, D35, never defaulted), and the base norm's bracketed-
value flag. Expected numeric values are from the brief (computed from the
equations on 2026-09-23; rel 1e-12), using the real SN 29500-2/-3 triples
(base_rates_part2.yaml / base_rates_part3.yaml)."""

import pytest
from fastapi.testclient import TestClient

from app.engine.exceptions import MissingRequiredInput
from app.engine.stages.base.sn29500 import SN29500BaseNorm
from app.engine.stages.operating.sn29500 import SN29500OperatingNorm
from app.main import app

NORM = SN29500OperatingNorm()
client = TestClient(app)


def _compute(key, **kw):
    cc, tech, st = key
    return NORM.compute(component_class=cc, technology=tech, subtype=st, **kw)


CMOS_B = ("logic", "cmos_b_logic", "ssi_msi")
OPAMP = ("analog", "opamp_bipolar_bifet", "t1_le_30")
BJT = ("transistor", "bipolar_universal", "standard")
DIODE = ("diode", "universal", "standard")
DRAM = ("memory", "mos_dram", "c5_2m_4m")
FLASH = ("memory", "mos_flash", "c3_128k_256k")
THYRISTOR = ("power_semiconductor", "thyristor", "standard")
IMPATT = ("diode", "microwave_power", "impatt")
DRAM_PIVOT = {"component_class": "memory", "technology": "mos_cmos_bicmos", "subtype": "ram_dynamic"}


def _t(key):
    return dict(zip(("component_class", "technology", "subtype"), key))


# --- 1/2: CMOS B logic, absolute-voltage pi_U (eq. 4.5/4.6) -----------------

def test_cmos_b_absolute_voltage_pi_u():
    b = _compute(CMOS_B, lambda_ref=3, theta_op=60, u_op=3.3)
    assert b.factors["pi_U"] == pytest.approx(0.8436648165963836, rel=1e-12)
    assert b.factors["pi_T"] == pytest.approx(1.824847168262132, rel=1e-12)
    assert b.lambda_op == pytest.approx(4.618678054584904, rel=1e-12)
    assert b.detail["pi_u_form"] == "voltage_absolute"
    assert b.detail["C1"] == 0.1 and b.detail["C2"] == 1 and b.detail["U_ref"] == 5
    assert b.detail["u_used"] == 3.3
    assert b.detail["model"] == "pi_U*pi_T"


def test_cmos_b_voltage_held_below_3v():
    b = _compute(CMOS_B, lambda_ref=3, theta_op=45, u_op=2.5)
    assert b.factors["pi_U"] == pytest.approx(0.8187307530779818, rel=1e-12)
    assert b.lambda_op == pytest.approx(2.4561922592339456, rel=1e-12)
    assert b.detail["u_used"] == 3
    assert any("is below the lowest tabulated voltage" in f for f in b.warnings)


# --- 3/4: pi_D drift sensitivity on ICs and discretes (eq. 4.3, D35) --------

def test_opamp_bipolar_bifet_drift_yes():
    b = _compute(OPAMP, lambda_ref=3, theta_op=70, u_op_over_u_max=0.5, drift_sensitive=True)
    assert b.factors["pi_U"] == pytest.approx(0.7984090003457802, rel=1e-12)
    assert b.factors["pi_T"] == pytest.approx(1.835539669671812, rel=1e-12)
    assert b.factors["pi_D"] == 2.0
    assert b.lambda_op == pytest.approx(8.79306835654617, rel=1e-12)
    assert b.detail["drift_sensitive"] is True
    assert b.detail["model"] == "pi_U*pi_T*pi_D"


def test_bipolar_universal_transistor_drift_no():
    b = _compute(BJT, lambda_ref=3, theta_op=80, u_op_over_u_max=0.8, drift_sensitive=False)
    assert b.factors["pi_U"] == pytest.approx(1.2578605153114355, rel=1e-12)
    assert b.factors["pi_T"] == pytest.approx(2.7775083617994016, rel=1e-12)
    assert b.factors["pi_D"] == 1.0
    assert b.lambda_op == pytest.approx(10.48115429776445, rel=1e-12)
    assert b.detail["drift_sensitive"] is False


def test_universal_diode_drift_yes():
    b = _compute(DIODE, lambda_ref=1, theta_op=90, drift_sensitive=True)
    assert "pi_U" not in b.factors
    assert b.factors["pi_D"] == 2.0
    assert b.lambda_op == pytest.approx(7.82800287708464, rel=1e-12)
    assert b.detail["model"] == "pi_T*pi_D"


# --- 6/7: ic_general / ic_special memories, no pi_U/pi_D --------------------

def test_mos_dram_2m_4m():
    b = _compute(DRAM, lambda_ref=10, theta_op=55 + 15)
    assert set(b.factors) == {"pi_T"}
    assert b.lambda_op == pytest.approx(18.35539669671812, rel=1e-12)


def test_flash_128k_256k_special():
    b = _compute(FLASH, lambda_ref=30, theta_op=70)
    assert set(b.factors) == {"pi_T"}
    assert b.lambda_op == pytest.approx(70.13524663789534, rel=1e-12)


# --- 8: thyristor + intermittent operation (pi_W unaffected by the model
# string / pi_D changes) ------------------------------------------------------

def test_thyristor_with_duty_cycle():
    b = _compute(THYRISTOR, lambda_ref=50, theta_op=100, duty_cycle_w=0.5, theta_0=40)
    assert b.factors["pi_W"] == pytest.approx(0.5036812366505447, rel=1e-12)
    assert b.lambda_op == pytest.approx(42.421340950320406, rel=1e-12)
    assert "pi_U" not in b.factors and "pi_D" not in b.factors


# --- 9/10: never-defaulted missing inputs -----------------------------------

def test_missing_drift_sensitive_on_opamp():
    with pytest.raises(MissingRequiredInput) as e:
        _compute(OPAMP, lambda_ref=3, theta_op=70, u_op_over_u_max=0.5)
    assert e.value.field_name == "drift_sensitive"


def test_missing_u_op_on_cmos_b():
    with pytest.raises(MissingRequiredInput) as e:
        _compute(CMOS_B, lambda_ref=3, theta_op=60)
    assert e.value.field_name == "voltage.u_op"


# --- 11: end to end ----------------------------------------------------------

def _post(body):
    r = client.post("/api/v1/failure-rate", json=body)
    assert r.status_code == 200, r.text
    return r.json()["breakdown"]


def test_e2e_opamp_sn_sn_custom():
    b = _post({
        "base_norm": "SN29500", "operating_norm": "SN29500", "modes_norm": "Custom",
        "base_component": _t(OPAMP),
        "theta_op": {"method": "direct", "theta_op": 70},
        "voltage": {"u_op_over_u_rat": 0.5}, "drift_sensitive": True,
    })
    assert b["lambda_op"] == pytest.approx(8.79306835654617, rel=1e-12)


def test_e2e_dram_sn_sn_custom():
    b = _post({
        "base_norm": "SN29500", "operating_norm": "SN29500", "modes_norm": "Custom",
        "base_component": _t(DRAM),
        "theta_op": {"method": "direct", "theta_op": 70},
    })
    assert b["lambda_op"] == pytest.approx(18.35539669671812, rel=1e-12)


def test_e2e_dram_sn_sn_iec61709_modes():
    b = _post({
        "base_norm": "SN29500", "operating_norm": "SN29500", "modes_norm": "IEC61709",
        "environment": "E2", "base_component": _t(DRAM), "component": DRAM_PIVOT,
        "theta_op": {"method": "direct", "theta_op": 70},
    })
    assert b["modes"] and sum(m["percent"] for m in b["modes"]) == pytest.approx(100)


# --- 12: bracketed base rate -------------------------------------------------

def test_impatt_bracketed_flag():
    result = SN29500BaseNorm().reference_rate(
        component_class=IMPATT[0], technology=IMPATT[1], subtype=IMPATT[2],
    )
    assert any("bracketed" in f.lower() for f in result.flags)


# --- 13: drift_sensitive is flagged ignored outside SN 29500 operating ------

def test_drift_sensitive_ignored_under_iec61709():
    b = _post({
        "base_norm": "Custom", "operating_norm": "IEC61709", "modes_norm": "Custom",
        "lambda_ref": 1.0, "component": _t(("resistor", "metal_film", "standard")),
        "theta_op": {"method": "direct", "theta_op": 80}, "drift_sensitive": True,
    })
    assert any("drift_sensitive ignored" in f for f in b["warnings"])
