# app/services/fault_simulation_service.py
"""
Run a fault plan: golden first, then every planned fault, then the arithmetic.

ORDER MATTERS: THE GOLDEN RUN IS A GATE
    If the fault-free circuit does not simulate, no fault result means anything
    -- every measurement would be compared against nothing. So the golden runs
    first and a failure STOPS the campaign with that as the reported reason.
    This also happens to be the only real test of whether a stored netlist is
    simulatable at all: it parses for the BOM without needing a source, a `.tran`
    or resolvable models, none of which the parser checks.

DETECTION IS PER MODE, NOT PER RUN
    A stuck-at mode expands to one fault per pin. Those are alternative
    manifestations of ONE tabulated mode with ONE failure rate, so the mode
    counts as detected if ANY of its pins is, and its lambda is credited once.
    Summing per run would both over-count the numerator and treble the
    denominator.

A FAILED RUN IS NOT A DETECTED FAULT
    FaultLab treats a non-convergent run as a detected hard fault, which is
    defensible when the fault genuinely broke the circuit. It is indefensible
    when the run failed for an unrelated reason -- a bad measurement request, a
    missing model, a timeout -- because then a tooling problem reads as safety
    evidence. Here a failed run is recorded as FAILED and counts toward neither
    detection nor the examinable share, and the campaign reports how many.
"""

from __future__ import annotations

import logging
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from app.engine.injection import InjectionSpec, apply_fault
from app.models.fault_simulation import (
    FaultPlan,
    FaultRunResult,
    RunStatus,
    SimulationRequest,
)
from app.models.operating_point import OpProbe
from app.services.executors import (
    FAULT_TIMEOUT_FACTOR,
    FAULT_TIMEOUT_FLOOR,
    GOLDEN_TIMEOUT,
    Deck,
    LocalExecutor,
)
from app.services.simulators.base import Dialect, check_signals
from app.services.simulators.ltspice import LTspiceSimulator, SimResult
from app.services.simulators.registry import (
    DEFAULT_DIALECT,
    detect_dialect,
    get,
    get_dialect,
    native_simulator,
)

logger = logging.getLogger(__name__)

# The run-time bounds live with the executors that apply them; re-exported here
# because this module is where they were first defined and read from.
__all__ = ["FaultSimulationService", "GoldenFailed", "CampaignOutcome", "classify",
           "FAULT_TIMEOUT_FACTOR", "FAULT_TIMEOUT_FLOOR", "GOLDEN_TIMEOUT"]

DEFAULT_THRESHOLDS = {
    "dc_delta": 0.15,        # absolute, volts
    "amp_ratio_lo": 0.5,     # pp/rms band
    "amp_ratio_hi": 1.5,
}

_EPS = 1e-12

#: How each measured scalar is reduced from the transient waveform (see
#: measure_signal in simulators/ltspice.py): every value is a reduction over the
#: settled window (samples with x >= tsettle), NOT an instantaneous probe. This
#: label is appended in brackets to each reason string -- hence to the sheet's
#: local effect -- so a reader does not mistake the displayed g -> f numbers for
#: a single-point reading that "does not match" a value seen elsewhere.
_MEASURE_METHOD = {
    "dc": "time-weighted average",
    "rms": "time-weighted RMS",
    "pp": "peak-to-peak",
}


class GoldenFailed(RuntimeError):
    """The fault-free circuit did not simulate; no fault result can mean anything."""


@dataclass
class CampaignOutcome:
    golden: SimResult
    runs: list[FaultRunResult]
    total_lambda: float
    detected_lambda: float
    excluded_lambda: float
    failed_runs: int
    #: (fault_id, signal) -> (t, y), downsampled. fault_id 0 is the golden run,
    #: so a chart can overlay a fault on the fault-free trace. Kept out of the
    #: run document and stored separately -- a results table should not have to
    #: carry every waveform it is not showing.
    waves: dict[tuple[int, str], tuple[list[float], list[float]]] = field(
        default_factory=dict)
    #: Feature 10 (D9): the golden deck's per-part operating point, straight
    #: from `golden.op_point`. None when no probes were sent or the engine
    #: cannot measure one; {} when probes were sent but nothing came back
    #: (an old runner); the measured dict otherwise. The route maps this,
    #: together with what was asked for, to `opPointStatus`.
    op_point: Optional[dict] = None

    @property
    def coverage(self) -> float:
        return self.detected_lambda / self.total_lambda if self.total_lambda else 0.0


