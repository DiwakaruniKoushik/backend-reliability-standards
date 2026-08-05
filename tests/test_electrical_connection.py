# tests/test_electrical_connection.py
"""
Electrical connections STRUCTURAL guards (Table 49 / clause 14.2). A
no-stress-model family: lambda = lambda_ref, no factors. Same shape as
test_other_passive.py, plus a guard for the family-specific cross_section_mm2
metadata.

WHAT THIS PROVES
    - every electrical_connection row resolves to the electrical_connection plugin
    - constant_set None, no voltage/current spec (all 9 leaves)
    - evaluate() returns EMPTY factors -> lambda_op = lambda_ref; no pi_*
    - the "no stress model" flag (citing 14.2) is present
    - temperature inputs do not change the result
    - through the SERVICE, lambda_op == lambda_ref regardless of theta
    - cross_section_mm2 is present per row: None (solder, wire bond) or a
      {"min","max"} range with min <= max (descriptive metadata; not computed)
"""

from __future__ import annotations

import pytest
from app.engine.types import OperatingInputs

from app.engine.families import electrical_connection
from app.engine.registry import get_plugin
from app.engine.taxonomy import all_keys, lookup


def _ec_keys():
    return [k for k in all_keys() if lookup(*k)["family"] == "electrical_connection"]


@pytest.mark.parametrize("key", _ec_keys())
def test_ec_row_shape(key):
    row = lookup(*key)
    assert get_plugin(row["family"]) is electrical_connection
    assert row["constant_set"] is None, f"{key} constant_set must be None"
    assert row.get("voltage_spec") is None, f"{key} must carry no voltage_spec"
    assert row.get("current_spec") is None, f"{key} must carry no current_spec"
    assert row["theta_ref"] == 40.0, f"{key} theta_ref must be 40 (Table 49)"


def test_there_are_nine_ec_leaves():
    assert len(_ec_keys()) == 9


@pytest.mark.parametrize("key", _ec_keys())
def test_ec_evaluate_empty_factors(key):
    row = lookup(*key)
    r = electrical_connection.evaluate(
        electrical_connection.build_conditions(row, OperatingInputs(theta_op=85.0, theta_ref=40.0))
    )
    assert r.factors == {}, f"{key} must have empty factors, got {r.factors}"
    assert "pi_T" not in r.factors and "pi_U" not in r.factors and "pi_I" not in r.factors


def test_ec_no_stress_model_flag():
    row = lookup("electrical_connection", "crimp", "standard")
    r = electrical_connection.evaluate(
        electrical_connection.build_conditions(row, OperatingInputs(theta_op=85.0, theta_ref=40.0))
    )
    assert any("no stress model" in f.lower() for f in r.flags), r.flags
    assert any("14.2" in f for f in r.flags), r.flags


def test_ec_temperature_does_not_change_result():
    row = lookup("electrical_connection", "screw", "standard")
    cold = electrical_connection.evaluate(electrical_connection.build_conditions(row, OperatingInputs(theta_op=25.0, theta_ref=40.0)))
    hot = electrical_connection.evaluate(electrical_connection.build_conditions(row, OperatingInputs(theta_op=125.0, theta_ref=40.0)))
    assert cold.factors == hot.factors == {}


# ---------------------------------------------------------------------------
# Family-specific: cross_section_mm2 metadata (None or {"min","max"}).
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("key", _ec_keys())
def test_ec_cross_section_shape(key):
    row = lookup(*key)
    xs = row.get("cross_section_mm2", "MISSING")
    assert xs != "MISSING", f"{key} must carry a cross_section_mm2 field (may be None)"
    if xs is None:
        assert key[1] in ("solder", "wire_bond"), f"{key} unexpectedly has no cross-section"
    else:
        assert isinstance(xs, dict) and set(xs) == {"min", "max"}, f"{key} bad cross_section shape {xs!r}"
        assert xs["min"] <= xs["max"], f"{key} cross-section min > max"


def test_ec_specific_cross_section_values():
    """Spot-check a few ranges against Table 49."""
    assert lookup("electrical_connection", "crimp", "standard")["cross_section_mm2"] == {"min": 0.05, "max": 300}
    assert lookup("electrical_connection", "screw", "standard")["cross_section_mm2"] == {"min": 0.5, "max": 16}
    assert lookup("electrical_connection", "solder", "standard")["cross_section_mm2"] is None


# ---------------------------------------------------------------------------
# Through the SERVICE.
# ---------------------------------------------------------------------------

def _service():
    from app.services.failure_rate_service import FailureRateService
    from app.engine import taxonomy as _tax

    class _TaxonomyAdapter:
        def lookup(self, component_class, technology, subtype):
            return _tax.lookup(component_class, technology, subtype)

    return FailureRateService(_TaxonomyAdapter())


def test_ec_lambda_op_equals_lambda_ref():
    from app.models.failure_rate import (
        FailureRateRequest, ComponentType, ThetaOpDirect, ThetaRefTable,
    )
    svc = _service()
    req = FailureRateRequest(
        base_norm="Custom", operating_norm="IEC61709", modes_norm="Custom",
        component=ComponentType(component_class="electrical_connection", technology="crimp", subtype="standard"),
        lambda_ref=8.0,
        theta_op=ThetaOpDirect(method="direct", theta_op=125.0),
        theta_ref=ThetaRefTable(method="table"),
    )
    bd = svc.calculate(req).breakdown
    assert bd.lambda_op == pytest.approx(8.0)
    assert bd.factors == {}
    assert any("no stress model" in f.lower() for f in bd.flags)