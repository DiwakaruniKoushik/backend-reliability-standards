# app/models/failure_rate.py
"""
Pydantic API contract for the failure-rate calculation endpoint.

SCOPE OF THIS FILE
    Request/response SHAPE and boundary validation only. This file:
      - validates the three norm selectors are set to values this build allows
      - enforces the tagged one-of-two for theta_op and theta_ref (reject
        both/neither via discriminated unions)
      - carries the typed triple as opaque strings
    This file DOES NOT:
      - resolve the triple against the taxonomy (service's job; a miss is a
        TaxonomyMiss raised there, not a 422 here)
      - do any physics
      - get imported by the engine. The engine consumes plain dataclasses
        (engine/types.py). The service translates between the two.

NORM AXES (three independent selectors)
    base      : how lambda_ref is obtained. "Custom" (user-supplied) or
                "IEC62380" (tabulated; see BaseComponentType).
    operating : how lambda = lambda_ref*prod(pi) is computed. Phase 1: only "IEC61709".
    modes     : failure-mode split. "Custom" (no split) or "IEC61709"
                (Annex A tables, Tables A.1-A.7).
    Values that are real future norms but unwired -> UnsupportedNorm (raised in
    the service). Values outside the known set -> 422 here (enum rejection).

TAGGED ONE-OF-TWO
    theta_op: {"method": "direct", theta_op}  XOR
              {"method": "computed", theta_amb, p_op, r_th_amb}
    theta_ref: {"method": "table"}            XOR
               {"method": "custom", ref_ambient(=40 default), p_ref, r_th_amb}
    Pydantic discriminated unions make an invalid combination a validation
    error at the boundary; the engine never sees an ambiguous request.

EVERY FIELD THE STORED ROW NEEDS MUST BE DECLARED HERE
    The component service persists request.model_dump(mode="json"). This model
    sets no model_config, so `extra` is Pydantic's default "ignore" -- an
    UNDECLARED key is discarded at validation, so model_dump() cannot emit it and
    the stored request loses it the moment the row is computed. Anything the UI
    keeps in the request across the draft -> computed transition therefore has to
    be a real field (see `source_kind`), or it must live on the component
    ENVELOPE instead (see `mapping_confirmed` in models/reliability_component.py).
"""

from __future__ import annotations

from enum import Enum
from typing import Annotated, Any, Literal, Optional, Union

from pydantic import BaseModel, Field, field_validator, model_serializer, model_validator

from app.models.mode_contract import ModeSource, mode_source
from app.standards import catalogue


# --- Norm selectors ----------------------------------------------------------
# Enums list the full FUTURE option set so the API contract is stable as norms
# are wired. The service rejects the not-yet-implemented ones with
# UnsupportedNorm; only the values marked (Phase 1) actually compute.

def _norm_value(norm) -> str:
    """Norm selectors arrive as str-Enums; accept plain strings too."""
    return norm.value if isinstance(norm, Enum) else str(norm)


class BaseNorm(str, Enum):
    CUSTOM = "Custom"          # active: user supplies lambda_ref directly
    IEC62380 = "IEC62380"      # active: IEC TR 62380 tabulated base rates
    SN29500 = "SN29500"
    MILHDBK = "MILHDBK"


class OperatingNorm(str, Enum):
    IEC61709 = "IEC61709"      # Phase 1
    SN29500 = "SN29500"
    MILHDBK = "MILHDBK"
    IEC62380 = "IEC62380"
    CUSTOM = "Custom"


class ModesNorm(str, Enum):
    CUSTOM = "Custom"          # active: no failure-mode split performed
    IEC61709 = "IEC61709"      # active: Annex A failure-mode tables
    SN29500 = "SN29500"
    MILHDBK = "MILHDBK"
    IEC62380 = "IEC62380"


# --- Typed triple ------------------------------------------------------------

class ComponentType(BaseModel):
    """
    The typed triple identifying the taxonomy row. Opaque strings here; the
    service resolves them and raises TaxonomyMiss on no match. Not validated
    against the taxonomy at this layer.
    """
    component_class: str = Field(..., description="e.g. 'memory', 'logic', 'analog'")
    technology: str = Field(..., description="e.g. 'cmos', 'bipolar', 'bicmos'")
    subtype: str = Field(..., description="canonical subtype key, e.g. 'flash'")


class BaseComponentType(BaseModel):
    """
    The typed triple identifying a row in a BASE norm's own taxonomy -- currently
    IEC TR 62380 (see engine/stages/base/iec62380.py).

    WHY THIS IS SEPARATE FROM `ComponentType`
        A base norm has its OWN component vocabulary, and it does not match
        61709's. IEC 62380 section 10 calls a part
        ("capacitor", "aluminium", "polymer"); 61709 calls the same part
        ("capacitor", "aluminium_electrolytic", "polymer"). Worse, the two
        taxonomies are not even the same shape: 62380's single
        ("capacitor", "film_paper", "rfi_suppression") row covers THREE distinct
        61709 film leaves, which share a base rate but have different pi_U
        constants.

        So a request under a data-book base norm carries BOTH triples:
          base_component -> selects lambda_ref   (this type)
          component      -> selects the stress model, pi factors and Annex A
                            modes (ComponentType)
        The second is derived from the first by a mapping the USER CONFIRMS, and
        both are stored. Keeping the 62380 triple is what lets a breakdown say
        WHICH section produced its base rate; keeping the confirmed 61709 triple
        is what stops a stored component silently re-deriving (and possibly
        changing) if a default mapping is ever revised.

    Opaque strings here, exactly like ComponentType: the base norm resolves them
    and raises if the triple is unknown. Not validated against any table at this
    layer.
    """
    component_class: str = Field(..., description="e.g. 'capacitor', 'thermistor'")
    technology: str = Field(..., description="e.g. 'aluminium', 'ceramic', 'ntc'")
    subtype: str = Field(..., description="e.g. 'polymer', 'class1_defined_tc'")


# --- theta_op: tagged one-of-two --------------------------------------------

class ThetaOpDirect(BaseModel):
    method: Literal["direct"]
    theta_op: float = Field(..., description="operating junction temperature (deg C)")


