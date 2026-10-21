# tests/test_iec61508.py
"""IEC 61508 (feature 19), the pure part: the Table 2 / Table 3 lookups, the
band edges, required_sff, the per-row lambda split, which row of a failure
mode is counted, and the one system SFF with its exclusions.

No Mongo, no HTTP: app/services/iec61508.py is handed rows and returns
numbers, so every expectation below is a hand calculation.
"""
from __future__ import annotations

import pytest

from app.models.fmeda_sheet import FmedaRow, FmedaSheet
from app.models.reliability_document import Iec61508Inputs
from app.services import iec61508
from app.services.fmeda_sheet_service import apply_rates

# ---- the tables -------------------------------------------------------------

#: IEC 61508-2:2010 Table 2 (type A) and Table 3 (type B), written out the way
#: the standard prints them: (band, hft) -> SIL, 0 = not allowed.
TABLE_2 = {(0, 0): 1, (0, 1): 2, (0, 2): 3,
           (1, 0): 2, (1, 1): 3, (1, 2): 4,
           (2, 0): 3, (2, 1): 4, (2, 2): 4,
           (3, 0): 3, (3, 1): 4, (3, 2): 4}
TABLE_3 = {(0, 0): 0, (0, 1): 1, (0, 2): 2,
           (1, 0): 1, (1, 1): 2, (1, 2): 3,
           (2, 0): 2, (2, 1): 3, (2, 2): 4,
           (3, 0): 3, (3, 1): 4, (3, 2): 4}

#: An SFF inside each band, for driving max_sil through every cell.
BAND_SAMPLE = {0: 0.30, 1: 0.75, 2: 0.95, 3: 0.995}

CELLS = ([("A", band, hft, sil) for (band, hft), sil in TABLE_2.items()]
         + [("B", band, hft, sil) for (band, hft), sil in TABLE_3.items()])


def test_there_are_24_cells():
    assert len(CELLS) == 24


@pytest.mark.parametrize("element_type,band,hft,sil", CELLS)
def test_every_table_cell(element_type, band, hft, sil):
    assert iec61508.SIL_TABLE[element_type][band][hft] == sil
    assert iec61508.max_sil(element_type, hft, BAND_SAMPLE[band]) == sil


def test_band_labels_lowest_first():
    assert iec61508.BANDS == ["< 60 %", "60 % - < 90 %", "90 % - < 99 %", ">= 99 %"]


@pytest.mark.parametrize("sff,band", [
    (0.0, 0), (0.59999, 0), (0.6, 1), (0.89999, 1), (0.9, 2),
    (0.98999, 2), (0.99, 3), (1.0, 3),
])
def test_band_boundaries_are_inclusive_at_the_lower_edge(sff, band):
    assert iec61508.band_index(sff) == band


def test_a_value_just_under_an_edge_stays_in_the_lower_band():
    """89.996 % would round to 90.0 % for display and must not land one band
    too high: only float noise (9 decimals) is rounded away."""
    assert iec61508.band_index(0.89996) == 1
    assert iec61508.max_sil("B", 0, 0.89996) == 1
    assert iec61508.band_index(0.8999999) == 1


def test_one_ulp_below_an_edge_is_the_edge():
    assert iec61508.band_index(0.8999999999999999) == 2
    assert iec61508.band_index(0.9899999999999999) == 3
    assert iec61508.band_index(0.5999999999999999) == 1


#: Sheets whose SFF is exactly a band edge on paper but whose float sum lands
#: one ULP below it (found by search; each tuple is (rate, class, DC), one
#: failure mode each). The safe row comes first, as in the summing order.
EXACT_EDGES = [
    (0.9, 2, [(3.436, "dangerous", "Medium"), (4.846, "dangerous", "Medium"),
              (3.632, "dangerous", "Medium"), (2.643, "dangerous", "Medium"),
              (3.821, "dangerous", "Medium")]),
    (0.99, 3, [(2.97, "dangerous", "High"), (1.974, "dangerous", "High"),
               (0.86, "dangerous", "High"), (2.516, "dangerous", "High"),
               (4.911, "dangerous", "High"), (3.855, "dangerous", "High")]),
    (0.6, 1, [(11.52, "safe", "None"), (2.43, "dangerous", "None"),
              (1.96, "dangerous", "None"), (2.97, "dangerous", "None"),
              (0.32, "dangerous", "None")]),
    (0.9, 2, [(42.3, "safe", "None"), (2.65, "dangerous", "None"),
              (0.7, "dangerous", "None"), (1.35, "dangerous", "None")]),
    (0.99, 3, [(15.3, "safe", "None"), (0.2, "dangerous", "Medium"),
               (0.31, "dangerous", "Medium"), (1.19, "dangerous", "Medium")]),
]


