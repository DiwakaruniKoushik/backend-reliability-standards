"""F16 (feature batch 13-17): user-fixed lambda_ref, lambda_op and factors in the
engine, exercised through the stateless POST /api/v1/failure-rate exactly as the
live preview calls it (the component service hands the same request block to
the same FailureRateService.calculate).

Covers O2-O4 and D16-1/2/3: each override alone and combined under the IEC 61709
IC path, the SN 29500 IC path and the IEC 62380 IC base; inputs released by a
fixed factor (theta_op with pi_T fixed); a fixed lambda_op with no inputs at
all; the `computed` audit; inactive overrides; unused-input warnings; the modes
split following a fixed lambda_op; and legacy requests unchanged.
"""

from __future__ import annotations

import math

import pytest
from fastapi.testclient import TestClient

from app.engine.families import ic
from app.engine.stages.operating.iec61709 import IEC61709OperatingNorm
from app.engine.stages.operating.sn29500 import SN29500OperatingNorm
from app.engine.taxonomy import lookup as iec_lookup
from app.engine.types import OperatingInputs
from app.main import app
from app.engine.ports import ModuleTaxonomyAdapter

client = TestClient(app)


def _t(cc, tech, st):
    return {"component_class": cc, "technology": tech, "subtype": st}


CMOS_IC = _t("logic", "cmos", "logic_analog_switch_bus")          # pi_T + pi_U (absolute)
MEMORY_IC = _t("memory", "mos_cmos_bicmos", "flash")              # pi_T only
SN_SWITCH = _t("logic", "cmos_b_analog_switch", "ssi_msi")        # pi_U, pi_T, pi_D (+ pi_W)

IEC_IC = {
    "base_norm": "Custom", "operating_norm": "IEC61709", "modes_norm": "Custom",
    "lambda_ref": 10.0, "component": CMOS_IC,
    "theta_op": {"method": "direct", "theta_op": 85}, "voltage": {"u_op": 3.3},
}
SN_IC = {
    "base_norm": "SN29500", "operating_norm": "SN29500", "modes_norm": "Custom",
    "base_component": SN_SWITCH,
    "theta_op": {"method": "direct", "theta_op": 70}, "voltage": {"u_op": 5.0},
    "drift_sensitive": True,
}
IEC62380_IC = {
    "base_norm": "IEC62380", "operating_norm": "IEC61709", "modes_norm": "Custom",
    "base_component": _t("ic", "mos_standard", "digital_micro_dsp"),
    "component": _t("microprocessor", "cmos", "transistors_50000_to_500000"),
    "lambda_die": 3.0, "lambda_package": 2.0,
    "theta_op": {"method": "direct", "theta_op": 70},
}


def _post(body: dict) -> dict:
    r = client.post("/api/v1/failure-rate", json=body)
    assert r.status_code == 200, r.text
    return r.json()["breakdown"]


def _without(body: dict, *keys: str) -> dict:
    return {k: v for k, v in body.items() if k not in keys}


def _with(body: dict, **overrides) -> dict:
    return {**body, "rate_overrides": overrides}


# --- legacy: no override, nothing changes --------------------------------------

@pytest.mark.parametrize("body", [IEC_IC, SN_IC, IEC62380_IC])
def test_no_override_and_empty_override_match(body):
    plain = _post(body)
    assert plain["overrides"] == {} and plain["overrides_inactive"] == []
    # An empty block (what A1 sends for a row with no overrides) is no override.
    assert _post(_with(body, factors={}, notes={})) == plain


# --- IEC 61709 IC path ---------------------------------------------------------

def test_iec_pi_t_alone_replaces_the_factor_and_audits_the_formula_value():
    plain = _post(IEC_IC)
    b = _post(_with(IEC_IC, factors={"pi_T": 3.2}, notes={"pi_T": "vendor HTOL data"}))
    assert b["factors"] == {"pi_T": 3.2, "pi_U": plain["factors"]["pi_U"]}
    assert b["lambda_op"] == pytest.approx(10.0 * 3.2 * plain["factors"]["pi_U"])
    assert b["overrides"] == {"pi_T": {"value": 3.2, "computed": plain["factors"]["pi_T"],
                                       "note": "vendor HTOL data"}}
    assert b["overrides_inactive"] == []
    assert "theta_op not used: pi_T is overridden." in b["warnings"]
    assert any(f.startswith("pi_T overridden by the user: 3.2") for f in b["flags"])
    assert b["detail"]["pi_T_steps"] == []


