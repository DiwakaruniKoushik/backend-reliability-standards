"""F16 D16-1: which rows take rate overrides (app/standards/ic_scope.py), the
validation the component PATCH relies on, and the input-to-factor map O3 uses,
cross-checked against the engine's own descriptions of each IC model."""

from __future__ import annotations

import pytest

from app.engine.data import sn29500 as sn
from app.engine.stages.base import iec62380
from app.engine.taxonomy import _TAXONOMY
from app.models.failure_rate import RateOverridesInput
from app.standards import factor_models, ic_scope, sn29500_taxonomy


def _t(key):
    return dict(zip(("component_class", "technology", "subtype"), key))


IEC_IC = ("logic", "cmos", "logic_analog_switch_bus")
IEC_RESISTOR = ("resistor", "metal_film", "standard")
SN_IC = ("logic", "cmos_b_analog_switch", "ssi_msi")
SN_CAP = ("capacitor", "ceramic", "ldc")
IEC62380_IC = ("ic", "mos_standard", "digital_micro_dsp")


# --- is_ic ---------------------------------------------------------------------

@pytest.mark.parametrize("request_, op, base, expected", [
    ({"component": _t(IEC_IC)}, "IEC61709", "Custom", True),
    ({"component": _t(IEC_RESISTOR)}, "IEC61709", "Custom", False),
    ({}, "IEC61709", "Custom", False),
    ({"component": _t(("nope", "nope", "nope"))}, "IEC61709", "Custom", False),
    ({"base_component": _t(SN_IC)}, "SN29500", "SN29500", True),
    ({"operating_component": _t(SN_IC)}, "SN29500", "IEC62380", True),
    ({"base_component": _t(SN_CAP)}, "SN29500", "SN29500", False),
    # operating_component wins over a stale base triple (as the validator does)
    ({"base_component": _t(SN_CAP), "operating_component": _t(SN_IC)}, "SN29500", "SN29500", True),
    ({"base_component": _t(IEC62380_IC), "component": _t(("microprocessor", "cmos",
                                                          "transistors_50000_to_500000"))},
     "IEC61709", "IEC62380", True),
    # Custom operating: the row's own type decides.
    ({"base_component": _t(IEC62380_IC)}, "Custom", "IEC62380", True),
    ({"base_component": _t(SN_IC)}, "Custom", "SN29500", True),
    ({"component": _t(IEC_IC)}, "Custom", "Custom", True),
    ({"component": _t(IEC_RESISTOR)}, "Custom", "Custom", False),
    # Sources are never ICs, even with an IC triple.
    ({"component": _t(IEC_IC), "manual_source": {"k": 2.0}}, "IEC61709", "Custom", False),
    ({"component": _t(IEC_IC), "source_kind": "voltage"}, "IEC61709", "Custom", False),
    ({"component": _t(IEC_IC)}, "MILHDBK", "Custom", False),
])
def test_is_ic(request_, op, base, expected):
    assert ic_scope.is_ic(request_, op, base) is expected


def test_every_sn29500_part2_row_is_an_ic_and_only_those():
    for key, row in sn.BASE_RATES.items():
        pivot_family = _TAXONOMY[sn.pivot(key).maps_to]["family"]
        is_ic = ic_scope.is_ic({"base_component": _t(key)}, "SN29500", "SN29500")
        assert is_ic is (row.edition == sn.EDITIONS["2"]), key
        assert is_ic is (pivot_family == "ic"), key


def test_iec61709_ic_test_matches_the_engine_dispatch_family():
    for key, row in _TAXONOMY.items():
        assert ic_scope.is_ic({"component": _t(key)}, "IEC61709", "Custom") is (row["family"] == "ic")


def test_iec62380_ic_rows_are_its_ic_class():
    # Discretes are lambda_die + lambda_package rows too, so that is not the test.
    for key in iec62380.all_keys():
        expected = key[0] == "ic"
        assert ic_scope.is_ic({"base_component": _t(key)}, "Custom", "IEC62380") is expected, key


# --- validate_rate_overrides ---------------------------------------------------