class ThetaOpComputed(BaseModel):
    method: Literal["computed"]
    theta_amb: float = Field(..., description="operating ambient temperature (deg C)")
    p_op: float = Field(..., ge=0.0, description="operating power dissipation (W)")
    r_th_amb: float = Field(..., ge=0.0, description="thermal resistance to environment (K/W)")


class ThetaOpDeltaT(BaseModel):
    """theta_op = theta_amb + delta_T (Eq 24). delta_T is the user-supplied
    operating temperature RISE (deg C) -- used by capacitors, where the standard
    gives the rise directly rather than as P*R_th."""
    method: Literal["delta_t"]
    theta_amb: float = Field(..., description="operating ambient temperature (deg C)")
    delta_t: float = Field(..., description="operating temperature rise above ambient (deg C)")


class ThetaOpResistorComputed(BaseModel):
    """theta_op = theta_amb + delta_T, delta_T = (theta_max - 40)*(P_op/P_rat)
    (Eq 27). Resistor-specific: theta_max is the max/rated resistor ELEMENT
    temperature (the element temp at rated power P_rat in a 40 C ambient -- the
    standard's reference basis, hence the literal 40). Not to be confused with
    theta_op, which is the RESULT."""
    method: Literal["resistor_computed"]
    theta_amb: float = Field(..., description="operating ambient temperature (deg C)")
    theta_max: float = Field(..., description="max/rated resistor element temperature (deg C)")
    p_op: float = Field(..., ge=0.0, description="operating power dissipation (W)")
    p_rat: float = Field(..., gt=0.0, description="rated power dissipation (W)")


class ThetaOpDerating(BaseModel):
    """theta_op = theta_amb + (theta_max - theta_br) * (P_op / P_rat)
    (SN 29500-4 section 4.2, feature 10 D13). theta_br is the break point of the
    datasheet's power-derating curve; IEC 61709 eq. 27 is the special case
    theta_br = 40 (resistor_computed)."""
    method: Literal["derating"]
    theta_amb: float = Field(..., description="operating ambient temperature (deg C)")
    theta_max: float = Field(..., description="maximum permissible element temperature (deg C)")
    theta_br: float = Field(..., description="break point of the power-derating curve (deg C)")
    p_op: float = Field(..., ge=0.0, description="operating power dissipation (W)")
    p_rat: float = Field(..., gt=0.0, description="rated power dissipation (W)")

    @model_validator(mode="after")
    def _knee_below_max(self):
        if self.theta_br >= self.theta_max:
            raise ValueError("theta_br must be below theta_max")
        return self


ThetaOpInput = Annotated[
    Union[ThetaOpDirect, ThetaOpComputed, ThetaOpDeltaT, ThetaOpResistorComputed, ThetaOpDerating],
    Field(discriminator="method"),
]


# --- theta_ref: tagged one-of-two -------------------------------------------

class ThetaRefTable(BaseModel):
    """Use the Table 5-9 theta_ref for the type as-is (default path)."""
    method: Literal["table"]


class ThetaRefCustom(BaseModel):
    """
    User-supplied reference conditions. Departs from the tabulated 40 C basis;
    flagged in the breakdown. theta_ref = ref_ambient + p_ref * r_th_amb.
    """
    method: Literal["custom"]
    ref_ambient: float = Field(40.0, description="reference ambient temp (deg C), default 40")
    p_ref: float = Field(..., ge=0.0, description="reference power dissipation (W)")
    r_th_amb: float = Field(..., ge=0.0, description="thermal resistance to environment (K/W)")


class ThetaRefInductor(BaseModel):
    """Inductor-specific reference temperature (Eq 31): theta_ref = 40 +
    0.5*P_rat*R_th_amb. The 0.5 (reference power ratio, Table 44) and the 40 C
    ambient basis are FIXED by the standard for inductors, so the user supplies
    only P_rat and R_th -- the 0.5 cannot be entered wrong because it is
    intrinsic to this method. Separate from the general 'custom' theta_ref
    (which the other families use unchanged)."""
    method: Literal["inductor_ref"]
    p_rat: float = Field(..., gt=0.0, description="rated power dissipation (W)")
    r_th_amb: float = Field(..., ge=0.0, description="thermal resistance to environment (K/W)")


ThetaRefInput = Annotated[
    Union[ThetaRefTable, ThetaRefCustom, ThetaRefInductor],
    Field(discriminator="method"),
]


# --- Voltage input -----------------------------------------------------------
# pi_U needs either U_op (CMOS/absolute rows) or U_op/U_rat (analog/ratio
# rows). Which one is REQUIRED depends on the resolved taxonomy row, so the
# service validates presence after resolution -- both optional here.

class VoltageInput(BaseModel):
    u_op: Optional[float] = Field(
        None, ge=0.0,
        description="operating voltage (V) -- required for CMOS/absolute rows",
    )
    u_op_over_u_rat: Optional[float] = Field(
        None, ge=0.0,
        description="U_op/U_rat ratio -- required for analog/ratio rows. Under "
                    "SN 29500 this is U/U_max (operating over maximum permissible voltage).",
    )
    u_rat: Optional[float] = Field(
        None, gt=0.0,
        description="rated voltage (V) -- for families where the ratio is "
                    "computed from separate operating and rated voltages "
                    "(e.g. signal/pilot lamps). If given without "
                    "u_op_over_u_rat, the service derives U_op/U_rat = u_op/u_rat.",
    )

class CurrentInput(BaseModel):
    """LED / IRED current stress input (opto pi_I, Eq 4). Parallel to
    VoltageInput. Only the ratio form exists for current -- I_op/I_rat -- since
    Table 32 gives pi_I purely as a ratio. Optional on the request: only
    LED/IRED rows require it; every other component ignores it."""
    i_op_over_i_rat: Optional[float] = Field(
        None, description="ratio I_op / I_rat (dimensionless), for LED/IRED pi_I"
    )


