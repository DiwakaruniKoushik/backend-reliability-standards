# app/models/reliability_component.py
"""
Pydantic contract for a COMPONENT row inside a Reliability Standards document.

A document is a BOM: many component rows. Each row moves through the document's
three-phase workflow (base -> operating -> modes). Because a row can exist
before its operating inputs make it computable, a component has a STATUS:

  - draft    : base fields captured (name, type, lambda_ref, ...), but the
               request is not yet a complete/valid FailureRateRequest, so there
               is NO breakdown yet. Stored so the parts list survives a reload.
  - computed : the request validated and the engine produced a breakdown. This
               is the engine-on-write guarantee (decision 1a) -- a COMPUTED row
               always carries a valid breakdown; a rejection never yields one.

The draft state is what lets Phase 1 (enumerate all components + base rates) be
persisted before Phase 2 (operating conditions) is filled in, without breaking
the engine-on-write invariant: drafts are explicitly marked and carry a null
breakdown; they never masquerade as validly-computed rows.

WIRE SHAPE (Option A)
    Envelope camelCase (documentId, projectId, status, createdAt, ...). The
    embedded `request` (partial in a draft, complete when computed) and
    `breakdown` are the snake_case engine contract. `request` is typed as a
    loose dict here precisely because a draft's request is PARTIAL and would not
    validate as a full FailureRateRequest; it is validated into one only at
    compute time (in the service). `breakdown` is null until computed.

    value_model is an OPTIONAL envelope field (camelCase 'valueModel' on the
    wire, like name/order): the component value (R/C/L, e.g. '10K') or model
    (IC/diode, e.g. 'OP2177'). Captured by the netlist parser or typed manually;
    purely informational -- it is NOT part of the engine `request` and does not
    affect the computed rate.

    quantity / manufacturer / mpn are likewise OPTIONAL envelope fields, added
    for the BOM importer (app/services/bom_parser.py): quantity is a display and
    aggregation MULTIPLIER (a BOM line with Qty>1 and no explicit designators
    becomes one row carrying quantity=Qty, so lambda x quantity is what the
    metrics/sheet aggregation is expected to use), and manufacturer/mpn are
    passthrough traceability metadata copied from the BOM row. None of the three
    are engine inputs -- they never reach `request`/`breakdown` and never affect
    the computed rate, exactly like value_model.

CLEARING AN OPTIONAL FIELD IS A THIRD INTENT
    A PATCH must be able to say three things about an optional field: set it,
    CLEAR it, and leave it alone. `None` can only carry two of those, so on
    ComponentUpdate the empty string is kept as the explicit CLEAR signal for
    value_model (see its validator) and the repository turns it into a stored
    null. The create models have nothing to clear, so they keep normalising blank
    to None.

ORDER
    Explicit integer `order` (BOM display order). On create, if omitted, the
    service assigns the next order for the document.

BASE-NORM MAPPING
    Under a data-book base norm (IEC 62380), a component carries TWO taxonomy
    triples inside `request`: `base_component` (the 62380 type, which selects
    lambda_ref) and `component` (the confirmed IEC 61709 leaf, which selects the
    stress model and Annex A modes). Both ride along automatically -- they are
    fields of FailureRateRequest and `request` is stored verbatim.

    `mapping_confirmed` is the exception and sits on the envelope instead. It is
    WORKFLOW state rather than engine input, and anything not a field of
    FailureRateRequest is silently dropped when a row is computed, so storing it
    in `request` would lose the confirmation at exactly the wrong moment.
"""

from __future__ import annotations

from enum import Enum
from typing import Any, Literal, Optional, Union

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_serializer,
    model_validator,
)

from app.models.failure_rate import FailureRateBreakdown, FailureRateRequest
from app.models.operating_point import OP_FIELD_KEYS
from app.models.part_data import PART_FIELD_KEYS, PartFieldPatch


class ComponentStatus(str, Enum):
    DRAFT = "draft"        # base captured, not yet computable -> no breakdown
    COMPUTED = "computed"  # request validated + engine ran -> breakdown present


# --- Envelope overlays (feature batch 13-17, contract C2) --------------------
# Each lives on the ENVELOPE, next to partData and operatingPoint, so neither a
# full-replace `request` nor a draft edit can drop it.

