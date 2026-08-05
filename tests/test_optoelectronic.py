# tests/test_optoelectronic.py
"""
Optoelectronic STRUCTURAL guards + sub-form dispatch. Mirrors
test_discrete_semi.py.

WHAT THIS PROVES
    - every opto taxonomy row's family resolves to the optoelectronic plugin
    - the FOUR sub-forms dispatch correctly off the row:
        phototransistor -> pi_U * pi_T   (Eq 17)
        LED / IRED      -> pi_I * pi_T   (Eq 19)  [exercises the threaded current input]
        receivers/couplers/waveguide/transceiver -> pi_T only (Eq 18)
        passive optical -> NO factors, lambda_op = lambda_ref (Eq 20)
    - pi_T is single-energy (Ea1 only, A=1.0, Ea2=None) and == 1 on the diagonal
    - a row cannot carry both pi_U and pi_I (guard)
    - LED/IRED without a current input raises MissingRequiredInput

WHAT THIS DOES NOT PROVE (deferred, documented gap)
    Numeric golden values against Table 35 (opto pi_T), Table 31 (phototransistor
    pi_U) and Table 33 (LED pi_I) are NOT pinned cell-for-cell here. They are:
      - pi_T: the single-energy Eq-5 path, already golden-checked via the
        discrete Group-2 diagonal/collapse tests and shape-checked below;
      - pi_U: reuses pi_u_transistor, already verified;
      - pi_I: reuses the identical exp-ratio form (Table 33 == Table 31 == Table
        21 numerically), verified by construction.
    Full Table 35 transcription is a follow-up (paste the table as text).
"""

from __future__ import annotations

import math

import pytest
from app.engine.types import OperatingInputs

from app.engine.families import optoelectronic
from app.engine.exceptions import MissingRequiredInput
from app.engine.registry import get_plugin
from app.engine.stress_factors import pi_t
from app.engine.taxonomy import all_keys, lookup


def _opto_keys():
    return [k for k in all_keys() if lookup(*k)["family"] == "optoelectronic"]


# ---------------------------------------------------------------------------
# Guard 1: every opto row resolves to the optoelectronic plugin.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("key", _opto_keys())
def test_opto_row_resolves_to_plugin(key):
    row = lookup(*key)
    plugin = get_plugin(row["family"])
    assert plugin is optoelectronic


# ---------------------------------------------------------------------------
# Guard 2: constant_set is an OPTO_EA1 key OR None (passive Eq-20). And the
# pi_U/pi_I applicability matches the sub-form.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("key", _opto_keys())
def test_opto_row_constant_set_and_factor_applicability(key):
    row = lookup(*key)
    cs = row["constant_set"]
    assert cs is None or cs in optoelectronic.OPTO_EA1

    v = row.get("voltage_spec")
    i = row.get("current_spec")

    # pi_U only on phototransistor rows.
    if v is not None:
        assert key[1] == "phototransistor", f"{key} carries pi_U but is not a phototransistor"
        assert v["kind"] == "ratio_transistor"

    # pi_I only on led / ired rows.
    if i is not None:
        assert key[1] in ("led", "ired"), f"{key} carries pi_I but is not LED/IRED"
        assert i["kind"] == "ratio_led"

    # passive (constant_set None) carries neither.
    if cs is None:
        assert v is None and i is None, f"{key} is passive Eq-20 but carries a stress factor"

    # no row carries both.
    assert not (v is not None and i is not None), f"{key} carries both pi_U and pi_I"


# ---------------------------------------------------------------------------
# Guard 3: pi_T is single-energy and == 1 on the diagonal, for every Ea1.
# COMPUTED invariant (A=1.0, Ea2=None), no table values.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("ea1", sorted(set(optoelectronic.OPTO_EA1.values())))
@pytest.mark.parametrize("theta", [40.0, 45.0, 55.0, 75.0])
def test_opto_pi_t_unity_on_diagonal(ea1, theta):
    value = pi_t(theta_op=theta, theta_ref=theta, A=1.0, ea1=ea1, ea2=None)
    assert value == pytest.approx(1.0, abs=1e-12)


def test_opto_pi_t_matches_single_energy_eq5():
    """Off-diagonal, opto pi_T must equal exp(Ea1*(z - z_ref)) exactly."""
    ea1 = optoelectronic.OPTO_EA1["led"]  # 0.65
    theta_op, theta_ref = 90.0, 45.0
    got = pi_t(theta_op=theta_op, theta_ref=theta_ref, A=1.0, ea1=ea1, ea2=None)
    k0 = 8.616e-5
    expected = math.exp((ea1 / k0) * (1.0 / (theta_ref + 273.0) - 1.0 / (theta_op + 273.0)))
    assert got == pytest.approx(expected, rel=1e-9)


