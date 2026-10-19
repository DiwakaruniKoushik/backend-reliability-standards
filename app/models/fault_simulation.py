# app/models/fault_simulation.py
"""
Wire contracts for fault simulation.

TWO STAGES, TWO SHAPES
    A PLAN says what would be simulated and what would not, and needs no
    simulator to produce. A RUN is the outcome of actually simulating a plan.
    Keeping them apart means the plan -- which is where the honest accounting
    lives -- is reviewable before anyone waits on LTspice.

THE ACCOUNTING IS THE POINT
    Diagnostic coverage is computed over FAILURE RATE, not fault count:

        coverage = detected_lambda / total_lambda

    where total_lambda includes modes that could not be injected at all. A plan
    therefore reports three figures -- total, injectable, excluded -- so a
    coverage number can never be read without the share it could not examine.

WIRE SHAPE
    Envelope camelCase, matching the document / component / netlist-import
    envelopes.
"""

from __future__ import annotations

from enum import Enum
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator


_DRIFT_RANGE_MESSAGE = "drift must be between -99 and +99 %, and not 0"


def _check_drift_pct(pct: float) -> float:
    """The shared drift-size rule (feature 12, D1/D2): -99 <= pct <= 99, and
    never 0 -- a 0% "drift" would leave the circuit unchanged and read as
    "not detected" rather than as a mode nobody examined. Shared by
    `SimulationRequest` and `PlanSettings` so the campaign value and every
    per-part override are held to the same range."""
    if pct == 0 or not (-99 <= pct <= 99):
        raise ValueError(_DRIFT_RANGE_MESSAGE)
    return pct


def _check_drift_overrides(overrides: dict[str, float]) -> dict[str, float]:
    """Each override validated SEPARATELY, so a bad one's 422 names the part
    it belongs to (Minor 4 / spec D5) -- a campaign of several per-part
    overrides where only one is out of range must not read as "drift must be
    between -99 and +99 %, and not 0" with no clue which part to fix."""
    for component_id, pct in overrides.items():
        if pct == 0 or not (-99 <= pct <= 99):
            raise ValueError(f"driftOverrides[{component_id}]: {_DRIFT_RANGE_MESSAGE}")
    return overrides


class ExclusionReason(str, Enum):
    """Why a tabulated failure mode produced no runnable fault.

    Recorded per mode rather than collapsed into one bucket: "this standard mode
    has no circuit meaning" and "your netlist and your BOM disagree" call for
    completely different responses from the user.
    """

    NOT_REPRESENTABLE = "not_representable"       # no circuit meaning at all
    NO_NETLIST_ELEMENT = "no_netlist_element"     # BOM row not found in netlist
    NOT_CONFIRMED = "not_confirmed"               # mapping not human-confirmed
    NO_MODES_COMPUTED = "no_modes_computed"       # component has no mode split
    INJECTION_FAILED = "injection_failed"         # rule ran and refused
    #: The user narrowed the campaign and left this one out. Its failure rate
    #: STILL counts against the denominator -- choosing not to look at a failure
    #: mode is not the same as that mode being covered.
    NOT_SELECTED = "not_selected"
    #: The mode has no simulation mechanism: a custom mode with no simulate-as
    #: chosen, or a mode the user set to "not simulated" (feature batch 13-17,
    #: F13 D9). Its failure rate stays in the denominator.
    NOT_MAPPED = "not_mapped"


# -- variant / simulate-as fields (feature batch 13-17, contract C5) ----------
# Shared by PlannedFault, ExcludedFault and FaultRunResult. All defaulted, so a
# plan or run stored before the batch still validates.
#
#   simulateAs    the mechanism key the fault was injected as; `mode` stays the
#                 identity. None when not simulated (or on old records).
#   variant       1-based index of this sweep value, the `n` of the label's
#                 `#n` suffix (`R1:drift#2[pct=-20]`); None when not swept.
#   variantCount  how many values the mode's sweep has; None when not swept.
#   variantParams the params of THIS variant; {} when not swept.
#   external      a fault on an external source (sourceScope "external"):
#                 planned and run, lambda 0, excluded from every lambda total
#                 and coverage figure.


