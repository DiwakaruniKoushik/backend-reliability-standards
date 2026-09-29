"""Feature 9, D4: a missing mode-only input never blocks lambda_op."""
import pytest

from app.engine.exceptions import MissingRequiredInput
from app.models.failure_rate import FailureRateRequest
from app.deps import get_failure_rate_service


def _req(**extra):
    body = {
        "base_norm": "Custom", "operating_norm": "IEC61709", "modes_norm": "IEC61709",
        "environment": "E2", "lambda_ref": 1.0,
        "component": {"component_class": "capacitor", "technology": "ceramic", "subtype": "standard"},
        "theta_op": {"method": "direct", "theta_op": 40.0},
        "voltage": {"u_op_over_u_rat": 0.5},
    }
    body.update(extra)
    return FailureRateRequest.model_validate(body)


def test_lambda_is_computed_and_the_split_waits_for_the_input():
    bd = get_failure_rate_service().calculate(_req()).breakdown
    assert bd.lambda_op > 0
    assert bd.modes == []
    assert bd.modes_detail["status"] == "needs_input"
    assert bd.modes_detail["input"] == "ceramic_class"
    assert any("Failure-modes step" in w for w in bd.warnings)


def test_with_the_input_the_split_is_unchanged():
    bd = get_failure_rate_service().calculate(_req(failure_mode={"ceramic_class": "class1"})).breakdown
    assert [m.percent for m in bd.modes] == [70.0, 10.0, 20.0]


def test_a_missing_environment_is_still_a_hard_error():
    with pytest.raises(MissingRequiredInput):
        get_failure_rate_service().calculate(_req(environment=None))
