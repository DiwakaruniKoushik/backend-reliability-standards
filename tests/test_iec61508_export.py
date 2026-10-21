# tests/test_iec61508_export.py
"""Feature 19 -- the IEC 61508 Excel and ReqIF exports
(app/services/fmeda_export.py, app/services/reqif_export.py).

Pure, like tests/test_fmeda_export.py: the builders take assembled data, the
workbook is re-opened with openpyxl and the ReqIF round-tripped through the
`reqif` library. The metrics come from the real iec61508.compute_metrics()
where the numbers matter end to end, and from a hand-built Iec61508Metrics
dict where a specific display rule is under test (truncation, "not set",
unreachable). The ISO 26262 outputs are pinned so the feature cannot move
them.
"""
from __future__ import annotations

import hashlib
import io

import pytest
from openpyxl import load_workbook

from app.models.fmeda_sheet import FmedaRow
from app.services import iec61508
from app.services.fmeda_export import _truncated_percent, build_fmeda_workbook
from app.services.fmeda_metrics import compute_metrics
from app.services.reqif_export import build_reqif

EFFECTS = {"systemEffects": [{"id": "se1", "title": "Loss of trip"},
                             {"id": "se2", "title": "Spurious trip"}],
           "safetyMeasures": [{"id": "sm1", "name": "Window comparator",
                               "description": "range check"},
                              {"id": "sm2", "name": "Watchdog",
                               "description": ""}]}

INPUTS = {"elementType": "B", "hft": 0, "targetSil": 2}

HEADERS_61508 = [
    "Row #", "Component", "λ (FIT)", "Failure Mode", "Pin", "α (%)",
    "λ×α (FIT)", "λ Source", "Mode Source", "Mode Note", "Scope",
    "Local Effect", "Simulated", "Sim. Detected", "System Effect",
    "Safe/Dangerous", "Rationale", "Judgement Source", "Safety Measure", "DC",
    "λ_DD (FIT)", "λ_DU (FIT)", "λ_S (FIT)", "Counted in SFF", "Status",
    "Recommended Action",
]

HEADERS_26262 = [
    "Row #", "Component", "λ (FIT)", "Failure Mode", "Pin", "α (%)",
    "λ×α (FIT)", "λ Source", "Mode Source", "Mode Note", "Scope",
    "Local Effect", "Simulated", "Sim. Detected", "System Effect",
    "Residual Safety Violation", "Residual Coverage", "Residual Measure",
    "Residual Rationale", "Residual Source", "Residual FIT",
    "Latent Safety Violation", "Latent Coverage", "Latent Measure",
    "Latent FIT", "DPF Detected (FIT)", "Status", "Recommended Action",
]


def _row(**over) -> FmedaRow:
    base = dict(
        id="r1", rowNumber=1, componentId="c1", componentName="R1",
        componentFailureRate=2.0, failureMode="Open", failureModeKey="Open",
        failureModeDistribution=40.0, failureRateFm=0.8,
        systemEffectId="se1", systemEffectTitle="Loss of trip",
    )
    base.update(over)
    row = FmedaRow(**base)
    # The lambdas as apply_rates stores them, from the same helper.
    if not row.incomplete:
        row.lambda_s, row.lambda_dd, row.lambda_du = iec61508.rates(
            row.failure_rate_fm, row.failure_class, row.residual_coverage)
    return row


