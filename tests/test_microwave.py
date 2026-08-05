# tests/test_microwave.py
"""
Microwave device STRUCTURAL guards. The no-stress-model family (Table 47 /
clause 12.2): lambda = lambda_ref, no factors. Mirrors the opto-passive shape.

WHAT THIS PROVES
    - every microwave taxonomy row resolves to the microwave plugin
    - constant_set is None and there is no voltage/current spec (all 20 leaves)
    - evaluate() returns an EMPTY factors dict -> lambda_op = lambda_ref
    - no pi_T / pi_U / pi_I is ever applied
    - the "no stress model" flag (citing 12.2) is present
    - temperature inputs do not change the result (nothing to derate)
    - through the SERVICE, a microwave request yields lambda_op == lambda_ref
      regardless of theta_op / theta_ref

WHAT THERE IS NOT TO PROVE
    No golden tables: the standard defines no stress model, so there are no
    factor values to check. The whole content of this family is "lambda is
    unchanged," which the empty-factors + service tests pin directly.
"""

from __future__ import annotations

import pytest
from app.engine.types import OperatingInputs

from app.engine.families import microwave
from app.engine.registry import get_plugin
from app.engine.taxonomy import all_keys, lookup


def _microwave_keys():
    return [k for k in all_keys() if lookup(*k)["family"] == "microwave"]


# ---------------------------------------------------------------------------
# Guard 1: row shape -- resolves to the microwave plugin, constant_set None,
# no voltage/current spec, theta_ref 40 (Table 47).
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("key", _microwave_keys())
def test_microwave_row_shape(key):
    row = lookup(*key)
    assert get_plugin(row["family"]) is microwave
    assert row["constant_set"] is None, f"{key} constant_set must be None (no stress model)"
    assert row.get("voltage_spec") is None, f"{key} must carry no voltage_spec"
    assert row.get("current_spec") is None, f"{key} must carry no current_spec"
    assert row["theta_ref"] == 40.0, f"{key} theta_ref must be 40 (Table 47)"


def test_there_are_twenty_microwave_leaves():
    assert len(_microwave_keys()) == 20


# ---------------------------------------------------------------------------
# Guard 2: evaluate() returns EMPTY factors -> lambda_op = lambda_ref. No
# pi_T / pi_U / pi_I ever appears.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("key", _microwave_keys())
def test_microwave_evaluate_empty_factors(key):
    row = lookup(*key)
    cond = microwave.build_conditions(row, OperatingInputs(theta_op=85.0, theta_ref=40.0))
    r = microwave.evaluate(cond)
    assert r.factors == {}, f"{key} must have empty factors (lambda_op = lambda_ref), got {r.factors}"
    assert "pi_T" not in r.factors
    assert "pi_U" not in r.factors
    assert "pi_I" not in r.factors


def test_microwave_no_stress_model_flag():
    """The breakdown must carry a flag documenting that no stress model applies
    (citing 12.2), so the empty factors are clearly by-design not by-omission."""
    row = lookup("microwave", "isolator", "standard")
    r = microwave.evaluate(microwave.build_conditions(row, OperatingInputs(theta_op=85.0, theta_ref=40.0)))
    assert any("no stress model" in f.lower() for f in r.flags), r.flags
    assert any("12.2" in f for f in r.flags), r.flags


def test_microwave_temperature_does_not_change_result():
    """Different theta_op values must give the SAME (empty) factors -- there is
    nothing to derate."""
    row = lookup("microwave", "circulator", "standard")
    cold = microwave.evaluate(microwave.build_conditions(row, OperatingInputs(theta_op=25.0, theta_ref=40.0)))
    hot = microwave.evaluate(microwave.build_conditions(row, OperatingInputs(theta_op=125.0, theta_ref=40.0)))
    assert cold.factors == hot.factors == {}


def test_microwave_ignores_stress_inputs():
    """Voltage/current inputs must not change the result (no pi_U/pi_I)."""
    row = lookup("microwave", "filter", "standard")
    base = microwave.evaluate(microwave.build_conditions(row, OperatingInputs(theta_op=85.0, theta_ref=40.0)))
    with_inputs = microwave.evaluate(microwave.build_conditions(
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


def test_microwave_lambda_op_equals_lambda_ref():
    """A synthesizer with lambda_ref=42, any theta_op -> lambda_op = 42."""
    from app.models.failure_rate import (
        FailureRateRequest, ComponentType, ThetaOpDirect, ThetaRefTable,
    )
    svc = _service()
    req = FailureRateRequest(
        base_norm="Custom", operating_norm="IEC61709", modes_norm="Custom",
        component=ComponentType(component_class="microwave", technology="synthesizer", subtype="standard"),
        lambda_ref=42.0,
        theta_op=ThetaOpDirect(method="direct", theta_op=125.0),
        theta_ref=ThetaRefTable(method="table"),
    )
    bd = svc.calculate(req).breakdown
    assert bd.lambda_op == pytest.approx(42.0), "microwave lambda_op must equal lambda_ref"
    assert bd.factors == {}
    assert any("no stress model" in f.lower() for f in bd.flags)