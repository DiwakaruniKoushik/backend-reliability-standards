"""SN 29500-2:2010-09 integrated circuits: golden transcription of Appendix E
(Tables E.2-E.6) plus the pi_U / pi_T golden fixtures of Appendix E.8.

One SN triple per selectable (type x complexity column) cell (D33); "-" cells
do not exist. Table 3's CMOS rows are split per D34 into CMOS B types (pi_U,
U_ref = 5 V) and HCMOS/ACMOS types (pi_T only), and the "analog switches, bus
interface" row further into analog switches (pi_D, footnote 2) and bus
interfaces, so the 149 printed cells become 157 triples.

The pi_T Tables 10/11 fixture (tests/fixtures/sn29500_part2_pi_t.json, 308
cells) was generated ONCE from the standard's PDF with the SYSTEM python
(pdfplumber is not in the venv); the PDF itself is never committed:

    import json, pdfplumber
    COLUMNS = [25, 30, 35, 40, 45, 50, 55, 60, 65, 70, 75, 80, 85, 90, 95, 100,
               110, 120, 130, 140, 150, 175]
    page = pdfplumber.open("SN-29500-2.DE_EN.pdf").pages[12]     # page 13
    t10, t11 = page.extract_tables()[:2]     # Table 10 (general), 11 (special)
    def rows(table):                         # first cell = theta_vj,1
        return {r[0].strip(): [float(c.replace(",", ".")) for c in r[1:]]
                for r in table if r[0] and r[0].strip().isdigit()}
    json.dump({"columns_theta_vj2": COLUMNS, "table10_general": rows(t10),
               "table11_special": rows(t11)}, open(OUT, "w"))

Tolerance: 6 % relative (the tables print 2-3 significant figures).
"""

import json
import math
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.engine.data import sn29500 as sn
from app.engine.forms import arrhenius_2ea_steps, voltage_ratio
from app.engine.standard_data import VoltageAbsoluteGroup
from app.engine.taxonomy import _TAXONOMY
from app.main import app

S = sn.STRESS
N = None          # "-": no rate, not selectable
_ = None

# --- complexity columns (the subtype slugs) ------------------------------------
MEM_COLS = ["c1_512_16k", "c2_32k_64k", "c3_128k_256k", "c4_512k_1m", "c5_2m_4m",
            "c6_8m_16m", "c7_32m_64m", "c8_128m_256m", "c9_512m_1g", "c10_2g_4g"]
GATE_COLS = ["g1_le_1k", "g2_1k_10k", "g3_10k_100k", "g4_100k_1m", "g5_1m_10m", "g6_10m_100m"]
LOGIC_COLS = ["ssi_msi", "lsi"]
ANALOG_COLS = ["t1_le_30", "t2_30_300", "t3_300_3k", "t4_gt_3k"]

# --- Appendix E tables: technology -> (lambda_ref per column, theta_vj,1) ------
# A string "(x)" is a bracketed value (little operating experience). theta_vj,1
# is one number for the whole row, or a list per column where it varies.

