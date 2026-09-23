import pytest
from pydantic import ValidationError

from app.models.failure_rate import FailureRateRequest
from app.models.reliability_document import DocumentCreate

MKT = {"component_class": "capacitor", "technology": "metallized_film", "subtype": "pet"}
PIVOT_MKT = {"component_class": "capacitor", "technology": "film", "subtype": "paper_metallized"}


def _req(**kw):
    body = {"base_norm": "SN29500", "operating_norm": "SN29500", "modes_norm": "Custom",
            "base_component": MKT}
    body.update(kw)
    return FailureRateRequest.model_validate(body)


def test_operating_component_autofilled_from_same_vocabulary_base():
    r = _req()
    assert r.operating_component is not None
    assert r.operating_component.model_dump() == MKT


def test_c1_stale_operating_component_is_overridden_by_base_component():
    """C1: when base and operating share a vocabulary, base_component is the
    single source of truth -- a stale operating_component (e.g. left over
    after a base-type change) must never survive validation, even though it
    was explicitly sent."""
    stale = {"component_class": "resistor", "technology": "metal_film", "subtype": "standard"}
    r = _req(operating_component=stale)
    assert r.operating_component is not None
    assert r.operating_component.model_dump() == MKT
    assert r.operating_component.model_dump() != stale


def test_sn_operating_under_other_base_requires_operating_component():
    with pytest.raises(ValidationError, match="operating_component"):
        FailureRateRequest.model_validate({
            "base_norm": "Custom", "operating_norm": "SN29500", "lambda_ref": 1,
        })


def test_sn_operating_does_not_require_theta_op_at_validation():
    # a Table 4 part needs no temperature; the engine enforces need per type
    assert _req().theta_op is None


def test_sn_base_requires_base_component():
    with pytest.raises(ValidationError, match="base_component"):
        FailureRateRequest.model_validate({"base_norm": "SN29500", "operating_norm": "SN29500"})


def test_iec61709_operating_messages_unchanged():
    with pytest.raises(ValidationError, match="operating_norm 'IEC61709' requires a 'component'"):
        FailureRateRequest.model_validate({"base_norm": "Custom", "operating_norm": "IEC61709"})
    with pytest.raises(ValidationError, match="operating_norm 'IEC61709' requires 'theta_op'"):
        FailureRateRequest.model_validate({
            "base_norm": "Custom", "operating_norm": "IEC61709", "component": PIVOT_MKT})


def test_new_fields_validate():
    r = _req(element_count=8, quality_grade="GP", duty_cycle={"w": 0.25, "theta_0": 30})
    assert (r.element_count, r.quality_grade, r.duty_cycle.w, r.duty_cycle.theta_0) == (8, "GP", 0.25, 30)
    for bad in ({"element_count": 0}, {"quality_grade": "XX"}, {"duty_cycle": {"w": 1.5}},
                {"duty_cycle": {"w": -0.1}}):
        with pytest.raises(ValidationError):
            _req(**bad)


def test_unwired_operating_norm_still_validates_for_501():
    FailureRateRequest.model_validate({"base_norm": "Custom", "operating_norm": "MILHDBK"})


def _doc(**kw):
    body = {"name": "d", "baseNorm": "SN29500", "operatingNorm": "SN29500", "modesNorm": "Custom"}
    body.update(kw)
    return DocumentCreate.model_validate(body)


def test_document_sn_combinations():
    _doc()
    _doc(modesNorm="IEC61709", environment="E2")
    with pytest.raises(ValidationError, match="environment"):
        _doc(modesNorm="IEC61709")
