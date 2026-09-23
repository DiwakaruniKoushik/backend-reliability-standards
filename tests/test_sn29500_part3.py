"""SN 29500-3:2009-06 discrete semiconductors: golden transcription of
Appendix D (D.2 Transistors, D.3 Diodes, D.4 Power semiconductors) plus the
pi_U/pi_T golden fixtures from Appendix D.6. Tolerance: 6% relative (D.6
tables print 2-3 significant figures). The two Q20a cells (theta_j,1=160,
theta_j,2=30/35) are known SOURCE ERRATA: the printed values are swapped
between the two columns; asserted separately against the OTHER cell's
printed value (spec Q20a)."""

import pytest

from app.engine.data import sn29500 as sn
from app.engine.exceptions import MissingRequiredInput
from app.engine.forms import arrhenius_2ea_steps, voltage_ratio
from app.engine.stages.operating.sn29500 import SN29500OperatingNorm
from app.engine.taxonomy import _TAXONOMY

S = sn.STRESS
N = None

T = "transistor"
D = "diode"
P = "power_semiconductor"

# Appendix D.2 / D.3 / D.4: key -> (lambda_ref FIT, theta_j,1 degC, bracketed)
EXPECTED = {
    (T, "bipolar_universal", "standard"): (3, 55, False),
    (T, "bipolar_array", "standard"): (12, 55, False),
    (T, "bipolar_low_power", "standard"): (20, 85, False),
    (T, "bipolar_power", "standard"): (60, 100, False),
    (T, "fet", "junction"): (5, 55, False),
    (T, "fet", "mos"): (5, 55, False),
    (T, "mos_power", "standard"): (60, 100, False),
    (T, "igbt_power", "standard"): (60, 100, False),
    (T, "bipolar_microwave", "small_signal"): (10, 55, False),
    (T, "bipolar_microwave", "power"): (200, 125, False),
    (T, "gaas_fet", "low_noise"): (25, 95, False),
    (T, "gaas_fet", "medium_power"): (50, 110, False),
    (T, "gaas_fet", "high_power"): (250, 145, False),
    (T, "mosfet_microwave", "small_signal"): (10, 55, False),
    (T, "mosfet_microwave", "power"): (200, 125, False),
    (D, "universal", "standard"): (1, 55, False),
    (D, "schottky", "standard"): (1, 55, False),
    (D, "limiting_suppressor", "standard"): (7, 40, False),
    (D, "zener", "voltage_protection"): (1, 40, False),
    (D, "zener", "power_stabilization"): (25, 100, False),
    (D, "reference", "standard"): (7, 45, False),
    (D, "microwave_signal", "detector"): (20, 45, False),
    (D, "microwave_signal", "capacitance"): (10, 45, False),
    (D, "microwave_signal", "mixer"): (20, 70, False),
    (D, "microwave_signal", "pin"): (5, 55, False),
    (D, "microwave_power", "storage_varactor"): (200, 100, False),
    (D, "microwave_power", "gunn"): (500, 160, False),
    (D, "microwave_power", "impatt"): (500, 180, True),
    (D, "microwave_power", "pin"): (50, 100, False),
    (D, "hv_rectifier", "standard"): (200, 85, True),
    (P, "rectifier", "standard"): (2, 70, False),
    (P, "bridge", "standard"): (10, 85, False),
    (P, "schottky", "standard"): (10, 85, False),
    (P, "thyristor", "standard"): (50, 85, False),
    (P, "triac_diac", "standard"): (75, 85, False),
    (P, "igbt_module", "full_pack"): (70, 100, False),
    (P, "igbt_module", "six_pack"): (70, 100, False),
    (P, "igbt_module", "two_pack"): (70, 100, False),
    (P, "igbt_module", "one_pack"): (70, 100, False),
}

# eq. 4.1: bipolar universal + arrays get pi_D (drift-sensitive circuits)
DRIFT_TRANSISTORS = {(T, "bipolar_universal", "standard"), (T, "bipolar_array", "standard")}
# eq. 4.3: universal + Schottky diodes (Table 2) get pi_D
DRIFT_DIODES = {(D, "universal", "standard"), (D, "schottky", "standard")}
# reference + microwave diodes use the transistor/reference/microwave pi_T constants
REF_MICROWAVE_DIODES = {
    (D, "reference", "standard"), (D, "microwave_signal", "detector"),
    (D, "microwave_signal", "capacitance"), (D, "microwave_signal", "mixer"),
    (D, "microwave_signal", "pin"), (D, "microwave_power", "storage_varactor"),
    (D, "microwave_power", "gunn"), (D, "microwave_power", "impatt"),
    (D, "microwave_power", "pin"),
}

