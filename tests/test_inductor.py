# tests/test_inductor.py
"""
Inductor / transformer / coil STRUCTURAL guards + the Eq-31 inductor_ref
theta_ref check. Mirrors test_resistor.py (the other pi_T-only family), plus a
test of the inductor-specific theta_ref method (the one novel piece).

WHAT THIS PROVES
    - every inductor taxonomy row resolves to the inductor plugin
    - single constant_set "inductor", no voltage_spec/current_spec (no pi_U/pi_I)
    - evaluate() returns EXACTLY {pi_T}
    - theta_ref split: 55 (LF/HF), 60 (EMC <=3A), 85 (EMC >3A, mains/SMPS)
    - pi_T == 1 on the diagonal for all three theta_ref rows
    - Table 46 anchors match for theta_ref 55, 60, 85
    - inductor_ref resolves theta_ref = 40 + 0.5*P_rat*R_th (Eq 31), with the
      0.5 and 40 fixed in the engine -- through the service

WHAT THIS DOES NOT PROVE (deferred, consistent with other families)
    Full Table 46 cell-for-cell transcription -- pi_T uses the already-verified
    pi_t (checked against the entire Table 46 during development); anchors here.
"""

from __future__ import annotations

import pytest
from app.engine.types import OperatingInputs

from app.engine.families import inductor
from app.engine.registry import get_plugin
from app.engine.stress_factors import pi_t
from app.engine.taxonomy import all_keys, lookup


def _inductor_keys():
    return [k for k in all_keys() if lookup(*k)["family"] == "inductor"]


# ---------------------------------------------------------------------------
# Guard 1: row shape -- resolves to the inductor plugin, single constant set,
# no voltage/current spec.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("key", _inductor_keys())
def test_inductor_row_shape(key):
    row = lookup(*key)
    assert get_plugin(row["family"]) is inductor
    assert row["constant_set"] == "inductor", f"{key} must use the single 'inductor' set"
    assert row.get("voltage_spec") is None, f"{key} must carry no voltage_spec"
    assert row.get("current_spec") is None, f"{key} must carry no current_spec"
    assert row["theta_ref"] in (55.0, 60.0, 85.0), f"{key} theta_ref must be 55/60/85"


def test_inductor_theta_ref_split():
    """Table 44: EMC <=3A -> 60; EMC >3A + mains/SMPS -> 85; LF/HF -> 55."""
    expected = {
        ("inductor", "emc", "le_3a"): 60.0,
        ("inductor", "emc", "gt_3a"): 85.0,
        ("inductor", "low_frequency", "standard"): 55.0,
        ("inductor", "high_frequency", "standard"): 55.0,
        ("inductor", "mains_smps_transformer", "standard"): 85.0,
    }
    for key in _inductor_keys():
        assert lookup(*key)["theta_ref"] == expected[key], f"{key} theta_ref mismatch"


def test_there_are_five_inductor_leaves():
    assert len(_inductor_keys()) == 5


# ---------------------------------------------------------------------------
# Guard 2: evaluate() returns EXACTLY {pi_T} -- never pi_U / pi_I.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("key", _inductor_keys())
def test_inductor_evaluate_pi_t_only(key):
    row = lookup(*key)
    cond = inductor.build_conditions(row, OperatingInputs(theta_op=90.0, theta_ref=row["theta_ref"]))
    r = inductor.evaluate(cond)
    assert set(r.factors) == {"pi_T"}, f"{key} must apply pi_T only, got {set(r.factors)}"


def test_inductor_ignores_stress_inputs():
    """No pi_U/pi_I, so voltage/current inputs must not change the result."""
    row = lookup("inductor", "low_frequency", "standard")
    base = inductor.evaluate(inductor.build_conditions(row, OperatingInputs(theta_op=90.0, theta_ref=55.0)))
    with_inputs = inductor.evaluate(inductor.build_conditions(
        row, OperatingInputs(theta_op=90.0, theta_ref=55.0,
        u_op=10.0, u_op_over_u_rat=0.9, i_op_over_i_rat=0.9,)))
    assert base.factors == with_inputs.factors


# ---------------------------------------------------------------------------
# Guard 3: pi_T == 1 on the diagonal, all three theta_ref rows.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("theta_ref", [55.0, 60.0, 85.0])
def test_inductor_pi_t_unity_on_diagonal(theta_ref):
    A, ea1, ea2 = inductor._INDUCTOR_A, inductor._INDUCTOR_EA1, inductor._INDUCTOR_EA2
    assert pi_t(theta_op=theta_ref, theta_ref=theta_ref, A=A, ea1=ea1, ea2=ea2) == pytest.approx(1.0, abs=1e-12)


