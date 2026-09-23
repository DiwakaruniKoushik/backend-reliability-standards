import pytest
from fastapi.testclient import TestClient

from app.engine.ports import ModuleTaxonomyAdapter
from app.engine.stress_factors import pi_t
from app.engine.types import ReferenceConditions
from app.main import app
from app.models.failure_rate import FailureRateRequest
from app.services.failure_modes_service import FailureModesService
from app.standards import catalogue
from app.standards.providers import IEC61709Operating, base_providers, operating_providers

client = TestClient(app)


def _ids(axis):
    return {s.id for s in catalogue.providers_for(axis)}


def test_providers_match_the_catalogue():
    assert set(base_providers()) == _ids("base")
    # operating "Custom" is a service bypass (a direct lambda_op), not a provider
    assert set(operating_providers(ModuleTaxonomyAdapter())) | {"Custom"} == _ids("operating")
    modes = FailureModesService()
    assert {m for m in modes.known_norms()} == _ids("modes")


def test_iec61709_reconciles_a_base_rate_defined_elsewhere():
    req = FailureRateRequest.model_validate({
        "base_norm": "SN29500", "operating_norm": "IEC61709", "modes_norm": "Custom",
        "base_component": {"component_class": "resistor", "technology": "metal_film", "subtype": "standard"},
        "component": {"component_class": "resistor", "technology": "metal_film", "subtype": "standard"},
        "theta_op": {"method": "direct", "theta_op": 55},
    })
    b = IEC61709Operating(ModuleTaxonomyAdapter()).compute(
        req, lambda_ref=5.0, base_reference=ReferenceConditions(theta_ref=85),
        base_norm="SN29500", operating_norm="IEC61709", modes_norm="Custom")
    expected = 5.0 / pi_t(85, 55, 0.873, 0.16, 0.44)
    assert b.lambda_ref == pytest.approx(expected, rel=1e-12)
    assert b.detail["reference_conversion"]["from_theta_ref"] == 85


def test_iec61709_agreeing_reference_is_noted():
    body = {
        "base_norm": "SN29500", "operating_norm": "IEC61709", "modes_norm": "Custom",
        "base_component": {"component_class": "resistor", "technology": "metal_film", "subtype": "standard"},
        "component": {"component_class": "resistor", "technology": "metal_film", "subtype": "standard"},
        "theta_op": {"method": "direct", "theta_op": 80},
    }
    r = client.post("/api/v1/failure-rate", json=body)
    assert r.status_code == 200, r.text
    b = r.json()["breakdown"]
    assert b["lambda_ref"] == pytest.approx(0.2)
    assert b["lambda_op"] == pytest.approx(0.2 * pi_t(80, 55, 0.873, 0.16, 0.44), rel=1e-12)
    assert any("agree" in f for f in b["flags"])
    assert b["detail"]["base"]["edition"] == "SN 29500-4:2004-03"


def test_custom_theta_ref_under_sn_operating_is_422():
    body = {
        "base_norm": "SN29500", "operating_norm": "SN29500", "modes_norm": "Custom",
        "base_component": {"component_class": "resistor", "technology": "metal_film", "subtype": "standard"},
        "theta_op": {"method": "direct", "theta_op": 80},
        "theta_ref": {"method": "custom", "ref_ambient": 40, "p_ref": 0.1, "r_th_amb": 100},
    }
    r = client.post("/api/v1/failure-rate", json=body)
    assert r.status_code == 422 and "theta_ref" in r.text


@pytest.mark.parametrize("extra, needle", [
    ({"duty_cycle": {"w": 0.5, "theta_0": 30}}, "duty_cycle ignored"),
    ({"quality_grade": "GP"}, "quality_grade ignored"),
    ({"element_count": 3}, "element_count ignored"),
])
def test_unused_inputs_under_iec61709_are_flagged(extra, needle):
    body = {
        "base_norm": "Custom", "operating_norm": "IEC61709", "modes_norm": "Custom",
        "lambda_ref": 1.0,
        "component": {"component_class": "resistor", "technology": "metal_film", "subtype": "standard"},
        "theta_op": {"method": "direct", "theta_op": 80}, **extra,
    }
    r = client.post("/api/v1/failure-rate", json=body)
    assert r.status_code == 200, r.text
    assert any(needle in f for f in r.json()["breakdown"]["warnings"])


def test_unwired_norm_names_supported_ones():
    r = client.post("/api/v1/failure-rate", json={
        "base_norm": "Custom", "operating_norm": "MILHDBK", "lambda_ref": 1})
    assert r.status_code == 501
    assert "IEC61709" in r.json()["detail"] and "SN29500" in r.json()["detail"]
