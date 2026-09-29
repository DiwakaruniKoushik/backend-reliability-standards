# tests/test_backfill_policy.py
"""Feature 10, D12: which measured quantity fills which operatingPoint field,
by the component's IEC 61709 pivot class and the probe kind it matched."""
from app.services.backfill_policy import golden_fields

CAP = {"name": "C1", "request": {"component": {"component_class": "capacitor", "technology": "ceramic", "subtype": "standard"}}}
Q = {"name": "Q1", "request": {"component": {"component_class": "transistor", "technology": "bipolar_universal", "subtype": "standard"}}}
LED = {"name": "D2", "request": {"component": {"component_class": "opto_emitter", "technology": "led", "subtype": "standard"}}}
IC = {"name": "U1", "request": {"component": {"component_class": "logic", "technology": "cmos", "subtype": "standard"}}}


def test_capacitor_takes_the_peak_voltage_and_the_power():
    f, notes = golden_fields(CAP, {"kind": "two", "q": {"u.peak": 12.3, "u.avg": 12.0, "p.avg": 0.0}}, "run1")
    assert f["uOp"]["value"] == 12.3 and f["uOp"]["stat"] == "u.peak"
    assert f["uOp"]["source"] == "golden" and f["uOp"]["runId"] == "run1"
    assert f["pOp"]["value"] == 0.0 and notes == []


def test_transistor_takes_uce_peak():
    f, _ = golden_fields(Q, {"kind": "bjt", "q": {"uce.peak": 9.1, "p.avg": 0.05}}, "r")
    assert f["uOp"]["value"] == 9.1 and f["pOp"]["value"] == 0.05


def test_led_takes_the_average_current_not_a_voltage():
    f, _ = golden_fields(LED, {"kind": "two", "q": {"i.avg": 0.012, "u.peak": 2.0, "p.avg": 0.024}}, "r")
    assert f["iOp"]["value"] == 0.012 and "uOp" not in f


def test_ic_supply_from_guessed_pins_says_check():
    f, _ = golden_fields(IC, {"kind": "ic", "q": {"supply.avg": 5.0}, "pairBy": "extremes"}, "r")
    assert f["uOp"]["value"] == 5.0 and "check" in f["uOp"]["evidence"]


def test_a_capacitor_on_a_subcircuit_card_takes_nothing_and_says_why():
    f, notes = golden_fields(CAP, {"kind": "ic", "q": {"supply.avg": 5.0}}, "r")
    assert "uOp" not in f and notes and "C1" in notes[0]
