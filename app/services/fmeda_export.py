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

IEC 61508 DOCUMENTS (feature 19)
    standard="IEC61508" swaps two things and keeps the rest. The FMEDA sheet
    keeps every standard-independent column in its place (ID ... System
    Effect, then Status and Recommended Action at the end) and replaces the
    residual/latent/DPF block with the 61508 one: Safe/Dangerous, rationale,
    its source, safety measure, DC, lambda_DD, lambda_DU, lambda_S and
    "Counted in SFF". A lambda that does not apply to the row's class is
    stored as None and printed "N/A", which is not the same as a computed 0
    (a dangerous row with no measure has a real lambda_DD of 0). The Metrics
    sheet becomes one system-level parameter/value list built from the
    iec61508.compute_metrics() result. The ISO 26262 workbook is unchanged.
"""

from __future__ import annotations

import io
import math
from typing import Any, Callable, Optional

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.worksheet import Worksheet

from app.models.fmeda_sheet import FmedaRow
from app.models.mode_contract import mode_source
from app.services import iec61508
from app.services.fmeda_math import COVERAGE_RESIDUAL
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
#:
#: Split into a lead (Row # ... System Effect), the standard's judgement block
#: and a tail (Status, Recommended Action) only so the IEC 61508 set below can
#: reuse the lead and tail; the ISO 26262 list is the same columns in the same
#: order as before.
_LEAD_COLUMNS: list[_Column] = [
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
]

_TAIL_COLUMNS: list[_Column] = [
    _Column("Status", lambda r: r.status, 12),
    _Column("Recommended Action", lambda r: r.recommended_action, 32),
]

_FMEDA_COLUMNS: list[_Column] = _LEAD_COLUMNS + [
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
] + _TAIL_COLUMNS


# ------------------------------------------------- FMEDA sheet, IEC 61508 --

_NA = "N/A"

_CLASS_LABELS = {"safe": "Safe", "dangerous": "Dangerous", "noEffect": "No effect"}


def _no_diagnostic(row: FmedaRow) -> bool:
    """A safe or no-effect row needs no safety measure, so its measure and DC
    print N/A (D19-4). The stored values are kept; only the display hides
    them. An unclassified row (None) is shown like a dangerous one, the
    pessimistic default an unassessed row takes."""
    return row.failure_class in ("safe", "noEffect")


def _dc_label(row: FmedaRow) -> str:
    """"High (99 %)" from the DC band and its IEC 61508-2 Table A.1 factor."""
    if _no_diagnostic(row):
        return _NA
    band = row.residual_coverage if row.residual_coverage in COVERAGE_RESIDUAL else "None"
    return f"{band} ({round(COVERAGE_RESIDUAL[band] * 100)} %)"


def _measure_label(row: FmedaRow) -> str:
    if _no_diagnostic(row):
        return _NA
    return row.residual_safety_measure_name or "(none)"


def _lambda_or_na(value: Optional[float]) -> Any:
    """None means the class does not use this column: N/A, not 0."""
    return _NA if value is None else value


def _class_label(row: FmedaRow) -> str:
    """The class as the engineer reads it. An unset class is counted as
    dangerous by the metrics (iec61508.failure_class_of), so the sheet says
    so rather than leaving the cell blank; a placeholder row stays blank."""
    if row.failure_class in _CLASS_LABELS:
        return _CLASS_LABELS[row.failure_class]
    return "" if row.incomplete else "Dangerous (not classified)"


def _iec61508_columns(rows: list[FmedaRow],
                      effects: dict[str, Any]) -> list[_Column]:
    """The IEC 61508 FMEDA column set. Built per call because "Counted in
    SFF" names the counted row by its row number, and says why a row is left
    out (external, orphaned, no effect), which needs the whole sheet and the
    known effect ids, not just the row.

    The counted row of each mode is re-derived here through
    iec61508.annotate_sff, the one helper compute_metrics and the sheet
    responses use (none of them trusts a stored sffExcludedBy), so this
    column always agrees with the Metrics sheet beside it and with the UI."""
    row_number_by_id = {r.id: r.row_number for r in rows}
    known_effects = {str(e.get("id", ""))
                     for e in (effects or {}).get("systemEffects") or []}
    excluded_by = {str(d["id"]): d["sffExcludedBy"]
                   for d in iec61508.annotate_sff(
                       [r.model_dump(by_alias=True) for r in rows],
                       known_effects)}

    def counted(r: FmedaRow) -> Optional[str]:
        # Same exclusion order as the metrics: external first, then rows
        # whose effect no longer exists. An incomplete placeholder has no
        # rate to count, so it stays blank like its rate columns.
        if r.incomplete:
            return None
        if r.external:
            return "No - external"
        if r.system_effect_id not in known_effects:
            return "No - orphaned row"
        representative = excluded_by.get(r.id)
        if representative:
            number = row_number_by_id.get(representative)
            return f"No - see row {number}" if number is not None else "No"
        if r.failure_class == "noEffect":
            return "No - no effect"
        return "Yes"

    return _LEAD_COLUMNS + [
        _Column("Safe/Dangerous", _class_label, 13),
        _Column("Rationale", lambda r: r.residual_rationale, 42),
        _Column("Judgement Source", lambda r: r.residual_source, 12),
        _Column("Safety Measure", _measure_label, 22),
        _Column("DC", _dc_label, 13),
        _Column("λ_DD (FIT)", lambda r: _lambda_or_na(r.lambda_dd), 12,
                _FIT_FORMAT, rate=True),
        _Column("λ_DU (FIT)", lambda r: _lambda_or_na(r.lambda_du), 12,
                _FIT_FORMAT, rate=True),
        _Column("λ_S (FIT)", lambda r: _lambda_or_na(r.lambda_s), 12,
                _FIT_FORMAT, rate=True),
        _Column("Counted in SFF", counted, 16),
    ] + _TAIL_COLUMNS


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


def _write_fmeda_sheet(wb: Workbook, rows: list[FmedaRow],
                       columns: list[_Column] = _FMEDA_COLUMNS) -> None:
    ws = wb.active
    ws.title = "FMEDA"

    for row_idx, row in enumerate(rows, start=2):
        for col_idx, col in enumerate(columns, start=1):
            # Gated on the row's OWN incomplete flag, not on the value being
            # zero -- see the module docstring. A genuinely-zero rate on an
            # assessed row must still print as 0, not blank.
            value = None if (col.rate and row.incomplete) else col.getter(row)
            cell = ws.cell(row=row_idx, column=col_idx, value=value)
            if col.number_format and value is not None:
                cell.number_format = col.number_format

    _write_header(ws, columns)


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


# ----------------------------------------------- Metrics sheet, IEC 61508 --

_NOT_SET = "System parameters not set"
_NO_DATA = "No data"

_METRICS_61508_COLUMNS: list[_Column] = [
    _Column("Parameter", lambda p: p[0], 44),
    _Column("Value", lambda p: p[1], 40),
]


def _truncated_percent(ratio: float) -> str:
    """A 0..1 ratio as "89.9 %", truncated to one decimal, never rounded: a
    band is decided on the unrounded SFF, so 89.96 % must not print as
    "90.0 %" while it sits in the 60-90 band. The inner round() only strips
    float noise (0.57 x 1000 = 569.999...), at a precision far below the
    displayed digit."""
    return f"{math.floor(round(ratio * 1000, 6)) / 10:.1f} %"


def _sil_label(sil: int) -> str:
    return "Not allowed" if sil == 0 else f"SIL {sil}"


def _iec61508_metric_lines(m: dict[str, Any]) -> list[Optional[tuple]]:
    """(label, value, number format) lines of the 61508 Metrics sheet, with
    None as a blank separator line. Values are display strings wherever the
    metrics block has a null meaning "not set" / "no data" / "not reachable",
    so a reader never sees an empty cell that could mean any of the three."""
    inputs = m.get("inputs")
    sff = m.get("sff")
    band = m.get("band")
    bands = m.get("bands") or iec61508.BANDS

    lines: list[Optional[tuple]] = []
    if inputs:
        lines += [("Element type", f"Type {inputs['elementType']}", None),
                  ("Hardware fault tolerance (HFT)", inputs["hft"], None),
                  ("Target SIL", f"SIL {inputs['targetSil']}", None)]
    else:
        lines.append(("System parameters", _NOT_SET, None))
    lines.append(None)

    lines += [("Σλ_S (FIT)", m.get("sumS"), _FIT_FORMAT),
              ("Σλ_DD (FIT)", m.get("sumDD"), _FIT_FORMAT),
              ("Σλ_DU (FIT)", m.get("sumDU"), _FIT_FORMAT),
              ("SFF", _truncated_percent(sff) if sff is not None else _NO_DATA, None),
              ("SFF band", bands[band] if band is not None else _NO_DATA, None)]

    if not inputs:
        max_sil = verdict = required = _NOT_SET
        budget: Any = _NOT_SET
    else:
        target = inputs["targetSil"]
        hft = inputs["hft"]
        unreachable = m.get("targetReachable") is False
        if sff is None:
            max_sil = _NO_DATA
        else:
            max_sil = _sil_label(m.get("maxSil") or 0)
        if unreachable:
            needed = m.get("hftNeeded")
            required = (f"Not reachable at HFT {hft} (needs HFT {needed})"
                        if needed is not None else f"Not reachable at HFT {hft}")
            verdict = f"Not met: SIL {target} is not reachable at HFT {hft}"
        else:
            req = m.get("requiredSff") or 0.0
            required = (f">= {_truncated_percent(req)}" if req > 0
                        else "Any SFF (every band reaches the target)")
            if sff is None:
                verdict = _NO_DATA
            elif m.get("meetsTarget"):
                verdict = f"Meets target SIL {target}"
            else:
                verdict = f"Does not meet target SIL {target}"
        budget = m.get("duBudget") if m.get("duBudget") is not None else _NA

    lines += [("Max SIL (architectural constraints)", max_sil, None),
              ("Verdict", verdict, None),
              ("Required SFF for the target", required, None),
              ("λ_DU budget (FIT)", budget,
               _FIT_FORMAT if isinstance(budget, (int, float)) else None),
              None]

    no_effect = m.get("noEffectRows") or {}
    orphaned = m.get("orphanedRows") or {}
    lines += [("Counted rows", m.get("countedRows", 0), None),
              ("Not counted rows (represented by another row of the same mode)",
               m.get("notCountedRows", 0), None),
              ("No-effect rows (count, not in SFF)", no_effect.get("count", 0), None),
              ("No-effect rows (Failure Rate, FIT)",
               no_effect.get("failureRate", 0.0), _FIT_FORMAT),
              ("External Supply Rows (count, not in metrics)",
               (m.get("externalRows") or {}).get("count", 0), None),
              ("Incomplete Rows (count)",
               (m.get("incompleteRows") or {}).get("count", 0), None),
              ("Orphaned Rows (count)", orphaned.get("count", 0), None),
              ("Orphaned Rows (Failure Rate, FIT)",
               orphaned.get("failureRate", 0.0), _FIT_FORMAT),
              None]

    if inputs:
        table = ("IEC 61508-2:2010 Table 2 (type A element)"
                 if inputs["elementType"] == "A"
                 else "IEC 61508-2:2010 Table 3 (type B element)")
    else:
        table = ("IEC 61508-2:2010 Table 2 (type A) or Table 3 (type B), "
                 "once the element type is set")
    lines += [
        ("Max SIL from", table, None),
        ("SFF formula", "(Σλ_S + Σλ_DD) / (Σλ_S + Σλ_DD + Σλ_DU). Shown "
                        "truncated, not rounded; the band is decided on the "
                        "exact value.", None),
        ("Counting", "Each failure mode (component, mode, pin) is counted once, "
                     "through its worst row. External, orphaned, incomplete and "
                     "no-effect rows are left out of the SFF.", None),
    ]
    return lines


def _write_iec61508_metrics_sheet(wb: Workbook, metrics: dict[str, Any]) -> None:
    ws = wb.create_sheet("Metrics")
    row_idx = 2
    for line in _iec61508_metric_lines(metrics):
        if line is not None:
            label, value, number_format = line
            ws.cell(row=row_idx, column=1, value=label).font = Font(bold=True)
            value_cell = ws.cell(row=row_idx, column=2, value=value)
            if number_format and isinstance(value, (int, float)):
                value_cell.number_format = number_format
        row_idx += 1
    _write_header(ws, _METRICS_61508_COLUMNS)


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
    metrics: Optional[dict[str, Any]],
    changes: Optional[list[dict[str, Any]]] = None,
    standard: str = "ISO26262",
    iec61508_metrics: Optional[dict[str, Any]] = None,
) -> bytes:
    """The FMEDA export workbook: "FMEDA" (one row per FmedaRow, incomplete
    rows blank not zero), "Metrics" (one row per systemEffectMetrics entry
    plus the lifetimeHours/orphanedRows/incompleteRows/externalRows footer),
    and, only when the user changed any failure mode, "Mode Changes"
    (`changes`, from mode_changes()).

    `effects` is not read by the ISO 26262 sheets -- see the module docstring
    for why (interface symmetry with the endpoint's data assembly; nothing
    those sheets need is missing from `rows`/`metrics` alone).

    standard="IEC61508" (the document's safetyStandard) writes the 61508
    FMEDA columns and builds "Metrics" from `iec61508_metrics`, the
    iec61508.compute_metrics() result, which is then required; `metrics` is
    not read and may be None. The 61508 FMEDA sheet reads `effects` to tell
    orphaned rows apart in its "Counted in SFF" column.
    """
    wb = Workbook()
    if standard == "IEC61508":
        if iec61508_metrics is None:
            raise ValueError("an IEC 61508 workbook needs iec61508_metrics")
        _write_fmeda_sheet(wb, rows, _iec61508_columns(rows, effects))
        _write_iec61508_metrics_sheet(wb, iec61508_metrics)
    else:
        _write_fmeda_sheet(wb, rows)
        _write_metrics_sheet(wb, metrics or {})
    if changes:
        _write_mode_changes_sheet(wb, changes)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
