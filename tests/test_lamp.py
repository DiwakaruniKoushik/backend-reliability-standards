# tests/test_lamp.py
"""
Signal and pilot lamp tests (IEC 61709 clause 18, Tables 60-61).
lambda = lambda_ref * pi_U (Eq 36) -- pi_U only, no pi_T.

WHAT THIS PROVES
    - the 4 lamp rows resolve to the lamp plugin; lamp_type matches technology
    - every DEFINED Table 61 cell reproduces exactly (all 4 lamp types)
    - linear interpolation between tabulated ratio points
    - the "<= 0.70" floor for signal lamps (pi_U = 0.02)
    - only pi_U is produced (no pi_T / pi_ES / pi_S)
    - FAIL LOUD outside a lamp's defined range, across a "-" gap, or with no ratio
    - a service round-trip: user supplies U_op and U_rat separately, the
      service derives U_op/U_rat, and pi_U is read from Table 61

WHY TABLE NOT FORMULA: Eq 3 (general pi_U) does NOT reproduce Table 61 for
signal (~33% off) or glow (~13% off) lamps, so the table is authoritative and
pi_U is read from it (interpolated). These tests pin the table values.
"""

from __future__ import annotations

import pytest

from app.engine.families import lamp
from app.engine.exceptions import MissingRequiredInput
from app.engine.registry import get_plugin
from app.engine.taxonomy import all_keys, lookup
from app.engine.types import OperatingInputs

# Table 61 DEFINED cells (ratio -> pi_U) per lamp type.
_TABLE_61 = {
    "incandescent_signal": [
        (0.70, 0.02), (0.80, 0.10), (0.85, 0.20), (0.90, 0.30), (0.95, 0.60),
        (1.00, 1.00), (1.05, 1.70), (1.10, 3.00), (1.15, 4.50), (1.20, 7.00), (1.30, 17.00),
    ],
    "halogen": [(0.95, 0.60), (1.00, 1.00), (1.05, 1.70), (1.10, 3.00)],
    "incandescent_hv_traffic": [(0.95, 0.60), (1.00, 1.00), (1.05, 2.00), (1.10, 4.00)],
    "glow": [(0.90, 0.50), (0.95, 0.70), (1.00, 1.00), (1.05, 1.30), (1.10, 1.60), (1.15, 2.00)],
}


def _lamp_keys():
    return [k for k in all_keys() if lookup(*k)["family"] == "lamp"]


def _pi_u(lamp_type, ratio):
    row = lookup("lamp", lamp_type, "standard")
    ctx = OperatingInputs(theta_op=40.0, theta_ref=40.0, u_op_over_u_rat=ratio)
    return lamp.evaluate(lamp.build_conditions(row, ctx)).factors["pi_U"]


# ---------------------------------------------------------------------------
# Guard 1: rows resolve; lamp_type matches technology.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("key", _lamp_keys())
def test_lamp_row_shape(key):
    row = lookup(*key)
    assert get_plugin(row["family"]) is lamp
    assert row["constant_set"] == "lamp"
    assert isinstance(row.get("voltage_spec"), dict) and row["voltage_spec"].get("kind") == "ratio"
    assert row["lamp_type"] == key[1]


def test_there_are_four_lamp_leaves():
    assert len(_lamp_keys()) == 4


# ---------------------------------------------------------------------------
# Guard 2: every defined Table 61 cell reproduces exactly.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("lamp_type", list(_TABLE_61))
def test_lamp_exact_table_values(lamp_type):
    for ratio, expected in _TABLE_61[lamp_type]:
        got = _pi_u(lamp_type, ratio)
        assert got == pytest.approx(expected), f"{lamp_type} r={ratio}: {got} != {expected}"


# ---------------------------------------------------------------------------
# Guard 3: interpolation + signal floor.
# ---------------------------------------------------------------------------

