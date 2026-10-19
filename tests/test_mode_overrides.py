"""Feature batch 13-17, F13 D5/D6 (contracts C1, C2, C4): the mode overlay
algebra, its validation, the legacy addedModes conversion, the modes view and
the draft planner input. Pure: no database."""
from __future__ import annotations

import pytest

from app.models.mode_contract import mode_simulate_as
from app.services.effective_components import effective_components
from app.services.failure_modes_service import FailureModesService
from app.services.mode_overrides import (
    apply_overrides, check_labels_unique, effective_overrides, legacy_added_to_overrides,
    normalise_overrides, overlay_breakdown,
)
from app.services.source_presets import PRESET_NOTE, source_presets

STD = [
    {"mode": "open_circuit", "label": "Open circuit", "percent": 40.0, "lambda_mode": 4.0},
    {"mode": "drift", "label": "Drift", "percent": 60.0, "lambda_mode": 6.0},
]
RES = {"component_class": "resistor", "technology": "metal_film", "subtype": "standard"}
SVC = FailureModesService()


def by_key(modes):
    return {m["mode"]: m for m in modes}


# -- overlay algebra ----------------------------------------------------------

def test_no_overrides_marks_every_mode_standard_with_its_own_percent():
    modes, removed, orphaned = apply_overrides(STD, [], 10.0)
    assert [(m["mode"], m["percent"], m["lambda_mode"], m["source"], m["standard_percent"])
            for m in modes] == [("open_circuit", 40.0, 4.0, "standard", 40.0),
                                ("drift", 60.0, 6.0, "standard", 60.0)]
    assert removed == [] and orphaned == []
    # Default mechanism: the key stays absent, so the mode is simulated as itself.
    assert all("simulate_as" not in m for m in modes)
    assert [mode_simulate_as(m) for m in modes] == ["open_circuit", "drift"]


def test_edit_changes_percent_label_params_note_and_keeps_the_standard_percent():
    o = [{"kind": "edit", "mode": "drift", "percent": 30.0, "label": "Drift (worst)",
          "params": {"pct": [20.0, -20.0]}, "note": "field data"}]
    modes, _, _ = apply_overrides(STD, o, 10.0)
    d = by_key(modes)["drift"]
    assert (d["percent"], d["lambda_mode"], d["label"], d["source"], d["standard_percent"]) == (
        30.0, 3.0, "Drift (worst)", "edited", 60.0)
    assert d["params"] == {"pct": [20.0, -20.0]} and d["note"] == "field data"
    assert "simulate_as" not in d and mode_simulate_as(d) == "drift"


def test_edit_remaps_the_mechanism_or_stops_simulating():
    remap = [{"kind": "edit", "mode": "open_circuit", "simulateAs": "short_circuit"}]
    assert mode_simulate_as(by_key(apply_overrides(STD, remap, 1.0)[0])["open_circuit"]) == (
        "short_circuit")
    off = [{"kind": "edit", "mode": "open_circuit", "simulateAs": None}]
    m = by_key(apply_overrides(STD, off, 1.0)[0])["open_circuit"]
    assert "simulate_as" in m and mode_simulate_as(m) is None


def test_remove_drops_the_mode_and_lists_it_for_restore():
    modes, removed, _ = apply_overrides(
        STD, [{"kind": "remove", "mode": "open_circuit", "note": "not credible"}], 10.0)
    assert [m["mode"] for m in modes] == ["drift"]
    assert removed == [{"mode": "open_circuit", "label": "Open circuit",
                        "standard_percent": 40.0, "note": "not credible"}]


def test_restore_is_deleting_the_remove_override():
    modes, removed, _ = apply_overrides(STD, [], 10.0)
    assert [m["mode"] for m in modes] == ["open_circuit", "drift"] and removed == []


def test_custom_mode_is_appended_not_simulated_by_default():
    o = [{"kind": "custom", "mode": "cm_0a1b2c3d", "label": "Solder crack", "percent": 5.0,
          "description": "thermal cycling"}]
    modes, _, _ = apply_overrides(STD, o, 10.0)
    c = modes[-1]
    assert (c["mode"], c["source"], c["standard_percent"], c["lambda_mode"]) == (
        "cm_0a1b2c3d", "custom", None, 0.5)
    assert c["description"] == "thermal cycling" and mode_simulate_as(c) is None


def test_custom_mode_mapped_to_a_mechanism():
    o = [{"kind": "custom", "mode": "cm_1", "label": "Bridged", "percent": 5.0,
          "simulateAs": "short_circuit"}]
    assert mode_simulate_as(apply_overrides(STD, o, 1.0)[0][-1]) == "short_circuit"


