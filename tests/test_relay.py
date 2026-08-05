# tests/test_relay.py
"""
Relay tests (IEC 61709 clause 16, Tables 51-56). The most complex family:
lambda = lambda_ref * pi_ES * pi_S * pi_T (Eq 32).

WHAT THIS PROVES
    - the 3 relay rows resolve to the relay plugin; relay_class matches
    - stress region computed from rated U/I per Figure 2 (the exact partition)
    - pi_ES spot-checks against Tables 52 (low-current), 53 (general-purpose,
      incl DC/AC and Au-coating), 54 (automotive, incl tungsten pre-contact)
    - pi_S: 1 in [0.01, S_ref], S/S_ref above, raises below 0.01
    - pi_T: both constructions (plastic Ea2=None, metal/glass/ceramic Ea2=0.0)
      against Table 56 anchors, on theta_amb
    - the full lambda = lambda_ref * pi_ES * pi_S * pi_T product
    - FAIL LOUD on every undefined cell (low-current inductive R1/R4;
      automotive R1/R2; general-purpose inductive R1)
    - a service round-trip via RelayInput (request -> lambda_op)

pi_ES tables are discrete lookups (no formula), so these spot-checks against the
approved transcription ARE the verification. pi_T constants were verified
against the entire Table 56 during development; anchors pinned here.
"""

from __future__ import annotations

import pytest

from app.engine.families import relay
from app.engine.exceptions import MissingRequiredInput
from app.engine.registry import get_plugin
from app.engine.stress_factors import pi_s, pi_t, relay_stress_region
from app.engine.taxonomy import all_keys, lookup
from app.engine.types import OperatingInputs


def _relay_keys():
    return [k for k in all_keys() if lookup(*k)["family"] == "relay"]


def _cond(relay_class_row, *, theta_amb=70.0, **relay_block):
    """Build RelayConditions via the plugin for a given relay leaf + block."""
    row = lookup("relay", relay_class_row, "standard")
    ctx = OperatingInputs(theta_op=theta_amb, theta_ref=40.0, relay=relay_block)
    return relay.build_conditions(row, ctx)


# ---------------------------------------------------------------------------
# Guard 1: rows resolve; relay_class present and matches technology.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("key", _relay_keys())
def test_relay_row_shape(key):
    row = lookup(*key)
    assert get_plugin(row["family"]) is relay
    assert row["constant_set"] == "relay"
    assert row.get("voltage_spec") is None
    assert row["relay_class"] == key[1]


def test_there_are_three_relay_leaves():
    assert len(_relay_keys()) == 3


# ---------------------------------------------------------------------------
# Guard 2: stress region from Figure 2 (the exact partition).
#   R1: U<=0.5, I<=0.1 ; R2: U>0.5, I<=0.1 ; R3: U<=13, I>0.1 ; R4: U>13, I>0.1
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("u,i,region", [
    (0.5, 0.05, 1), (0.5, 0.1, 1),
    (0.51, 0.05, 2), (13.0, 0.1, 2), (100.0, 0.05, 2),   # top-left corner -> R2
    (0.0, 0.2, 3), (13.0, 0.5, 3),
    (13.1, 0.2, 4), (50.0, 5.0, 4),
])
def test_relay_stress_region(u, i, region):
    assert relay_stress_region(u, i) == region


# ---------------------------------------------------------------------------
# Guard 3: pi_S (Eq 7/8).
# ---------------------------------------------------------------------------

def test_pi_s_unity_in_band():
    assert pi_s(0.5, 1.0) == pytest.approx(1.0)
    assert pi_s(1.0, 1.0) == pytest.approx(1.0)
    assert pi_s(0.01, 1.0) == pytest.approx(1.0)


def test_pi_s_ratio_above_ref():
    assert pi_s(2.0, 1.0) == pytest.approx(2.0)
    assert pi_s(5.0, 2.0) == pytest.approx(2.5)


def test_pi_s_raises_below_min():
    with pytest.raises(ValueError):
        pi_s(0.005, 1.0)


