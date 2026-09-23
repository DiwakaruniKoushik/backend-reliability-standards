# tests/test_sn29500_e2e.py
"""Free mixing (spec D2) end to end: every axis combination SN takes part in."""

import pytest
from fastapi.testclient import TestClient

from app.engine.stages.base import iec62380
from app.engine.taxonomy import _TAXONOMY
from app.main import app

client = TestClient(app)
T = lambda c, t, s: {"component_class": c, "technology": t, "subtype": s}  # noqa: E731
MKT, MKT_PIVOT = T("capacitor", "metallized_film", "pet"), T("capacitor", "film", "paper_metallized")
MKT_PI = 5.22875044515297 * 1.4247388850677398 * 2   # pi_T(70) * pi_U(0.6) * pi_Q(GP)
MKT_OP = {"theta_op": {"method": "direct", "theta_op": 70},
          "voltage": {"u_op_over_u_rat": 0.6}, "quality_grade": "GP"}


def _post(body):
    r = client.post("/api/v1/failure-rate", json=body)
    assert r.status_code == 200, r.text
    return r.json()["breakdown"]


def test_sn_sn_with_iec61709_modes():
    b = _post({"base_norm": "SN29500", "operating_norm": "SN29500", "modes_norm": "IEC61709",
               "environment": "E2", "base_component": MKT, "component": MKT_PIVOT, **MKT_OP})
    assert b["lambda_op"] == pytest.approx(0.7 * MKT_PI, rel=1e-12)
    assert b["modes"] and sum(m["percent"] for m in b["modes"]) == pytest.approx(100)
    assert b["detail"]["base"]["edition"] == "SN 29500-4:2004-03"


def test_sn_sn_custom_modes_network():
    b = _post({"base_norm": "SN29500", "operating_norm": "SN29500", "modes_norm": "Custom",
               "base_component": T("resistor", "network", "standard"), "element_count": 8,
               "theta_op": {"method": "direct", "theta_op": 70}})
    assert b["lambda_op"] == pytest.approx(1.1300405285887536, rel=1e-12)
    assert b["modes"] == []


def test_sn_intermittent_operation():
    b = _post({"base_norm": "SN29500", "operating_norm": "SN29500", "modes_norm": "Custom",
               "base_component": T("capacitor", "aluminium_electrolytic", "non_solid"),
               "theta_op": {"method": "direct", "theta_op": 60}, "voltage": {"u_op_over_u_rat": 0.5},
               "quality_grade": "LL", "duty_cycle": {"w": 0.25, "theta_0": 30}})
    assert b["lambda_op"] == pytest.approx(4.05899204995947, rel=1e-12)


def test_iec62380_base_with_sn_operating():
    key = next(k for k in iec62380.all_keys()
               if "lambda_base" in iec62380.lookup(*k)
               and _TAXONOMY[iec62380.lookup(*k)["maps_to"]]["family"] == "capacitor")
    lam = iec62380.lookup(*key)["lambda_base"]
    b = _post({"base_norm": "IEC62380", "operating_norm": "SN29500", "modes_norm": "Custom",
               "base_component": T(*key), "operating_component": MKT, **MKT_OP})
    assert b["lambda_ref"] == pytest.approx(lam)              # 62380 states no theta_ref
    assert b["lambda_op"] == pytest.approx(lam * MKT_PI, rel=1e-12)
    assert any("IEC 62380" in f for f in b["flags"])


def test_custom_base_with_sn_operating_table4():
    b = _post({"base_norm": "Custom", "operating_norm": "SN29500", "modes_norm": "Custom",
               "lambda_ref": 3, "operating_component": T("other_passive", "fuse", "standard")})
    assert b["lambda_op"] == 3.0 and b["factors"] == {}


def test_sn_base_with_iec61709_operating_and_modes():
    b = _post({"base_norm": "SN29500", "operating_norm": "IEC61709", "modes_norm": "IEC61709",
               "environment": "E2", "base_component": MKT, "component": MKT_PIVOT,
               "theta_op": {"method": "direct", "theta_op": 70}, "voltage": {"u_op_over_u_rat": 0.6}})
    assert b["lambda_ref"] == pytest.approx(0.7)              # 40 C == 40 C: no conversion
    assert any("agree" in f for f in b["flags"]) and b["modes"]


