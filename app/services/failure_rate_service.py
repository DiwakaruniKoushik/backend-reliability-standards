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
    3. Apply the user's rate overrides (F16) and record them in the audit.
    4. Map the domain Breakdown onto the Pydantic response (field-for-field).

WHAT IT DOES NOT DO
    No taxonomy access, no physics, no per-standard branching: every standard's
    input threading lives in its adapter (app/standards/providers.py).

MANUAL SOURCES BYPASS THE BASE AXIS: an independent V/I source has no row in any
data book, so it keeps its hand-entered lambda_ref x k under every norm.
CUSTOM OPERATING is a bypass too: the user supplies lambda_op directly.

RATE OVERRIDES (feature batch 13-17, F16 O2-O4, D16-1/2/3)
    `req.rate_overrides` fixes lambda_ref, lambda_op or a factor. They apply to
    integrated circuits only (app/standards/ic_scope.py); on any other row the
    row computes as if none were set and each is listed in
    `overrides_inactive` with the reason, so nothing is lost when the type is
    switched back.
      - lambda_ref: replaces the base provider's result. The base provider is
        not run, so lambda_die / lambda_package / element_count stop being
        required. The value is used as given: no reference reconciliation.
      - a factor: handed to the operating provider as `fixed`; the engine
        places the value and skips the inputs only that factor reads. A factor
        the type's model lacks is kept but inactive, never multiplied in.
      - lambda_op: wins over everything (core.override_lambda_op). The formula
        is still evaluated, with the other overrides, to report its value as
        "calc"; when its inputs are missing that value is null and the request
        does NOT fail.
    Each applied override is audited as {value, computed, note}: `computed` is
    what the standard formula gives for that one quantity when its inputs are
    present (the other overrides held), else null. An input supplied but unused
    because its factor is fixed draws a warning, like _unused_input_warnings.
