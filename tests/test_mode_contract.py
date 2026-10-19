"""Contract C1 read helpers and the Task 0 model scaffold (feature batch 13-17).

The helpers decide what a stored mode means when it predates the batch, so
every reader (planner, injector, FMEDA sync, modes view) agrees. The model
tests pin the two places where validation could silently change that meaning:
a legacy custom mode must not be re-dumped as standard, and an absent
`simulate_as` must not be re-dumped as an explicit null ("not simulated").
"""

import re

import pytest
from pydantic import ValidationError

from app.models.failure_rate import (
    FailureModeOut,
    FailureRateBreakdown,
    FailureRateRequest,
    RateOverridesInput,
)
from app.models.fault_simulation import (
    ExcludedFault,
    ExclusionReason,
    FaultRunResult,
    PlannedFault,
    PlanSettings,
)
from app.models.fmeda_sheet import FmedaRow
from app.models.failure_modes_view import ModeRow, ModesView
from app.models.mode_contract import (
    CUSTOM_KEY_PREFIX,
    STANDARD_SOURCES,
    mode_params,
    mode_simulate_as,
    mode_source,
    new_custom_key,
)
from app.models.reliability_component import (
    Component,
    ComponentUpdate,
    ModeOverride,
)


# -- helpers -------------------------------------------------------------------

def test_new_custom_key_is_prefix_plus_8_hex_and_unique():
    keys = {new_custom_key() for _ in range(200)}
    assert len(keys) == 200
    for k in keys:
        assert re.fullmatch(CUSTOM_KEY_PREFIX + r"[0-9a-f]{8}", k)


def test_standard_sources():
    assert STANDARD_SOURCES == {"standard", "edited"}


@pytest.mark.parametrize("m, expected", [
    ({"mode": "open_circuit"}, "standard"),
    ({"mode": "Cracked lid", "custom": True}, "custom"),
    ({"mode": "x", "custom": False}, "standard"),
    ({"mode": "open_circuit", "source": "edited"}, "edited"),
    ({"mode": "cm_0a1b2c3d", "source": "custom"}, "custom"),
    # a stored source wins over the legacy flag
    ({"mode": "x", "source": "standard", "custom": True}, "standard"),
])
def test_mode_source(m, expected):
    assert mode_source(m) == expected


@pytest.mark.parametrize("m, expected", [
    # legacy standard row: injected as its own key
    ({"mode": "open_circuit"}, "open_circuit"),
    # legacy custom row: not simulated
    ({"mode": "Cracked lid", "custom": True}, None),
    # edited without a remap keeps its own key
    ({"mode": "drift", "source": "edited"}, "drift"),
    # an explicit value always wins, including an explicit None
    ({"mode": "no_output", "source": "edited", "simulate_as": "open_circuit"}, "open_circuit"),
    ({"mode": "open_circuit", "source": "standard", "simulate_as": None}, None),
    ({"mode": "cm_0a1b2c3d", "source": "custom", "simulate_as": "short_circuit"}, "short_circuit"),
    ({"mode": "cm_0a1b2c3d", "source": "custom"}, None),
])
def test_mode_simulate_as(m, expected):
    assert mode_simulate_as(m) == expected


def test_mode_params():
    assert mode_params({"mode": "drift"}) == {}
    assert mode_params({"mode": "drift", "params": None}) == {}
    assert mode_params({"mode": "drift", "params": {"pct": [20, -20]}}) == {"pct": [20, -20]}


# -- FailureModeOut (C1) -----------------------------------------------------

def _mode(**extra):
    return {"mode": "open_circuit", "label": "Open", "percent": 40.0, "lambda_mode": 4.0, **extra}


def test_engine_mode_defaults_and_absent_simulate_as_survive_a_dump():
    dumped = FailureModeOut(mode="open_circuit", label="Open", percent=40.0,
                            lambda_mode=4.0).model_dump(mode="json")
    assert dumped["source"] == "standard"
    assert dumped["standard_percent"] is None
    assert dumped["params"] == {}
    assert dumped["note"] is None and dumped["description"] is None
    assert "simulate_as" not in dumped
    assert mode_simulate_as(dumped) == "open_circuit"


