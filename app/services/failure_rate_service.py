# app/services/failure_rate_service.py
"""
Failure-rate service -- the ONE boundary where the Pydantic API contract
(models.py) and the pure engine domain (engine/*) meet. Everything on one side
is framework; everything on the other is pure. This file translates, and does
nothing else physical.

RESPONSIBILITIES
    1. Norm dispatch across the three axes. A value that is a real future norm
       but not wired in this build -> UnsupportedNorm. (Garbage values never
       reach here; the enum on the request rejects them at 422.)
    2. Collapse the tagged theta_op union to a single float + method (the only
       arithmetic here: Eq 11 via theta_op_from, family-agnostic).
    3. Thread the theta_ref choice and voltage inputs through to the operating
       norm unresolved (theta_ref TABLE resolution needs the row, so it happens
       in the stage, not here).
    4. Map the domain Breakdown onto the Pydantic response (field-for-field;
       both are family-blind now).

WHAT IT DOES NOT DO
    No taxonomy access (the operating norm owns the port). No physics. No
    family knowledge -- it passes voltage inputs straight through; whether they
    are needed is the plugin's call.

MODES AXIS (Stage 3, Annex A) -- DELEGATED
    The modes concern lives in services/failure_modes_service.py, which owns the
    modes-norm registry and the split's failure policy. This service only decides
    WHEN to invoke it: after the operating stage, because a mode split apportions
    lambda_op and there is nothing to apportion until lambda_op exists. All three
    branches below produce a lambda_op (manual source, Custom operating, IEC61709
    operating), so each calls self._modes.attach(...) on its finished Breakdown.

    Which modes norms are accepted is NOT restated here -- it is asked of the
    modes service (supports()), so that fact has a single home.

BASE AXIS (Stage 1)
    A base-norm registry mirrors the operating one. Two norms are wired:
      Custom   -> lambda_ref comes straight off the request (the user IS the
                  source).
      IEC62380 -> lambda_ref is LOOKED UP from the IEC TR 62380 tables via the
                  request's `base_component` triple, and any lambda_ref the
                  client sent is ignored.
    Resolution happens ONCE, before the operating branches, so every downstream
    path uses the same resolved value. The resolved number is what the response
    reports, so a client that sends a stale lambda_ref is never silently believed.

    The two norms take DIFFERENT inputs by nature -- a data book needs a part
    identity, a hand entry needs a number -- so the service passes each what it
    needs rather than pretending one signature fits both.

    MANUAL SOURCES BYPASS THE BASE AXIS entirely: an independent V/I source has
    no row in any data book (IEC 62380 section 10 has no source type), so it keeps
    its hand-entered lambda_ref even inside a 62380 document.
"""

from __future__ import annotations

from enum import Enum

from app.engine.exceptions import MissingRequiredInput, UnsupportedNorm
from app.engine.ports import TaxonomyPort
from app.engine.stages.base.custom import CustomBaseNorm
from app.engine.stages.base.iec62380 import IEC62380BaseNorm
from app.engine.stages.base.iec62380 import lookup as iec62380_lookup
from app.engine.stages.operating.iec61709 import IEC61709OperatingNorm
from app.engine.stress_factors import theta_op_from
from app.engine.types import Breakdown
from app.models.failure_rate import (
    FailureModeOut,
    FailureRateBreakdown,
    FailureRateRequest,
    FailureRateResponse,
)
from app.services.failure_modes_service import FailureModesService

# NOTE: there is deliberately no _SUPPORTED_BASE / _SUPPORTED_MODES constant
# here. Which norms each axis accepts is owned by the thing that implements the
# axis -- self._base_norms for base, FailureModesService.supports() for modes --
# so each axis has exactly one source of truth and adding a norm cannot leave a
# stale allow-list behind.


# Advisory notes attached to every IEC 62380 base rate. These record what the
# hybrid (62380 base + 61709 acceleration) DOES NOT carry, so the omissions live
# in the audit trail rather than in a design document nobody reads.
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