# ---------------------------------------------------------------------------
# Guard 4: Table 46 anchors (regression pins) for all three theta_ref rows.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("theta_ref,theta_op,expected", [
    (55.0, 25.0, 0.79), (55.0, 55.0, 1.0), (55.0, 85.0, 1.9), (55.0, 125.0, 29.0),
    (60.0, 25.0, 0.75), (60.0, 60.0, 1.0), (60.0, 100.0, 4.0),
    (85.0, 25.0, 0.43), (85.0, 85.0, 1.0), (85.0, 125.0, 15.0),
])
def test_inductor_pi_t_anchors(theta_ref, theta_op, expected):
    A, ea1, ea2 = inductor._INDUCTOR_A, inductor._INDUCTOR_EA1, inductor._INDUCTOR_EA2
    assert pi_t(theta_op=theta_op, theta_ref=theta_ref, A=A, ea1=ea1, ea2=ea2) == pytest.approx(expected, rel=0.04)


# ---------------------------------------------------------------------------
# Guard 5: inductor_ref theta_ref (Eq 31) through the SERVICE.
# theta_ref = 40 + 0.5 * P_rat * R_th_amb, with 0.5 and 40 fixed in the engine.
# ---------------------------------------------------------------------------

def _service():
    """Service with a duck-typed taxonomy adapter (TaxonomyPort is a Protocol
    and cannot be instantiated; the norm only calls .lookup)."""
    from app.services.failure_rate_service import FailureRateService
    from app.engine import taxonomy as _tax

    class _TaxonomyAdapter:
        def lookup(self, component_class, technology, subtype):
            return _tax.lookup(component_class, technology, subtype)

    return FailureRateService(_TaxonomyAdapter())


def test_inductor_ref_theta_ref_eq31():
    """LF inductor, P_rat=2 W, R_th=15 K/W -> delta_T_ref = 0.5*2*15 = 15 ->
    theta_ref = 55. theta_op direct = 55 -> pi_T should be ~1 (op == ref)."""
    from app.models.failure_rate import (
        FailureRateRequest, ComponentType, ThetaOpDirect, ThetaRefInductor,
    )
    svc = _service()
    req = FailureRateRequest(
        base_norm="Custom", operating_norm="IEC61709", modes_norm="Custom",
        component=ComponentType(component_class="inductor", technology="low_frequency", subtype="standard"),
        lambda_ref=10.0,
        theta_op=ThetaOpDirect(method="direct", theta_op=55.0),
        theta_ref=ThetaRefInductor(method="inductor_ref", p_rat=2.0, r_th_amb=15.0),
    )
    resp = svc.calculate(req)
    bd = resp.breakdown
    assert bd.theta_ref == pytest.approx(55.0, abs=1e-6)   # 40 + 0.5*2*15
    assert bd.theta_ref_method == "inductor_ref"
    assert bd.theta_op == pytest.approx(55.0)
    assert bd.factors["pi_T"] == pytest.approx(1.0, rel=1e-6)  # op == ref
    assert set(bd.factors) == {"pi_T"}


def test_inductor_ref_differs_from_table():
    """A larger P_rat*R_th pushes theta_ref above the tabulated 55, giving a
    different (lower) pi_T at the same theta_op -- proving inductor_ref actually
    recomputes theta_ref rather than using the table value."""
    from app.models.failure_rate import (
        FailureRateRequest, ComponentType, ThetaOpDirect, ThetaRefInductor, ThetaRefTable,
    )
    svc = _service()
    common = dict(
        base_norm="Custom", operating_norm="IEC61709", modes_norm="Custom",
        component=ComponentType(component_class="inductor", technology="low_frequency", subtype="standard"),
        lambda_ref=10.0,
        theta_op=ThetaOpDirect(method="direct", theta_op=90.0),
    )
    # table -> theta_ref 55
    table_bd = svc.calculate(FailureRateRequest(**common, theta_ref=ThetaRefTable(method="table"))).breakdown
    # inductor_ref with P_rat=4, R_th=20 -> theta_ref = 40 + 0.5*4*20 = 80
    ind_bd = svc.calculate(FailureRateRequest(
        **common, theta_ref=ThetaRefInductor(method="inductor_ref", p_rat=4.0, r_th_amb=20.0),
    )).breakdown
    assert table_bd.theta_ref == pytest.approx(55.0)
    assert ind_bd.theta_ref == pytest.approx(80.0)
    # Same theta_op (90) but higher theta_ref -> lower pi_T for inductor_ref.
    assert ind_bd.factors["pi_T"] < table_bd.factors["pi_T"]