TABLE_E2 = {  # memory (Table 1)
    "bipolar_ram_static": ([50, 60, _, _, _, _, _, _, _, _], 75),
    "bipolar_prom":       ([60, 80, _, _, _, _, _, _, _, _], 75),
    "mos_dram":           ([50, 30, 20, 10, 10, 15, 20, 25, 70, "(100)"], [55] * 8 + [70] * 2),
    "mos_sram_slow":      ([15, 10, 10, 10, 10, 30, 50, _, _, _], 55),
    "mos_sram_fast":      ([30, 25, 15, 25, 40, 55, 90, _, _, _], 70),
    "mos_rom_mask":       ([50, 30, 15, 15, 15, 15, 25, _, _, _], 55),
    "mos_eprom_otprom":   ([30, 30, 20, 20, 20, 20, 40, _, _, _], 55),
    "mos_flash":          ([_, _, 30, 30, 40, 50, 70, "(100)", "(200)", _],
                           [N, N, 55, 55, 55, 55, 55, 55, 70, N]),
    "mos_eeprom_earom":   ([30, 30, 30, 50, _, _, _, _, _, _], 55),
}
TABLE_E3 = {  # microprocessor (Table 2)
    "bipolar": ([50, _, _, _, _, _], 70),
    "nmos":    ([50, 60, 100, _, _, _], [70, 70, 90, N, N, N]),
    "cmos":    ([25, 30, 50, 80, 120, "(150)"], [50, 60, 80, 90, 90, 90]),
    "bicmos":  ([_, _, _, 50, _, _], 75),
}
TABLE_E4 = {  # logic (Table 3)
    "bipolar_ttl_logic":             ([2, 4], [45, 55]),
    "bipolar_ttl_bus_interface":     ([5, _], 55),
    "bipolar_ttl_s":                 ([10, _], 80),
    "bipolar_ecl_10k":               ([10, _], 65),
    "bipolar_ecl_100k":              ([15, _], 75),
    "bipolar_ecl_lve":               ([15, _], 60),
    "bipolar_bus_rs422":             ([15, _], 70),
    "bipolar_bus_rs232":             ([25, _], 85),
    "cmos_b_logic":                  ([3, 5], 45),
    "hcmos_acmos_logic":             ([3, 5], 45),
    "cmos_b_analog_switch":          ([5, 8], 45),
    "hcmos_acmos_analog_switch":     ([5, 8], 45),
    "cmos_b_bus_interface":          ([5, 8], 45),
    "hcmos_acmos_bus_interface":     ([5, 8], 45),
    "cmos_bus_interface_gtl":        ([8, 12], 50),
    "cmos_bus_rs422":                ([10, _], 50),
    "cmos_bus_rs232":                ([15, _], 55),
    "bicmos_logic":                  ([3, 5], 45),
    "bicmos_bus_interface_abt_bct":  ([6, 8], 50),
    "bicmos_bus_interface_lvt_alvt": ([6, 10], 50),
    "bicmos_bus_interface_gtl":      ([8, 12], 50),
    "bicmos_bus_interface_btl_etl":  ([50, 80], 95),
    "bicmos_bus_rs422":              ([8, _], 55),
}
TABLE_E5 = {  # analog (Table 4)
    "opamp_bipolar_bifet":        ([3, 6, 12, _], 55),
    "opamp_cmos":                 ([2, 4, 8, _], 45),
    "reference":                  ([3, 6, _, _], 45),
    "switched_regulator":         ([_, 10, 20, _], 55),
    "power_le_1w":                ([10, 20, 40, _], 70),
    "power_gt_1w":                ([25, 50, 100, _], 90),
    "hf_modulator_bipolar":       ([_, "(25)", _, _], 65),
    "hf_modulator_cmos_bicmos":   ([_, 15, 20, 25], 45),
    "hf_transceiver_bipolar":     ([_, 20, 25, _], 70),
    "hf_transceiver_cmos_bicmos": ([_, _, _, 25], 45),
    "hf_power_gaas":              (["(100)", "(110)", _, _], 80),
}
TABLE_E6_ASIC = {  # asic (Table 5, upper block)
    "bipolar_ttl":    ([20, 30, _, _, _, _], 55),
    "bipolar_ecl":    ([40, 60, _, _, _, _], 70),
    "bipolar_hv":     ([_, 40, _, _, _, _], 80),
    "nmos":           ([25, 30, _, _, _, _], 55),
    "cmos_bicmos":    ([20, 25, 60, 70, 80, 120], [55, 55, 70, 70, 70, 80]),
    "cmos_bicmos_hv": ([_, 30, _, _, _, _], 75),
}
TABLE_E6_PLD = {  # pld (Table 5, lower block)
    "pld_nonerasable_bipolar_ttl":     ([50, _, _, _, _, _], 80),
    "pld_nonerasable_bipolar_ecl":     ([70, _, _, _, _, _], 85),
    "pld_nonerasable_cmos_antifuse":   ([_, 80, 90, 120, _, _], 80),
    "pld_erasable_ram_basis":          ([_, 60, 80, 100, "(150)", "(200)"], 80),
    "pld_erasable_eprom_basis":        ([40, 50, 80, _, _, _], [70, 80, 80, N, N, N]),
    "pld_erasable_eeprom_flash_basis": ([40, 60, 90, 120, "(160)", _], [70, 80, 80, 80, 80, N]),
}