class RelayInput(BaseModel):
    """Relay electrical-stress / switching / construction inputs (IEC 61709
    clause 16; lambda = lambda_ref * pi_ES * pi_S * pi_T). Optional on the
    request: only relay rows require it; every other component ignores it. The
    plugin computes the stress region from u_rat/i_rat (Figure 2), looks up
    pi_ES by class/region/load, computes pi_S from s/s_ref, and pi_T on
    theta_amb by supporting_construction. Fail-loud on undefined combinations.

    Field applicability by relay class:
      - current_type (dc/ac): general-purpose relays
      - au_coating:           general-purpose relays, stress region 1 only
      - tungsten_pre_contact: automotive relays only
    Values not needed for a given class/region are ignored.
    """
    u_rat: float = Field(..., ge=0.0, description="rated switching voltage (V), for the Figure-2 stress region")
    i_rat: float = Field(..., ge=0.0, description="rated current (A), for the Figure-2 stress region")
    load_type: Literal["resistive", "capacitive", "inductive"] = Field(
        ..., description="contact load type"
    )
    current_type: Optional[Literal["dc", "ac"]] = Field(
        None, description="DC or AC (general-purpose relays)"
    )
    au_coating: Optional[bool] = Field(
        None, description="gold-coated contacts (general-purpose relays, stress region 1)"
    )
    tungsten_pre_contact: Optional[bool] = Field(
        None, description="tungsten pre-contact (automotive relays)"
    )
    s: float = Field(..., description="switching rate, operating cycles per hour")
    s_ref: float = Field(..., gt=0.0, description="reference switching rate, cycles per hour")
    supporting_construction: Literal["plastic", "metal_glass_ceramic"] = Field(
        ..., description="relay body construction (selects pi_T constants, Table 55)"
    )


class SwitchInput(BaseModel):
    """Switch / push-button electrical-stress inputs (IEC 61709 clause 17;
    lambda = lambda_ref * pi_ES, Eq 35 -- pi_ES only, no pi_S/pi_T). Optional on
    the request: only switch rows require it, and the dip_fix_coding_foil
    category needs NONE (pi_ES = 1). The plugin computes the stress region from
    u_rat/i_rat (Figure 3 == Figure 2) and looks up pi_ES by category/region/
    load, plus DC/AC and Au-coating for the higher-load category.

    Field applicability by switch category:
      - current_type (dc/ac): higher_load switches
      - au_coating:           higher_load switches, stress region 1 only
      - dip_fix_coding_foil:  needs no inputs (pi_ES = 1)
    Values not needed for a given category/region are ignored.
    """
    u_rat: float = Field(..., ge=0.0, description="rated switching voltage (V), for the Figure-3 stress region")
    i_rat: float = Field(..., ge=0.0, description="rated current (A), for the Figure-3 stress region")
    load_type: Literal["resistive", "capacitive", "inductive"] = Field(
        ..., description="contact load type"
    )
    current_type: Optional[Literal["dc", "ac"]] = Field(
        None, description="DC or AC (higher-load switches)"
    )
    au_coating: Optional[bool] = Field(
        None, description="gold-coated contacts (higher-load switches, stress region 1)"
    )


# --- Custom operating input --------------------------------------------------
# When operating_norm == "Custom", the user bypasses engine derating and hands
# over the operating failure rate directly. `factors` is an OPTIONAL free-form
# map recorded for the audit trail (e.g. the pi values the user asserts); it is
# NOT used to compute lambda_op -- lambda_op is taken as given. This keeps
# "custom" truly custom (the user owns the number) while preserving a record.

class CustomOperatingInput(BaseModel):
    lambda_op: float = Field(..., ge=0.0, description="operating failure rate (FIT), user-supplied")
    factors: dict[str, float] = Field(
        default_factory=dict,
        description="optional asserted stress factors, recorded for audit only",
    )
    note: Optional[str] = Field(None, description="optional free-text justification")


class ManualSourceInput(BaseModel):
    """Per-component MANUAL path for independent sources (V / I).

    A source is never a catalogued IEC 61709 part, so it has no taxonomy row and
    no stress model. Instead the user supplies a base rate directly (the
    top-level `lambda_ref`) plus a single acceleration factor `k`, and:

        lambda_op = lambda_ref * k

    Valid under ANY operating_norm (a per-component override, not a document
    mode) and mutually exclusive with `custom_operating`. The request also
    carries a `source_kind` marker ("voltage" / "current") so the UI and the
    stored row stay recognizable as a manual source -- see the top-level
    `source_kind` field on FailureRateRequest.
    """
    k: float = Field(
        ..., ge=0.0,
        description="acceleration factor; lambda_op = lambda_ref * k",
    )


# --- Failure-mode inputs (MODES axis, IEC 61709 Annex A) ---------------------
# Discriminators that some Annex A rows split on but that have NO effect on
# lambda_op, so they deliberately do NOT live in the taxonomy (which carries only
# what the stress model needs):
#   A.3 / A.5 -> package: window vs fibre
#   A.6       -> ceramic dielectric class; aluminium-electrolytic 350 V boundary
#   A.2       -> diode semiconductor material: si vs gaas (microwave diodes,
#                whose taxonomy leaves do not record material; Gunn is pinned to
#                GaAs and needs no input)
# All optional HERE. The modes stage raises MissingRequiredInput only if the
# RESOLVED component actually needs one -- the same post-resolution requirement
# pattern as pi_U's voltage inputs (which input is required depends on the row,
# so it cannot be expressed in the request schema).
#
# Environment is re-declared here rather than imported from engine/types.py: the
# models layer and the engine layer stay decoupled by design (the engine consumes
# plain dataclasses; the service translates between the two).

Environment = Literal["E1", "E2", "E3"]