def test_orphaned_edit_and_remove_are_kept_not_applied():
    o = [{"kind": "edit", "mode": "short_circuit", "percent": 10.0},
         {"kind": "remove", "mode": "no_output"},
         {"kind": "custom", "mode": "drift", "label": "dup", "percent": 1.0}]
    modes, removed, orphaned = apply_overrides(STD, o, 10.0)
    assert [m["mode"] for m in modes] == ["open_circuit", "drift"] and removed == []
    assert [(x["mode"], x["kind"]) for x in orphaned] == [
        ("short_circuit", "edit"), ("no_output", "remove"), ("drift", "custom")]


def test_empty_standard_split_means_the_overlay_is_the_whole_list():
    """D4a: Custom modes norm, no type, sources."""
    o = [{"kind": "custom", "mode": "cm_a", "label": "Over-voltage", "percent": 50.0},
         {"kind": "custom", "mode": "cm_b", "label": "Loss", "percent": 50.0}]
    modes, _, _ = apply_overrides([], o, 2.0)
    assert [(m["mode"], m["lambda_mode"]) for m in modes] == [("cm_a", 1.0), ("cm_b", 1.0)]


def test_overlay_breakdown_records_removed_in_modes_detail():
    bd = {"lambda_op": 10.0, "modes": STD, "modes_detail": {"status": "computed"}}
    out = overlay_breakdown(bd, [{"kind": "remove", "mode": "drift"}])
    assert [m["mode"] for m in out["modes"]] == ["open_circuit"]
    assert out["modes_detail"]["removed"][0]["mode"] == "drift"
    assert out["modes_detail"]["status"] == "computed"
    assert bd["modes"] is STD   # input untouched


def test_resplit_after_a_mode_input_change_keeps_the_overlay():
    """D6: the mode-input PUT re-splits the stored lambda and re-applies the
    user's overrides to the NEW standard split."""
    bd = {"lambda_op": 10.0, "modes": [], "modes_detail": {"status": "needs_input"},
          "warnings": []}
    o = [{"kind": "edit", "mode": "short_circuit", "percent": 50.0},
         {"kind": "custom", "mode": "cm_1", "label": "Crack", "percent": 10.0}]
    out = SVC.resplit(bd, {"ceramic_class": "class1"}, environment="E2",
                      modes_norm="IEC61709", component=("capacitor", "ceramic", "standard"),
                      overrides=o)
    modes = by_key(out["modes"])
    assert modes["short_circuit"]["source"] == "edited"
    assert modes["short_circuit"]["lambda_mode"] == pytest.approx(5.0)
    assert modes["cm_1"]["lambda_mode"] == pytest.approx(1.0)
    assert out["modes_detail"]["status"] == "computed" and out["modes_detail"]["removed"] == []


def test_resplit_of_a_typeless_row_keeps_its_stored_standard_modes():
    bd = overlay_breakdown({"lambda_op": 10.0, "modes": STD, "modes_detail": {}},
                           [{"kind": "edit", "mode": "drift", "percent": 10.0, "label": "D"},
                            {"kind": "remove", "mode": "open_circuit"}])
    o = [{"kind": "edit", "mode": "drift", "percent": 20.0},
         {"kind": "custom", "mode": "cm_1", "label": "Crack", "percent": 5.0}]
    out = SVC.resplit(bd, {}, environment="E2", modes_norm="IEC61709", component=None,
                      overrides=o)
    assert [(m["mode"], m["label"], m["percent"], m["source"]) for m in out["modes"]] == [
        ("drift", "D", 20.0, "edited"), ("open_circuit", "Open circuit", 40.0, "standard"),
        ("cm_1", "Crack", 5.0, "custom")]


# -- legacy addedModes (C2, D13) ----------------------------------------------

def test_legacy_added_modes_convert_to_custom_overrides():
    out = legacy_added_to_overrides([
        {"mode": "No output", "label": "No output", "percent": 5.0, "custom": True,
         "description": "d"},
        {"mode": "short_circuit", "label": "Short circuit", "percent": 3.0, "custom": False}])
    assert out[0] == {"kind": "custom", "mode": "No output", "label": "No output",
                      "percent": 5.0, "description": "d"}
    # Added from a standard key: still injected as that key, as before the batch.
    assert out[1]["kind"] == "custom" and out[1]["simulateAs"] == "short_circuit"


