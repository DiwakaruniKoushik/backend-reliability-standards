# app/services/executors.py
"""
Where the decks actually run.

A campaign is a fault-free deck plus one deck per fault. Building them is this
service's job -- injection is safety-relevant and stays here -- but EXECUTING
them can happen in two places, and that is the only thing that differs between a
developer's machine and the deployed service:

    LocalExecutor   LTspice in this process. What a dev box does, and what the
                    tests use.
    AgentExecutor   LTspice on a paired machine that is long-polling for work.
                    What the deployed Linux container must do, because it has no
                    LTspice and cannot reach a laptop to ask.

Both take decks and return measurements keyed by fault id. Neither decides
whether anything was detected: classification, thresholds and the failure-rate
weighting stay in FaultSimulationService, so a campaign run on a laptop and a
campaign run in-process are judged by the same code. A machine with a different
LTspice build legitimately reports different physics -- that is recorded on the
run -- but it must not also produce a different verdict.

FAULT ID 0 IS THE GOLDEN DECK
    Not a special case, just a convention shared with the wave storage keys, so
    neither executor needs a separate path for it.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

from app.models.fault_simulation import MeasurementSignal
from app.services.simulators.ltspice import (
    MAX_RAW_BYTES,
    RUNAWAY_MB_PER_S,
    RUNAWAY_WINDOW,
    LTspiceSimulator,
    MissingAnalysis,
    SimResult,
    SimulatorUnavailable,
)

logger = logging.getLogger(__name__)

#: Ceiling for the fault-free run. Generous, because it has nothing to be
#: measured against yet -- there is no "normal" for this circuit until it
#: finishes, so the only safe bound is an absolute one.
GOLDEN_TIMEOUT = 600.0
#: Each fault is bounded relative to the fault-free run of the SAME circuit: a
#: fault that takes many times longer than healthy is not converging, whatever
#: "slow" means for this netlist. The floor keeps a fast circuit from giving
#: every fault an unusably tight budget.
FAULT_TIMEOUT_FLOOR = 30.0
FAULT_TIMEOUT_FACTOR = 6.0

#: A fault's `.raw` is bounded relative to the fault-free run of the SAME
#: circuit, the same way its runtime is: a fault whose output balloons past a
#: few times the healthy circuit's is diverging, whatever "large" means for this
#: netlist -- and a big-but-healthy circuit, having no fault, never trips it.
#: The floor keeps a tiny healthy `.raw` from handing every fault an unusably
#: small budget; MAX_RAW_BYTES still caps it from above.
RUNAWAY_GOLDEN_MULTIPLE = 4
RUNAWAY_FLOOR_BYTES = 64 * 1024 * 1024

#: How long the dispatcher waits for the paired machine to make PROGRESS before
#: concluding it has stopped -- gone to sleep, lost its connection, crashed. It
#: is deliberately NOT a cap on the whole campaign: a large circuit legitimately
#: runs for a long time, and the runner already bounds every deck (GOLDEN_TIMEOUT
#: for the golden, FAULT_TIMEOUT_FACTOR x it for a fault) and always returns, so
#: the campaign is guaranteed to terminate without a wall-clock ceiling on it.
#: The runner reports progress only BETWEEN decks, so this must exceed the
#: LONGEST a single deck could take -- anything shorter aborts a campaign the
#: runner is still legitimately working on, which is exactly the bug this
#: replaces (a fixed 300 + 60*decks killed any run past ~8 minutes).
AGENT_STALL_TIMEOUT = GOLDEN_TIMEOUT * FAULT_TIMEOUT_FACTOR + 300.0
AGENT_POLL_SECONDS = 1.0


@dataclass
class Deck:
    """One netlist to execute, already faulted."""

    fault_id: int
    label: str
    netlist: str


class LocalExecutor:
    """Runs every deck in this process, one at a time.

    Serial by design: LTspice parallelises internally, and running several
    instances against one machine makes each slower without finishing sooner.
    """

    def __init__(self, simulator: Optional[LTspiceSimulator] = None):
        self.simulator = simulator or LTspiceSimulator()
        #: Where these numbers came from. Read by the caller after execute() and
        #: stored on the run, because a coverage figure that cannot be traced to
        #: a simulator build is not evidence a reviewer can check.
        self.provenance: dict[str, Any] = {"ranOn": "server"}

    def execute(self, decks: list[Deck], *, tsettle: float,
                signals: list[MeasurementSignal], workdir: Path,
                progress: Optional[Callable[[int, int], None]] = None,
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
                res = self.simulator.run(
                    deck.netlist, tsettle=tsettle, signals=signals,
                    workdir=workdir / f"deck_{deck.fault_id:04d}",
                    timeout=timeout, raw_budget=raw_budget, is_golden=is_golden)
            except MissingAnalysis as exc:
                # A deck problem, not an environment one, so it becomes a FAILED
                # result rather than aborting the executor. On the golden deck
                # that is what the campaign's gate reads to stop with a reason;
                # SimulatorUnavailable still propagates, because "no LTspice
                # here" is not something a single deck can be judged on.
                res = SimResult("failed", error=str(exc))
            results[deck.fault_id] = res
            if is_golden and res.status == "ok":
                # Calibrate the fault budgets off the healthy run: its runtime
                # bounds their time, its output size bounds their `.raw`.
                fault_timeout = max(FAULT_TIMEOUT_FLOOR,
                                    res.seconds * FAULT_TIMEOUT_FACTOR)
                fault_raw_budget = min(
                    MAX_RAW_BYTES,
                    max(RUNAWAY_FLOOR_BYTES,
                        RUNAWAY_GOLDEN_MULTIPLE * res.raw_bytes))
            if progress:
                progress(n, total)
        return results


class AgentExecutor:
    """Hands the whole campaign to a paired machine and waits for its numbers.

    ONE JOB, NOT ONE PER DECK
        A fault result is only meaningful against the fault-free run of the same
        circuit on the same machine. Splitting a campaign across dispatches
        would let a runner disappear halfway and leave faults measured against a
        golden run from somewhere else.

    RUNS ON A WORKER THREAD
        The campaign is executed via asyncio.to_thread, so this cannot await.
        Mongo calls are marshalled back onto the event loop the same way the
        progress callback already is; the thread blocking is correct here,
        because waiting is all it has left to do.
    """

    def __init__(self, repo, *, runner_id: str, run_id: str, user_id: str,
                 loop: asyncio.AbstractEventLoop):
        self.repo = repo
        self.runner_id = runner_id
        self.run_id = run_id
        self.user_id = user_id
        self.loop = loop
        #: Filled in from the runner's reply. Which machine, which LTspice --
        #: two engineers on different builds can legitimately disagree, and that
        #: has to be visible on the run rather than inferred later.
        self.provenance: dict[str, Any] = {"ranOn": "runner", "runnerId": runner_id}

    def _await(self, coro, timeout: float = 30.0):
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout)

    def execute(self, decks: list[Deck], *, tsettle: float,
                signals: list[MeasurementSignal], workdir: Path,
                progress: Optional[Callable[[int, int], None]] = None,
                ) -> dict[int, SimResult]:
        # No tstop/tstep: the analysis directive travels inside each deck, so a
        # runner cannot apply a different time window to the netlist it was
        # handed. Older runners read `job["tstep"]`/`job["tstop"]` and will
        # KeyError on this payload -- they must be updated alongside the server.
        payload: dict[str, Any] = {
            "decks": [{"faultId": d.fault_id, "label": d.label,
                       "netlist": d.netlist} for d in decks],
            "tsettle": tsettle,
            "signals": [s.model_dump(by_alias=True) for s in signals],
            "goldenTimeout": GOLDEN_TIMEOUT,
            "faultTimeoutFloor": FAULT_TIMEOUT_FLOOR,
            "faultTimeoutFactor": FAULT_TIMEOUT_FACTOR,
            # Size/rate runaway budgets, carried alongside the time budgets so a
            # runner enforces the SAME guards the local executor does. Additive
            # keys -- an older runner simply ignores the ones it does not read.
            "maxRawBytes": MAX_RAW_BYTES,
            "runawayGoldenMultiple": RUNAWAY_GOLDEN_MULTIPLE,
            "runawayFloorBytes": RUNAWAY_FLOOR_BYTES,
            "runawayMbPerS": RUNAWAY_MB_PER_S,
            "runawayWindow": RUNAWAY_WINDOW,
        }
        job_id = self._await(self.repo.enqueue(
            runner_id=self.runner_id, run_id=self.run_id,
            user_id=self.user_id, payload=payload))
        logger.info("dispatched job %s (%d decks) to runner %s",
                    job_id, len(decks), self.runner_id)

        # No wall-clock cap on the campaign: wait as long as the runner keeps
        # finishing decks, and give up only when it goes quiet for longer than a
        # single deck could legitimately take -- the signature of a machine that
        # has stopped, not one that is merely slow.
        last_progress = time.monotonic()
        last_done = -1
        while True:
            status = self._await(self.repo.job_status(job_id))
            if status is None:
                raise SimulatorUnavailable(
                    "the dispatched job disappeared before it was executed")

            if status["state"] == "done":
                result = status.get("result") or {}
                self.provenance.update({
                    k: result.get(k) for k in
                    ("ltspiceVersion", "agentVersion", "hostname")
                    if result.get(k)
                })
                return self._decode(result, decks)
            if status["state"] == "failed":
                raise SimulatorUnavailable(
                    f"the paired machine could not run this campaign: "
                    f"{status.get('error') or 'no reason given'}")

            if status["done"] != last_done:
                # A deck finished: the runner is alive and moving. Reset the
                # stall clock and let the caller repaint progress.
                last_done = status["done"]
                last_progress = time.monotonic()
                if progress:
                    progress(max(1, status["done"]), status["total"] or len(decks))

            if time.monotonic() - last_progress > AGENT_STALL_TIMEOUT:
                self._await(self.repo.fail_job(
                    job_id, self.runner_id, "the runner stopped making progress"))
                raise SimulatorUnavailable(
                    "the paired machine stopped partway through this campaign -- "
                    "no deck finished for a long time. It may have gone to sleep "
                    "or lost its connection; check that the SLIKWORKS runner is "
                    "still running and try again."
                )
            time.sleep(AGENT_POLL_SECONDS)

    @staticmethod
    def _decode(result: dict[str, Any], decks: list[Deck]) -> dict[int, SimResult]:
        """Turn the runner's JSON back into SimResults.

        A deck the runner never reported becomes an explicit failure rather than
        a missing key: downstream, absent and undetected must not look alike.
        """
        out: dict[int, SimResult] = {}
        for row in result.get("results") or []:
            waves = {
                sig: (list(series.get("t") or []), list(series.get("y") or []))
                for sig, series in (row.get("waves") or {}).items()
            }
            out[int(row.get("faultId", -1))] = SimResult(
                status=row.get("status", "failed"),
                measures={k: float(v) for k, v in (row.get("measures") or {}).items()},
                warnings=list(row.get("warnings") or []),
                error=row.get("error", ""),
                seconds=float(row.get("seconds") or 0.0),
                raw_bytes=int(row.get("rawBytes") or 0),
                waves=waves,
            )
        for deck in decks:
            if deck.fault_id not in out:
                out[deck.fault_id] = SimResult(
                    status="failed",
                    error="the paired machine returned no result for this deck")
        return out
