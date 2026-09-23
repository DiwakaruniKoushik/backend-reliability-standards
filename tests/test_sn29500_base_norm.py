import pytest

from app.engine.exceptions import MissingRequiredInput
from app.engine.stages.base.sn29500 import SN29500BaseNorm
from app.engine.types import ReferenceConditions

NORM = SN29500BaseNorm()


def _rate(key, **kw):
    cc, tech, st = key
    return NORM.reference_rate(component_class=cc, technology=tech, subtype=st, **kw)


def test_plain_lookup_and_reference():
    r = _rate(("capacitor", "aluminium_electrolytic", "non_solid"))
    assert r.lambda_ref == 5.0
    assert r.reference == ReferenceConditions(theta_ref=40.0, theta_basis="capacitor_temperature",
                                              u_ref_ratio=0.8)
    assert r.detail["edition"] == "SN 29500-4:2004-03"
    assert any("SN 29500-4:2004-03" in f for f in r.flags)


def test_per_element_network():
    r = _rate(("resistor", "network", "standard"), element_count=8)
    assert r.lambda_ref == pytest.approx(0.8)
    assert r.detail["element_count"] == 8 and r.detail["lambda_tabulated"] == 0.1
    assert any("per element" in f for f in r.flags)


def test_per_element_requires_count():
    with pytest.raises(MissingRequiredInput) as e:
        _rate(("resistor", "network", "custom"))
    assert e.value.field_name == "element_count"


def test_element_count_on_non_network_is_flagged_not_used():
    r = _rate(("resistor", "metal_film", "standard"), element_count=4)
    assert r.lambda_ref == pytest.approx(0.2)
    assert any("element_count (4) ignored" in f for f in r.warnings)


def test_table4_has_no_reference_temperature():
    r = _rate(("other_passive", "fuse", "standard"))
    assert r.lambda_ref == 25.0 and r.reference == ReferenceConditions()
    assert any("no reference temperature" in f for f in r.flags)


def test_unknown_type_raises():
    with pytest.raises(MissingRequiredInput) as e:
        _rate(("capacitor", "nope", "nope"))
    assert e.value.field_name == "base_component"