def _sheet() -> list[FmedaRow]:
    """The planning doc's sketch, plus one of each excluded kind:
      r1 R1 Open   dangerous, Window comparator High  -> DD .792, DU .008
      r2 R1 Short  safe (a stored measure that must print N/A) -> S 1.2
      r3 C3 Open   dangerous, no measure              -> DD 0, DU 1.0
      r4 C3 Open   on se2: same mode as r3, safe      -> not counted, see row 3
      r5 U1 Drift  noEffect                           -> all N/A, out of SFF
      r6 placeholder (incomplete)
      r7 external supply
    """
    return [
        _row(failureClass="dangerous", residualSafetyMeasureId="sm1",
             residualSafetyMeasureName="Window comparator",
             residualCoverage="High", residualRationale="Loses the trip."),
        _row(id="r2", rowNumber=2, failureMode="Short", failureModeKey="Short",
             failureModeDistribution=60.0, failureRateFm=1.2,
             failureClass="safe", residualSafetyMeasureId="sm1",
             residualSafetyMeasureName="Window comparator",
             residualCoverage="High", status="Completed"),
        _row(id="r3", rowNumber=3, componentId="c3", componentName="C3",
             componentFailureRate=1.0, failureModeDistribution=100.0,
             failureRateFm=1.0, failureClass="dangerous",
             recommendedAction="Add a measure"),
        _row(id="r4", rowNumber=4, componentId="c3", componentName="C3",
             componentFailureRate=1.0, failureModeDistribution=100.0,
             failureRateFm=1.0, failureClass="safe",
             systemEffectId="se2", systemEffectTitle="Spurious trip"),
        _row(id="r5", rowNumber=5, componentId="c5", componentName="U1",
             failureMode="Drift", failureModeKey="Drift", failureRateFm=0.5,
             failureClass="noEffect", residualSafetyMeasureId="sm2",
             residualSafetyMeasureName="Watchdog", residualCoverage="Low"),
        _row(id="r6", rowNumber=6, componentId="c6", componentName="Q1",
             failureMode="", failureModeKey="", failureModeDistribution=0.0,
             failureRateFm=0.0, incomplete=True),
        _row(id="r7", rowNumber=7, componentId="c7", componentName="Bench supply",
             failureRateFm=3.0, failureClass="dangerous", external=True),
    ]


def _metrics(rows, inputs=INPUTS):
    return iec61508.compute_metrics([r.model_dump(by_alias=True) for r in rows],
                                    EFFECTS["systemEffects"], inputs)


def _workbook(rows, metrics):
    return load_workbook(io.BytesIO(build_fmeda_workbook(
        rows, EFFECTS, None, standard="IEC61508", iec61508_metrics=metrics)))


def _cells(ws) -> dict[str, list]:
    """header -> column values (data rows only), for the FMEDA sheet."""
    header = [c.value for c in ws[1]]
    return {h: [ws.cell(row=i, column=j + 1).value for i in range(2, ws.max_row + 1)]
            for j, h in enumerate(header)}


def _metric_values(ws) -> dict[str, object]:
    """label -> value for the 61508 Metrics sheet (first value wins)."""
    out: dict[str, object] = {}
    for label, value in ws.iter_rows(min_row=2, max_col=2, values_only=True):
        if label is not None and label not in out:
            out[label] = value
    return out


# ------------------------------------------------------------ FMEDA sheet --

def test_61508_fmeda_headers_in_order():
    rows = _sheet()
    wb = _workbook(rows, _metrics(rows))
    assert wb.sheetnames == ["FMEDA", "Metrics"]
    ws = wb["FMEDA"]
    assert [c.value for c in ws[1]] == HEADERS_61508
    assert ws.freeze_panes == "A2"


def test_61508_fmeda_cells_class_dc_measure_and_na():
    rows = _sheet()
    col = _cells(_workbook(rows, _metrics(rows))["FMEDA"])

    assert col["Safe/Dangerous"][:5] == ["Dangerous", "Safe", "Dangerous", "Safe",
                                         "No effect"]
    assert col["Rationale"][0] == "Loses the trip."
    # Measure and DC: kept on dangerous rows, N/A on safe and no-effect rows
    # even though r2 and r5 still store a measure (D19-4).
    assert col["Safety Measure"][:5] == ["Window comparator", "N/A", "(none)",
                                         "N/A", "N/A"]
    assert col["DC"][:5] == ["High (99 %)", "N/A", "None (0 %)", "N/A", "N/A"]

    assert col["λ_DD (FIT)"][0] == pytest.approx(0.792)
    assert col["λ_DU (FIT)"][0] == pytest.approx(0.008)
    assert col["λ_S (FIT)"][0] == "N/A"
    assert col["λ_DD (FIT)"][1] == "N/A" and col["λ_DU (FIT)"][1] == "N/A"
    assert col["λ_S (FIT)"][1] == pytest.approx(1.2)
    # A dangerous row with no measure has REAL zeros, not N/A.
    assert col["λ_DD (FIT)"][2] == 0 and col["λ_DU (FIT)"][2] == pytest.approx(1.0)
    assert [col[h][4] for h in ("λ_DD (FIT)", "λ_DU (FIT)", "λ_S (FIT)")] == ["N/A"] * 3

    # The placeholder row's rate columns are blank, not N/A and not 0.
    assert [col[h][5] for h in ("λ_DD (FIT)", "λ_DU (FIT)", "λ_S (FIT)")] == [None] * 3
    assert col["Safe/Dangerous"][5] is None

    assert col["Status"][1] == "Completed"
    assert col["Recommended Action"][2] == "Add a measure"


