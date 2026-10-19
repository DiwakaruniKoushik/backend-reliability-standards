# tests/test_fmeda_batch_sheet.py
"""Feature batch 13-17, the FMEDA sheet without a database: rows built from
effective modes (C1/C6), the conservative sweep roll-up (D14-1), external
source rows (D15-1), the percent-sum warning (D2), the lambda source (F16 O6),
the sync's merge rules (D11) and the exports (D3, O6).

The Mongo-backed, over-HTTP versions of the sync scenarios are in
tests/test_fmeda_batch_sync_api.py.
"""
from __future__ import annotations

import io

import pytest
from openpyxl import load_workbook
from lxml import etree

from app.models.fmeda_sheet import FmedaRow
from app.services.fmeda_ai_service import _prompt
from app.services.fmeda_export import build_fmeda_workbook, mode_changes
from app.services.fmeda_metrics import compute_metrics
from app.services.fmeda_sheet_service import (
    NOT_SIMULATED,
    STALE_PREFIX,
    SUM_WARNING_PREFIX,
    FmedaSheetService,
    apply_rates,
)
from app.services.fmeda_sync import merge_component_rows, mode_configs
from app.services.reqif_export import _guid, build_reqif

EFFECTS = [{"id": "se1", "title": "Loss of output", "description": ""}]


def _comp(cid="c1", name="R1", lam=10.0, modes=None, **extra):
    modes = modes if modes is not None else [
        {"mode": "open_circuit", "label": "Open circuit", "percent": 40.0,
         "lambda_mode": 4.0},
        {"mode": "drift", "label": "Drift", "percent": 60.0, "lambda_mode": 6.0},
    ]
    return {"id": cid, "name": name,
            "breakdown": {"lambda_op": lam, "modes": modes}, **extra}


def _run(*runs):
    return {"id": "run1", "runs": list(runs)}


def _r(label, mode, *, status="ok", detected=True, reasons=None, **extra):
    designator = label.split(":", 1)[0]
    return {"label": label, "designator": designator, "mode": mode,
            "status": status, "detected": detected,
            "reasons": reasons if reasons is not None else
            (["DC shift on v(out): 3.30 -> 3.63"] if detected else []),
            **extra}


# -- C6 row fields ------------------------------------------------------------

def test_rows_carry_the_identity_key_and_the_label_separately():
    modes = [
        {"mode": "drift", "label": "Value drift", "percent": 60.0,
         "lambda_mode": 6.0, "source": "edited", "standard_percent": 60.0,
         "note": "datasheet says so", "description": "slow drift"},
        {"mode": "cm_0a1b2c3d", "label": "Thermal runaway", "percent": 40.0,
         "lambda_mode": 4.0, "source": "custom", "standard_percent": None,
         "simulate_as": "short_circuit"},
    ]
    rows = FmedaSheetService().generate("d", [_comp(modes=modes)], EFFECTS).rows
    drift, custom = rows
    assert (drift.failure_mode_key, drift.failure_mode) == ("drift", "Value drift")
    assert drift.mode_source == "edited"
    assert drift.mode_note == "datasheet says so"
    assert drift.mode_description == "slow drift"
    # absent simulate_as on a standard/edited mode -> its own key (C1)
    assert drift.simulate_as == "drift"
    assert (custom.failure_mode_key, custom.mode_source) == ("cm_0a1b2c3d", "custom")
    assert custom.simulate_as == "short_circuit"
    assert [r.row_number for r in rows] == [1, 2]


def test_a_stored_row_without_a_key_gets_it_from_its_failure_mode():
    legacy = {"id": "r1", "rowNumber": 1, "componentId": "c1",
              "componentName": "R1", "componentFailureRate": 10.0,
              "failureMode": "open_circuit", "failureModeDistribution": 40.0,
              "failureRateFm": 4.0, "systemEffectId": "se1", "simulated": True,
              "localEffect": "DC shift"}
    row = FmedaRow.model_validate(legacy)
    assert row.failure_mode_key == "open_circuit"
    # its evidence was injected as the mode key back then
    assert row.simulate_as == "open_circuit"
    unsimulated = FmedaRow.model_validate({**legacy, "simulated": False,
                                           "localEffect": NOT_SIMULATED})
    assert unsimulated.simulate_as is None


# -- F14 S5 / D14-1: conservative roll-up of sweep variants -----------------

