"""Golden fixtures: every tabulated pi value of SN 29500-4 Tables 5, 6 and 8
(spec Appendix B.6), reproduced from eqs. 4.4 / 4.5 with the SN constants.
Tolerance: 6 % relative -- the tables print two significant figures (spec B.6).
A '-' cell (None here) is outside the tabulated range and is not asserted as a
value; the operating stage flags it (tests/test_sn29500_operating.py)."""

import pytest

from app.engine.data import sn29500 as sn
from app.engine.forms import arrhenius_2ea_steps, voltage_ratio

S = sn.STRESS
N = None

RATIOS = [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0]
TABLE5 = {
    "film_paper_metallized": [0.26, 0.36, 0.5, 0.71, 1, 1.4, 2, 2.9, 4.2, 6.1],
    "film_polycarbonate": [0.23, 0.3, 0.42, 0.63, 1, 1.7, 2.9, 5.2, 9.8, 19],
    "film_ks_kp_kt": [0.24, 0.32, 0.45, 0.66, 1, 1.5, 2.4, 3.9, 6.4, 11],
    "glass": [0.19, 0.28, 0.42, 0.64, 1, 1.6, 2.5, 4, 6.3, 10],
    "mica": [0.32, 0.42, 0.55, 0.74, 1, 1.4, 1.9, 2.6, 3.6, 5],
    "ceramic": [0.2, 0.3, 0.45, 0.67, 1, 1.5, 2.2, 3.3, 5, 7.4],
    "al_non_solid": [0.39, 0.44, 0.51, 0.58, 0.66, 0.76, 0.87, 1, 1.1, 1.3],
    "al_solid": [0.15, 0.16, 0.19, 0.24, 0.31, 0.44, 0.64, 1, 1.6, 2.8],
    "ta_non_solid": [0.66, 0.73, 0.81, 0.9, 1, 1.1, 1.2, 1.4, 1.5, 1.7],
    "ta_solid": [0.021, 0.053, 0.14, 0.37, 1, 2.7, 7.4, 20, 56, 154],
}

T6 = [20, 30, 40, 50, 60, 70, 80, 85, 90, 100, 105, 110, 120, 125]
TABLE6 = {
    "cap_paper_group": [0.28, 0.54, 1, 1.8, 3.1, 5.2, 9, 12, 16, 33, 49, 77, 206, 346],
    "cap_polycarbonate": [0.24, 0.5, 1, 1.9, 3.6, 6.7, 13, 18, 27, 63, 103, 173, 514, 900],
    "cap_glass_mica": [0.45, 0.67, 1, 1.54, 2.48, 4.2, 7.45, 10, N, N, N, N, N, N],
    "cap_ceramic": [0.41, 0.65, 1, 1.5, 2.2, 3.1, 4.4, 5.1, 6, 8.1, 9.3, 10.7, 14, 16],
    "cap_al_non_solid": [0.26, 0.51, 1, 1.9, 3.7, 7.2, 14, 20, 28, 55, 77, 107, 206, 286],
    "cap_al_solid": [0.88, 0.94, 1, 1.07, 1.15, 1.23, 1.32, 1.37, 1.42, 1.52, 1.6, 1.63, 1.75, 1.81],
    "cap_ta_non_solid": [0.74, 0.83, 1, 1.3, 1.8, 2.7, 4, 5, N, N, N, N, N, N],
    "cap_ta_solid": [0.49, 0.7, 1, 1.45, 2.2, 3.7, 7, 10, 15, 32, 49, 73, 165, 245],
    "cap_variable": [0.68, 0.83, 1, 1.2, 1.4, 1.6, 1.9, 2, 2.2, 2.5, 2.6, 2.8, 3.1, 3.3],
}

T8 = [25, 30, 40, 50, 60, 70, 80, 90, 100, 110, 120, 125]
TABLE8 = {
    ("resistor", 55): [0.49, 0.56, 0.71, 0.89, 1.1, 1.4, 1.8, 2.2, 2.8, 3.6, 4.6, 5.1],
    ("resistor", 85): [0.25, 0.28, 0.35, 0.45, 0.56, 0.71, 0.89, 1.1, 1.4, 1.8, 2.3, 2.6],
    ("inductor", 55): [0.79, 0.82, 0.89, 0.96, 1.1, 1.2, 1.5, 2.3, 4.3, 8.8, 19, 29],
    ("inductor", 60): [0.75, 0.78, 0.84, 0.91, 1, 1.1, 1.5, 2.2, 4, 8.4, 18, 27],
    ("inductor", 85): [0.43, 0.44, 0.48, 0.52, 0.57, 0.66, 0.83, 1.3, 2.3, 4.8, 10, 15],
}


def _pi_t(group, theta_2, theta_1):
    g = S.pi_T[group]
    return arrhenius_2ea_steps(theta_2, theta_1, A=g.A, ea1=g.ea1, ea2=g.ea2, inv_k=S.inv_k,
                               theta_u_ref=S.theta_u_ref, kelvin_offset=S.kelvin_offset)["pi_T"]


def _cells(table, columns):
    return [(name, col, val) for name, vals in table.items()
            for col, val in zip(columns, vals) if val is not None]


@pytest.mark.parametrize("group, ratio, tabulated", _cells(TABLE5, RATIOS))
def test_table5_pi_u(group, ratio, tabulated):
    g = S.pi_U[group]
    got = voltage_ratio(ratio, c2=g.c2, c3=g.c3, u_ref_ratio=g.u_ref_over_u_max, label="golden")
    assert got == pytest.approx(tabulated, rel=0.06)


@pytest.mark.parametrize("group, theta_2, tabulated", _cells(TABLE6, T6))
def test_table6_capacitor_pi_t(group, theta_2, tabulated):
    assert _pi_t(group, theta_2, 40) == pytest.approx(tabulated, rel=0.06)


@pytest.mark.parametrize("key, theta_2, tabulated", _cells(TABLE8, T8))
def test_table8_resistor_inductor_pi_t(key, theta_2, tabulated):
    group, theta_1 = key
    assert _pi_t(group, theta_2, theta_1) == pytest.approx(tabulated, rel=0.06)


def test_fixture_size():
    assert len(_cells(TABLE5, RATIOS)) + len(_cells(TABLE6, T6)) + len(_cells(TABLE8, T8)) == 274
