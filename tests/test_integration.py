# tests/test_integration.py
"""
End-to-end HTTP integration tests via FastAPI TestClient.

Exercises the full stack: router -> service -> operating stage -> ic ->
core -> response, plus the exception->HTTP mapping. Requires fastapi +
pydantic + httpx installed (run in the repo, not the pure-engine sandbox).

Numbers cross-checked against the golden-verified engine:
  FLASH memory, theta_op=85, table theta_ref (55): lambda_op ~= 52.1 FIT.
"""

import pytest
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)

URL = "/api/v1/failure-rate"


def _base(**overrides):
    body = {
        "base_norm": "Custom",
        "operating_norm": "IEC61709",
        "modes_norm": "Custom",
        "component": {
            "component_class": "memory",
            "technology": "mos_cmos_bicmos",
            "subtype": "flash",
        },
        "lambda_ref": 10.0,
        "theta_op": {"method": "direct", "theta_op": 85},
        "theta_ref": {"method": "table"},
    }
    body.update(overrides)
    return body


def test_health():
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "healthy"


def test_flash_memory_happy_path():
    r = client.post(URL, json=_base())
    assert r.status_code == 200, r.text
    b = r.json()["breakdown"]
    assert abs(b["lambda_op"] - 52.1) < 0.5
    assert "pi_T" in b["factors"] and "pi_U" not in b["factors"]  # memory: no pi_U
    assert b["detail"]["constant_set"] == "special"
    assert "pi_T_formula" in b["detail"] and "Eq 6" in b["detail"]["pi_T_formula"]
    assert "pi_U_formula" in b["detail"]
    steps = b["detail"]["pi_T_steps"]
    assert isinstance(steps, list) and len(steps) == 3
    assert steps[-1]["label"] == "pi_T"
    assert "expr" in steps[0] and "value" in steps[0]
    assert b["operating_norm"] == "IEC61709"


def test_cmos_logic_with_voltage():
    r = client.post(URL, json=_base(
        component={"component_class": "logic", "technology": "cmos",
                   "subtype": "logic_analog_switch_bus"},
        theta_op={"method": "direct", "theta_op": 85},
        voltage={"u_op": 5},
    ))
    assert r.status_code == 200, r.text
    b = r.json()["breakdown"]
    assert "pi_U" in b["factors"]
    assert b["detail"]["pi_u_form"] == "cmos_absolute"


def test_computed_theta_op():
    r = client.post(URL, json=_base(
        theta_op={"method": "computed", "theta_amb": 40, "p_op": 0.3, "r_th_amb": 50},
    ))
    assert r.status_code == 200, r.text
    b = r.json()["breakdown"]
    assert b["theta_op_method"] == "computed"
    assert abs(b["theta_op"] - 55.0) < 1e-6  # 40 + 0.3*50


def test_custom_theta_ref_flags():
    r = client.post(URL, json=_base(
        theta_ref={"method": "custom", "ref_ambient": 40, "p_ref": 0.5, "r_th_amb": 30},
    ))
    assert r.status_code == 200, r.text
    b = r.json()["breakdown"]
    assert b["theta_ref_method"] == "custom"
    assert any("custom reference" in f for f in b["warnings"])


def test_taxonomy_miss_422():
    r = client.post(URL, json=_base(
        component={"component_class": "memory", "technology": "ferroelectric",
                   "subtype": "fram"},
    ))
    assert r.status_code == 422, r.text


def test_missing_voltage_on_cmos_422():
    # CMOS row needs U_op; omit it.
    r = client.post(URL, json=_base(
        component={"component_class": "logic", "technology": "cmos",
                   "subtype": "bus_driver_receiver"},
    ))
    assert r.status_code == 422, r.text


def test_unsupported_operating_norm_501():
    # MILHDBK is a real future norm this build does not wire; SN29500 no longer
    # qualifies as an example -- Task 9 wires it as a real operating provider.
    r = client.post(URL, json=_base(operating_norm="MILHDBK"))
    assert r.status_code == 501, r.text


def test_rated_temp_exceeded_flags_but_computes():
    r = client.post(URL, json=_base(
        theta_op={"method": "direct", "theta_op": 150},
        rated_junction_temp=125,
    ))
    assert r.status_code == 200, r.text
    b = r.json()["breakdown"]
    assert any("exceeds the rated junction temperature" in f for f in b["warnings"])


# --- Custom operating norm (direct lambda_op pass-through) -------------------

def test_custom_operating_passthrough():
    """operating=Custom returns the user-supplied lambda_op verbatim, with a
    flag noting no derating, and echoes any asserted factors."""
    body = {
        "base_norm": "Custom",
        "operating_norm": "Custom",
        "modes_norm": "Custom",
        "custom_operating": {
            "lambda_op": 37.5,
            "factors": {"pi_T": 2.0, "pi_U": 1.5},
            "note": "vendor datasheet",
        },
    }
    r = client.post("/api/v1/failure-rate", json=body)
    assert r.status_code == 200, r.text
    b = r.json()["breakdown"]
    assert b["lambda_op"] == 37.5
    assert b["operating_norm"] == "Custom"
    assert b["factors"]["pi_T"] == 2.0
    assert any("custom" in f.lower() for f in b["flags"])