class PlannedFault(BaseModel):
    """One fault that can actually be simulated."""

    model_config = ConfigDict(populate_by_name=True)

    component_id: str = Field(..., alias="componentId")
    designator: str
    mode: str
    mode_group: str = Field("", alias="modeGroup")
    label: str
    pin: Optional[int] = None
    pin_count: Optional[int] = Field(None, alias="pinCount")
    lambda_mode: float = Field(..., alias="lambdaMode")
    params: dict[str, float] = Field(default_factory=dict)
    #: The net a stuck-at-1 fault holds its pin at (D8): the part's own
    #: supply rail when it has one, otherwise the document's supply net.
    supply_net: Optional[str] = Field(None, alias="supplyNet")
    # C5 fields (see the block comment above this class).
    simulate_as: Optional[str] = Field(None, alias="simulateAs")
    variant: Optional[int] = None
    variant_count: Optional[int] = Field(None, alias="variantCount")
    variant_params: dict[str, float] = Field(default_factory=dict, alias="variantParams")
    external: bool = False


class ExcludedFault(BaseModel):
    """One tabulated mode that will NOT be simulated, and why.

    `lambda_mode` is carried deliberately: this failure rate still counts
    against the denominator. Dropping it would inflate coverage.
    """

    model_config = ConfigDict(populate_by_name=True)

    component_id: str = Field(..., alias="componentId")
    designator: str
    mode: str
    mode_group: str = Field("", alias="modeGroup")
    lambda_mode: float = Field(..., alias="lambdaMode")
    reason: ExclusionReason
    detail: str = ""
    pin: Optional[int] = None
    pin_count: Optional[int] = Field(None, alias="pinCount")
    # C5 fields (see the block comment above PlannedFault).
    simulate_as: Optional[str] = Field(None, alias="simulateAs")
    variant: Optional[int] = None
    variant_count: Optional[int] = Field(None, alias="variantCount")
    variant_params: dict[str, float] = Field(default_factory=dict, alias="variantParams")
    external: bool = False


class FaultPlan(BaseModel):
    """What a simulation of this document would and would not cover."""

    model_config = ConfigDict(populate_by_name=True)

    document_id: str = Field(..., alias="documentId")
    netlist_import_id: Optional[str] = Field(None, alias="netlistImportId")
    supply_net: Optional[str] = Field(None, alias="supplyNet")

    faults: list[PlannedFault] = Field(default_factory=list)
    excluded: list[ExcludedFault] = Field(default_factory=list)

    total_lambda: float = Field(0.0, alias="totalLambda")
    injectable_lambda: float = Field(0.0, alias="injectableLambda")
    excluded_lambda: float = Field(0.0, alias="excludedLambda")

    warnings: list[str] = Field(default_factory=list)

    #: Distinct (component, mode) pairs planned from a draft's type, whose lambda
    #: is not known yet (feature 9, D9). Their faults carry lambda 0 until then.
    pending_modes: int = Field(0, alias="pendingModes")

    @property
    def injectable_share(self) -> float:
        """Fraction of the document's failure rate a simulation can examine."""
        return self.injectable_lambda / self.total_lambda if self.total_lambda else 0.0


class RunStatus(str, Enum):
    OK = "ok"
    FAILED = "failed"           # the simulator could not produce a result


class FaultRunResult(BaseModel):
    """Outcome of one simulated fault, compared against the golden run."""

    model_config = ConfigDict(populate_by_name=True)

    fault_id: int = Field(..., alias="faultId")
    label: str
    designator: str
    mode: str
    lambda_mode: float = Field(0.0, alias="lambdaMode")
    #: The pin this fault was injected at, and the mode's pin count, carried
    #: from PlannedFault (feature 11) so a stored run can be reweighted per
    #: pin without re-deriving them from the label.
    pin: Optional[int] = None
    pin_count: Optional[int] = Field(None, alias="pinCount")
    status: RunStatus = RunStatus.OK
    measures: dict[str, float] = Field(default_factory=dict)
    deltas: dict[str, float] = Field(default_factory=dict)
    detected: bool = False
    reasons: list[str] = Field(default_factory=list)
    #: Diagnostics the SIMULATOR emitted. A run can return numbers and still be
    #: worth questioning -- LTspice will relax its tolerance to get through a
    #: stiff transient and report success.
    warnings: list[str] = Field(default_factory=list)
    # C5 fields (see the block comment above PlannedFault).
    simulate_as: Optional[str] = Field(None, alias="simulateAs")
    variant: Optional[int] = None
    variant_count: Optional[int] = Field(None, alias="variantCount")
    variant_params: dict[str, float] = Field(default_factory=dict, alias="variantParams")
    external: bool = False