def test_lamp_interpolation():
    # signal 0.87 between 0.85(0.20) and 0.90(0.30): 0.20 + 0.4*0.10 = 0.24
    assert _pi_u("incandescent_signal", 0.87) == pytest.approx(0.24)
    # signal 1.02 between 1.0(1.0) and 1.05(1.70): 1.0 + 0.4*0.70 = 1.28
    assert _pi_u("incandescent_signal", 1.02) == pytest.approx(1.28)
    # glow 0.97 between 0.95(0.70) and 1.0(1.0): 0.70 + 0.4*0.30 = 0.82
    assert _pi_u("glow", 0.97) == pytest.approx(0.82)


def test_signal_floor_at_or_below_070():
    assert _pi_u("incandescent_signal", 0.70) == pytest.approx(0.02)
    assert _pi_u("incandescent_signal", 0.50) == pytest.approx(0.02)
    assert _pi_u("incandescent_signal", 0.10) == pytest.approx(0.02)


# ---------------------------------------------------------------------------
# Guard 4: only pi_U (no pi_T/pi_ES/pi_S).
# ---------------------------------------------------------------------------

def test_lamp_only_pi_u_factor():
    row = lookup("lamp", "incandescent_signal", "standard")
    r = lamp.evaluate(lamp.build_conditions(row, OperatingInputs(theta_op=40.0, theta_ref=40.0, u_op_over_u_rat=1.05)))
    assert set(r.factors) == {"pi_U"}
    assert "pi_T" not in r.factors and "pi_ES" not in r.factors and "pi_S" not in r.factors


# ---------------------------------------------------------------------------
# Guard 5: FAIL LOUD.
# ---------------------------------------------------------------------------

def test_lamp_above_max_raises():
    with pytest.raises(MissingRequiredInput):
        _pi_u("incandescent_signal", 1.5)   # above 1.30


def test_halogen_below_defined_raises():
    with pytest.raises(MissingRequiredInput):
        _pi_u("halogen", 0.80)              # below 0.95 (in the "-" region)


def test_halogen_above_defined_raises():
    with pytest.raises(MissingRequiredInput):
        _pi_u("halogen", 1.20)              # above 1.10


def test_glow_below_defined_raises():
    with pytest.raises(MissingRequiredInput):
        _pi_u("glow", 0.85)                # below 0.90


def test_lamp_missing_ratio_raises():
    row = lookup("lamp", "halogen", "standard")
    ctx = OperatingInputs(theta_op=40.0, theta_ref=40.0)  # no u_op_over_u_rat
    with pytest.raises(MissingRequiredInput):
        lamp.evaluate(lamp.build_conditions(row, ctx))


# ---------------------------------------------------------------------------
# Guard 6: service round-trip -- user supplies U_op and U_rat separately.
# ---------------------------------------------------------------------------

def _service():
    from app.services.failure_rate_service import FailureRateService
    from app.engine import taxonomy as _tax

    class _TaxonomyAdapter:
        def lookup(self, component_class, technology, subtype):
            return _tax.lookup(component_class, technology, subtype)

    return FailureRateService(_TaxonomyAdapter())


def test_lamp_service_round_trip():
    """U_op=12.6, U_rat=12 -> ratio 1.05 -> signal pi_U=1.70 -> lambda_op=17.0."""
    from app.models.failure_rate import (
        FailureRateRequest, ComponentType, ThetaOpDirect, ThetaRefTable, VoltageInput,
    )
    svc = _service()
    req = FailureRateRequest(
        base_norm="Custom", operating_norm="IEC61709", modes_norm="Custom",
        component=ComponentType(component_class="lamp", technology="incandescent_signal", subtype="standard"),
        lambda_ref=10.0,
        theta_op=ThetaOpDirect(method="direct", theta_op=40.0),
        theta_ref=ThetaRefTable(method="table"),
        voltage=VoltageInput(u_op=12.6, u_rat=12.0),   # ratio derived by the service
    )
    bd = svc.calculate(req).breakdown
    assert set(bd.factors) == {"pi_U"}
    assert bd.factors["pi_U"] == pytest.approx(1.70)
    assert bd.lambda_op == pytest.approx(17.0)   # 10 * 1.70