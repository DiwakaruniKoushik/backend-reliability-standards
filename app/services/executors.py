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
from app.models.operating_point import OpProbe
from app.services.simulators.ltspice import (
    MAX_RAW_BYTES,
    RUNAWAY_MB_PER_S,
    RUNAWAY_WINDOW,
    SimResult,
    SimulatorUnavailable,
)
from app.services.simulators.per_deck import (
    FAULT_TIMEOUT_FACTOR,
    FAULT_TIMEOUT_FLOOR,
    GOLDEN_TIMEOUT,
    RUNAWAY_FLOOR_BYTES,
    RUNAWAY_GOLDEN_MULTIPLE,
)
from app.services.simulators.registry import DEFAULT_SIMULATOR, get

logger = logging.getLogger(__name__)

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
    """Runs a campaign in this process.

    WHERE, NOT WHICH
        Which engine runs is the registry's decision; this class only knows that
        it runs here rather than on a paired machine.
    """

    def __init__(self, simulator=None, *, simulator_name: str = DEFAULT_SIMULATOR):
        if simulator is None:
            simulator = get(simulator_name).engine()
        self.simulator = simulator
        #: Where these numbers came from. Read by the caller after execute() and
        #: stored on the run, because a coverage figure that cannot be traced to
        #: a simulator build is not evidence a reviewer can check.
        self.provenance: dict[str, Any] = {
            "ranOn": "server", "simulator": getattr(simulator, "name", None)}

    def target_engine(self):
        """The engine these decks will run on, for checks made before they do."""
        return self.simulator

    def _stamp_version(self) -> None:
        """Record the engine's build next to its name.

        A runner has always reported its simulator version; a campaign run on
        the server did not, so the same coverage figure was traceable to a
        build only when it happened to run elsewhere. Read at execute() rather
        than construction because reading a version can start a process, and
        an executor built only to be inspected should not pay for that.

        Best effort: provenance must never be the reason a campaign fails, so a
        stub engine or an unreadable version simply records nothing.
        """
        version = getattr(self.simulator, "version", None)
        exe = getattr(self.simulator, "exe", None)
        if not callable(version) or not exe:
            return
        try:
            got = version(exe)
        except Exception:                                        # noqa: BLE001
            logger.warning("could not read the %s version",
                           self.provenance.get("simulator"), exc_info=True)
            return
        if got:
            self.provenance["simulatorVersion"] = got

    def execute(self, decks: list[Deck], *, tsettle: float,
                signals: list[MeasurementSignal], workdir: Path,
                progress: Optional[Callable[[int, int], None]] = None,
                op_point: Optional[list[OpProbe]] = None,
                op_point_save_all: bool = False,
                ) -> dict[int, SimResult]:
        self._stamp_version()
        # Feature 10 D6/D7: the probes go to the engine only when it has
        # declared it can measure an operating point. An engine without that
        # capability (a fake or a future engine; LTspice, Altium and ngspice
        # all have it) must never see these keywords -- passing
        # them unconditionally would mean every engine has to accept and
        # ignore arguments it does not understand, which is exactly the
        # coupling capability flags exist to avoid.
        kwargs: dict[str, Any] = {}
        if op_point and getattr(getattr(self.simulator, "capabilities", None),
                                "op_point", False):
            kwargs = {"op_point": op_point, "op_point_save_all": op_point_save_all}
        try:
            return self.simulator.run_campaign(
                decks, tsettle=tsettle, signals=signals, workdir=workdir,
                progress=progress, **kwargs)
        finally:
            # A GUI engine holds its files open; the campaign's scratch
            # directory cannot be removed until it lets go.
            self.simulator.close()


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
                 loop: asyncio.AbstractEventLoop,
                 simulator_name: str = DEFAULT_SIMULATOR):
        self.repo = repo
        self.runner_id = runner_id
        self.run_id = run_id
        self.user_id = user_id
        self.loop = loop
        #: Sent with the job so the machine builds the right engine. It only
        #: ever names a simulator that machine advertised, because dispatch
        #: filtered on exactly that.
        self.simulator_name = simulator_name
        # No engine object lives here -- the campaign runs on the paired
        # machine, not in this process -- so the simulator this executor was
        # dispatched for is recorded by name instead, the same way LocalExecutor
        # records the engine it actually holds.
        #: Filled in from the runner's reply. Which machine, which LTspice --
        #: two engineers on different builds can legitimately disagree, and that
        #: has to be visible on the run rather than inferred later.
        self.provenance: dict[str, Any] = {
            "ranOn": "runner", "runnerId": runner_id, "simulator": simulator_name}

    def target_engine(self):
        """The engine the paired machine will build for this job.

        Constructed here only so its declared capabilities can be read before
        dispatch; nothing runs on it in this process.
        """
        return get(self.simulator_name).engine()

    def _await(self, coro, timeout: float = 30.0):
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout)

    def execute(self, decks: list[Deck], *, tsettle: float,
                signals: list[MeasurementSignal], workdir: Path,
                progress: Optional[Callable[[int, int], None]] = None,
                op_point: Optional[list[OpProbe]] = None,
                op_point_save_all: bool = False,
                ) -> dict[int, SimResult]:
        # No tstop/tstep: the analysis directive travels inside each deck, so a
        # runner cannot apply a different time window to the netlist it was
        # handed. Older runners read `job["tstep"]`/`job["tstop"]` and will
        # KeyError on this payload -- they must be updated alongside the server.
        payload: dict[str, Any] = {
            "decks": [{"faultId": d.fault_id, "label": d.label,
                       "netlist": d.netlist} for d in decks],
            # Which simulator to build. An agent from before this field existed
            # ignores it and runs its only engine, which is the same one the
            # server would have chosen for it.
            "simulator": self.simulator_name,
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
        if op_point:
            # Feature 10 D6: additive keys, sent only when there is something
            # to measure. An older runner that does not read `opPoint` simply
            # ignores it and completes the campaign without an operating
            # point on the golden deck -- it does not fail.
            payload["opPoint"] = [p.model_dump(by_alias=True) for p in op_point]
            payload["opPointSaveAll"] = op_point_save_all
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
                # `simulator` from the reply overwrites the name this job was
                # dispatched for: what the machine says it ran is the evidence.
                # `ltspiceVersion` is still copied: an older runner sends only
                # that, and older readers of `executedOn` look for it.
                self.provenance.update({
                    k: result.get(k) for k in
                    ("simulator", "simulatorVersion", "ltspiceVersion",
                     "agentVersion", "hostname")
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
                # Feature 10 D6: absent on a fault deck and on any row from a
                # runner that predates this feature -- both read as "no
                # operating point," not as a failure.
                op_point=row.get("opPoint"),
            )
        for deck in decks:
            if deck.fault_id not in out:
                out[deck.fault_id] = SimResult(
                    status="failed",
                    error="the paired machine returned no result for this deck")
        return out
