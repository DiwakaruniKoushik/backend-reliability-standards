# tests/test_bom_rules.py
"""Feature 8 (D1, D8, D9): the deterministic BOM extractors. Rows are copied
from the user's sample BOMs (slikworks_sample_bom.xlsx, sn29500_test_bom.csv,
example_bom_upload.xlsx), so each case is a real line."""
import pytest

from app.services.bom_enrichment import rules as r
from app.services.bom_enrichment.rules import RowText


def f(value=None, desc=None, **cols):
    return r.extract(RowText(value=value, description=desc, **cols))


# --- rated voltage -------------------------------------------------------------

@pytest.mark.parametrize("value, desc, volts, evidence", [
    ("10pF", "MLCC, 0603, X7R, 50V", 50, "Description: 50V"),
    ("100nF 50V", "Ceramic capacitor X7R", 50, "Value: 50V"),         # D9: Value column
    ("100nF", "Film capacitor MKT 63V", 63, "Description: 63V"),
    ("470uF", "Aluminium electrolytic non-solid 25V long life", 25, "Description: 25V"),
    ("1nF", "Y2 safety capacitor 1kV", 1000, "Description: 1kV"),
    ("10uF", "Tantalum 16VDC", 16, "Description: 16VDC"),
    ("3V3", None, 3.3, "Value: 3V3"),
])
def test_voltage_is_read_where_the_text_states_it(value, desc, volts, evidence):
    got = f(value, desc).rated_voltage
    assert got.value == pytest.approx(volts) and got.evidence == evidence


def test_the_voltage_column_wins_and_may_be_a_bare_number():
    assert f("100nF 50V", None, voltage_col="63").rated_voltage.value == 63
    assert f("100nF", None, voltage_col="100 VDC").rated_voltage.value == 100


@pytest.mark.parametrize("value, desc", [
    ("BZX84C3V3", "Zener diode, 350mW"),               # a part number, not "3V3"
    ("0R", "Chip Resistor, 0603, 1%, 1/10W"),
    ("10uH", "EMC suppression choke 2A"),
    ("LM358", "Analog / logic / power IC"),
])
def test_no_voltage_where_none_is_written(value, desc):
    assert f(value, desc).rated_voltage is None


def test_relay_coil_and_regulator_voltages_are_only_raw_facts():
    # The rule reports them; merge.py refuses them as ratings (D8).
    assert f("5V SPDT", "PCB signal relay").rated_voltage.value == 5
    assert f("LM7805", "5V LDO regulator").voltages == (5.0,)


# --- power ------------------------------------------------------------------------

@pytest.mark.parametrize("desc, watts", [
    ("Chip Resistor, 0603, 1%, 1/10W", 0.1),
    ("Carbon film resistor 0.25W", 0.25),
    ("Metal film resistor 0.6W", 0.6),
    ("Zener diode, 350mW", 0.35),                       # read; merge scopes it out
    ("Power resistor 1/4 W", 0.25),
])
def test_power_is_read(desc, watts):
    assert f(None, desc).rated_power.value == pytest.approx(watts)


def test_power_column_bare_number():
    assert f("10K", None, power_col="0.125").rated_power.value == 0.125


def test_frequencies_are_not_power():
    assert f("600R@100MHz", "Ferrite Bead, 0603").rated_power is None


# --- temperature ------------------------------------------------------------------

@pytest.mark.parametrize("desc, deg", [
    ("Aluminium electrolytic 105°C 25V", 105),
    ("Chip resistor 10k 0603 -55~155°C", 155),
    ("Crystal -40 to +85 °C", 85),
    ("Capacitor 125 degC", 125),
])
def test_the_upper_temperature_is_the_rating(desc, deg):
    assert f(None, desc).rated_temperature.value == deg


def test_a_minimum_alone_is_not_a_rating():
    assert f(None, "storage down to -55°C").rated_temperature is None


def test_temperature_column_range_or_number():
    assert f(None, None, temperature_col="-55~125").rated_temperature.value == 125
    assert f(None, None, temperature_col="150").rated_temperature.value == 150


# --- dielectric, long life, element count ------------------------------------------