class FailureModeInput(BaseModel):
    package_type: Optional[Literal["window", "fibre"]] = Field(
        None,
        description="LED / photodiode package (Annex A.3, A.5). The two columns "
                    "differ substantially (e.g. 70/10/20 vs 40/10/50), so this "
                    "is never defaulted.",
    )
    ceramic_class: Optional[Literal["class1", "class2_3"]] = Field(
        None,
        description="ceramic capacitor dielectric class (Annex A.6): 'class1' = "
                    "NPO-COG (Class I, defined temperature coefficient); "
                    "'class2_3' = X7R-X5R or 5ZU-Y5V-Y4T (both carry identical "
                    "percentages, hence a single value).",
    )
    nominal_voltage_v: Optional[float] = Field(
        None, gt=0.0,
        description="nominal voltage (V) for NON-SOLID aluminium electrolytic "
                    "capacitors; Annex A.6 splits at 350 V.",
    )
    material: Optional[Literal["si", "gaas"]] = Field(
        None,
        description="semiconductor material for microwave diodes (Annex A.2): "
                    "'si' (silicon, 80/20 short/open) or 'gaas' (95/5). The "
                    "taxonomy does not record material for these leaves, so it "
                    "is a mode-only input, never defaulted -- the two columns "
                    "differ substantially. Not needed for Gunn diodes, which are "
                    "inherently GaAs and pinned server-side.",
    )


class DutyCycleInput(BaseModel):
    """Intermittent operation (SN 29500-4 eq. 4.6). W = duration of component
    stress / operating time of the equipment. W = 1 (continuous) is a no-op, so
    omitting this block changes nothing (spec D17)."""
    w: float = Field(..., ge=0.0, le=1.0, description="stress duration / equipment operating time")
    theta_0: Optional[float] = Field(
        None,
        description="wait-state component temperature (deg C); required when the "
                    "component's model has pi_T and W < 1",
    )


class RateOverridesInput(BaseModel):
    """User-fixed rate values handed to the engine (feature batch 13-17, C7).

    The engine-facing form of the component envelope's `rateOverrides`: plain
    numbers, snake_case because it lives inside `request`. The envelope (with
    setAt/setBy) stays the stored source of truth; the component service
    injects this block at compute time and strips it before storing `request`.

    Validation mirrors the envelope's rules: a rate may be 0 but not negative,
    and a factor must be > 0, because a 0 factor would silently zero lambda.
    """
    lambda_ref: Optional[float] = Field(None, ge=0.0, description="fixed lambda_ref (FIT)")
    lambda_op: Optional[float] = Field(
        None, ge=0.0,
        description="fixed final lambda_op (FIT); wins over the formula and every "
                    "other override",
    )
    factors: dict[str, float] = Field(
        default_factory=dict, description="fixed stress factors, e.g. {'pi_T': 3.2}",
    )
    notes: dict[str, str] = Field(
        default_factory=dict,
        description="optional justification per key ('lambda_ref', 'lambda_op' or "
                    "a factor key)",
    )

    @field_validator("factors")
    @classmethod
    def _factors_positive(cls, v: dict[str, float]) -> dict[str, float]:
        for key, value in v.items():
            if not value > 0:
                raise ValueError(
                    f"factor override {key!r} must be > 0 (0 would silently zero lambda)")
        return v


# --- Request -----------------------------------------------------------------

