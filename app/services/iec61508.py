# app/services/iec61508.py
"""
IEC 61508 (feature 19): the lambda split, the SFF and the SIL it supports.

WHAT THIS MODULE OWNS
    - The IEC 61508-2:2010 Table 2 (type A) and Table 3 (type B) lookups, as
      data (SIL_TABLE). The metrics response ships them, so the frontend never
      keeps a second copy that could drift.
    - The per-row split of lambda_FM into lambda_S / lambda_DD / lambda_DU
      (rates). apply_rates (fmeda_sheet_service) stores it on every row of an
      IEC 61508 sheet; compute_metrics re-derives it through the same helper,
      so the sheet and the metrics cannot disagree.
    - Which row of a failure mode counts toward the SFF
      (mark_sff_representatives), and the one system-level SFF
      (compute_metrics).

DC IS THE SAME WORD AS UNDER ISO 26262 (D19-6)
    residualCoverage keeps its None/Low/Medium/High words, and the factors are
    fmeda_math.COVERAGE_RESIDUAL (0 / 0.6 / 0.9 / 0.99). Those are exactly the
    IEC 61508-2 Table A.1 low/medium/high DC bands, so no conversion exists to
    get wrong. An unrecognised word maps to 0, the conservative reading.

ONE SYSTEM SFF, EACH FAILURE MODE ONCE (D19-2)
    A row is (failure mode x pin x system effect) and every one of a mode's
    rows carries the mode's full rate. Summing them all would count a mode
    once per effect. So each (componentId, failureModeKey, pin) group counts
    once, through its WORST row: dangerous > safe > noEffect; among dangerous
    rows the lowest DC; ties -> lowest rowNumber. Every other row of the group
    carries `sffExcludedBy` = the counted row's id. With one system effect (the
    usual 61508 case) every group has one row and nothing is excluded.

A NULL CLASS IS DANGEROUS
    A row nobody classified (the AI failed, or a placeholder) is read as
    dangerous with whatever DC it states (None for an unassessed row), so its
    whole rate lands in lambda_DU. This mirrors ISO 26262's pessimistic
    residualSafetyViolation=True default: an unassessed sheet must look
    unassessed, never report a good SFF.

BAND EDGES
    The SFF is rounded to 9 decimals (SFF_DECIMALS) before it is compared,
    and the response carries that same value, so the band, the verdict and
    the number shown can never disagree. Nine decimals is far below anything
    an engineer reads (the UI truncates to 0.1 %, so 89.96 % never shows as
    90.0 %) and far above float noise: a sheet whose SFF is exactly 90 % on
    paper (every dangerous row at Medium, say) sums to 0.8999999999999999 in
    binary floating point, and compared raw it would drop a band and a SIL.

ONE "COUNTED" MARK (live_rows / annotate_sff)
    The rows that can be counted are the LIVE ones: not external, not an
    incomplete placeholder, and under a system effect that still exists.
    annotate_sff marks the counted row of each mode among exactly those rows
    and clears the mark on every other row. apply_rates (when it stores the
    sheet), the sheet responses (with the current effects), compute_metrics
    and the Excel export all go through it, so the sheet, the metrics and
    the workbook can never name different counted rows, even after an
    effect is deleted.
"""

from __future__ import annotations

from typing import Any, Iterable, Optional

from app.services.fmeda_math import COVERAGE_RESIDUAL

#: SFF band labels, lowest first. Index i is the row of SIL_TABLE[type][i].
BANDS: list[str] = ["< 60 %", "60 % - < 90 %", "90 % - < 99 %", ">= 99 %"]

#: The lower bound (inclusive) of each band in BANDS, as a 0..1 SFF.
BAND_LOWER: list[float] = [0.0, 0.60, 0.90, 0.99]

