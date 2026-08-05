# tests/test_connector.py
"""
Connectors and sockets STRUCTURAL guards (Table 50 / clause 15.2). A
no-stress-model family: lambda = lambda_ref, no factors. Same shape as
test_other_passive.py / test_microwave.py.

WHAT THIS PROVES
    - every connector row resolves to the connector plugin
    - constant_set None, no voltage/current spec (all 3 leaves)
    - evaluate() returns EMPTY factors -> lambda_op = lambda_ref; no pi_*
    - the "no stress model" flag (citing 15.2) is present
    - temperature inputs do not change the result
    - through the SERVICE, lambda_op == lambda_ref regardless of theta
"""

from __future__ import annotations

import pytest
from app.engine.types import OperatingInputs

from app.engine.families import connector
from app.engine.registry import get_plugin
from app.engine.taxonomy import all_keys, lookup


def _connector_keys():
    return [k for k in all_keys() if lookup(*k)["family"] == "connector"]


@pytest.mark.parametrize("key", _connector_keys())
def test_connector_row_shape(key):
    row = lookup(*key)
    assert get_plugin(row["family"]) is connector
    assert row["constant_set"] is None, f"{key} constant_set must be None"
    assert row.get("voltage_spec") is None, f"{key} must carry no voltage_spec"
    assert row.get("current_spec") is None, f"{key} must carry no current_spec"
    assert row["theta_ref"] == 40.0, f"{key} theta_ref must be 40 (Table 50)"


def test_there_are_three_connector_leaves():
    assert len(_connector_keys()) == 3


@pytest.mark.parametrize("key", _connector_keys())
def test_connector_evaluate_empty_factors(key):
    row = lookup(*key)
    r = connector.evaluate(connector.build_conditions(row, OperatingInputs(theta_op=85.0, theta_ref=40.0)))
    assert r.factors == {}, f"{key} must have empty factors, got {r.factors}"
    assert "pi_T" not in r.factors and "pi_U" not in r.factors and "pi_I" not in r.factors


def test_connector_no_stress_model_flag():
    row = lookup("connector", "coaxial_plug", "standard")
    r = connector.evaluate(connector.build_conditions(row, OperatingInputs(theta_op=85.0, theta_ref=40.0)))
    assert any("no stress model" in f.lower() for f in r.flags), r.flags
    assert any("15.2" in f for f in r.flags), r.flags


def test_connector_temperature_does_not_change_result():
    row = lookup("connector", "plugin_under_load", "standard")
    cold = connector.evaluate(connector.build_conditions(row, OperatingInputs(theta_op=25.0, theta_ref=40.0)))
    hot = connector.evaluate(connector.build_conditions(row, OperatingInputs(theta_op=125.0, theta_ref=40.0)))
    assert cold.factors == hot.factors == {}


def test_connector_ignores_stress_inputs():
    row = lookup("connector", "plugin_no_load", "standard")
    base = connector.evaluate(connector.build_conditions(row, OperatingInputs(theta_op=85.0, theta_ref=40.0)))
    with_inputs = connector.evaluate(connector.build_conditions(
        row, OperatingInputs(theta_op=85.0, theta_ref=40.0,
        u_op=10.0, u_op_over_u_rat=0.9, i_op_over_i_rat=0.9,)))
    assert base.factors == with_inputs.factors == {}


def _service():
    from app.services.failure_rate_service import FailureRateService
    from app.engine import taxonomy as _tax

    class _TaxonomyAdapter:
        def lookup(self, component_class, technology, subtype):
            return _tax.lookup(component_class, technology, subtype)

    return FailureRateService(_TaxonomyAdapter())


def test_connector_lambda_op_equals_lambda_ref():
    from app.models.failure_rate import (
        FailureRateRequest, ComponentType, ThetaOpDirect, ThetaRefTable,
    )
    svc = _service()
    req = FailureRateRequest(
        base_norm="Custom", operating_norm="IEC61709", modes_norm="Custom",
        component=ComponentType(component_class="connector", technology="coaxial_plug", subtype="standard"),
        lambda_ref=5.0,
        theta_op=ThetaOpDirect(method="direct", theta_op=125.0),
        theta_ref=ThetaRefTable(method="table"),
    )
    bd = svc.calculate(req).breakdown
    assert bd.lambda_op == pytest.approx(5.0)
    assert bd.factors == {}
    assert any("no stress model" in f.lower() for f in bd.flags)