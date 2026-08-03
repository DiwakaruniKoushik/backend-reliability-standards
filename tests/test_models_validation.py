# tests/test_models_validation.py
"""
Request-schema validation tests -- the pydantic layer only.

Confirms the tagged discriminated unions reject both/neither and wrong-shape,
and that bad enum values are rejected. Requires pydantic (run in the repo).
"""

import pytest
from pydantic import ValidationError

from app.models.failure_rate import FailureRateRequest


def _base(**overrides):
    body = dict(
        base_norm="Custom",
        operating_norm="IEC61709",
        modes_norm="Custom",
        component=dict(component_class="memory", technology="mos_cmos_bicmos", subtype="flash"),
        lambda_ref=10.0,
        theta_op={"method": "direct", "theta_op": 85},
    )
    body.update(overrides)
    return body


def test_valid_direct_theta_op():
    req = FailureRateRequest(**_base())
    assert req.theta_op.method == "direct"
    # theta_ref defaults to table
    assert req.theta_ref.method == "table"


def test_valid_computed_theta_op():
    req = FailureRateRequest(**_base(
        theta_op={"method": "computed", "theta_amb": 40, "p_op": 0.5, "r_th_amb": 30},
    ))
    assert req.theta_op.method == "computed"
    assert req.theta_op.p_op == 0.5


def test_reject_untagged_theta_op():
    # no "method" discriminator -> rejected
    with pytest.raises(ValidationError):
        FailureRateRequest(**_base(theta_op={"theta_op": 85}))


def test_reject_direct_tag_with_computed_fields():
    # method=direct but supplies computed fields and omits theta_op -> rejected
    with pytest.raises(ValidationError):
        FailureRateRequest(**_base(
            theta_op={"method": "direct", "theta_amb": 40, "p_op": 0.5, "r_th_amb": 30},
        ))


def test_reject_unknown_norm_enum():
    with pytest.raises(ValidationError):
        FailureRateRequest(**_base(base_norm="FIDES"))


def test_custom_theta_ref_default_ambient():
    req = FailureRateRequest(**_base(
        theta_ref={"method": "custom", "p_ref": 0.4, "r_th_amb": 30},
    ))
    assert req.theta_ref.method == "custom"
    assert req.theta_ref.ref_ambient == 40.0  # default


def test_reject_negative_lambda_ref():
    with pytest.raises(ValidationError):
        FailureRateRequest(**_base(lambda_ref=-1.0))


# --- Custom operating norm (multi-standard) ---------------------------------

def test_custom_operating_requires_custom_block():
    # operating=Custom but no custom_operating -> rejected by the validator
    with pytest.raises(ValidationError):
        FailureRateRequest(
            base_norm="Custom",
            operating_norm="Custom",
            modes_norm="Custom",
            # no component/theta_op needed for Custom, but custom_operating missing
        )


def test_custom_operating_valid_minimal():
    # operating=Custom with a direct lambda_op, no component/theta_op required
    req = FailureRateRequest(
        base_norm="Custom",
        operating_norm="Custom",
        modes_norm="Custom",
        custom_operating={"lambda_op": 42.0},
    )
    assert req.operating_norm.value == "Custom"
    assert req.custom_operating.lambda_op == 42.0
    assert req.component is None
    assert req.theta_op is None


def test_custom_operating_with_factors_and_note():
    req = FailureRateRequest(
        base_norm="Custom",
        operating_norm="Custom",
        modes_norm="Custom",
        custom_operating={
            "lambda_op": 30.0,
            "factors": {"pi_T": 2.0, "pi_U": 1.5},
            "note": "vendor datasheet",
        },
    )
    assert req.custom_operating.factors["pi_T"] == 2.0
    assert req.custom_operating.note == "vendor datasheet"


def test_iec61709_rejects_custom_operating_block():
    # IEC61709 must not carry a custom_operating block
    with pytest.raises(ValidationError):
        FailureRateRequest(**_base(custom_operating={"lambda_op": 10.0}))


def test_iec61709_requires_component_and_theta_op():
    # IEC61709 without component -> rejected
    body = _base()
    body.pop("component")
    with pytest.raises(ValidationError):
        FailureRateRequest(**body)