def test_a_swept_mode_is_detected_only_when_every_variant_is():
    run = _run(
        _r("R1:drift#1[pct=20]", "drift", variant=1, variantCount=2,
           variantParams={"pct": 20.0}, simulateAs="drift"),
        _r("R1:drift#2[pct=-20]", "drift", detected=False, variant=2,
           variantCount=2, variantParams={"pct": -20.0}, simulateAs="drift"),
    )
    row = [r for r in FmedaSheetService().generate("d", [_comp()], EFFECTS, run).rows
           if r.failure_mode_key == "drift"][0]
    assert row.simulated is True
    assert row.simulation_detected is False
    assert "not detected at -20% drift" in row.local_effect
    assert "detected at +20% drift" in row.local_effect
    # lambda is not split across variants
    assert row.failure_rate_fm == pytest.approx(6.0)
    texts = [v.text for v in row.variant_results]
    assert texts == ["at +20% drift: detected, DC shift on v(out): 3.30 -> 3.63",
                     "at -20% drift: not detected"]
    assert [v.params for v in row.variant_results] == [{"pct": 20.0}, {"pct": -20.0}]
    assert [v.detected for v in row.variant_results] == [True, False]


def test_every_variant_detected_reads_detected():
    run = _run(*[
        _r(f"R1:drift#{i}[pct={p}]", "drift", variant=i, variantCount=3,
           variantParams={"pct": float(p)})
        for i, p in ((1, 20), (2, -20), (3, 45))])
    row = [r for r in FmedaSheetService().generate("d", [_comp()], EFFECTS, run).rows
           if r.failure_mode_key == "drift"][0]
    assert row.simulation_detected is True
    assert row.local_effect.startswith("detected at every one of 3 variants")
    assert len(row.variant_results) == 3


def test_one_failed_variant_makes_the_mode_not_detected():
    run = _run(
        _r("R1:drift#1[pct=20]", "drift", variant=1, variantCount=2,
           variantParams={"pct": 20.0}),
        _r("R1:drift#2[pct=-20]", "drift", status="failed", detected=False,
           reasons=["timestep too small"], variant=2, variantCount=2,
           variantParams={"pct": -20.0}),
    )
    row = [r for r in FmedaSheetService().generate("d", [_comp()], EFFECTS, run).rows
           if r.failure_mode_key == "drift"][0]
    assert row.simulated is True                  # one variant did run
    assert row.simulation_detected is False       # D14-1
    assert "at -20% drift: no result: timestep too small" in row.local_effect
    assert row.variant_results[1].ok is False
    assert row.variant_results[1].detected is None


def test_variants_roll_up_within_each_pin_of_an_ic_mode():
    """Feature 11 pins share lambda; within one pin the variants roll up."""
    class _T:
        def __init__(self, pin, net):
            self.pin, self.net = pin, net
    comp = _comp(cid="u1", name="XU1", modes=[
        {"mode": "cm_aaaa0000", "label": "Stuck", "percent": 100.0,
         "lambda_mode": 10.0, "source": "custom", "simulate_as": "fixed_to_0"}])
    pin_sets = {("xu1", "cm_aaaa0000"): [_T(0, "a"), _T(1, "b")]}
    run = _run(
        _r("XU1:pin0_cm_aaaa0000#1", "cm_aaaa0000", pin=0, variant=1,
           variantCount=2, simulateAs="fixed_to_0"),
        _r("XU1:pin0_cm_aaaa0000#2", "cm_aaaa0000", pin=0, variant=2,
           variantCount=2, simulateAs="fixed_to_0"),
        _r("XU1:pin1_cm_aaaa0000#1", "cm_aaaa0000", pin=1, variant=1,
           variantCount=2, simulateAs="fixed_to_0"),
        _r("XU1:pin1_cm_aaaa0000#2", "cm_aaaa0000", pin=1, detected=False,
           variant=2, variantCount=2, simulateAs="fixed_to_0"),
    )
    rows = FmedaSheetService().generate("d", [comp], EFFECTS, run, pin_sets).rows
    by_pin = {r.pin: r for r in rows}
    assert by_pin[0].simulation_detected is True
    assert by_pin[1].simulation_detected is False
    assert by_pin[0].failure_rate_fm == pytest.approx(5.0)
    assert by_pin[0].stale is False                # mechanism matches