def classify(golden: dict[str, float], fault: dict[str, float],
             thresholds: dict[str, float]) -> tuple[bool, list[str]]:
    """Compare one fault run against the golden run.

    Absolute threshold on DC (a voltage shift is meaningful in volts), ratio
    band on amplitude (a swing is meaningful relative to its own size).
    """
    t = {**DEFAULT_THRESHOLDS, **(thresholds or {})}
    reasons: list[str] = []
    detected = False
    for key in sorted(golden):
        if key not in fault:
            continue
        g, f = golden[key], fault[key]
        parts = key.rsplit(".", 1)
        sig = parts[0]
        metric = parts[1] if len(parts) > 1 else ""
        # How this scalar was reduced from the waveform (see measure_signal);
        # shown in brackets so the g -> f numbers are not read as an instant probe.
        method = _MEASURE_METHOD.get(metric, metric)
        if key.endswith(".dc"):
            if abs(f - g) > t["dc_delta"]:
                detected = True
                reasons.append(
                    f"DC shift on {sig}: {g:.4g} -> {f:.4g} ({method})")
        elif key.endswith((".pp", ".rms")):
            if abs(g) > _EPS:
                ratio = f / g
                if ratio < t["amp_ratio_lo"] or ratio > t["amp_ratio_hi"]:
                    detected = True
                    reasons.append(
                        f"{metric} out of band on {sig}: {g:.4g} -> {f:.4g} "
                        f"({method})")
            elif abs(f) > _EPS:
                detected = True
                reasons.append(
                    f"{sig} amplitude appeared from ~0 ({method})")
    if not detected:
        reasons.append("within tolerance on every measured signal")
    return detected, reasons


