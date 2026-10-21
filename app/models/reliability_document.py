# app/models/reliability_document.py
"""
Pydantic contract for the top-level "Reliability Standards" DOCUMENT.

A project has many Reliability Standards documents (BOM-style). This file
covers the document envelope only -- the container. The component rows that
live inside a document (each carrying a failure-rate request + breakdown) are
a separate layer (models/reliability_component.py) so the document CRUD mirrors
your HAZOP study CRUD one-to-one.

WIRE SHAPE (Option A)
    camelCase on the wire, matching the HAZOP frontend types (HAZOPData /
    HAZOPListItem) so types/reliabilityStandards.ts is a 1:1 port. Field names
    are snake_case in Python; camelCase is applied via alias. Serialize with
    model_dump(by_alias=True); the repo/service do this at the boundary.

    NOTE: the per-component `request` and `breakdown` payloads (defined in the
    component layer) stay snake_case inside, because those ARE the frozen engine
    contract (FailureRateRequest / FailureRateBreakdown). Only this document
    envelope is camelCase. The frontend already handles that split -- the
    calculate endpoint is snake_case too.

STATUS
    Same four-state lifecycle as HAZOP (draft -> in_progress -> in_review ->
    completed) so STATUS_COLORS / STATUS_LABELS port over unchanged.

VERSION
    Kept for parity with HAZOP (starts at 1). Not snapshotted yet; it is a
    plain integer the document owns, incremented by the service on meaningful
    edits later if we add snapshots.

ANALYSIS MODE
    "simulation" (default) or "standards". Chosen once at creation and never
    updated (not in DocumentUpdate): FmedaSheetService.generate() and the AI
    assessment prompt (app/services/fmeda_ai_service.py) both branch on it --
    "standards" skips the fault-simulation run lookup and drops the LOCAL
    EFFECT block from the AI prompt, reasoning failure mode -> effect ->
    measure/coverage instead of from observed circuit behaviour. Documents
    written before this field existed have no stored value and read back as
    "simulation" -- the only path that existed then, so the default is exactly
    correct for them, not a guess.

ENVIRONMENT (IEC 61709 Table 1) -- WHY IT LIVES ON THE DOCUMENT
    E1 / E2 / E3 describe the MISSION, not the part: "stationary, weather
    protected", "stationary, partially or non weather protected", "portable and
    non-stationary, ground vehicle installation". Every component in one BOM
    shares it, so it is chosen once here and stamped onto each component's
    request by the component service (exactly as the three norms are).

    IMMUTABLE after creation, for the same reason the norms are: it selects the
    Annex A column for every digital IC (50/50 stuck-at in E1 vs 5/5/90 in
    E2/E3), so changing it would silently invalidate every stored mode split.

    It is only REQUIRED when the modes axis actually splits (modes_norm =
    IEC61709) -- enforced by the validator below, so the omission surfaces once
    at document creation rather than on every component computation. It is
    deliberately NOT defaulted: guessing E1 would quietly change every
    digital-IC result.
"""

from __future__ import annotations

from enum import Enum
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models.failure_rate import (
    BaseNorm,
    Environment,
    ModesNorm,
    OperatingNorm,
)
from app.standards import catalogue


class DocumentStatus(str, Enum):
    DRAFT = "draft"
    IN_PROGRESS = "in_progress"
    IN_REVIEW = "in_review"
    COMPLETED = "completed"


def _modes_value(modes_norm) -> str:
    """modes_norm arrives as a str-Enum; accept a plain string too."""
    return modes_norm.value if isinstance(modes_norm, Enum) else str(modes_norm)


SafetyStandard = Literal["ISO26262", "IEC61508"]


class Iec61508Inputs(BaseModel):
    """System parameters for the IEC 61508-2 SIL check (feature 19), entered
    on the first Metrics visit and editable afterwards. Only the inputs are
    stored; the SFF and the SIL verdict are always computed on read."""
    model_config = ConfigDict(populate_by_name=True)

    element_type: Literal["A", "B"] = Field(..., alias="elementType")
    hft: int = Field(..., ge=0, le=2)
    target_sil: int = Field(..., ge=1, le=4, alias="targetSil")


# --- Requests ----------------------------------------------------------------