class FailureRateRequest(BaseModel):
    # three independent norm axes
    base_norm: BaseNorm
    operating_norm: OperatingNorm
    modes_norm: ModesNorm = ModesNorm.CUSTOM

    # what we're calculating for.
    # OPTIONAL because operating_norm == "Custom" needs no taxonomy row: the
    # user supplies lambda_op directly (see custom_operating below). Required
    # for IEC61709; enforced by the validator, not by the type.
    component: Optional[ComponentType] = None

    # BASE stage. Which of the next two fields is authoritative depends on
    # base_norm:
    #   Custom    -> `lambda_ref` is the input; the user IS the base source.
    #   IEC62380  -> `base_component` is the input; the service LOOKS UP
    #                (except for integrated circuits, whose rate is not tabulated:
    #                 see lambda_die / lambda_package below)
    #                lambda_ref from the 62380 table and IGNORES any value sent
    #                here. The response always reports the lambda_ref actually
    #                used, so a client that sends a stale one is not silently
    #                believed.
    # For operating == "Custom" lambda_ref is not used to compute (lambda_op is
    # given directly); it may still be recorded. Kept required-with-default 0 so
    # existing IEC61709 + Custom-base callers are unaffected.
    lambda_ref: float = Field(0.0, ge=0.0, description="reference failure rate (FIT)")

    # The base norm's OWN triple (see BaseComponentType). Required when base_norm
    # is a data-book norm; absent for Custom. Independent of `component`, which
    # remains the 61709 triple the operating stage and modes axis consume.
    base_component: Optional[BaseComponentType] = None

    # The OPERATING norm's own triple, when that norm has its own vocabulary that
    # is not the pivot (IEC 61709). SN 29500 operating reads its stress model from
    # it. Auto-filled from base_component when base and operating share a
    # vocabulary (SN base + SN operating), so older clients need not send it.
    # `component` stays the pivot (IEC 61709) triple for 61709 operating and for
    # the Annex A modes axis (spec D22).
    operating_component: Optional[ComponentType] = None

    # SN 29500-4 inputs (spec 5B-5D). Optional here; the standard's norm raises
    # MissingRequiredInput where the resolved type needs one.
    element_count: Optional[int] = Field(
        None, ge=1, description="resistor networks: number of resistor elements (SN 29500-4 Table 2)")
    quality_grade: Optional[Literal["LL", "GP"]] = Field(
        None, description="capacitor quality grade (SN 29500-4 Table 9): LL = long life / "
                          "encapsulated, GP = general purpose / non-encapsulated. Never defaulted.")
    drift_sensitive: Optional[bool] = Field(
        None, description="SN 29500-2/-3 drift-sensitivity (pi_D, eq. 4.3): whether the "
                          "circuit is sensitive to parameter drift. Required whenever the "
                          "resolved type's model applies pi_D; never defaulted.")
    duty_cycle: Optional[DutyCycleInput] = None

    # INTEGRATED CIRCUITS under a data-book base norm. IEC 62380 does not tabulate
    # a base rate for an IC: its die term needs a transistor count and a year of
    # manufacture, and it adds a separate package term driven by thermal cycling.
    # So for those types the user supplies the two terms and lambda_ref is their
    # SUM. Every other 62380 type reads its rate from the table and ignores these.
    #
    # NOT VALIDATED HERE, deliberately. Whether they are required depends on the
    # RESOLVED 62380 row (its base_rate_source), which this layer cannot see -- so
    # the base norm raises MissingRequiredInput at the point the requirement becomes
    # known. Exactly the pattern pi_U's voltage inputs already use: which input a
    # component needs is a property of the resolved row, not of the request.
    lambda_die: Optional[float] = Field(
        None, ge=0.0,
        description="IC only: die failure rate (FIT). Summed with lambda_package to "
                    "give lambda_ref. Required for IEC 62380 integrated-circuit "
                    "types; ignored for every tabulated type.",
    )
    lambda_package: Optional[float] = Field(
        None, ge=0.0,
        description="IC only: package failure rate (FIT). Summed with lambda_die to "
                    "give lambda_ref. Required for IEC 62380 integrated-circuit "
                    "types; ignored for every tabulated type.",
    )

    # operating conditions -- OPTIONAL for the same reason as `component`.
    theta_op: Optional[ThetaOpInput] = None
    theta_ref: ThetaRefInput = ThetaRefTable(method="table")
    voltage: VoltageInput = Field(default_factory=VoltageInput)
    current: CurrentInput = Field(default_factory=CurrentInput)
    relay: Optional[RelayInput] = Field(
        None, description="relay electrical-stress / switching / construction inputs (relay family only)"
    )
    switch: Optional[SwitchInput] = Field(
        None, description="switch / push-button electrical-stress inputs (switch family only)"
    )

    rated_junction_temp: Optional[float] = Field(
        None, description="rated junction / component temperature (deg C); enables the pi_T validity flag",
    )

    # Present iff operating_norm == "Custom". User-supplied lambda_op (+ audit).
    custom_operating: Optional[CustomOperatingInput] = None

    # Per-component manual source path (V/I): lambda_op = lambda_ref * k. Valid
    # under ANY operating_norm; mutually exclusive with custom_operating.
    manual_source: Optional[ManualSourceInput] = None

    # The source MARKER, declared so it SURVIVES a compute.
    #
    # Not engine input -- `manual_source` above is what selects the manual path --
    # but the UI needs it before Phase 2 exists (Phase 1 marks the row; k is
    # entered later), and it must still be there afterwards or a computed source
    # stops looking like one: Phase 1 renders it as an ordinary component with no
    # type, and Phase 2 offers it the full derating form instead of k.
    #
    # It MUST be DECLARED, not merely present in the request dict the client sends.
    # This model sets no model_config, so `extra` is Pydantic's default "ignore":
    # an undeclared key is discarded at VALIDATION, so model_dump() cannot emit it
    # and the service persists a request without it. ManualSourceInput's docstring
    # has always described this marker as part of the request -- this field is what
    # makes that true. Neither validator below inspects it.
    source_kind: Optional[Literal["voltage", "current"]] = Field(
        None,
        description="marks the row as an independent V/I source, so the UI keeps "
                    "the manual lambda_ref * k path after the row is computed. Not "
                    "used by the engine.",
    )

    # MODES axis (Annex A). `environment` (Table 1) is a property of the MISSION,
    # not of the part, so it is chosen once per DOCUMENT and stamped onto the
    # request by the service -- never picked per component. Optional here because
    # modes_norm "Custom" performs no split at all; the service fails loud if a
    # modes norm runs without it (E1 is 50/50 while E2/E3 is 5/5/90 for every
    # digital IC -- far too large a difference to assume a default).
    environment: Optional[Environment] = None
    failure_mode: Optional[FailureModeInput] = None

    # User-fixed lambda_ref / lambda_op / factors (feature batch 13-17, C7).
    # Not stored in a component's `request`: the component service injects it
    # from the envelope's `rateOverrides` at compute time and strips it before
    # storing. The stateless POST /failure-rate takes it directly.
    rate_overrides: Optional[RateOverridesInput] = None

    @model_validator(mode="after")
    def _check_base_shape(self) -> "FailureRateRequest":
        """Enforce the input shape required by the chosen BASE norm.

        A separate validator from the operating one because the axes are
        independent: any base norm may pair with any operating norm, so their
        requirements must not be entangled in one branch.

        - Custom   : `lambda_ref` carries the value; `base_component` is not
                     needed (and is ignored if sent, rather than rejected -- it
                     costs nothing and avoids brittleness).
        - IEC62380 : needs `base_component`, the 62380 triple that selects the
                     tabulated rate. lambda_ref is derived, so sending one is
                     harmless and ignored.
        Other base norms are valid enum values but unwired; the service raises
        UnsupportedNorm, so no shape check here.

        MANUAL SOURCES ARE EXEMPT. An independent V/I source has no entry in any
        data book -- IEC 62380 section 10 has no source row -- so it keeps the
        hand-entered lambda_ref x k path even inside a 62380 document, and must
        not be required to name a 62380 type it cannot have.

        Which norms need which inputs is read from app.standards.catalogue, never
        from norm names.
        """
        base = _norm_value(self.base_norm)

        if self.manual_source is not None:
            return self

        info = catalogue.get(base)
        if (
            info is not None
            and "base" in info.axes
            and info.vocabulary is not None
            and self.base_component is None
        ):
            raise ValueError(
                f"base_norm {base!r} requires a 'base_component' (the {info.label} "
                f"triple that selects the tabulated base failure rate). Base rates "
                f"are never inferred."
            )
        return self

    @model_validator(mode="after")
    def _check_operating_shape(self) -> "FailureRateRequest":
        """Enforce the input shape required by the chosen operating norm.

        - IEC61709 : needs a taxonomy `component` and `theta_op`; must NOT carry
                     a custom_operating block.
        - Custom   : needs `custom_operating` (direct lambda_op); `component` and
                     `theta_op` are ignored if present.
        Other operating norms are valid enum values but unwired -- the service
        raises UnsupportedNorm, so no shape check here.

        NOTE that Custom PERMITTING `component` is relied upon: under
        base = IEC62380 with operating = Custom the mapping step stores a
        confirmed 61709 triple, and the acceleration step carries it back so that
        recomputing does not erase it. Tightening this branch to reject
        `component` would break that, and would gain nothing -- the operating
        stage simply does not read it.

        Which norms need which inputs is read from app.standards.catalogue, never
        from norm names.
        """
        op = _norm_value(self.operating_norm)
        base = _norm_value(self.base_norm)

        # Per-component manual source path takes precedence over the norm-based
        # shape: lambda_op = lambda_ref * k, no taxonomy/engine, any norm.
        if self.manual_source is not None:
            if self.custom_operating is not None:
                raise ValueError(
                    "'manual_source' and 'custom_operating' are mutually exclusive"
                )
            return self

        if op == "Custom":
            if self.custom_operating is None:
                raise ValueError("operating_norm 'Custom' requires 'custom_operating' (a direct lambda_op)")
            return self

        info = catalogue.get(op)
        if info is None or "operating" not in info.axes:
            return self  # a valid enum value this build does not wire: 501 in the service

        if info.vocabulary == catalogue.PIVOT_VOCABULARY:
            if self.component is None:
                raise ValueError(f"operating_norm {op!r} requires a 'component'")
        else:
            base_info = catalogue.get(base)
            if (
                base_info is not None
                and base_info.vocabulary == info.vocabulary
                and self.base_component is not None
            ):
                # base and operating share a vocabulary: base_component is the
                # single source of truth, so it always wins over -- and
                # overwrites -- any operating_component sent along with it.
                # Otherwise a base-type change after a compute leaves a stale
                # operating_component that silently mixes one type's lambda_ref
                # with another type's stress factors (no flag; see C1).
                self.operating_component = ComponentType(**self.base_component.model_dump())
            elif self.operating_component is None:
                raise ValueError(
                    f"operating_norm {op!r} requires an 'operating_component' (the "
                    f"{info.label} triple that selects its stress model)."
                )
        if info.theta_op_always_required and self.theta_op is None and not self._theta_op_released():
            raise ValueError(f"operating_norm {op!r} requires 'theta_op'")
        if self.custom_operating is not None:
            raise ValueError(f"operating_norm {op!r} must not include 'custom_operating'")
        return self

    def _theta_op_released(self) -> bool:
        """A fixed lambda_op or pi_T may make theta_op unnecessary (F16 O3,
        D16-2), but only the engine knows the row's family and whether the
        override applies to it, so this layer stops requiring theta_op and the
        operating stage raises MissingRequiredInput (422) when it still needs
        one."""
        ro = self.rate_overrides
        return ro is not None and (ro.lambda_op is not None or "pi_T" in ro.factors)

    @model_validator(mode="after")
    def _check_combination(self) -> "FailureRateRequest":
        """Fused standards must fill all their fused axes (spec D23)."""
        catalogue.validate_combination(
            _norm_value(self.base_norm), _norm_value(self.operating_norm),
            _norm_value(self.modes_norm),
        )
        return self


