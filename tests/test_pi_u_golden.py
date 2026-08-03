# tests/test_pi_u_golden.py
"""
GOLDEN SUITE -- pi_U vs IEC 61709:2017 Tables 11 and 12.

This is a GATE, not a smoke test. The golden values below are transcribed BY
HAND from the table images and are the independent oracle; the closed-form
pi_u_cmos / pi_u_analog must reproduce them within +/- half the last tabulated
digit. Verify every value here against your copy of the standard before
trusting this gate -- the images are the only source.

Tolerance rule: +/- 0.5 * 10^(-decimals of the tabulated value). So a value
printed as "0.8" admits +/-0.05; "0.75" admits +/-0.005; "1" admits +/-0.5.
Values are stored as STRINGS to preserve their tabulated precision.

BOUNDARY COLUMNS ("<=3", "<=0.3"): tested at exactly 3 V and ratio 0.3. The
standard caps these columns ("3 or less -> 0.8"); our formula is continuous and
does NOT clamp below them. Whether to clamp pi_U below the tabulated floor is a
policy decision (see note at the bottom), so we do not assert the clamp here.
"""

import math

import pytest

from app.engine.stress_factors import pi_u_analog, pi_u_cmos


def _tol(tabulated: str) -> float:
    """+/- half the last tabulated digit."""
    decimals = len(tabulated.split(".")[1]) if "." in tabulated else 0
    return 0.5 * 10 ** (-decimals)


# --- Table 11: pi_U for digital CMOS-family ICs (absolute form) --------------
# U_op (V) -> pi_U.  U_ref = 5 V, C1 = 0.1, C2 = 1  =>  pi_U = exp(0.1*(U_op-5)).
# The "<=3" column is keyed at 3.
TABLE_11 = {
    3:  "0.8",
    4:  "0.9",
    5:  "1",
    6:  "1.1",
    7:  "1.2",
    8:  "1.3",
    9:  "1.5",
    10: "1.6",
    11: "1.8",
    12: "2.0",
    13: "2.2",
    14: "2.5",
    15: "2.7",
}


@pytest.mark.parametrize("u_op,tab", TABLE_11.items())
def test_pi_u_cmos_table_11(u_op, tab):
    got = pi_u_cmos(u_op)
    assert math.isclose(got, float(tab), abs_tol=_tol(tab)), (
        f"U_op={u_op}: formula {got:.4f} vs Table 11 {tab} (tol {_tol(tab)})"
    )


# --- Table 12: pi_U for bipolar analog ICs (ratio form) ----------------------
# U_op/U_rat -> pi_U.  U_ref/U_rat = 0.7, C2 = 4.4, C3 = 1.4.
# The "<=0.3" column is keyed at 0.3.
TABLE_12 = {
    0.3: "0.75",
    0.4: "0.77",
    0.5: "0.80",
    0.6: "0.87",
    0.7: "1.0",
    0.8: "1.3",
    0.9: "1.8",
    1.0: "3.0",
}


@pytest.mark.parametrize("ratio,tab", TABLE_12.items())
def test_pi_u_analog_table_12(ratio, tab):
    got = pi_u_analog(ratio)
    assert math.isclose(got, float(tab), abs_tol=_tol(tab)), (
        f"ratio={ratio}: formula {got:.4f} vs Table 12 {tab} (tol {_tol(tab)})"
    )


# --- Structural invariants ---------------------------------------------------

def test_pi_u_cmos_unity_at_reference():
    # At U_op = U_ref = 5 V, pi_U == 1 exactly.
    assert math.isclose(pi_u_cmos(5.0), 1.0, abs_tol=1e-12)


def test_pi_u_analog_unity_at_reference():
    # At U_op/U_rat = 0.7 (the reference ratio), pi_U == 1 exactly.
    assert math.isclose(pi_u_analog(0.7), 1.0, abs_tol=1e-9)


def test_pi_u_cmos_monotonic():
    vals = [pi_u_cmos(u) for u in range(3, 16)]
    assert all(b > a for a, b in zip(vals, vals[1:]))


def test_pi_u_analog_monotonic():
    rs = [0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0]
    vals = [pi_u_analog(r) for r in rs]
    assert all(b > a for a, b in zip(vals, vals[1:]))