AMBIGUOUS = {
    (T, "igbt_power", "standard"),
    (P, "igbt_module", "full_pack"),
    (P, "igbt_module", "six_pack"),
    (P, "igbt_module", "two_pack"),
    (P, "igbt_module", "one_pack"),
}


def test_expected_row_count():
    assert len(EXPECTED) == 39


@pytest.mark.parametrize("key", sorted(EXPECTED))
def test_base_rate_row(key):
    lam, theta1, bracketed = EXPECTED[key]
    row = sn.base_row(key)
    assert row is not None, f"{key}: no SN 29500-3 base rate"
    assert (row.lambda_ref, row.theta_1, row.bracketed) == (lam, theta1, bracketed)
    assert row.theta_basis == "junction_temperature"
    assert row.edition == sn.EDITIONS["3"]


@pytest.mark.parametrize("key", sorted(k for k in EXPECTED if k[0] == "transistor"))
def test_transistor_u_ref(key):
    assert sn.base_row(key).u_ref_over_u_max == 0.5


def test_non_transistor_rows_have_no_u_ref():
    for key in EXPECTED:
        if key[0] != "transistor":
            assert sn.base_row(key).u_ref_over_u_max is None


def test_zener_notes():
    vp = sn.base_row((D, "zener", "voltage_protection"))
    assert any("without self-heating" in n.lower() for n in vp.notes)
    stab = sn.base_row((D, "zener", "power_stabilization"))
    assert any("self-heating must be included" in n.lower() for n in stab.notes)


@pytest.mark.parametrize("key", sorted(EXPECTED))
def test_type_assignment(key):
    model = sn.type_model(key)
    assert model is not None, f"{key}: no SN 29500-3 stress model"
    assert model.r == 0.08
    cls = key[0]
    if cls == "transistor":
        assert model.pi_U == "transistor"
        assert model.pi_T == "transistor_ref_microwave"
        assert (model.pi_D == "drift") == (key in DRIFT_TRANSISTORS)
    elif cls == "diode":
        assert model.pi_U is None
        if key in DRIFT_DIODES:
            assert model.pi_T == "diode_power"
            assert model.pi_D == "drift"
        elif key in REF_MICROWAVE_DIODES:
            assert model.pi_T == "transistor_ref_microwave"
            assert model.pi_D is None
        else:
            assert model.pi_T == "diode_power"
            assert model.pi_D is None
    else:  # power_semiconductor
        assert model.pi_U is None
        assert model.pi_T == "diode_power"
        assert model.pi_D is None


@pytest.mark.parametrize("key", sorted(EXPECTED))
def test_pivot_resolves(key):
    m = sn.pivot(key)
    assert m is not None, f"{key}: no SN 29500-3 pivot mapping"
    assert m.maps_to in _TAXONOMY and not _TAXONOMY[m.maps_to].get("deprecated")
    for alt in m.alternatives:
        assert alt in _TAXONOMY and not _TAXONOMY[alt].get("deprecated")


def test_igbt_types_are_the_only_part3_ambiguous_rows():
    amb = {k for k in EXPECTED if sn.pivot(k).ambiguous}
    assert amb == AMBIGUOUS
    for k in AMBIGUOUS:
        assert sn.pivot(k).alternatives


def test_pi_d_drift_categorical():
    g = S.pi_D["drift"]
    assert g.input == "drift_sensitive"
    assert g.values == {"no": 1.0, "yes": 2.0}


# --- D.6 golden fixtures -----------------------------------------------------

def _pi_t(group, theta_2, theta_1):
    g = S.pi_T[group]
    return arrhenius_2ea_steps(theta_2, theta_1, A=g.A, ea1=g.ea1, ea2=g.ea2, inv_k=S.inv_k,
                               theta_u_ref=S.theta_u_ref, kelvin_offset=S.kelvin_offset)["pi_T"]


# Table 5: pi_U for transistors vs U/U_max (hold_below 0.3)
RATIOS5 = [0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0]
TABLE5 = [1, 1, 1, 1, 1.1, 1.3, 1.8, 4]