def test_non_ic_rejected_naming_the_reason():
    with pytest.raises(ValueError, match="integrated circuits only: its IEC 61709 part type"):
        ic_scope.validate_rate_overrides({"component": _t(IEC_RESISTOR)}, "IEC61709", "Custom",
                                         {"factors": {"pi_T": 2.0}})
    with pytest.raises(ValueError, match="independent source"):
        ic_scope.validate_rate_overrides({"manual_source": {"k": 1.0}}, "IEC61709", "Custom",
                                         {"lambdaOp": {"value": 2.0}})


@pytest.mark.parametrize("overrides", [
    {"lambda_ref": 3.0},                                       # engine (C7) shape
    {"lambdaRef": {"value": 3.0, "note": "x", "setAt": "2026-10-19T00:00:00Z", "setBy": "u"}},
    {"lambdaOp": {"value": 0.0}, "factors": {"pi_T": {"value": 2.0}}},   # envelope / patch
    {"factors": {"pi_Q": 2.0}},                                # lacked by the standard: kept
])
def test_ic_accepted_in_every_shape(overrides):
    ic_scope.validate_rate_overrides({"component": _t(IEC_IC)}, "IEC61709", "Custom", overrides)


def test_clearing_is_always_allowed_even_on_a_non_ic():
    for cleared in ({}, None, {"lambdaRef": None, "lambdaOp": None, "factors": {"pi_T": None}},
                    {"lambda_ref": None, "factors": {}}):
        ic_scope.validate_rate_overrides({"component": _t(IEC_RESISTOR)}, "IEC61709", "Custom",
                                         cleared)


@pytest.mark.parametrize("overrides, message", [
    ({"factors": {"pi_T": 0}}, "must be > 0"),
    ({"factors": {"pi_T": -1.0}}, "must be > 0"),
    ({"lambdaRef": {"value": -1.0}}, ">= 0"),
    ({"lambda_op": -2.0}, ">= 0"),
    ({"factors": {"pi_X": 2.0}}, "unknown factor"),
    ({"factors": {"pi_T": "hot"}}, "must be a number"),
    ({"lambda_ref": True}, "must be a number"),
])
def test_bad_values_rejected(overrides, message):
    with pytest.raises(ValueError, match=message):
        ic_scope.validate_rate_overrides({"component": _t(IEC_IC)}, "IEC61709", "Custom", overrides)


def test_active_overrides_reads_the_engine_dump():
    ro = RateOverridesInput(lambda_ref=1.0, factors={"pi_T": 2.0}, notes={"pi_T": "n"})
    assert ic_scope.active_overrides(ro.model_dump()) == {"lambda_ref": 1.0, "pi_T": 2.0}


# --- the input-to-factor map (O3) ----------------------------------------------

_SN_INPUT_FIELD = {"theta_op": "theta_op", "u_op": "voltage", "u_op_over_u_max": "voltage",
                   "quality_grade": "quality_grade", "drift_sensitive": "drift_sensitive"}


def test_factor_inputs_match_the_sn29500_operating_taxonomy_for_every_ic():
    for key, row in sn.BASE_RATES.items():
        if row.edition != sn.EDITIONS["2"]:
            continue
        leaf = sn29500_taxonomy.operating_subtype(key)
        # operating_subtype lists one input per factor, in factor order.
        assert len(leaf["factors"]) == len(leaf["inputs"]), key
        for factor, spec in zip(leaf["factors"], leaf["inputs"]):
            assert _SN_INPUT_FIELD[spec["key"]] in ic_scope.FACTOR_INPUTS[factor], (key, factor)


def test_factor_inputs_cover_every_ic_factor_the_engine_describes():
    for norm, keys in (("IEC61709", [k for k, r in _TAXONOMY.items() if r["family"] == "ic"]),
                       ("SN29500", [k for k, r in sn.BASE_RATES.items()
                                    if r.edition == sn.EDITIONS["2"]])):
        for key in keys:
            model = factor_models.describe(norm, key)
            for f in model["factors"]:
                assert f["key"] in ic_scope.FACTOR_INPUTS, (norm, key, f["key"])
                assert f["key"] in ic_scope.KNOWN_FACTOR_KEYS