# --- Response: full breakdown ------------------------------------------------

class FailureModeOut(BaseModel):
    """One tabulated failure mode and its share of lambda_op (Annex A).

    A mode the standard leaves as "-" for the applicable environment is simply
    ABSENT from the list rather than present with 0 %, so the response never
    asserts a number the table declines to give. (The one exception is Annex A.7's
    high-dissipation film resistor, where the standard prints an explicit 0 -- a
    positive assertion that short circuit does not occur.) The percentages of the
    modes actually returned always sum to 100.
    """
    mode: str = Field(..., description="stable machine key, e.g. 'open_circuit'")
    label: str = Field(..., description="the mode as the standard words it")
    percent: float = Field(..., description="share of the total failure rate (%)")
    lambda_mode: float = Field(..., description="percent/100 * lambda_op, in FIT")

    # -- effective-mode fields (feature batch 13-17, contract C1) -------------
    # All defaulted so a breakdown stored before the batch still validates.
    # The engine emits none of them; the user's mode overrides set them.
    source: ModeSource = Field(
        "standard",
        description="'standard' (the standard's own row), 'edited' (a standard "
                    "row the user changed) or 'custom' (a mode the user added)",
    )
    standard_percent: Optional[float] = Field(
        None, description="the standard's own percent for this mode; null for custom",
    )
    # Stored value only, never a computed fallback: an ABSENT key means "the
    # default mechanism" (the mode's own key for standard/edited modes) and an
    # explicit null means "not simulated". `_omit_unset_simulate_as` below keeps
    # the two apart across a validate -> dump round trip. Readers that need the
    # mechanism use mode_contract.mode_simulate_as on the dict.
    simulate_as: Optional[str] = Field(
        None,
        description="mechanism key used to inject this mode; null = not "
                    "simulated; absent = the default (the mode's own key for "
                    "standard/edited modes, not simulated for custom ones)",
    )
    params: dict[str, Union[float, list[float]]] = Field(
        default_factory=dict,
        description="mechanism params; a list is a sweep. {} = mechanism defaults",
    )
    note: Optional[str] = Field(None, description="the user's justification for an edit")
    description: Optional[str] = None

    @model_validator(mode="before")
    @classmethod
    def _legacy_custom_source(cls, data):
        """A mode stored before this batch has no `source`; one the old Add
        failure mode endpoint wrote carries `custom: true` instead. Read it as
        `mode_source` does, so a re-dump never relabels it as standard."""
        if isinstance(data, dict) and not data.get("source") and data.get("custom"):
            data = {**data, "source": mode_source(data)}
        return data

    @model_serializer(mode="wrap")
    def _omit_unset_simulate_as(self, handler):
        """Dump `simulate_as` only when it was actually given.

        Without this, every breakdown that passes through the model (the
        engine's output, a stored row read back) would be dumped with
        `simulate_as: null`, turning "use the default mechanism" into "not
        simulated" the next time it is stored.
        """
        data = handler(self)
        if "simulate_as" not in self.model_fields_set and isinstance(data, dict):
            data.pop("simulate_as", None)
        return data


