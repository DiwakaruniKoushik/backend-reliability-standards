# tests/test_theta_derating.py
"""Feature 10, D13: SN 29500-4 §4.2 resistor self-heating with the datasheet knee."""
import pytest
from pydantic import ValidationError

from app.models.failure_rate import FailureRateRequest
from app.standards.inputs import collapse_theta_op


def _req(**top):
    return FailureRateRequest.model_validate({
        "base_norm": "Custom", "operating_norm": "IEC61709", "modes_norm": "Custom",
        "lambda_ref": 1.0,
        "component": {"component_class": "resistor", "technology": "metal_film", "subtype": "standard"},
        "theta_op": {"method": "derating", **top}})


def test_derating_adds_the_knee_based_rise():
    theta, method = collapse_theta_op(_req(theta_amb=40.0, theta_max=155.0, theta_br=70.0, p_op=0.125, p_rat=0.25))
    assert method == "derating"
    assert theta == pytest.approx(40.0 + (155.0 - 70.0) * 0.5)


def test_a_knee_above_the_maximum_is_rejected():
    with pytest.raises(ValidationError):
        _req(theta_amb=40.0, theta_max=70.0, theta_br=100.0, p_op=0.1, p_rat=0.25)


def test_the_breakdown_reports_the_method():
    from app.deps import get_failure_rate_service
    bd = get_failure_rate_service().calculate(
        _req(theta_amb=40.0, theta_max=155.0, theta_br=70.0, p_op=0.1, p_rat=0.25)).breakdown
    assert bd.theta_op_method == "derating"
    assert bd.theta_op == pytest.approx(40.0 + 85.0 * 0.4)