TABLES = [
    ("memory", MEM_COLS, TABLE_E2),
    ("microprocessor", GATE_COLS, TABLE_E3),
    ("logic", LOGIC_COLS, TABLE_E4),
    ("analog", ANALOG_COLS, TABLE_E5),
    ("asic", GATE_COLS, TABLE_E6_ASIC),
    ("pld", GATE_COLS, TABLE_E6_PLD),
]

# D34: these technologies repeat a PRINTED row's cells (same lambda_ref/theta),
# so they add triples but not source cells.
D34_DUPLICATES = {
    "hcmos_acmos_logic": "cmos_b_logic",
    "hcmos_acmos_analog_switch": "cmos_b_analog_switch",
    "cmos_b_bus_interface": "cmos_b_analog_switch",
    "hcmos_acmos_bus_interface": "cmos_b_analog_switch",
}


def _expected():
    out = {}
    for cls, cols, table in TABLES:
        for tech, (values, theta) in table.items():
            assert len(values) == len(cols), tech
            thetas = theta if isinstance(theta, list) else [theta] * len(cols)
            for col, v, th in zip(cols, values, thetas):
                if v is None:
                    assert th is None or not isinstance(theta, list), (tech, col)
                    continue
                bracketed = isinstance(v, str)
                lam = int(v.strip("()")) if bracketed else v
                assert th is not None, (tech, col)
                out[(cls, tech, col)] = (lam, th, bracketed)
    return out


# key -> (lambda_ref FIT, theta_vj,1 degC, bracketed)
EXPECTED = _expected()
PART2 = {k for k in sn.all_keys() if sn.base_row(k).edition == sn.EDITIONS["2"]}


def test_printed_cell_count_is_149():
    printed = [k for k in EXPECTED if k[1] not in D34_DUPLICATES]
    per_table = {}
    for cls, _cols, table in TABLES:
        per_table[cls] = sum(1 for k in printed if k[0] == cls)
    assert per_table == {"memory": 53, "microprocessor": 11, "logic": 28,
                         "analog": 25, "asic": 14, "pld": 18}
    assert len(printed) == 149


def test_d34_split_triples_repeat_their_printed_cells():
    for tech, source in D34_DUPLICATES.items():
        for col in LOGIC_COLS:
            assert EXPECTED[("logic", tech, col)] == EXPECTED[("logic", source, col)]
    assert len(EXPECTED) == 149 + 4 * 2


def test_part2_keys_are_exactly_the_expected_cells():
    assert PART2 == set(EXPECTED)


@pytest.mark.parametrize("key", sorted(EXPECTED))
def test_base_rate_row(key):
    lam, theta1, bracketed = EXPECTED[key]
    row = sn.base_row(key)
    assert row is not None, f"{key}: no SN 29500-2 base rate"
    assert (row.lambda_ref, row.theta_1, row.bracketed) == (lam, theta1, bracketed)
    assert row.theta_basis == "virtual_junction_temperature"
    assert row.edition == sn.EDITIONS["2"] == "SN 29500-2:2010-09"
    assert row.label and not row.per_element and row.band is None


def test_bracketed_cells():
    assert {k for k, v in EXPECTED.items() if v[2]} == {
        ("memory", "mos_dram", "c10_2g_4g"),
        ("memory", "mos_flash", "c8_128m_256m"),
        ("memory", "mos_flash", "c9_512m_1g"),
        ("microprocessor", "cmos", "g6_10m_100m"),
        ("analog", "hf_modulator_bipolar", "t2_30_300"),
        ("analog", "hf_power_gaas", "t1_le_30"),
        ("analog", "hf_power_gaas", "t2_30_300"),
        ("pld", "pld_erasable_ram_basis", "g5_1m_10m"),
        ("pld", "pld_erasable_ram_basis", "g6_10m_100m"),
        ("pld", "pld_erasable_eeprom_flash_basis", "g5_1m_10m"),
    }