def test_61508_counted_in_sff_marker():
    rows = _sheet()
    col = _cells(_workbook(rows, _metrics(rows))["FMEDA"])
    assert col["Counted in SFF"] == [
        "Yes", "Yes", "Yes", "No - see row 3", "No - no effect", None,
        "No - external"]


def test_counted_marker_ignores_a_stale_stored_flag():
    """sffExcludedBy is re-derived like compute_metrics does, so a stale
    stored flag cannot make the sheet disagree with the Metrics sheet."""
    rows = _sheet()
    rows[0].sff_excluded_by = "r2"
    col = _cells(_workbook(rows, _metrics(rows))["FMEDA"])
    assert col["Counted in SFF"][0] == "Yes"


def test_orphaned_row_is_marked_not_counted():
    rows = [_row(failureClass="dangerous", systemEffectId="gone")]
    col = _cells(_workbook(rows, _metrics(rows))["FMEDA"])
    assert col["Counted in SFF"] == ["No - orphaned row"]


def test_unclassified_row_reads_as_dangerous():
    rows = [_row()]                       # failureClass None
    col = _cells(_workbook(rows, _metrics(rows))["FMEDA"])
    assert col["Safe/Dangerous"] == ["Dangerous (not classified)"]
    assert col["DC"] == ["None (0 %)"]


def test_61508_workbook_has_no_26262_vocabulary():
    rows = _sheet()
    wb = _workbook(rows, _metrics(rows))
    text = " | ".join(str(c.value) for ws in wb.worksheets for r in ws.iter_rows()
                      for c in r if c.value is not None)
    for word in ("Latent", "SPFM", "LFM", "PMHF", "Residual", "DPF", "ASIL"):
        assert word not in text, word


def test_61508_workbook_requires_its_metrics():
    with pytest.raises(ValueError):
        build_fmeda_workbook(_sheet(), EFFECTS, None, standard="IEC61508")


# ---------------------------------------------------------- Metrics sheet --

def test_61508_metrics_sheet_values():
    rows = _sheet()
    ws = _workbook(rows, _metrics(rows))["Metrics"]
    assert [ws["A1"].value, ws["B1"].value] == ["Parameter", "Value"]
    v = _metric_values(ws)
    assert v["Element type"] == "Type B"
    assert v["Hardware fault tolerance (HFT)"] == 0
    assert v["Target SIL"] == "SIL 2"
    # Counted: r1, r2, r3. S 1.2, DD .792, DU .008 + 1.0.
    assert v["Σλ_S (FIT)"] == pytest.approx(1.2)
    assert v["Σλ_DD (FIT)"] == pytest.approx(0.792)
    assert v["Σλ_DU (FIT)"] == pytest.approx(1.008)
    assert v["SFF"] == "66.4 %"                      # 1.992 / 3.0
    assert v["SFF band"] == "60 % - < 90 %"
    assert v["Max SIL (architectural constraints)"] == "SIL 1"
    assert v["Verdict"] == "Does not meet target SIL 2"
    assert v["Required SFF for the target"] == ">= 90.0 %"
    assert v["λ_DU budget (FIT)"] == pytest.approx(0.3)
    assert v["Counted rows"] == 3
    assert v["Not counted rows (represented by another row of the same mode)"] == 1
    assert v["No-effect rows (count, not in SFF)"] == 1
    assert v["No-effect rows (Failure Rate, FIT)"] == pytest.approx(0.5)
    assert v["External Supply Rows (count, not in metrics)"] == 1
    assert v["Incomplete Rows (count)"] == 1
    assert v["Orphaned Rows (count)"] == 0
    assert "Table 3 (type B element)" in v["Max SIL from"]


