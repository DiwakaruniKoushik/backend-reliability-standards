# app/models/runner.py
"""
Simulation runners: the machines that actually execute LTspice.

WHY THIS EXISTS
    LTspice is a native Windows/macOS binary. The deployed backend is a Linux
    container and cannot run it, and the container cannot reach an engineer's
    laptop either -- the laptop has no public address and no inbound ports. So
    the laptop connects OUT and asks for work. That is what a runner is: a small
    program on a machine that has LTspice, long-polling this service for jobs.

WHAT A RUNNER IS TRUSTED WITH, AND WHAT IT IS NOT
    It executes decks and returns measurements. It does NOT decide whether a
    fault was detected, and it does not compute coverage. Those are the numbers
    that end up in a safety argument, so they are produced by this service from
    the runner's measurements -- one implementation, one version, auditable in
    one place. A runner with a different LTspice build changes the physics it
    reports, which is real and is recorded; it must not also change the verdict.

TOKENS
    A runner authenticates with a bearer token issued once at pairing. Only the
    token's SHA-256 is stored, so a database disclosure does not yield working
    credentials. Pairing itself is authenticated as a SLIKWORKS user, and the
    runner is bound to that user: a job is only ever offered to a runner its
    owner paired.
"""

from __future__ import annotations

from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

#: The simulator the pre-map capability fields described. Named once, here,
#: because this module is where the legacy shape is translated -- everywhere
#: else reads the map.
_LEGACY_SIMULATOR = "ltspice"


class JobState(str, Enum):
    """Lifecycle of one dispatched campaign.

    `stale` is not an error -- it is a job whose runner stopped reporting, put
    back so another (or the same) runner can pick it up rather than leaving the
    user waiting on a machine that went to sleep.
    """

    QUEUED = "queued"
    CLAIMED = "claimed"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    STALE = "stale"


class RunnerCapabilities(BaseModel):
    """What a machine advertises at pairing.

    `simulators` is the load-bearing one: a name -> version map, stamped onto
    every run so a coverage figure can be traced to the simulator that produced
    it. Two engineers on different builds can legitimately get different
    numbers, and that has to be visible rather than inferred.

    WHY A MAP RATHER THAN A FLAG PER TOOL
        It started as `ltspice: bool` plus `ltspiceVersion`. A second simulator
        would have meant a second pair, a third a third -- a schema change every
        time, in a model that machines in the field also send. A map costs one
        migration and never another.

    THE LEGACY FIELDS ARE DERIVED, BOTH WAYS
        Machines already paired keep sending `{"ltspice": true,
        "ltspiceVersion": ...}` and cannot be upgraded in lockstep with this
        service, so an old payload is folded INTO the map on receipt. Readers
        that still expect the old fields keep working because they are filled
        back OUT of the map. Neither side has to know about the other.
    """

    model_config = ConfigDict(populate_by_name=True)

    #: simulator name -> version string (None when the version is unknown).
    simulators: dict[str, Optional[str]] = Field(default_factory=dict)
    #: Deprecated, derived from `simulators`. Kept so an agent or a reader from
    #: before the map existed continues to work; do not read these in new code.
    ltspice: bool = False
    ltspice_version: Optional[str] = Field(None, alias="ltspiceVersion")
    agent_version: Optional[str] = Field(None, alias="agentVersion")
    platform: Optional[str] = None
    cpu_count: Optional[int] = Field(None, alias="cpuCount")

    @model_validator(mode="after")
    def _reconcile_legacy_aliases(self) -> "RunnerCapabilities":
        """Make the map and the legacy pair agree, whichever arrived.

        An old agent sends only the flags; a current one sends only the map. A
        machine must not appear to lack a simulator merely because of which
        shape it speaks.
        """
        legacy = _LEGACY_SIMULATOR
        if self.ltspice and legacy not in self.simulators:
            # Old shape in: fold it into the map.
            self.simulators = {**self.simulators, legacy: self.ltspice_version}
        elif legacy in self.simulators:
            # New shape in: fill the aliases back out for older readers.
            self.ltspice = True
            self.ltspice_version = self.simulators[legacy]
        return self

    def has(self, simulator: str) -> bool:
        """Whether this machine advertises `simulator` at all."""
        return simulator in self.simulators