def test_labels_state_row_and_complexity():
    assert sn.base_row(("memory", "mos_dram", "c5_2m_4m")).label == "MOS/CMOS/BiCMOS DRAM, 2M–4M bit"
    lbl = sn.base_row(("microprocessor", "cmos", "g3_10k_100k")).label
    assert "CMOS" in lbl and "10k–100k gates" in lbl and "50k–500k transistors" in lbl
    assert "SSI/MSI" in sn.base_row(("logic", "cmos_b_logic", "ssi_msi")).label
    assert "CMOS B" in sn.base_row(("logic", "cmos_b_logic", "lsi")).label
    assert "CMOS B" not in sn.base_row(("logic", "hcmos_acmos_logic", "lsi")).label
    assert "30–300 transistors" in sn.base_row(("analog", "opamp_bipolar_bifet", "t2_30_300")).label
    labels = [sn.base_row(k).label for k in EXPECTED]
    assert len(set(labels)) == len(labels), "every cell needs a distinct label"


def test_op_amp_u_ref():
    for key in EXPECTED:
        want = 0.7 if key[1] in ("opamp_bipolar_bifet", "opamp_cmos") else None
        assert sn.base_row(key).u_ref_over_u_max == want, key


# --- type assignment (D29, D31, D34) --------------------------------------------

SPECIAL = {("memory", "mos_eprom_otprom"), ("memory", "mos_flash"), ("memory", "mos_eeprom_earom"),
           ("pld", "pld_erasable_eprom_basis"), ("pld", "pld_erasable_eeprom_flash_basis")}
ANALOG_PI_U = {("analog", "opamp_bipolar_bifet"), ("analog", "opamp_cmos")}
CMOS_B = {("logic", t) for t in ("cmos_b_logic", "cmos_b_analog_switch", "cmos_b_bus_interface")}
DRIFT = ({("analog", t) for t in TABLE_E5}
         | {("asic", "bipolar_hv"), ("asic", "cmos_bicmos"), ("asic", "cmos_bicmos_hv")}
         | {("logic", "cmos_b_analog_switch"), ("logic", "hcmos_acmos_analog_switch")})


@pytest.mark.parametrize("key", sorted(EXPECTED))
def test_type_assignment(key):
    m = sn.type_model(key)
    assert m is not None, f"{key}: no SN 29500-2 stress model"
    ct = key[:2]
    assert m.r == 0.08
    assert m.pi_Q is None
    assert m.pi_T == ("ic_special" if ct in SPECIAL else "ic_general")
    if ct in ANALOG_PI_U:
        assert m.pi_U == "analog"
    elif ct in CMOS_B:
        assert m.pi_U == "cmos_b"
    else:
        assert m.pi_U is None
    assert m.pi_D == ("drift" if ct in DRIFT else None)


def test_stress_groups():
    cb = S.pi_U["cmos_b"]
    assert isinstance(cb, VoltageAbsoluteGroup)
    assert (cb.c1, cb.c2, cb.u_ref, cb.hold_below) == (0.1, 1, 5, 3)
    an = S.pi_U["analog"]
    assert (an.c2, an.c3, an.u_ref_over_u_max, an.hold_below) == (4.4, 1.4, 0.7, 0.3)
    g, s = S.pi_T["ic_general"], S.pi_T["ic_special"]
    assert (g.A, g.ea1, g.ea2) == (0.9, 0.3, 0.7)
    assert (s.A, s.ea1, s.ea2) == (0.3, 0.3, 0.6)
    for grp in (g, s):
        assert (grp.min_tabulated_theta, grp.max_tabulated_theta, grp.hold_below) == (25, 175, 25)


