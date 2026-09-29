# app/services/simulators/per_deck.py
"""Campaign behaviour for engines whose natural unit is one deck.

WHY THIS IS NOT INSIDE LTSPICE
    The golden-first ordering and the budget calibration are not properties of
    LTspice; they are properties of running a campaign one deck at a time. The
    likeliest third engine (ngspice) is per-deck too and inherits this unchanged.
    An engine that runs a whole campaign in one session -- Altium, which pays its
    startup once -- implements run_campaign directly instead.

THE BUDGETS ARE CALIBRATED, NOT FIXED
    A fault is bounded relative to the fault-free run of the SAME circuit: its
    runtime bounds their time, its output size bounds their raw file. "Slow" and
    "large" mean nothing absolute for an arbitrary netlist.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional

from app.models.fault_simulation import MeasurementSignal
from app.services.simulators.base import MAX_RAW_BYTES, MissingAnalysis, SimResult

#: Ceiling for the fault-free run. Generous, because it has nothing to be
#: measured against yet -- there is no "normal" for this circuit until it
#: finishes, so the only safe bound is an absolute one.
GOLDEN_TIMEOUT = 600.0
FAULT_TIMEOUT_FLOOR = 30.0
FAULT_TIMEOUT_FACTOR = 6.0
RUNAWAY_GOLDEN_MULTIPLE = 4
RUNAWAY_FLOOR_BYTES = 64 * 1024 * 1024


class PerDeckEngine:
    """Runs every deck in this process, one at a time.

    Serial by design: a simulator parallelises internally, and running several
    instances against one machine makes each slower without finishing sooner.
    """

    def run_deck(self, netlist: str, *, tsettle: float, signals, workdir: Path,
                 timeout: float, raw_budget: int, is_golden: bool) -> SimResult:
        raise NotImplementedError

    def close(self) -> None:
        """Nothing to release: each deck is its own process."""

    def run_campaign(self, decks, *, tsettle: float,
                     signals: list[MeasurementSignal], workdir: Path,
                     progress: Optional[Callable[[int, int], None]] = None,
                     op_point=None, op_point_save_all: bool = False,
                     ) -> dict[int, SimResult]:
        results: dict[int, SimResult] = {}
        total = len(decks)
        # The golden deck sets the budgets for the rest, so it must go first.
        ordered = sorted(decks, key=lambda d: d.fault_id)
        fault_timeout = FAULT_TIMEOUT_FLOOR
        # Until the golden run proves the healthy output size, faults get the
        # absolute cap; the golden run itself always gets the absolute cap.
        fault_raw_budget = MAX_RAW_BYTES

        for n, deck in enumerate(ordered, start=1):
            is_golden = deck.fault_id == 0
            timeout = GOLDEN_TIMEOUT if is_golden else fault_timeout
            raw_budget = MAX_RAW_BYTES if is_golden else fault_raw_budget
            try:
                # Feature 10 D3: only the golden deck gets the operating-point
                # probes, and only when there is something to pass -- so a fake
                # engine in the tests that does not accept these keywords still
                # works for every campaign that measures no operating point.
                if is_golden and op_point:
                    res = self.run_deck(
                        deck.netlist, tsettle=tsettle, signals=signals,
                        workdir=workdir / f"deck_{deck.fault_id:04d}",
                        timeout=timeout, raw_budget=raw_budget, is_golden=is_golden,
                        op_point=op_point, op_point_save_all=op_point_save_all)
                else:
                    res = self.run_deck(
                        deck.netlist, tsettle=tsettle, signals=signals,
                        workdir=workdir / f"deck_{deck.fault_id:04d}",
                        timeout=timeout, raw_budget=raw_budget, is_golden=is_golden)
            except MissingAnalysis as exc:
                # A deck problem, not an environment one, so it becomes a FAILED
                # result rather than aborting the campaign. SimulatorUnavailable
                # still propagates: "no simulator here" is not something a single
                # deck can be judged on.
                res = SimResult("failed", error=str(exc))
            results[deck.fault_id] = res
            if is_golden and res.status == "ok":
                fault_timeout = max(FAULT_TIMEOUT_FLOOR,
                                    res.seconds * FAULT_TIMEOUT_FACTOR)
                fault_raw_budget = min(
                    MAX_RAW_BYTES,
                    max(RUNAWAY_FLOOR_BYTES,
                        RUNAWAY_GOLDEN_MULTIPLE * res.raw_bytes))
            if progress:
                progress(n, total)
        return results