def _val(norm) -> str:
    """Norm selectors arrive as str-Enums; accept plain strings too."""
    return norm.value if isinstance(norm, Enum) else str(norm)


class FailureRateService:
    def __init__(self, taxonomy: TaxonomyPort):
        # Operating-norm registry. Adding SN29500 later = one more entry here;
        # nothing else in the service changes.
        self._operating_norms = {
            "IEC61709": IEC61709OperatingNorm(taxonomy),
        }
        # Stage 3. Constructed here rather than injected, exactly like the
        # operating norm above: a modes norm needs no dependency (Annex A is
        # static data), so deps.py and every FailureRateService(taxonomy) call
        # site stay unchanged.
        self._modes = FailureModesService()
        # Stage 1. Base-norm registry, mirroring the operating one above. Adding
        # SN29500 / MIL-HDBK later is one more entry plus its stage module.
        # Constructed here rather than injected: a base norm reads static tables
        # and needs no dependency, so deps.py's cached
        # FailureRateService(taxonomy=...) construction is unchanged.
        self._base_norms = {
            "Custom": CustomBaseNorm(),
            "IEC62380": IEC62380BaseNorm(),
        }

    def _resolve_base(
        self, req: FailureRateRequest, base: str
    ) -> tuple[float, "float | None", list[str]]:
        """Run the BASE axis: produce (lambda_ref, its reference temperature,
        advisory flags).

        The reference temperature is threaded back but not yet consumed: with both
        wired norms it is None (Custom by definition, IEC62380 by the assumption
        recorded in _IEC62380_THETA_REF_ASSUMPTION). It is returned rather than
        discarded so that when a norm DOES state its own reference temperature,
        the renormalisation check has something to compare against and
        ReferenceConditionMismatch becomes reachable instead of the mismatch
        passing silently.

        Each norm is called with the inputs it actually takes. That asymmetry is
        intrinsic, not an oversight: a hand entry needs a number, a data book
        needs a part identity. Forcing one signature would mean passing a
        meaningless argument to one of them.
        """
        norm = self._base_norms.get(base)
        if norm is None:
            raise UnsupportedNorm("base", base)

        if base == "Custom":
            lambda_ref, ref_temp = norm.reference_rate(lambda_ref=req.lambda_ref)
            return lambda_ref, ref_temp, []

        # Data-book norm: the triple selects the rate. The request validator
        # guarantees base_component is present for a non-source row, so a None
        # here would be a contract breach rather than user error -- fail loud.
        bc = req.base_component
        if bc is None:
            raise MissingRequiredInput(
                "base_component",
                f"base_norm {base!r} requires a base_component triple.",
            )
        # lambda_die / lambda_package are forwarded unconditionally: for the vast
        # majority of 62380 types they are ignored (the rate is tabulated), and for
        # integrated circuits -- whose rate is NOT tabulated, because the model needs
        # a transistor count and a year of manufacture -- they ARE the rate, summed.
        # The norm decides which case applies from the resolved row and raises if a
        # required term is missing, so this layer stays free of that knowledge.
        lambda_ref, ref_temp = norm.reference_rate(
            component_class=bc.component_class,
            technology=bc.technology,
            subtype=bc.subtype,
            lambda_die=req.lambda_die,
            lambda_package=req.lambda_package,
        )

        # Provenance: name the section that produced the number, so a breakdown
        # can be traced back to the page of the standard it came from.
        row = iec62380_lookup(bc.component_class, bc.technology, bc.subtype)
        flags = []
        if row is not None:
            if row.get("base_rate_source") == "user_die_package":
                # No tabulated rate to cite: say where the number actually came
                # from, and show the split, so the audit trail does not imply the
                # standard supplied a value it does not contain.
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
        return lambda_ref, ref_temp, flags

    def calculate(self, req: FailureRateRequest) -> FailureRateResponse:
        base = _val(req.base_norm)
        operating = _val(req.operating_norm)
        modes = _val(req.modes_norm)

        # 0. Per-component MANUAL SOURCE path (independent V/I sources):
        #        lambda_op = lambda_ref * k
        # Norm-INDEPENDENT -- short-circuits all norm dispatch, because a source
        # is not a catalogued part under any standard (it works the same inside
        # an IEC61709 document as inside a Custom one). No taxonomy, no theta, no
        # engine. The request validator guarantees manual_source and
        # custom_operating are never both set. Mirrors the Custom branch's
        # family-blind Breakdown shape (placeholder theta_op/theta_ref, the
        # multiplier carried in `factors`).
        if req.manual_source is not None:
            k = req.manual_source.k
            lambda_op = req.lambda_ref * k
            breakdown = Breakdown(
                lambda_op=lambda_op,
                lambda_ref=req.lambda_ref,
                factors={"k": k},
                theta_op=0.0,
                theta_op_method="direct",
                theta_ref=0.0,
                theta_ref_method="table",
                base_norm=base,
                operating_norm=operating,
                modes_norm=modes,
                detail={
                    "operating": "manual_source",
                    "source": "lambda_op = lambda_ref * k",
                },
                flags=["Manual source: lambda_op = lambda_ref x k; no derating applied."],
            )
            self._modes.attach(breakdown, req, modes_norm=modes)
            return FailureRateResponse(breakdown=_to_response(breakdown))

        # 1. Norm dispatch -- reject valid-but-unwired norms explicitly.
        if not self._modes.supports(modes):
            raise UnsupportedNorm("modes", modes)

        # 1a. BASE axis, resolved ONCE here so every branch below shares the same
        # lambda_ref. Raises UnsupportedNorm for an unwired base norm, and
        # TaxonomyMiss-equivalent (MissingRequiredInput) for a 62380 triple that
        # is not in the tables.
        lambda_ref, _base_ref_temp, base_flags = self._resolve_base(req, base)

        # 1b. Custom operating: the user supplies lambda_op directly -- no
        # derating, no taxonomy, no theta. Build the family-blind Breakdown
        # straight from the custom_operating block and return. This path
        # deliberately bypasses the operating-norm registry (whose compute()
        # signature is derating-shaped); forcing "Custom" through it would be a
        # lie. The request validator guarantees custom_operating is present.
        if operating == "Custom":
            co = req.custom_operating
            breakdown = Breakdown(
                lambda_op=co.lambda_op,
                lambda_ref=lambda_ref,
                factors=dict(co.factors),
                theta_op=0.0,
                theta_op_method="direct",
                theta_ref=0.0,
                theta_ref_method="table",
                base_norm=base,
                operating_norm=operating,
                modes_norm=modes,
                detail={
                    "operating": "custom",
                    "source": "user-supplied lambda_op",
                    **({"note": co.note} if co.note else {}),
                },
                flags=[
                    "Operating failure rate supplied directly (custom); no derating applied.",
                    *base_flags,
                ],
            )
            self._modes.attach(breakdown, req, modes_norm=modes)
            return FailureRateResponse(breakdown=_to_response(breakdown))

        operating_norm = self._operating_norms.get(operating)
        if operating_norm is None:
            raise UnsupportedNorm("operating", operating)

        # 2. Collapse the theta_op tagged union to a float + method.
        top = req.theta_op
        if top.method == "direct":
            theta_op = top.theta_op
        elif top.method == "computed":
            theta_op = theta_op_from(top.theta_amb, top.p_op, top.r_th_amb)
        elif top.method == "delta_t":  # theta_op = theta_amb + delta_T (Eq 24, capacitors)
            theta_op = top.theta_amb + top.delta_t
        else:  # "resistor_computed" -- Eq 27: delta_T = (theta_max - 40)*(P_op/P_rat)
            delta_t = (top.theta_max - 40.0) * (top.p_op / top.p_rat)
            theta_op = top.theta_amb + delta_t
        theta_op_method = top.method

        # 3. theta_ref choice -- passed through unresolved (table needs the row).
        tref = req.theta_ref
        theta_ref_method = tref.method
        ref_ambient = p_ref = r_th_amb_ref = None
        ind_p_rat = ind_r_th = None
        if tref.method == "custom":
            ref_ambient = tref.ref_ambient
            p_ref = tref.p_ref
            r_th_amb_ref = tref.r_th_amb
        elif tref.method == "inductor_ref":
            ind_p_rat = tref.p_rat
            ind_r_th = tref.r_th_amb

        # Voltage inputs -- passed straight through; the plugin decides need.
        voltage = req.voltage
        u_op = getattr(voltage, "u_op", None) if voltage else None
        u_op_over_u_rat = getattr(voltage, "u_op_over_u_rat", None) if voltage else None
        u_rat = getattr(voltage, "u_rat", None) if voltage else None
        # Family-blind ratio derivation: if a rated voltage is supplied and the
        # ratio was not given directly, compute U_op/U_rat = u_op/u_rat. This is
        # how lamps (which take U_op and U_rat separately) get their ratio; the
        # service names no family -- any request that provides both gets the
        # ratio derived. u_rat is validated > 0 by the model, so no zero-divide.
        if u_op_over_u_rat is None and u_op is not None and u_rat is not None and u_rat > 0:
            u_op_over_u_rat = u_op / u_rat

        # Current input (opto LED/IRED pi_I) -- passed straight through; the
        # plugin decides whether the resolved row needs it.
        current = req.current
        i_op_over_i_rat = getattr(current, "i_op_over_i_rat", None) if current else None

        # Relay input block (relay family only) -- passed straight through as a
        # plain dict; the relay plugin reads what it needs and ignores the rest.
        relay = req.relay.model_dump() if req.relay is not None else None

        # Switch input block (switch family only) -- same treatment.
        switch = req.switch.model_dump() if req.switch is not None else None

        # 4. Operating computation. lambda_ref is the value the BASE axis
        # resolved (step 1a), never the raw request field -- under a data-book
        # base norm the request's lambda_ref is not authoritative.
        breakdown = operating_norm.compute(
            component_class=req.component.component_class,
            technology=req.component.technology,
            subtype=req.component.subtype,
            lambda_ref=lambda_ref,
            theta_op=theta_op,
            theta_op_method=theta_op_method,
            theta_ref_method=theta_ref_method,
            ref_ambient=ref_ambient,
            p_ref=p_ref,
            r_th_amb_ref=r_th_amb_ref,
            ind_p_rat=ind_p_rat,
            ind_r_th=ind_r_th,
            u_op=u_op,
            u_op_over_u_rat=u_op_over_u_rat,
            i_op_over_i_rat=i_op_over_i_rat,
            relay=relay,
            switch=switch,
            rated_junction_temp=req.rated_junction_temp,
            base_norm=base,
            operating_norm=operating,
            modes_norm=modes,
        )

        # Base-axis provenance/caveats. Appended after the stage so no operating
        # norm's compute() signature has to grow a base-flags parameter; Breakdown
        # is a plain dataclass, and this is the same in-place pattern the modes
        # service uses below.
        breakdown.flags.extend(base_flags)

        # MODES axis last: it apportions the lambda_op just computed.
        self._modes.attach(breakdown, req, modes_norm=modes)

        return FailureRateResponse(breakdown=_to_response(breakdown))


def _to_response(b: Breakdown) -> FailureRateBreakdown:
    """Domain Breakdown -> Pydantic response. Both are family-blind, so this is
    a straight field copy -- no per-family branching, ever."""
    return FailureRateBreakdown(
        lambda_op=b.lambda_op,
        lambda_ref=b.lambda_ref,
        factors=b.factors,
        theta_op=b.theta_op,
        theta_op_method=b.theta_op_method,
        theta_ref=b.theta_ref,
        theta_ref_method=b.theta_ref_method,
        base_norm=b.base_norm,
        operating_norm=b.operating_norm,
        modes_norm=b.modes_norm,
        detail=b.detail,
        flags=b.flags,
        modes=[
            FailureModeOut(
                mode=m.mode,
                label=m.label,
                percent=m.percent,
                lambda_mode=m.lambda_mode,
            )
            for m in b.modes
        ],
        modes_detail=dict(b.modes_detail),
    )