# app/standards/providers.py
"""
Axis providers: one adapter per (standard, axis) this build implements, keyed
by the catalogue ids (spec D20). Adapters translate the Pydantic request into
the engine call each standard needs. The IEC 62380 and IEC 61709 engine code is
WRAPPED, not rewritten -- tests/test_legacy_paths_unchanged.py pins that.

RECONCILIATION (spec D19)
    When the base rate comes from a DIFFERENT standard that states its reference
    temperature, the operating provider re-expresses lambda_ref at its own
    theta_ref using its own pi_T: lambda_ref' = lambda_ref / pi_T(theta_base).

FIXED FACTORS (feature batch 13-17, F16 O3)
    Operating providers take `fixed` ({factor key: value}, the user's factor
    overrides) and hand it to the engine, which places each value its model
    has and skips the inputs only that factor reads (contract in
    engine/types.py). The adapters therefore must not demand such an input
    themselves: SN 29500's "theta_ref must be 'table'" check guards pi_T only,
    and the IEC 61709 reconciliation probe evaluates pi_T alone. The service
    passes a non-empty `fixed` only for integrated circuits (D16-1).
"""

from __future__ import annotations

from typing import Mapping, Optional, Protocol

from app.engine.exceptions import MissingRequiredInput
from app.engine.ports import TaxonomyPort
from app.engine.stages.base.custom import CustomBaseNorm
from app.engine.stages.base.iec62380 import IEC62380BaseNorm
from app.engine.stages.base.iec62380 import lookup as iec62380_lookup
from app.engine.stages.base.sn29500 import SN29500BaseNorm
from app.engine.stages.operating.iec61709 import IEC61709OperatingNorm
from app.engine.stages.operating.sn29500 import SN29500OperatingNorm
from app.engine.types import BaseRate, Breakdown, ReferenceConditions
from app.standards.inputs import collapse_theta_op, resolve_voltage

# Advisory notes attached to every IEC 62380 base rate (moved verbatim from
# FailureRateService). They record what the hybrid (62380 base + 61709
# acceleration) does NOT carry, so the omissions live in the audit trail.
_IEC62380_OMISSIONS = (
    "IEC 62380's thermal-cycling term (and, for non-solid aluminium capacitors, "
    "its pi_A self-heating factor) are NOT included: they are separate mechanisms "
    "for which IEC 61709 provides no equivalent stress factor. lambda_ref carries "
    "the base term only."
)
_IEC62380_THETA_REF_ASSUMPTION = (
    "IEC 62380's base rate is TAKEN to be defined at the IEC 61709 reference "
    "temperature for the mapped component type. IEC 62380's own pi_t "
    "normalisation temperature is not encoded in this build, so the two reference "
    "conditions are assumed to coincide rather than verified."
)


class BaseProvider(Protocol):
    def resolve(self, req) -> BaseRate: ...


class OperatingProvider(Protocol):
    def compute(self, req, *, lambda_ref: float, base_reference: ReferenceConditions,
                base_norm: str, operating_norm: str, modes_norm: str,
                fixed: Optional[Mapping[str, float]] = None) -> Breakdown: ...


# --- base ---------------------------------------------------------------------

class CustomBase:
    def resolve(self, req) -> BaseRate:
        lam, _ = CustomBaseNorm().reference_rate(lambda_ref=req.lambda_ref)
        return BaseRate(lambda_ref=lam)


class IEC62380Base:
    """Moved from FailureRateService._resolve_base; behaviour unchanged."""

    def resolve(self, req) -> BaseRate:
        bc = req.base_component
        if bc is None:
            raise MissingRequiredInput("base_component", "base_norm 'IEC62380' requires a base_component triple.")
        lambda_ref, _ = IEC62380BaseNorm().reference_rate(
            component_class=bc.component_class, technology=bc.technology, subtype=bc.subtype,
            lambda_die=req.lambda_die, lambda_package=req.lambda_package,
        )
        row = iec62380_lookup(bc.component_class, bc.technology, bc.subtype)
        flags: list[str] = []
        if row is not None:
            if row.get("base_rate_source") == "user_die_package":
                flags.append(
                    f"Base failure rate {lambda_ref} FIT for IEC 62380 section "
                    f"{row['section']} ({row['label']}) is USER-SUPPLIED as "
                    f"lambda_die {req.lambda_die} + lambda_package "
                    f"{req.lambda_package} FIT; IEC 62380 does not tabulate a base "
                    f"rate for integrated circuits."
                )
            else:
                flags.append(
                    f"Base failure rate {lambda_ref} FIT from IEC 62380 section "
                    f"{row['section']} ({row['label']})."
                )
            flags.extend(row.get("notes", []))
        flags.append(_IEC62380_OMISSIONS)
        flags.append(_IEC62380_THETA_REF_ASSUMPTION)
        # ReferenceConditions() == not stated: the documented assumption above.
        return BaseRate(lambda_ref=lambda_ref, flags=flags)


class SN29500Base:
    def resolve(self, req) -> BaseRate:
        bc = req.base_component
        if bc is None:
            raise MissingRequiredInput("base_component", "base_norm 'SN29500' requires a base_component triple.")
        return SN29500BaseNorm().reference_rate(
            component_class=bc.component_class, technology=bc.technology,
            subtype=bc.subtype, element_count=req.element_count,
        )


# --- operating ------------------------------------------------------------------