@pytest.mark.parametrize("text, cls", [
    ("MLCC, 0603, X7R, 50V", "class2_3"), ("Ceramic X5R", "class2_3"), ("Y5V disc", "class2_3"),
    ("MLCC C0G 1nF", "class1"), ("NP0 ceramic", "class1"), ("COG 100pF", "class1"),
])
def test_dielectric_gives_the_ceramic_class(text, cls):
    assert f(None, text).ceramic_class.value == cls


def test_dielectric_column_first():
    assert f(None, "MLCC X7R", dielectric_col="C0G").ceramic_class.value == "class1"


def test_long_life():
    assert f(None, "Aluminium electrolytic non-solid 25V long life").long_life.evidence \
        == "Description: long life"
    assert f(None, "Long-life electrolytic").long_life.value == "LL"
    assert f(None, "470uF LL series").long_life.value == "LL"
    assert f(None, "Pull-up array (range designator)").long_life is None   # "Pull" is no LL


@pytest.mark.parametrize("desc, n", [
    ("Thick-film resistor network 8 elements", 8),
    ("Resistor array of 4, 10k", 4),
    ("4x 10k isolated network", 4),
])
def test_element_count(desc, n):
    assert f(None, desc).element_count.value == n


def test_a_pin_grid_is_not_an_element_count():
    assert f("1x4 2.54mm", "Board connector / header").element_count is None
    assert f("74HC00", "CMOS B quad NAND gate logic").element_count is None


# --- package, resistance, current, contact, lambda_ref -------------------------------

@pytest.mark.parametrize("value, desc, pkg", [
    ("10pF", "MLCC, 0603, X7R, 50V", "0603"),
    ("BC847B", "NPN/PNP BJT, SOT-23", "SOT-23"),
    ("BC847", "NPN bipolar small signal SOT23", "SOT23"),
    ("BT151", "Thyristor 12A TO220", "TO220"),
    ("500mA", "Fast-blow fuse, 1206", "1206"),
])
def test_package(value, desc, pkg):
    assert f(value, desc).package.value == pkg


def test_package_column_is_taken_as_written():
    assert f("10K", None, package_col=" 0805 ").package.value == "0805"


@pytest.mark.parametrize("value, ohms", [
    ("220K", 220e3), ("4K7", 4.7e3), ("1MEG", 1e6), ("100", 100.0), ("0R5", 0.5),
    ("10k Ohm", 10e3), ("1.5k", 1.5e3), ("0R", 0.0),
])
def test_resistance(value, ohms):
    assert r.resistance_ohms(value) == pytest.approx(ohms)


@pytest.mark.parametrize("value", ["1M", "600R@100MHz", "10k NTC", "Red", None])
def test_not_a_resistance(value):
    assert r.resistance_ohms(value) is None


def test_current():
    assert f("10uH", "EMC suppression choke 2A").rated_current.value == 2
    assert f("500mA", "Fast-blow fuse, 1206").rated_current.value == 0.5
    assert f("Red", "SMD LED, 0603, 20 mA").rated_current.value == pytest.approx(0.02)


def test_contact_rating_needs_current_and_voltage_together():
    assert f(None, "Power relay, contacts 5A 250VAC").contact.value == (250.0, 5.0)
    assert f(None, "Signal relay 30VDC/2A").contact.value == (30.0, 2.0)
    assert f("5V SPDT", "PCB signal relay").contact is None             # coil voltage only
    assert f("12V DPDT", "Relay, coil 12V").contact is None


def test_lambda_ref_column():
    assert f(None, None, lambda_ref_col="12.5").lambda_ref.value == 12.5
    assert f(None, None, lambda_ref_col="3,2 FIT").lambda_ref.value == 3.2
    assert f(None, None, lambda_ref_col="n/a").lambda_ref is None


# --- SN codes ----------------------------------------------------------------------

def test_codes_match_on_whole_tokens():
    toks = f("100nF", "Film capacitor MKT 63V").code_tokens
    assert r.match_codes(toks, ["MKT"]) == "Description: MKT"
    assert r.match_codes(toks, ["MKP"]) is None
    assert r.match_codes(f(None, "MLCC COG").code_tokens, ["C0G"]) == "Description: COG"


def test_two_letter_codes_are_case_sensitive():
    assert r.match_codes(f(None, "MP capacitor").code_tokens, ["MP"]) == "Description: MP"
    assert r.match_codes(f(None, "amp mp").code_tokens, ["MP"]) is None
