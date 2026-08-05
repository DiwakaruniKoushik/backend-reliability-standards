# tests/test_switch.py
"""
Switches and push-buttons tests (IEC 61709 clause 17, Tables 57-59).
lambda = lambda_ref * pi_ES (Eq 35) -- pi_ES only, no pi_S / pi_T.

WHAT THIS PROVES
    - the 3 switch rows resolve to the switch plugin; switch_category matches
    - dip_fix_coding_foil -> pi_ES = 1 (clause 17.2.2 a), no inputs needed
    - light_current -> Table 58 lookup; higher_load -> Table 59 (DC/AC, Au-coating)
    - stress region computed from rated U/I (Figure 3 == Figure 2)
    - FAIL LOUD on every undefined cell (light inductive R1/R4; higher inductive R1)
    - lambda = lambda_ref * pi_ES
    - a service round-trip via SwitchInput

NOTE: Tables 58/59 are numerically identical to relay Tables 52/53 (verified in
development that switch._PI_ES_LOW == relay._PI_ES_LOW_CURRENT and
switch._PI_ES_HIGH == relay._PI_ES_GENERAL). Spot-checks here pin the switch
copy against the approved transcription.
"""

from __future__ import annotations

import pytest

from app.engine.families import switch
from app.engine.exceptions import MissingRequiredInput
from app.engine.registry import get_plugin
from app.engine.stress_factors import relay_stress_region
from app.engine.taxonomy import all_keys, lookup
from app.engine.types import OperatingInputs


def _switch_keys():
    return [k for k in all_keys() if lookup(*k)["family"] == "switch"]


def _cond(category, **switch_block):
    row = lookup("switch", category, "standard")
    ctx = OperatingInputs(theta_op=85.0, theta_ref=40.0, switch=switch_block)
    return switch.build_conditions(row, ctx)


# ---------------------------------------------------------------------------
# Guard 1: rows resolve; switch_category present and matches technology.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("key", _switch_keys())
def test_switch_row_shape(key):
    row = lookup(*key)
    assert get_plugin(row["family"]) is switch
    assert row["constant_set"] == "switch"
    assert row.get("voltage_spec") is None
    assert row["switch_category"] == key[1]


def test_there_are_three_switch_leaves():
    assert len(_switch_keys()) == 3


# ---------------------------------------------------------------------------
# Guard 2: dip_fix -> pi_ES = 1, no inputs.
# ---------------------------------------------------------------------------

def test_dip_fix_pi_es_unity():
    r = switch.evaluate(_cond("dip_fix_coding_foil"))
    assert r.factors == {"pi_ES": 1.0}
    assert any("17.2.2" in f for f in r.flags)


# ---------------------------------------------------------------------------
# Guard 3: Table 58 (light_current) spot-checks.
# ---------------------------------------------------------------------------

def test_light_current_table58():
    # R3 inductive = 40; R2 capacitive = 8; R1 resistive = 2; R4 resistive = 8.
    assert switch.evaluate(_cond("light_current", u_rat=5.0, i_rat=0.5, load_type="inductive")).factors["pi_ES"] == 40.0
    assert switch.evaluate(_cond("light_current", u_rat=1.0, i_rat=0.05, load_type="capacitive")).factors["pi_ES"] == 8.0
    assert switch.evaluate(_cond("light_current", u_rat=0.3, i_rat=0.05, load_type="resistive")).factors["pi_ES"] == 2.0
    assert switch.evaluate(_cond("light_current", u_rat=50.0, i_rat=5.0, load_type="resistive")).factors["pi_ES"] == 8.0


# ---------------------------------------------------------------------------
# Guard 4: Table 59 (higher_load) spot-checks incl DC/AC and Au-coating.
# ---------------------------------------------------------------------------

def test_higher_load_table59():
    # R1 without Au, resistive DC = 50; with Au, resistive AC = 10.
    no_au = switch.evaluate(_cond("higher_load", u_rat=0.3, i_rat=0.05, load_type="resistive",
                                  current_type="dc", au_coating=False))
    assert no_au.factors["pi_ES"] == 50.0
    with_au = switch.evaluate(_cond("higher_load", u_rat=0.3, i_rat=0.05, load_type="resistive",
                                    current_type="ac", au_coating=True))
    assert with_au.factors["pi_ES"] == 10.0
    # R4 inductive DC = 50; R3 resistive AC = 1.
    assert switch.evaluate(_cond("higher_load", u_rat=50.0, i_rat=5.0, load_type="inductive",
                                 current_type="dc")).factors["pi_ES"] == 50.0
    assert switch.evaluate(_cond("higher_load", u_rat=5.0, i_rat=0.5, load_type="resistive",
                                 current_type="ac")).factors["pi_ES"] == 1.0


