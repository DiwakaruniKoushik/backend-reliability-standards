# app/services/failure_modes_service.py
"""
Failure-modes service -- the MODES axis (Stage 3) of the three-norm model.

WHAT THIS OWNS
    Everything about splitting an already-computed lambda_op into named failure
    modes, and nothing else:
      - the modes-norm REGISTRY (which modes norms this build implements)
      - the decision of when a split is impossible-but-fine vs a hard error
      - translating a modes norm's output onto the Breakdown

    It is the Stage-3 counterpart of the operating-norm registry inside
    FailureRateService. Keeping it separate means failure_rate_service.py is not
    also carrying the modes concern, and "which modes norms exist" is stated in
    exactly ONE place (here) instead of duplicated between a supported-set
    constant and an if-branch.

WHY IT IS CALLED FROM FailureRateService, NOT FROM THE COMPONENT SERVICE
    A mode split apportions lambda_op, so it cannot run before the operating
    stage. It must also apply to the STATELESS /failure-rate endpoint, not just
    to persisted rows -- so it belongs inside calculate(), immediately after
    lambda_op exists, rather than further up in the persistence layer.

NO INJECTED DEPENDENCIES
    Unlike the operating norm (which needs a TaxonomyPort), a modes norm reads
    only static Annex A data, so this service is constructed with no arguments.
    FailureRateService builds one itself, exactly as it builds its operating-norm
    registry -- so wiring in deps.py is unchanged.

FAILURE POLICY (the important part)
    A missing mode split must NEVER discard a valid lambda_op. Three non-fatal
    outcomes, each recorded distinctly in modes_detail.status so the UI can tell
    them apart:
      no_modes_norm : the selected modes norm performs no split ("Custom").
      no_component  : the row has no component type (a directly-supplied
                      lambda_op, or a manual V/I source), so nothing selects a
                      table.
      no_table      : the norm ran but the standard does not tabulate this
                      component type (set by the norm, with its own flag).
    A fourth non-fatal outcome (feature 9, D4):
      needs_input   : the norm ran but a required mode-only discriminator
                      (package type, ceramic class, nominal voltage, material)
                      is missing. This is raised by the norm as
                      MissingRequiredInput at the point the requirement becomes
                      known, then caught HERE and turned into modes_detail
                      status "needs_input" plus an advisory warning: the split
                      waits for the Failure-modes step, but lambda_op is
                      unaffected and must never be discarded for it.

    Hard errors are reserved for genuinely unanswerable questions or our own
    data defects:
      - an unsupported modes norm            -> UnsupportedNorm
      - modes norm needs the environment,
        and none was supplied                -> MissingRequiredInput
"""

from __future__ import annotations

from typing import Any, Callable, Optional

from app.engine.exceptions import MissingRequiredInput, UnsupportedNorm
from app.engine.stages.modes.iec61709_failuremode import (
    compute_failure_modes, required_mode_input,
)
from app.engine.types import Breakdown
from app.models.failure_modes_view import ModeInputState, ModeRow, ModesView
from app.models.failure_rate import FailureRateRequest

#: The mode-only inputs (FailureModeInput). A missing one never blocks lambda_op (D4).
DISCRIMINATORS: tuple[str, ...] = ("package_type", "ceramic_class", "nominal_voltage_v", "material")

#: Where feature 8 keeps each one in partData (D6a). Nominal voltage is the rated voltage.
_PART_KEY = {"ceramic_class": "ceramicClass", "package_type": "packageType",
             "material": "material", "nominal_voltage_v": "ratedVoltage"}
#: The table the modes table itself accepts (D6a's read side AND the PUT
#: mode-input write side share this ONE table, so the two can never silently
#: diverge on what counts as a valid value).
ALLOWED_MODE_VALUES = {"ceramic_class": {"class1", "class2_3"}, "package_type": {"window", "fibre"},
                       "material": {"si", "gaas"}}

_STATUS_FROM_DETAIL = {"computed": "split", "no_table": "not_tabulated",
                       "no_component": "no_type", "needs_input": "needs_input",
                       "no_modes_norm": "no_split"}