@pytest.mark.parametrize("ratio, tabulated", list(zip(RATIOS5, TABLE5)))
def test_table5_pi_u_transistor(ratio, tabulated):
    g = S.pi_U["transistor"]
    got = voltage_ratio(ratio, c2=g.c2, c3=g.c3, u_ref_ratio=g.u_ref_over_u_max, label="golden")
    assert got == pytest.approx(tabulated, rel=0.06)


def test_table5_hold_below():
    assert S.pi_U["transistor"].hold_below == 0.3


def test_table5_fixture_size():
    assert len(RATIOS5) == 8


COLUMNS = [25, 30, 35, 40, 45, 50, 55, 60, 65, 70, 75, 80, 85, 90, 95, 100,
           110, 120, 125, 130, 140, 145, 150, 160, 175, 180, 200]

TABLE7 = {
    40:  [0.54, 0.67, 0.82, 1, 1.2, 1.5, 1.8, 2.2, 2.7, 3.3, 4.1, 5.1, 6.3, 7.7, 9.6, 12, 18, 28, 35, 44, 67, 83, 102, 153, 275, 332, 689],
    45:  [0.44, 0.54, 0.67, 0.82, 1, 1.2, 1.5, 1.8, 2.2, 2.7, 3.4, 4.1, 5.1, 6.3, 7.8, 9.7, 15, 23, 29, 36, 55, 68, 83, 125, 225, 272, 563],
    55:  [0.3, 0.37, 0.45, 0.55, 0.67, 0.82, 1, 1.2, 1.5, 1.8, 2.3, 2.8, 3.4, 4.2, 5.3, 6.5, 10, 16, 19, 24, 37, 45, 56, 84, 150, 182, 377],
    70:  [0.16, 0.2, 0.24, 0.3, 0.37, 0.45, 0.54, 0.67, 0.82, 1, 1.2, 1.5, 1.9, 2.3, 2.9, 3.6, 5.5, 8.5, 11, 13, 20, 25, 30, 46, 82, 99, 206],
    85:  [0.087, 0.11, 0.13, 0.16, 0.2, 0.24, 0.29, 0.36, 0.44, 0.54, 0.66, 0.81, 1, 1.2, 1.5, 1.9, 2.9, 4.5, 5.6, 7, 11, 13, 16, 24, 44, 53, 110],
    95:  [0.057, 0.07, 0.085, 0.10, 0.13, 0.16, 0.19, 0.23, 0.29, 0.35, 0.43, 0.53, 0.65, 0.81, 1, 1.2, 1.9, 3, 3.7, 4.6, 7, 8.6, 11, 16, 29, 35, 72],
    100: [0.046, 0.056, 0.069, 0.084, 0.1, 0.13, 0.15, 0.19, 0.23, 0.28, 0.35, 0.43, 0.53, 0.65, 0.81, 1, 1.5, 2.4, 3.0, 3.7, 5.6, 6.9, 8.5, 13, 23, 28, 58],
    110: [0.03, 0.036, 0.045, 0.055, 0.067, 0.081, 0.099, 0.12, 0.15, 0.18, 0.22, 0.28, 0.34, 0.42, 0.52, 0.65, 1, 1.5, 1.9, 2.4, 3.6, 4.5, 5.6, 8.3, 15, 18, 38],
    125: [0.015, 0.019, 0.023, 0.028, 0.035, 0.043, 0.052, 0.063, 0.078, 0.095, 0.12, 0.14, 0.18, 0.22, 0.27, 0.34, 0.52, 0.81, 1, 1.2, 1.9, 2.3, 2.9, 4.3, 7.8, 9.4, 20],
    145: [0.0066, 0.0081, 0.0099, 0.012, 0.015, 0.018, 0.022, 0.027, 0.033, 0.041, 0.05, 0.061, 0.076, 0.094, 0.12, 0.14, 0.22, 0.34, 0.43, 0.53, 0.81, 1, 1.2, 1.85, 3.3, 4.0, 8.3],
    # Q20a errata: theta_j,2 = 30 and 35 columns (indices 1, 2) are excluded
    # here -- the source swaps their printed values -- and asserted separately
    # below (test_q20a_errata_swapped_columns) against the OTHER printed cell.
    160: [0.0035, N, N, 0.0066, 0.0080, 0.0098, 0.012, 0.015, 0.018, 0.022, 0.027, 0.033, 0.041, 0.051, 0.063, 0.074, 0.12, 0.19, 0.24, 0.3, 0.44, 0.54, 0.67, 1, 1.87, 2.2, 4.6],
    180: [0.0016, 0.0020, 0.0025, 0.0030, 0.0037, 0.0045, 0.0055, 0.0067, 0.0082, 0.01, 0.012, 0.015, 0.019, 0.023, 0.029, 0.036, 0.055, 0.085, 0.11, 0.13, 0.2, 0.25, 0.31, 0.46, 0.83, 1, 2.1],
}