def test_iec_theta_op_not_required_when_pi_t_fixed():
    body = _with(_without(IEC_IC, "theta_op"), factors={"pi_T": 3.2})
    b = _post(body)
    assert b["factors"]["pi_T"] == 3.2
    assert b["overrides"]["pi_T"]["computed"] is None      # formula inputs missing
    assert b["theta_op"] == 0.0 and b["theta_ref"] == 45.0  # theta_ref still shown
    assert not any("not used: pi_T" in w for w in b["warnings"])  # nothing was supplied
    # Without the override the same request still needs theta_op.
    r = client.post("/api/v1/failure-rate", json=_without(IEC_IC, "theta_op"))
    assert r.status_code == 422


def test_iec_pi_t_fixed_releases_custom_theta_ref_inputs():
    body = _with({**_without(IEC_IC, "theta_op"),
                  "theta_ref": {"method": "custom", "ref_ambient": 40, "p_ref": 0.1, "r_th_amb": 100}},
                 factors={"pi_T": 2.0})
    b = _post(body)
    assert b["factors"]["pi_T"] == 2.0
    assert "theta_ref not used: pi_T is overridden." in b["warnings"]
    assert not any("custom reference conditions" in w for w in b["warnings"])


def test_iec_pi_u_fixed_releases_the_voltage():
    b = _post(_with(_without(IEC_IC, "voltage"), factors={"pi_U": 1.5}))
    plain = _post(IEC_IC)
    assert b["factors"] == {"pi_T": plain["factors"]["pi_T"], "pi_U": 1.5}
    assert b["overrides"]["pi_U"] == {"value": 1.5, "computed": None, "note": None}
    assert b["detail"]["pi_u_form"] == "cmos_absolute"
    # Supplied anyway -> computed is the formula value and the input is flagged.
    b2 = _post(_with(IEC_IC, factors={"pi_U": 1.5}))
    assert b2["overrides"]["pi_U"]["computed"] == pytest.approx(plain["factors"]["pi_U"])
    assert "voltage not used: pi_U is overridden." in b2["warnings"]


def test_iec_every_factor_and_lambda_ref_fixed_needs_no_stress_input():
    body = {"base_norm": "Custom", "operating_norm": "IEC61709", "modes_norm": "Custom",
            "component": CMOS_IC,
            "rate_overrides": {"lambda_ref": 4.0, "factors": {"pi_T": 2.0, "pi_U": 1.5}}}
    b = _post(body)
    assert b["lambda_ref"] == 4.0 and b["lambda_op"] == pytest.approx(4.0 * 2.0 * 1.5)
    assert set(b["overrides"]) == {"lambda_ref", "pi_T", "pi_U"}


def test_iec_factor_the_type_lacks_is_kept_inactive_and_not_multiplied():
    body = {**IEC_IC, "component": MEMORY_IC, "voltage": {}}
    plain = _post(body)
    b = _post(_with(body, factors={"pi_U": 9.0, "pi_Q": 5.0, "pi_T": 2.0}))
    assert b["factors"] == {"pi_T": 2.0}
    assert b["lambda_op"] == pytest.approx(plain["lambda_ref"] * 2.0)
    assert {e["key"] for e in b["overrides_inactive"]} == {"pi_U", "pi_Q"}
    assert all("not a factor of this part type" in e["reason"] for e in b["overrides_inactive"])
    assert set(b["overrides"]) == {"pi_T"}


def test_iec_lambda_ref_alone():
    plain = _post(IEC_IC)
    b = _post(_with(IEC_IC, lambda_ref=25.0))
    assert b["lambda_ref"] == 25.0
    assert b["factors"] == plain["factors"]
    assert b["lambda_op"] == pytest.approx(25.0 * math.prod(plain["factors"].values()))
    assert b["overrides"] == {"lambda_ref": {"value": 25.0, "computed": 10.0, "note": None}}


def test_iec_lambda_op_alone_wins_and_reports_calc():
    plain = _post(IEC_IC)
    b = _post(_with(IEC_IC, lambda_op=50.0, notes={"lambda_op": "field data"}))
    assert b["lambda_op"] == 50.0
    assert b["factors"] == plain["factors"] and b["lambda_ref"] == plain["lambda_ref"]
    assert b["overrides"] == {"lambda_op": {"value": 50.0, "computed": plain["lambda_op"],
                                            "note": "field data"}}


