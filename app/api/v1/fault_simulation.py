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

from fastapi import APIRouter, BackgroundTasks, Body, Depends, HTTPException, status

from app.config import settings
from app.deps import get_db, verify_supabase_token
from app.engine.injection import (
    InjectionError,
    InjectionSpec,
    build_inventory,
    strip_simulation_directives,
)
from app.engine.injection.recipes import MECHANISMS
from app.models.fault_simulation import (
    FaultPlan,
    MechanismOut,
    MechanismParam,
    PlanSettings,
    SimulationRequest,
    SimulationState,
)
from app.models.operating_point import OpProbe
from app.repositories.fault_run_repo import FaultRunRepo
from app.repositories.netlist_import_repo import NetlistImportRepo
from app.repositories.reliability_component_repo import ReliabilityComponentRepo
from app.repositories.reliability_document_repo import ReliabilityDocumentRepo
from app.repositories.runner_repo import RunnerRepo
from app.services.coverage_service import reweight
from app.services.effective_components import effective_components
from app.services.executors import AgentExecutor, LocalExecutor
from app.services.fault_plan_service import FaultPlanService, validate_sweeps
from app.services.fault_simulation_service import (
    CampaignOutcome,
    FaultSimulationService,
    GoldenFailed,
)
from app.services.operating_point.probes import build_probes
from app.services.simulators import SimulatorUnavailable, UnmeasurableSignal
from app.services.simulators.base import check_signals
from app.services.simulators.ltspice import can_measure_current, tran_directive
from app.services.simulators.registry import (
    DEFAULT_DIALECT,
    DEFAULT_SIMULATOR,
    all_specs,
    compatibility,
    detect_dialect,
    get as _spec,
    get_dialect,
    resolve_simulator,
)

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


def op_point_status(probes: list[OpProbe], capability: bool,
                    outcome: CampaignOutcome) -> str:
    """Where the golden run's operating point stands (feature 10, D9).

    A pure function of three things -- were there probes to send, can the
    resolved engine measure one, did a value come back -- kept separate from
    the route body so the decision table is unit-testable without a campaign.

    CAPABILITY IS CHECKED FIRST
        The real call site only ever builds probes when the capability is
        already true (`start_simulation` gates `build_probes` on exactly
        this flag), so "no probes AND no capability" is the only combination
        that ever reaches here for an unsupported engine. Checking `probes`
        first would read that as `"none"` and make `"unsupported_simulator"`
        unreachable from the real path -- every Altium campaign would then
        report "none" instead of naming the reason.

        the engine cannot measure one           -> "unsupported_simulator"
        no probes at all                        -> "none"
        probes were sent but nothing came back  -> "runner_outdated"
          (an older runner/fake ignored `op_point`)
        otherwise                               -> "ok"
    """
    if not capability:
        return "unsupported_simulator"
    if not probes:
        return "none"
    if outcome.op_point is None:
        return "runner_outdated"
    return "ok"


def _discover_locally(spec) -> Optional[str]:
    """Where `spec`'s simulator lives in THIS process, or None if it is not
    installed here.

    One seam, independent of which simulator resolved -- so "this machine has
    nothing installed" (what a deployed Linux container is, and what
    test_runner_e2e.py simulates) is a single module-level patch target no
    matter how many simulators the registry holds, rather than a
    simulator-specific import a test has to reach into.
    """
    return spec.engine().discover()


def _advertised_version(runner: dict[str, Any], spec) -> Optional[str]:
    """The version of `spec` this runner advertises, or None if it has none.

    THE ONE PLACE THAT ANSWERS "can this machine run this simulator".
    _entry_status (what the UI shows) and _choose_runner (where a job is sent)
    both go through here. They previously each decided it themselves and
    disagreed -- see _entry_status's docstring -- which is the kind of bug that
    surfaces only as a machine sitting idle while the UI says the tool is
    missing.

    A version may legitimately be None-valued inside the map when the tool was
    found but its version could not be read, so presence in the map is the
    test, not truthiness of the value.
    """
    simulators = (runner.get("capabilities") or {}).get("simulators") or {}
    if spec.name not in simulators:
        return None
    return simulators[spec.name] or ""