@pytest.mark.parametrize("edge,band,spec", EXACT_EDGES)
def test_an_sff_exactly_on_an_edge_takes_the_upper_band(edge, band, spec):
    rows = [_row(f"r{i}", i, cls, cov, mode=f"m{i}", rate=rate)
            for i, (rate, cls, cov) in enumerate(spec, start=1)]
    # the premise: summed raw, this sheet really is one ULP short
    s = dd = du = 0.0
    for rate, cls, cov in spec:
        a, b, c = iec61508.rates(rate, cls, cov)
        s, dd, du = s + (a or 0), dd + (b or 0), du + (c or 0)
    assert (s + dd) / (s + dd + du) < edge

    m = iec61508.compute_metrics(rows, EFFECTS,
                                 {"elementType": "B", "hft": 0, "targetSil": band})
    assert m["sff"] == edge
    assert m["band"] == band
    assert m["maxSil"] == iec61508.SIL_TABLE["B"][band][0]
    assert m["meetsTarget"] is True


# ---- required_sff -------------------------------------------------------------

@pytest.mark.parametrize("element_type,hft,target,expected", [
    ("A", 0, 1, 0.0), ("A", 0, 2, 0.6), ("A", 0, 3, 0.9),
    ("A", 1, 4, 0.9), ("A", 2, 4, 0.6), ("A", 2, 3, 0.0),
    ("B", 0, 1, 0.6), ("B", 0, 2, 0.9), ("B", 0, 3, 0.99),
    ("B", 1, 1, 0.0), ("B", 1, 3, 0.9), ("B", 1, 4, 0.99),
    ("B", 2, 4, 0.9), ("B", 2, 2, 0.0),
])
def test_required_sff_is_the_lowest_band_that_reaches_the_target(
        element_type, hft, target, expected):
    assert iec61508.required_sff(element_type, hft, target) == (expected, None)


@pytest.mark.parametrize("element_type", ["A", "B"])
def test_sil_4_at_hft_0_is_unreachable_and_names_hft_1(element_type):
    assert iec61508.required_sff(element_type, 0, 4) == (None, 1)


# ---- the lambda split ---------------------------------------------------------

@pytest.mark.parametrize("coverage,dc", [
    ("None", 0.0), ("Low", 0.6), ("Medium", 0.9), ("High", 0.99),
    (None, 0.0), ("Excellent", 0.0),
])
def test_dangerous_splits_by_dc(coverage, dc):
    s, dd, du = iec61508.rates(10.0, "dangerous", coverage)
    assert s is None
    assert dd == pytest.approx(10.0 * dc)
    assert du == pytest.approx(10.0 * (1 - dc))


def test_a_dangerous_row_without_a_measure_has_real_zeros():
    assert iec61508.rates(2.0, "dangerous", "None") == (None, 0.0, 2.0)


@pytest.mark.parametrize("coverage", ["None", "Low", "Medium", "High"])
def test_safe_puts_everything_in_lambda_s_whatever_the_dc(coverage):
    assert iec61508.rates(3.0, "safe", coverage) == (3.0, None, None)


@pytest.mark.parametrize("coverage", ["None", "High"])
def test_no_effect_is_all_not_applicable(coverage):
    assert iec61508.rates(3.0, "noEffect", coverage) == (None, None, None)


def test_an_unset_class_is_dangerous():
    assert iec61508.rates(4.0, None, "Low") == iec61508.rates(4.0, "dangerous", "Low")


# ---- which row of a mode is counted -------------------------------------------

