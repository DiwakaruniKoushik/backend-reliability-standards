# tests/test_resistor.py
"""
Resistor STRUCTURAL guards + the Eq-27 resistor_computed theta_op check.
Mirrors the other family test suites; resistors are pi_T-only so the factor
guards are simpler, but we add a real test of the resistor_computed arithmetic
(the one genuinely new piece for this family).

WHAT THIS PROVES
    - every resistor taxonomy row resolves to the resistor plugin
    - every resistor row uses the single constant_set "resistor" and carries no
      voltage_spec (resistors have no pi_U/pi_I)
    - evaluate() returns EXACTLY {pi_T} -- never pi_U or pi_I
    - pi_T == 1 on the diagonal (theta_op == theta_ref) for both theta_ref rows
    - Table 43 anchors match for theta_ref 55 and 85
    - resistor_computed resolves theta_op = theta_amb + (theta_max-40)*(P_op/P_rat)
      (Eq 27) correctly through the service

WHAT THIS DOES NOT PROVE (deferred, consistent with the other families)
    Full Table 43 cell-for-cell transcription -- pi_T uses the already-verified
    pi_t; anchors are checked. (The resistor constants were verified against the
    entire Table 43 during development.)
"""

from __future__ import annotations

import pytest
from app.engine.types import OperatingInputs

from app.engine.families import resistor
from app.engine.registry import get_plugin
from app.engine.stress_factors import pi_t
from app.engine.taxonomy import all_keys, lookup


def _resistor_keys():
    return [k for k in all_keys() if lookup(*k)["family"] == "resistor"]


# ---------------------------------------------------------------------------
# Guard 1: every resistor row resolves to the resistor plugin, uses the single
# constant set, and carries NO voltage_spec (no pi_U/pi_I for resistors).
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("key", _resistor_keys())
def test_resistor_row_shape(key):
    row = lookup(*key)
    assert get_plugin(row["family"]) is resistor
    assert row["constant_set"] == "resistor", f"{key} must use the single 'resistor' set"
    assert row.get("voltage_spec") is None, f"{key} must carry no voltage_spec"
    assert row.get("current_spec") is None, f"{key} must carry no current_spec"
    # theta_ref is 55 or 85 (Table 41), nothing else.
    assert row["theta_ref"] in (55.0, 85.0), f"{key} theta_ref must be 55 or 85"


def test_resistor_theta_ref_split():
    """metal_oxide + wire_wound are 85 C; every other resistor type is 55 C
    (Table 41)."""
    for key in _resistor_keys():
        tech = key[1]
        expected = 85.0 if tech in ("metal_oxide", "wire_wound") else 55.0
        assert lookup(*key)["theta_ref"] == expected, f"{key} theta_ref should be {expected}"


def test_there_are_eight_resistor_leaves():
    assert len(_resistor_keys()) == 8


# ---------------------------------------------------------------------------
# Guard 2: evaluate() returns EXACTLY {pi_T} -- never pi_U / pi_I. Exercised
# through the plugin so it covers build_conditions + evaluate.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("key", _resistor_keys())
def test_resistor_evaluate_pi_t_only(key):
    row = lookup(*key)
    cond = resistor.build_conditions(row, OperatingInputs(theta_op=85.0, theta_ref=row["theta_ref"]))
    r = resistor.evaluate(cond)
    assert set(r.factors) == {"pi_T"}, f"{key} must apply pi_T only, got {set(r.factors)}"
    assert "pi_U" not in r.factors
    assert "pi_I" not in r.factors


def test_resistor_ignores_stress_inputs():
    """Resistors have no pi_U/pi_I, so supplying voltage/current inputs must not
    change the result (they are accepted for signature uniformity, ignored)."""
    row = lookup("resistor", "carbon_film", "standard")
    base = resistor.evaluate(resistor.build_conditions(row, OperatingInputs(theta_op=85.0, theta_ref=55.0)))
    with_inputs = resistor.evaluate(resistor.build_conditions(
        row, OperatingInputs(theta_op=85.0, theta_ref=55.0,
        u_op=10.0, u_op_over_u_rat=0.9, i_op_over_i_rat=0.9,)))
    assert base.factors == with_inputs.factors