def test_a_single_run_keeps_the_feature_12_drift_wording():
    run = _run(_r("R1:drift[pct=-20]", "drift"))
    row = [r for r in FmedaSheetService().generate("d", [_comp()], EFFECTS, run).rows
           if r.failure_mode_key == "drift"][0]
    assert row.local_effect == "at -20% drift: DC shift on v(out): 3.30 -> 3.63"
    assert row.variant_results == []


def test_a_source_fault_names_the_applied_change():
    comp = _comp(cid="v1", name="V1", modes=[
        {"mode": "cm_00000001", "label": "Over-voltage", "percent": 100.0,
         "lambda_mode": 1.0, "source": "custom", "simulate_as": "over_voltage"}],
        request={"source_kind": "voltage"}, sourceScope="item")
    run = _run(_r("V1:cm_00000001[pct=20]", "cm_00000001", simulateAs="over_voltage"))
    row = FmedaSheetService().generate("d", [comp], EFFECTS, run).rows[0]
    assert row.local_effect.startswith("at +20% over-voltage: ")


def test_evidence_from_another_mechanism_is_stale_at_generation():
    """The mode was remapped after the campaign ran it."""
    modes = [{"mode": "drift", "label": "Drift", "percent": 100.0,
              "lambda_mode": 10.0, "source": "edited", "simulate_as": "open_circuit"}]
    run = _run(_r("R1:drift[pct=50]", "drift", simulateAs="drift"))
    row = FmedaSheetService().generate("d", [_comp(modes=modes)], EFFECTS, run).rows[0]
    assert row.stale is True
    assert row.local_effect.startswith(STALE_PREFIX)
    assert row.simulate_as == "drift"          # what the evidence was made with


# -- F15 D15-1: external sources ----------------------------------------------

def _source(scope):
    return _comp(cid="v1", name="V1", lam=5.0, modes=[
        {"mode": "cm_00000001", "label": "Over-voltage", "percent": 50.0,
         "lambda_mode": 2.5, "source": "custom"},
        {"mode": "cm_00000002", "label": "Loss of supply", "percent": 50.0,
         "lambda_mode": 2.5, "source": "custom"}],
        request={"source_kind": "voltage"}, sourceScope=scope)


@pytest.mark.parametrize("scope", [None, "external"])
def test_an_external_source_has_zero_rate_rows_marked_external(scope):
    rows = FmedaSheetService().generate("d", [_source(scope)], EFFECTS).rows
    assert len(rows) == 2
    assert all(r.external and r.failure_rate_fm == 0.0
               and r.component_failure_rate == 0.0 for r in rows)


def test_an_item_source_counts_like_any_part():
    rows = FmedaSheetService().generate("d", [_source("item")], EFFECTS).rows
    assert not any(r.external for r in rows)
    assert sum(r.failure_rate_fm for r in rows) == pytest.approx(5.0)


def test_source_scope_is_ignored_on_a_non_source_row():
    rows = FmedaSheetService().generate(
        "d", [_comp(sourceScope="external")], EFFECTS).rows
    assert not any(r.external for r in rows)


def test_external_rows_are_left_out_of_every_metric():
    service = FmedaSheetService()
    with_ext = service.generate("d", [_comp(), _source(None)], EFFECTS)
    without = service.generate("d", [_comp()], EFFECTS)
    # an external row carrying a rate (a hand-edited stored row) must still
    # not count: the exclusion is on the flag, not on the value being 0.
    for r in with_ext.rows:
        if r.external:
            r.failure_rate_fm = 99.0
    apply_rates(with_ext)
    apply_rates(without)
    m_with = compute_metrics(with_ext.model_dump(by_alias=True)["rows"], EFFECTS)
    m_without = compute_metrics(without.model_dump(by_alias=True)["rows"], EFFECTS)
    assert m_with["systemEffectMetrics"] == m_without["systemEffectMetrics"]
    assert m_with["externalRows"] == {"count": 2, "componentIds": ["v1"]}
    assert m_with["incompleteRows"]["count"] == 0
    assert m_with["orphanedRows"]["count"] == 0


def test_an_external_source_without_modes_is_not_a_gap():
    src = _source(None)
    src["breakdown"]["modes"] = []
    sheet = FmedaSheetService().generate("d", [_comp(), src], EFFECTS)
    placeholder = [r for r in sheet.rows if r.component_id == "v1"]
    assert placeholder and all(r.incomplete and r.external for r in placeholder)
    assert not any("V1" in w for w in sheet.warnings)
    metrics = compute_metrics(sheet.model_dump(by_alias=True)["rows"], EFFECTS)
    assert metrics["incompleteRows"]["count"] == 0


