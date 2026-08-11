# app/services/fmeda_sheet_service.py
"""
Build the FMEDA form sheet from what the document already knows.

CARTESIAN, LIKE FMEDA
    One row per (component, failure mode, system effect). A mode that is a
    single line in the failure-mode table becomes one row per effect here.

WHAT GENERATION DOES AND DOES NOT DECIDE
    It states facts: lambda, alpha, lambda x alpha, and what the simulation
    observed. It asserts NO safety judgement -- every row is left at
    FmedaRow's default residualSafetyViolation (True, "needs evaluation") with
    an empty rationale, so a sheet that has not been through the AI or a human
    is visibly undecided rather than quietly claiming everything is safe.

THE LOCAL EFFECT
    For a simulated mode it is the campaign's own reason string, the same text
    the results table shows. For a mode with no circuit representation it says
    so, because the row still carries failure rate and must appear.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from app.models.fmeda_sheet import FmedaRow, FmedaSheet

logger = logging.getLogger(__name__)

NOT_SIMULATED = ("not simulated - this failure mode has no circuit "
                 "representation, or was not part of the last campaign")


class FmedaSheetService:
    """Pure with respect to the database: handed rows, returns a sheet."""

    def generate(
        self,
        document_id: str,
        components: list[dict[str, Any]],
        effects: list[dict[str, Any]],
        run: Optional[dict[str, Any]] = None,
    ) -> FmedaSheet:
        sheet = FmedaSheet(
            documentId=document_id,
            generatedAt=datetime.now(timezone.utc).isoformat(),
            simulationRunId=(run or {}).get("id"),
        )

        if not effects:
            sheet.warnings.append(
                "no system effect has been defined, so no rows could be "
                "generated; add at least one on the Effects step")
            return sheet

        by_fault = self._index_simulation(run)
        number = 0

        for comp in components:
            comp_id = str(comp.get("id", ""))
            name = (comp.get("name") or "").strip()
            breakdown = comp.get("breakdown") or {}
            # lambda_op is INSIDE breakdown, alongside the mode split -- not on
            # the component root. Reading it from the root yields 0.0 silently
            # and every failure rate in the sheet comes out zero.
            lam = float(breakdown.get("lambda_op") or 0.0)
            modes = breakdown.get("modes") or []

            for m in modes:
                mode = m.get("mode", "")
                alpha = float(m.get("percent") or 0.0)
                fm_rate = float(m.get("lambda_mode") or m.get("lambdaMode") or 0.0)
                observed = by_fault.get((name.lower(), mode))

                for eff in effects:
                    number += 1
                    sheet.rows.append(FmedaRow(
                        id=f"row_{uuid.uuid4().hex[:10]}",
                        rowNumber=number,
                        componentId=comp_id,
                        componentName=name,
                        componentFailureRate=lam,
                        failureMode=mode,
                        failureModeDistribution=alpha,
                        failureRateFm=fm_rate,
                        localEffect=(observed["text"] if observed else NOT_SIMULATED),
                        simulated=observed is not None,
                        simulationDetected=(observed["detected"] if observed else None),
                        systemEffectId=str(eff.get("id", "")),
                        systemEffectTitle=str(eff.get("title", "")),
                    ))

        return sheet

    @staticmethod
    def _index_simulation(run: Optional[dict[str, Any]]) -> dict:
        """(designator, mode) -> what the campaign observed.

        Keyed case-insensitively on the designator: the netlist and the BOM
        disagree about case ("RB" vs "Rb") and a case-sensitive lookup would
        silently mark every simulated mode as not simulated.
        """
        out: dict[tuple[str, str], dict[str, Any]] = {}
        for r in (run or {}).get("runs") or []:
            if r.get("status") != "ok":
                continue
            reasons = r.get("reasons") or []
            out[(str(r.get("designator", "")).lower(), r.get("mode", ""))] = {
                "text": reasons[0] if reasons else "simulated",
                "detected": bool(r.get("detected")),
            }
        return out