def test_explicit_null_simulate_as_survives_a_dump():
    dumped = FailureModeOut.model_validate(_mode(simulate_as=None)).model_dump(mode="json")
    assert dumped["simulate_as"] is None
    assert mode_simulate_as(dumped) is None


def test_simulate_as_round_trips_through_the_breakdown():
    bd = {
        "lambda_op": 10.0, "lambda_ref": 5.0, "factors": {"pi_T": 2.0},
        "theta_op": 40.0, "theta_op_method": "direct", "theta_ref": 40.0,
        "theta_ref_method": "table", "base_norm": "Custom",
        "operating_norm": "IEC61709", "modes_norm": "IEC61709",
        "modes": [_mode(), _mode(mode="drift", simulate_as="drift",
                                 params={"pct": [20, -20]})],
    }
    out = FailureRateBreakdown.model_validate(bd).model_dump(mode="json")
    assert "simulate_as" not in out["modes"][0]
    assert out["modes"][1]["simulate_as"] == "drift"
    assert out["modes"][1]["params"] == {"pct": [20.0, -20.0]}
    assert out["overrides"] == {} and out["overrides_inactive"] == []


def test_legacy_custom_mode_reads_as_custom():
    m = FailureModeOut.model_validate(_mode(mode="Cracked lid", custom=True, description="d"))
    assert m.source == "custom"
    assert m.description == "d"


# -- C7 request block --------------------------------------------------------

def _request(**extra):
    return {"base_norm": "Custom", "operating_norm": "Custom", "modes_norm": "Custom",
            "lambda_ref": 5.0, "custom_operating": {"lambda_op": 7.0}, **extra}


def test_request_accepts_rate_overrides_and_defaults_to_none():
    assert FailureRateRequest.model_validate(_request()).rate_overrides is None
    req = FailureRateRequest.model_validate(_request(rate_overrides={
        "lambda_ref": 3.0, "factors": {"pi_T": 3.2}, "notes": {"pi_T": "vendor data"}}))
    assert req.rate_overrides.lambda_ref == 3.0
    assert req.rate_overrides.factors == {"pi_T": 3.2}


@pytest.mark.parametrize("bad", [
    {"lambda_ref": -1.0}, {"lambda_op": -0.1}, {"factors": {"pi_T": 0}},
    {"factors": {"pi_U": -2.0}},
])
def test_rate_overrides_input_rejects_out_of_range(bad):
    with pytest.raises(ValidationError):
        RateOverridesInput.model_validate(bad)


# -- C2 envelope -------------------------------------------------------------

def _component(**extra):
    return {"id": "c1", "documentId": "d1", "projectId": "p1", "name": "U1",
            "order": 0, "createdAt": "2026-10-19T00:00:00Z",
            "updatedAt": "2026-10-19T00:00:00Z", **extra}


def test_legacy_component_gets_envelope_defaults():
    out = Component.model_validate(_component()).model_dump(by_alias=True, mode="json")
    assert out["modeOverrides"] == []
    assert out["rateOverrides"] == {"lambdaRef": None, "lambdaOp": None, "factors": {}}
    assert out["sourceScope"] is None


def test_component_envelope_round_trip():
    stored = _component(
        modeOverrides=[
            {"kind": "edit", "mode": "drift", "percent": 30.0, "params": {"pct": [20, -20]}},
            {"kind": "remove", "mode": "open_circuit", "note": "not credible"},
            {"kind": "custom", "mode": "cm_0a1b2c3d", "label": "Cracked lid",
             "percent": 5.0, "simulateAs": None},
        ],
        rateOverrides={"lambdaRef": {"value": 2.0, "setAt": "2026-10-19T00:00:00Z",
                                     "setBy": "u1"},
                       "factors": {"pi_T": {"value": 3.2, "note": "n",
                                            "setAt": "2026-10-19T00:00:00Z",
                                            "setBy": "u1"}}},
        sourceScope="item",
    )
    out = Component.model_validate(stored).model_dump(by_alias=True, mode="json")
    edit, remove, custom = out["modeOverrides"]
    # absent simulateAs stays absent (keep the default); explicit null stays null
    assert "simulateAs" not in edit and "simulateAs" not in remove
    assert custom["simulateAs"] is None
    assert edit["params"] == {"pct": [20.0, -20.0]}
    assert out["rateOverrides"]["lambdaRef"]["setBy"] == "u1"
    assert out["rateOverrides"]["factors"]["pi_T"]["value"] == 3.2
    assert out["sourceScope"] == "item"


