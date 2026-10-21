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

from typing import Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models.mode_contract import ModeSource


class VariantResult(BaseModel):
    """One sweep variant's outcome under a mode's row (feature batch 13-17,
    F14 S5), e.g. "at +20% drift: DC shift on v(out) ..."."""
    model_config = ConfigDict(populate_by_name=True)

    params: dict[str, float] = Field(default_factory=dict)
    #: The fault label of this variant, e.g. "R1:drift#2[pct=-20]".
    label: str
    #: None when the variant did not run.
    detected: Optional[bool] = None
    text: str = ""
    #: False when the simulator failed on this variant.
    ok: bool = True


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

    # -- effective mode identity (feature batch 13-17, contract C6) ----------
    #: The mode's identity key (a standard key or a "cm_" key) that every
    #: sync and simulation link-up keys on; `failureMode` stays the display
    #: label. "" on rows stored before the batch until backfilled on read.
    failure_mode_key: str = Field("", alias="failureModeKey")
    mode_source: ModeSource = Field("standard", alias="modeSource")
    #: The mechanism the mode is simulated as; None = not simulated. On a row
    #: that carries simulation evidence it is the mechanism that EVIDENCE was
    #: produced with, and it is not moved when the mode is remapped: the row
    #: turns `stale` instead, and turns back when the mapping is reverted.
    simulate_as: Optional[str] = Field(None, alias="simulateAs")
    #: Per-variant outcomes when the mode was swept (F14); [] otherwise.
    variant_results: list[VariantResult] = Field(default_factory=list,
                                                 alias="variantResults")
    #: A fault on an external source (F15 D15-1): robustness evidence only,
    #: failureRateFm 0, excluded from every metric, never coverage nor gap.
    external: bool = False
    #: The mode's simulate-as or params changed since the run that filled
    #: this row's local effect (F13 D11): re-run the simulation.
    stale: bool = False
    #: "overridden" when the component's lambda comes from a rate override
    #: (F16 O6), else "calculated".
    lambda_source: Literal["calculated", "overridden"] = Field(
        "calculated", alias="lambdaSource")
    #: Which terms of the component's lambda are overridden (F16 O6), as the
    #: breakdown's `overrides` keys ("lambda_ref", "lambda_op", "pi_T", ...).
    #: [] when lambdaSource is "calculated". The Excel "λ source" column names
    #: them.
    lambda_overrides: list[str] = Field(default_factory=list,
                                        alias="lambdaOverrides")
    #: The mode's own justification note and description (F13 D3), copied
    #: from the effective mode so the exports and the assistant can show them
    #: without re-reading the component.
    mode_note: Optional[str] = Field(None, alias="modeNote")
    mode_description: Optional[str] = Field(None, alias="modeDescription")
    #: The mode's own mechanism params (C1 `params`) as they were when this
    #: row's simulation evidence was recorded, next to `simulateAs`. Together
    #: they are the configuration the evidence belongs to: the sync compares
    #: them with the mode's current ones to decide `stale` (F13 D11).
    mode_params: dict[str, Union[float, list[float]]] = Field(
        default_factory=dict, alias="modeParams")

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

    # -- IEC 61508 (feature 19) ----------------------------------------------
    #: The 61508 judgement, used only on documents whose safetyStandard is
    #: IEC61508 (None on ISO 26262 documents). "safe" | "dangerous" |
    #: "noEffect" (IEC 61508-4 3.6.13/3.6.14: neither safe nor dangerous, left
    #: out of the SFF). The rationale, safety measure, DC band (residualCoverage)
    #: and provenance (residualSource) reuse the residual fields above. On a
    #: 61508 row residualSafetyViolation is server-derived as
    #: failureClass == "dangerous", so code that reads it stays correct.
    failure_class: Optional[Literal["safe", "dangerous", "noEffect"]] = Field(
        None, alias="failureClass")
    #: Computed, FIT. None means N/A (the class does not use that column):
    #: safe -> S = lambdaFm; dangerous -> DD = lambdaFm x DC, DU = lambdaFm x
    #: (1 - DC); noEffect -> all None. Always None on ISO 26262 rows.
    lambda_s: Optional[float] = Field(None, alias="lambdaS")
    lambda_dd: Optional[float] = Field(None, alias="lambdaDD")
    lambda_du: Optional[float] = Field(None, alias="lambdaDU")
    #: Computed. A failure mode has one row per system effect, each carrying
    #: the full rate, so the system SFF counts each (component, mode key, pin)
    #: once, through its worst row (dangerous > safe > noEffect; among
    #: dangerous rows the lowest DC; ties -> lowest rowNumber). On every other
    #: row of that group this holds the id of the counted row; None on the
    #: counted row and on ISO 26262 rows.
    sff_excluded_by: Optional[str] = Field(None, alias="sffExcludedBy")

    # -- user-editable workflow, as in FMEDA ---------------------------------
    #: Review workflow state, edited via the drawer. Not a safety judgement and
    #: NOT a generated column, so it survives a PUT untouched. Values are
    #: "In Progress" | "In Review" | "Completed"; defaults to the unstarted one.
    status: str = Field("In Progress", alias="status")
    #: Free-text action the engineer records for this row. Replaces the old
    #: `notes` column. User-editable and survives a PUT.
    recommended_action: str = Field("", alias="recommendedAction")

    @model_validator(mode="before")
    @classmethod
    def _legacy_evidence_mechanism(cls, data):
        """A row stored before feature batch 13-17 has no `simulateAs`. When
        it carries simulation evidence (simulated, or an attempt that
        produced nothing) that evidence was injected as the mode's own key --
        identity and mechanism were one string then -- so that key is the
        mechanism it records. Without this, every old simulated row would read
        as evidence for "not simulated" and the first sync would mark it
        stale. A row without evidence keeps None; the sync fills it."""
        if (isinstance(data, dict)
                and "simulateAs" not in data and "simulate_as" not in data
                and not data.get("incomplete")
                and (data.get("simulated") or str(data.get("localEffect") or "")
                     .startswith("simulation attempted"))):
            key = data.get("failureModeKey") or data.get("failureMode")
            if key:
                data = {**data, "simulateAs": key}
        return data

    @model_validator(mode="after")
    def _backfill_failure_mode_key(self) -> "FmedaRow":
        """A row stored before feature batch 13-17 has no `failureModeKey`.
        Its `failureMode` was the mode's key then (the generator wrote the key,
        and the old Add-failure-mode endpoint keyed a custom mode by its name),
        so that text IS its identity key. Backfilling it on every read lets the
        sync and the exports key on one field for old and new rows alike."""
        if not self.failure_mode_key:
            self.failure_mode_key = self.failure_mode
        return self


class FmedaSheet(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    document_id: str = Field(..., alias="documentId")
    rows: list[FmedaRow] = Field(default_factory=list)
    generated_at: Optional[str] = Field(None, alias="generatedAt")
    #: Which simulation run supplied the local effects, if any.
    simulation_run_id: Optional[str] = Field(None, alias="simulationRunId")
    warnings: list[str] = Field(default_factory=list)