async def _entry_status(db, user_id: str, spec,
                        compatible: Optional[bool] = None) -> dict[str, Any]:
    """One registry entry's status: available here, on a paired runner, or not
    at all -- generalised so a third simulator needs no new branch here.

    `accepts` and `compatible` let the picker disable a choice that cannot run
    the document's netlist instead of letting a user pick it and be overruled.
    `compatible` is None where there is no netlist to judge against (the bare
    registry listing, a document with no import); the caller computes it with
    the registry's own resolution so the picker cannot disagree with a run.

    A runner is credited to a spec only when it advertises that spec by name in
    its `simulators` map -- never assumed generically, since a machine paired
    for one tool is not thereby known to have another.

    READ THE MAP, THE SAME WAY _choose_runner DOES
        This used to look for a `"{name}Version"` key. That shape only ever
        existed for the one simulator the runner supported before the map:
        RunnerCapabilities stores `simulators` and derives `ltspice` /
        `ltspiceVersion` from it for backward compatibility, so an
        `"altiumVersion"` key has never existed and never will. Altium was
        therefore reported unavailable however the runner was configured.

        Worse, _choose_runner already read the map, so the badge and the
        dispatcher disagreed: a machine that could run the job sat idle while
        the UI called the tool unavailable. Whatever this reports and whatever
        that dispatches to must come from one source, or the difference only
        ever shows up as a wrong answer nobody thinks to question.
    """
    exe = _discover_locally(spec)

    # Two ways decks can run, reported separately because they have different
    # fixes: install the tool here (a dev box), or pair a machine (deployed).
    #
    # This MUST make the same choice as start_simulation, or the badge says
    # "runs on this server" while the campaign is dispatched to a laptop -- and
    # the one place that difference shows up is the simulator version on the
    # result, which nobody would think to question.
    prefer_runner = settings.PREFER_RUNNER or exe is None
    online = await RunnerRepo(db).online_for_user(user_id) if prefer_runner else []
    runner = next(
        (r for r in online
         if _advertised_version(r, spec) is not None),
        None,
    )

    if runner:
        where, detail = "runner", None
    elif exe:
        where, detail = "server", None
    else:
        where, detail = None, (
            f"{spec.label} was not found on this server, and no paired "
            f"runner advertises it. Install {spec.label} here, or pair a "
            "computer that has it and keep the SLIKWORKS runner going there. "
            "Planning and coverage accounting work either way."
        )

    return {
        "name": spec.name,
        "label": spec.label,
        "available": bool(exe or runner),
        "runsOn": where,
        "runner": ({"id": runner["id"], "hostname": runner["hostname"],
                    "version": _advertised_version(runner, spec)}
                   if runner else None),
        "detail": detail,
        #: Dialect names this simulator can execute.
        "accepts": list(spec.accepts),
        "compatible": compatible,
    }


@router.get("/simulators")
async def list_simulators(
    user: Annotated[dict, Depends(verify_supabase_token)],
    db=Depends(get_db),
) -> list[dict[str, Any]]:
    """The registry as data. A third entry needs no change here or in the
    browser -- it renders whatever this returns."""
    user_id = str(user.get("id", ""))
    return [await _entry_status(db, user_id, spec) for spec in all_specs()]