#: IEC 61508-2:2010 Table 2 (type A) and Table 3 (type B), indexed
#: [band][hft]. The value is the highest SIL the element may claim; 0 means
#: "not allowed" (type B, HFT 0, SFF < 60 %).
SIL_TABLE: dict[str, list[list[int]]] = {
    "A": [[1, 2, 3], [2, 3, 4], [3, 4, 4], [3, 4, 4]],
    "B": [[0, 1, 2], [1, 2, 3], [2, 3, 4], [3, 4, 4]],
}

#: Decimals the SFF is rounded to before its band is looked up (see "BAND
#: EDGES" above).
SFF_DECIMALS = 9

#: Worst-first order of the classes for picking a group's counted row.
_CLASS_RANK = {"dangerous": 0, "safe": 1, "noEffect": 2}


def failure_class_of(row: dict[str, Any]) -> str:
    """The row's class, with an unset one read as dangerous (see module
    docstring, "A NULL CLASS IS DANGEROUS")."""
    value = row.get("failureClass")
    return value if value in _CLASS_RANK else "dangerous"


def dc_factor(coverage: Optional[str]) -> float:
    """The DC factor of a coverage word; unknown or missing -> 0."""
    return float(COVERAGE_RESIDUAL.get(coverage or "None", 0))


def band_index(sff: float) -> int:
    """The index into BANDS of an SFF (0..1), compared at SFF_DECIMALS so an
    SFF that is exactly a band edge on paper is never one ULP below it."""
    sff = round(sff, SFF_DECIMALS)
    if sff >= 0.99:
        return 3
    if sff >= 0.90:
        return 2
    if sff >= 0.60:
        return 1
    return 0


def max_sil(element_type: str, hft: int, sff: float) -> int:
    """The highest SIL the element supports, 0 = not allowed."""
    return SIL_TABLE[element_type][band_index(sff)][hft]


def required_sff(element_type: str, hft: int,
                 target_sil: int) -> tuple[Optional[float], Optional[int]]:
    """(lowest SFF that reaches target_sil at this type and HFT, hftNeeded).

    The first item is the lower bound of the lowest band whose cell reaches
    the target, or None when no SFF reaches it at this HFT. The second is then
    the lowest HFT at which some SFF would reach it (None when reachable here,
    or when no HFT in the table reaches it)."""
    table = SIL_TABLE[element_type]
    for band, row in enumerate(table):
        if row[hft] >= target_sil:
            return BAND_LOWER[band], None
    for other in range(len(table[0])):
        if any(row[other] >= target_sil for row in table):
            return None, other
    return None, None


def rates(base: float, failure_class: Optional[str],
          coverage: Optional[str]) -> tuple[Optional[float], Optional[float],
                                            Optional[float]]:
    """(lambda_S, lambda_DD, lambda_DU) in FIT for one row; None = N/A.

    `base` is the row's failureRateFm. safe -> S = base; dangerous (or unset)
    -> DD = base x DC, DU = base x (1 - DC), real zeros when DC is 0;
    noEffect -> all N/A. Rounded to 6 places like fmeda_math's rates."""
    cls = failure_class if failure_class in _CLASS_RANK else "dangerous"
    if cls == "safe":
        return round(base, 6), None, None
    if cls == "noEffect":
        return None, None, None
    dc = dc_factor(coverage)
    return None, round(base * dc, 6), round(base * (1 - dc), 6)


def _group_key(row: dict[str, Any]) -> tuple[str, str, Optional[int]]:
    return (str(row.get("componentId", "")),
            str(row.get("failureModeKey") or row.get("failureMode") or ""),
            row.get("pin"))


def _worst_first(row: dict[str, Any]) -> tuple[int, float, int]:
    cls = failure_class_of(row)
    # DC only orders dangerous rows: a safe or no-effect row's measure is
    # N/A (D19-4) and must not decide anything.
    dc = dc_factor(row.get("residualCoverage")) if cls == "dangerous" else 0.0
    return (_CLASS_RANK[cls], dc, int(row.get("rowNumber") or 0))