def test_effective_overrides_prefers_mode_overrides_over_a_legacy_entry():
    comp = {"modeOverrides": [{"kind": "custom", "mode": "x", "label": "X", "percent": 1.0}],
            "addedModes": [{"mode": "x", "label": "old", "percent": 9.0},
                           {"mode": "y", "label": "Y", "percent": 2.0, "custom": True}]}
    eff = effective_overrides(comp)
    assert [(o["mode"], o["label"]) for o in eff] == [("x", "X"), ("y", "Y")]


def test_legacy_added_mode_on_a_standard_key_the_split_has_is_ignored():
    o = legacy_added_to_overrides([{"mode": "drift", "label": "Drift", "percent": 9.0}])
    modes, _, _ = apply_overrides(STD, o, 10.0)
    assert [m["percent"] for m in modes] == [40.0, 60.0]


# -- validation (D12) ---------------------------------------------------------

def test_normalise_generates_custom_keys_and_drops_nulls():
    out = normalise_overrides([
        {"kind": "custom", "label": " Crack ", "percent": 2},
        {"kind": "edit", "mode": "drift", "percent": 50, "label": None},
        {"kind": "remove", "mode": "open_circuit", "percent": 3, "note": "n"}])
    assert out[0]["mode"].startswith("cm_") and len(out[0]["mode"]) == 11
    assert out[0]["label"] == "Crack" and out[0]["percent"] == 2.0
    assert out[1] == {"kind": "edit", "mode": "drift", "percent": 50.0}
    assert out[2] == {"kind": "remove", "mode": "open_circuit", "note": "n"}


def test_normalise_keeps_simulate_as_absent_vs_null():
    out = normalise_overrides([{"kind": "edit", "mode": "drift", "simulateAs": None},
                               {"kind": "edit", "mode": "open_circuit"}])
    assert "simulateAs" in out[0] and out[0]["simulateAs"] is None
    assert "simulateAs" not in out[1]


@pytest.mark.parametrize("bad, msg", [
    ({"kind": "edit", "mode": "drift", "percent": -1}, "percent must be >= 0"),
    ({"kind": "custom", "label": "  ", "percent": 1}, "needs a label"),
    ({"kind": "custom", "label": "x", "simulateAs": "no_display"}, "not an injectable"),
    ({"kind": "custom", "label": "x", "simulateAs": "made_up"}, "not an injectable"),
    ({"kind": "edit", "mode": "drift", "params": {"pct": "a lot"}}, "valid number"),
    ({"kind": "edit", "mode": "drift", "params": {"pct": float("nan")}}, "must be a number"),
    ({"kind": "edit", "mode": "drift", "params": {"pct": []}}, "empty sweep"),
    ({"kind": "edit", "mode": "drift", "params": {"pct": -150}}, "> -100"),
    ({"kind": "edit", "mode": "drift", "params": {"ohms": 5}}, "has no param 'ohms'"),
    ({"kind": "edit", "mode": "open_circuit", "params": {"pct": 5}}, "it takes none"),
    ({"kind": "edit", "percent": 3}, "must name the standard mode key"),
])
def test_normalise_rejects(bad, msg):
    with pytest.raises(ValueError, match=msg):
        normalise_overrides([bad])


def test_normalise_rejects_two_overrides_on_one_mode():
    with pytest.raises(ValueError, match="named by two overrides"):
        normalise_overrides([{"kind": "edit", "mode": "drift"}, {"kind": "remove", "mode": "drift"}])


def test_simulate_as_may_name_the_modes_own_key_even_when_not_injectable():
    """A legacy 'no_output' added mode converts with simulateAs = its key; the
    editor sends it back unchanged, which must not be a 422."""
    out = normalise_overrides([{"kind": "custom", "mode": "no_output", "label": "No output",
                                "percent": 5, "simulateAs": "no_output"}])
    assert out[0]["simulateAs"] == "no_output"


def test_sweep_params_on_the_chosen_mechanism_are_accepted():
    out = normalise_overrides([{"kind": "custom", "label": "Leak", "percent": 1,
                                "simulateAs": "forward_leakage_current_drift",
                                "params": {"ohms": [1e4, 1e5]}}])
    assert out[0]["params"] == {"ohms": [1e4, 1e5]}


def test_labels_unique_case_insensitive():
    with pytest.raises(ValueError, match="labelled"):
        check_labels_unique([{"label": "Open circuit"}, {"label": "open CIRCUIT "}])
    check_labels_unique([{"label": "A"}, {"label": "B"}])


# -- source presets (F15 P3) --------------------------------------------------