SourceScope = Literal["item", "external"]


class ModeOverride(BaseModel):
    """One user change to a component's failure-mode split (F13 D5).

    kind "edit"   : changes a standard mode, named by its standard key.
    kind "remove" : soft-deletes a standard mode; restoring it means deleting
                    this entry.
    kind "custom" : adds a mode with its own "cm_" key. On input the key may
                    be omitted and the server generates one; stored entries
                    always carry it.

    `simulateAs` has three states. ABSENT keeps the default mechanism (the
    mode's own key for a standard mode, not simulated for a custom one), null
    means "not simulated", a string names a mechanism. The serializer below
    keeps absent and null apart on the way back out.
    """
    model_config = ConfigDict(populate_by_name=True)

    kind: Literal["edit", "remove", "custom"]
    mode: Optional[str] = Field(
        None, description="identity key: a standard key for edit/remove, a "
                          "'cm_' key for custom (server-generated when omitted)",
    )
    label: Optional[str] = None
    percent: Optional[float] = None
    description: Optional[str] = None
    simulate_as: Optional[str] = Field(None, alias="simulateAs")
    params: Optional[dict[str, Union[float, list[float]]]] = Field(
        None, description="mechanism params; a list is a sweep",
    )
    note: Optional[str] = None

    @model_validator(mode="after")
    def _standard_kinds_name_their_mode(self) -> "ModeOverride":
        if self.kind in ("edit", "remove") and not self.mode:
            raise ValueError(f"a {self.kind!r} mode override must name the standard mode key")
        return self

    @model_serializer(mode="wrap")
    def _omit_unset_simulate_as(self, handler):
        data = handler(self)
        if "simulate_as" not in self.model_fields_set and isinstance(data, dict):
            data.pop("simulateAs", None)
            data.pop("simulate_as", None)
        return data


class RateOverride(BaseModel):
    """One stored rate override (F16 O1): the value plus who set it and when."""
    model_config = ConfigDict(populate_by_name=True)

    value: float
    note: Optional[str] = None
    set_at: str = Field(..., alias="setAt", description="ISO timestamp")
    set_by: str = Field(..., alias="setBy", description="user id")


class RateOverrides(BaseModel):
    """The envelope's `rateOverrides` (F16 O1). Defaults to {factors: {}}."""
    model_config = ConfigDict(populate_by_name=True)

    lambda_ref: Optional[RateOverride] = Field(None, alias="lambdaRef")
    lambda_op: Optional[RateOverride] = Field(None, alias="lambdaOp")
    factors: dict[str, RateOverride] = Field(
        default_factory=dict, description="keyed by factor, e.g. 'pi_T'",
    )


class RateOverrideValue(BaseModel):
    """One key of a `rateOverrides` PATCH: the server stamps setAt / setBy."""
    model_config = ConfigDict(populate_by_name=True)

    value: float = Field(..., ge=0.0)
    note: Optional[str] = None


class RateOverridesPatch(BaseModel):
    """PATCH /components/{id} `rateOverrides` (contract C3).

    THREE-WAY per key, like the other envelope patches: a value sets it, null
    resets it to the calculated value, an absent key is left alone. Tell null
    from absent with `model_fields_set` (and, for factors, key presence).
    """
    model_config = ConfigDict(populate_by_name=True)

    lambda_ref: Optional[RateOverrideValue] = Field(None, alias="lambdaRef")
    lambda_op: Optional[RateOverrideValue] = Field(None, alias="lambdaOp")
    factors: Optional[dict[str, Optional[RateOverrideValue]]] = None

    @field_validator("factors")
    @classmethod
    def _factors_positive(cls, v):
        # 0 would silently zero lambda (F16 O1), so a factor must be > 0.
        for key, item in (v or {}).items():
            if item is not None and not item.value > 0:
                raise ValueError(f"rateOverrides.factors[{key}] must be > 0")
        return v


# --- Requests ----------------------------------------------------------------