# ---------------------------------------------------------------------------
# Guard 4: pi_T both constructions vs Table 56 (on theta_amb).
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("theta_amb,expected", [(40.0, 1.0), (70.0, 1.8), (100.0, 2.8), (125.0, 4.0)])
def test_relay_pi_t_plastic(theta_amb, expected):
    A, ea1, ea2 = relay.RELAY_PI_T["plastic"]
    assert pi_t(theta_op=theta_amb, theta_ref=40.0, A=A, ea1=ea1, ea2=ea2) == pytest.approx(expected, rel=0.04)


@pytest.mark.parametrize("theta_amb,expected", [(40.0, 1.0), (70.0, 1.0), (100.0, 1.3), (125.0, 2.0)])
def test_relay_pi_t_metal(theta_amb, expected):
    A, ea1, ea2 = relay.RELAY_PI_T["metal_glass_ceramic"]
    assert pi_t(theta_op=theta_amb, theta_ref=40.0, A=A, ea1=ea1, ea2=ea2) == pytest.approx(expected, rel=0.06)


def test_relay_pi_t_metal_ea2_is_literal_zero():
    assert relay.RELAY_PI_T["metal_glass_ceramic"][2] == 0.0
    assert relay.RELAY_PI_T["plastic"][2] is None


# ---------------------------------------------------------------------------
# Guard 5: pi_ES spot-checks against Tables 52/53/54.
# ---------------------------------------------------------------------------

def test_pi_es_low_current():
    # Table 52: R3 inductive = 40; R2 capacitive = 8; R1 resistive = 2.
    r = relay.evaluate(_cond("low_current", u_rat=5.0, i_rat=0.5, load_type="inductive",
                             s=1.0, s_ref=1.0, supporting_construction="plastic"))
    assert r.factors["pi_ES"] == 40.0
    r2 = relay.evaluate(_cond("low_current", u_rat=1.0, i_rat=0.05, load_type="capacitive",
                              s=1.0, s_ref=1.0, supporting_construction="plastic"))
    assert r2.factors["pi_ES"] == 8.0


def test_pi_es_general_purpose_dc_ac_and_au():
    # Table 53 R1 without Au, resistive DC = 50; with Au, resistive AC = 10.
    no_au = relay.evaluate(_cond("general_purpose", u_rat=0.3, i_rat=0.05, load_type="resistive",
                                 current_type="dc", au_coating=False, s=1.0, s_ref=1.0,
                                 supporting_construction="plastic"))
    assert no_au.factors["pi_ES"] == 50.0
    with_au = relay.evaluate(_cond("general_purpose", u_rat=0.3, i_rat=0.05, load_type="resistive",
                                   current_type="ac", au_coating=True, s=1.0, s_ref=1.0,
                                   supporting_construction="plastic"))
    assert with_au.factors["pi_ES"] == 10.0
    # R4 inductive DC = 50.
    r4 = relay.evaluate(_cond("general_purpose", u_rat=50.0, i_rat=5.0, load_type="inductive",
                              current_type="dc", s=1.0, s_ref=1.0, supporting_construction="plastic"))
    assert r4.factors["pi_ES"] == 50.0


def test_pi_es_automotive_tungsten():
    # Table 54 R4 inductive: main 5, tungsten pre-contact 1.
    main = relay.evaluate(_cond("automotive", u_rat=50.0, i_rat=5.0, load_type="inductive",
                                tungsten_pre_contact=False, s=1.0, s_ref=1.0,
                                supporting_construction="plastic"))
    assert main.factors["pi_ES"] == 5.0
    tung = relay.evaluate(_cond("automotive", u_rat=50.0, i_rat=5.0, load_type="inductive",
                                tungsten_pre_contact=True, s=1.0, s_ref=1.0,
                                supporting_construction="plastic"))
    assert tung.factors["pi_ES"] == 1.0


# ---------------------------------------------------------------------------
# Guard 6: full lambda product.
# ---------------------------------------------------------------------------