def test_voltage_and_current_presets():
    v = source_presets("voltage")
    assert [(p["mode"], p["label"], p["percent"], p["params"]) for p in v] == [
        ("over_voltage", "Over-voltage", 25.0, {"pct": 20.0}),
        ("under_voltage", "Under-voltage", 25.0, {"pct": -20.0}),
        ("loss_of_supply", "Loss of supply (open)", 30.0, {}),
        ("output_collapse", "Output collapsed to 0", 20.0, {})]
    i = source_presets("current")
    assert [p["label"] for p in i][:2] == ["Over-current", "Under-current"]
    assert all(p["note"] == PRESET_NOTE and p["simulate_as"] == p["mode"] for p in v + i)
    assert source_presets(None) == []


def test_a_picked_preset_validates_as_a_custom_override(monkeypatch):
    """Picking presets writes custom overrides that the PUT accepts. The source
    mechanisms belong to the simulation task; stand-ins are added only when
    they are not in the catalogue yet."""
    from app.engine.injection import recipes

    mechs = dict(recipes.MECHANISMS)
    for key, params in (("over_voltage", {"pct": 20.0}), ("under_voltage", {"pct": -20.0}),
                        ("loss_of_supply", {}), ("output_collapse", {})):
        mechs.setdefault(key, recipes.Mechanism(key, key, "source_scale", params=params))
    monkeypatch.setattr(recipes, "MECHANISMS", mechs)
    picked = [{"kind": "custom", "label": p["label"], "percent": p["percent"],
               "simulateAs": p["simulate_as"], "params": p["params"], "note": p["note"]}
              for p in source_presets("voltage")]
    out = normalise_overrides(picked)
    assert [o["simulateAs"] for o in out] == [
        "over_voltage", "under_voltage", "loss_of_supply", "output_collapse"]
    modes, _, _ = apply_overrides([], out, 2.0)
    assert sum(m["lambda_mode"] for m in modes) == pytest.approx(2.0)


# -- modes view (C4) ----------------------------------------------------------

def row(**kw):
    base = {"id": "c1", "name": "R1", "valueModel": "10k", "order": 0, "status": "draft",
            "mappingConfirmed": True, "request": {}, "breakdown": None, "partData": {},
            "addedModes": [], "modeOverrides": []}
    base.update(kw)
    return base


def test_draft_view_applies_the_overlay_and_lists_removed_and_orphaned():
    o = [{"kind": "edit", "mode": "drift", "percent": 50.0, "note": "n"},
         {"kind": "remove", "mode": "open_circuit"},
         {"kind": "edit", "mode": "short_circuit", "percent": 1.0},
         {"kind": "custom", "mode": "cm_1", "label": "Crack", "percent": 10.0}]
    v = SVC.view(row(request={"component": RES}, modeOverrides=o), environment="E2",
                 modes_norm="IEC61709", analysis_mode="standards")
    assert v.status == "split" and v.analysis_mode == "standards"
    assert [(m.mode, m.source, m.percent, m.removed) for m in v.modes] == [
        ("drift", "edited", 50.0, False), ("cm_1", "custom", 10.0, False),
        ("open_circuit", "standard", 40.0, True)]
    assert v.modes[0].standard_percent == 60.0 and v.modes[0].lambda_mode is None
    assert v.sum_percent == 60.0
    assert [(x.mode, x.kind) for x in v.orphaned] == [("short_circuit", "edit")]
    assert len(v.overrides) == 4 and v.modes[1].added
    assert v.modes[0].simulate_as == "drift" and v.modes[1].simulate_as is None


def test_custom_modes_norm_shows_the_custom_modes():
    """D4a: under the Custom modes norm the status stays no_split, but the
    user's modes are listed (they used to be dropped)."""
    o = [{"kind": "custom", "mode": "cm_1", "label": "Crack", "percent": 100.0}]
    v = SVC.view(row(request={"component": RES}, modeOverrides=o), environment=None,
                 modes_norm="Custom")
    assert v.status == "no_split" and [m.mode for m in v.modes] == ["cm_1"]
    bd = {"lambda_op": 4.0, "modes": [{"mode": "cm_1", "label": "Crack", "percent": 100.0,
                                       "lambda_mode": 4.0, "source": "custom"}],
          "modes_detail": {"status": "no_modes_norm"}}
    vc = SVC.view(row(status="computed", request={"component": RES}, breakdown=bd,
                      modeOverrides=o), environment=None, modes_norm="Custom")
    assert vc.status == "no_split" and vc.lambda_op == 4.0
    assert [(m.mode, m.lambda_mode) for m in vc.modes] == [("cm_1", 4.0)]