class ComponentDraftCreate(BaseModel):
    """POST body: add a DRAFT component (Phase 1).

    Captures whatever the user has entered so far. `request` is a PARTIAL input
    dict (e.g. only base_norm/operating_norm/modes_norm + component + lambda_ref
    for an IEC61709 row mid-entry) -- deliberately NOT a full FailureRateRequest,
    because operating inputs may still be missing. No breakdown is computed. The
    row can be finalized later (see ComponentUpdate with a complete request).
    """
    model_config = ConfigDict(populate_by_name=True)

    name: str = Field(..., min_length=1, max_length=200)
    value_model: Optional[str] = Field(
        None,
        alias="valueModel",
        max_length=200,
        description="optional value (R/C/L) or model (IC/diode), e.g. '10K' or "
                    "'OP2177'; captured from a netlist or entered manually",
    )
    order: Optional[int] = Field(None, ge=0)
    mapping_confirmed: Optional[bool] = Field(
        None,
        alias="mappingConfirmed",
        description="whether a human has CONFIRMED the base-norm -> IEC 61709 "
                    "mapping for this component (data-book base norms only). "
                    "Workflow state, so it lives on the ENVELOPE, not inside "
                    "`request`: unknown keys in a request dict are dropped the "
                    "moment the row is computed (FailureRateRequest ignores "
                    "extras), and a confirmation must survive that.",
    )
    request: dict[str, Any] = Field(default_factory=dict)

    @field_validator("name")
    @classmethod
    def _name_not_blank(cls, v: str) -> str:
        # min_length=1 rejects "" but not "   "; strip and reject whitespace-only
        # so a Name is genuinely required (422 on blank).
        stripped = v.strip()
        if not stripped:
            raise ValueError("name must not be blank")
        return stripped

    @field_validator("value_model")
    @classmethod
    def _value_model_clean(cls, v: Optional[str]) -> Optional[str]:
        # Optional free-text: strip; treat blank as absent (None) so a cleared
        # field never persists as an empty string. Safe to collapse HERE because a
        # create has nothing to clear -- "" and absent mean the same thing. (On
        # ComponentUpdate they do NOT; see that model's validator.)
        if v is None:
            return None
        stripped = v.strip()
        return stripped or None


class ComponentCreate(BaseModel):
    """POST body: add a fully COMPUTED component in one shot.

    `request` is a full FailureRateRequest (snake_case; the engine contract).
    The service computes its breakdown and persists both, status=computed. If
    `order` is omitted the service assigns the next slot for the document.
    """
    model_config = ConfigDict(populate_by_name=True)

    name: str = Field(..., min_length=1, max_length=200)
    value_model: Optional[str] = Field(
        None,
        alias="valueModel",
        max_length=200,
        description="optional value (R/C/L) or model (IC/diode), e.g. '10K' or "
                    "'OP2177'; captured from a netlist or entered manually",
    )
    order: Optional[int] = Field(None, ge=0)
    mapping_confirmed: Optional[bool] = Field(
        None,
        alias="mappingConfirmed",
        description="whether a human has CONFIRMED the base-norm -> IEC 61709 "
                    "mapping for this component (data-book base norms only). "
                    "Workflow state, so it lives on the ENVELOPE, not inside "
                    "`request`: unknown keys in a request dict are dropped the "
                    "moment the row is computed (FailureRateRequest ignores "
                    "extras), and a confirmation must survive that.",
    )
    request: FailureRateRequest

    @field_validator("name")
    @classmethod
    def _name_not_blank(cls, v: str) -> str:
        stripped = v.strip()
        if not stripped:
            raise ValueError("name must not be blank")
        return stripped

    @field_validator("value_model")
    @classmethod
    def _value_model_clean(cls, v: Optional[str]) -> Optional[str]:
        # As for ComponentDraftCreate: a create has nothing to clear, so blank
        # collapses to None.
        if v is None:
            return None
        stripped = v.strip()
        return stripped or None