# -- F13 D2: the percent-sum warning ------------------------------------------

def test_the_sheet_names_every_component_whose_sum_is_not_100():
    off = _comp(cid="c2", name="R2", modes=[
        {"mode": "open_circuit", "label": "Open", "percent": 40.0, "lambda_mode": 4.0},
        {"mode": "drift", "label": "Drift", "percent": 50.0, "lambda_mode": 5.0}])
    over = _comp(cid="c3", name="R3", modes=[
        {"mode": "open_circuit", "label": "Open", "percent": 70.0, "lambda_mode": 7.0},
        {"mode": "drift", "label": "Drift", "percent": 50.005, "lambda_mode": 5.0}])
    near = _comp(cid="c4", name="R4", modes=[
        {"mode": "open_circuit", "label": "Open", "percent": 40.004, "lambda_mode": 4.0},
        {"mode": "drift", "label": "Drift", "percent": 60.0, "lambda_mode": 6.0}])
    sheet = FmedaSheetService().generate("d", [_comp(), off, over, near], EFFECTS)
    sums = [w for w in sheet.warnings if w.startswith(SUM_WARNING_PREFIX)]
    assert len(sums) == 1
    assert "R2 (90%)" in sums[0] and "R3 (120%)" in sums[0]
    assert "R1" not in sums[0] and "R4" not in sums[0]   # 100, and within 0.01


def test_no_sum_warning_when_every_sum_is_100():
    sheet = FmedaSheetService().generate("d", [_comp()], EFFECTS)
    assert not any(w.startswith(SUM_WARNING_PREFIX) for w in sheet.warnings)


# -- F16 O6: lambda source ----------------------------------------------------

def test_an_overridden_lambda_is_marked_on_every_row():
    comp = _comp()
    comp["breakdown"]["overrides"] = {
        "pi_T": {"value": 3.2, "computed": 2.71, "note": None},
        "lambda_ref": {"value": 4.0, "computed": None, "note": "datasheet"}}
    rows = FmedaSheetService().generate("d", [comp], EFFECTS).rows
    assert all(r.lambda_source == "overridden" for r in rows)
    assert rows[0].lambda_overrides == ["lambda_ref", "pi_T"]
    plain = FmedaSheetService().generate("d", [_comp()], EFFECTS).rows
    assert all(r.lambda_source == "calculated" and r.lambda_overrides == []
               for r in plain)


# -- F13 D11: the sync's merge rules -----------------------------------------

def _generated(comp, run=None):
    return FmedaSheetService().generate("d", [comp], EFFECTS, run).rows


def test_merge_rerates_and_renames_in_place_keeping_judgements():
    stored = _generated(_comp())
    for r in stored:
        r.residual_safety_violation = False
        r.residual_source = "user"
        r.latent_coverage = "High"
    edited = _comp(modes=[
        {"mode": "open_circuit", "label": "Open circuit", "percent": 40.0,
         "lambda_mode": 4.0},
        {"mode": "drift", "label": "Value drift", "percent": 50.0,
         "lambda_mode": 5.0, "source": "edited", "note": "measured"}])
    block, new = merge_component_rows(
        stored, _generated(edited), mode_configs(edited), {"se1"})
    assert new == []
    assert [r.id for r in block] == [r.id for r in stored]
    drift = block[1]
    assert drift.failure_mode == "Value drift"
    assert drift.failure_rate_fm == pytest.approx(5.0)
    assert drift.failure_mode_distribution == pytest.approx(50.0)
    assert drift.mode_source == "edited" and drift.mode_note == "measured"
    assert drift.residual_safety_violation is False
    assert drift.residual_source == "user"
    assert drift.latent_coverage == "High"


def test_merge_drops_removed_modes_and_adds_new_ones():
    stored = _generated(_comp())
    changed = _comp(modes=[
        {"mode": "drift", "label": "Drift", "percent": 60.0, "lambda_mode": 6.0},
        {"mode": "cm_12345678", "label": "Cracked", "percent": 40.0,
         "lambda_mode": 4.0, "source": "custom"}])
    block, new = merge_component_rows(
        stored, _generated(changed), mode_configs(changed), {"se1"})
    assert [r.failure_mode_key for r in block] == ["drift", "cm_12345678"]
    assert block[0].id == stored[1].id
    assert [r.failure_mode_key for r in new] == ["cm_12345678"]


