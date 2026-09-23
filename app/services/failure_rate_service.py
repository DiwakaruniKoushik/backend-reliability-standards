# app/services/failure_rate_service.py
"""
Failure-rate service -- the ONE boundary where the Pydantic API contract
(models.py) and the pure engine domain (engine/*) meet.

RESPONSIBILITIES
    1. Norm dispatch across the three axes, through the providers registered in
       app/standards/providers.py and described by app/standards/catalogue.py.
       A valid-but-unwired norm -> UnsupportedNorm naming the supported ones.
    2. Decide WHEN each axis runs: base first (lambda_ref + its reference
       conditions), then operating (lambda_op), then modes (apportions lambda_op).
    3. Map the domain Breakdown onto the Pydantic response (field-for-field).

WHAT IT DOES NOT DO
    No taxonomy access, no physics, no per-standard branching: every standard's
    input threading lives in its adapter (app/standards/providers.py).

MANUAL SOURCES BYPASS THE BASE AXIS: an independent V/I source has no row in any
data book, so it keeps its hand-entered lambda_ref x k under every norm.
CUSTOM OPERATING is a bypass too: the user supplies lambda_op directly.
"""

from __future__ import annotations

from enum import Enum

from app.engine.exceptions import UnsupportedNorm
from app.engine.ports import TaxonomyPort
from app.engine.types import BaseRate, Breakdown
from app.models.failure_rate import (
    FailureModeOut,
    FailureRateBreakdown,
    FailureRateRequest,
    FailureRateResponse,
)
from app.services.failure_modes_service import FailureModesService
from app.standards import catalogue
from app.standards.providers import base_providers, operating_providers


def _val(norm) -> str:
    """Norm selectors arrive as str-Enums; accept plain strings too."""
    return norm.value if isinstance(norm, Enum) else str(norm)


def _supported(axis: str) -> list[str]:
    return [s.id for s in catalogue.providers_for(axis)]


def _unused_input_warnings(req: FailureRateRequest, base: str, operating: str) -> list[str]:
    """Review Focus #4: an input the chosen standards do not use is warned
    about, never silently dropped."""
    op_info = catalogue.get(operating)
    base_info = catalogue.get(base)
    op_caps = op_info.capabilities if op_info else frozenset()
    base_caps = base_info.capabilities if base_info else frozenset()
    warnings: list[str] = []
    if req.duty_cycle is not None and "duty_cycle" not in op_caps:
        warnings.append(f"duty_cycle ignored: operating norm {operating!r} does not model intermittent operation.")
    if req.quality_grade is not None and "quality_grade" not in op_caps:
        warnings.append(f"quality_grade ignored: operating norm {operating!r} has no quality factor.")
    if req.element_count is not None and "element_count" not in base_caps:
        warnings.append(f"element_count ignored: base norm {base!r} does not rate parts per element.")
    if req.drift_sensitive is not None and "drift_sensitive" not in op_caps:
        warnings.append(f"drift_sensitive ignored: operating norm {operating!r} has no drift factor.")
    return warnings


class FailureRateService:
    def __init__(self, taxonomy: TaxonomyPort):
        self._base = base_providers()
        self._operating = operating_providers(taxonomy)
        self._modes = FailureModesService()

    def _resolve_base(self, req: FailureRateRequest, base: str) -> BaseRate:
        provider = self._base.get(base)
        if provider is None:
            raise UnsupportedNorm("base", base, _supported("base"))
        return provider.resolve(req)

    def calculate(self, req: FailureRateRequest) -> FailureRateResponse:
        base = _val(req.base_norm)
        operating = _val(req.operating_norm)
        modes = _val(req.modes_norm)

        # 0. Manual source: lambda_op = lambda_ref * k, norm-independent.
        if req.manual_source is not None:
            k = req.manual_source.k
            breakdown = Breakdown(
                lambda_op=req.lambda_ref * k,
                lambda_ref=req.lambda_ref,
                factors={"k": k},
                theta_op=0.0,
                theta_op_method="direct",
                theta_ref=0.0,
                theta_ref_method="table",
                base_norm=base,
                operating_norm=operating,
                modes_norm=modes,
                detail={"operating": "manual_source", "source": "lambda_op = lambda_ref * k"},
                flags=["Manual source: lambda_op = lambda_ref x k; no derating applied."],
            )
            self._modes.attach(breakdown, req, modes_norm=modes)
            return FailureRateResponse(breakdown=_to_response(breakdown))

        if not self._modes.supports(modes):
            raise UnsupportedNorm("modes", modes, _supported("modes"))

        # 1. BASE axis, once, shared by every branch below.
        base_rate = self._resolve_base(req, base)

        # 2a. Custom operating: lambda_op supplied directly.
        if operating == "Custom":
            co = req.custom_operating
            breakdown = Breakdown(
                lambda_op=co.lambda_op,
                lambda_ref=base_rate.lambda_ref,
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
                    *base_rate.flags,
                ],
                warnings=[*base_rate.warnings, *_unused_input_warnings(req, base, operating)],
            )
            if base_rate.detail:
                breakdown.detail["base"] = base_rate.detail
            self._modes.attach(breakdown, req, modes_norm=modes)
            return FailureRateResponse(breakdown=_to_response(breakdown))

        # 2b. A standard's operating provider.
        provider = self._operating.get(operating)
        if provider is None:
            raise UnsupportedNorm("operating", operating, _supported("operating"))
        breakdown = provider.compute(
            req,
            lambda_ref=base_rate.lambda_ref,
            base_reference=base_rate.reference,
            base_norm=base,
            operating_norm=operating,
            modes_norm=modes,
        )
        breakdown.flags.extend(base_rate.flags)
        breakdown.warnings.extend(base_rate.warnings)
        breakdown.warnings.extend(_unused_input_warnings(req, base, operating))
        if base_rate.detail:
            breakdown.detail["base"] = base_rate.detail

        # 3. MODES axis last: it apportions the lambda_op just computed.
        self._modes.attach(breakdown, req, modes_norm=modes)
        return FailureRateResponse(breakdown=_to_response(breakdown))


def _to_response(b: Breakdown) -> FailureRateBreakdown:
    """Domain Breakdown -> Pydantic response. Both are family-blind."""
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
        warnings=b.warnings,
        modes=[
            FailureModeOut(mode=m.mode, label=m.label, percent=m.percent, lambda_mode=m.lambda_mode)
            for m in b.modes
        ],
        modes_detail=dict(b.modes_detail),
    )