class ComponentUpdate(BaseModel):
    """PATCH body: partial update of a component.

    Behaviour by field:
      - `request` (full FailureRateRequest): the service RECOMPUTES the
        breakdown and persists both, flipping status -> computed. This is how a
        draft is finalized (Phase 2 completes its inputs).
      - `draft_request` (partial dict): MERGE the given keys into the stored
        partial input WITHOUT computing (still a draft). Used to edit Phase-1
        rows in place. A key sent as null is DELETED; an absent key is left
        untouched.
      - `name` / `order`: updated without touching breakdown or status.
      - `value_model`: THREE-WAY. A non-empty string sets it, an EMPTY STRING
        clears it, and None (or omitting the key) leaves it alone -- see the
        validator below.
    Exactly one of `request` / `draft_request` should be sent when changing
    inputs; sending both is rejected by the service.
    """
    model_config = ConfigDict(populate_by_name=True)

    name: Optional[str] = Field(None, min_length=1, max_length=200)
    value_model: Optional[str] = Field(
        None,
        alias="valueModel",
        max_length=200,
        description="optional value (R/C/L) or model (IC/diode), e.g. '10K' or "
                    "'OP2177'. Send \"\" to CLEAR the stored value; omit the key "
                    "(or send null) to leave it unchanged.",
    )
    order: Optional[int] = Field(None, ge=0)
    mapping_confirmed: Optional[bool] = Field(
        None,
        alias="mappingConfirmed",
        description="whether a human has CONFIRMED the base-norm -> IEC 61709 "
                    "mapping for this component (data-book base norms only). "
                    "Workflow state, so it lives on the ENVELOPE, not inside "
                    "`request`: unknown keys in a request dict are dropped the "
                    "moment the row is computed (FailureRateRequest ignores "
                    "extras), and a confirmation must survive that.",
    )
    request: Optional[FailureRateRequest] = None
    draft_request: Optional[dict[str, Any]] = None
    part_data: Optional[dict[str, Optional[PartFieldPatch]]] = Field(
        None,
        alias="partData",
        description="field-level patch of the part data a BOM import found "
                    "(feature 8, D4): {field: {value, evidence?}} sets the field as "
                    "the user's own (source 'user'); {field: null} deletes it; an "
                    "absent field is left alone. Orthogonal to request/draft_request.",
    )
    operating_point: Optional[dict[str, Optional[dict]]] = Field(
        None,
        alias="operatingPoint",
        description="field-level patch of the operating-point envelope "
                    "(feature 10, D10): {field: {value}} sets the field as the "
                    "user's own (source 'user'), {field: null} deletes it, and an "
                    "absent field is left alone. Applied via "
                    "app.models.operating_point.apply_op_patch, which raises "
                    "ValueError on an unknown field or an out-of-range value (the "
                    "route maps that to 422). Orthogonal to request/draft_request "
                    "and to part_data.",
    )
    rate_overrides: Optional[RateOverridesPatch] = Field(
        None,
        alias="rateOverrides",
        description="key-level patch of the rate-override envelope (feature "
                    "batch 13-17, F16): {lambdaRef?, lambdaOp?: {value, note?} | "
                    "null, factors?: {key: {value, note?} | null}}. null resets a "
                    "key to the calculated value; an absent key is left alone. "
                    "IC rows only. Orthogonal to request/draft_request.",
    )

    @field_validator("part_data")
    @classmethod
    def _known_part_fields(cls, v):
        if v is None:
            return None
        unknown = sorted(set(v) - set(PART_FIELD_KEYS))
        if unknown:
            raise ValueError(f"unknown partData field(s): {unknown}")
        return v

    @field_validator("operating_point")
    @classmethod
    def _known_op_fields(cls, v):
        # Shape only -- the real validation (range, unknown key) is
        # apply_op_patch's job in the service, so its ValueError (mapped to 422
        # by the route) is the single source of truth for that message. This
        # validator only screens obviously-unknown keys early so a typo cannot
        # be MERGED into the stored dict by anything other than that path.
        if v is None:
            return None
        unknown = sorted(set(v) - set(OP_FIELD_KEYS))
        if unknown:
            raise ValueError(f"unknown operatingPoint field(s): {unknown}")
        return v

    @field_validator("name")
    @classmethod
    def _name_not_blank(cls, v: Optional[str]) -> Optional[str]:
        # None is allowed (name not being changed); a provided name must be
        # non-blank after stripping. A name cannot be CLEARED -- it is required --
        # so there is no third intent to encode here.
        if v is None:
            return None
        stripped = v.strip()
        if not stripped:
            raise ValueError("name must not be blank")
        return stripped

    @field_validator("value_model")
    @classmethod
    def _value_model_clean(cls, v: Optional[str]) -> Optional[str]:
        """Strip only. An empty result is PRESERVED as "" -- it is the clear signal.

        This deliberately does NOT collapse blank to None, which is what the create
        models do. On an update the two are different intents:

            "10K" -> set it
            ""    -> CLEAR it   (the repository writes null)
            None  -> leave whatever is stored alone

        Collapsing "" to None here merged the last two, so "the user emptied the
        field" arrived at the repository indistinguishable from "this field is not
        being changed" -- and the clear was silently dropped, with the old text
        reappearing on the next read. Normalisation is not the place to decide
        semantics; the blank -> null conversion belongs at the write boundary, and
        lives in ReliabilityComponentRepo.update.
        """
        if v is None:
            return None
        return v.strip()


