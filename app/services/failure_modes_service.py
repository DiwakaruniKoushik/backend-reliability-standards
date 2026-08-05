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
    Hard errors are reserved for genuinely unanswerable questions or our own
    data defects:
      - an unsupported modes norm            -> UnsupportedNorm
      - modes norm needs the environment,
        and none was supplied                -> MissingRequiredInput
      - a required mode-only discriminator
        is missing (package type, ceramic
        class, nominal voltage, material)    -> MissingRequiredInput, raised by
                                                the norm at the point the
                                                requirement becomes known
"""

from __future__ import annotations

from typing import Callable

from app.engine.exceptions import MissingRequiredInput, UnsupportedNorm
from app.engine.stages.modes.iec61709_failuremode import compute_failure_modes
from app.engine.types import Breakdown
from app.models.failure_rate import FailureRateRequest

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

        breakdown.modes = list(result.modes)
        breakdown.modes_detail = {**result.detail, "modes_norm": modes_norm}
        breakdown.flags.extend(result.flags)