def test_edit_and_remove_overrides_must_name_a_mode():
    with pytest.raises(ValidationError):
        ModeOverride.model_validate({"kind": "edit", "percent": 10})
    # custom may omit it: the server generates the key
    assert ModeOverride.model_validate({"kind": "custom", "label": "L", "percent": 1}).mode is None


def test_component_update_accepts_rate_overrides_patch():
    upd = ComponentUpdate.model_validate({"rateOverrides": {
        "lambdaRef": {"value": 2.0, "note": "datasheet"}, "lambdaOp": None,
        "factors": {"pi_T": {"value": 3.2}, "pi_U": None}}})
    patch = upd.rate_overrides
    assert patch.lambda_ref.value == 2.0
    assert "lambda_op" in patch.model_fields_set and patch.lambda_op is None
    assert patch.factors == {"pi_T": patch.factors["pi_T"], "pi_U": None}
    assert ComponentUpdate.model_validate({}).rate_overrides is None


@pytest.mark.parametrize("bad", [
    {"factors": {"pi_T": {"value": 0}}}, {"lambdaRef": {"value": -1}},
])
def test_component_update_rejects_bad_rate_overrides(bad):
    with pytest.raises(ValidationError):
        ComponentUpdate.model_validate({"rateOverrides": bad})


# -- C4 / C5 / C6 defaults keep stored shapes valid --------------------------

def test_modes_view_defaults():
    v = ModesView.model_validate({"componentId": "c1", "name": "U1", "computed": True,
                                  "status": "split"}).model_dump(by_alias=True)
    assert v["overrides"] == [] and v["orphaned"] == [] and v["presets"] == []
    assert v["sumPercent"] == 0.0 and v["isSource"] is False
    assert v["sourceKind"] is None and v["sourceScope"] is None
    assert v["analysisMode"] == "simulation"
    row = ModeRow(mode="m", label="M", percent=1.0).model_dump(by_alias=True)
    assert row["source"] == "standard" and row["removed"] is False
    assert row["standardPercent"] is None and row["simulateAs"] is None


def test_fault_models_default_variant_fields():
    base = {"componentId": "c1", "designator": "R1", "mode": "drift", "lambdaMode": 1.0}
    for model, extra in ((PlannedFault, {"label": "R1:drift"}),
                         (ExcludedFault, {"reason": "not_mapped"}),
                         (FaultRunResult, {"faultId": 1, "label": "R1:drift"})):
        out = model.model_validate({**base, **extra}).model_dump(by_alias=True)
        assert out["simulateAs"] is None and out["variant"] is None
        assert out["variantCount"] is None and out["variantParams"] == {}
        assert out["external"] is False
    assert ExclusionReason.NOT_MAPPED.value == "not_mapped"
    s = PlanSettings.model_validate({}).model_dump(by_alias=True)
    assert s["sweepValues"] == {} and s["partSweeps"] == {}


def test_fmeda_row_defaults():
    row = FmedaRow.model_validate({
        "id": "r1", "rowNumber": 1, "componentId": "c1", "componentName": "R1",
        "componentFailureRate": 1.0, "failureMode": "Open", "failureModeDistribution": 50.0,
        "failureRateFm": 0.5, "systemEffectId": "e1"}).model_dump(by_alias=True)
    # failureModeKey is backfilled from failureMode on read (task B1, C6).
    assert row["failureModeKey"] == "Open" and row["modeSource"] == "standard"
    assert row["simulateAs"] is None and row["variantResults"] == []
    assert row["external"] is False and row["stale"] is False
    assert row["lambdaSource"] == "calculated"