class SimulationState(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    ERROR = "error"


class SimulationRun(BaseModel):
    """A whole campaign: one golden run plus every planned fault."""

    model_config = ConfigDict(populate_by_name=True)

    id: str
    document_id: str = Field(..., alias="documentId")
    project_id: str = Field(..., alias="projectId")
    #: Pinned, not looked up at read time: a document can accumulate several
    #: imports, and a later re-upload must not silently reinterpret old results.
    netlist_import_id: str = Field(..., alias="netlistImportId")

    #: The settings that produced this result -- signals watched, time window,
    #: faults selected. A coverage figure is not interpretable without them, and
    #: restoring a stored run needs them to show the same page state.
    settings: dict[str, Any] = Field(default_factory=dict)

    state: SimulationState = SimulationState.PENDING
    error: Optional[str] = None

    golden_status: RunStatus = Field(RunStatus.OK, alias="goldenStatus")
    golden_measures: dict[str, float] = Field(default_factory=dict,
                                              alias="goldenMeasures")
    golden_warnings: list[str] = Field(default_factory=list, alias="goldenWarnings")

    #: Feature 10 (D9): the golden deck's per-part operating point, keyed by
    #: designator, plus how it got there. `opPointStatus` is `"none"` when no
    #: probes were sent, `"unsupported_simulator"` when the resolved engine
    #: cannot measure one, `"runner_outdated"` when probes were sent but no
    #: value came back (an older runner ignored them), and `"ok"` otherwise.
    #: `opPointWarnings` is filled by the backfill step (Task 7), not here --
    #: it lists BOM rows the golden run could not match.
    op_point: dict[str, dict] = Field(default_factory=dict, alias="opPoint")
    op_point_status: str = Field("none", alias="opPointStatus")
    op_point_warnings: list[str] = Field(default_factory=list, alias="opPointWarnings")

    runs: list[FaultRunResult] = Field(default_factory=list)
    excluded: list[ExcludedFault] = Field(default_factory=list)

    total_lambda: float = Field(0.0, alias="totalLambda")
    detected_lambda: float = Field(0.0, alias="detectedLambda")
    excluded_lambda: float = Field(0.0, alias="excludedLambda")

    created_at: Optional[str] = Field(None, alias="createdAt")
    updated_at: Optional[str] = Field(None, alias="updatedAt")

    @property
    def coverage(self) -> float:
        """Failure-rate-weighted diagnostic coverage.

        Denominator is the TOTAL tabulated failure rate, including modes that
        could not be injected. Computing it over simulatable modes only would
        report a number that means nothing.
        """
        return self.detected_lambda / self.total_lambda if self.total_lambda else 0.0


class MeasurementSignal(BaseModel):
    """One thing to measure. `kind` mirrors what a SPICE deck can save."""

    model_config = ConfigDict(populate_by_name=True)

    kind: str = Field(..., pattern="^(v|vdiff|i)$")
    a: str
    b: Optional[str] = None
    device: Optional[str] = None

    def key(self) -> str:
        if self.kind == "v":
            return f"v({self.a})"
        if self.kind == "vdiff":
            return f"v({self.a},{self.b})"
        return f"i({self.device or self.a})"


class PlanSettings(BaseModel):
    """Body for `POST .../simulation/plan` (feature 12, D4).

    The route also keeps its existing query parameters for older callers.
    Every field here is optional and defaults to the query parameters' own
    defaults, so a caller that sends a body wins field-by-field over the
    query string, and a caller that sends neither gets the old behaviour.
    """

    model_config = ConfigDict(populate_by_name=True)

    supply_net: Optional[str] = Field(None, alias="supplyNet")
    require_confirmed: bool = Field(True, alias="requireConfirmed")
    drift_pct: float = Field(50.0, alias="driftPct")
    drift_overrides: dict[str, float] = Field(default_factory=dict,
                                              alias="driftOverrides")
    #: Campaign default sweep lists per mechanism key, e.g. {"drift": [20, -20]}
    #: (feature batch 13-17, C5). See SimulationRequest for the precedence.
    sweep_values: dict[str, list[float]] = Field(default_factory=dict,
                                                 alias="sweepValues")
    #: Per-part sweep lists: {componentId: {mechanismKey: [values]}}.
    part_sweeps: dict[str, dict[str, list[float]]] = Field(default_factory=dict,
                                                           alias="partSweeps")

    @field_validator("drift_pct")
    @classmethod
    def _drift_pct_in_range(cls, v: float) -> float:
        return _check_drift_pct(v)

    @field_validator("drift_overrides")
    @classmethod
    def _drift_overrides_in_range(cls, v: dict[str, float]) -> dict[str, float]:
        return _check_drift_overrides(v)


class SimulationRequest(BaseModel):
    """Everything a campaign needs that is not already on the document."""

    model_config = ConfigDict(populate_by_name=True)

    #: No tstop/tstep. The time window is the deck's own `.tran` directive,
    #: passed through untouched -- regenerating it here discarded the maximum
    #: timestep and the `uic`/`startup` modifiers, which is what made
    #: fast circuits (oscillators above a few hundred kHz) simulate as a flat
    #: line. See app/services/simulators/ltspice.py.
    #:
    #: `tsettle` stays, because it is not a deck setting: it selects the window
    #: that is MEASURED once the simulation has run.
    tsettle: float = Field(0.0, ge=0)
    #: "Golden run only" (feature 10, D8): deck 0 alone, no faults, no
    #: detection signals required, no coverage. Every fault campaign STILL
    #: collects the operating point on its own golden deck regardless of
    #: this flag -- this only controls whether faults are injected at all.
    golden_only: bool = Field(False, alias="goldenOnly")
    signals: list[MeasurementSignal] = Field(default_factory=list)
    supply_net: Optional[str] = Field(None, alias="supplyNet")
    #: Require human confirmation of the taxonomy mapping before simulating.
    #: Default on: an LLM-derived classification selects the Annex A table, and
    #: injecting on an unconfirmed guess yields confident nonsense.
    require_confirmed: bool = Field(True, alias="requireConfirmed")
    #: Which tool should run this campaign. None means "decide automatically":
    #: the netlist's own markers are detected fresh and win outright, and this
    #: field supplies only the fallback when detection is not confident. Kept
    #: as a plain string checked against the registry, not an enum -- a third
    #: simulator must not require editing this model.
    simulator: Optional[str] = None
    #: Fault labels to run. None or empty means every injectable fault.
    #:
    #: Narrowing the campaign does NOT narrow the denominator: everything left
    #: out is recorded as excluded with reason `not_selected` and its failure
    #: rate still counts. Choosing not to examine a failure mode is not the same
    #: as covering it, and a coverage figure that quietly forgot the difference
    #: would rise every time the user ran fewer faults.
    faults: Optional[list[str]] = None
    thresholds: dict[str, float] = Field(default_factory=dict)
    #: The campaign's drift size (feature 12, D1): written into every `drift`
    #: fault's `params["pct"]` by the planner. Defaults to +50, the value the
    #: campaign always used before this field existed, so behaviour is
    #: unchanged until someone edits it.
    drift_pct: float = Field(50.0, alias="driftPct")
    #: Per-part overrides (D2), keyed by component id. A part with no entry
    #: uses `drift_pct`; an entry for a part that has no `drift` mode, or that
    #: no longer exists, is simply never looked up (the planner is keyed by
    #: component id too).
    drift_overrides: dict[str, float] = Field(default_factory=dict,
                                              alias="driftOverrides")
    #: Campaign default sweep lists per mechanism key (feature batch 13-17,
    #: C5), e.g. {"drift": [20, -20, 45, -45], "over_voltage": [5, 10]}.
    #: Precedence for a mode's swept param: the mode's own `params` >
    #: `part_sweeps` > `drift_overrides` (drift only) > `sweep_values` >
    #: `drift_pct` (drift only) > the mechanism default. When neither new field
    #: says otherwise, `drift_pct` / `drift_overrides` mean
    #: sweepValues.drift=[driftPct] / partSweeps[cid].drift=[v].
    sweep_values: dict[str, list[float]] = Field(default_factory=dict,
                                                 alias="sweepValues")
    #: Per-part sweep lists: {componentId: {mechanismKey: [values]}}.
    part_sweeps: dict[str, dict[str, list[float]]] = Field(default_factory=dict,
                                                           alias="partSweeps")

    @field_validator("drift_pct")
    @classmethod
    def _drift_pct_in_range(cls, v: float) -> float:
        return _check_drift_pct(v)

    @field_validator("drift_overrides")
    @classmethod
    def _drift_overrides_in_range(cls, v: dict[str, float]) -> dict[str, float]:
        return _check_drift_overrides(v)

    @field_validator("signals")
    @classmethod
    def _signals_required_unless_golden_only(
            cls, v: list[MeasurementSignal], info) -> list[MeasurementSignal]:
        """A normal campaign needs at least one signal to detect a fault
        against; a golden-only run injects nothing, so there is nothing to
        detect and none are required (D8). `golden_only` is declared earlier
        in this model, so it is already validated and present in `info.data`
        by the time this runs."""
        if not v and not info.data.get("golden_only", False):
            raise ValueError(
                "at least one signal is required unless goldenOnly is set")
        return v

    @field_validator("simulator")
    @classmethod
    def _simulator_is_registered(cls, v: Optional[str]) -> Optional[str]:
        """Rejected against the live registry, not a hardcoded enum here --
        deferred import so this module (loaded by the registry's own
        dependencies) does not have to import the registry at module load
        time, which would be circular."""
        if v is None:
            return v
        from app.services.simulators.registry import REGISTRY

        if v not in REGISTRY:
            raise ValueError(
                f"unknown simulator {v!r}; registered: {sorted(REGISTRY)}")
        return v


class SimulationSummary(BaseModel):
    """List-view row: never carries measurements or netlists."""

    model_config = ConfigDict(populate_by_name=True)

    id: str
    document_id: str = Field(..., alias="documentId")
    state: SimulationState
    coverage: float = 0.0
    run_count: int = Field(0, alias="runCount")
    excluded_count: int = Field(0, alias="excludedCount")
    created_at: Optional[str] = Field(None, alias="createdAt")


# -- mechanism catalogue (feature batch 13-17, contract C5) -------------------

class MechanismParam(BaseModel):
    """One tunable parameter of a mechanism, e.g. drift's `pct`."""

    model_config = ConfigDict(populate_by_name=True)

    name: str
    unit: str = ""
    default: Optional[float] = None
    min: Optional[float] = None
    max: Optional[float] = None
    #: Whether a list of values (a sweep, F14) is accepted for it.
    sweepable: bool = False


class MechanismOut(BaseModel):
    """One entry of `GET /simulation/mechanisms`: what a mode can be
    simulated as, for the simulate-as dropdown and the sweep editor."""

    model_config = ConfigDict(populate_by_name=True)

    key: str
    label: str
    #: The injection rule (recipes.RULE_*); None when not injectable.
    rule: Optional[str] = None
    #: Expands to one fault per pin (stuck-at).
    per_pin: bool = Field(False, alias="perPin")
    #: Which rows it may be chosen for: any part, or only (voltage / current)
    #: source cards.
    applies_to: Literal["any", "voltage_source", "current_source", "source"] = Field(
        "any", alias="appliesTo")
    params: list[MechanismParam] = Field(default_factory=list)
    injectable: bool = True
    #: Why it is not injectable, when it is not.
    reason: str = ""
