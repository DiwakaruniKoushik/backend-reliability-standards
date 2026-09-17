# app/api/v1/fault_simulation.py
"""
Fault-simulation endpoints. The router carries no prefix; main.py mounts it.

THE PLAN ENDPOINT IS THE IMPORTANT ONE
    It needs no simulator, returns instantly, and states what share of the
    document's failure rate a simulation could examine at all. That number has
    to be read alongside any coverage figure, so it is available before anyone
    commits to a campaign -- and it is useful even where LTspice is absent.

WHY RUNS EXECUTE IN THE BACKGROUND
    LTspice is deliberately run one campaign at a time, and a real circuit can
    take minutes per fault. Holding a request open for that is not viable, so a
    run is created, executed on a worker thread, and polled.

WHERE LTSPICE HAS TO BE
    On the machine running this process. It is a native Windows/macOS binary and
    cannot run on a Linux container, so a deployed instance will report it
    unavailable until execution is dispatched to a paired machine. The plan
    endpoint keeps working regardless.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Annotated, Any, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status

from app.config import settings
from app.deps import get_db, verify_supabase_token
from app.engine.injection import (
    InjectionError,
    InjectionSpec,
    build_inventory,
    strip_simulation_directives,
)
from app.models.fault_simulation import (
    FaultPlan,
    SimulationRequest,
    SimulationState,
)
from app.repositories.fault_run_repo import FaultRunRepo
from app.repositories.netlist_import_repo import NetlistImportRepo
from app.repositories.reliability_component_repo import ReliabilityComponentRepo
from app.repositories.reliability_document_repo import ReliabilityDocumentRepo
from app.repositories.runner_repo import RunnerRepo
from app.services.executors import AgentExecutor, LocalExecutor
from app.services.fault_plan_service import FaultPlanService
from app.services.fault_simulation_service import (
    FaultSimulationService,
    GoldenFailed,
)
from app.services.simulators import SimulatorUnavailable, UnmeasurableSignal, find_ltspice
from app.services.simulators.ltspice import can_measure_current, tran_directive
from app.services.simulators.registry import DEFAULT_SIMULATOR, get as _spec

logger = logging.getLogger(__name__)
router = APIRouter()

_PLANNER = FaultPlanService()


async def _load_context(db, document_id: str) -> tuple[dict, str, str]:
    """Document, netlist text, and the import id it came from."""
    doc = await ReliabilityDocumentRepo(db).get(document_id)
    if doc is None:
        raise HTTPException(404, f"reliability standards document {document_id} not found")

    imports = NetlistImportRepo(db)
    latest = await imports.get_latest_by_document(document_id)
    if latest is None:
        raise HTTPException(
            409,
            "this document has no netlist. Fault simulation needs the circuit, "
            "and only documents whose components were imported from a netlist "
            "file have one stored. Re-import the netlist to enable simulation.",
        )
    content = latest.get("content")
    if not content:
        raise HTTPException(409, "the stored netlist import has no content")
    return doc, content, str(latest.get("id") or latest.get("_id"))


@router.get("/reliability-standards/{document_id}/simulation/capability")
async def capability(
    document_id: str,
    user: Annotated[dict, Depends(verify_supabase_token)],
    db=Depends(get_db),
) -> dict[str, Any]:
    """Whether this document can be simulated, and by this server.

    Split deliberately: "you have no netlist" and "this server has no LTspice"
    are different problems with different fixes, and a single boolean would
    conflate them.
    """
    imports = NetlistImportRepo(db)
    latest = await imports.get_latest_by_document(document_id)
    exe = find_ltspice()

    # Two ways decks can run, reported separately because they have different
    # fixes: install LTspice here (a dev box), or pair a machine (deployed).
    #
    # This MUST make the same choice as start_simulation, or the badge says
    # "runs on this server" while the campaign is dispatched to a laptop -- and
    # the one place that difference shows up is the LTspice version on the
    # result, which nobody would think to question.
    prefer_runner = settings.PREFER_RUNNER or exe is None
    runners = await RunnerRepo(db).online_for_user(
        str(user.get("id", ""))) if prefer_runner else []
    runner = runners[0] if runners else None

    if runner:
        where, detail = "runner", None
    elif exe:
        where, detail = "server", None
    else:
        where, detail = None, (
            "LTspice is a native Windows/macOS binary and cannot run on this "
            "server. Pair a computer that has it installed and keep the "
            "SLIKWORKS runner going there. Planning and coverage accounting "
            "work either way."
        )

    return {
        "hasNetlist": latest is not None,
        "netlistImportId": str(latest.get("id")) if latest else None,
        "simulatorAvailable": bool(exe or runner),
        "simulator": _spec(DEFAULT_SIMULATOR).label if (exe or runner) else None,
        "runsOn": where,
        "runner": ({"id": runner["id"], "hostname": runner["hostname"],
                    "ltspiceVersion": (runner.get("capabilities") or {}).get(
                        "ltspiceVersion")}
                   if runner else None),
        "detail": detail,
    }


@router.post("/reliability-standards/{document_id}/simulation/plan",
             response_model=FaultPlan)
async def build_plan(
    document_id: str,
    user: Annotated[dict, Depends(verify_supabase_token)],
    supply_net: str | None = None,
    require_confirmed: bool = True,
    db=Depends(get_db),
) -> FaultPlan:
    _doc, netlist, import_id = await _load_context(db, document_id)
    components = await ReliabilityComponentRepo(db).list_by_document(document_id)
    return _PLANNER.build(
        document_id=document_id, components=components, netlist_text=netlist,
        netlist_import_id=import_id, supply_net=supply_net,
        require_confirmed=require_confirmed,
    )


@router.get("/reliability-standards/{document_id}/simulation/measurables")
async def measurables(
    document_id: str,
    user: Annotated[dict, Depends(verify_supabase_token)],
    db=Depends(get_db),
) -> dict[str, Any]:
    """What this circuit can be measured at: nets for voltages, parts for currents.

    Derived from the stored netlist, so the choices are always the real nodes of
    the real circuit rather than free text a user has to spell correctly.

    Ground is left out of the voltage list (v(0) is zero by definition), and the
    current list only offers parts LTspice can report a SINGLE branch current
    for -- a transistor reports Ib/Ic/Ie separately and has no plain I(Q1), so
    offering it would be offering a choice that can only fail.
    """
    _doc, netlist, _ = await _load_context(db, document_id)
    net, _ = strip_simulation_directives(netlist)
    inv = build_inventory(net)
    return {
        #: The deck's own analysis directive, shown rather than asked for: the
        #: time window is whatever the uploaded netlist says, and a user who
        #: cannot see it has no way to tell why a run resolved what it did.
        #: null means the deck has none and cannot be simulated.
        "tran": tran_directive(net),
        "nodes": [n for n in inv.nodes if n != "0"],
        "devices": [
            {"designator": c.designator, "type": c.ctype,
             "value": c.value or c.model or ""}
            for c in inv.components if can_measure_current(c.designator)
        ],
        "unmeasurableDevices": [
            {"designator": c.designator, "type": c.ctype,
             "reason": "reports per-terminal currents, not one branch current"}
            for c in inv.components if not can_measure_current(c.designator)
        ],
    }


@router.post("/reliability-standards/{document_id}/simulation/preview")
async def preview_fault(
    document_id: str,
    body: dict[str, Any],
    user: Annotated[dict, Depends(verify_supabase_token)],
    db=Depends(get_db),
) -> dict[str, str]:
    """The faulted netlist for one fault, so a surprising result is diagnosable."""
    _doc, netlist, _ = await _load_context(db, document_id)
    try:
        spec = InjectionSpec(
            designator=body["designator"], mode=body["mode"],
            mode_group=body.get("modeGroup", ""), pin=body.get("pin"),
            supply_net=body.get("supplyNet"),
            params={k: float(v) for k, v in (body.get("params") or {}).items()},
        )
    except KeyError as exc:
        raise HTTPException(422, f"missing field: {exc}") from exc
    try:
        return {"netlist": _PLANNER.preview(netlist, spec)}
    except InjectionError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/reliability-standards/{document_id}/simulation",
             status_code=status.HTTP_202_ACCEPTED)
async def start_simulation(
    document_id: str,
    request: SimulationRequest,
    background: BackgroundTasks,
    user: Annotated[dict, Depends(verify_supabase_token)],
    db=Depends(get_db),
) -> dict[str, Any]:
    doc, netlist, import_id = await _load_context(db, document_id)

    # Decide WHERE this will run before doing any work, so an impossible
    # campaign is refused up front instead of becoming a run that errors a
    # moment later. Local LTspice wins when present -- that is a dev box, and
    # not making a round trip to a paired machine is both faster and simpler.
    # PREFER_RUNNER overrides that, which is the only way a machine that HAS
    # LTspice can exercise the path production takes.
    use_runner = settings.PREFER_RUNNER or find_ltspice() is None
    runner_id = await _choose_runner(db, user) if use_runner else None

    components = await ReliabilityComponentRepo(db).list_by_document(document_id)
    plan = _PLANNER.build(
        document_id=document_id, components=components, netlist_text=netlist,
        netlist_import_id=import_id, supply_net=request.supply_net,
        require_confirmed=request.require_confirmed,
    )
    if not plan.faults:
        raise HTTPException(
            409,
            "no failure mode in this document can be injected into its netlist. "
            f"{len(plan.excluded)} mode(s) were excluded -- see the plan endpoint "
            "for the reason against each.",
        )

    # Narrow to the user's chosen faults. Anything left out becomes an explicit
    # exclusion rather than vanishing, so the denominator is unchanged.
    plan = _PLANNER.restrict_to(plan, request.faults)
    if not plan.faults:
        raise HTTPException(
            422, "none of the selected faults are injectable for this document")

    # Reject an unmeasurable request now, rather than after the golden run.
    try:
        from app.services.simulators.ltspice import save_vectors
        save_vectors(request.signals)
    except UnmeasurableSignal as exc:
        raise HTTPException(422, str(exc)) from exc

    # Same reasoning for the analysis directive: the deck supplies it now, so a
    # deck without one can be refused here instead of becoming a campaign that
    # starts, runs the golden deck and only then discovers there is nothing to
    # simulate. Checked against the STRIPPED text, because a `tran` written
    # inside a `.control` block is an ngspice idiom that does not survive.
    tran = tran_directive(strip_simulation_directives(netlist)[0])
    if tran is None:
        raise HTTPException(
            422,
            "this document's netlist has no .tran directive, so there is no "
            "analysis to run. The time window comes from the deck itself -- add "
            "a line such as '.tran 0 200u 0 1n' (the fourth field is the "
            "maximum timestep) and re-upload it.",
        )

    repo = FaultRunRepo(db)
    run = await repo.create(
        document_id=document_id, project_id=str(doc.get("projectId", "")),
        netlist_import_id=import_id, state=SimulationState.RUNNING.value,
        total_lambda=plan.total_lambda, excluded_lambda=plan.excluded_lambda,
        excluded=[e.model_dump(by_alias=True) for e in plan.excluded],
        run_count=len(plan.faults),
        # Recorded from the PLAN, not the request: `faults` may have been empty
        # (meaning "all"), and what actually ran is the useful thing to restore.
        settings={
            "signals": [s.model_dump(by_alias=True) for s in request.signals],
            #: The directive the decks actually carried, not a pair of numbers
            #: this service chose. Recorded verbatim because it is the whole
            #: time window -- stop time, maximum timestep and any `uic` /
            #: `startup` modifier -- and a stored coverage figure is not
            #: interpretable without it.
            "tran": tran,
            "tsettle": request.tsettle,
            "supplyNet": request.supply_net,
            "faults": [f.label for f in plan.faults],
            "thresholds": request.thresholds or {},
        },
    )
    background.add_task(_execute, db, run["id"], netlist, plan, request,
                        runner_id, str(user.get("id", "")))
    return {
        "id": run["id"],
        "state": run["state"],
        "runCount": len(plan.faults),
        "excludedCount": len(plan.excluded),
        "injectableShare": plan.injectable_share,
        #: null when it runs in-process, so a caller can tell the two apart.
        "runnerId": runner_id,
    }


async def _choose_runner(db, user: dict[str, Any]) -> str:
    """Pick a paired machine for this user, or explain why there is none.

    Most recently seen wins -- with several machines paired, the one that just
    checked in is the one most likely to still be awake.
    """
    runners = await RunnerRepo(db).online_for_user(str(user.get("id", "")))
    if not runners:
        raise HTTPException(
            503,
            "No machine is available to run this simulation. LTspice is a "
            "native Windows/macOS binary and cannot run on this server, so it "
            "runs on a computer you have paired. Start the SLIKWORKS runner on "
            "a machine that has LTspice installed, then try again.",
        )
    return runners[0]["id"]


async def _execute(db, run_id: str, netlist: str, plan: FaultPlan,
                   request: SimulationRequest,
                   runner_id: Optional[str] = None,
                   user_id: str = "") -> None:
    repo = FaultRunRepo(db)
    loop = asyncio.get_running_loop()

    def progress(done: int, total: int) -> None:
        asyncio.run_coroutine_threadsafe(
            repo.set_progress(run_id, done, total), loop)

    # One seam, two places the decks can run. Everything downstream -- the
    # thresholds, the detection verdicts, the failure-rate weighting -- is the
    # same code either way.
    executor = (
        AgentExecutor(RunnerRepo(db), runner_id=runner_id, run_id=run_id,
                      user_id=user_id, loop=loop)
        if runner_id else LocalExecutor()
    )

    try:
        outcome = await asyncio.to_thread(
            FaultSimulationService(executor=executor).run_campaign,
            netlist_text=netlist, plan=plan, request=request, progress=progress,
        )
    except GoldenFailed as exc:
        await repo.fail(run_id, str(exc))
        return
    except (SimulatorUnavailable, InjectionError) as exc:
        await repo.fail(run_id, f"{type(exc).__name__}: {exc}")
        return
    except Exception as exc:                                   # noqa: BLE001
        logger.exception("simulation run %s failed", run_id)
        await repo.fail(run_id, f"{type(exc).__name__}: {exc}")
        return

    await repo.save_waves(run_id, outcome.waves)
    await repo.finish(
        run_id,
        state=SimulationState.DONE.value,
        goldenStatus=outcome.golden.status,
        goldenMeasures=outcome.golden.measures,
        goldenWarnings=outcome.golden.warnings,
        runs=[r.model_dump(by_alias=True) for r in outcome.runs],
        detectedLambda=outcome.detected_lambda,
        failedRuns=outcome.failed_runs,
        coverage=outcome.coverage,
        # Which machine and which LTspice produced these numbers. A coverage
        # figure in a safety argument has to be traceable to the build that
        # computed it, not just to the document.
        executedOn=getattr(executor, "provenance", {"ranOn": "server"}),
        progress={"done": len(outcome.runs) + 1, "total": len(outcome.runs) + 1},
    )


@router.get("/reliability-standards/{document_id}/simulations")
async def list_simulations(
    document_id: str,
    user: Annotated[dict, Depends(verify_supabase_token)],
    db=Depends(get_db),
) -> list[dict[str, Any]]:
    return await FaultRunRepo(db).list_by_document(document_id)


@router.get("/simulations/{run_id}")
async def get_simulation(
    run_id: str,
    user: Annotated[dict, Depends(verify_supabase_token)],
    db=Depends(get_db),
) -> dict[str, Any]:
    run = await FaultRunRepo(db).get(run_id)
    if run is None:
        raise HTTPException(404, f"simulation run {run_id} not found")
    return run


@router.get("/simulations/{run_id}/signals")
async def wave_signals(
    run_id: str,
    user: Annotated[dict, Depends(verify_supabase_token)],
    db=Depends(get_db),
) -> list[str]:
    """Which signals have stored traces for this run."""
    return await FaultRunRepo(db).list_wave_signals(run_id)


@router.get("/simulations/{run_id}/wave/{fault_id}/{signal:path}")
async def wave(
    run_id: str,
    fault_id: int,
    signal: str,
    user: Annotated[dict, Depends(verify_supabase_token)],
    db=Depends(get_db),
) -> dict[str, Any]:
    """One fault's trace alongside the golden trace, for direct comparison.

    Both series are returned together because that comparison IS the reading --
    a faulted waveform on its own says very little, and making the client fetch
    and align two responses invites them being drawn from different runs.

    Time bases are independent: LTspice chooses its own steps per run, so a
    fault's trace has its own `t`. They are plotted against a shared time axis,
    not zipped by index.
    """
    repo = FaultRunRepo(db)
    run = await repo.get(run_id)
    if run is None:
        raise HTTPException(404, f"simulation run {run_id} not found")

    fault = await repo.get_wave(run_id, fault_id, signal)
    if fault is None:
        raise HTTPException(
            404, f"no stored trace for signal {signal!r} on fault {fault_id}")
    golden = await repo.get_wave(run_id, 0, signal)

    label = next((r.get("label") for r in run.get("runs", [])
                  if r.get("faultId") == fault_id), f"fault {fault_id}")
    return {
        "signal": signal,
        "faultId": fault_id,
        "label": "golden (fault-free)" if fault_id == 0 else label,
        "fault": {"t": fault["t"], "y": fault["y"]},
        "golden": {"t": golden["t"], "y": golden["y"]} if golden else None,
    }
