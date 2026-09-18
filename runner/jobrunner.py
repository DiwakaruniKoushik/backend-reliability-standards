"""Execute one dispatched campaign on this machine.

DELIBERATELY THIN
    All it does is decode the job, hand the decks to the SAME LocalExecutor the
    server uses when LTspice sits next to it, and encode what comes back. There
    is no measurement code, no decimation and no timeout policy here -- one
    implementation, not two that have to be kept in agreement across a wire.

WHAT IT DOES NOT DO
    It never classifies. Nothing here decides whether a fault was detected or
    what the coverage is; it reports measurements and the server judges them.
"""
from __future__ import annotations

import logging
import shutil
from pathlib import Path
from typing import Any, Callable, Optional

from app.models.fault_simulation import MeasurementSignal
from app.services.executors import Deck, LocalExecutor
from app.services.simulators.registry import DEFAULT_SIMULATOR, get

from runner import logsetup

log = logging.getLogger(logsetup.LOGGER_NAME)


def _decks(job: dict[str, Any]) -> list[Deck]:
    return [
        Deck(fault_id=int(d["faultId"]), label=d.get("label", ""),
             netlist=d["netlist"])
        for d in job.get("decks") or []
    ]


def _signals(job: dict[str, Any]) -> list[MeasurementSignal]:
    return [MeasurementSignal.model_validate(s) for s in job.get("signals") or []]


def execute_job(job: dict[str, Any], exe: str, work_root: Path,
                simulator: Optional[str] = None,
                on_progress: Optional[Callable[[int, int], None]] = None,
                ) -> list[dict[str, Any]]:
    """Run every deck and return one row per deck, ready to POST.

    The scratch directory is removed afterwards whatever happened: the decks are
    someone's circuit, and they have no reason to outlive the campaign.
    """
    decks = _decks(job)
    if not decks:
        raise ValueError("job contained no decks")

    workdir = Path(work_root) / str(job.get("jobId", "job"))
    workdir.mkdir(parents=True, exist_ok=True)
    try:
        # The engine comes from the registry, named by the job. Constructing one
        # directly here would mean this file had to change for every simulator,
        # which is exactly what the plugin system exists to avoid.
        name = simulator or DEFAULT_SIMULATOR
        results = LocalExecutor(get(name).engine(exe=exe)).execute(
            decks,
            tsettle=float(job.get("tsettle") or 0.0),
            signals=_signals(job), workdir=workdir, progress=on_progress,
        )
    finally:
        shutil.rmtree(workdir, ignore_errors=True)

    rows: list[dict[str, Any]] = []
    for deck in decks:
        res = results.get(deck.fault_id)
        if res is None:
            rows.append({"faultId": deck.fault_id, "status": "failed",
                         "error": "no result was produced for this deck"})
            continue
        rows.append({
            "faultId": deck.fault_id,
            "status": res.status,
            "measures": res.measures,
            "warnings": res.warnings,
            "error": res.error,
            "seconds": res.seconds,
            "waves": {sig: {"t": t, "y": y} for sig, (t, y) in res.waves.items()},
        })
    log.info("job %s: %d deck(s) executed", job.get("jobId"), len(rows))
    return rows
