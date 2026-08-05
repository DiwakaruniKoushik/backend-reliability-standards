# tests/test_other_passive.py
"""
"Other passive components" STRUCTURAL guards. The second no-stress-model family
(Table 48 / clause 13.2): lambda = lambda_ref, no factors. Same shape as
test_microwave.py.

WHAT THIS PROVES
    - every other_passive taxonomy row resolves to the other_passive plugin
    - constant_set is None and there is no voltage/current spec (all 11 leaves)
    - evaluate() returns an EMPTY factors dict -> lambda_op = lambda_ref
    - no pi_T / pi_U / pi_I is ever applied
    - the "no stress model" flag (citing 13.2) is present
    - temperature inputs do not change the result
    - through the SERVICE, lambda_op == lambda_ref regardless of theta

WHAT THERE IS NOT TO PROVE
    No golden tables: the standard defines no stress model, so there are no
    factor values to check. The content is "lambda is unchanged," pinned by the
    empty-factors + service tests.
"""

from __future__ import annotations

import pytest
from app.engine.types import OperatingInputs

from app.engine.families import other_passive
from app.engine.registry import get_plugin
from app.engine.taxonomy import all_keys, lookup


def _other_passive_keys():
    return [k for k in all_keys() if lookup(*k)["family"] == "other_passive"]


# ---------------------------------------------------------------------------
# Guard 1: row shape -- resolves to the other_passive plugin, constant_set None,
# no voltage/current spec, theta_ref 40 (Table 48).
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("key", _other_passive_keys())
def test_other_passive_row_shape(key):
    row = lookup(*key)
    assert get_plugin(row["family"]) is other_passive
    assert row["constant_set"] is None, f"{key} constant_set must be None (no stress model)"
    assert row.get("voltage_spec") is None, f"{key} must carry no voltage_spec"
    assert row.get("current_spec") is None, f"{key} must carry no current_spec"
    assert row["theta_ref"] == 40.0, f"{key} theta_ref must be 40 (Table 48)"


def test_there_are_eleven_other_passive_leaves():
    assert len(_other_passive_keys()) == 11


# ---------------------------------------------------------------------------
# Guard 2: evaluate() returns EMPTY factors -> lambda_op = lambda_ref.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("key", _other_passive_keys())
def test_other_passive_evaluate_empty_factors(key):
    row = lookup(*key)
    cond = other_passive.build_conditions(row, OperatingInputs(theta_op=85.0, theta_ref=40.0))
    r = other_passive.evaluate(cond)
    assert r.factors == {}, f"{key} must have empty factors, got {r.factors}"
    assert "pi_T" not in r.factors
    assert "pi_U" not in r.factors
    assert "pi_I" not in r.factors


def test_other_passive_no_stress_model_flag():
    row = lookup("other_passive", "fuse", "standard")
    r = other_passive.evaluate(other_passive.build_conditions(row, OperatingInputs(theta_op=85.0, theta_ref=40.0)))
    assert any("no stress model" in f.lower() for f in r.flags), r.flags
    assert any("13.2" in f for f in r.flags), r.flags


def test_other_passive_temperature_does_not_change_result():
    row = lookup("other_passive", "varistor", "standard")
    cold = other_passive.evaluate(other_passive.build_conditions(row, OperatingInputs(theta_op=25.0, theta_ref=40.0)))
    hot = other_passive.evaluate(other_passive.build_conditions(row, OperatingInputs(theta_op=125.0, theta_ref=40.0)))
    assert cold.factors == hot.factors == {}


def test_other_passive_ignores_stress_inputs():
    row = lookup("other_passive", "crystal_oscillator", "standard")
    base = other_passive.evaluate(other_passive.build_conditions(row, OperatingInputs(theta_op=85.0, theta_ref=40.0)))
    with_inputs = other_passive.evaluate(other_passive.build_conditions(
        row, OperatingInputs(theta_op=85.0, theta_ref=40.0,
        u_op=10.0, u_op_over_u_rat=0.9, i_op_over_i_rat=0.9,)))
    assert base.factors == with_inputs.factors == {}


# ---------------------------------------------------------------------------
# Guard 3: through the SERVICE, lambda_op == lambda_ref regardless of theta.
# ---------------------------------------------------------------------------

def _service():
    from app.services.failure_rate_service import FailureRateService
    from app.engine import taxonomy as _tax

    class _TaxonomyAdapter:
        def lookup(self, component_class, technology, subtype):
            return _tax.lookup(component_class, technology, subtype)

    return FailureRateService(_TaxonomyAdapter())


def test_other_passive_lambda_op_equals_lambda_ref():
    """A thermistor with lambda_ref=17, any theta_op -> lambda_op = 17."""
    from app.models.failure_rate import (
        FailureRateRequest, ComponentType, ThetaOpDirect, ThetaRefTable,
    )
    svc = _service()
    req = FailureRateRequest(
        base_norm="Custom", operating_norm="IEC61709", modes_norm="Custom",
        component=ComponentType(component_class="other_passive", technology="thermistor", subtype="standard"),
        lambda_ref=17.0,
        theta_op=ThetaOpDirect(method="direct", theta_op=125.0),
        theta_ref=ThetaRefTable(method="table"),
    )
    bd = svc.calculate(req).breakdown
    assert bd.lambda_op == pytest.approx(17.0), "other_passive lambda_op must equal lambda_ref"
    assert bd.factors == {}
    assert any("no stress model" in f.lower() for f in bd.flags)