def _row(row_id, number, cls, coverage="None", *, comp="c1", mode="open",
         pin=None, effect="E1", rate=1.0, **extra):
    return {"id": row_id, "rowNumber": number, "componentId": comp,
            "componentName": comp.upper(), "failureModeKey": mode,
            "failureMode": mode, "pin": pin, "systemEffectId": effect,
            "systemEffectTitle": effect, "failureClass": cls,
            "residualCoverage": coverage, "failureRateFm": rate, **extra}


def test_one_effect_marks_nothing():
    rows = [_row("r1", 1, "dangerous"), _row("r2", 2, "safe", mode="short")]
    iec61508.mark_sff_representatives(rows)
    assert [r["sffExcludedBy"] for r in rows] == [None, None]


@pytest.mark.parametrize("first,second,counted", [
    (("dangerous", "High"), ("safe", "None"), "r1"),
    (("safe", "None"), ("dangerous", "High"), "r2"),
    (("noEffect", "None"), ("safe", "None"), "r2"),
    (("dangerous", "Medium"), ("dangerous", "Low"), "r2"),   # lowest DC
    (("dangerous", "Low"), ("dangerous", "Low"), "r1"),      # tie: lowest rowNumber
    ((None, "High"), ("safe", "None"), "r1"),                # unset = dangerous
    (("safe", "High"), ("safe", "None"), "r1"),              # DC does not order safe rows
])
def test_two_effects_count_the_worst_row(first, second, counted):
    rows = [_row("r1", 1, first[0], first[1], effect="E1"),
            _row("r2", 2, second[0], second[1], effect="E2")]
    iec61508.mark_sff_representatives(rows)
    other = "r2" if counted == "r1" else "r1"
    by_id = {r["id"]: r for r in rows}
    assert by_id[counted]["sffExcludedBy"] is None
    assert by_id[other]["sffExcludedBy"] == counted


def test_the_group_is_component_mode_and_pin():
    rows = [_row("a", 1, "dangerous", pin=0, effect="E1"),
            _row("b", 2, "dangerous", pin=0, effect="E2"),
            _row("c", 3, "dangerous", pin=1, effect="E1"),
            _row("d", 4, "dangerous", comp="c2", pin=0, effect="E1")]
    iec61508.mark_sff_representatives(rows)
    assert [r["sffExcludedBy"] for r in rows] == [None, "a", None, None]


# ---- the system SFF -----------------------------------------------------------

EFFECTS = [{"id": "E1", "title": "Loss of trip"},
           {"id": "E2", "title": "Spurious trip"}]


def test_no_rows_is_no_data_not_100_percent():
    m = iec61508.compute_metrics([], EFFECTS, None)
    assert m["sff"] is None and m["band"] is None and m["maxSil"] is None
    assert (m["sumS"], m["sumDD"], m["sumDU"]) == (0, 0, 0)
    assert m["countedRows"] == 0 and m["topDuContributors"] == []


def test_inputs_without_rates_still_give_the_requirement():
    m = iec61508.compute_metrics([], EFFECTS,
                                 {"elementType": "B", "hft": 0, "targetSil": 2})
    assert m["sff"] is None and m["maxSil"] is None and m["meetsTarget"] is None
    assert m["requiredSff"] == pytest.approx(0.9)
    assert m["targetReachable"] is True and m["hftNeeded"] is None
    assert m["duBudget"] == 0


def test_all_safe_is_a_real_100_percent():
    rows = [_row("r1", 1, "safe", rate=2.0), _row("r2", 2, "safe", mode="b", rate=3.0)]
    m = iec61508.compute_metrics(rows, EFFECTS,
                                 {"elementType": "B", "hft": 0, "targetSil": 3})
    assert m["sff"] == 1.0 and m["band"] == 3
    assert m["sumS"] == pytest.approx(5.0) and m["sumDU"] == 0
    assert m["maxSil"] == 3 and m["meetsTarget"] is True


