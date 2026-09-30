# app/models/fmeda_sheet.py
"""
One FMEDA form-sheet row: component x failure mode x system effect.

CARTESIAN BY DESIGN
    Every system effect gets a row for every failure mode, matching
    slikworks-fmeda-backend. The AI does not choose which effect applies -- it
    answers, per row, whether THIS mode can cause THIS effect, and says so
    through residualSafetyViolation plus a rationale. "No" is how a row records
    that the effect does not apply.
"""

from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, ConfigDict, Field


class FmedaRow(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    id: str
    row_number: int = Field(..., alias="rowNumber")

    # -- generated from the document -----------------------------------------
    component_id: str = Field(..., alias="componentId")
    component_name: str = Field(..., alias="componentName")
    component_failure_rate: float = Field(..., alias="componentFailureRate")   # lambda
    failure_mode: str = Field(..., alias="failureMode")
    failure_mode_distribution: float = Field(..., alias="failureModeDistribution")  # alpha
    failure_rate_fm: float = Field(..., alias="failureRateFm")                 # lambda x alpha

    # -- which pin this row is for (feature 11) -------------------------------
    #: The pin's index in the part's node order, the same number the fault
    #: label carries (`XU1:pin2_...`). None for a part-level row -- a mode
    #: the planner does not expand per pin, or a component with no pin sets
    #: at all (no netlist, so `pin_targets` was never consulted).
    pin: Optional[int] = None
    #: The pin's net, as written in the netlist. None alongside `pin`.
    pin_net: Optional[str] = Field(None, alias="pinNet")

    # -- from the fault simulation -------------------------------------------
    #: What was observed, e.g. "pp out of band on i(D1): 2.134e-10 -> 1.465e-15",
    #: or why nothing was, e.g. "not simulated - no circuit representation".
    local_effect: str = Field("", alias="localEffect")
    #: True only when a campaign actually exercised this mode.
    simulated: bool = False
    #: The campaign's verdict, kept as EVIDENCE. It is not coverage: the
    #: measured node is an observation point, not a declared safety mechanism.
    simulation_detected: Optional[bool] = Field(None, alias="simulationDetected")

    # -- placeholder flag (server-owned) -------------------------------------
    #: True on a row that stands in for a component the sheet INCLUDES but has
    #: not analysed yet -- one with no computed failure-mode split (still a
    #: draft, or calculated but never split into modes). Such a row carries
    #: failureRateFm 0 and is never handed to the AI, so it exists to make the
    #: component visible (and available for Add-failure-mode or hand-filling)
    #: without ever reading as coverage: fmeda_metrics counts it toward the gap
    #: (incompleteRows) and NEVER toward what a diagnostic detects. Generated
    #: only -- it is in _GENERATED_COLUMNS, so a PUT cannot clear it and make an
    #: un-analysed component quietly read as assessed.
    incomplete: bool = Field(False, alias="incomplete")

    # -- the row's system effect ---------------------------------------------
    system_effect_id: str = Field(..., alias="systemEffectId")
    system_effect_title: str = Field("", alias="systemEffectTitle")

    # -- AI-filled ------------------------------------------------------------
    #: Defaults True ("needs evaluation"), not False. row_failure_rates() gates
    #: entirely on this flag, so a row left at its default must keep carrying
    #: its full failure rate rather than silently computing (0.0, 0.0) -- which
    #: would read as "assessed, and this mode cannot violate the safety goal"
    #: for a row nobody has looked at yet. An unassessed sheet must look
    #: unassessed, not report a perfect SPFM. Mirrors slikworks-fmeda-backend's
    #: FormSheetRow, which defaults this same field True: "Default: Yes (needs
    #: evaluation)".
    residual_safety_violation: bool = Field(True, alias="residualSafetyViolation")
    residual_rationale: str = Field("", alias="residualRationale")
    residual_safety_measure_id: Optional[str] = Field(None, alias="residualSafetyMeasureId")
    residual_safety_measure_name: str = Field("", alias="residualSafetyMeasureName")
    residual_coverage: str = Field("None", alias="residualCoverage")
    #: "ai" until a human edits the row, then "user". Nothing generated should
    #: be indistinguishable from something a person decided.
    residual_source: str = Field("ai", alias="residualSource")

    # -- user-filled, as in FMEDA today --------------------------------------
    latent_safety_violation: bool = Field(False, alias="latentSafetyViolation")
    latent_safety_measure_id: Optional[str] = Field(None, alias="latentSafetyMeasureId")
    latent_safety_measure_name: str = Field("", alias="latentSafetyMeasureName")
    latent_coverage: str = Field("None", alias="latentCoverage")

    # -- computed -------------------------------------------------------------
    residual_failure_rate: float = Field(0.0, alias="residualFailureRate")
    latent_failure_rate: float = Field(0.0, alias="latentFailureRate")
    #: The residual measure's DETECTED share of this row's base rate:
    #: failureRateFm x cov_residual when residualSafetyViolation, else 0.0.
    #: Server-computed like the two rates above -- _apply_rates owns it and a
    #: PUT cannot author it. This is base x cov (what the diagnostic CATCHES),
    #: the complement of residualFailureRate (what escapes it), and the
    #: per-row quantity fmeda_metrics sums into totalDpfDet.
    dpf_detected: float = Field(0.0, alias="dpfDetected")

    # -- user-editable workflow, as in FMEDA ---------------------------------
    #: Review workflow state, edited via the drawer. Not a safety judgement and
    #: NOT a generated column, so it survives a PUT untouched. Values are
    #: "In Progress" | "In Review" | "Completed"; defaults to the unstarted one.
    status: str = Field("In Progress", alias="status")
    #: Free-text action the engineer records for this row. Replaces the old
    #: `notes` column. User-editable and survives a PUT.
    recommended_action: str = Field("", alias="recommendedAction")


class FmedaSheet(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    document_id: str = Field(..., alias="documentId")
    rows: list[FmedaRow] = Field(default_factory=list)
    generated_at: Optional[str] = Field(None, alias="generatedAt")
    #: Which simulation run supplied the local effects, if any.
    simulation_run_id: Optional[str] = Field(None, alias="simulationRunId")
    warnings: list[str] = Field(default_factory=list)