# --- Response ----------------------------------------------------------------

class Component(BaseModel):
    """
    Full component row. Envelope camelCase; `request`/`breakdown` snake_case.

    `status` distinguishes draft from computed. `breakdown` is null for a draft
    and present (the stored engine result, no recompute on read) for a computed
    row. `request` is the stored input dict -- partial for a draft, complete for
    a computed row.
    """
    model_config = ConfigDict(populate_by_name=True)

    id: str
    document_id: str = Field(..., alias="documentId")
    project_id: str = Field(..., alias="projectId")
    name: str
    value_model: Optional[str] = Field(None, alias="valueModel")
    # Defaults FALSE, not None: a row written before this field existed, or one
    # never taken through the mapping step, is genuinely UNCONFIRMED -- and the
    # safe reading of "we don't know" is "not yet reviewed", so the UI surfaces it
    # rather than treating silence as approval.
    mapping_confirmed: bool = Field(False, alias="mappingConfirmed")
    # Display/aggregation-only BOM metadata (see the module docstring). Defaults
    # to 1, not None: a row written before this field existed represents exactly
    # one physical part, same as a manually-added or netlist-imported row.
    quantity: int = Field(1, ge=1)
    manufacturer: Optional[str] = None
    mpn: Optional[str] = None
    order: int
    status: ComponentStatus = ComponentStatus.DRAFT
    request: dict[str, Any] = Field(default_factory=dict)
    breakdown: Optional[FailureRateBreakdown] = None
    # What a BOM import found for this part (feature 8, D4): {field: {value,
    # source, evidence, confidence, note?, conflict?}}. On the envelope, not in
    # `request`, so a compute never drops it. {} for rows with no BOM prefill.
    part_data: dict[str, Any] = Field(default_factory=dict, alias="partData")
    #: Modes the user added (Add failure mode), kept off the breakdown so a
    #: recompute or a draft edit never drops them (feature 9, D7).
    added_modes: list[dict[str, Any]] = Field(default_factory=list, alias="addedModes")
    #: The part's operating point (feature 10, D10): {field: {value, source,
    #: runId?, stat?, evidence}}. Source "golden" (uOp/iOp/pOp) comes from a
    #: finished run's backfill; source "user" from a PATCH -- the ambient,
    #: R_th and θ_br, or a golden value the user corrected. On the envelope,
    #: not in `request`, so a compute never drops it.
    #: {} for rows never backfilled or edited.
    operating_point: dict[str, Any] = Field(default_factory=dict, alias="operatingPoint")
    #: The user's changes to the failure-mode split (feature batch 13-17, F13
    #: D5): edit / remove a standard mode, or add a custom one. Replaces
    #: `addedModes` for new writes; legacy `addedModes` stays readable.
    mode_overrides: list[ModeOverride] = Field(default_factory=list, alias="modeOverrides")
    #: User-fixed lambda_ref / lambda_op / factors (F16 O1). IC rows only.
    rate_overrides: RateOverrides = Field(default_factory=RateOverrides, alias="rateOverrides")
    #: For a source row (request.source_kind set): is the supply part of the
    #: item or external to it (F15 D15-1)? null on a source row means
    #: "external". Ignored on non-source rows.
    source_scope: Optional[SourceScope] = Field(None, alias="sourceScope")
    created_at: str = Field(..., alias="createdAt")
    updated_at: str = Field(..., alias="updatedAt")