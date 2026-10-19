# app/services/fmeda_export.py
"""
Excel export of the FMEDA sheet: the row table and the per-effect metrics, as
two clean, lightly-styled sheets -- "Backend, minimal" per
docs/planning/feature-03-excel-export.md (no cover sheet, no components
sheet, no rich conditional formatting).

PURE WITH RESPECT TO HTTP AND MONGO
    build_fmeda_workbook() takes data the caller has already assembled -- a
    list of FmedaRow, the effects block EffectsRepo.get() returns, and a
    compute_metrics() result -- and returns workbook bytes. That is what lets
    it be unit tested directly (tests/test_fmeda_export.py) without a running
    app or a database. `effects` is accepted for interface symmetry with the
    endpoint's own data assembly (rows / effects / metrics is the same trio
    fmeda_sheet.py always gathers together for this document) and for a
    later sheet that might need it; the two sheets built today read
    everything they need from `rows` and `metrics` alone -- compute_metrics()
    already emits one systemEffectMetrics entry per known effect, in the same
    order the effects were passed to it.

INCOMPLETE ROWS RENDER BLANK, NOT 0
    An `incomplete` row is FmedaSheetService's placeholder for a component the
    sheet includes but has not analysed yet (see app/models/fmeda_sheet.py and
    the "EVERY COMPONENT IS IN THE SHEET" section of
    app/services/fmeda_sheet_service.py). Its rate columns are legitimately
    0.0 in the data model -- there is no failure-mode split to apportion a
    rate to -- but a bare "0" in a spreadsheet reads as a real, computed
    answer instead of "nobody has looked at this yet". Every rate/percent
    column is rendered blank on such a row instead, gated on the row's own
    `incomplete` flag rather than on the value happening to be zero, so a
    genuinely-zero rate on an assessed row is never blanked by mistake.
"""

from __future__ import annotations

import io
from typing import Any, Callable, Optional

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.worksheet import Worksheet

from app.models.fmeda_sheet import FmedaRow
from app.models.mode_contract import mode_source
from app.services.fmeda_sheet_service import EXTERNAL_LABEL

_HEADER_FONT = Font(bold=True, color="FFFFFF")
_HEADER_FILL = PatternFill("solid", fgColor="44546A")
_HEADER_ALIGN = Alignment(horizontal="center", vertical="center", wrap_text=True)

#: The number-format buckets the whole workbook uses (per the feature spec):
#: a failure rate in FIT, a percent-scale figure, a 0..1 ratio displayed as a
#: percentage, and PMHF, which is small enough that a fixed-decimal format
#: would print as 0.000 for every real value.
_FIT_FORMAT = "#,##0.000"
#: alpha (failureModeDistribution) is already stored 0..100, not 0..1, so it
#: is a plain one-decimal number, not an Excel "%" format (which would
#: multiply it by 100 again).
_PERCENT_FORMAT = "0.0"
#: SPFM/LFM are 0..1 fractions -- Excel's native percentage format is the
#: correct display for those, unlike alpha above.
_RATIO_PERCENT_FORMAT = "0.0%"
_PMHF_FORMAT = "0.00E+00"

_YES_NO = {True: "Yes", False: "No"}


def _bool_or_blank(value: Optional[bool]) -> Optional[str]:
    """"Yes"/"No" for a real boolean, blank for None (never assessed /
    never simulated) -- never a bare True/False that reads inconsistently
    across spreadsheet apps."""
    return _YES_NO.get(value) if value is not None else None


class _Column:
    """One sheet column: how to read it off a row/metrics dict, and how to
    format it. `rate` marks the numeric columns on the FMEDA sheet that must
    render blank instead of 0 on an `incomplete` row."""

    __slots__ = ("header", "getter", "width", "number_format", "rate")

    def __init__(self, header: str, getter: Callable[[Any], Any], width: float,
                number_format: Optional[str] = None, rate: bool = False):
        self.header = header
        self.getter = getter
        self.width = width
        self.number_format = number_format
        self.rate = rate


# ---------------------------------------------------------------- FMEDA sheet --