TABLE8 = {
    40:  [0.47, 0.61, 0.79, 1, 1.3, 1.6, 2, 2.4, 3, 3.7, 4.4, 5.4, 6.5, 7.7, 9.2, 11, 15, 20, 24, 27, 36, 41, 47, 61, 87, 98, 151],
    55:  [0.24, 0.31, 0.4, 0.51, 0.64, 0.80, 1, 1.2, 1.5, 1.9, 2.3, 2.7, 3.3, 3.9, 4.7, 5.5, 7.6, 10, 12, 14, 18, 21, 24, 31, 44, 50, 77],
    70:  [0.13, 0.17, 0.21, 0.27, 0.35, 0.43, 0.54, 0.67, 0.82, 1, 1.2, 1.5, 1.8, 2.1, 2.5, 3.0, 4.1, 5.6, 6.5, 7.5, 9.9, 11.3, 13, 17, 24, 27, 41],
    85:  [0.074, 0.095, 0.12, 0.16, 0.2, 0.25, 0.31, 0.38, 0.46, 0.57, 0.69, 0.83, 1, 1.2, 1.4, 1.7, 2.3, 3.2, 3.7, 4.3, 5.6, 6.4, 7.3, 9.5, 14, 15, 23],
    100: [0.044, 0.056, 0.072, 0.092, 0.12, 0.15, 0.18, 0.22, 0.28, 0.34, 0.41, 0.49, 0.59, 0.71, 0.84, 1, 1.4, 1.9, 2.2, 2.5, 3.3, 3.8, 4.4, 5.6, 8.0, 9.0, 14],
}


def _cells(table):
    return [(t1, t2, v) for t1, vals in table.items()
            for t2, v in zip(COLUMNS, vals) if v is not None]


@pytest.mark.parametrize("theta_1, theta_2, tabulated", _cells(TABLE7))
def test_table7_transistor_ref_microwave(theta_1, theta_2, tabulated):
    assert _pi_t("transistor_ref_microwave", theta_2, theta_1) == pytest.approx(tabulated, rel=0.06)


@pytest.mark.parametrize("theta_1, theta_2, tabulated", _cells(TABLE8))
def test_table8_diode_power(theta_1, theta_2, tabulated):
    assert _pi_t("diode_power", theta_2, theta_1) == pytest.approx(tabulated, rel=0.06)


def test_q20a_errata_swapped_columns():
    # spec Q20a: SN 29500-3 Table 7 prints theta_j,1=160's theta_j,2=30 and 35
    # cells swapped -- literally "0.0054 0.0044" where every other row is
    # monotonically increasing. The formula value at each theta_2 is asserted
    # against the OTHER column's printed value, confirming the swap rather
    # than silently tolerating a 50%+ discrepancy.
    assert _pi_t("transistor_ref_microwave", 30, 160) == pytest.approx(0.0044, rel=0.06)
    assert _pi_t("transistor_ref_microwave", 35, 160) == pytest.approx(0.0054, rel=0.06)


def test_golden_fixture_size():
    # 12 rows x 27 cols - 2 excluded (Q20a) for Table 7; 5 rows x 27 cols for Table 8.
    assert len(_cells(TABLE7)) == 12 * 27 - 2
    assert len(_cells(TABLE8)) == 5 * 27


def test_operating_norm_requires_drift_sensitive_on_pi_d_types():
    """Task 23 wires pi_D into the operating stage (D35, never defaulted): a
    type carrying a pi_D stress-model reference now REQUIRES drift_sensitive,
    and computes cleanly once it is supplied."""
    norm = SN29500OperatingNorm()
    with pytest.raises(MissingRequiredInput) as e:
        norm.compute(
            component_class="transistor", technology="bipolar_universal", subtype="standard",
            lambda_ref=3, theta_op=55, u_op_over_u_max=0.5,
        )
    assert e.value.field_name == "drift_sensitive"
    result = norm.compute(
        component_class="transistor", technology="bipolar_universal", subtype="standard",
        lambda_ref=3, theta_op=55, u_op_over_u_max=0.5, drift_sensitive=False,
    )
    assert result.lambda_op > 0