def test_61508_metrics_sheet_before_inputs_are_set():
    rows = _sheet()
    v = _metric_values(_workbook(rows, _metrics(rows, inputs=None))["Metrics"])
    assert v["System parameters"] == "System parameters not set"
    assert "Element type" not in v
    # The SFF is still shown; everything that needs the inputs says so.
    assert v["SFF"] == "66.4 %"
    for label in ("Max SIL (architectural constraints)", "Verdict",
                  "Required SFF for the target", "λ_DU budget (FIT)"):
        assert v[label] == "System parameters not set", label
    assert "Table 2 (type A) or Table 3 (type B)" in v["Max SIL from"]


def _hand_metrics(**over) -> dict:
    """A hand-built Iec61508Metrics block (types/fmedaSheet.ts)."""
    base = {
        "standard": "IEC61508", "inputs": {"elementType": "A", "hft": 1, "targetSil": 3},
        "bands": list(iec61508.BANDS), "silTable": iec61508.SIL_TABLE,
        "sumS": 1.0, "sumDD": 7.996, "sumDU": 1.004, "sff": 0.8996, "band": 1,
        "maxSil": 3, "targetSil": 3, "meetsTarget": True, "requiredSff": 0.6,
        "targetReachable": True, "hftNeeded": None, "duBudget": 4.0,
        "topDuContributors": [], "countedRows": 2, "notCountedRows": 0,
        "noEffectRows": {"count": 0, "failureRate": 0.0},
        "orphanedRows": {"count": 0, "failureRate": 0.0},
        "incompleteRows": {"count": 0, "componentIds": []},
        "externalRows": {"count": 0, "componentIds": []},
    }
    base.update(over)
    return base


def test_sff_is_truncated_not_rounded():
    v = _metric_values(_workbook([_row()], _hand_metrics())["Metrics"])
    assert v["SFF"] == "89.9 %"                       # 89.96 %, never "90.0 %"
    assert v["SFF band"] == "60 % - < 90 %"
    assert v["Max SIL (architectural constraints)"] == "SIL 3"
    assert v["Verdict"] == "Meets target SIL 3"
    assert v["Required SFF for the target"] == ">= 60.0 %"
    assert "Table 2 (type A element)" in v["Max SIL from"]


@pytest.mark.parametrize("ratio, shown", [
    (0.8996, "89.9 %"), (0.9, "90.0 %"), (0.98999, "98.9 %"), (0.99, "99.0 %"),
    (0.57, "57.0 %"), (0.599999, "59.9 %"), (1.0, "100.0 %"), (0.0, "0.0 %"),
])
def test_truncated_percent(ratio, shown):
    assert _truncated_percent(ratio) == shown


def test_not_allowed_no_data_and_unreachable():
    v = _metric_values(_workbook([_row()], _hand_metrics(
        inputs={"elementType": "B", "hft": 0, "targetSil": 4}, targetSil=4,
        maxSil=0, sff=0.5, band=0, meetsTarget=False, requiredSff=None,
        targetReachable=False, hftNeeded=1, duBudget=None))["Metrics"])
    assert v["Max SIL (architectural constraints)"] == "Not allowed"
    assert v["Verdict"] == "Not met: SIL 4 is not reachable at HFT 0"
    assert v["Required SFF for the target"] == "Not reachable at HFT 0 (needs HFT 1)"
    assert v["λ_DU budget (FIT)"] == "N/A"

    v = _metric_values(_workbook([_row()], _hand_metrics(
        sff=None, band=None, maxSil=None, meetsTarget=None, sumS=0.0,
        sumDD=0.0, sumDU=0.0, duBudget=0.0))["Metrics"])
    assert v["SFF"] == "No data" and v["SFF band"] == "No data"
    assert v["Max SIL (architectural constraints)"] == "No data"
    assert v["Verdict"] == "No data"


# ------------------------------------------------------------------- ReqIF --

def _content(xml: bytes):
    # Skips only the round-trip tests, never the Excel ones above, when the
    # `reqif` library is not installed.
    parser = pytest.importorskip("reqif.parser")
    bundle = parser.ReqIFParser.parse_from_string(xml.decode("utf-8"))
    assert bundle.exceptions == []
    return bundle.core_content.req_if_content