def test_missing_quality_grade_is_422():
    r = client.post("/api/v1/failure-rate", json={
        "base_norm": "SN29500", "operating_norm": "SN29500", "base_component": MKT,
        "theta_op": {"method": "direct", "theta_op": 70}, "voltage": {"u_op_over_u_rat": 0.6}})
    assert r.status_code == 422 and "quality_grade" in r.text


def test_sn_modes_is_501():
    r = client.post("/api/v1/failure-rate", json={
        "base_norm": "SN29500", "operating_norm": "SN29500", "modes_norm": "SN29500",
        "base_component": MKT, **MKT_OP})
    assert r.status_code == 501


def test_stale_operating_component_is_overridden_by_base_component():
    """C1 regression: under SN base + SN operating, a stale operating_component
    (e.g. left over from a base-type change) must never survive -- base_component
    is the single source of truth once the two vocabularies match. Without the
    fix this silently computes the resistor's lambda_ref against the stale
    capacitor's pi_T/pi_U/pi_Q, which is wrong by roughly 5x with no flag.
    """
    from app.engine.forms import arrhenius_2ea_steps

    resistor = T("resistor", "metal_film", "standard")
    stale_operating_component = T("capacitor", "metallized_film", "pet")
    b = _post({
        "base_norm": "SN29500", "operating_norm": "SN29500", "modes_norm": "Custom",
        "base_component": resistor,
        "operating_component": stale_operating_component,
        "theta_op": {"method": "direct", "theta_op": 80},
    })

    # detail.type must be the resistor (base_component), never the stale capacitor.
    assert b["detail"]["type"] == ["resistor", "metal_film", "standard"]

    pi_t = arrhenius_2ea_steps(
        theta_2=80, theta_1=55,
        A=0.873, ea1=0.16, ea2=0.44,
        inv_k=11605, theta_u_ref=40, kelvin_offset=273,
    )["pi_T"]
    expected = 0.2 * pi_t
    assert expected == pytest.approx(0.3562, abs=1e-4)
    assert b["lambda_op"] == pytest.approx(expected, rel=1e-12)
    assert b["lambda_ref"] == pytest.approx(0.2)


def test_i3_audit_text_cites_the_rows_own_part_not_sn29500_4():
    """I3 regression: a Part 2 (IC) row's audit trail must cite its own
    edition/part, never the hard-coded "SN 29500-4" (Part 4, passives) text,
    and the U/U_max-above-1 flag must say "the component", not "capacitor".
    """
    key = T("analog", "opamp_bipolar_bifet", "t1_le_30")
    b = _post({
        "base_norm": "SN29500", "operating_norm": "SN29500", "modes_norm": "Custom",
        "base_component": key,
        "theta_op": {"method": "direct", "theta_op": 100},
        "voltage": {"u_op_over_u_rat": 1.2},
        "drift_sensitive": False,
    })
    edition = b["detail"]["edition"]
    assert edition.startswith("SN 29500-2")

    assert "SN 29500-4" not in b["detail"]["pi_T_formula"]
    assert edition in b["detail"]["pi_T_formula"]
    assert "SN 29500-4" not in b["detail"]["pi_U_formula"]
    assert edition in b["detail"]["pi_U_formula"]

    assert any(
        "the component is operated above its maximum permissible voltage" in f
        for f in b["warnings"]
    )
    assert not any("capacitor" in f.lower() for f in b["flags"] + b["warnings"])


def test_i3_catalogue_summary_covers_ics_and_discretes():
    """I3 regression: the create-dialog summary must not tell users SN only
    covers passive components -- it covers ICs and discretes too."""
    r = client.get("/api/v1/standards")
    assert r.status_code == 200
    sn = next(s for s in r.json()["standards"] if s["id"] == "SN29500")
    assert "ICs" in sn["axis_summaries"]["base"]
    assert "ICs" in sn["axis_summaries"]["operating"]
    assert "passive components)" not in sn["axis_summaries"]["base"]