# --- notes ------------------------------------------------------------------------

STATIC_MEMORIES = {"bipolar_ram_static", "mos_sram_slow", "mos_sram_fast"}


@pytest.mark.parametrize("key", sorted(k for k in EXPECTED if k[0] == "memory"))
def test_memory_notes(key):
    notes = " ".join(sn.base_row(key).notes).lower()
    assert "512 bit" in notes and "msi" in notes
    assert ("1000 fit/mbit" in notes and "not included" in notes) == (key[1] in STATIC_MEMORIES)


def test_hv_asic_full_load_note():
    for key in EXPECTED:
        notes = " ".join(sn.base_row(key).notes).lower()
        is_hv = key[:2] in {("asic", "bipolar_hv"), ("asic", "cmos_bicmos_hv")}
        assert ("full load for 10 %" in notes) == is_hv, key


def test_pld_logic_gate_note():
    for key in EXPECTED:
        notes = " ".join(sn.base_row(key).notes).lower()
        assert ("only the gates of the logic function" in notes) == (key[0] == "pld"), key


# --- pivot mapping onto IEC 61709 ic leaves ---------------------------------------

AMBIGUOUS = {
    ("logic", "bipolar_bus_rs422", "ssi_msi"),
    ("logic", "bipolar_bus_rs232", "ssi_msi"),
    ("pld", "pld_erasable_eprom_basis", "g2_1k_10k"),
    ("pld", "pld_erasable_eprom_basis", "g3_10k_100k"),
    *(("pld", "pld_erasable_eeprom_flash_basis", c) for c in GATE_COLS[:5]),
}

PIVOT = {  # complexity-split 61709 leaves: the leaf whose range contains the column
    ("microprocessor", "nmos", "g1_le_1k"): ("microprocessor", "nmos", "transistors_le_50000"),
    ("microprocessor", "nmos", "g2_1k_10k"): ("microprocessor", "nmos", "transistors_le_50000"),
    ("microprocessor", "nmos", "g3_10k_100k"): ("microprocessor", "nmos", "transistors_gt_50000"),
    ("microprocessor", "cmos", "g1_le_1k"): ("microprocessor", "cmos", "transistors_le_5000"),
    ("microprocessor", "cmos", "g2_1k_10k"): ("microprocessor", "cmos", "transistors_5000_to_50000"),
    ("microprocessor", "cmos", "g3_10k_100k"): ("microprocessor", "cmos", "transistors_50000_to_500000"),
    ("microprocessor", "cmos", "g4_100k_1m"): ("microprocessor", "cmos", "transistors_gt_500000"),
    ("microprocessor", "cmos", "g6_10m_100m"): ("microprocessor", "cmos", "transistors_gt_500000"),
    ("asic", "cmos_bicmos", "g2_1k_10k"): ("asic", "cmos_bicmos", "digital_analog_mixed_le_50m"),
    ("asic", "cmos_bicmos", "g3_10k_100k"): ("asic", "cmos_bicmos", "digital_analog_mixed_50m_to_50e6"),
    ("asic", "cmos_bicmos", "g5_1m_10m"): ("asic", "cmos_bicmos", "digital_analog_mixed_50m_to_50e6"),
    ("asic", "cmos_bicmos", "g6_10m_100m"): ("asic", "cmos_bicmos", "digital_analog_mixed_gt_50e6"),
    ("pld", "pld_erasable_eprom_basis", "g1_le_1k"): ("asic_pld_erasable", "nmos_cmos", "eprom_basis_le_5000"),
    ("pld", "pld_erasable_eprom_basis", "g2_1k_10k"): ("asic_pld_erasable", "nmos_cmos", "eeprom_basis_gt_5000"),
    ("pld", "pld_erasable_eeprom_flash_basis", "g1_le_1k"): ("asic_pld_erasable", "nmos_cmos", "eprom_basis_le_5000"),
    ("pld", "pld_erasable_eeprom_flash_basis", "g3_10k_100k"): ("asic_pld_erasable", "nmos_cmos", "eeprom_basis_gt_5000"),
    ("memory", "mos_sram_fast", "c4_512k_1m"): ("memory", "mos_cmos_bicmos", "ram_fifo_static_fast_lt_30ns"),
    ("logic", "cmos_b_logic", "lsi"): ("logic", "cmos", "logic_analog_switch_bus"),
    ("logic", "hcmos_acmos_bus_interface", "ssi_msi"): ("logic", "cmos", "logic_analog_switch_bus"),
    ("logic", "bipolar_bus_rs232", "ssi_msi"): ("logic", "bipolar", "bus_interface"),
    ("analog", "hf_power_gaas", "t1_le_30"): ("analog_hf", "gaas", "power_amp_receiver"),
    ("analog", "opamp_cmos", "t3_300_3k"): ("analog", "cmos", "opamp_comparator_voltage_monitor"),
    ("pld", "pld_nonerasable_cmos_antifuse", "g4_100k_1m"): ("asic_pld_nonerasable", "cmos", "antifuses"),
}


