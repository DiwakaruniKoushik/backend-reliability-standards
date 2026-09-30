# tests/test_fmeda_export.py
"""Feature 3 -- the FMEDA .xlsx export builder (app/services/fmeda_export.py).

Pure: build_fmeda_workbook() takes assembled data and returns workbook bytes,
so these run with no app and no database. Re-opens the bytes with openpyxl and
asserts the two sheets, the header, the incomplete-row-blank rule, and the
metrics footer.
"""
from __future__ import annotations

import io

from openpyxl import load_workbook

from app.models.fmeda_sheet import FmedaRow
from app.services.fmeda_export import build_fmeda_workbook
from app.services.fmeda_metrics import compute_metrics


def _row(**over) -> FmedaRow:
    base = dict(
        id="r1", rowNumber=1, componentId="c1", componentName="R1",
        componentFailureRate=10.0, failureMode="Open",
        failureModeDistribution=50.0, failureRateFm=5.0,
        systemEffectId="se1", systemEffectTitle="Loss of assist",
    )
    base.update(over)
    return FmedaRow(**base)


def _build(rows):
    effects = {"systemEffects": [{"id": "se1", "title": "Loss of assist"}],
               "safetyMeasures": []}
    metrics = compute_metrics([r.model_dump(by_alias=True) for r in rows],
                              effects["systemEffects"], 10000.0)
    return load_workbook(io.BytesIO(build_fmeda_workbook(rows, effects, metrics)))


def test_two_sheets_named_fmeda_and_metrics():
    wb = _build([_row()])
    assert wb.sheetnames == ["FMEDA", "Metrics"]


def test_fmeda_header_and_freeze():
    wb = _build([_row()])
    ws = wb["FMEDA"]
    assert ws["A1"].value == "Row #"
    assert ws["B1"].value == "Component"
    # freeze_panes below the header row so it stays visible while scrolling.
    assert ws.freeze_panes == "A2"


def test_normal_row_writes_numbers():
    wb = _build([_row(rowNumber=1)])
    ws = wb["FMEDA"]
    # Row 2 (first data row): component + its rate are present, not blank.
    assert ws["B2"].value == "R1"
    assert ws["C2"].value == 10.0            # lambda (FIT)


def test_incomplete_row_rates_render_blank_not_zero():
    # An incomplete placeholder row: rate columns must be blank, not 0, so it
    # never reads as an assessed-and-zero answer. Columns shift by one with
    # the Pin column (feature 11) inserted right after Failure Mode.
    wb = _build([_row(incomplete=True, failureModeDistribution=0.0,
                      failureRateFm=0.0)])
    ws = wb["FMEDA"]
    assert ws["C2"].value is None            # lambda (FIT) blanked
    assert ws["F2"].value is None            # alpha (%) blanked
    assert ws["G2"].value is None            # lambda x alpha blanked
    # ...but a non-rate text column still renders.
    assert ws["B2"].value == "R1"


def test_pin_column_holds_pin_and_net_or_is_empty():
    # A pin row prints "pin <n> (<net>)"; a part-level row (no pin) is blank,
    # not the string "None" -- this column is not a `rate` column, so it is
    # never touched by the incomplete-row blanking rule either.
    wb = _build([_row(id="r1", pin=2, pinNet="N4"),
                _row(id="r2", rowNumber=2)])
    ws = wb["FMEDA"]
    assert ws["E1"].value == "Pin"
    assert ws["E2"].value == "pin 2 (N4)"
    # An empty-string cell round-trips through xlsx as a blank (None) cell.
    assert ws["E3"].value is None


def test_metrics_sheet_has_header_and_footer():
    wb = _build([_row()])
    ws = wb["Metrics"]
    assert ws["A1"].value == "System Effect"
    # The lifetimeHours footer label appears somewhere in column A.
    labels = [c.value for c in ws["A"]]
    assert "Lifetime Hours" in labels
    assert "Incomplete Rows (count)" in labels