def component_triple(request: dict) -> Optional[tuple[str, str, str]]:
    """The IEC 61709 triple on a stored request, or None (a source, a direct lambda_op)."""
    c = (request or {}).get("component") or {}
    cc, tech, sub = c.get("component_class"), c.get("technology"), c.get("subtype")
    return (str(cc), str(tech), str(sub)) if cc and tech and sub else None


def effective_failure_mode(request: dict, part_data: Optional[dict]) -> tuple[dict, dict]:
    """The mode-only input in effect, and where each key came from (D6a).

    A value stored on the request wins. Only the ONE key the row's type requires
    is filled from part data, and only with a value the modes table accepts.
    """
    fm = {k: v for k, v in ((request or {}).get("failure_mode") or {}).items() if v is not None}
    sources = {k: "request" for k in fm}
    triple = component_triple(request)
    key = required_mode_input(*triple) if triple else None
    if key is None or key in fm:
        return fm, sources
    f = (part_data or {}).get(_PART_KEY[key])
    if not isinstance(f, dict):
        return fm, sources
    v = f.get("value")
    if key == "nominal_voltage_v":
        ok = isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0
    else:
        ok = isinstance(v, str) and v in ALLOWED_MODE_VALUES[key]
    if ok:
        fm[key] = float(v) if key == "nominal_voltage_v" else v
        sources[key] = str(f.get("source") or "rule")
    return fm, sources


def merge_added(modes: list[dict[str, Any]], added: list[dict[str, Any]],
                lambda_op: float) -> list[dict[str, Any]]:
    """Append the user's added modes, rescaled to lambda_op, skipping any mode
    key the split already has (D7)."""
    have = {str(m.get("mode")) for m in modes}
    out = list(modes)
    for a in added or []:
        key = str(a.get("mode") or "")
        if not key or key in have:
            continue
        pct = float(a.get("percent") or 0.0)
        out.append({**a, "lambda_mode": lambda_op * pct / 100.0})
        have.add(key)
    return out


_NO_COMPONENT_FLAG = (
    "No failure-mode split: a mode split is selected by the component's type, and "
    "this row carries no component type (a directly-supplied lambda_op or a manual "
    "source). The operating failure rate is unaffected."
)