def test_reqif_61508_links_only_dangerous_rows_and_never_latent():
    rows = _sheet()
    # A latent link left in storage must not surface on a 61508 sheet.
    rows[0].latent_safety_measure_id = "sm2"
    rows[0].latent_safety_measure_name = "Watchdog"
    content = _content(build_reqif(rows, EFFECTS["safetyMeasures"], "IEC61508"))
    # Every failure mode is still an object: R1 Open, R1 Short, C3 Open,
    # U1 Drift, Q1 placeholder, Bench supply Open = 6, plus ONE measure
    # (sm1, from the dangerous r1). The safe r2 and no-effect r5 store a
    # measure but link nothing; r1's latent sm2 is dropped.
    relations = content.spec_relations
    assert len(relations) == 1
    assert len(content.spec_objects) == 6 + 1


def test_reqif_26262_still_links_residual_and_latent():
    rows = _sheet()
    rows[0].latent_safety_measure_id = "sm2"
    rows[0].latent_safety_measure_name = "Watchdog"
    content = _content(build_reqif(rows, EFFECTS["safetyMeasures"]))
    # r1 -> sm1 and sm2, r2 -> sm1 (a different FM), r5 -> sm2.
    assert len(content.spec_relations) == 4


# ------------------------------------------------------ ISO 26262 unchanged --

def _row_26262(**over) -> FmedaRow:
    base = dict(id="r1", rowNumber=1, componentId="c1", componentName="R1",
                componentFailureRate=10.0, failureMode="Open",
                failureModeDistribution=50.0, failureRateFm=5.0,
                systemEffectId="se1", systemEffectTitle="Loss of assist")
    base.update(over)
    return FmedaRow(**base)


def _rows_26262() -> list[FmedaRow]:
    return [
        _row_26262(residualSafetyMeasureId="sm_a", residualSafetyMeasureName="A",
                   residualCoverage="High", residualFailureRate=0.05),
        _row_26262(id="r2", rowNumber=2, pin=2, pinNet="N4",
                   latentSafetyMeasureId="sm_b", latentSafetyMeasureName="B",
                   latentSafetyViolation=True),
        _row_26262(id="r3", rowNumber=3, incomplete=True, failureRateFm=0.0,
                   failureModeDistribution=0.0),
        _row_26262(id="r4", rowNumber=4, external=True, modeSource="custom",
                   modeNote="n", failureClass="safe"),
    ]


#: sha256 of build_reqif(_rows_26262(), [sm_a]) as produced before feature 19.
_REQIF_26262_GOLDEN = "5f90a3112e7133bf2da8c46c3539e0ace73f427fcc807352ef59f5157ad95a1a"


def test_reqif_26262_bytes_unchanged():
    sms = [{"id": "sm_a", "name": "A", "description": "d"}]
    for xml in (build_reqif(_rows_26262(), sms),
                build_reqif(_rows_26262(), sms, "ISO26262")):
        assert hashlib.sha256(xml).hexdigest() == _REQIF_26262_GOLDEN


def test_excel_26262_unchanged():
    rows = _rows_26262()
    effects = {"systemEffects": [{"id": "se1", "title": "Loss of assist"}],
               "safetyMeasures": []}
    metrics = compute_metrics([r.model_dump(by_alias=True) for r in rows],
                              effects["systemEffects"], 10000.0)

    def dump(data: bytes):
        wb = load_workbook(io.BytesIO(data))
        return [(ws.title, [[(c.value, c.number_format) for c in r]
                            for r in ws.iter_rows()]) for ws in wb]

    default = dump(build_fmeda_workbook(rows, effects, metrics))
    explicit = dump(build_fmeda_workbook(rows, effects, metrics,
                                         standard="ISO26262"))
    assert default == explicit
    wb = load_workbook(io.BytesIO(build_fmeda_workbook(rows, effects, metrics)))
    assert wb.sheetnames == ["FMEDA", "Metrics"]
    assert [c.value for c in wb["FMEDA"][1]] == HEADERS_26262
    assert wb["Metrics"]["A1"].value == "System Effect"
    assert wb["Metrics"]["H1"].value == "SPFM"