def mark_sff_representatives(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Set `sffExcludedBy` in place on camelCase dict rows (D19-2).

    The counted row of each (componentId, failureModeKey, pin) group gets
    None; every other row of the group gets the counted row's id. Returns
    the same list for convenience."""
    groups: dict[tuple, list[dict[str, Any]]] = {}
    for r in rows:
        groups.setdefault(_group_key(r), []).append(r)
    for members in groups.values():
        counted = min(members, key=_worst_first)
        for r in members:
            r["sffExcludedBy"] = None if r is counted else str(counted.get("id"))
    return rows


def live_rows(rows: list[dict[str, Any]],
              effect_ids: Iterable[str]) -> list[dict[str, Any]]:
    """The rows that can count toward the SFF: not external (F15), not an
    incomplete placeholder, and under a system effect in `effect_ids`. The
    one filter compute_metrics, annotate_sff and the export share."""
    known = {str(e) for e in effect_ids}
    return [r for r in rows
            if not r.get("external") and not r.get("incomplete")
            and r.get("systemEffectId") in known]


def annotate_sff(rows: list[dict[str, Any]],
                 effect_ids: Iterable[str]) -> list[dict[str, Any]]:
    """Set `sffExcludedBy` in place on camelCase dict rows, against the
    current system effects: the live rows (live_rows) are marked by
    mark_sff_representatives, every other row gets None (it is out of the
    SFF for its own reason: external, placeholder or orphaned, not because
    another row stands for it). Returns the same list."""
    live = live_rows(rows, effect_ids)
    live_ids = {id(r) for r in live}
    for r in rows:
        if id(r) not in live_ids:
            r["sffExcludedBy"] = None
    mark_sff_representatives(live)
    return rows


def _inputs_dict(inputs: Any) -> Optional[dict[str, Any]]:
    """The stored inputs as {elementType, hft, targetSil}, whether handed a
    model, a dict (either key style) or None."""
    if inputs is None:
        return None
    if hasattr(inputs, "model_dump"):
        inputs = inputs.model_dump(by_alias=True)
    element_type = inputs.get("elementType", inputs.get("element_type"))
    target = inputs.get("targetSil", inputs.get("target_sil"))
    if element_type not in SIL_TABLE or inputs.get("hft") is None or target is None:
        return None
    return {"elementType": element_type, "hft": int(inputs["hft"]),
            "targetSil": int(target)}


def compute_metrics(rows: list[dict[str, Any]], effects: list[dict[str, Any]],
                    inputs: Any = None) -> dict[str, Any]:
    """The one system-level IEC 61508 metrics block (frontend type
    `Iec61508Metrics`, types/fmedaSheet.ts).

    `rows` are the stored camelCase sheet rows, `effects` the document's
    system effects, `inputs` its Iec61508Inputs (model or dict) or None while
    they are not set. Exclusions mirror fmeda_metrics.compute_metrics:
      - external rows (F15) first: outside the item, never in any total;
      - orphaned rows (their system effect was deleted): out of the SFF,
        reported under orphanedRows;
      - incomplete placeholder rows: reported under incompleteRows. They carry
        zero rate, so they cannot move the SFF, and they are not counted as
        assessed rows either.
    The counted row of each mode is re-derived here from the rows given
    through annotate_sff (stored sffExcludedBy flags are not trusted: the
    effect set may have changed since they were written), and its lambdas
    are re-derived through
    rates(), the same helper apply_rates stores them with. A noEffect counted
    row is left out of the SFF and reported under noEffectRows.
    """
    external = [r for r in rows if r.get("external")]
    rows = [r for r in rows if not r.get("external")]
    known_ids = {str(e.get("id", "")) for e in effects}
    orphaned = [r for r in rows if r.get("systemEffectId") not in known_ids]
    incomplete = [r for r in rows if r.get("incomplete")]

    live = live_rows(annotate_sff([dict(r) for r in rows], known_ids),
                     known_ids)
    representatives = [r for r in live if r.get("sffExcludedBy") is None]
    not_counted = len(live) - len(representatives)

    sum_s = sum_dd = sum_du = 0.0
    counted: list[tuple[dict[str, Any], float]] = []
    no_effect_count = 0
    no_effect_rate = 0.0
    for r in representatives:
        base = float(r.get("failureRateFm") or 0.0)
        cls = failure_class_of(r)
        if cls == "noEffect":
            no_effect_count += 1
            no_effect_rate += base
            continue
        s, dd, du = rates(base, cls, r.get("residualCoverage"))
        sum_s += s or 0.0
        sum_dd += dd or 0.0
        sum_du += du or 0.0
        counted.append((r, du or 0.0))

    # Floored like fmeda_metrics: a negative rate is corrupted input, and
    # left alone it would push the SFF outside 0..1.
    sum_s, sum_dd, sum_du = (max(0.0, sum_s), max(0.0, sum_dd),
                             max(0.0, sum_du))
    total = sum_s + sum_dd + sum_du
    # Zero denominator -> no data, never 100 %: an empty sheet has shown
    # nothing to be safe. Rounded once, here, and the band is looked up on
    # this same value (see "BAND EDGES").
    sff = (round((sum_s + sum_dd) / total, SFF_DECIMALS) if total > 0
           else None)
    band = band_index(sff) if sff is not None else None

    params = _inputs_dict(inputs)
    sil = target = meets = req = reachable = hft_needed = budget = None
    if params is not None:
        target = params["targetSil"]
        req, hft_needed = required_sff(params["elementType"], params["hft"],
                                       target)
        reachable = req is not None
        if sff is not None:
            sil = max_sil(params["elementType"], params["hft"], sff)
            meets = sil >= target
        if req is not None:
            # The largest sum of lambda_DU that still meets the required SFF
            # with the total unchanged: a safety measure moves rate from DU
            # to DD, it does not remove it.
            budget = round((1 - req) * total, 6)

    top = sorted((pair for pair in counted if pair[1] > 0),
                 key=lambda pair: (-pair[1], int(pair[0].get("rowNumber") or 0)))[:5]

    return {
        "standard": "IEC61508",
        "inputs": params,
        "bands": list(BANDS),
        "silTable": {k: [list(row) for row in v] for k, v in SIL_TABLE.items()},
        "sumS": round(sum_s, 6),
        "sumDD": round(sum_dd, 6),
        "sumDU": round(sum_du, 6),
        "sff": sff,
        "band": band,
        "maxSil": sil,
        "targetSil": target,
        "meetsTarget": meets,
        "requiredSff": req,
        "targetReachable": reachable,
        "hftNeeded": hft_needed,
        "duBudget": budget,
        "topDuContributors": [{
            "rowId": str(r.get("id", "")),
            "componentName": str(r.get("componentName", "")),
            "failureMode": str(r.get("failureMode", "")),
            "systemEffectTitle": str(r.get("systemEffectTitle", "")),
            "lambdaDU": du,
        } for r, du in top],
        "countedRows": len(counted),
        "notCountedRows": not_counted,
        "noEffectRows": {"count": no_effect_count,
                         "failureRate": round(no_effect_rate, 6)},
        "orphanedRows": {
            "count": len(orphaned),
            "failureRate": round(
                sum(float(r.get("failureRateFm") or 0.0) for r in orphaned), 6),
        },
        "incompleteRows": {
            "count": len(incomplete),
            "componentIds": sorted({
                str(r.get("componentId")) for r in incomplete
                if r.get("componentId")}),
        },
        "externalRows": {
            "count": len(external),
            "componentIds": sorted({
                str(r.get("componentId")) for r in external
                if r.get("componentId")}),
        },
    }