@pytest.mark.parametrize("key", sorted(EXPECTED))
def test_pivot_resolves_to_an_ic_leaf(key):
    m = sn.pivot(key)
    assert m is not None, f"{key}: no SN 29500-2 pivot mapping"
    for target in (m.maps_to, *m.alternatives):
        row = _TAXONOMY.get(target)
        assert row is not None and not row.get("deprecated") and row["family"] == "ic", target


@pytest.mark.parametrize("key", sorted(PIVOT))
def test_pivot_targets(key):
    assert sn.pivot(key).maps_to == PIVOT[key]


def test_ambiguous_part2_rows():
    assert {k for k in EXPECTED if sn.pivot(k).ambiguous} == AMBIGUOUS
    for k in AMBIGUOUS:
        assert sn.pivot(k).alternatives


def test_one_pivot_per_row_except_complexity_split_leaves():
    """Rows whose 61709 counterpart is not split by complexity map every
    column to the same leaf."""
    split = {("microprocessor", "nmos"), ("microprocessor", "cmos"), ("asic", "cmos_bicmos"),
             ("pld", "pld_erasable_eprom_basis"), ("pld", "pld_erasable_eeprom_flash_basis")}
    by_row = {}
    for k in EXPECTED:
        by_row.setdefault(k[:2], set()).add(sn.pivot(k).maps_to)
    for row, targets in by_row.items():
        assert (len(targets) > 1) == (row in split), (row, targets)


# --- E.8 golden fixtures -----------------------------------------------------------

def _pi_u_cmos_b(u):
    g = S.pi_U["cmos_b"]
    return math.exp(g.c1 * (max(u, g.hold_below) ** g.c2 - g.u_ref ** g.c2))


# Table 7: pi_U for CMOS B vs U (V); "<= 3" is the floor (hold_below).
TABLE7 = {3: 0.8, 4: 0.9, 5: 1, 6: 1.1, 7: 1.2, 8: 1.3, 9: 1.5, 10: 1.6,
          12: 2, 13: 2.2, 14: 2.5, 15: 2.7}


@pytest.mark.parametrize("u, tabulated", sorted(TABLE7.items()))
def test_table7_pi_u_cmos_b(u, tabulated):
    assert _pi_u_cmos_b(u) == pytest.approx(tabulated, rel=0.06)


def test_table7_floor_holds_below_3v():
    assert _pi_u_cmos_b(2) == _pi_u_cmos_b(3)


def test_q20b_erratum_11v():
    # spec Q20b: SN 29500-2 Table 7 prints pi_U(11 V) = 1.7, but exp(0.1 * 6)
    # = 1.822 while every neighbour fits the formula. Known source erratum:
    # the formula value is asserted against 1.8 (6 %), not the printed 1.7.
    got = _pi_u_cmos_b(11)
    assert got == pytest.approx(1.8221188, rel=1e-6)
    assert got == pytest.approx(1.8, rel=0.06)
    assert got != pytest.approx(1.7, rel=0.06)