class FailureRateBreakdown(BaseModel):
    """
    Full audit trail, FAMILY-BLIND. Mirrors the domain Breakdown
    (engine/types.py) field-for-field; the service copies it across.

    The per-family physics is NOT spelled out as fixed fields here -- doing so
    (pi_u, pi_t, constant_set, A, ...) would bake IC specifics into the API and
    force a BREAKING change when capacitors/resistors arrive. Instead:
      - factors : the named stress factors actually applied, e.g.
                  {"pi_T": 5.21, "pi_U": 1.65}. A factor absent from the dict
                  was not applied (implicit x1). lambda_op = lambda_ref *
                  product(factors.values()).
      - detail  : family-specific breakdown fields. For an IC this carries
                  {"pi_u_form", "constant_set", "A", "ea1", "ea2"}; a capacitor
                  would carry its own. Opaque to everything above the family
                  plugin. Typed as a free-form object so new families need no
                  schema change.
    This keeps ONE stable response contract across all component families.
    """
    # final result
    lambda_op: float = Field(..., description="operating failure rate (FIT)")
    lambda_ref: float = Field(..., description="reference failure rate used (FIT)")

    # named stress factors applied (family-blind)
    factors: dict[str, float] = Field(
        ..., description="applied stress factors, e.g. {'pi_T':.., 'pi_U':..}",
    )

    # temperature resolution (universal across families)
    theta_op: float = Field(..., description="operating junction temp used (deg C)")
    theta_op_method: Literal["direct", "computed", "delta_t", "resistor_computed", "derating"]
    theta_ref: float = Field(..., description="reference junction temp used (deg C)")
    theta_ref_method: Literal["table", "custom", "inductor_ref"]

    # norms in effect
    base_norm: str
    operating_norm: str
    modes_norm: str

    # family-specific audit fields (opaque above the plugin)
    detail: dict = Field(
        default_factory=dict,
        description="family-specific breakdown, e.g. IC: pi_u_form, "
                    "constant_set, A, ea1, ea2",
    )

    # flags -- audit / method notes: how the value was obtained, typically the
    # same for every component of a type. Kept for the record, not shown.
    flags: list[str] = Field(
        default_factory=list,
        description="method notes, e.g. 'theta_ref computed per Eq 31'",
    )

    # warnings -- findings about THIS component's inputs; the caller MUST show
    # them. A message lives in exactly one of flags / warnings. Defaults to []
    # so breakdowns stored before the field existed still load.
    warnings: list[str] = Field(
        default_factory=list,
        description="per-component findings, e.g. rated temp exceeded, an input "
                    "held at a tabulated floor, an input supplied but not used",
    )

    # MODES axis output. EMPTY when no modes norm ran, AND empty when Annex A
    # simply does not tabulate this component type -- in the latter case `flags`
    # carries a note saying so. So an empty list means "not split", NEVER "this
    # component has no failure modes".
    modes: list[FailureModeOut] = Field(
        default_factory=list,
        description="Annex A failure-mode split of lambda_op",
    )
    modes_detail: dict = Field(
        default_factory=dict,
        description="audit record: which Annex A table / mode group / environment "
                    "produced the split, or why none was produced",
    )

    # RATE OVERRIDES audit (feature batch 13-17, contract C7). Both default
    # empty so breakdowns stored before the batch still load.
    overrides: dict[str, dict[str, Any]] = Field(
        default_factory=dict,
        description="{key: {value, computed, note}} for every applied override; "
                    "key is 'lambda_ref', 'lambda_op' or a factor key ('pi_T' ...). "
                    "`computed` is the formula's value when its inputs are present, "
                    "else null",
    )
    overrides_inactive: list[dict[str, Any]] = Field(
        default_factory=list,
        description="[{key, reason}]: overrides kept but not applied, e.g. a "
                    "factor the active standard does not have",
    )


class FailureRateResponse(BaseModel):
    breakdown: FailureRateBreakdown


# --- Taxonomy listing (for cascading dropdowns) ------------------------------
# The frontend picks a component type as three dependent selects:
#   component_class -> technology -> subtype
# so it can only ever send a triple that resolves. This is a NESTED view of the
# taxonomy keys (not the per-row physics parameters, which stay server-side).

class TaxonomySubtype(BaseModel):
    subtype: str
    label: str = Field(..., description="human-readable subtype label")
    voltage: str = Field(
        "none",
        description="voltage (pi_U) input requirement: 'none' | 'absolute' | "
                    "'ratio' | 'ratio_transistor'",
    )
    current: str = Field(
        "none",
        description="current (pi_I) input requirement: 'none' | 'ratio_led'",
    )
    theta_ref: Optional[float] = Field(
        None,
        description="table-default reference temperature (deg C) for this "
                    "subtype, so the UI can show it under the 'Table default' "
                    "theta_ref option. None = no table default (consult "
                    "manufacturer; use custom).",
    )
    modes_tabulated: bool = Field(
        False,
        description="whether IEC 61709 Annex A tabulates failure modes for this "
                    "subtype. False means the standard is silent about it -- the "
                    "UI can say so up front instead of the user computing and "
                    "then finding no split.",
    )
    mode_input: Optional[str] = Field(
        None,
        description="the MODE-ONLY input this subtype requires before a split "
                    "can be computed: 'package_type' | 'ceramic_class' | "
                    "'nominal_voltage_v' | 'material'. None = nothing extra "
                    "needed. The environment is excluded: it comes from the "
                    "document, not the component.",
    )

class TaxonomyClass(BaseModel):
    component_class: str
    label: str
    family: str = "ic"
    technologies: list[TaxonomyTechnology]
    
class TaxonomyTechnology(BaseModel):
    technology: str
    label: str
    subtypes: list[TaxonomySubtype]


class TaxonomyResponse(BaseModel):
    """Nested taxonomy for cascading class -> technology -> subtype dropdowns."""
    classes: list[TaxonomyClass]


