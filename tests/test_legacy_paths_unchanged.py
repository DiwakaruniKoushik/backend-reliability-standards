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
    # None of these cases has one, and every field the snapshot pins is unchanged.
    for name, b in got.items():
        assert b.pop("warnings") == [], name
    if os.environ.get("SNAPSHOT_WRITE") == "1":
        SNAPSHOT.parent.mkdir(exist_ok=True)
        SNAPSHOT.write_text(json.dumps(got, indent=2, sort_keys=True), encoding="utf-8")
    expected = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    assert got == expected
