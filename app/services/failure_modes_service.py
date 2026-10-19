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

THE USER'S OVERLAY (feature batch 13-17, F13)
    `attach` produces the STANDARD split only; it also serves the stateless
    /failure-rate endpoint, which has no component and so no overrides. The
    user's edits, removals and custom modes are applied on top by the component
    service at every stored compute, by `resplit`, and by `view` for drafts
    (app/services/mode_overrides.py). `view` reads a computed row's stored
    effective modes as they are, so the editor shows exactly what the planner
    and the FMEDA sheet use.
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
from app.models.mode_contract import mode_params, mode_simulate_as, mode_source
from app.models.reliability_component import ModeOverride
from app.services.mode_overrides import (
    apply_overrides, effective_overrides, legacy_added_to_overrides, overlay_breakdown,
)
from app.services.source_presets import source_presets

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


def _mode_row(m: dict[str, Any], *, lambda_known: bool,
              custom_keys: frozenset[str] = frozenset()) -> ModeRow:
    """One effective mode (C1 dict) as a view row (C4).

    `custom_keys` marks a legacy stored mode as custom: a mode the feature-9
    Add failure mode endpoint merged into a breakdown carries no `source`, and
    sometimes not even its `custom` flag, but its key is on the envelope.
    """
    key = str(m["mode"])
    source = m.get("source") or ("custom" if key in custom_keys else mode_source(m))
    pct = float(m.get("percent") or 0.0)
    std_pct = m.get("standard_percent")
    if std_pct is None and source == "standard":
        std_pct = pct   # a legacy standard row is the standard's own value
    return ModeRow(
        mode=key, label=str(m.get("label") or key), percent=pct,
        lambda_mode=float(m.get("lambda_mode") or 0.0) if lambda_known else None,
        added=source == "custom", source=source,
        standard_percent=None if source == "custom" else std_pct,
        simulate_as=mode_simulate_as(m), params=dict(mode_params(m)),
        note=m.get("note"), description=m.get("description") or None)


def _removed_row(r: dict[str, Any]) -> ModeRow:
    """A removed standard mode, listed so the editor can restore it (C4)."""
    pct = float(r.get("standard_percent") or 0.0)
    return ModeRow(mode=str(r["mode"]), label=str(r.get("label") or r["mode"]), percent=pct,
                   lambda_mode=None, source="standard", standard_percent=pct,
                   simulate_as=None, note=r.get("note"), removed=True)


def _orphaned(overrides: list[dict[str, Any]], standard_keys: set[str]) -> list[dict[str, Any]]:
    """Edit/remove overrides whose key the current standard split lacks, and
    custom overrides whose key collides with a standard key (C4). Same rule as
    mode_overrides.apply_overrides, applied to a stored breakdown."""
    out: list[dict[str, Any]] = []
    for o in overrides:
        key, kind = str(o.get("mode") or ""), o.get("kind")
        if kind in ("edit", "remove") and key not in standard_keys:
            out.append({"mode": key, "kind": kind,
                        "reason": f"the current standard split has no mode {key!r}"})
        elif kind == "custom" and key in standard_keys:
            out.append({"mode": key, "kind": kind,
                        "reason": f"the standard split already has a mode {key!r}"})
    return out