# --- Base-norm taxonomy (data-book base rates + their 61709 mapping) ---------
# The parallel of TaxonomyResponse for a BASE norm. Two things the 61709 taxonomy
# has no need to express:
#   1. every leaf carries its own lambda_base and the standard's section number,
#      so the UI can show the rate it is about to use and where it came from;
#   2. every leaf carries the 61709 leaf it MAPS TO, because a base norm's
#      vocabulary is not 61709's -- and that mapping is the thing the user
#      verifies before the acceleration step runs.

class MappedComponentOut(BaseModel):
    """A 61709 taxonomy leaf, with a display label, as a mapping target."""
    component_class: str
    technology: str
    subtype: str
    label: str = Field(..., description="human-readable, e.g. 'Capacitor / Aluminium Electrolytic / Polymer'")


class BandOut(BaseModel):
    """A value band a subtype covers (e.g. carbon film <= 100 kOhm). A value
    exactly on the threshold belongs to the 'le' band."""
    parameter: Literal["resistance", "current", "frequency"]
    op: Literal["le", "gt"]
    threshold: float
    unit: str


class BaseTaxonomySubtype(BaseModel):
    """One selectable base-norm type: its rate, and how it maps to IEC 61709.

    Exactly one of `lambda_base` / `base_rate_source` is meaningful: either the
    standard tabulates a rate for this type, or it declares how the rate is
    obtained instead. Integrated circuits are the only current case of the latter.
    """
    subtype: str
    label: str
    section: str = Field(..., description="the standard's section, e.g. '10.7' -- provenance")
    lambda_base: Optional[float] = Field(
        None,
        description="tabulated base failure rate (FIT). None when the standard does "
                    "NOT tabulate one for this type -- see base_rate_source.",
    )
    base_rate_source: Optional[str] = Field(
        None,
        description="how this type's base rate is obtained when it is not "
                    "tabulated. 'user_die_package' -> the user supplies lambda_die "
                    "and lambda_package and the rate is their sum (IEC 62380 "
                    "integrated circuits, whose model needs a transistor count and "
                    "a year of manufacture). None -> lambda_base above is the rate. "
                    "The UI uses this to decide whether to SHOW a derived rate or "
                    "ASK for two numbers.",
    )

    default_mapping: MappedComponentOut = Field(
        ..., description="the IEC 61709 leaf this type maps to unless overridden",
    )
    mapped_family: str = Field(
        ...,
        description="the 61709 family of the default mapping. Keys into the "
                    "response's override_candidates, so the candidate list is "
                    "sent ONCE per family instead of repeated on every subtype.",
    )
    ambiguous: bool = Field(
        False,
        description="True when the base norm's single type covers SEVERAL 61709 "
                    "leaves that differ in their stress model. The default is then "
                    "one arbitrary choice among equals, so the UI should demand "
                    "attention rather than let it be accepted silently.",
    )
    alternatives: list[MappedComponentOut] = Field(
        default_factory=list,
        description="the other equally-valid leaves when ambiguous",
    )
    derives: dict = Field(
        default_factory=dict,
        description="61709 inputs this choice DETERMINES, so the UI need not ask "
                    "again -- e.g. {'ceramic_class': 'class1'}",
    )
    notes: list[str] = Field(
        default_factory=list,
        description="advisory notes for this type (e.g. life-expectancy limits)",
    )
    per_element: bool = Field(False, description="rate is per element; the user supplies element_count")
    band: Optional[BandOut] = Field(None, description="value band this subtype covers, if any")
    codes: list[str] = Field(default_factory=list, description="standard codes (MKT, X7R, ...) for BOM matching")
    theta_ref: Optional[float] = Field(None, description="reference temperature the rate is defined at, if stated")
    theta_basis: Optional[str] = Field(None, description="which temperature theta_ref is")
    u_ref_over_u_max: Optional[float] = Field(None, description="reference voltage-stress ratio, if stated")
    bracketed: bool = Field(
        False,
        description="the tabulated rate is a bracketed value per the base norm -- "
                    "little operating experience underlies it",
    )


class BaseTaxonomyTechnology(BaseModel):
    technology: str
    label: str
    subtypes: list[BaseTaxonomySubtype]


class BaseTaxonomyClass(BaseModel):
    component_class: str
    label: str
    technologies: list[BaseTaxonomyTechnology]


class BaseTaxonomyResponse(BaseModel):
    """Nested base-norm taxonomy for the base-rate selection cascade.

    override_candidates is keyed by 61709 FAMILY rather than repeated per subtype:
    the permitted override targets depend only on the family of the default
    mapping (a capacitor may only be remapped to another capacitor leaf), so one
    list per family is both smaller and impossible to make inconsistent between
    subtypes.
    """
    base_norm: str
    classes: list[BaseTaxonomyClass]
    override_candidates: dict[str, list[MappedComponentOut]] = Field(
        default_factory=dict,
        description="61709 family -> the leaves a mapping may be overridden to",
    )


# --- Operating taxonomy (spec-driven operating norms, e.g. SN 29500) ---------

class OperatingInputSpec(BaseModel):
    key: Literal["theta_op", "u_op_over_u_max", "u_op", "quality_grade", "drift_sensitive"]
    label: str
    required: bool = True
    options: list[str] = Field(default_factory=list)


class OperatingTaxonomySubtype(BaseModel):
    subtype: str
    label: str
    codes: list[str] = Field(default_factory=list)
    factors: list[str] = Field(..., description="factors this type's model applies, in eq. order")
    theta_ref: Optional[float] = None
    theta_basis: Optional[str] = None
    u_ref_over_u_max: Optional[float] = None
    inputs: list[OperatingInputSpec] = Field(default_factory=list)
    duty_cycle_r: float = Field(..., description="intermittent-operation constant R")
    band: Optional[BandOut] = None
    per_element: bool = False
    pivot: MappedComponentOut


class OperatingTaxonomyTechnology(BaseModel):
    technology: str
    label: str
    subtypes: list[OperatingTaxonomySubtype]


class OperatingTaxonomyClass(BaseModel):
    component_class: str
    label: str
    technologies: list[OperatingTaxonomyTechnology]


class OperatingTaxonomyResponse(BaseModel):
    operating_norm: str
    edition: Optional[str] = None
    classes: list[OperatingTaxonomyClass]