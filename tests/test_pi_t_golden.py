# tests/test_pi_t_golden.py
"""
GOLDEN SUITE -- pi_T vs IEC 61709:2017 Tables 14 and 15.

The GATE for the temperature model (Eq 6). Golden values are transcribed BY
HAND from the table images and are the independent oracle; pi_t must reproduce
them. Verify every value against your copy of the standard -- images are the
only source. Constants come from ic.IC_CONSTANTS (single source of truth), so
this also pins that the general/special sets are wired correctly.

TOLERANCE -- combined: a cell PASSES if the formula is within half the last
tabulated digit OR within 5% relative. Both are needed because IEC rounded the
tables coarsely: ~13 cells in Table 14 round past a half-digit (e.g. true
~29.3 printed as "30", true ~150.8 printed as "150"). A rigid half-digit rule
would fail on IEC's rounding, not on real errors. 5% relative absorbs that
while still catching any genuine formula break (which diverges far more than
5%). Worst observed relative difference across all 308 cells is 4.3%.

theta_op column headers (both tables); the "<=25" column is keyed at 25.
"""

import pytest

from app.engine.families.ic import IC_CONSTANTS
from app.engine.stress_factors import pi_t

COLS = [25, 30, 35, 40, 45, 50, 55, 60, 65, 70, 75, 80, 85, 90, 95,
        100, 110, 120, 130, 140, 150, 175]

# --- Table 14: general constants (A=0.9, Ea1=0.3, Ea2=0.7). theta_ref -> row.
TABLE_14 = {
    40:  ["0.54","0.67","0.82","1","1.2","1.5","1.8","2.2","2.7","3.3","4.1","5.1","6.3","7.7","9.6","12","18","28","44","67","102","275"],
    45:  ["0.44","0.54","0.67","0.82","1","1.2","1.5","1.8","2.2","2.7","3.4","4.1","5.1","6.3","7.8","9.7","15","23","36","55","83","225"],
    50:  ["0.36","0.45","0.55","0.67","0.82","1","1.2","1.5","1.8","2.2","2.8","3.4","4.2","5.2","6.4","8","12","19","30","45","68","184"],
    55:  ["0.3","0.37","0.45","0.55","0.67","0.82","1","1.2","1.5","1.8","2.3","2.8","3.4","4.2","5.3","6.5","10","16","24","37","56","150"],
    60:  ["0.24","0.3","0.37","0.45","0.55","0.67","0.82","1","1.2","1.5","1.8","2.3","2.8","3.5","4.4","5.3","8.2","13","20","30","46","123"],
    65:  ["0.2","0.24","0.3","0.37","0.45","0.54","0.67","0.82","1","1.2","1.5","1.9","2.3","2.8","3.5","4.4","6.7","10","16","24","37","100"],
    70:  ["0.16","0.2","0.24","0.3","0.37","0.45","0.54","0.67","0.82","1","1.2","1.5","1.9","2.3","2.9","3.6","5.5","8.5","13","20","30","82"],
    75:  ["0.13","0.16","0.2","0.24","0.3","0.36","0.44","0.54","0.66","0.82","1","1.2","1.5","1.9","2.3","2.9","4.5","6.9","11","16","25","67"],
    80:  ["0.11","0.13","0.16","0.2","0.24","0.29","0.36","0.44","0.54","0.66","0.81","1","1.2","1.5","1.9","2.3","3.6","5.69","8.6","13","20","54"],
    85:  ["0.087","0.11","0.13","0.16","0.2","0.24","0.29","0.36","0.44","0.54","0.66","0.81","1","1.2","1.5","1.9","2.9","4.5","6.9","11","16","44"],
    90:  ["0.07","0.086","0.11","0.13","0.16","0.19","0.24","0.29","0.35","0.43","0.53","0.66","0.81","1","1.2","1.5","2.4","3.7","5.6","8.7","13","36"],
    95:  ["0.057","0.07","0.085","0.1","0.13","0.16","0.19","0.23","0.29","0.35","0.43","0.53","0.65","0.81","1","1.2","1.9","3","4.6","7","11","29"],
    100: ["0.046","0.056","0.069","0.084","0.1","0.13","0.16","0.19","0.23","0.28","0.35","0.43","0.53","0.65","0.81","1","1.5","2.4","3.7","5.6","8.5","23"],
}

# --- Table 15: special constants (A=0.3, Ea1=0.3, Ea2=0.6). Image tabulates
#     only the theta_ref=55 row; add further rows here after verifying them.
TABLE_15 = {
    55: ["0.16","0.22","0.3","0.41","0.55","0.75","1","1.3","1.8","2.3","3.1","4.0","5.2","6.7","8.6","11","18","28","43","65","96","238"],
}


def _passes(got: float, tabulated: str) -> bool:
    f = float(tabulated)
    decimals = len(tabulated.split(".")[1]) if "." in tabulated else 0
    abs_tol = 0.5 * 10 ** (-decimals)
    return abs(got - f) <= abs_tol or abs(got - f) <= 0.05 * f


def _cells(table):
    for theta_ref, row in table.items():
        assert len(row) == len(COLS), f"row {theta_ref} has {len(row)} cells, expected {len(COLS)}"
        for theta_op, tab in zip(COLS, row):
            yield theta_ref, theta_op, tab


@pytest.mark.parametrize("theta_ref,theta_op,tab", list(_cells(TABLE_14)))
def test_pi_t_table_14_general(theta_ref, theta_op, tab):
    A, ea1, ea2 = IC_CONSTANTS["general"]
    got = pi_t(theta_op, theta_ref, A, ea1, ea2)
    assert _passes(got, tab), (
        f"general tref={theta_ref} top={theta_op}: formula {got:.4g} vs Table 14 {tab}"
    )


@pytest.mark.parametrize("theta_ref,theta_op,tab", list(_cells(TABLE_15)))
def test_pi_t_table_15_special(theta_ref, theta_op, tab):
    A, ea1, ea2 = IC_CONSTANTS["special"]
    got = pi_t(theta_op, theta_ref, A, ea1, ea2)
    assert _passes(got, tab), (
        f"special tref={theta_ref} top={theta_op}: formula {got:.4g} vs Table 15 {tab}"
    )


# --- Structural invariants (independent of transcription) --------------------

@pytest.mark.parametrize("theta_ref", list(TABLE_14) + list(TABLE_15))
def test_pi_t_unity_on_diagonal(theta_ref):
    # pi_T == 1 exactly when theta_op == theta_ref, for both constant sets.
    for cset in ("general", "special"):
        A, ea1, ea2 = IC_CONSTANTS[cset]
        assert abs(pi_t(theta_ref, theta_ref, A, ea1, ea2) - 1.0) < 1e-9


@pytest.mark.parametrize("cset", ["general", "special"])
def test_pi_t_monotonic_in_theta_op(cset):
    A, ea1, ea2 = IC_CONSTANTS[cset]
    vals = [pi_t(t, 55, A, ea1, ea2) for t in COLS]
    assert all(b > a for a, b in zip(vals, vals[1:]))