class DocumentCreate(BaseModel):
    """POST body: create a new Reliability Standards document in a project.

    The three norm axes AND the environment are chosen at creation and are
    IMMUTABLE thereafter (changing a base/operating norm would invalidate every
    stored breakdown; changing the environment would invalidate every stored mode
    split). Every component in the document inherits all four. Defaults keep the
    Phase-1 active combination (Custom base, IEC61709 operating, Custom modes),
    for which no environment is needed.
    """
    model_config = ConfigDict(populate_by_name=True)

    name: str = Field(..., min_length=1, max_length=200)
    base_norm: BaseNorm = Field(BaseNorm.CUSTOM, alias="baseNorm")
    operating_norm: OperatingNorm = Field(OperatingNorm.IEC61709, alias="operatingNorm")
    modes_norm: ModesNorm = Field(ModesNorm.CUSTOM, alias="modesNorm")
    environment: Optional[Environment] = Field(
        None,
        description="IEC 61709 Table 1 basic environment (E1/E2/E3). Required "
                    "when modes_norm performs a split (IEC61709); it selects the "
                    "Annex A column. Never defaulted.",
    )
    analysis_mode: Literal["simulation", "standards"] = Field(
        "simulation",
        alias="analysisMode",
        description="Whether this document's FMEDA sheet is built from SPICE "
                    "fault simulation (\"simulation\", the historical path) or "
                    "from the failure-rate standards alone, with no circuit "
                    "evidence (\"standards\") -- e.g. a BOM-only analysis. "
                    "Chosen at creation and immutable thereafter: the sheet "
                    "generator and the AI assessment prompt both branch on it, "
                    "so changing it after rows exist would leave the sheet "
                    "describing a path the document no longer follows.",
    )
    safety_standard: SafetyStandard = Field(
        "ISO26262",
        alias="safetyStandard",
        description="Functional-safety standard of the FMEDA and metrics "
                    "steps (feature 19). Chosen at creation and immutable "
                    "thereafter, like analysisMode.",
    )

    @model_validator(mode="after")
    def _require_environment_for_modes(self) -> "DocumentCreate":
        """A splitting modes norm cannot work without an environment.

        Caught HERE, at document creation, rather than later per component: the
        environment is a document-level choice, so the earliest place the omission
        is knowable is also the cheapest place to report it. Without this the user
        would create a document, add a BOM, and only then hit a 422 on each
        compute.
        """
        modes = _modes_value(self.modes_norm)
        if catalogue.modes_requires_environment(modes) and self.environment is None:
            raise ValueError(
                f"modes_norm {modes!r} requires an 'environment' (IEC 61709 "
                "Table 1: E1, E2 or E3). It selects the Annex A failure-mode "
                "column -- Table A.1 gives 50/50 stuck-at in E1 but 5/5/90 in "
                "E2/E3 -- so it is not defaulted."
            )
        return self

    @model_validator(mode="after")
    def _check_combination(self) -> "DocumentCreate":
        """Fused standards must fill all their fused axes (spec D23)."""
        catalogue.validate_combination(
            _modes_value(self.base_norm), _modes_value(self.operating_norm),
            _modes_value(self.modes_norm),
        )
        return self


class DocumentUpdate(BaseModel):
    """PATCH body: partial update of a document's metadata (name and/or status).

    Norms and environment are NOT updatable here by design (immutable after
    creation -- see the module docstring)."""
    model_config = ConfigDict(populate_by_name=True)

    name: Optional[str] = Field(None, min_length=1, max_length=200)
    status: Optional[DocumentStatus] = None


class DocumentRename(BaseModel):
    """PATCH /rename body: dedicated rename endpoint, mirroring HAZOP's rename."""
    model_config = ConfigDict(populate_by_name=True)

    name: str = Field(..., min_length=1, max_length=200)


# --- Responses ---------------------------------------------------------------

class DocumentListItem(BaseModel):
    """
    Lightweight row for the list page table. Mirrors HAZOPListItem:
    id, name, status, version, updatedAt.
    """
    model_config = ConfigDict(populate_by_name=True)

    id: str
    name: str
    status: DocumentStatus
    version: int
    updated_at: str = Field(..., alias="updatedAt")


class Document(BaseModel):
    """
    Full document envelope. Mirrors HAZOPData's top-level metadata fields plus
    the three (immutable) norm axes and the environment chosen at creation.
    Component rows are fetched via the component layer, not embedded here.

    Norm fields and environment default so documents created before those changes
    (which have no stored value) still validate on read: the norms fall back to
    the Phase-1 combo, and environment reads as None -- correct, because such a
    document predates the modes axis and therefore has no mode splits to explain.
    analysisMode defaults the same way, to "simulation" -- the only path that
    existed before this field, so a pre-existing document is correctly read as
    having used it.
    """
    model_config = ConfigDict(populate_by_name=True)

    id: str
    project_id: str = Field(..., alias="projectId")
    name: str
    status: DocumentStatus
    version: int
    base_norm: BaseNorm = Field(BaseNorm.CUSTOM, alias="baseNorm")
    operating_norm: OperatingNorm = Field(OperatingNorm.IEC61709, alias="operatingNorm")
    modes_norm: ModesNorm = Field(ModesNorm.CUSTOM, alias="modesNorm")
    environment: Optional[Environment] = None
    analysis_mode: Literal["simulation", "standards"] = Field(
        "simulation", alias="analysisMode")
    #: Defaults to ISO 26262: every document before feature 19 was one.
    safety_standard: SafetyStandard = Field("ISO26262", alias="safetyStandard")
    #: IEC 61508 SIL-check inputs; None until set (and always on ISO 26262).
    iec61508: Optional[Iec61508Inputs] = None
    created_at: str = Field(..., alias="createdAt")
    updated_at: str = Field(..., alias="updatedAt")