def test_removing_every_mode_leaves_placeholders_and_adding_one_replaces_them():
    stored = _generated(_comp())
    empty = _comp(modes=[])
    block, new = merge_component_rows(
        stored, _generated(empty), mode_configs(empty), {"se1"})
    assert len(block) == 1 and block[0].incomplete and new == []
    back = _comp(modes=[{"mode": "cm_12345678", "label": "Cracked",
                         "percent": 100.0, "lambda_mode": 10.0, "source": "custom"}])
    block2, new2 = merge_component_rows(
        block, _generated(back), mode_configs(back), {"se1"})
    assert not any(r.incomplete for r in block2)
    assert [r.failure_mode_key for r in new2] == ["cm_12345678"]


def test_a_simulated_row_turns_stale_on_remap_and_back_on_revert():
    run = _run(_r("R1:drift[pct=50]", "drift"))
    stored = _generated(_comp(), run)
    drift = stored[1]
    original = drift.local_effect
    assert drift.simulated and not drift.stale

    remapped = _comp(modes=[
        {"mode": "open_circuit", "label": "Open circuit", "percent": 40.0,
         "lambda_mode": 4.0},
        {"mode": "drift", "label": "Drift", "percent": 60.0, "lambda_mode": 6.0,
         "source": "edited", "params": {"pct": [-20.0, 20.0]}}])
    block, _ = merge_component_rows(
        stored, _generated(remapped), mode_configs(remapped), {"se1"})
    assert block[1].stale is True
    assert block[1].local_effect == STALE_PREFIX + original
    assert block[1].simulated is True        # the evidence is kept, flagged
    assert block[0].stale is False           # open circuit was not touched

    block2, _ = merge_component_rows(
        block, _generated(_comp(), run), mode_configs(_comp()), {"se1"})
    assert block2[1].stale is False
    assert block2[1].local_effect == original


def test_a_row_without_evidence_just_follows_the_mapping():
    stored = _generated(_comp())
    remapped = _comp(modes=[
        {"mode": "open_circuit", "label": "Open circuit", "percent": 40.0,
         "lambda_mode": 4.0, "source": "edited", "simulate_as": None},
        {"mode": "drift", "label": "Drift", "percent": 60.0, "lambda_mode": 6.0}])
    block, _ = merge_component_rows(
        stored, _generated(remapped), mode_configs(remapped), {"se1"})
    assert block[0].stale is False
    assert block[0].simulate_as is None
    assert block[0].local_effect == NOT_SIMULATED


def test_no_new_rows_under_a_deleted_effect():
    effects = EFFECTS + [{"id": "gone", "title": "Deleted effect"}]
    stored = FmedaSheetService().generate("d", [_comp()], effects).rows
    changed = _comp(modes=_comp()["breakdown"]["modes"] + [
        {"mode": "cm_12345678", "label": "Cracked", "percent": 0.0,
         "lambda_mode": 0.0, "source": "custom"}])
    wanted = FmedaSheetService().generate("d", [changed], effects).rows
    block, new = merge_component_rows(stored, wanted, mode_configs(changed), {"se1"})
    # the stored rows under the deleted effect are kept and refreshed ...
    assert sum(1 for r in block if r.system_effect_id == "gone") == 2
    # ... but the new mode only gets a row under the live effect
    assert [(r.failure_mode_key, r.system_effect_id) for r in new] == [
        ("cm_12345678", "se1")]


# -- exports and the assistant ------------------------------------------------

def _row(**over) -> FmedaRow:
    base = dict(id="r1", rowNumber=1, componentId="c1", componentName="R1",
                componentFailureRate=10.0, failureMode="Open",
                failureModeDistribution=50.0, failureRateFm=5.0,
                systemEffectId="se1", systemEffectTitle="Loss of output")
    base.update(over)
    return FmedaRow(**base)


def _workbook(rows, changes=None):
    effects = {"systemEffects": EFFECTS, "safetyMeasures": []}
    metrics = compute_metrics([r.model_dump(by_alias=True) for r in rows], EFFECTS)
    return load_workbook(io.BytesIO(
        build_fmeda_workbook(rows, effects, metrics, changes)))


def _column(ws, header):
    for cell in ws[1]:
        if cell.value == header:
            return [c.value for c in ws[cell.column_letter][1:]]
    raise AssertionError(f"no column {header!r}")