def test_no_type_and_needs_input_rows_show_custom_modes():
    o = [{"kind": "custom", "mode": "cm_1", "label": "Crack", "percent": 5.0}]
    assert [m.mode for m in SVC.view(row(modeOverrides=o), environment="E2",
                                     modes_norm="IEC61709").modes] == ["cm_1"]
    cer = {"component_class": "capacitor", "technology": "ceramic", "subtype": "standard"}
    v = SVC.view(row(request={"component": cer}, modeOverrides=o), environment="E2",
                 modes_norm="IEC61709")
    assert v.status == "needs_input" and [m.mode for m in v.modes] == ["cm_1"]


def test_source_row_view_offers_presets_and_defaults_to_external():
    v = SVC.view(row(request={"source_kind": "voltage"}), environment="E2", modes_norm="IEC61709")
    assert v.is_source and v.source_kind == "voltage" and v.source_scope == "external"
    assert [p.mode for p in v.presets][:2] == ["over_voltage", "under_voltage"]
    assert v.modes == []   # offered, never applied
    v2 = SVC.view(row(request={"source_kind": "current"}, sourceScope="item"),
                  environment="E2", modes_norm="IEC61709")
    assert v2.source_scope == "item" and v2.presets[0].label == "Over-current"
    plain = SVC.view(row(request={"component": RES}), environment="E2", modes_norm="IEC61709")
    assert not plain.is_source and plain.source_scope is None and plain.presets == []


def test_computed_view_reads_the_stored_effective_modes():
    bd = overlay_breakdown(
        {"lambda_op": 10.0, "modes": STD, "modes_detail": {"status": "computed"}},
        [{"kind": "remove", "mode": "open_circuit", "note": "n"},
         {"kind": "edit", "mode": "drift", "percent": 100.0, "simulateAs": "open_circuit"}])
    v = SVC.view(row(status="computed", request={"component": RES}, breakdown=bd),
                 environment="E2", modes_norm="IEC61709")
    assert [(m.mode, m.lambda_mode, m.source, m.simulate_as, m.removed) for m in v.modes] == [
        ("drift", 10.0, "edited", "open_circuit", False),
        ("open_circuit", None, "standard", None, True)]
    assert v.sum_percent == 100.0 and v.status == "split"


def test_view_dumps_the_c4_fields_camel_case():
    o = [{"kind": "edit", "mode": "drift", "simulateAs": None}]
    d = SVC.view(row(request={"component": RES}, modeOverrides=o), environment="E2",
                 modes_norm="IEC61709").model_dump(by_alias=True)
    assert {"overrides", "sumPercent", "isSource", "sourceKind", "sourceScope", "orphaned",
            "presets", "analysisMode"} <= set(d)
    assert d["overrides"] == [{"kind": "edit", "mode": "drift", "label": None, "percent": None,
                               "description": None, "simulateAs": None, "params": None,
                               "note": None}]
    drift = [m for m in d["modes"] if m["mode"] == "drift"][0]
    assert drift["simulateAs"] is None and drift["standardPercent"] == 60.0


# -- draft planner input (D6, D4a) --------------------------------------------

def test_effective_components_carries_the_overlay_for_drafts():
    o = [{"kind": "remove", "mode": "open_circuit"},
         {"kind": "custom", "mode": "cm_1", "label": "Bridge", "percent": 5.0,
          "simulateAs": "short_circuit", "params": {}}]
    eff, pending = effective_components([row(request={"component": RES}, modeOverrides=o)],
                                        environment="E2", modes_norm="IEC61709")
    modes = eff[0]["breakdown"]["modes"]
    assert [(m["mode"], m["simulate_as"], m["source"]) for m in modes] == [
        ("drift", "drift", "standard"), ("cm_1", "short_circuit", "custom")]
    assert pending == 2


def test_effective_components_plans_custom_modes_under_the_custom_norm_and_for_sources():
    o = [{"kind": "custom", "mode": "cm_1", "label": "Over-voltage", "percent": 50.0,
          "simulateAs": "drift", "params": {"pct": 20.0}}]
    comps = [row(request={"component": RES}, modeOverrides=o),
             row(id="v1", request={"source_kind": "voltage"}, modeOverrides=o),
             row(id="r2", request={"component": RES})]
    eff, pending = effective_components(comps, environment=None, modes_norm="Custom")
    assert [bool(c.get("breakdown")) for c in eff] == [True, True, False]
    assert eff[1]["breakdown"]["modes"][0]["params"] == {"pct": 20.0}
    assert pending == 2