@router.get("/reliability-standards/{document_id}/simulation/capability")
async def capability(
    document_id: str,
    user: Annotated[dict, Depends(verify_supabase_token)],
    db=Depends(get_db),
    simulator: Optional[str] = None,
) -> dict[str, Any]:
    """Whether this document can be simulated, and by this server.

    Split deliberately: "you have no netlist" and "this server has no
    simulator" are different problems with different fixes, and a single
    boolean would conflate them.

    `simulator` is the PROJECT SETTING -- a remembered default, nothing more.
    The netlist is evidence: its dialect is detected fresh on every call, and
    the setting is honoured only if that simulator can execute the dialect.
    When it cannot, `mismatch` says so rather than silently picking one -- a
    stale setting should cost a visible warning, never a wrong component list
    in a safety document. Resolved by `resolve_simulator`, the same call
    start_simulation makes, so the badge and the campaign cannot disagree.
    """
    if simulator is not None:
        try:
            _spec(simulator)
        except KeyError:
            raise HTTPException(422, f"unknown simulator {simulator!r}")

    imports = NetlistImportRepo(db)
    latest = await imports.get_latest_by_document(document_id)
    user_id = str(user.get("id", ""))

    detected_name: Optional[str] = None
    detected_confident = False
    mismatch: Optional[str] = None
    compatible: dict[str, Optional[bool]] = {}
    resolved = simulator or DEFAULT_SIMULATOR
    content = latest.get("content") if latest else None
    if content:
        resolution = resolve_simulator(content, simulator)
        resolved = resolution.simulator
        detected_name = resolution.dialect
        detected_confident = resolution.confident
        mismatch = resolution.mismatch
        compatible = dict(compatibility(content))

    entries = [await _entry_status(db, user_id, spec, compatible.get(spec.name))
               for spec in all_specs()]
    resolved_entry = next((e for e in entries if e["name"] == resolved), None)

    return {
        "hasNetlist": latest is not None,
        "netlistImportId": str(latest.get("id")) if latest else None,
        #: The registry name of the simulator a campaign started now would run
        #: on. `simulator` below is its label and is null while it is
        #: unavailable, so this is the field to read to know WHICH tool.
        "resolvedSimulator": resolved,
        #: The dialect the netlist will be read in (null without a netlist).
        #: Same value as detectedDialect.name, named for symmetry with the
        #: `resolvedDialect` a run records in its settings.
        "resolvedDialect": detected_name,
        # Backward-compatible single-simulator view, now for the RESOLVED tool
        # (the requested one when it can run this netlist, otherwise the
        # netlist's native one) rather than always the registry default.
        "simulatorAvailable": bool(resolved_entry and resolved_entry["available"]),
        "simulator": (resolved_entry["label"]
                      if resolved_entry and resolved_entry["available"] else None),
        "runsOn": resolved_entry["runsOn"] if resolved_entry else None,
        "runner": resolved_entry["runner"] if resolved_entry else None,
        "detail": resolved_entry["detail"] if resolved_entry else None,
        #: Per-entry, so a third simulator needs no UI change to be shown.
        "simulators": entries,
        "detectedDialect": {"name": detected_name, "confident": detected_confident},
        "mismatch": mismatch,
    }


@router.post("/reliability-standards/{document_id}/simulation/plan",
             response_model=FaultPlan)
async def build_plan(
    document_id: str,
    user: Annotated[dict, Depends(verify_supabase_token)],
    supply_net: str | None = None,
    require_confirmed: bool = True,
    settings: Annotated[PlanSettings | None, Body()] = None,
    db=Depends(get_db),
) -> FaultPlan:
    """Plan a campaign, from a JSON body (the frontend's shape) or from the
    older query parameters -- kept working for callers that predate them.

    When a body is sent it wins outright, field by field, rather than being
    merged with the query string: `PlanSettings` already defaults every field
    to the same value the query parameters do, so a caller sending one shape
    never has to reason about the other.
    """
    _doc, netlist, import_id = await _load_context(db, document_id)
    components, pending = effective_components(
        await ReliabilityComponentRepo(db).list_by_document(document_id),
        environment=_doc.get("environment"), modes_norm=_doc.get("modesNorm", "Custom"))
    resolved_supply_net = settings.supply_net if settings is not None else supply_net
    resolved_require_confirmed = (
        settings.require_confirmed if settings is not None else require_confirmed)
    drift_pct = settings.drift_pct if settings is not None else 50.0
    drift_overrides = settings.drift_overrides if settings is not None else {}
    sweep_values = settings.sweep_values if settings is not None else {}
    part_sweeps = settings.part_sweeps if settings is not None else {}
    try:
        validate_sweeps(sweep_values, part_sweeps)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    plan = _PLANNER.build(
        document_id=document_id, components=components, netlist_text=netlist,
        netlist_import_id=import_id, supply_net=resolved_supply_net,
        require_confirmed=resolved_require_confirmed,
        drift_pct=drift_pct, drift_overrides=drift_overrides,
        sweep_values=sweep_values, part_sweeps=part_sweeps,
    )
    plan.pending_modes = pending
    return plan