def test_table7_fixture_size():
    assert len(TABLE7) + 1 == 13      # + the Q20b cell


# Table 8: pi_U for analog ICs vs U/U_max; "<= 0.3" is the floor.
RATIOS8 = [0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0]
TABLE8 = [0.75, 0.77, 0.8, 0.87, 1, 1.3, 1.8, 3]


@pytest.mark.parametrize("ratio, tabulated", list(zip(RATIOS8, TABLE8)))
def test_table8_pi_u_analog(ratio, tabulated):
    g = S.pi_U["analog"]
    got = voltage_ratio(ratio, c2=g.c2, c3=g.c3, u_ref_ratio=g.u_ref_over_u_max, label="golden")
    assert got == pytest.approx(tabulated, rel=0.06)


def test_table8_fixture_size():
    assert len(RATIOS8) == len(TABLE8) == 8


FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "sn29500_part2_pi_t.json")
                     .read_text(encoding="utf-8"))
COLUMNS = FIXTURE["columns_theta_vj2"]


def _pi_t(group, theta_2, theta_1):
    g = S.pi_T[group]
    return arrhenius_2ea_steps(theta_2, theta_1, A=g.A, ea1=g.ea1, ea2=g.ea2, inv_k=S.inv_k,
                               theta_u_ref=S.theta_u_ref, kelvin_offset=S.kelvin_offset)["pi_T"]


def _cells(table):
    return [(int(t1), t2, v) for t1, vals in table.items() for t2, v in zip(COLUMNS, vals)]


@pytest.mark.parametrize("theta_1, theta_2, tabulated", _cells(FIXTURE["table10_general"]))
def test_table10_pi_t_general(theta_1, theta_2, tabulated):
    assert _pi_t("ic_general", theta_2, theta_1) == pytest.approx(tabulated, rel=0.06)


@pytest.mark.parametrize("theta_1, theta_2, tabulated", _cells(FIXTURE["table11_special"]))
def test_table11_pi_t_special(theta_1, theta_2, tabulated):
    assert _pi_t("ic_special", theta_2, theta_1) == pytest.approx(tabulated, rel=0.06)


def test_pi_t_fixture_shape():
    assert COLUMNS == [25, 30, 35, 40, 45, 50, 55, 60, 65, 70, 75, 80, 85, 90, 95, 100,
                       110, 120, 130, 140, 150, 175]
    assert list(FIXTURE["table10_general"]) == [str(t) for t in range(40, 101, 5)]
    assert list(FIXTURE["table11_special"]) == ["55"]
    assert len(_cells(FIXTURE["table10_general"])) + len(_cells(FIXTURE["table11_special"])) == 308


# --- the operating taxonomy endpoint must still serve Part 2 types ------------------

def test_operating_taxonomy_serves_part2_types():
    r = TestClient(app).get("/api/v1/failure-rate/operating-taxonomy/SN29500")
    assert r.status_code == 200, r.text
    leaves = {(c["component_class"], t["technology"], s["subtype"]): s
              for c in r.json()["classes"] for t in c["technologies"] for s in t["subtypes"]}
    assert PART2 <= set(leaves)
    cb = leaves[("logic", "cmos_b_logic", "ssi_msi")]
    assert [i["key"] for i in cb["inputs"]] == ["theta_op", "u_op"]
    assert cb["inputs"][0]["label"] == "Virtual junction temperature θ_vj,2 (°C)"
    assert cb["inputs"][1]["label"] == "Operating supply voltage U (V)"
    op = leaves[("analog", "opamp_bipolar_bifet", "t1_le_30")]
    assert [i["key"] for i in op["inputs"]] == ["theta_op", "u_op_over_u_max", "drift_sensitive"]
    assert op["u_ref_over_u_max"] == 0.7 and op["duty_cycle_r"] == 0.08
    hc = leaves[("logic", "hcmos_acmos_logic", "ssi_msi")]
    assert [i["key"] for i in hc["inputs"]] == ["theta_op"]