#: Column order matches docs/planning/feature-03-excel-export.md, plus Pin
#: (feature 11, D9) right after Failure Mode: Row # . Component . lambda
#: (FIT) . Failure Mode . Pin . alpha (%) . lambda x alpha (FIT) . lambda
#: Source . Mode Source . Mode Note . Scope (feature batch 13-17) . Local
#: Effect . Simulated . Sim. Detected . System Effect . Residual Safety
#: Violation . Residual Coverage . Residual Measure . Residual Rationale .
#: Residual Source . Residual FIT . Latent Safety Violation . Latent
#: Coverage . Latent Measure . Latent FIT . DPF Detected (FIT) . Status .
#: Recommended Action
_FMEDA_COLUMNS: list[_Column] = [
    _Column("Row #", lambda r: r.row_number, 7),
    _Column("Component", lambda r: r.component_name, 22),
    _Column("λ (FIT)", lambda r: r.component_failure_rate, 12,
            _FIT_FORMAT, rate=True),
    _Column("Failure Mode", lambda r: r.failure_mode, 24),
    # Blank on a part-level row (no pin), "pin 2 (N4)" on a per-pin row --
    # never a rate column, so it is never blanked by the incomplete rule.
    _Column("Pin", lambda r: f"pin {r.pin} ({r.pin_net})"
            if r.pin is not None else "", 12),
    _Column("α (%)", lambda r: r.failure_mode_distribution, 9,
            _PERCENT_FORMAT, rate=True),
    _Column("λ×α (FIT)", lambda r: r.failure_rate_fm, 13,
            _FIT_FORMAT, rate=True),
    # Feature batch 13-17. Appended after the rate block so every column a
    # reader already knows keeps its letter.
    _Column("λ Source", lambda r: _lambda_source(r), 18),
    _Column("Mode Source", lambda r: r.mode_source, 11),
    _Column("Mode Note", lambda r: r.mode_note or "", 30),
    _Column("Scope", lambda r: EXTERNAL_LABEL if r.external else "", 18),
    _Column("Local Effect", lambda r: r.local_effect, 42),
    _Column("Simulated", lambda r: _bool_or_blank(r.simulated), 11),
    _Column("Sim. Detected", lambda r: _bool_or_blank(r.simulation_detected), 12),
    _Column("System Effect", lambda r: r.system_effect_title, 22),
    _Column("Residual Safety Violation",
            lambda r: _bool_or_blank(r.residual_safety_violation), 15),
    _Column("Residual Coverage", lambda r: r.residual_coverage, 14),
    _Column("Residual Measure", lambda r: r.residual_safety_measure_name, 22),
    _Column("Residual Rationale", lambda r: r.residual_rationale, 42),
    _Column("Residual Source", lambda r: r.residual_source, 12),
    _Column("Residual FIT", lambda r: r.residual_failure_rate, 12,
            _FIT_FORMAT, rate=True),
    _Column("Latent Safety Violation",
            lambda r: _bool_or_blank(r.latent_safety_violation), 15),
    _Column("Latent Coverage", lambda r: r.latent_coverage, 14),
    _Column("Latent Measure", lambda r: r.latent_safety_measure_name, 22),
    _Column("Latent FIT", lambda r: r.latent_failure_rate, 12,
            _FIT_FORMAT, rate=True),
    _Column("DPF Detected (FIT)", lambda r: r.dpf_detected, 16,
            _FIT_FORMAT, rate=True),
    _Column("Status", lambda r: r.status, 12),
    _Column("Recommended Action", lambda r: r.recommended_action, 32),
]


def _term(key: str) -> str:
    """A rate-override key as the engineer reads it: lambda_ref -> λ_ref,
    pi_T -> π_T."""
    if key.startswith("lambda_"):
        return "λ_" + key[len("lambda_"):]
    if key.startswith("pi_"):
        return "π_" + key[len("pi_"):]
    return key


def _lambda_source(row: FmedaRow) -> str:
    """"calculated", or "overridden: λ_ref, π_T" naming the terms the user
    took over (F16 O6)."""
    if row.lambda_source != "overridden":
        return "calculated"
    terms = ", ".join(_term(k) for k in row.lambda_overrides)
    return f"overridden: {terms}" if terms else "overridden"