# ---------------------------------------------------------------------------
# Guard 5: full lambda = lambda_ref * pi_ES (only pi_ES).
# ---------------------------------------------------------------------------

def test_switch_only_pi_es_factor():
    r = switch.evaluate(_cond("higher_load", u_rat=50.0, i_rat=5.0, load_type="inductive", current_type="dc"))
    assert set(r.factors) == {"pi_ES"}  # no pi_S, no pi_T
    assert "pi_S" not in r.factors and "pi_T" not in r.factors


# ---------------------------------------------------------------------------
# Guard 6: FAIL LOUD on undefined cells.
# ---------------------------------------------------------------------------

def test_light_inductive_r1_raises():
    with pytest.raises(MissingRequiredInput):
        switch.evaluate(_cond("light_current", u_rat=0.3, i_rat=0.05, load_type="inductive"))


def test_light_inductive_r4_raises():
    with pytest.raises(MissingRequiredInput):
        switch.evaluate(_cond("light_current", u_rat=50.0, i_rat=5.0, load_type="inductive"))


def test_higher_inductive_r1_raises():
    with pytest.raises(MissingRequiredInput):
        switch.evaluate(_cond("higher_load", u_rat=0.3, i_rat=0.05, load_type="inductive",
                              current_type="dc", au_coating=False))


def test_switch_missing_input_raises():
    row = lookup("switch", "light_current", "standard")
    ctx = OperatingInputs(theta_op=85.0, theta_ref=40.0, switch={})
    with pytest.raises(MissingRequiredInput):
        switch.evaluate(switch.build_conditions(row, ctx))


# ---------------------------------------------------------------------------
# Guard 7: service round-trip via SwitchInput (passes once file 5 lands).
# ---------------------------------------------------------------------------

def _service():
    from app.services.failure_rate_service import FailureRateService
    from app.engine import taxonomy as _tax

    class _TaxonomyAdapter:
        def lookup(self, component_class, technology, subtype):
            return _tax.lookup(component_class, technology, subtype)

    return FailureRateService(_TaxonomyAdapter())


def test_switch_service_round_trip():
    from app.models.failure_rate import (
        FailureRateRequest, ComponentType, ThetaOpDirect, ThetaRefTable, SwitchInput,
    )
    svc = _service()
    req = FailureRateRequest(
        base_norm="Custom", operating_norm="IEC61709", modes_norm="Custom",
        component=ComponentType(component_class="switch", technology="higher_load", subtype="standard"),
        lambda_ref=10.0,
        theta_op=ThetaOpDirect(method="direct", theta_op=25.0),
        theta_ref=ThetaRefTable(method="table"),
        switch=SwitchInput(u_rat=50.0, i_rat=5.0, load_type="inductive", current_type="dc"),
    )
    bd = svc.calculate(req).breakdown
    assert set(bd.factors) == {"pi_ES"}
    assert bd.factors["pi_ES"] == 50.0
    assert bd.lambda_op == pytest.approx(500.0)  # 10 * 50


def test_switch_dip_fix_service_round_trip():
    from app.models.failure_rate import (
        FailureRateRequest, ComponentType, ThetaOpDirect, ThetaRefTable,
    )
    svc = _service()
    req = FailureRateRequest(
        base_norm="Custom", operating_norm="IEC61709", modes_norm="Custom",
        component=ComponentType(component_class="switch", technology="dip_fix_coding_foil", subtype="standard"),
        lambda_ref=10.0,
        theta_op=ThetaOpDirect(method="direct", theta_op=25.0),
        theta_ref=ThetaRefTable(method="table"),
    )
    bd = svc.calculate(req).breakdown
    assert bd.factors == {"pi_ES": 1.0}
    assert bd.lambda_op == pytest.approx(10.0)  # lambda_ref * 1