def test_the_shape_matches_the_frontend_type():
    m = iec61508.compute_metrics([_row("r1", 1, "dangerous")], EFFECTS, None)
    assert set(m) == {
        "standard", "inputs", "bands", "silTable", "sumS", "sumDD", "sumDU",
        "sff", "band", "maxSil", "targetSil", "meetsTarget", "requiredSff",
        "targetReachable", "hftNeeded", "duBudget", "topDuContributors",
        "countedRows", "notCountedRows", "noEffectRows", "orphanedRows",
        "incompleteRows", "externalRows"}
    assert m["standard"] == "IEC61508" and m["inputs"] is None
    assert m["silTable"] == iec61508.SIL_TABLE and m["bands"] == iec61508.BANDS
    assert set(m["topDuContributors"][0]) == {
        "rowId", "componentName", "failureMode", "systemEffectTitle", "lambdaDU"}


def _sheet_rows():
    """The F19 hand calculation (see test_iec61508_e2e.py): two effects, four
    modes, SFF 3.792 / 6."""
    return [
        _row("a1", 1, "dangerous", "High", comp="rs", mode="open", effect="E1", rate=0.8),
        _row("a2", 2, "safe", comp="rs", mode="open", effect="E2", rate=0.8),
        _row("b1", 3, "safe", comp="rs", mode="short", effect="E1", rate=1.2),
        _row("b2", 4, "noEffect", comp="rs", mode="short", effect="E2", rate=1.2),
        _row("c1", 5, "dangerous", "None", comp="cf", mode="short", effect="E1", rate=1.0),
        _row("c2", 6, "dangerous", "Medium", comp="cf", mode="short", effect="E2", rate=1.0),
        _row("d1", 7, "dangerous", "Low", comp="um", mode="open", effect="E1", rate=3.0),
        _row("d2", 8, "safe", comp="um", mode="open", effect="E2", rate=3.0),
    ]


def test_the_hand_calculation():
    m = iec61508.compute_metrics(_sheet_rows(), EFFECTS,
                                 {"elementType": "B", "hft": 0, "targetSil": 2})
    assert m["sumS"] == pytest.approx(1.2)
    assert m["sumDD"] == pytest.approx(2.592)
    assert m["sumDU"] == pytest.approx(2.208)
    assert m["sff"] == pytest.approx(3.792 / 6)
    assert m["band"] == 1 and m["maxSil"] == 1 and m["meetsTarget"] is False
    assert m["requiredSff"] == pytest.approx(0.9)
    # the largest sum of lambda_DU that meets 90 % at the same total
    assert m["duBudget"] == pytest.approx(0.1 * 6.0)
    assert m["countedRows"] == 4 and m["notCountedRows"] == 4
    assert [c["rowId"] for c in m["topDuContributors"]] == ["d1", "c1", "a1"]
    assert m["topDuContributors"][0]["lambdaDU"] == pytest.approx(1.2)


def test_stored_flags_are_not_trusted():
    """A stale sffExcludedBy (written before an effect was deleted, say) must
    not drop a mode out of the SFF: the counted row is re-derived."""
    rows = _sheet_rows()
    for r in rows:
        r["sffExcludedBy"] = "bogus"
    m = iec61508.compute_metrics(rows, EFFECTS, None)
    assert m["countedRows"] == 4
    assert m["sff"] == pytest.approx(3.792 / 6)


def test_stored_lambdas_are_rederived_from_class_and_dc():
    rows = [_row("r1", 1, "dangerous", "High", rate=1.0, lambdaDU=99.0, lambdaDD=0.0)]
    m = iec61508.compute_metrics(rows, EFFECTS, None)
    assert m["sumDU"] == pytest.approx(0.01) and m["sumDD"] == pytest.approx(0.99)


def test_no_effect_rows_are_out_of_the_sff_and_reported():
    rows = [_row("r1", 1, "noEffect", rate=5.0),
            _row("r2", 2, "dangerous", "Medium", mode="b", rate=1.0)]
    m = iec61508.compute_metrics(rows, EFFECTS, None)
    assert m["noEffectRows"] == {"count": 1, "failureRate": pytest.approx(5.0)}
    assert m["sff"] == pytest.approx(0.9)
    assert m["countedRows"] == 1