def _write_header(ws: Worksheet, columns: list[_Column]) -> None:
    for col_idx, col in enumerate(columns, start=1):
        cell = ws.cell(row=1, column=col_idx, value=col.header)
        cell.font = _HEADER_FONT
        cell.fill = _HEADER_FILL
        cell.alignment = _HEADER_ALIGN
        ws.column_dimensions[cell.column_letter].width = col.width
    ws.freeze_panes = "A2"


def _write_fmeda_sheet(wb: Workbook, rows: list[FmedaRow]) -> None:
    ws = wb.active
    ws.title = "FMEDA"

    for row_idx, row in enumerate(rows, start=2):
        for col_idx, col in enumerate(_FMEDA_COLUMNS, start=1):
            # Gated on the row's OWN incomplete flag, not on the value being
            # zero -- see the module docstring. A genuinely-zero rate on an
            # assessed row must still print as 0, not blank.
            value = None if (col.rate and row.incomplete) else col.getter(row)
            cell = ws.cell(row=row_idx, column=col_idx, value=value)
            if col.number_format and value is not None:
                cell.number_format = col.number_format

    _write_header(ws, _FMEDA_COLUMNS)


# --------------------------------------------------------------- Metrics sheet --

#: One row per compute_metrics()["systemEffectMetrics"] entry, same column
#: order as the spec.
_METRICS_COLUMNS: list[_Column] = [
    _Column("System Effect", lambda m: m["systemEffectTitle"], 24),
    _Column("Total FIT", lambda m: m["totalFailureRate"], 14, _FIT_FORMAT),
    _Column("Safety-Related FIT", lambda m: m["totalSafetyRelatedFailureRate"],
            17, _FIT_FORMAT),
    _Column("Non-Safety FIT", lambda m: m["totalNonSafetyRelatedFailureRate"],
            14, _FIT_FORMAT),
    _Column("Residual FIT", lambda m: m["totalResidualFailureRate"], 13,
            _FIT_FORMAT),
    _Column("Latent FIT", lambda m: m["totalLatentFailureRate"], 12,
            _FIT_FORMAT),
    _Column("DPF Detected", lambda m: m["totalDpfDet"], 13, _FIT_FORMAT),
    _Column("SPFM", lambda m: m["spfm"], 9, _RATIO_PERCENT_FORMAT),
    _Column("LFM", lambda m: m["lfm"], 9, _RATIO_PERCENT_FORMAT),
    _Column("PMHF (1/h)", lambda m: m["pmhf"], 13, _PMHF_FORMAT),
    _Column("Has Data", lambda m: _bool_or_blank(m["hasData"]), 10),
]

#: (label, metrics-dict getter, number format) for each footer line, appended
#: below a blank separator row -- lifetimeHours, orphanedRows{count,
#: failureRate}, incompleteRows{count}, exactly as the spec lists them.
_FOOTER_ROWS: list[tuple[str, Callable[[dict], Any], Optional[str]]] = [
    ("Lifetime Hours", lambda m: m.get("lifetimeHours"), _FIT_FORMAT),
    ("Orphaned Rows (count)",
     lambda m: (m.get("orphanedRows") or {}).get("count"), None),
    ("Orphaned Rows (Failure Rate, FIT)",
     lambda m: (m.get("orphanedRows") or {}).get("failureRate"), _FIT_FORMAT),
    ("Incomplete Rows (count)",
     lambda m: (m.get("incompleteRows") or {}).get("count"), None),
    # External-source rows (F15 D15-1), left out of every total above.
    ("External Supply Rows (count, not in metrics)",
     lambda m: (m.get("externalRows") or {}).get("count", 0), None),
]


