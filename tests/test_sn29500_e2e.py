# tests/test_sn29500_e2e.py
"""Free mixing (spec D2) end to end: every axis combination SN takes part in."""

import pytest
from fastapi.testclient import TestClient

from app.engine.stages.base import iec62380
from app.engine.taxonomy import _TAXONOMY
from app.main import app

client = TestClient(app)
T = lambda c, t, s: {"component_class": c, "technology": t, "subtype": s}  # noqa: E731
MKT, MKT_PIVOT = T("capacitor", "metallized_film", "pet"), T("capacitor", "film", "paper_metallized")
MKT_PI = 5.22875044515297 * 1.4247388850677398 * 2   # pi_T(70) * pi_U(0.6) * pi_Q(GP)
MKT_OP = {"theta_op": {"method": "direct", "theta_op": 70},
          "voltage": {"u_op_over_u_rat": 0.6}, "quality_grade": "GP"}


def _post(body):
    r = client.post("/api/v1/failure-rate", json=body)
    assert r.status_code == 200, r.text
    return r.json()["breakdown"]


def test_sn_sn_with_iec61709_modes():
    b = _post({"base_norm": "SN29500", "operating_norm": "SN29500", "modes_norm": "IEC61709",
               "environment": "E2", "base_component": MKT, "component": MKT_PIVOT, **MKT_OP})
    assert b["lambda_op"] == pytest.approx(0.7 * MKT_PI, rel=1e-12)
    assert b["modes"] and sum(m["percent"] for m in b["modes"]) == pytest.approx(100)
    assert b["detail"]["base"]["edition"] == "SN 29500-4:2004-03"


def test_sn_sn_custom_modes_network():
    b = _post({"base_norm": "SN29500", "operating_norm": "SN29500", "modes_norm": "Custom",
               "base_component": T("resistor", "network", "standard"), "element_count": 8,
               "theta_op": {"method": "direct", "theta_op": 70}})
    assert b["lambda_op"] == pytest.approx(1.1300405285887536, rel=1e-12)
    assert b["modes"] == []


def test_sn_intermittent_operation():
    b = _post({"base_norm": "SN29500", "operating_norm": "SN29500", "modes_norm": "Custom",
               "base_component": T("capacitor", "aluminium_electrolytic", "non_solid"),
               "theta_op": {"method": "direct", "theta_op": 60}, "voltage": {"u_op_over_u_rat": 0.5},
               "quality_grade": "LL", "duty_cycle": {"w": 0.25, "theta_0": 30}})
    assert b["lambda_op"] == pytest.approx(4.05899204995947, rel=1e-12)


def test_iec62380_base_with_sn_operating():
    key = next(k for k in iec62380.all_keys()
               if "lambda_base" in iec62380.lookup(*k)
               and _TAXONOMY[iec62380.lookup(*k)["maps_to"]]["family"] == "capacitor")
    lam = iec62380.lookup(*key)["lambda_base"]
    b = _post({"base_norm": "IEC62380", "operating_norm": "SN29500", "modes_norm": "Custom",
               "base_component": T(*key), "operating_component": MKT, **MKT_OP})
    assert b["lambda_ref"] == pytest.approx(lam)              # 62380 states no theta_ref
    assert b["lambda_op"] == pytest.approx(lam * MKT_PI, rel=1e-12)
    assert any("IEC 62380" in f for f in b["flags"])


def test_custom_base_with_sn_operating_table4():
    b = _post({"base_norm": "Custom", "operating_norm": "SN29500", "modes_norm": "Custom",
               "lambda_ref": 3, "operating_component": T("other_passive", "fuse", "standard")})
    assert b["lambda_op"] == 3.0 and b["factors"] == {}


def test_sn_base_with_iec61709_operating_and_modes():
    b = _post({"base_norm": "SN29500", "operating_norm": "IEC61709", "modes_norm": "IEC61709",
               "environment": "E2", "base_component": MKT, "component": MKT_PIVOT,
               "theta_op": {"method": "direct", "theta_op": 70}, "voltage": {"u_op_over_u_rat": 0.6}})
    assert b["lambda_ref"] == pytest.approx(0.7)              # 40 C == 40 C: no conversion
    assert any("agree" in f for f in b["flags"]) and b["modes"]


def test_missing_quality_grade_is_422():
    r = client.post("/api/v1/failure-rate", json={
        "base_norm": "SN29500", "operating_norm": "SN29500", "base_component": MKT,
        "theta_op": {"method": "direct", "theta_op": 70}, "voltage": {"u_op_over_u_rat": 0.6}})
    assert r.status_code == 422 and "quality_grade" in r.text


def test_sn_modes_is_501():
    r = client.post("/api/v1/failure-rate", json={
        "base_norm": "SN29500", "operating_norm": "SN29500", "modes_norm": "SN29500",
        "base_component": MKT, **MKT_OP})
    assert r.status_code == 501