def _stored_standard_split(breakdown: dict[str, Any],
                           overrides: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The standard split a stored breakdown was built from: its standard and
    edited modes at their standard percent, plus the removed ones. A mode a
    custom override names is the user's, not the standard's."""
    custom = {str(o.get("mode")) for o in overrides if o.get("kind") == "custom"}
    out: list[dict[str, Any]] = []
    for m in breakdown.get("modes") or []:
        key = str(m.get("mode"))
        if key in custom or mode_source(m) not in ("standard", "edited"):
            continue
        pct = m.get("standard_percent")
        out.append({"mode": key, "label": str(m.get("label") or key),
                    "percent": float(m.get("percent") if pct is None else pct)})
    for r in (breakdown.get("modes_detail") or {}).get("removed") or []:
        out.append({"mode": str(r["mode"]), "label": str(r.get("label") or r["mode"]),
                    "percent": float(r.get("standard_percent") or 0.0)})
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
             modes_norm: str, analysis_mode: str = "simulation") -> ModesView:
        """One row's modes for the Failure-modes step (feature 9, D2), with the
        user's overlay applied (feature batch 13-17, C4).

        A computed row shows its STORED effective modes: the overlay was applied
        when the row was computed (or when its overrides last changed), and the
        stored list is what the planner and the FMEDA sheet read, so the editor
        shows exactly that. A draft applies the overlay to the split its type
        gives, with no lambda.

        D4a: under the Custom modes norm, for a row with no type, an untabulated
        type, a missing mode input or a source, the standard split is empty and
        the overlay is the whole list. The status still says why there is no
        standard split.
        """
        request = comp.get("request") or {}
        computed = comp.get("status") == "computed" and bool(comp.get("breakdown"))
        overrides = effective_overrides(comp)
        kind = request.get("source_kind")
        source_kind = kind if kind in ("voltage", "current") else None
        head = dict(
            component_id=str(comp.get("id", "")), name=comp.get("name") or "",
            value_model=comp.get("valueModel"), order=int(comp.get("order") or 0),
            computed=computed, mapping_confirmed=bool(comp.get("mappingConfirmed")),
            overrides=[ModeOverride.model_validate(o) for o in overrides],
            is_source=source_kind is not None, source_kind=source_kind,
            # D15-1: null on a source row means "external"; shown resolved.
            source_scope=(comp.get("sourceScope") or "external") if source_kind else None,
            presets=[ModeRow.model_validate({**p, "added": True})
                     for p in source_presets(source_kind)],
            analysis_mode=analysis_mode if analysis_mode in ("simulation", "standards")
            else "simulation",
        )
        triple = component_triple(request)
        fm, sources = effective_failure_mode(request, comp.get("partData"))
        key = required_mode_input(*triple) if triple else None
        mode_input = (ModeInputState(key=key, value=fm.get(key), source=sources.get(key))
                      if key else None)
        no_split_norm = modes_norm in self._NO_SPLIT_NORMS or not self.supports(modes_norm)
        no_split_reason = "this document's modes standard performs no split"

        if computed:
            bd = comp["breakdown"]
            detail = bd.get("modes_detail") or {}
            custom_keys = frozenset(str(o["mode"]) for o in overrides if o.get("kind") == "custom")
            rows = [_mode_row(m, lambda_known=True, custom_keys=custom_keys)
                    for m in (bd.get("modes") or [])]
            removed = [_removed_row(r) for r in (detail.get("removed") or [])]
            std_keys = {r.mode for r in rows if r.source != "custom"} | {r.mode for r in removed}
            lam = float(bd.get("lambda_op") or 0.0)
            if no_split_norm:
                return self._view(head, status="no_split", lambda_op=lam, rows=rows,
                                  orphaned=_orphaned(overrides, std_keys), reason=no_split_reason)
            tabulated = [r for r in rows if r.source != "custom"] + removed
            status = _STATUS_FROM_DETAIL.get(detail.get("status"),
                                             "split" if tabulated else "not_tabulated")
            return self._view(head, status=status, lambda_op=lam, rows=rows + removed,
                              orphaned=_orphaned(overrides, std_keys),
                              mode_group=detail.get("mode_group"), mode_input=mode_input,
                              reason=detail.get("reason"))

        standard: list[dict[str, Any]] = []
        mode_group: Optional[str] = None
        if no_split_norm:
            status, reason, mode_input = "no_split", no_split_reason, None
        elif triple is None:
            status, reason = "no_type", "a split is selected by the component type; this row has none"
        elif environment is None:
            status, reason = "no_split", "the document has no environment (IEC 61709 Table 1)"
        else:
            try:
                res = compute_failure_modes(
                    component_class=triple[0], technology=triple[1], subtype=triple[2],
                    lambda_op=0.0, environment=environment,
                    **{k: fm.get(k) for k in DISCRIMINATORS})
            except MissingRequiredInput as exc:
                if exc.field_name not in DISCRIMINATORS:
                    raise
                status, reason = "needs_input", exc.reason
            else:
                standard = [{"mode": m.mode, "label": m.label, "percent": m.percent,
                             "lambda_mode": 0.0} for m in res.modes]
                status = "split" if res.modes else "not_tabulated"
                reason, mode_group = res.detail.get("reason"), res.detail.get("mode_group")
        modes, removed, orphaned = apply_overrides(standard, overrides, 0.0)
        rows = ([_mode_row(m, lambda_known=False) for m in modes]
                + [_removed_row(r) for r in removed])
        return self._view(head, status=status, lambda_op=None, rows=rows, orphaned=orphaned,
                          mode_group=mode_group, mode_input=mode_input, reason=reason)

    @staticmethod
    def _view(head: dict[str, Any], *, status: str, lambda_op: Optional[float],
              rows: list[ModeRow], orphaned: list[dict[str, Any]],
              mode_group: Optional[str] = None, mode_input: Optional[ModeInputState] = None,
              reason: Optional[str] = None) -> ModesView:
        return ModesView(**head, status=status, lambda_op=lambda_op, modes=rows,
                         sum_percent=sum(r.percent for r in rows if not r.removed),
                         orphaned=orphaned, mode_group=mode_group, mode_input=mode_input,
                         reason=reason)

    def resplit(self, breakdown: dict[str, Any], failure_mode: dict[str, Any], *,
                environment: Optional[str], modes_norm: str,
                component: Optional[tuple[str, str, str]],
                overrides: Optional[list[dict[str, Any]]] = None,
                added: Optional[list[dict[str, Any]]] = None) -> dict[str, Any]:
        """Re-split a computed row's STORED lambda_op (D5): after its mode input
        changed, or after its mode overrides changed (feature batch 13-17). No
        operating recompute.

        `overrides` are the effective overrides (mode_overrides.effective_
        overrides); `added` is the legacy feature-9 list, converted the same way
        for callers that still hold one. The standard split is recomputed from
        the type and the overlay applied on top, so an override the user just
        removed really disappears instead of surviving in the stored modes.

        A row with no split to recompute (no type, or a modes norm that does not
        split) keeps its STORED standard modes as the split. The engine never
        gives such a row standard modes, so normally that is []; but a row
        stored by an older path (a document written before it recorded its
        modes norm, say) may carry them, and an overlay edit must never silently
        drop them.
        """
        overrides = list(overrides or [])
        named = {str(o.get("mode")) for o in overrides}
        overrides += [o for o in legacy_added_to_overrides(added or []) if o["mode"] not in named]
        out = dict(breakdown)
        lam = float(out.get("lambda_op") or 0.0)
        warnings = [w for w in (out.get("warnings") or []) if "Failure-modes step" not in w]
        modes: list[dict[str, Any]] = []
        detail: dict[str, Any] = dict(out.get("modes_detail") or {})
        if (component is None or not self.supports(modes_norm)
                or modes_norm in self._NO_SPLIT_NORMS):
            modes = _stored_standard_split(out, overrides)
        else:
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
        out["modes"] = modes
        out["modes_detail"] = detail
        out["warnings"] = warnings
        return overlay_breakdown(out, overrides)