def _write_metrics_sheet(wb: Workbook, metrics: dict[str, Any]) -> None:
    ws = wb.create_sheet("Metrics")

    effect_rows = metrics.get("systemEffectMetrics") or []
    row_idx = 2
    for m in effect_rows:
        for col_idx, col in enumerate(_METRICS_COLUMNS, start=1):
            value = col.getter(m)
            cell = ws.cell(row=row_idx, column=col_idx, value=value)
            if col.number_format:
                cell.number_format = col.number_format
        row_idx += 1

    _write_header(ws, _METRICS_COLUMNS)

    row_idx += 1  # blank separator row between the table and the footer
    for label, getter, number_format in _FOOTER_ROWS:
        label_cell = ws.cell(row=row_idx, column=1, value=label)
        label_cell.font = Font(bold=True)
        value_cell = ws.cell(row=row_idx, column=2, value=getter(metrics))
        if number_format:
            value_cell.number_format = number_format
        row_idx += 1


# ---------------------------------------------------------- Mode changes sheet --

#: One row per changed failure mode (F13 D3): every edited, removed or custom
#: mode, with the user's note. A removed mode has no FMEDA row, so without
#: this sheet its justification would not reach the export at all.
_MODE_CHANGE_COLUMNS: list[_Column] = [
    _Column("Component", lambda c: c["component"], 22),
    _Column("Mode Key", lambda c: c["mode"], 22),
    _Column("Failure Mode", lambda c: c["label"], 26),
    _Column("Change", lambda c: c["change"], 10),
    _Column("Standard α (%)", lambda c: c["standardPercent"], 14,
            _PERCENT_FORMAT),
    _Column("Effective α (%)", lambda c: c["percent"], 14, _PERCENT_FORMAT),
    _Column("Note", lambda c: c["note"] or "", 42),
]


def mode_changes(components: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The edited, custom and removed modes of these components, in component
    order: {component, mode, label, change, standardPercent, percent, note}.
    Read from each stored breakdown (contract C1: effective modes in
    `modes`, removed standard modes in `modes_detail["removed"]`)."""
    out: list[dict[str, Any]] = []
    for comp in components:
        name = (comp.get("name") or "").strip()
        breakdown = comp.get("breakdown") or {}
        for m in breakdown.get("modes") or []:
            source = mode_source(m)
            if source == "standard":
                continue
            out.append({
                "component": name, "mode": str(m.get("mode", "")),
                "label": str(m.get("label") or m.get("mode", "")),
                "change": source, "standardPercent": m.get("standard_percent"),
                "percent": m.get("percent"), "note": m.get("note")})
        detail = breakdown.get("modes_detail") or {}
        for m in detail.get("removed") or []:
            out.append({
                "component": name, "mode": str(m.get("mode", "")),
                "label": str(m.get("label") or m.get("mode", "")),
                "change": "removed", "standardPercent": m.get("standard_percent"),
                "percent": None, "note": m.get("note")})
    return out


def _write_mode_changes_sheet(wb: Workbook, changes: list[dict[str, Any]]) -> None:
    ws = wb.create_sheet("Mode Changes")
    for row_idx, change in enumerate(changes, start=2):
        for col_idx, col in enumerate(_MODE_CHANGE_COLUMNS, start=1):
            value = col.getter(change)
            cell = ws.cell(row=row_idx, column=col_idx, value=value)
            if col.number_format and value is not None:
                cell.number_format = col.number_format
    _write_header(ws, _MODE_CHANGE_COLUMNS)


# --------------------------------------------------------------------- public --

def build_fmeda_workbook(
    rows: list[FmedaRow],
    effects: dict[str, Any],
    metrics: dict[str, Any],
    changes: Optional[list[dict[str, Any]]] = None,
) -> bytes:
    """The FMEDA export workbook: "FMEDA" (one row per FmedaRow, incomplete
    rows blank not zero), "Metrics" (one row per systemEffectMetrics entry
    plus the lifetimeHours/orphanedRows/incompleteRows/externalRows footer),
    and, only when the user changed any failure mode, "Mode Changes"
    (`changes`, from mode_changes()).

    `effects` is accepted but not read today -- see the module docstring for
    why (interface symmetry with the endpoint's data assembly; nothing the
    current sheets need is missing from `rows`/`metrics` alone).
    """
    del effects

    wb = Workbook()
    _write_fmeda_sheet(wb, rows)
    _write_metrics_sheet(wb, metrics)
    if changes:
        _write_mode_changes_sheet(wb, changes)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
