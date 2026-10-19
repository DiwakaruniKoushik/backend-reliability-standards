"""Review Focus #1: every pre-existing path (Custom / IEC62380 base, IEC61709 /
Custom operating, IEC61709 modes, manual source) must produce a byte-identical
breakdown after the providers refactor. The snapshot was generated on the
pre-refactor code with:  $env:SNAPSHOT_WRITE="1"; python -m pytest tests/test_legacy_paths_unchanged.py
"""

import json
import os
from pathlib import Path

from fastapi.testclient import TestClient

from app.engine.stages.base import iec62380
from app.engine.taxonomy import _TAXONOMY
from app.main import app

client = TestClient(app)
SNAPSHOT = Path(__file__).parent / "fixtures" / "legacy_breakdowns.json"


#: The cases snapshotted before Q27 added `warnings`; their snapshot has none.
_PRE_Q27_CASES = frozenset({
    "custom_61709_resistor", "custom_61709_ceramic_modes", "iec62380_61709",
    "custom_operating", "manual_source",
})


def _first_62380_capacitor():
    for key in iec62380.all_keys():
        row = iec62380.lookup(*key)
        if "lambda_base" in row and _TAXONOMY[row["maps_to"]]["family"] == "capacitor":
            return key, row["maps_to"]
    raise AssertionError("no tabulated 62380 capacitor")


def _cases():
    base62380, mapped = _first_62380_capacitor()
    triple = lambda t: dict(zip(("component_class", "technology", "subtype"), t))  # noqa: E731
    return {
        "custom_61709_resistor": {
            "base_norm": "Custom", "operating_norm": "IEC61709", "modes_norm": "Custom",
            "lambda_ref": 1.0, "component": triple(("resistor", "metal_film", "standard")),
            "theta_op": {"method": "direct", "theta_op": 80}},
        "custom_61709_ceramic_modes": {
            "base_norm": "Custom", "operating_norm": "IEC61709", "modes_norm": "IEC61709",
            "environment": "E2", "lambda_ref": 2.0,
            "component": triple(("capacitor", "ceramic", "standard")),
            "theta_op": {"method": "direct", "theta_op": 60},
            "voltage": {"u_op_over_u_rat": 0.5}, "failure_mode": {"ceramic_class": "class1"}},
        "iec62380_61709": {
            "base_norm": "IEC62380", "operating_norm": "IEC61709", "modes_norm": "Custom",
            "base_component": triple(base62380), "component": triple(mapped),
            "theta_op": {"method": "direct", "theta_op": 60}, "voltage": {"u_op_over_u_rat": 0.5}},
        "custom_operating": {
            "base_norm": "Custom", "operating_norm": "Custom", "modes_norm": "Custom",
            "lambda_ref": 1.0, "custom_operating": {"lambda_op": 3.0}},
        "manual_source": {
            "base_norm": "Custom", "operating_norm": "IEC61709", "modes_norm": "Custom",
            "lambda_ref": 1.5, "manual_source": {"k": 2.0}, "source_kind": "voltage"},
        # Feature batch 13-17 (F16) taught the IC paths to skip user-fixed
        # factors. These cases send no override, so they must compute exactly as
        # before. Snapshotted on the code before that change (commit ff393c3).
        "custom_61709_ic_cmos_modes": {
            "base_norm": "Custom", "operating_norm": "IEC61709", "modes_norm": "IEC61709",
            "environment": "E2", "lambda_ref": 10.0,
            "component": triple(("logic", "cmos", "logic_analog_switch_bus")),
            "theta_op": {"method": "direct", "theta_op": 85}, "voltage": {"u_op": 3.3}},
        "custom_61709_ic_analog_custom_ref": {
            "base_norm": "Custom", "operating_norm": "IEC61709", "modes_norm": "Custom",
            "lambda_ref": 4.0,
            "component": triple(("analog", "cmos", "opamp_comparator_voltage_monitor")),
            "theta_op": {"method": "computed", "theta_amb": 50, "p_op": 0.2, "r_th_amb": 100},
            "theta_ref": {"method": "custom", "ref_ambient": 40, "p_ref": 0.1, "r_th_amb": 100},
            "voltage": {"u_op_over_u_rat": 0.6}},
        "iec62380_ic_61709": {
            "base_norm": "IEC62380", "operating_norm": "IEC61709", "modes_norm": "Custom",
            "base_component": triple(("ic", "mos_standard", "digital_micro_dsp")),
            "component": triple(("microprocessor", "cmos", "transistors_50000_to_500000")),
            "lambda_die": 3.0, "lambda_package": 2.0,
            "theta_op": {"method": "direct", "theta_op": 70}},
        "sn29500_ic_analog_switch_duty": {
            "base_norm": "SN29500", "operating_norm": "SN29500", "modes_norm": "Custom",
            "base_component": triple(("logic", "cmos_b_analog_switch", "ssi_msi")),
            "theta_op": {"method": "direct", "theta_op": 70}, "voltage": {"u_op": 5.0},
            "drift_sensitive": True, "duty_cycle": {"w": 0.5, "theta_0": 45}},
        "sn29500_base_61709_ic": {
            "base_norm": "SN29500", "operating_norm": "IEC61709", "modes_norm": "Custom",
            "base_component": triple(("logic", "hcmos_acmos_logic", "ssi_msi")),
            "component": triple(("logic", "cmos", "logic_analog_switch_bus")),
            "theta_op": {"method": "direct", "theta_op": 60}, "voltage": {"u_op": 5.0}},
    }


def _compute_all():
    out = {}
    for name, body in _cases().items():
        r = client.post("/api/v1/failure-rate", json=body)
        assert r.status_code == 200, (name, r.text)
        out[name] = r.json()["breakdown"]
    return out


def test_legacy_paths_unchanged():
    got = _compute_all()
    # Q27 added `warnings` (per-component findings) after the snapshot was taken.
    # None of the cases snapshotted before it has one, and every field the
    # snapshot pins is unchanged. Later cases pin their warnings in the snapshot.
    for name, b in got.items():
        if name in _PRE_Q27_CASES:
            assert b.pop("warnings") == [], name
        # Feature batch 13-17 added the rate-override audit (C7) and the
        # effective-mode fields (C1). None of these cases sets an override or a
        # mode edit, so each new field is at its default, and every field the
        # snapshot pins is unchanged.
        assert b.pop("overrides") == {}, name
        assert b.pop("overrides_inactive") == [], name
        for m in b["modes"]:
            assert m.pop("source") == "standard", name
            assert m.pop("standard_percent") is None, name
            assert m.pop("params") == {}, name
            assert m.pop("note") is None and m.pop("description") is None, name
            assert "simulate_as" not in m, name
    if os.environ.get("SNAPSHOT_WRITE") == "1":
        SNAPSHOT.parent.mkdir(exist_ok=True)
        SNAPSHOT.write_text(json.dumps(got, indent=2, sort_keys=True), encoding="utf-8")
    expected = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    assert got == expected