class FailureModesService:
    """Applies the selected modes norm to a computed Breakdown."""

    #: Modes norms that actually SPLIT. norm label -> the norm's entry point.
    #: Adding IEC62380 / SN29500 modes = one more entry, nothing else changes.
    _NORMS: dict[str, Callable[..., object]] = {
        "IEC61709": compute_failure_modes,
    }

    #: Norms that are valid selections but deliberately perform NO split.
    #: "Custom" means the user owns the mode breakdown outside this tool.
    _NO_SPLIT_NORMS: frozenset[str] = frozenset({"Custom"})

    def supports(self, modes_norm: str) -> bool:
        """Whether this build accepts the norm on the modes axis at all (whether
        it splits or is an explicit no-split). FailureRateService asks this
        instead of holding its own supported-set, so the fact lives in one place."""
        return modes_norm in self._NORMS or modes_norm in self._NO_SPLIT_NORMS

    def known_norms(self) -> list[str]:
        """Every accepted modes-norm label -- for error messages and tests."""
        return sorted(set(self._NORMS) | self._NO_SPLIT_NORMS)

    def attach(
        self,
        breakdown: Breakdown,
        req: FailureRateRequest,
        *,
        modes_norm: str,
    ) -> None:
        """Run the modes axis and attach its output to an already-computed
        Breakdown, in place.

        Mutating rather than returning a new Breakdown is deliberate: every
        branch of FailureRateService.calculate() (manual source, Custom
        operating, IEC61709 operating) can then share ONE call, instead of each
        rebuilding a Breakdown. `Breakdown` is a plain, non-frozen dataclass, so
        this is safe; the only consequence is that a Breakdown is briefly
        incomplete between assemble() and this call.

        Sets `modes` and `modes_detail`, and appends any advisory flags the norm
        produced (e.g. an interpretation note, or the "not tabulated" notice).
        """
        # An unsupported norm is rejected HERE, which also covers the manual-source
        # branch in calculate() -- that branch short-circuits before the norm
        # dispatch, so without this check an unwired modes norm would slip through
        # silently on manual-source rows.
        if not self.supports(modes_norm):
            raise UnsupportedNorm("modes", modes_norm)

        if modes_norm in self._NO_SPLIT_NORMS:
            breakdown.modes_detail = {
                "status": "no_modes_norm",
                "modes_norm": modes_norm,
                "reason": "the selected modes norm performs no failure-mode split",
            }
            return

        comp = req.component
        if comp is None:
            breakdown.modes_detail = {
                "status": "no_component",
                "modes_norm": modes_norm,
                "reason": (
                    "a failure-mode split is selected by component type; this "
                    "request carries none"
                ),
            }
            breakdown.flags.append(_NO_COMPONENT_FLAG)
            return

        if req.environment is None:
            raise MissingRequiredInput(
                "environment",
                f"modes_norm {modes_norm!r} requires the basic environment "
                f"(IEC 61709 Table 1: E1, E2 or E3). It is a property of the "
                f"mission, chosen once per document. It is not defaulted: Table "
                f"A.1 gives 50/50 stuck-at in E1 but 5/5/90 in E2/E3, so assuming "
                f"one would silently change every digital-IC result.",
            )

        norm = self._NORMS[modes_norm]
        fm_in = req.failure_mode
        try:
            result = norm(
                component_class=comp.component_class,
                technology=comp.technology,
                subtype=comp.subtype,
                lambda_op=breakdown.lambda_op,
                environment=req.environment,
                package_type=fm_in.package_type if fm_in else None,
                ceramic_class=fm_in.ceramic_class if fm_in else None,
                nominal_voltage_v=fm_in.nominal_voltage_v if fm_in else None,
                material=fm_in.material if fm_in else None,
            )
        except MissingRequiredInput as exc:
            # Feature 9, D4: lambda_op does not use a mode-only input, so its
            # absence leaves the row visibly unsplit instead of blocking lambda.
            if exc.field_name not in DISCRIMINATORS:
                raise
            breakdown.modes = []
            breakdown.modes_detail = {
                "status": "needs_input", "input": exc.field_name,
                "modes_norm": modes_norm,
                "component": [comp.component_class, comp.technology, comp.subtype],
                "environment": req.environment, "reason": exc.reason,
            }
            breakdown.warnings.append(
                f"No failure-mode split yet: {exc.reason} λ_op is unaffected; "
                "set it on the Failure-modes step.")
            return

        breakdown.modes = list(result.modes)
        breakdown.modes_detail = {**result.detail, "modes_norm": modes_norm}
        breakdown.flags.extend(result.flags)

    def view(self, comp: dict[str, Any], *, environment: Optional[str],
             modes_norm: str) -> ModesView:
        """One row's modes for the Failure-modes step (feature 9, D2)."""
        request = comp.get("request") or {}
        computed = comp.get("status") == "computed" and bool(comp.get("breakdown"))
        added_rows = [m for m in (comp.get("addedModes") or []) if m.get("mode")]
        added_keys = {str(m["mode"]) for m in added_rows}
        head = dict(component_id=str(comp.get("id", "")), name=comp.get("name") or "",
                    value_model=comp.get("valueModel"), order=int(comp.get("order") or 0),
                    computed=computed, mapping_confirmed=bool(comp.get("mappingConfirmed")))
        triple = component_triple(request)
        fm, sources = effective_failure_mode(request, comp.get("partData"))
        key = required_mode_input(*triple) if triple else None
        mode_input = (ModeInputState(key=key, value=fm.get(key), source=sources.get(key))
                      if key else None)

        if modes_norm in self._NO_SPLIT_NORMS or not self.supports(modes_norm):
            bd = comp.get("breakdown") or {}
            return ModesView(**head, status="no_split",
                             lambda_op=float(bd["lambda_op"]) if computed else None,
                             reason="this document's modes standard performs no split")

        if computed:
            bd = comp["breakdown"]
            detail = bd.get("modes_detail") or {}
            rows = [ModeRow(mode=str(m["mode"]), label=str(m.get("label") or m["mode"]),
                            percent=float(m.get("percent") or 0.0),
                            lambda_mode=float(m.get("lambda_mode") or 0.0),
                            added=str(m["mode"]) in added_keys)
                    for m in (bd.get("modes") or [])]
            tabulated = [r for r in rows if not r.added]
            status = _STATUS_FROM_DETAIL.get(detail.get("status"),
                                             "split" if tabulated else "not_tabulated")
            return ModesView(**head, status=status, lambda_op=float(bd.get("lambda_op") or 0.0),
                             modes=rows, mode_group=detail.get("mode_group"),
                             mode_input=mode_input, reason=detail.get("reason"))

        extra = [ModeRow(mode=str(m["mode"]), label=str(m.get("label") or m["mode"]),
                         percent=float(m.get("percent") or 0.0), lambda_mode=None, added=True)
                 for m in added_rows]
        if triple is None:
            return ModesView(**head, status="no_type", modes=extra,
                             reason="a split is selected by the component type; this row has none")
        if environment is None:
            return ModesView(**head, status="no_split", modes=extra,
                             reason="the document has no environment (IEC 61709 Table 1)")
        try:
            res = compute_failure_modes(
                component_class=triple[0], technology=triple[1], subtype=triple[2],
                lambda_op=0.0, environment=environment,
                **{k: fm.get(k) for k in DISCRIMINATORS})
        except MissingRequiredInput as exc:
            if exc.field_name not in DISCRIMINATORS:
                raise
            return ModesView(**head, status="needs_input", modes=extra,
                             mode_input=mode_input, reason=exc.reason)
        rows = [ModeRow(mode=m.mode, label=m.label, percent=m.percent, lambda_mode=None)
                for m in res.modes]
        have = {r.mode for r in rows}
        return ModesView(**head, status="split" if res.modes else "not_tabulated",
                         modes=rows + [a for a in extra if a.mode not in have],
                         mode_group=res.detail.get("mode_group"), mode_input=mode_input,
                         reason=res.detail.get("reason"))

    def resplit(self, breakdown: dict[str, Any], failure_mode: dict[str, Any], *,
                environment: Optional[str], modes_norm: str,
                component: Optional[tuple[str, str, str]],
                added: list[dict[str, Any]]) -> dict[str, Any]:
        """Re-split a computed row's STORED lambda_op after its mode input changed
        (D5). No operating recompute. Added modes are kept, rescaled."""
        out = dict(breakdown)
        lam = float(out.get("lambda_op") or 0.0)
        warnings = [w for w in (out.get("warnings") or []) if "Failure-modes step" not in w]
        modes: list[dict[str, Any]] = []
        detail: dict[str, Any] = dict(out.get("modes_detail") or {})
        if component is not None and self.supports(modes_norm) and modes_norm not in self._NO_SPLIT_NORMS:
            try:
                res = compute_failure_modes(
                    component_class=component[0], technology=component[1], subtype=component[2],
                    lambda_op=lam, environment=environment,
                    **{k: failure_mode.get(k) for k in DISCRIMINATORS})
                modes = [{"mode": m.mode, "label": m.label, "percent": m.percent,
                          "lambda_mode": m.lambda_mode} for m in res.modes]
                detail = {**res.detail, "modes_norm": modes_norm}
            except MissingRequiredInput as exc:
                if exc.field_name not in DISCRIMINATORS:
                    raise
                detail = {"status": "needs_input", "input": exc.field_name,
                          "modes_norm": modes_norm, "reason": exc.reason}
                warnings.append(f"No failure-mode split yet: {exc.reason} λ_op is unaffected; "
                                "set it on the Failure-modes step.")
        out["modes"] = merge_added(modes, added, lam)
        out["modes_detail"] = detail
        out["warnings"] = warnings
        return out