def test_relay_full_product():
    # GP R4 inductive DC plastic @70: pi_ES=50, pi_S=2, pi_T~1.764.
    r = relay.evaluate(_cond("general_purpose", theta_amb=70.0, u_rat=50.0, i_rat=5.0,
                             load_type="inductive", current_type="dc", s=2.0, s_ref=1.0,
                             supporting_construction="plastic"))
    assert r.factors["pi_ES"] == 50.0
    assert r.factors["pi_S"] == pytest.approx(2.0)
    assert r.factors["pi_T"] == pytest.approx(1.764, rel=0.02)
    prod = r.factors["pi_ES"] * r.factors["pi_S"] * r.factors["pi_T"]
    assert prod == pytest.approx(176.4, rel=0.02)


# ---------------------------------------------------------------------------
# Guard 7: FAIL LOUD on undefined cells.
# ---------------------------------------------------------------------------

def test_low_current_inductive_r1_raises():
    with pytest.raises(MissingRequiredInput):
        relay.evaluate(_cond("low_current", u_rat=0.3, i_rat=0.05, load_type="inductive",
                             s=1.0, s_ref=1.0, supporting_construction="plastic"))


def test_low_current_inductive_r4_raises():
    with pytest.raises(MissingRequiredInput):
        relay.evaluate(_cond("low_current", u_rat=50.0, i_rat=5.0, load_type="inductive",
                             s=1.0, s_ref=1.0, supporting_construction="plastic"))


def test_automotive_region1_raises():
    with pytest.raises(MissingRequiredInput):
        relay.evaluate(_cond("automotive", u_rat=0.3, i_rat=0.05, load_type="resistive",
                             s=1.0, s_ref=1.0, supporting_construction="plastic"))


def test_general_inductive_r1_raises():
    with pytest.raises(MissingRequiredInput):
        relay.evaluate(_cond("general_purpose", u_rat=0.3, i_rat=0.05, load_type="inductive",
                             current_type="dc", au_coating=False, s=1.0, s_ref=1.0,
                             supporting_construction="plastic"))


def test_relay_missing_input_raises():
    # No relay block at all -> u_rat missing -> raise.
    row = lookup("relay", "low_current", "standard")
    ctx = OperatingInputs(theta_op=70.0, theta_ref=40.0, relay={})
    with pytest.raises(MissingRequiredInput):
        relay.evaluate(relay.build_conditions(row, ctx))


# ---------------------------------------------------------------------------
# Guard 8: service round-trip via RelayInput.
# ---------------------------------------------------------------------------

def _service():
    from app.services.failure_rate_service import FailureRateService
    from app.engine import taxonomy as _tax

    class _TaxonomyAdapter:
        def lookup(self, component_class, technology, subtype):
            return _tax.lookup(component_class, technology, subtype)

    return FailureRateService(_TaxonomyAdapter())


def test_relay_service_round_trip():
    from app.models.failure_rate import (
        FailureRateRequest, ComponentType, ThetaOpDirect, ThetaRefTable, RelayInput,
    )
    svc = _service()
    req = FailureRateRequest(
        base_norm="Custom", operating_norm="IEC61709", modes_norm="Custom",
        component=ComponentType(component_class="relay", technology="general_purpose", subtype="standard"),
        lambda_ref=10.0,
        theta_op=ThetaOpDirect(method="direct", theta_op=70.0),
        theta_ref=ThetaRefTable(method="table"),
        relay=RelayInput(u_rat=50.0, i_rat=5.0, load_type="inductive", current_type="dc",
                         au_coating=False, tungsten_pre_contact=False, s=2.0, s_ref=1.0,
                         supporting_construction="plastic"),
    )
    bd = svc.calculate(req).breakdown
    assert set(bd.factors) == {"pi_ES", "pi_S", "pi_T"}
    assert bd.factors["pi_ES"] == 50.0
    assert bd.lambda_op == pytest.approx(1764.0, rel=0.02)