def test_iec_combined_lambda_op_calc_uses_the_other_overrides():
    plain = _post(IEC_IC)
    b = _post(_with(IEC_IC, lambda_ref=5.0, lambda_op=50.0, factors={"pi_T": 2.0}))
    calc = 5.0 * 2.0 * plain["factors"]["pi_U"]
    assert b["lambda_op"] == 50.0
    assert b["overrides"]["lambda_op"]["computed"] == pytest.approx(calc)
    assert b["overrides"]["lambda_ref"] == {"value": 5.0, "computed": 10.0, "note": None}
    assert b["overrides"]["pi_T"]["computed"] == pytest.approx(plain["factors"]["pi_T"])
    assert list(b["overrides"]) == ["lambda_ref", "pi_T", "lambda_op"]


def test_lambda_op_override_with_no_inputs_at_all():
    body = {"base_norm": "Custom", "operating_norm": "IEC61709", "modes_norm": "Custom",
            "component": CMOS_IC, "rate_overrides": {"lambda_op": 42.0}}
    b = _post(body)
    assert b["lambda_op"] == 42.0
    assert b["overrides"] == {"lambda_op": {"value": 42.0, "computed": None, "note": None}}
    assert any("calculated value is not available" in w for w in b["warnings"])


def test_lambda_op_override_survives_a_missing_base_input():
    body = _with(_without(IEC62380_IC, "lambda_die", "lambda_package"), lambda_op=12.0,
                 factors={"pi_T": 2.0})
    b = _post(body)
    assert b["lambda_op"] == 12.0
    assert b["overrides"]["lambda_op"]["computed"] is None
    assert b["overrides"]["pi_T"]["value"] == 2.0
    # The pi_T formula's own inputs are present, so its computed value is known.
    assert b["overrides"]["pi_T"]["computed"] == pytest.approx(_post(IEC62380_IC)["factors"]["pi_T"])


def test_lambda_op_override_is_split_into_modes():
    body = {**IEC_IC, "modes_norm": "IEC61709", "environment": "E2"}
    b = _post(_with(body, lambda_op=100.0))
    assert b["modes"], b["modes_detail"]
    assert sum(m["lambda_mode"] for m in b["modes"]) == pytest.approx(100.0)
    for m in b["modes"]:
        assert m["lambda_mode"] == pytest.approx(100.0 * m["percent"] / 100.0)


# --- IEC 62380 base for ICs ----------------------------------------------------

def test_iec62380_lambda_ref_fixed_releases_die_and_package():
    body = _with(_without(IEC62380_IC, "lambda_die", "lambda_package"), lambda_ref=4.0)
    b = _post(body)
    plain = _post(IEC62380_IC)
    assert b["lambda_ref"] == 4.0
    assert b["lambda_op"] == pytest.approx(4.0 * plain["factors"]["pi_T"])
    assert b["overrides"]["lambda_ref"] == {"value": 4.0, "computed": None, "note": None}
    # Without the override the same request fails on the missing die/package.
    assert client.post("/api/v1/failure-rate",
                       json=_without(IEC62380_IC, "lambda_die", "lambda_package")).status_code == 422


def test_iec62380_lambda_ref_fixed_with_die_and_package_supplied():
    b = _post(_with(IEC62380_IC, lambda_ref=4.0))
    assert b["overrides"]["lambda_ref"]["computed"] == 5.0
    assert "lambda_die not used: lambda_ref is overridden." in b["warnings"]
    assert "lambda_package not used: lambda_ref is overridden." in b["warnings"]


def test_iec62380_ic_all_overrides_combined():
    body = _with(_without(IEC62380_IC, "lambda_die", "lambda_package", "theta_op"),
                 lambda_ref=4.0, factors={"pi_T": 1.5}, lambda_op=9.0)
    b = _post(body)
    assert b["lambda_op"] == 9.0
    assert b["overrides"]["lambda_op"]["computed"] == pytest.approx(6.0)


# --- SN 29500 IC path ----------------------------------------------------------

def test_sn_each_factor_alone():
    plain = _post(SN_IC)
    for key, value in (("pi_T", 2.0), ("pi_U", 1.3), ("pi_D", 1.0)):
        b = _post(_with(SN_IC, factors={key: value}))
        expected = {**plain["factors"], key: value}
        assert b["factors"] == expected, key
        assert list(b["factors"]) == list(plain["factors"]), key   # usual position
        assert b["lambda_op"] == pytest.approx(plain["lambda_ref"] * math.prod(expected.values()))
        assert b["overrides"][key]["computed"] == pytest.approx(plain["factors"][key]), key
    assert plain["detail"]["model"] == "pi_U*pi_T*pi_D"