@router.get("/simulation/mechanisms", response_model=list[MechanismOut])
async def list_mechanisms(
    user: Annotated[dict, Depends(verify_supabase_token)],
) -> list[MechanismOut]:
    """Every mechanism a failure mode can be simulated as (the simulate-as
    dropdown and the sweep editor), straight from the recipe table so the UI
    can never offer a key injection does not know. Non-injectable entries are
    listed too, with the reason, so a standard mode's own key always resolves
    to a label."""
    out: list[MechanismOut] = []
    for key, mech in MECHANISMS.items():
        out.append(MechanismOut(
            key=key, label=mech.label, rule=mech.rule, perPin=mech.per_pin,
            appliesTo=mech.applies_to,
            params=[MechanismParam(name=p.name, unit=p.unit, default=p.default,
                                   min=p.minimum, max=p.maximum,
                                   sweepable=p.sweepable)
                    for p in mech.param_specs],
            injectable=mech.rule is not None, reason=mech.reason,
        ))
    return out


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
    # `inv` is keyed by netlist CARD names (Altium doubles the device letter:
    # R1 -> RR1). `can_measure_current` stays on the card -- it reads the
    # SPICE device-letter convention off it, which for a subcircuit instance
    # is the card's own leading 'X', not a letter under the schematic name --
    # but the designator OFFERED to the user must read the way the BOM and
    # the schematic do, or a chosen current shows as i(RR2) next to an
    # LTspice document's i(R2). A no-op for LTspice, where the two are equal.
    dialect = get_dialect(detect_dialect(netlist, default=DEFAULT_DIALECT).name)
    return {
        #: The deck's own analysis directive, shown rather than asked for: the
        #: time window is whatever the uploaded netlist says, and a user who
        #: cannot see it has no way to tell why a run resolved what it did.
        #: null means the deck has none and cannot be simulated.
        "tran": tran_directive(net),
        "nodes": [n for n in inv.nodes if n != "0"],
        "devices": [
            {"designator": dialect.to_schematic(c.designator), "type": c.ctype,
             "value": c.value or c.model or ""}
            for c in inv.components if can_measure_current(c.designator)
        ],
        "unmeasurableDevices": [
            {"designator": dialect.to_schematic(c.designator), "type": c.ctype,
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
        # `mode` carries the MECHANISM (the UI sends simulateAs ?? mode); an
        # explicit `simulateAs` wins when a caller sends both.
        spec = InjectionSpec(
            designator=body["designator"], mode=body.get("simulateAs") or body["mode"],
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

    # The netlist is evidence; `request.simulator` is only a memory. The
    # dialect is detected fresh on every campaign and the requested simulator
    # is used only if it can execute that dialect. This MUST resolve the same
    # way capability() reports, or a campaign could silently run a different
    # tool than the one the badge just showed -- hence one registry call for
    # both. (`request.simulator` was already validated against the registry,
    # so the KeyError resolve_simulator raises for an unknown name cannot
    # happen here.)
    resolution = resolve_simulator(netlist, request.simulator)
    resolved_simulator = resolution.simulator
    mismatch = resolution.mismatch
    if mismatch:
        logger.warning("simulator mismatch on document %s: %s",
                       document_id, mismatch)
    resolved_spec = _spec(resolved_simulator)

    # Refuse a signal the resolved engine cannot measure as early as
    # possible -- before deciding where to run, before building the plan,
    # before a runner is chosen -- so an unmeasurable request never reaches
    # a campaign. Without this, a device-current request routed to Altium
    # would run the whole campaign and fail deep inside the result reader
    # with a message about a missing wave, which explains nothing.
    try:
        check_signals(resolved_spec.engine(), request.signals)
    except UnmeasurableSignal as exc:
        raise HTTPException(422, str(exc)) from exc

    # Decide WHERE this will run before doing any work, so an impossible
    # campaign is refused up front instead of becoming a run that errors a
    # moment later. Local wins when present -- that is a dev box, and not
    # making a round trip to a paired machine is both faster and simpler.
    # PREFER_RUNNER overrides that, which is the only way a machine that HAS
    # the tool can exercise the path production takes.
    use_runner = settings.PREFER_RUNNER or _discover_locally(resolved_spec) is None
    runner_id = await _choose_runner(db, user, resolved_spec) if use_runner else None

    if request.golden_only:
        # D8: deck 0 alone, purely to collect the operating point. Skipping
        # the plan-has-faults checks below is the point -- this campaign
        # never intends to inject anything, so an empty plan is not an
        # error. Its coverage fields are 0 for the same reason `FaultPlan`'s
        # own defaults are 0: nothing was tabulated for it.
        plan = FaultPlan(document_id=document_id, netlist_import_id=import_id)
    else:
        components, pending = effective_components(
            await ReliabilityComponentRepo(db).list_by_document(document_id),
            environment=doc.get("environment"), modes_norm=doc.get("modesNorm", "Custom"))
        try:
            validate_sweeps(request.sweep_values, request.part_sweeps)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        plan = _PLANNER.build(
            document_id=document_id, components=components, netlist_text=netlist,
            netlist_import_id=import_id, supply_net=request.supply_net,
            require_confirmed=request.require_confirmed,
            drift_pct=request.drift_pct, drift_overrides=request.drift_overrides,
            sweep_values=request.sweep_values, part_sweeps=request.part_sweeps,
        )
        plan.pending_modes = pending
        if not plan.faults:
            raise HTTPException(
                409,
                "no failure mode in this document can be injected into its netlist. "
                f"{len(plan.excluded)} mode(s) were excluded -- see the plan endpoint "
                "for the reason against each.",
            )

        # Narrow to the user's chosen faults. Anything left out becomes an
        # explicit exclusion rather than vanishing, so the denominator is
        # unchanged.
        plan = _PLANNER.restrict_to(plan, request.faults)
        if not plan.faults:
            raise HTTPException(
                422, "none of the selected faults are injectable for this document")

    # Reject an unmeasurable request now, rather than after the golden run.
    # A golden-only request carries no signals at all, so there is nothing
    # here to reject.
    # A device current needs a part with ONE branch current; every engine
    # shares that rule (it is what /measurables offers), but the sentence must
    # name the simulator this campaign resolved to. It used to come from
    # LTspice's save_vectors and said "LTspice" for an ngspice campaign too.
    for s in request.signals:
        ref = s.device or s.a
        if s.kind == "i" and not can_measure_current(ref):
            raise HTTPException(
                422,
                f"{s.key()}: {resolved_spec.label} has no single branch current "
                f"for {ref!r}: a '{ref[:1].upper()}' element reports per-terminal "
                "currents. Measure a series sense voltage source or a two-terminal "
                "part instead.")

    # Same reasoning for the analysis directive: the deck supplies it now, so a
    # deck without one can be refused here instead of becoming a campaign that
    # starts, runs the golden deck and only then discovers there is nothing to
    # simulate. Checked against the STRIPPED text, because a `tran` written
    # inside a `.control` block is an ngspice idiom that does not survive.
    stripped_netlist, _ = strip_simulation_directives(netlist)
    tran = tran_directive(stripped_netlist)
    if tran is None:
        raise HTTPException(
            422,
            "this document's netlist has no .tran directive, so there is no "
            "analysis to run. The time window comes from the deck itself -- add "
            "a line such as '.tran 0 200u 0 1n' (the fourth field is the "
            "maximum timestep) and re-upload it.",
        )

    # Every campaign collects the golden deck's operating point, independent
    # of golden_only -- which only controls whether faults are injected.
    # Only when the resolved engine has declared it can measure one (feature
    # 10, D6/D8): an engine without the capability must never be asked.
    op_probes: list[OpProbe] = []
    op_save_all = False
    if resolved_spec.engine.capabilities.op_point:
        # The engine's own probe names when it executes another tool's
        # dialect (F18: ngspice runs Altium decks); else the dialect's.
        op_probes, op_save_all = build_probes(
            stripped_netlist, get_dialect(resolution.dialect),
            namer=getattr(resolved_spec.engine, "op_point_names", None))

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
            #: The drift size that produced these faults' params (feature 12,
            #: D4), so a restored page shows the same values it was planned
            #: with rather than always falling back to +50%.
            "driftPct": request.drift_pct,
            "driftOverrides": request.drift_overrides,
            #: The sweep lists (feature 14), so a restored page can rebuild the
            #: same campaign rather than collapsing it to one value per mode.
            "sweepValues": request.sweep_values,
            "partSweeps": request.part_sweeps,
            "faults": [f.label for f in plan.faults],
            "thresholds": request.thresholds or {},
            #: The choice, and what it resolved to. Both are kept: `simulator`
            #: is the memory the request carried in (None if left to
            #: detection), `resolvedSimulator` is what the netlist's own
            #: markers actually produced -- the thing `executedOn` must agree
            #: with once the run finishes.
            "simulator": request.simulator,
            "resolvedSimulator": resolved_simulator,
            #: The language the decks were read in. Separate from the
            #: simulator because ngspice runs both Altium and LTspice decks,
            #: and which rules built the decks matters as much as which
            #: program ran them.
            "resolvedDialect": resolution.dialect,
            "simulatorMismatch": mismatch,
            #: D8: whether this campaign injected any faults at all. A
            #: restored page needs this to show "golden run only" rather
            #: than a campaign that happened to find nothing to inject.
            "goldenOnly": request.golden_only,
        },
    )
    background.add_task(_execute, db, run["id"], netlist, plan, request,
                        runner_id, str(user.get("id", "")), resolved_simulator,
                        op_probes, op_save_all, document_id,
                        dialect_name=resolution.dialect)
    return {
        "id": run["id"],
        "state": run["state"],
        "runCount": len(plan.faults),
        "excludedCount": len(plan.excluded),
        "injectableShare": plan.injectable_share,
        #: null when it runs in-process, so a caller can tell the two apart.
        "runnerId": runner_id,
        #: The tool actually resolved for this campaign -- never quietly
        #: different from what `executedOn` reports once the run finishes.
        "simulator": resolved_simulator,
        "dialect": resolution.dialect,
        "simulatorMismatch": mismatch,
    }


async def _choose_runner(db, user: dict[str, Any], spec) -> str:
    """Pick a paired machine for this user, or explain why there is none.

    Most recently seen wins -- with several machines paired, the one that just
    checked in is the one most likely to still be awake.
    """
    runners = await RunnerRepo(db).online_for_user(str(user.get("id", "")))
    # A machine is only a candidate if it advertises THIS simulator. Offering a
    # job to a machine that cannot run it would fail after dispatch, minutes
    # later, instead of here with something a user can act on.
    # Same helper the capability badge uses, so what the UI promises and what
    # this dispatches to can never drift apart again.
    capable = [r for r in runners if _advertised_version(r, spec) is not None]
    if not capable:
        # A headless engine (ngspice) could run here if it were installed, so
        # telling that user it "cannot run on this server" would be false.
        caps = getattr(spec.engine, "capabilities", None)
        where = (f"{spec.label} is not installed on this server"
                 if caps is not None and caps.headless else
                 f"{spec.label} is a native binary and cannot run on this server")
        detail = (
            f"No machine is available to run this simulation. {where}, so it "
            "runs on a computer you have paired. Start the SLIKWORKS runner on "
            f"a machine that has {spec.label} installed, then try again."
        )
        if runners:
            # Machines ARE online -- they just do not have this tool. Say so,
            # because "no machine is available" reads as a connection problem.
            detail = (
                f"{len(runners)} paired machine(s) are online, but none of them "
                f"has {spec.label} installed. Install it on one of them and "
                "restart the SLIKWORKS runner there, or run this campaign on a "
                "simulator one of them does have."
            )
        raise HTTPException(503, detail)
    return capable[0]["id"]


async def _execute(db, run_id: str, netlist: str, plan: FaultPlan,
                   request: SimulationRequest,
                   runner_id: Optional[str] = None,
                   user_id: str = "",
                   simulator_name: str = DEFAULT_SIMULATOR,
                   op_probes: Optional[list[OpProbe]] = None,
                   op_save_all: bool = False,
                   document_id: str = "",
                   dialect_name: Optional[str] = None) -> None:
    op_probes = op_probes or []
    repo = FaultRunRepo(db)
    loop = asyncio.get_running_loop()

    def progress(done: int, total: int) -> None:
        asyncio.run_coroutine_threadsafe(
            repo.set_progress(run_id, done, total), loop)

    # One seam, two places the decks can run. Everything downstream -- the
    # thresholds, the detection verdicts, the failure-rate weighting -- is the
    # same code either way. `simulator_name` is threaded through so the
    # executor's own provenance (stamped onto `executedOn` below) names the
    # tool this campaign actually resolved to, not always the registry
    # default.
    executor = (
        AgentExecutor(RunnerRepo(db), runner_id=runner_id, run_id=run_id,
                      user_id=user_id, loop=loop, simulator_name=simulator_name)
        if runner_id else LocalExecutor(simulator_name=simulator_name)
    )

    try:
        outcome = await asyncio.to_thread(
            FaultSimulationService(executor=executor).run_campaign,
            netlist_text=netlist, plan=plan, request=request, progress=progress,
            # The SAME resolution that chose the engine above. Letting the
            # service work it out again meant the two could differ on a netlist
            # neither dialect claims, and the engine would then run decks whose
            # output directives the other dialect had stripped. Carried as its
            # own name rather than derived from the simulator: ngspice has no
            # dialect of its own, so the simulator no longer implies one. None
            # (no caller passes it today) leaves it to the service's detection.
            dialect=get_dialect(dialect_name) if dialect_name else None,
            op_probes=op_probes, op_save_all=op_save_all,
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
    # D9: capability is re-derived from the same registry entry the route
    # resolved on, rather than threaded through as a bool -- one source, the
    # controller notes' own "reachable without instantiating" seam.
    capability = _spec(simulator_name).engine.capabilities.op_point
    # Local for the same import-cycle reason as apply_run below. A `D§LED1`
    # card's result carries its instance name (LED1), which is what a BOM
    # calls the part -- stored with the run, so a later re-apply
    # (POST .../backfill) matches it the same way.
    from app.services.backfill_service import with_instance_names
    op_point = with_instance_names(outcome.op_point or {}, op_probes)
    op_status = op_point_status(op_probes, capability, outcome)
    # D11: apply the golden run to the document's components AS SOON AS it
    # finishes "ok" -- the whole point of collecting an operating point is
    # that Acceleration sees it without a separate manual step. Any other
    # status (none / unsupported_simulator / runner_outdated) has no usable
    # `opPoint` to apply. `missingFromNetlist`/`notes` are recorded on THIS
    # run as `opPointWarnings` -- the automatic apply's own warnings, not
    # backfill.py's job to fill (that endpoint's response carries its own).
    op_warnings: list[str] = []
    # An EMPTY operating point (the engine's reduction failed and said so in
    # the golden warnings) has nothing to apply -- applying it anyway would
    # report every BOM part as "not found in the netlist".
    if op_status == "ok" and op_point and document_id:
        from app.services.backfill_service import apply_run   # local: avoid a
        # module-level import cycle (backfill_service -> reliability_component
        # repo/service, neither of which needs to know about fault simulation).
        #
        # UNGUARDED WOULD BE WORSE THAN A MISSED BACKFILL. The campaign itself
        # already succeeded -- outcome/waves are computed and worth keeping --
        # so a bug in apply_run (a bad probe ref, a malformed stored request on
        # some unrelated component) must not leave the run stuck RUNNING
        # forever with no `repo.finish()` ever reached. Caught broadly
        # (`Exception`, not a specific type) for the same reason the campaign's
        # own try/except above is broad: this is a best-effort side step after
        # the real work is done, not something worth enumerating exception
        # types for.
        try:
            result = await apply_run(
                db, document_id,
                {"id": run_id, "opPoint": op_point},
            )
            op_warnings = list(result["notes"]) + [
                f"{name}: not found in the netlist" for name in result["missingFromNetlist"]
            ]
        except Exception as exc:                                # noqa: BLE001
            logger.exception("backfill failed for run %s", run_id)
            op_warnings = [f"backfill failed: {exc}"]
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
        # D9: the golden deck's operating point and how it got there.
        opPoint=op_point,
        opPointStatus=op_status,
        # D11: filled above when the apply actually ran; empty otherwise.
        opPointWarnings=op_warnings,
    )


@router.get("/reliability-standards/{document_id}/simulations")
async def list_simulations(
    document_id: str,
    user: Annotated[dict, Depends(verify_supabase_token)],
    db=Depends(get_db),
) -> list[dict[str, Any]]:
    """Summaries, each re-weighted against the document's CURRENT lambda (D10).

    A run's stored coverage can be 0/0 -- a campaign may have run before any
    component had a calculated failure rate. `runs` / `excluded` /
    `goldenMeasures` never leave this endpoint (a results table only needs the
    summary), so each summary is re-weighted from a full `get()` of that run
    and the heavy fields are dropped again afterwards.
    """
    repo = FaultRunRepo(db)
    summaries = await repo.list_by_document(document_id)
    if not summaries:
        return []
    components = await ReliabilityComponentRepo(db).list_by_document(document_id)
    out: list[dict[str, Any]] = []
    for summary in summaries:
        full = await repo.get(summary["id"])
        if full is None:
            out.append(summary)
            continue
        rw = reweight(full, components)
        rw.pop("runs", None)
        rw.pop("excluded", None)
        rw.pop("goldenMeasures", None)
        out.append(rw)
    return out


@router.get("/simulations/{run_id}")
async def get_simulation(
    run_id: str,
    user: Annotated[dict, Depends(verify_supabase_token)],
    db=Depends(get_db),
) -> dict[str, Any]:
    run = await FaultRunRepo(db).get(run_id)
    if run is None:
        raise HTTPException(404, f"simulation run {run_id} not found")
    components = await ReliabilityComponentRepo(db).list_by_document(run["documentId"])
    return reweight(run, components)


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
