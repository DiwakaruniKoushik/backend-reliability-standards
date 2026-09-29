"""Feature 9, D2 / D6a: a row's modes from its type, before any lambda."""
from app.services.failure_modes_service import FailureModesService, effective_failure_mode

SVC = FailureModesService()
RES = {"component_class": "resistor", "technology": "metal_film", "subtype": "standard"}
CER = {"component_class": "capacitor", "technology": "ceramic", "subtype": "standard"}
ALU = {"component_class": "capacitor", "technology": "aluminium_electrolytic", "subtype": "non_solid"}
BAT = {"component_class": "energy_device", "technology": "battery", "subtype": "liion"}


def row(**kw):
    base = {"id": "c1", "name": "R1", "valueModel": "10k", "order": 0, "status": "draft",
            "mappingConfirmed": True, "request": {}, "breakdown": None, "partData": {},
            "addedModes": []}
    base.update(kw)
    return base


def view(comp, norm="IEC61709", env="E2"):
    return SVC.view(comp, environment=env, modes_norm=norm)


def test_draft_gets_its_shares_from_the_type_with_no_lambda():
    v = view(row(request={"component": RES}))
    assert v.status == "split" and not v.computed and v.lambda_op is None
    assert [(m.mode, m.percent, m.lambda_mode) for m in v.modes] == [
        ("open_circuit", 40.0, None), ("drift", 60.0, None)]
    assert v.mode_group


def test_a_missing_mode_input_is_needs_input_not_an_error():
    v = view(row(request={"component": CER}))
    assert v.status == "needs_input" and v.modes == []
    assert v.mode_input.key == "ceramic_class" and v.mode_input.value is None


def test_the_stored_mode_input_wins_over_part_data():
    v = view(row(request={"component": CER, "failure_mode": {"ceramic_class": "class1"}},
                 partData={"ceramicClass": {"value": "class2_3", "source": "rule"}}))
    assert v.status == "split" and v.mode_input.value == "class1"
    assert v.mode_input.source == "request"
    assert [m.percent for m in v.modes] == [70.0, 10.0, 20.0]


def test_part_data_fills_a_missing_mode_input_with_its_source():
    v = view(row(request={"component": CER},
                 partData={"ceramicClass": {"value": "class2_3", "source": "ai"}}))
    assert v.status == "split"
    assert (v.mode_input.value, v.mode_input.source) == ("class2_3", "ai")


def test_al_elco_nominal_voltage_comes_from_the_rated_voltage():
    fm, src = effective_failure_mode({"component": ALU},
                                     {"ratedVoltage": {"value": 25.0, "source": "rule"}})
    assert fm == {"nominal_voltage_v": 25.0} and src == {"nominal_voltage_v": "rule"}


def test_only_the_required_key_is_filled_from_part_data():
    fm, _ = effective_failure_mode({"component": CER},
                                   {"ratedVoltage": {"value": 50.0, "source": "rule"},
                                    "ceramicClass": {"value": "class1", "source": "rule"}})
    assert fm == {"ceramic_class": "class1"}


def test_invalid_part_data_mode_value_is_ignored():
    v = view(row(request={"component": CER},
                 partData={"ceramicClass": {"value": "X7R", "source": "ai"}}))
    assert v.status == "needs_input" and v.mode_input.value is None


def test_untabulated_type_and_no_type():
    assert view(row(request={"component": BAT})).status == "not_tabulated"
    assert view(row(request={"source_kind": "voltage"})).status == "no_type"


def test_custom_modes_norm_is_no_split():
    assert view(row(request={"component": RES}), norm="Custom").status == "no_split"


def test_computed_row_returns_its_stored_split_with_lambda():
    bd = {"lambda_op": 10.0, "modes": [
        {"mode": "open_circuit", "label": "Open circuit", "percent": 40.0, "lambda_mode": 4.0},
        {"mode": "drift", "label": "Drift", "percent": 60.0, "lambda_mode": 6.0}],
        "modes_detail": {"status": "computed", "mode_group": "a7_film"}}
    v = view(row(status="computed", request={"component": RES}, breakdown=bd))
    assert v.computed and v.status == "split" and v.lambda_op == 10.0
    assert [m.lambda_mode for m in v.modes] == [4.0, 6.0]


def test_legacy_computed_row_without_status():
    bd = {"lambda_op": 5.0, "modes": [
        {"mode": "open_circuit", "label": "Open circuit", "percent": 100.0, "lambda_mode": 5.0}],
        "modes_detail": {}}
    assert view(row(status="computed", request={"component": RES}, breakdown=bd)).status == "split"
    bd2 = {"lambda_op": 5.0, "modes": [], "modes_detail": {}}
    assert view(row(status="computed", request={"component": BAT}, breakdown=bd2)).status == "not_tabulated"


def test_added_modes_are_listed_on_a_draft_and_marked():
    added = [{"mode": "no_output", "label": "No output", "percent": 5.0}]
    v = view(row(request={"component": RES}, addedModes=added))
    assert [m.mode for m in v.modes] == ["open_circuit", "drift", "no_output"]
    assert v.modes[-1].added and v.modes[-1].lambda_mode is None


def test_computed_row_marks_its_added_modes():
    bd = {"lambda_op": 10.0, "modes": [
        {"mode": "open_circuit", "label": "Open circuit", "percent": 40.0, "lambda_mode": 4.0},
        {"mode": "no_output", "label": "No output", "percent": 5.0, "lambda_mode": 0.5}],
        "modes_detail": {"status": "computed"}}
    v = view(row(status="computed", request={"component": RES}, breakdown=bd,
                 addedModes=[{"mode": "no_output", "label": "No output", "percent": 5.0}]))
    assert [m.added for m in v.modes] == [False, True]