# ---------------------------------------------------------------------------
# Guard 4: the four sub-forms compute the right factor set through evaluate().
# ---------------------------------------------------------------------------

def test_phototransistor_applies_pi_u_and_pi_t():
    row = lookup("opto_receiver", "phototransistor", "si")
    cond = optoelectronic.build_conditions(
        row, OperatingInputs(theta_op=85.0, theta_ref=45.0, u_op_over_u_rat=0.9))
    r = optoelectronic.evaluate(cond)
    assert set(r.factors) == {"pi_T", "pi_U"}
    assert r.detail["pi_u_form"] == "transistor_ratio"
    assert r.detail["pi_i_form"] == "none"


def test_led_applies_pi_i_and_pi_t():
    """Exercises the threaded current input end-to-end through the plugin."""
    row = lookup("opto_emitter", "led", "standard")
    cond = optoelectronic.build_conditions(
        row, OperatingInputs(theta_op=85.0, theta_ref=45.0, i_op_over_i_rat=0.9))
    r = optoelectronic.evaluate(cond)
    assert set(r.factors) == {"pi_T", "pi_I"}
    assert r.detail["pi_i_form"] == "led_ratio"
    assert r.detail["pi_u_form"] == "none"


def test_receiver_photodiode_pi_t_only():
    row = lookup("opto_receiver", "photodiode", "inp")
    cond = optoelectronic.build_conditions(row, OperatingInputs(theta_op=85.0, theta_ref=45.0))
    r = optoelectronic.evaluate(cond)
    assert set(r.factors) == {"pi_T"}


def test_optocoupler_pi_t_only():
    row = lookup("opto_coupler", "optocoupler", "bipolar_output")
    cond = optoelectronic.build_conditions(row, OperatingInputs(theta_op=85.0, theta_ref=55.0))
    r = optoelectronic.evaluate(cond)
    assert set(r.factors) == {"pi_T"}


def test_passive_eq20_no_factors():
    """Passive optical (constant_set None) -> factors={} -> lambda_op=lambda_ref."""
    row = lookup("opto_passive", "fibre", "standard")
    cond = optoelectronic.build_conditions(row, OperatingInputs(theta_op=85.0, theta_ref=40.0))
    r = optoelectronic.evaluate(cond)
    assert r.factors == {}
    assert any("Eq (20)" in f for f in r.flags)


def test_waveguide_connector_gets_pi_t_not_passive():
    """Flag D: waveguide connector + pigtail DO get pi_T (Ea1 0.3), unlike the
    rest of Table 28."""
    row = lookup("opto_passive", "waveguide_connector", "standard")
    assert row["constant_set"] == "waveguide"
    cond = optoelectronic.build_conditions(row, OperatingInputs(theta_op=85.0, theta_ref=40.0))
    r = optoelectronic.evaluate(cond)
    assert set(r.factors) == {"pi_T"}


def test_modulator_split_inp_pi_t_linbo3_passive():
    """InP modulator computes pi_T (Ea1 0.8); LiNbO3 modulator is passive."""
    inp = lookup("opto_emitter", "modulator", "inp")
    lin = lookup("opto_emitter", "modulator", "linbo3")
    assert inp["constant_set"] == "laser_inp"
    assert lin["constant_set"] is None

    r_inp = optoelectronic.evaluate(
        optoelectronic.build_conditions(inp, OperatingInputs(theta_op=85.0, theta_ref=40.0))
    )
    r_lin = optoelectronic.evaluate(
        optoelectronic.build_conditions(lin, OperatingInputs(theta_op=85.0, theta_ref=40.0))
    )
    assert set(r_inp.factors) == {"pi_T"}
    assert r_lin.factors == {}


# ---------------------------------------------------------------------------
# Guard 5: LED/IRED without a current input raises (post-resolution required
# input, like the discrete transistor voltage check).
# ---------------------------------------------------------------------------

def test_led_missing_current_raises():
    row = lookup("opto_emitter", "led", "standard")
    cond = optoelectronic.build_conditions(row, OperatingInputs(theta_op=85.0, theta_ref=45.0))
    with pytest.raises(MissingRequiredInput):
        optoelectronic.evaluate(cond)


def test_phototransistor_missing_voltage_raises():
    row = lookup("opto_receiver", "phototransistor", "si")
    cond = optoelectronic.build_conditions(row, OperatingInputs(theta_op=85.0, theta_ref=45.0))
    with pytest.raises(MissingRequiredInput):
        optoelectronic.evaluate(cond)