def test_excel_has_lambda_source_mode_note_and_scope_columns():
    rows = [
        _row(id="r1", lambdaSource="overridden",
             lambdaOverrides=["lambda_ref", "pi_T"], modeSource="edited",
             modeNote="datasheet value"),
        _row(id="r2", rowNumber=2),
        _row(id="r3", rowNumber=3, external=True, failureRateFm=0.0),
    ]
    ws = _workbook(rows)["FMEDA"]
    assert _column(ws, "λ Source") == [
        "overridden: λ_ref, π_T", "calculated", "calculated"]
    assert _column(ws, "Mode Note") == ["datasheet value", None, None]
    assert _column(ws, "Mode Source") == ["edited", "standard", "standard"]
    assert _column(ws, "Scope") == [None, None, "external supply, robustness evidence"]
    # the established columns keep their letters
    assert [ws[f"{c}1"].value for c in "ABCDEFG"] == [
        "Row #", "Component", "λ (FIT)", "Failure Mode", "Pin", "α (%)", "λ×α (FIT)"]


def test_excel_lists_edited_custom_and_removed_modes_with_their_notes():
    comp = _comp(modes=[
        {"mode": "drift", "label": "Drift", "percent": 50.0, "lambda_mode": 5.0,
         "source": "edited", "standard_percent": 60.0, "note": "measured"},
        {"mode": "cm_12345678", "label": "Cracked", "percent": 10.0,
         "lambda_mode": 1.0, "source": "custom"}])
    comp["breakdown"]["modes_detail"] = {"removed": [
        {"mode": "open_circuit", "label": "Open circuit",
         "standard_percent": 40.0, "note": "cannot open: potted"}]}
    changes = mode_changes([comp, _comp(cid="c2", name="R2")])
    wb = _workbook([_row()], changes)
    assert wb.sheetnames == ["FMEDA", "Metrics", "Mode Changes"]
    ws = wb["Mode Changes"]
    assert _column(ws, "Change") == ["edited", "custom", "removed"]
    assert _column(ws, "Note") == ["measured", None, "cannot open: potted"]
    assert _column(ws, "Component") == ["R1", "R1", "R1"]


def test_excel_metrics_footer_counts_external_rows():
    ws = _workbook([_row(), _row(id="r2", external=True)])["Metrics"]
    labels = [c.value for c in ws["A"]]
    row = labels.index("External Supply Rows (count, not in metrics)") + 1
    assert ws[f"B{row}"].value == 1


def test_reqif_ids_key_on_the_mode_key_and_the_title_shows_the_label():
    renamed = _row(failureMode="Value drift", failureModeKey="drift",
                   modeSource="edited", modeNote="measured",
                   residualSafetyMeasureId="sm1",
                   residualSafetyMeasureName="Window comparator")
    xml = build_reqif([renamed], [{"id": "sm1", "name": "Window comparator"}])
    root = etree.fromstring(xml)
    ns = {"r": "http://www.omg.org/spec/ReqIF/20110401/reqif.xsd"}
    fm = root.find(".//r:SPEC-OBJECT", ns)
    assert fm.get("IDENTIFIER") == _guid("fm", "R1", "drift")
    values = [v.get("THE-VALUE") for v in fm.findall(".//r:ATTRIBUTE-VALUE-STRING", ns)]
    assert values[0] == "R1: Value drift"
    assert "Note: measured" in values[1] and "Source: edited" in values[1]


def test_reqif_of_an_untouched_legacy_row_is_unchanged():
    legacy = _row(failureMode="open_circuit")
    root = etree.fromstring(build_reqif([legacy], []))
    ns = {"r": "http://www.omg.org/spec/ReqIF/20110401/reqif.xsd"}
    fm = root.find(".//r:SPEC-OBJECT", ns)
    assert fm.get("IDENTIFIER") == _guid("fm", "R1", "open_circuit")
    values = [v.get("THE-VALUE") for v in fm.findall(".//r:ATTRIBUTE-VALUE-STRING", ns)]
    assert values == ["R1: open_circuit", ""]


def test_the_assistant_sees_the_label_and_the_description():
    prompt = _prompt(_row(failureMode="Thermal runaway",
                          modeDescription="element overheats"), [])
    assert "FAILURE MODE   Thermal runaway" in prompt
    assert "DESCRIPTION    element overheats" in prompt
    assert "DESCRIPTION" not in _prompt(_row(), [])