"""

from __future__ import annotations

from enum import Enum
from typing import Optional

from app.engine.core import override_lambda_op
from app.engine.exceptions import MissingRequiredInput, ReferenceConditionMismatch, UnsupportedNorm
from app.engine.ports import TaxonomyPort
from app.engine.types import BaseRate, Breakdown
from app.models.failure_rate import (
    FailureModeOut,
    FailureRateBreakdown,
    FailureRateRequest,
    FailureRateResponse,
)
from app.services.failure_modes_service import FailureModesService
from app.standards import catalogue, ic_scope
from app.standards.providers import base_providers, operating_providers

# What a calculation raises when an input it needs is missing or unusable. A
# fixed lambda_op turns these into "calc not available" instead of a failure.
_INPUT_ERRORS = (MissingRequiredInput, ReferenceConditionMismatch)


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


def _supplied(req: FailureRateRequest, field: str) -> bool:
    """Did the user supply this input? (A default is not a supplied value.)"""
    if field == "theta_ref":
        return req.theta_ref.method != "table"
    if field == "voltage":
        v = req.voltage
        return any(getattr(v, name, None) is not None for name in ("u_op", "u_op_over_u_rat", "u_rat"))
    return getattr(req, field, None) is not None


def _overridden_input_warnings(req: FailureRateRequest, applied: list[str]) -> list[str]:
    """O4: an input supplied but unused because the quantity it feeds is fixed."""
    warnings: list[str] = []
    for key in applied:
        fields = ic_scope.LAMBDA_REF_INPUTS if key == "lambda_ref" else ic_scope.FACTOR_INPUTS.get(key, ())
        for field in fields:
            if _supplied(req, field):
                warnings.append(f"{field} not used: {key} is overridden.")
    return warnings


def _fmt(value: Optional[float]) -> str:
    return "not available" if value is None else f"{value:.6g}"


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

        overrides = ic_scope.active_overrides(
            req.rate_overrides.model_dump() if req.rate_overrides is not None else None)
        if not overrides:
            breakdown = self._breakdown(req, base, operating, modes)
        elif not ic_scope.is_ic(req.model_dump(exclude={"rate_overrides"}), operating, base):
            # D16-1: computed as if none were set; kept and listed (D16-3).
            breakdown = self._breakdown(req, base, operating, modes)
            breakdown.overrides_inactive = [
                {"key": key, "reason": ic_scope.IC_ONLY_REASON} for key in overrides
            ]
        else:
            breakdown = self._with_overrides(req, base, operating, modes, overrides)

        # MODES axis last: it apportions the lambda_op just computed (or fixed).
        self._modes.attach(breakdown, req, modes_norm=modes)
        return FailureRateResponse(breakdown=_to_response(breakdown))

    # --- the formula ------------------------------------------------------------

    def _breakdown(
        self, req: FailureRateRequest, base: str, operating: str, modes: str, *,
        lambda_ref: Optional[float] = None, fixed: Optional[dict[str, float]] = None,
    ) -> Breakdown:
        """lambda_ref (base axis) then lambda_op (operating axis), before modes.
        `lambda_ref` set = a fixed lambda_ref (the base provider is not run);
        `fixed` = fixed factors handed to the operating provider."""
        # 0. Manual source: lambda_op = lambda_ref * k, norm-independent.
        if req.manual_source is not None:
            k = req.manual_source.k
            return Breakdown(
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

        if not self._modes.supports(modes):
            raise UnsupportedNorm("modes", modes, _supported("modes"))

        # 1. BASE axis, once, shared by every branch below.
        base_rate = (BaseRate(lambda_ref=lambda_ref) if lambda_ref is not None
                     else self._resolve_base(req, base))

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
            return breakdown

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
            fixed=fixed or {},
        )
        breakdown.flags.extend(base_rate.flags)
        breakdown.warnings.extend(base_rate.warnings)
        breakdown.warnings.extend(_unused_input_warnings(req, base, operating))
        if base_rate.detail:
            breakdown.detail["base"] = base_rate.detail
        return breakdown

    # --- rate overrides (F16) ---------------------------------------------------

    def _with_overrides(
        self, req: FailureRateRequest, base: str, operating: str, modes: str,
        overrides: dict[str, float],
    ) -> Breakdown:
        lambda_ref = overrides.get("lambda_ref")
        lambda_op = overrides.get("lambda_op")
        factors = {k: v for k, v in overrides.items() if k not in ("lambda_ref", "lambda_op")}
        notes = req.rate_overrides.notes if req.rate_overrides is not None else {}

        # Which fixed factors the type's model has. Custom operating has none.
        inactive: list[dict] = []
        if operating == "Custom":
            applied_factors: dict[str, float] = {}
            inactive += [{"key": k, "reason": "operating norm 'Custom' takes lambda_op directly "
                                              "and computes no factors"} for k in factors]
        else:
            model = self._model_factors(req, base, operating, modes, factors)
            applied_factors = {k: v for k, v in factors.items() if model is None or k in model}
            inactive += [{"key": k, "reason": f"{k} is not a factor of this part type under "
                                              f"operating norm {operating!r}"}
                         for k in factors if k not in applied_factors]

        try:
            breakdown = self._breakdown(req, base, operating, modes,
                                        lambda_ref=lambda_ref, fixed=applied_factors)
            calc_error = None
        except _INPUT_ERRORS as exc:
            if lambda_op is None:
                raise
            breakdown, calc_error = None, exc

        audit: dict[str, dict] = {}
        flags: list[str] = []
        if lambda_ref is not None:
            computed = self._computed_lambda_ref(req, base)
            audit["lambda_ref"] = {"value": lambda_ref, "computed": computed}
            flags.append(f"lambda_ref overridden by the user: {_fmt(lambda_ref)} FIT "
                         f"(the base norm gives {_fmt(computed)}); used as given, no "
                         f"reference conversion.")
        for key, value in applied_factors.items():
            computed = self._computed_factor(req, base, operating, modes, key, applied_factors)
            audit[key] = {"value": value, "computed": computed}
            flags.append(f"{key} overridden by the user: {_fmt(value)} (the standard gives "
                         f"{_fmt(computed)}).")

        if breakdown is None:
            # Fixed lambda_op and the formula cannot be evaluated: nothing
            # upstream is required (D16-2), so report the fixed value alone.
            breakdown = Breakdown(
                lambda_op=lambda_op,
                lambda_ref=lambda_ref if lambda_ref is not None
                else (self._computed_lambda_ref(req, base) or 0.0),
                factors={},
                theta_op=0.0,
                theta_op_method="direct",
                theta_ref=0.0,
                theta_ref_method="table",
                base_norm=base,
                operating_norm=operating,
                modes_norm=modes,
                detail={"operating": "lambda_op_override",
                        "source": "user-fixed lambda_op; the formula could not be evaluated"},
                warnings=[f"lambda_op is overridden; the calculated value is not available: {calc_error}"],
            )
            computed_op = None
        else:
            breakdown.warnings.extend(_overridden_input_warnings(
                req, (["lambda_ref"] if lambda_ref is not None else []) + list(applied_factors)))
            computed_op = override_lambda_op(breakdown, lambda_op) if lambda_op is not None else None

        if lambda_op is not None:
            audit["lambda_op"] = {"value": lambda_op, "computed": computed_op}
            flags.append(f"lambda_op overridden by the user: {_fmt(lambda_op)} FIT; it wins over "
                         f"lambda_ref x factors (calc {_fmt(computed_op)}).")

        for key, entry in audit.items():
            entry["note"] = notes.get(key)
        breakdown.flags.extend(flags)
        breakdown.overrides = audit
        breakdown.overrides_inactive = inactive
        return breakdown

    def _model_factors(self, req, base, operating, modes, factors) -> Optional[frozenset[str]]:
        """The factor keys this part type's model has under `operating`.

        Found by running the engine with every known factor fixed (and lambda_ref
        fixed): by O3 no stress input is then required, and the engine places
        exactly the factors its model has. None when even that cannot run, in
        which case every factor override is treated as applicable."""
        probe = {key: 1.0 for key in ic_scope.KNOWN_FACTOR_KEYS | set(factors)}
        try:
            return frozenset(self._breakdown(req, base, operating, modes,
                                             lambda_ref=0.0, fixed=probe).factors)
        except _INPUT_ERRORS:
            return None

    def _computed_factor(self, req, base, operating, modes, key, fixed) -> Optional[float]:
        """What the standard gives for one fixed factor, the others held fixed;
        None when its inputs are missing. An absent factor is an implicit x1
        (pi_W under continuous operation)."""
        others = {k: v for k, v in fixed.items() if k != key}
        try:
            b = self._breakdown(req, base, operating, modes, lambda_ref=0.0, fixed=others)
        except _INPUT_ERRORS:
            return None
        return b.factors.get(key, 1.0)

    def _computed_lambda_ref(self, req, base) -> Optional[float]:
        """What the base norm gives, or None when its inputs are missing."""
        try:
            return self._resolve_base(req, base).lambda_ref
        except _INPUT_ERRORS:
            return None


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
        overrides=b.overrides,
        overrides_inactive=b.overrides_inactive,
    )
