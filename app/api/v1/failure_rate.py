# app/api/v1/failure_rate.py
"""
Failure-rate calculation endpoint (API v1).

The router is thin: it delegates to the service and translates the engine's
domain exceptions into HTTP responses. It contains no physics and no
dispatch logic of its own.

EXCEPTION -> HTTP MAPPING
    TaxonomyMiss            -> 422  the typed triple is well-formed but does
                                    not resolve to a known component type.
    MissingRequiredInput    -> 422  a resolved row needs an input (e.g. U_op on
                                    a CMOS row, or the environment / a mode-only
                                    discriminator on the modes axis) that was
                                    not supplied.
    ReferenceConditionMismatch -> 422  (latent in Phase 1) base/operating
                                    reference temperatures cannot be reconciled.
    UnsupportedNorm         -> 501  a real future norm was selected that this
                                    build has not wired yet ("Not Implemented"
                                    is exactly this case).
    Pydantic ValidationError (malformed body, bad enum, both/neither on a
    tagged union) is handled by FastAPI automatically as 422.
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status

from app.deps import get_failure_rate_service
from app.engine.exceptions import (
    MissingRequiredInput,
    ReferenceConditionMismatch,
    TaxonomyMiss,
    UnsupportedNorm,
)
from app.engine.stages.base import iec62380
from app.engine.stages.modes.iec61709_failuremode import (
    is_tabulated,
    required_mode_input,
)
from app.engine.taxonomy import all_keys, lookup
from app.models.factor_model import FactorModelOut, FactorModelsRequest, FactorModelsResponse
from app.models.failure_rate import (
    BandOut,
    BaseTaxonomyClass,
    BaseTaxonomyResponse,
    BaseTaxonomySubtype,
    BaseTaxonomyTechnology,
    FailureRateRequest,
    FailureRateResponse,
    MappedComponentOut,
    OperatingInputSpec,
    OperatingTaxonomyClass,
    OperatingTaxonomyResponse,
    OperatingTaxonomySubtype,
    OperatingTaxonomyTechnology,
    TaxonomyClass,
    TaxonomyResponse,
    TaxonomySubtype,
    TaxonomyTechnology,
)
from app.services.failure_rate_service import FailureRateService
from app.standards import catalogue, factor_models, sn29500_taxonomy

router = APIRouter(tags=["failure-rate"])


# Keys whose correct rendering is not simple upper- or title-casing. Kept small
# and separate from the acronym set below, which only uppercases whole tokens.
_LABEL_OVERRIDES = {
    "gaas": "GaAs",          # a chemical formula, not an acronym
    "bicmos": "BiCMOS",
    "mos_standard": "MOS standard circuits",
    "mos_asic": "MOS ASIC circuits",
}


def _label(key: str) -> str:
    """Turn a taxonomy key into a human-readable label.

    Underscores -> spaces; token-wise uppercasing of known acronyms; otherwise
    title-case. Deliberately simple and presentational -- the authoritative
    value is always the raw key; this is only what the dropdown shows.
    """
    if key in _LABEL_OVERRIDES:
        return _LABEL_OVERRIDES[key]
    acronyms = {
        "mos", "cmos", "bicmos", "nmos", "pmos", "ram", "rom", "fifo",
        "asic", "dsp", "pld", "cpld", "epld", "fpga", "lca", "mmic", "sram",
        "dram", "otp", "crt", "lcd", "vfd", "saw", "vco", "ntc", "ptc",
        "rfi", "smd", "pcb",
        "prom", "eprom", "otprom", "eeprom", "earom", "ic", "cpu", "mcu",
        "fpga", "pld", "adc", "dac", "led", "ge", "lt", "le", "gt",
        # discrete-semiconductor acronyms (Tables 16-19)
        "fet", "gaas", "mosfet", "sipmos", "hv", "pin", "impatt", "rf",
        "ttl", "ecl", "npn", "pnp",
        # failure-mode split subtypes (other_passive)
        "ntc", "ptc",
        "emc",
    }
    parts = key.split("_")
    out = []
    for p in parts:
        if p in acronyms:
            out.append(p.upper())
        elif p.isdigit():
            out.append(p)
        else:
            out.append(p.capitalize())
    return " ".join(out)


@router.post("/failure-rate", response_model=FailureRateResponse)
def calculate_failure_rate(
    request: FailureRateRequest,
    service: FailureRateService = Depends(get_failure_rate_service),
) -> FailureRateResponse:
    """Stateless calculation, also the live preview of the acceleration step.

    The body may carry `rate_overrides` (feature batch 13-17, F16): the same
    block the component service injects from a row's envelope, so the preview
    and the stored compute agree. They apply to integrated circuits only; on
    any other row they are returned in `breakdown.overrides_inactive` rather
    than rejected, because the preview must still show the row's calculated
    value. Applied ones are audited in `breakdown.overrides`.
    """
    try:
        return service.calculate(request)
    except (TaxonomyMiss, MissingRequiredInput, ReferenceConditionMismatch) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        )
    except UnsupportedNorm as exc:
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED, detail=str(exc)
        )


@router.get("/failure-rate/taxonomy", response_model=TaxonomyResponse)
def get_taxonomy() -> TaxonomyResponse:
    """Nested taxonomy for cascading class -> technology -> subtype dropdowns.

    Built from the engine's all_keys(). No auth: this is static reference data,
    not user/project data. No physics is exposed -- only the identifying keys
    plus per-subtype UI hints, so the frontend can offer exactly the resolvable
    combinations and never send an unknown triple.

    DEPRECATED ROWS ARE OMITTED. A leaf marked `deprecated` in the taxonomy
    still RESOLVES (components stored against it must keep reading back), but it
    must not be offered for NEW components -- it exists only because a bundled
    leaf was later split into specific ones. Filtering here, at the selection
    boundary, is precisely the split between "resolvable" and "selectable".

    MODE HINTS. Each subtype reports whether Annex A tabulates failure modes for
    it, and which mode-only input a split would need. That lets the UI state up
    front that a part has no tabulated modes, and ask for a package type /
    ceramic class / nominal voltage only where one is actually required --
    instead of the user computing and then hitting a 422.
    """
    # group flat (class, tech, subtype) tuples -> class -> tech -> [subtypes],
    # preserving first-seen order at each level for stable dropdowns.
    classes: dict[str, dict[str, list[str]]] = {}
    class_family: dict[str, str] = {}  # component_class -> family (from the row)
    for component_class, technology, subtype in all_keys():
        row = lookup(component_class, technology, subtype)
        # Skip leaves that are resolvable-but-not-selectable (see docstring).
        if row is not None and row.get("deprecated"):
            continue
        techs = classes.setdefault(component_class, {})
        subs = techs.setdefault(technology, [])
        if subtype not in subs:
            subs.append(subtype)
        # Every row of a class shares one family; record it once. Lets the UI
        # group classes under IC / Discrete Semiconductor.
        if row is not None and component_class not in class_family:
            class_family[component_class] = row["family"]

    def _voltage_kind(cc: str, tech: str, st: str) -> str:
        """The pi_U requirement for a triple, from the engine's voltage_spec,
        surfaced verbatim so the UI shows only the applicable voltage input:
          'none'             pi_U = 1, no voltage input (all diodes, power
                             semis, memory, voltage-less IC rows)
          'absolute'         needs U_op (CMOS/absolute IC form)
          'ratio'            needs U_op/U_rat (analog IC form, U_ref/U_rat=0.7)
          'ratio_transistor' needs U_op/U_rat (transistor form, U_ref/U_rat=0.5)
        The two ratio kinds take the SAME input widget (U_op/U_rat) but are
        surfaced distinctly (not collapsed) so the API stays lossless and the UI
        can label them differently if it chooses. The engine already knows the
        exact form from the row; this is only the UI hint."""
        row = lookup(cc, tech, st)
        spec = row.get("voltage_spec") if row else None
        if not spec:
            return "none"
        return spec.get("kind", "none")

    def _current_kind(cc: str, tech: str, st: str) -> str:
        """The pi_I requirement for a triple, from the engine's current_spec,
        surfaced verbatim so the UI shows the current input only when needed:
          'none'      pi_I = 1, no current input (everything except LED/IRED)
          'ratio_led' needs I_op/I_rat (LED/IRED form, I_ref/I_rat=0.5)
        Parallel to _voltage_kind; only optoelectronic LED/IRED rows carry a
        current_spec."""
        row = lookup(cc, tech, st)
        spec = row.get("current_spec") if row else None
        if not spec:
            return "none"
        return spec.get("kind", "none")

    def _theta_ref(cc: str, tech: str, st: str) -> Optional[float]:
        """The table-default reference temperature (deg C) for a triple, from
        the engine's row, so the UI can show it under the 'Table default'
        theta_ref option (e.g. 'Table default (70 °C)'). None where the row has
        no tabulated theta_ref (the consult-manufacturer leaves) -> the UI shows
        the consult-manufacturer / use-custom message instead of a value."""
        row = lookup(cc, tech, st)
        return row.get("theta_ref") if row else None

    return TaxonomyResponse(
        classes=[
            TaxonomyClass(
                component_class=cc,
                label=_label(cc),
                family=class_family.get(cc, "ic"),
                technologies=[
                    TaxonomyTechnology(
                        technology=tech,
                        label=_label(tech),
                        subtypes=[
                            TaxonomySubtype(
                                subtype=st,
                                label=_label(st),
                                voltage=_voltage_kind(cc, tech, st),
                                current=_current_kind(cc, tech, st),
                                theta_ref=_theta_ref(cc, tech, st),
                                modes_tabulated=is_tabulated(cc, tech, st),
                                mode_input=required_mode_input(cc, tech, st),
                            )
                            for st in subs
                        ],
                    )
                    for tech, subs in techs.items()
                ],
            )
            for cc, techs in classes.items()
        ]
    )


# ============================================================================
# BASE-NORM TAXONOMY (data-book base rates + their IEC 61709 mapping)
# ============================================================================

# Base norms that expose a selectable taxonomy. "Custom" deliberately has none:
# the user types lambda_ref, so there is nothing to choose. Adding SN29500 later
# is one entry here plus its stage module.
_BASE_TAXONOMIES = {
    "IEC62380": iec62380,
    "SN29500": sn29500_taxonomy,
}


def _mapped_out(triple: tuple[str, str, str]) -> MappedComponentOut:
    """A 61709 triple -> its API shape, with a display label built from the same
    _label() the 61709 taxonomy endpoint uses, so the two never disagree about
    how a leaf is spelled to the user."""
    cc, tech, st = triple
    return MappedComponentOut(
        component_class=cc,
        technology=tech,
        subtype=st,
        label=f"{_label(cc)} / {_label(tech)} / {_label(st)}",
    )


@router.get("/failure-rate/base-taxonomy/{base_norm}", response_model=BaseTaxonomyResponse)
def get_base_taxonomy(base_norm: str) -> BaseTaxonomyResponse:
    """The selection cascade for a BASE norm, with each leaf's tabulated rate and
    its IEC 61709 mapping.

    This is what makes the mapping step possible: the MAPPING IS COMPUTED HERE,
    server-side, from the base norm's tables and the live 61709 taxonomy. The
    client only displays it, and offers the override list this response supplies
    -- it never derives a mapping itself, so a mapping cannot differ between
    clients or drift from the standard.

    `override_candidates` is keyed by 61709 family. The permitted targets depend
    only on the family of the default mapping (a capacitor may be remapped only to
    another capacitor leaf), so one list per family is smaller than repeating it
    per subtype and cannot become inconsistent between them. Deprecated leaves are
    excluded -- they resolve for stored components but must never be selectable.

    A base norm with no taxonomy ("Custom") -> 404: it is a valid norm, but there
    is nothing to select. An unrecognised one -> 404 as well.
    """
    module = _BASE_TAXONOMIES.get(base_norm)
    if module is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=(
                f"No selectable base taxonomy for base_norm {base_norm!r}. "
                f"Available: {sorted(_BASE_TAXONOMIES)}. (base_norm 'Custom' has "
                f"none by design -- the user supplies lambda_ref directly.)"
            ),
        )

    # Group flat (class, technology, subtype) keys, preserving first-seen order at
    # each level so the dropdowns are stable across calls.
    grouped: dict[str, dict[str, list[str]]] = {}
    for cc, tech, st in module.all_keys():
        techs = grouped.setdefault(cc, {})
        subs = techs.setdefault(tech, [])
        if st not in subs:
            subs.append(st)

    from app.engine.taxonomy import _TAXONOMY  # for the mapped leaf's family

    candidates: dict[str, list[MappedComponentOut]] = {}

    def _subtype_out(cc: str, tech: str, st: str) -> BaseTaxonomySubtype:
        row = module.lookup(cc, tech, st)
        default = row["maps_to"]
        family = _TAXONOMY[default]["family"]

        # Fill the per-family candidate list once, on first sighting.
        if family not in candidates:
            candidates[family] = [
                _mapped_out(t) for t in module.override_candidates(cc, tech, st)
            ]

        return BaseTaxonomySubtype(
            subtype=st,
            label=row["label"],
            section=row["section"],
            # Optional now: integrated circuits have NO tabulated base rate (the
            # 62380 model needs a transistor count and a year of manufacture), so
            # the row omits lambda_base and declares base_rate_source instead.
            # Reading it unconditionally would KeyError on every IC row.
            lambda_base=(
                float(row["lambda_base"]) if "lambda_base" in row else None
            ),
            base_rate_source=row.get("base_rate_source"),
            default_mapping=_mapped_out(default),
            mapped_family=family,
            ambiguous=bool(row.get("ambiguous", False)),
            alternatives=[_mapped_out(t) for t in row.get("alternatives", [])],
            derives=dict(row.get("derives", {})),
            notes=list(row.get("notes", [])),
            per_element=bool(row.get("per_element", False)),
            band=BandOut(**row["band"]) if row.get("band") else None,
            codes=list(row.get("codes", [])),
            theta_ref=row.get("theta_ref"),
            theta_basis=row.get("theta_basis"),
            u_ref_over_u_max=row.get("u_ref_over_u_max"),
            bracketed=bool(row.get("bracketed", False)),
        )

    classes = [
        BaseTaxonomyClass(
            component_class=cc,
            label=_label(cc),
            technologies=[
                BaseTaxonomyTechnology(
                    technology=tech,
                    label=_label(tech),
                    subtypes=[_subtype_out(cc, tech, st) for st in subs],
                )
                for tech, subs in techs.items()
            ],
        )
        for cc, techs in grouped.items()
    ]

    return BaseTaxonomyResponse(
        base_norm=base_norm,
        classes=classes,
        override_candidates=candidates,
    )


# ============================================================================
# OPERATING TAXONOMY (spec-driven operating norms: which inputs each type needs)
# ============================================================================

_OPERATING_TAXONOMIES = {"SN29500": sn29500_taxonomy}


@router.get("/failure-rate/operating-taxonomy/{operating_norm}",
            response_model=OperatingTaxonomyResponse)
def get_operating_taxonomy(operating_norm: str) -> OperatingTaxonomyResponse:
    """The part cascade for a SPEC-DRIVEN operating norm, with the inputs each
    type's model needs (derived from its factor specs, never hard-coded per
    family). Norms using the legacy IEC 61709 form (or Custom) have none -> 404."""
    info = catalogue.get(operating_norm)
    module = _OPERATING_TAXONOMIES.get(operating_norm)
    if info is None or info.operating_inputs != "spec" or module is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No spec-driven operating taxonomy for {operating_norm!r}.",
        )
    grouped: dict[str, dict[str, list[OperatingTaxonomySubtype]]] = {}
    for key in module.all_keys():
        leaf = module.operating_subtype(key)
        pivot = _mapped_out(leaf.pop("pivot_triple"))
        grouped.setdefault(key[0], {}).setdefault(key[1], []).append(
            OperatingTaxonomySubtype(
                **{**leaf, "band": BandOut(**leaf["band"]) if leaf["band"] else None,
                   "inputs": [OperatingInputSpec(**i) for i in leaf["inputs"]]},
                pivot=pivot,
            )
        )
    return OperatingTaxonomyResponse(
        operating_norm=operating_norm,
        edition=info.edition,
        classes=[
            OperatingTaxonomyClass(
                component_class=cc, label=_label(cc),
                technologies=[
                    OperatingTaxonomyTechnology(technology=t, label=_label(t), subtypes=subs)
                    for t, subs in techs.items()
                ],
            )
            for cc, techs in grouped.items()
        ],
    )


# ============================================================================
# FACTOR MODELS (read-only "From the standard" descriptions for the
# acceleration step, feature 7 D2)
# ============================================================================


@router.post("/failure-rate/factor-models", response_model=FactorModelsResponse)
def get_factor_models(req: FactorModelsRequest) -> FactorModelsResponse:
    """Read-only descriptions of each requested part type's acceleration-factor
    model -- the acceleration step's "From the standard" column (feature 7, D2).

    One entry per requested triple, in request order; an unknown type comes back
    with found=false instead of failing the whole batch. Only operating norms
    with a factor model answer (factor_models.SUPPORTED); Custom has none -> 404.
    Static reference data built from the engine's own constant tables: no auth,
    like the taxonomy routes."""
    if req.operating_norm not in factor_models.SUPPORTED:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No factor model for operating norm {req.operating_norm!r}.",
        )
    models: list[FactorModelOut] = []
    for c in req.components:
        m = factor_models.describe(req.operating_norm,
                                   (c.component_class, c.technology, c.subtype))
        models.append(FactorModelOut(**m) if m else FactorModelOut(
            component_class=c.component_class, technology=c.technology, subtype=c.subtype,
            found=False, equation="λ_op = λ_ref", note="Unknown part type for this standard."))
    return FactorModelsResponse(operating_norm=req.operating_norm, models=models)