def _iec61709_kwargs(req) -> dict:
    """The input threading FailureRateService used to do inline, unchanged."""
    theta_op, theta_op_method = collapse_theta_op(req)
    tref = req.theta_ref
    ref_ambient = p_ref = r_th_amb_ref = None
    ind_p_rat = ind_r_th = None
    if tref.method == "custom":
        ref_ambient, p_ref, r_th_amb_ref = tref.ref_ambient, tref.p_ref, tref.r_th_amb
    elif tref.method == "inductor_ref":
        ind_p_rat, ind_r_th = tref.p_rat, tref.r_th_amb
    u_op, u_op_over_u_rat = resolve_voltage(req)
    current = req.current
    return dict(
        component_class=req.component.component_class,
        technology=req.component.technology,
        subtype=req.component.subtype,
        theta_op=theta_op,
        theta_op_method=theta_op_method,
        theta_ref_method=tref.method,
        ref_ambient=ref_ambient,
        p_ref=p_ref,
        r_th_amb_ref=r_th_amb_ref,
        ind_p_rat=ind_p_rat,
        ind_r_th=ind_r_th,
        u_op=u_op,
        u_op_over_u_rat=u_op_over_u_rat,
        i_op_over_i_rat=getattr(current, "i_op_over_i_rat", None) if current else None,
        relay=req.relay.model_dump() if req.relay is not None else None,
        switch=req.switch.model_dump() if req.switch is not None else None,
        rated_junction_temp=req.rated_junction_temp,
    )


class IEC61709Operating:
    def __init__(self, taxonomy: TaxonomyPort):
        self._norm = IEC61709OperatingNorm(taxonomy)

    def compute(self, req, *, lambda_ref, base_reference, base_norm, operating_norm, modes_norm,
                fixed=None) -> Breakdown:
        kwargs = _iec61709_kwargs(req)
        fixed = dict(fixed or {})
        norms = dict(base_norm=base_norm, operating_norm=operating_norm, modes_norm=modes_norm)
        lam, flags, conversion = lambda_ref, [], None
        if base_reference.theta_ref is not None and base_norm != operating_norm:
            lam, flags, conversion = self._reconcile(kwargs, norms, lambda_ref, base_reference.theta_ref,
                                                     fixed)
        breakdown = self._norm.compute(lambda_ref=lam, **norms, **kwargs, fixed=fixed)
        breakdown.flags.extend(flags)
        if conversion is not None:
            breakdown.detail["reference_conversion"] = conversion
        return breakdown

    def _reconcile(self, kwargs, norms, lambda_ref, theta_base, fixed=None):
        # The probe needs the standard's own pi_T at theta_base, so pi_T is never
        # fixed here; every other fixed factor stays fixed, so the probe does not
        # demand inputs (a voltage) the user's overrides released.
        others = {k: v for k, v in (fixed or {}).items() if k != "pi_T"}
        probe = self._norm.compute(
            lambda_ref=1.0, **norms, **{**kwargs, "theta_op": theta_base, "theta_op_method": "direct"},
            fixed=others,
        )
        pi_t_base = probe.factors.get("pi_T")
        if pi_t_base is None:
            return lambda_ref, [
                "The base standard states a reference temperature, but IEC 61709 gives "
                "this type no temperature dependence; lambda_ref used as given."
            ], None
        if abs(theta_base - probe.theta_ref) < 1e-9:
            return lambda_ref, [
                f"Reference temperatures agree (base theta_ref = IEC 61709 theta_ref = "
                f"{probe.theta_ref} C); lambda_ref used as given."
            ], None
        lam = lambda_ref / pi_t_base
        return lam, [
            f"lambda_ref re-expressed from the base standard's theta_ref {theta_base} C to "
            f"IEC 61709 theta_ref {probe.theta_ref} C: {lambda_ref} / pi_T({theta_base}) = {lam} FIT."
        ], {
            "from_theta_ref": theta_base, "to_theta_ref": probe.theta_ref, "pi_T": pi_t_base,
            "lambda_ref_in": lambda_ref, "lambda_ref_out": lam,
        }


class SN29500Operating:
    def compute(self, req, *, lambda_ref, base_reference, base_norm, operating_norm, modes_norm,
                fixed=None) -> Breakdown:
        fixed = dict(fixed or {})
        if req.theta_ref.method != "table" and "pi_T" not in fixed:
            raise MissingRequiredInput(
                "theta_ref",
                "SN 29500 defines the reference temperature theta_1 per type; custom "
                "reference conditions are not supported under this operating norm. "
                "Use theta_ref method 'table'.",
            )
        oc = req.operating_component
        theta_op, method = collapse_theta_op(req)
        u_op, ratio = resolve_voltage(req)
        dc = req.duty_cycle
        return SN29500OperatingNorm().compute(
            component_class=oc.component_class, technology=oc.technology, subtype=oc.subtype,
            lambda_ref=lambda_ref, theta_op=theta_op, theta_op_method=method,
            u_op_over_u_max=ratio, u_op=u_op, quality_grade=req.quality_grade,
            drift_sensitive=req.drift_sensitive,
            duty_cycle_w=dc.w if dc else None, theta_0=dc.theta_0 if dc else None,
            rated_temp=req.rated_junction_temp, base_reference=base_reference,
            base_is_same_standard=(base_norm == operating_norm),
            base_norm=base_norm, operating_norm=operating_norm, modes_norm=modes_norm,
            fixed=fixed,
        )


def base_providers() -> dict[str, BaseProvider]:
    return {"Custom": CustomBase(), "IEC62380": IEC62380Base(), "SN29500": SN29500Base()}


def operating_providers(taxonomy: TaxonomyPort) -> dict[str, OperatingProvider]:
    return {"IEC61709": IEC61709Operating(taxonomy), "SN29500": SN29500Operating()}