# ---------------------------------------------------------------------------
# Guard 3: pi_T == 1 on the diagonal, both theta_ref rows. COMPUTED invariant.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("theta_ref", [55.0, 85.0])
def test_resistor_pi_t_unity_on_diagonal(theta_ref):
    A, ea1, ea2 = resistor._RESISTOR_A, resistor._RESISTOR_EA1, resistor._RESISTOR_EA2
    assert pi_t(theta_op=theta_ref, theta_ref=theta_ref, A=A, ea1=ea1, ea2=ea2) == pytest.approx(1.0, abs=1e-12)


# ---------------------------------------------------------------------------
# Guard 4: Table 43 anchors (regression pins) for both theta_ref rows.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("theta_op,expected", [
    (25.0, 0.49), (55.0, 1.0), (80.0, 1.8), (125.0, 5.1),  # Table 43, theta_ref=55
])
def test_resistor_pi_t_anchor_ref55(theta_op, expected):
    A, ea1, ea2 = resistor._RESISTOR_A, resistor._RESISTOR_EA1, resistor._RESISTOR_EA2
    assert pi_t(theta_op=theta_op, theta_ref=55.0, A=A, ea1=ea1, ea2=ea2) == pytest.approx(expected, rel=0.03)


@pytest.mark.parametrize("theta_op,expected", [
    (25.0, 0.25), (85.0, 1.0), (100.0, 1.4), (125.0, 2.6),  # Table 43, theta_ref=85
])
def test_resistor_pi_t_anchor_ref85(theta_op, expected):
    A, ea1, ea2 = resistor._RESISTOR_A, resistor._RESISTOR_EA1, resistor._RESISTOR_EA2
    assert pi_t(theta_op=theta_op, theta_ref=85.0, A=A, ea1=ea1, ea2=ea2) == pytest.approx(expected, rel=0.03)


# ---------------------------------------------------------------------------
# Guard 5: resistor_computed theta_op (Eq 27) through the SERVICE.
# theta_op = theta_amb + (theta_max - 40)*(P_op/P_rat).
# ---------------------------------------------------------------------------

def _service():
    """Build the failure-rate service with a concrete taxonomy adapter.

    TaxonomyPort is a Protocol (an interface) and cannot be instantiated; the
    service only needs an object exposing `.lookup(component_class, technology,
    subtype)`. We wrap the module-level taxonomy.lookup in a tiny adapter -- the
    same duck-typed shape the production adapter satisfies -- so this test needs
    no knowledge of the real adapter class.
    """
    from app.services.failure_rate_service import FailureRateService
    from app.engine import taxonomy as _tax

    class _TaxonomyAdapter:
        def lookup(self, component_class, technology, subtype):
            return _tax.lookup(component_class, technology, subtype)

    return FailureRateService(_TaxonomyAdapter())


def test_resistor_computed_theta_op_eq27():
    """A carbon-film resistor at theta_amb=40, theta_max=155, P_op=0.5, P_rat=1.0
    -> delta_T = (155-40)*0.5 = 57.5 -> theta_op = 97.5. Verify the computed
    theta_op flows into the breakdown."""
    from app.models.failure_rate import (
        FailureRateRequest, ComponentType, ThetaOpResistorComputed, ThetaRefTable,
    )
    svc = _service()
    req = FailureRateRequest(
        base_norm="Custom", operating_norm="IEC61709", modes_norm="Custom",
        component=ComponentType(component_class="resistor", technology="carbon_film", subtype="standard"),
        lambda_ref=10.0,
        theta_op=ThetaOpResistorComputed(method="resistor_computed", theta_amb=40.0, theta_max=155.0, p_op=0.5, p_rat=1.0),
        theta_ref=ThetaRefTable(method="table"),
    )
    resp = svc.calculate(req)
    bd = resp.breakdown
    assert bd.theta_op == pytest.approx(97.5, abs=1e-6)
    assert bd.theta_op_method == "resistor_computed"
    assert bd.theta_ref == 55.0            # carbon_film table value
    assert set(bd.factors) == {"pi_T"}     # resistor -> pi_T only
    assert bd.lambda_op > 0