class Runner(BaseModel):
    """A paired machine. Never carries the raw token."""

    model_config = ConfigDict(populate_by_name=True)

    id: str
    #: Supabase subject of the user who paired it. Scopes every dispatch.
    user_id: str = Field(..., alias="userId")
    hostname: str
    capabilities: RunnerCapabilities = Field(default_factory=RunnerCapabilities)
    created_at: Optional[str] = Field(None, alias="createdAt")
    last_seen: Optional[str] = Field(None, alias="lastSeen")
    #: Derived, not stored: last_seen within the online window. A runner that
    #: stopped polling is indistinguishable from one that was switched off, and
    #: both mean "cannot simulate right now".
    online: bool = False


class DeckSpec(BaseModel):
    """One netlist to execute.

    `fault_id` 0 is the fault-free (golden) deck by convention, matching the
    wave storage keys, so the runner needs no special case for it.
    """

    model_config = ConfigDict(populate_by_name=True)

    fault_id: int = Field(..., alias="faultId")
    label: str
    netlist: str


class JobRequest(BaseModel):
    """The whole campaign, handed to a runner in one message.

    Sent as ONE job rather than one job per fault: a campaign is a golden run
    plus faults that are only meaningful against it, and splitting them across
    dispatches would let a runner vanish halfway and leave results that cannot
    be compared to anything.
    """

    model_config = ConfigDict(populate_by_name=True)

    job_id: str = Field(..., alias="jobId")
    decks: list[DeckSpec]
    #: No tstop/tstep: each deck carries its own `.tran`, so a runner cannot
    #: apply a time window the server did not simulate against.
    tsettle: float
    signals: list[dict[str, Any]]
    #: Runaway guards, sent rather than hard-coded in the runner so they can be
    #: tuned here without shipping a new agent.
    golden_timeout: float = Field(120.0, alias="goldenTimeout")
    fault_timeout_floor: float = Field(30.0, alias="faultTimeoutFloor")
    fault_timeout_factor: float = Field(6.0, alias="faultTimeoutFactor")
    #: Feature 10 D6: the golden deck's operating-point probes, additive so an
    #: older runner that does not read this key still completes the campaign.
    op_point: list[dict[str, Any]] = Field(default_factory=list, alias="opPoint")
    op_point_save_all: bool = Field(False, alias="opPointSaveAll")


class DeckResult(BaseModel):
    """What the runner measured for one deck.

    Measures are computed on the FULL trace; `waves` is separately decimated for
    plotting. Measuring the decimated series instead would quietly change rms
    and peak-to-peak, which are exactly the quantities the detection thresholds
    compare.
    """

    model_config = ConfigDict(populate_by_name=True)

    fault_id: int = Field(..., alias="faultId")
    status: str = "ok"                       # "ok" | "failed"
    measures: dict[str, float] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    error: str = ""
    seconds: float = 0.0
    #: signal -> {t: [...], y: [...]}, already decimated by the runner.
    waves: dict[str, dict[str, list[float]]] = Field(default_factory=dict)
    #: Feature 10 D6/D7: ref -> OpResult (as a dict), present only on the
    #: golden deck and only from a runner new enough to measure it. Absent
    #: (None) on a fault deck and on any row from an older runner.
    op_point: Optional[dict[str, dict]] = Field(None, alias="opPoint")


class JobResult(BaseModel):
    """Everything a runner returns for a campaign."""

    model_config = ConfigDict(populate_by_name=True)

    results: list[DeckResult]
    #: Which machine and which LTspice produced this. Recorded on the run.
    ltspice_version: Optional[str] = Field(None, alias="ltspiceVersion")
    agent_version: Optional[str] = Field(None, alias="agentVersion")
    hostname: Optional[str] = None