def test_sn_fixed_factors_release_their_inputs():
    body = _with(_without(SN_IC, "theta_op", "voltage", "drift_sensitive"),
                 factors={"pi_T": 2.0, "pi_U": 1.2, "pi_D": 2.0})
    b = _post(body)
    assert b["factors"] == {"pi_T": 2.0, "pi_U": 1.2, "pi_D": 2.0}
    assert b["detail"]["model"] == "pi_U*pi_T*pi_D"
    assert all(v["computed"] is None for v in b["overrides"].values())


def test_sn_pi_t_fixed_allows_custom_theta_ref():
    body = _with({**SN_IC, "theta_ref": {"method": "custom", "ref_ambient": 40, "p_ref": 0.1,
                                         "r_th_amb": 100}}, factors={"pi_T": 2.0})
    b = _post(body)
    assert b["factors"]["pi_T"] == 2.0
    assert "theta_ref not used: pi_T is overridden." in b["warnings"]


def test_sn_lambda_ref_and_pi_q_inactive_for_an_ic():
    plain = _post(SN_IC)
    b = _post(_with(SN_IC, lambda_ref=7.0, factors={"pi_Q": 3.0}))
    assert b["lambda_ref"] == 7.0
    assert b["factors"] == plain["factors"]
    assert b["overrides"]["lambda_ref"]["computed"] == plain["lambda_ref"]
    assert b["overrides_inactive"] == [
        {"key": "pi_Q", "reason": "pi_Q is not a factor of this part type under operating norm 'SN29500'"}]


def test_sn_pi_w_fixed_and_computed_with_another_fixed_factor():
    duty = {**SN_IC, "duty_cycle": {"w": 0.5, "theta_0": 45}}
    plain = _post(duty)
    # A fixed pi_W replaces eq. 4.6 and releases the duty cycle.
    b = _post(_with(_without(duty, "duty_cycle"), factors={"pi_W": 0.6}))
    assert b["factors"]["pi_W"] == 0.6
    assert b["overrides"]["pi_W"]["computed"] == 1.0   # continuous operation: implicit x1
    b_dc = _post(_with(duty, factors={"pi_W": 0.6}))
    assert b_dc["overrides"]["pi_W"]["computed"] == pytest.approx(plain["factors"]["pi_W"])
    assert "duty_cycle not used: pi_W is overridden." in b_dc["warnings"]
    # A computed pi_W uses the fixed pi_T in lambda (eq. 4.6: lambda_0 / lambda).
    b2 = _post(_with(duty, factors={"pi_T": 4.0}))
    dc = plain["detail"]["duty_cycle"]
    pi_t0 = dc["lambda_0_over_lambda"] * math.prod(
        v for k, v in plain["factors"].items() if k != "pi_W")
    ratio = pi_t0 / (4.0 * plain["factors"]["pi_U"] * plain["factors"]["pi_D"])
    assert b2["factors"]["pi_W"] == pytest.approx(0.5 + dc["R"] * ratio * 0.5)


def test_sn_lambda_op_with_no_stress_inputs():
    body = {"base_norm": "SN29500", "operating_norm": "SN29500", "modes_norm": "Custom",
            "base_component": SN_SWITCH, "rate_overrides": {"lambda_op": 3.0}}
    b = _post(body)
    assert b["lambda_op"] == 3.0
    assert b["overrides"]["lambda_op"]["computed"] is None
    assert b["lambda_ref"] == 5.0   # the SN base rate still resolves and is shown


def test_sn_base_with_iec_operating_keeps_the_reconciliation_when_pi_u_fixed():
    body = {"base_norm": "SN29500", "operating_norm": "IEC61709", "modes_norm": "Custom",
            "base_component": _t("logic", "hcmos_acmos_logic", "ssi_msi"), "component": CMOS_IC,
            "theta_op": {"method": "direct", "theta_op": 60}, "voltage": {"u_op": 5.0}}
    plain = _post(body)
    b = _post(_with(_without(body, "voltage"), factors={"pi_U": 1.0}))
    assert b["lambda_op"] == pytest.approx(plain["lambda_op"])
    assert b["detail"].get("reference_conversion") == plain["detail"].get("reference_conversion")


# --- Custom operating and non-IC rows -----------------------------------------

