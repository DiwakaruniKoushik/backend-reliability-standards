# app/models/failure_modes_view.py
"""What the Failure-modes step shows for one row (feature 9, D2).

Derived on every read, never stored: a draft's modes come from its IEC 61709
type, its effective mode-only input and the document environment, and a
computed row's come from its stored breakdown. `lambda_mode` is None until the
row has a lambda_op.

Feature batch 13-17 (contract C4) extends the view with the effective-mode
fields of C1, the raw mode overrides, and the source-row state, so the mode
editor can render a row, its removed standard modes and the overrides that no
longer match the standard split, without a second request.
"""
from __future__ import annotations

from typing import Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field

from app.models.mode_contract import ModeSource
from app.models.reliability_component import ModeOverride, SourceScope

ModesStatus = Literal["split", "needs_input", "not_tabulated", "no_type", "no_split"]
ModeKey = Literal["package_type", "ceramic_class", "nominal_voltage_v", "material"]


class ModeRow(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    mode: str
    label: str
    percent: float
    lambda_mode: Optional[float] = Field(None, alias="lambdaMode")
    #: Added by the user (Add failure mode), not tabulated by the standard.
    #: Kept for compatibility: true exactly when `source` is "custom".
    added: bool = False

    # -- effective-mode fields (feature batch 13-17, C1 / C4) -----------------
    source: ModeSource = "standard"
    #: The standard's own percent; None for a custom mode.
    standard_percent: Optional[float] = Field(None, alias="standardPercent")
    #: The RESOLVED mechanism (mode_contract.mode_simulate_as): None means the
    #: mode is not simulated. The view is derived, so the absent-vs-null
    #: distinction of the stored mode is already applied here.
    simulate_as: Optional[str] = Field(None, alias="simulateAs")
    #: The mode's own mechanism params; a list is a sweep. {} = defaults.
    params: dict[str, Union[float, list[float]]] = Field(default_factory=dict)
    note: Optional[str] = None
    description: Optional[str] = None
    #: A standard mode the user removed. Listed so the UI can restore it, with
    #: `percent` set to its standard percent; never counted in `sumPercent`.
    removed: bool = False


class OrphanedOverride(BaseModel):
    """An edit/remove override whose standard key the current split lacks."""
    model_config = ConfigDict(populate_by_name=True)

    mode: str
    kind: Literal["edit", "remove", "custom"]
    reason: str


class ModeInputState(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    key: ModeKey
    value: Optional[Union[str, float]] = None
    #: "request" (stored on the row) or the part-data source: "rule" | "ai" | "user".
    source: Optional[str] = None


class ModesView(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    component_id: str = Field(..., alias="componentId")
    name: str
    value_model: Optional[str] = Field(None, alias="valueModel")
    order: int = 0
    computed: bool
    mapping_confirmed: bool = Field(False, alias="mappingConfirmed")
    status: ModesStatus
    lambda_op: Optional[float] = Field(None, alias="lambdaOp")
    modes: list[ModeRow] = Field(default_factory=list)
    mode_group: Optional[str] = Field(None, alias="modeGroup")
    mode_input: Optional[ModeInputState] = Field(None, alias="modeInput")
    reason: Optional[str] = None

    # -- feature batch 13-17 (C4) ---------------------------------------------
    #: The component's stored mode overrides, verbatim.
    overrides: list[ModeOverride] = Field(default_factory=list)
    #: Sum of `percent` over the rows that are not `removed`.
    sum_percent: float = Field(0.0, alias="sumPercent")
    #: True for an independent V/I source row (request.source_kind set).
    is_source: bool = Field(False, alias="isSource")
    source_kind: Optional[Literal["voltage", "current"]] = Field(None, alias="sourceKind")
    #: The scope in effect on a source row: the stored one, or "external" when
    #: none was ever set (D15-1). null on every non-source row.
    source_scope: Optional[SourceScope] = Field(None, alias="sourceScope")
    #: Edit/remove overrides whose key the current standard split lacks.
    orphaned: list[OrphanedOverride] = Field(default_factory=list)
    #: Source-row presets (F15 P3), offered never applied. [] for other rows.
    presets: list[ModeRow] = Field(default_factory=list)
    #: The document's analysis mode; "standards" hides simulate-as and params.
    analysis_mode: Literal["simulation", "standards"] = Field(
        "simulation", alias="analysisMode")


class ModeInputBody(BaseModel):
    """PUT /components/{id}/mode-input (D5). value None clears the key."""
    model_config = ConfigDict(populate_by_name=True)

    key: ModeKey
    value: Optional[Union[str, float]] = None


# -- feature batch 13-17 request / response bodies (contract C3) -------------

class ModesPutBody(BaseModel):
    """PUT /components/{id}/modes: replace the component's overrides list."""
    model_config = ConfigDict(populate_by_name=True)

    overrides: list[ModeOverride] = Field(default_factory=list)


class SourceScopeBody(BaseModel):
    """PUT /components/{id}/source-scope."""
    model_config = ConfigDict(populate_by_name=True)

    source_scope: SourceScope = Field(..., alias="sourceScope")


class ApplyToTypeSkipped(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    component_id: str = Field(..., alias="componentId")
    reason: str


class ApplyToTypeResult(BaseModel):
    """POST .../components/{id}/modes/apply-to-type (body {})."""
    model_config = ConfigDict(populate_by_name=True)

    updated: list[str] = Field(default_factory=list)
    skipped: list[ApplyToTypeSkipped] = Field(default_factory=list)