def test_external_rows_are_out_first():
    rows = [_row("x1", 1, "dangerous", comp="v1", rate=50.0, external=True),
            _row("r1", 2, "safe", rate=1.0)]
    m = iec61508.compute_metrics(rows, EFFECTS, None)
    assert m["externalRows"] == {"count": 1, "componentIds": ["v1"]}
    assert m["sff"] == 1.0 and m["countedRows"] == 1


def test_orphaned_rows_are_out_and_reported():
    rows = [_row("o1", 1, "dangerous", effect="gone", rate=7.0),
            _row("r1", 2, "safe", mode="b", rate=1.0)]
    m = iec61508.compute_metrics(rows, EFFECTS, None)
    assert m["orphanedRows"] == {"count": 1, "failureRate": pytest.approx(7.0)}
    assert m["sff"] == 1.0 and m["sumDU"] == 0


def test_an_orphaned_row_does_not_represent_a_live_one():
    """The orphan is the worst row of its group but its effect is gone: the
    live row of the same mode must still be counted."""
    rows = [_row("o1", 1, "dangerous", effect="gone", rate=2.0),
            _row("r1", 2, "safe", effect="E1", rate=2.0)]
    m = iec61508.compute_metrics(rows, EFFECTS, None)
    assert m["countedRows"] == 1 and m["sumS"] == pytest.approx(2.0)


def test_incomplete_rows_are_reported_and_do_not_move_the_sff():
    rows = [_row("p1", 1, None, comp="u9", mode="(not analysed)", rate=0.0,
                 incomplete=True),
            _row("r1", 2, "dangerous", "Low", rate=1.0)]
    m = iec61508.compute_metrics(rows, EFFECTS, None)
    assert m["incompleteRows"] == {"count": 1, "componentIds": ["u9"]}
    assert m["sff"] == pytest.approx(0.6)
    assert m["countedRows"] == 1


def test_top_contributors_are_at_most_five_and_only_positive():
    rows = [_row(f"r{i}", i, "dangerous", mode=f"m{i}", rate=float(i))
            for i in range(1, 8)]
    rows.append(_row("s", 9, "safe", mode="s", rate=100.0))
    rows.append(_row("z", 10, "dangerous", mode="z", rate=0.0))
    m = iec61508.compute_metrics(rows, EFFECTS, None)
    assert [c["rowId"] for c in m["topDuContributors"]] == ["r7", "r6", "r5", "r4", "r3"]


def test_unreachable_target_has_no_budget():
    m = iec61508.compute_metrics(_sheet_rows(), EFFECTS,
                                 Iec61508Inputs(elementType="A", hft=0, targetSil=4))
    assert m["inputs"] == {"elementType": "A", "hft": 0, "targetSil": 4}
    assert m["targetReachable"] is False and m["requiredSff"] is None
    assert m["hftNeeded"] == 1 and m["duBudget"] is None
    assert m["maxSil"] == 2 and m["meetsTarget"] is False


# ---- one "counted" mark: annotate_sff ----------------------------------------------

def test_annotate_sff_marks_live_rows_only():
    rows = [_row("o1", 1, "dangerous", effect="gone", sffExcludedBy="x"),
            _row("a1", 2, "safe", effect="E1"),
            _row("a2", 3, "safe", effect="E2"),
            _row("x1", 4, "dangerous", comp="v1", external=True, sffExcludedBy="x"),
            _row("p1", 5, None, comp="u9", mode="(not analysed)", incomplete=True,
                 effect="E1"),
            _row("p2", 6, None, comp="u9", mode="(not analysed)", incomplete=True,
                 effect="E2")]
    iec61508.annotate_sff(rows, ["E1", "E2"])
    marks = {r["id"]: r["sffExcludedBy"] for r in rows}
    # the orphan is the worst row of its mode but no longer counts, so the
    # live a1 is the counted row; rows outside the filter carry no mark
    assert marks == {"o1": None, "a1": None, "a2": "a1", "x1": None,
                     "p1": None, "p2": None}
    assert [r["id"] for r in iec61508.live_rows(rows, ["E1", "E2"])] == ["a1", "a2"]