class FaultSimulationService:
    """Executes a FaultPlan, wherever the decks happen to run.

    The executor is the ONLY thing that differs between a developer's machine
    and the deployed service. Injection, classification and the failure-rate
    arithmetic below are the same code either way, which is the point: a
    campaign run on someone's laptop is judged exactly as one run in-process.
    """

    def __init__(self, simulator: Optional[LTspiceSimulator] = None,
                 executor=None):
        # `simulator=` predates the executor seam and is still how the tests
        # inject a stub, so it keeps working and simply means "run it here".
        self.executor = executor or LocalExecutor(simulator)

    def run_campaign(self, *, netlist_text: str, plan: FaultPlan,
                     request: SimulationRequest,
                     workdir: Optional[Path] = None,
                     progress=None,
                     dialect: Optional[Dialect] = None,
                     op_probes: Optional[list[OpProbe]] = None,
                     op_save_all: bool = False) -> CampaignOutcome:
        # Resolve the dialect from the deck itself unless the caller already
        # knows it (e.g. the route detected it once already). Stripping
        # `.PROBE` is right for LTspice and wrong for Altium, where it is the
        # only way to ask the simulator for output -- so which dialect strips
        # this netlist must never default to LTspice silently.
        # A caller that already resolved one WINS. The route resolves the
        # simulator from the request and the netlist together and builds the
        # engine from it; re-deriving here with a different default let the two
        # disagree on a netlist neither dialect claims -- the engine running
        # decks the other dialect's stripper had already emptied of output
        # directives. One resolution, made once, carried down.
        if dialect is None:
            dialect = get_dialect(
                detect_dialect(netlist_text, default=DEFAULT_DIALECT).name)

        # Defence in depth: the route already refuses an unmeasurable signal
        # before a campaign is even accepted, but a campaign that reaches this
        # service by any other path must refuse here too, before any deck is
        # built -- rather than run a whole campaign and fail deep inside the
        # result reader once the engine has already spent the time.
        check_signals(self._target_engine(dialect), request.signals)

        netlist, _ = dialect.strip_analyses(netlist_text)
        tmp = None
        if workdir is None:
            tmp = tempfile.TemporaryDirectory()
            workdir = Path(tmp.name)
        try:
            return self._run(netlist, plan, request, Path(workdir), progress, dialect,
                             op_probes, op_save_all)
        finally:
            if tmp is not None:
                tmp.cleanup()

    def _target_engine(self, dialect: Dialect):
        """The engine the decks will actually run on, for checks made first.

        Asked of the EXECUTOR, not derived from the dialect. The dialect says
        how the deck is written; since ngspice executes Altium decks, it no
        longer says which program runs them, and checking signals against the
        dialect's native engine would test the wrong tool's capabilities.

        Only an executor that cannot say (a test stub) falls back to the
        dialect's native engine, which is what this check always used before.
        """
        target = getattr(self.executor, "target_engine", None)
        engine = target() if callable(target) else None
        if engine is None or not hasattr(engine, "capabilities"):
            engine = get(native_simulator(dialect.name)).engine()
        return engine

    def _run(self, netlist: str, plan: FaultPlan, request: SimulationRequest,
             workdir: Path, progress, dialect: Dialect,
             op_probes: Optional[list[OpProbe]] = None,
             op_save_all: bool = False) -> CampaignOutcome:
        # Inject everything FIRST, then execute. Building the decks here keeps
        # injection on this side of the wire whichever executor runs them -- a
        # remote machine is handed finished netlists, never the rules that made
        # them. It also surfaces an impossible fault before anything simulates,
        # rather than half way through a campaign.
        decks = [Deck(0, "golden", netlist)]
        for i, planned in enumerate(plan.faults, start=1):
            # `planned.designator` is the schematic name the plan was built
            # against (fault_plan_service stores the BOM row's name, not the
            # inventory's resolved card). Map it through the dialect the same
            # way the plan did, so an Altium card's doubled letter (RR1) is
            # what injection actually matches on, rather than the schematic
            # form (R1) apply_fault would report as diverged.
            card_name = dialect.to_card(planned.designator, netlist)
            # Inject the MECHANISM; `planned.mode` is the identity, which for a
            # remapped or custom mode is not a recipe key. A plan stored before
            # simulate-as existed has none, and its mode IS the mechanism.
            spec = InjectionSpec(
                designator=card_name, mode=planned.simulate_as or planned.mode,
                mode_group=planned.mode_group, pin=planned.pin,
                supply_net=planned.supply_net or plan.supply_net,
                params=dict(planned.params))
            decks.append(Deck(i, planned.label, apply_fault(netlist, spec)))

        # Additive keyword arguments only when there is something to pass
        # (feature 10, D6/D7): an executor -- or a fake in an older test --
        # that does not accept `op_point` must never be handed it.
        op_kwargs: dict[str, object] = {}
        if op_probes:
            op_kwargs = {"op_point": op_probes, "op_point_save_all": op_save_all}
        results = self.executor.execute(
            decks, tsettle=request.tsettle, signals=request.signals,
            workdir=workdir, progress=progress, **op_kwargs)

        golden = results.get(0)
        if golden is None or golden.status != "ok":
            raise GoldenFailed(
                "The fault-free circuit did not simulate, so no fault result "
                f"could be interpreted. {golden.error if golden else 'no result'}"
            )
        # A golden-only run (D8) asks for no detection signals at all, so an
        # empty `measures` is expected, not a failure -- the gate below only
        # matters when the campaign actually needs something to compare
        # faults against.
        if request.signals and not golden.measures:
            raise GoldenFailed(
                "The fault-free circuit simulated but produced none of the "
                "requested measurements. Check the measured node and device "
                "names against the netlist."
            )

        waves: dict[tuple[int, str], tuple[list[float], list[float]]] = {
            (0, sig): series for sig, series in golden.waves.items()
        }

        runs: list[FaultRunResult] = []
        for i, planned in enumerate(plan.faults, start=1):
            res = results.get(i) or SimResult(
                status="failed", error="no result was produced for this fault")

            # A deck can report "ok" and still be missing measurements: LTspice
            # skips a vector its .raw does not contain, and a non-convergent
            # Altium deck can write a results file whose values are not finite.
            # classify() ignores a key the fault lacks, so an empty or partial
            # set would fall through to "within tolerance on every measured
            # signal" -- a sentence asserting a measurement that never happened,
            # counted in the denominator as examined-and-undetected. A fault
            # that could not be measured is FAILED, never undetected: absent and
            # tested-clean must not look alike in a coverage figure.
            if res.status == "ok":
                missing = sorted(set(golden.measures) - set(res.measures))
                if missing:
                    res = SimResult(
                        status="failed", warnings=res.warnings,
                        seconds=res.seconds, waves=res.waves,
                        error=("the deck ran but produced no value for "
                               + ", ".join(missing)
                               + " -- it cannot be judged detected or not"))

            # Carried from the plan so a stored run can be read per variant and
            # per supply scope without re-deriving them from the label (C5).
            carried = dict(
                simulateAs=planned.simulate_as, variant=planned.variant,
                variantCount=planned.variant_count,
                variantParams=dict(planned.variant_params),
                external=planned.external)
            if res.status != "ok":
                runs.append(FaultRunResult(
                    faultId=i, label=planned.label, designator=planned.designator,
                    mode=planned.mode, lambdaMode=planned.lambda_mode,
                    pin=planned.pin, pinCount=planned.pin_count, **carried,
                    status=RunStatus.FAILED, detected=False,
                    reasons=[res.error or "the simulator produced no result"],
                    warnings=res.warnings))
            else:
                detected, reasons = classify(
                    golden.measures, res.measures, request.thresholds)
                deltas = {k: res.measures[k] - golden.measures[k]
                          for k in golden.measures if k in res.measures}
                runs.append(FaultRunResult(
                    faultId=i, label=planned.label, designator=planned.designator,
                    mode=planned.mode, lambdaMode=planned.lambda_mode,
                    pin=planned.pin, pinCount=planned.pin_count, **carried,
                    status=RunStatus.OK, measures=res.measures, deltas=deltas,
                    detected=detected, reasons=reasons, warnings=res.warnings))
                for sig, series in res.waves.items():
                    waves[(i, sig)] = series

        outcome = self._tally(plan, runs, golden)
        outcome.waves = waves
        outcome.op_point = golden.op_point
        return outcome

    @staticmethod
    def _tally(plan: FaultPlan, runs: list[FaultRunResult],
               golden: SimResult) -> CampaignOutcome:
        """Credit each pin fault once, to whichever list it belongs in.

        A stuck-at mode expands to several pin faults, each carrying its own
        SHARE of the mode's failure rate (feature 11). Keying on the pin too
        (rather than collapsing every pin of a mode into one entry) means a
        mode detected on some pins and not others is credited only for the
        pins that were: `detected_lambda` sums shares over OK runs that
        detected, which is exact because each pin fault is counted once.

        Sweep variants (feature 14) share one slot and its full share, and are
        read CONSERVATIVELY (D14-1): the slot is detected only if every variant
        ran OK and detected, and not at all when any of its variants was left
        out of the campaign. External-supply faults carry lambda 0, so they
        never move the figure.
        """
        by_slot: dict[tuple[str, str, Optional[int]], tuple[float, bool]] = {}
        planned_by_label = {f.label: f for f in plan.faults}
        for r in runs:
            f = planned_by_label.get(r.label)
            key = (f.component_id if f else r.designator, r.mode, f.pin if f else None)
            this = r.detected and r.status is RunStatus.OK
            if key not in by_slot:
                by_slot[key] = (r.lambda_mode, this)
            elif r.variant is not None:
                lam, det = by_slot[key]
                by_slot[key] = (lam, det and this)
            else:
                # Two runs on one slot without variants: an older record shape;
                # keep the earlier "any" reading for it.
                lam, det = by_slot[key]
                by_slot[key] = (lam, det or this)
        for e in plan.excluded:
            key = (e.component_id, e.mode, e.pin)
            if e.variant is not None and key in by_slot:
                by_slot[key] = (by_slot[key][0], False)

        detected_lambda = sum(lam for lam, det in by_slot.values() if det)
        return CampaignOutcome(
            golden=golden,
            runs=runs,
            total_lambda=plan.total_lambda,
            detected_lambda=round(detected_lambda, 12),
            excluded_lambda=plan.excluded_lambda,
            failed_runs=sum(1 for r in runs if r.status is RunStatus.FAILED),
        )