def test_custom_operating_ic_takes_lambda_ref_and_lambda_op_only():
    body = {"base_norm": "IEC62380", "operating_norm": "Custom", "modes_norm": "Custom",
            "base_component": IEC62380_IC["base_component"], "component": IEC62380_IC["component"],
            "custom_operating": {"lambda_op": 3.0},
            "rate_overrides": {"lambda_ref": 4.0, "factors": {"pi_T": 2.0}}}
    b = _post(body)
    assert b["lambda_ref"] == 4.0 and b["lambda_op"] == 3.0
    assert [e["key"] for e in b["overrides_inactive"]] == ["pi_T"]
    b2 = _post({**body, "lambda_die": 3.0, "lambda_package": 2.0,
                "rate_overrides": {"lambda_op": 8.0}})
    assert b2["lambda_op"] == 8.0 and b2["overrides"]["lambda_op"]["computed"] == 3.0
    # The die / package rate missing: calc unavailable, the fixed value stands.
    b3 = _post({**body, "rate_overrides": {"lambda_op": 8.0}})
    assert b3["lambda_op"] == 8.0 and b3["overrides"]["lambda_op"]["computed"] is None


def test_non_ic_row_computes_normally_and_lists_every_override_inactive():
    body = {"base_norm": "Custom", "operating_norm": "IEC61709", "modes_norm": "Custom",
            "lambda_ref": 1.0, "component": _t("resistor", "metal_film", "standard"),
            "theta_op": {"method": "direct", "theta_op": 80}}
    plain = _post(body)
    b = _post(_with(body, lambda_ref=9.0, lambda_op=9.0, factors={"pi_T": 3.0}))
    assert b["lambda_op"] == plain["lambda_op"] and b["factors"] == plain["factors"]
    assert b["overrides"] == {}
    assert b["overrides_inactive"] == [
        {"key": k, "reason": "overrides apply to integrated circuits only"}
        for k in ("lambda_ref", "lambda_op", "pi_T")]
    # A non-IC still needs its inputs: the released theta_op is required again.
    r = client.post("/api/v1/failure-rate", json=_with(_without(body, "theta_op"), factors={"pi_T": 3.0}))
    assert r.status_code == 422 and "theta_op" in r.text


def test_manual_source_overrides_inactive():
    body = {"base_norm": "Custom", "operating_norm": "IEC61709", "modes_norm": "Custom",
            "lambda_ref": 1.5, "manual_source": {"k": 2.0}, "source_kind": "voltage",
            "rate_overrides": {"lambda_op": 9.0}}
    b = _post(body)
    assert b["lambda_op"] == 3.0
    assert b["overrides_inactive"][0]["key"] == "lambda_op"


@pytest.mark.parametrize("ro", [{"factors": {"pi_T": 0}}, {"lambda_ref": -1}, {"lambda_op": -0.5}])
def test_out_of_range_override_is_a_422(ro):
    r = client.post("/api/v1/failure-rate", json={**IEC_IC, "rate_overrides": ro})
    assert r.status_code == 422


# --- engine contract (pure) ----------------------------------------------------

def test_ic_plugin_places_fixed_values_and_ignores_factors_it_lacks():
    row = iec_lookup("memory", "mos_cmos_bicmos", "flash")
    res = ic.evaluate(ic.build_conditions(row, OperatingInputs(
        theta_op=None, theta_ref=None, fixed={"pi_T": 2.5, "pi_U": 7.0})))
    assert res.factors == {"pi_T": 2.5}
    assert res.detail["pi_u_form"] == "none"


def test_stage_refuses_fixed_factors_for_a_family_that_has_not_opted_in():
    norm = IEC61709OperatingNorm(ModuleTaxonomyAdapter())
    with pytest.raises(ValueError, match="does not take fixed factors"):
        norm.compute(component_class="resistor", technology="metal_film", subtype="standard",
                     lambda_ref=1.0, theta_op=80.0, theta_op_method="direct",
                     theta_ref_method="table", fixed={"pi_T": 2.0})


def test_sn_stage_with_every_factor_fixed_needs_no_input():
    b = SN29500OperatingNorm().compute(
        component_class="logic", technology="cmos_b_analog_switch", subtype="ssi_msi",
        lambda_ref=5.0, theta_op=None,
        fixed={"pi_T": 2.0, "pi_U": 1.5, "pi_D": 1.0, "pi_W": 0.8, "pi_Q": 9.0})
    assert b.factors == {"pi_T": 2.0, "pi_U": 1.5, "pi_D": 1.0, "pi_W": 0.8}
    assert b.lambda_op == pytest.approx(5.0 * 2.0 * 1.5 * 0.8)