def test_metrics_and_annotate_sff_name_the_same_counted_rows():
    rows = _sheet_rows() + [_row("o1", 9, "dangerous", comp="cf", mode="short",
                                 effect="gone", rate=1.0)]
    marked = iec61508.annotate_sff([dict(r) for r in rows], ["E1", "E2"])
    counted = {r["id"] for r in iec61508.live_rows(marked, ["E1", "E2"])
               if r["sffExcludedBy"] is None}
    m = iec61508.compute_metrics(rows, EFFECTS, None)
    assert m["countedRows"] + m["noEffectRows"]["count"] == len(counted) == 4
    assert m["notCountedRows"] == 4


# ---- apply_rates under each standard --------------------------------------------

def _model_row(row_id, number, effect, cls=None, coverage="None", rate=2.0):
    return FmedaRow(id=row_id, rowNumber=number, componentId="c1",
                    componentName="R1", componentFailureRate=rate,
                    failureMode="open", failureModeKey="open",
                    failureModeDistribution=100.0, failureRateFm=rate,
                    systemEffectId=effect, failureClass=cls,
                    residualCoverage=coverage)


def test_apply_rates_under_iec61508():
    sheet = FmedaSheet(documentId="d", rows=[
        _model_row("r1", 1, "E1", "safe"),
        _model_row("r2", 2, "E2", None, "Medium")])
    apply_rates(sheet, "IEC61508")
    safe, unset = sheet.rows
    assert unset.failure_class == "dangerous"
    assert unset.residual_safety_violation is True
    assert safe.residual_safety_violation is False
    assert (safe.lambda_s, safe.lambda_dd, safe.lambda_du) == (2.0, None, None)
    assert unset.lambda_dd == pytest.approx(1.8) and unset.lambda_du == pytest.approx(0.2)
    assert all(r.residual_failure_rate == 0 and r.latent_failure_rate == 0
               and r.dpf_detected == 0 for r in sheet.rows)
    assert safe.sff_excluded_by == "r2" and unset.sff_excluded_by is None


def test_apply_rates_marks_against_the_current_effects():
    """r2 (dangerous) would be the counted row, but its effect E2 was
    deleted: against the current effects the live r1 is counted and the
    orphan carries no mark."""
    sheet = FmedaSheet(documentId="d", rows=[
        _model_row("r1", 1, "E1", "safe"),
        _model_row("r2", 2, "E2", "dangerous")])
    apply_rates(sheet, "IEC61508", {"E1"})
    assert [r.sff_excluded_by for r in sheet.rows] == [None, None]
    apply_rates(sheet, "IEC61508", {"E1", "E2"})
    assert [r.sff_excluded_by for r in sheet.rows] == ["r2", None]


def test_apply_rates_under_iso26262_is_unchanged_and_clears_61508_columns():
    row = _model_row("r1", 1, "E1", "safe", "Medium", rate=20.0)
    row.lambda_s = 5.0
    row.sff_excluded_by = "x"
    sheet = apply_rates(FmedaSheet(documentId="d", rows=[row]))
    r = sheet.rows[0]
    assert r.residual_failure_rate == pytest.approx(2.0)
    assert r.dpf_detected == pytest.approx(18.0)
    assert (r.failure_class, r.lambda_s, r.lambda_dd, r.lambda_du,
            r.sff_excluded_by) == (None, None, None, None, None)


# ---- ReqIF: an unset class links like a dangerous one ----------------------------

def test_reqif_treats_an_unset_class_as_dangerous():
    parser = pytest.importorskip("reqif.parser")
    from app.services.reqif_export import build_reqif

    unset = _model_row("r1", 1, "E1", None)
    safe = _model_row("r2", 2, "E1", "safe")
    safe.failure_mode = safe.failure_mode_key = "short"
    for r in (unset, safe):
        r.residual_safety_measure_id = "sm1"
        r.residual_safety_measure_name = "Window comparator"
    xml = build_reqif([unset, safe],
                      [{"id": "sm1", "name": "Window comparator", "description": ""}],
                      "IEC61508")
    bundle = parser.ReqIFParser.parse_from_string(xml.decode("utf-8"))
    assert bundle.exceptions == []
    # only the unclassified (dangerous) row links its measure
    assert len(bundle.core_content.req_if_content.spec_relations) == 1
