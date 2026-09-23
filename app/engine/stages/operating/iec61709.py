# app/engine/stages/operating/iec61709.py
"""
IEC 61709:2017 operating-failure-rate norm (Stage 2).

This is one implementation of the operating-norm role; SN29500 / MIL-HDBK /
IEC 62380 operating norms would be sibling classes with the same shape, and
deps.py selects one by the request's operating_norm selector. It owns the
TaxonomyPort (the thing that needs the taxonomy) and is responsible for
everything row-dependent: lookup, theta_ref resolution, family dispatch, and
handing the family's result to core for assembly.

THETA_REF == WHERE LAMBDA_REF IS DEFINED
    pi_T is a ratio that equals 1 at theta_op == theta_ref, and
    lambda = lambda_ref * pi_T. So theta_ref is, by definition, the temperature
    at which lambda_ref is defined. The request's theta_ref CHOICE therefore
    fully specifies it:
      - table  -> theta_ref = the type's Table 5-9 value
      - custom -> theta_ref = ref_ambient + p_ref * r_th_amb (user's own
                  reference conditions; flagged as departing from the 40 C basis)
    There is no separate "lambda_ref reference temperature" input in Phase 1 --
    it would be a second knob on the same quantity. When real base norms
    (SN29500, ...) arrive they emit their OWN reference temperature with the
    rate, and THAT is where ReferenceConditionMismatch becomes reachable.

FAMILY DISPATCH
    In Phase 1 the taxonomy contains only IC rows, so any triple that RESOLVES
    is an IC -> we call ic.evaluate directly. When the taxonomy gains other
    families, the marked dispatch point below becomes a lookup
    component_class -> (conditions builder, plugin). core and the service do
    not change.
"""

from __future__ import annotations

from typing import Optional

from app.engine.core import assemble
from app.engine.exceptions import (
    MissingRequiredInput,
    ReferenceConditionMismatch,  # noqa: F401  (latent seam; see docstring)
    TaxonomyMiss,
)
from app.engine.ports import TaxonomyPort
from app.engine.registry import get_plugin
from app.engine.types import Breakdown, OperatingInputs, ThetaOpMethod, ThetaRefMethod

class IEC61709OperatingNorm:
    """Operating norm = IEC 61709. Injected with a TaxonomyPort by deps.py."""

    def __init__(self, taxonomy: TaxonomyPort):
        self._taxonomy = taxonomy

    def compute(
        self,
        *,
        # component identity (typed triple)
        component_class: str,
        technology: str,
        subtype: str,
        # base-stage output (Phase 1 Custom base: user-supplied rate, defined at
        # the theta_ref chosen below)
        lambda_ref: float,
        # operating temperature -- already collapsed to a float by the service
        theta_op: float,
        theta_op_method: ThetaOpMethod,
        # reference temperature CHOICE (table uses the row; custom uses these)
        theta_ref_method: ThetaRefMethod,
        ref_ambient: Optional[float] = None,
        p_ref: Optional[float] = None,
        r_th_amb_ref: Optional[float] = None,
        # inductor_ref theta_ref (Eq 31): theta_ref = 40 + 0.5*P_rat*R_th
        ind_p_rat: Optional[float] = None,
        ind_r_th: Optional[float] = None,
        # voltage inputs (IC-specific; the family plugin decides which it needs)
        u_op: Optional[float] = None,
        u_op_over_u_rat: Optional[float] = None,
        # current input (opto LED/IRED-specific; the plugin decides need)
        i_op_over_i_rat: Optional[float] = None,
        # optional rated-junction-temp check
        rated_junction_temp: Optional[float] = None,
        # relay-specific compound input block (relay family only)
        relay: Optional[dict] = None,
        switch: Optional[dict] = None,
        # norm labels for the audit record
        base_norm: str = "Custom",
        operating_norm: str = "IEC61709",
        modes_norm: str = "None",
    ) -> Breakdown:
        stage_flags: list[str] = []
        stage_warnings: list[str] = []

        # 1. Taxonomy lookup. A miss is a hard error -- triples are never guessed.
        row = self._taxonomy.lookup(component_class, technology, subtype)
        if row is None:
            raise TaxonomyMiss(component_class, technology, subtype)

        # 2. Resolve theta_ref (== where lambda_ref is defined).
        # 2. Resolve theta_ref (== where lambda_ref is defined).
        if theta_ref_method == "table":
            table_theta_ref = row["theta_ref"]
            if table_theta_ref is None:
                # The "consult manufacturer" leaf (Table 19 specialized/custom
                # power semis) has no tabulated theta_ref. A "table" choice on
                # it is unsatisfiable -- the user must supply custom reference
                # conditions (theta_ref_method="custom"). Fail loudly, never
                # fabricate a value.
                raise MissingRequiredInput(
                    "theta_ref",
                    f"the component type "
                    f"({component_class}/{technology}/{subtype}) has no "
                    f"tabulated reference temperature (the standard defers to "
                    f"the manufacturer). Supply custom reference conditions "
                    f"(theta_ref method 'custom') instead of 'table'.",
                )
            theta_ref = float(table_theta_ref)
        elif theta_ref_method == "inductor_ref":
            # Eq 31: theta_ref = 40 + 0.5*P_rat*R_th_amb. The 0.5 (reference
            # power ratio, Table 44) and 40 C ambient basis are FIXED for
            # inductors -- the user supplies only P_rat and R_th, so the 0.5
            # cannot be entered wrong (it is intrinsic to the method).
            if ind_p_rat is None or ind_r_th is None:
                raise MissingRequiredInput(
                    "p_rat/r_th_amb",
                    "inductor_ref theta_ref requires rated power (P_rat) and "
                    "thermal resistance (R_th_amb).",
                )
            _delta_t_ref = 0.5 * ind_p_rat * ind_r_th
            theta_ref = 40.0 + _delta_t_ref
            stage_flags.append(
                f"theta_ref computed per Eq 31 (40 + 0.5*{ind_p_rat}*{ind_r_th} "
                f"= {theta_ref} C); reference power ratio 0.5 and 40 C basis "
                f"fixed for inductors (table value {row['theta_ref']} C)."
            )
        else:  # "custom"
            if ref_ambient is None or p_ref is None or r_th_amb_ref is None:
                raise MissingRequiredInput(
                    "ref_ambient/p_ref/r_th_amb",
                    "custom theta_ref requires reference ambient, reference "
                    "power dissipation, and thermal resistance.",
                )
            theta_ref = ref_ambient + p_ref * r_th_amb_ref
            stage_warnings.append(
                f"theta_ref supplied as custom reference conditions "
                f"({ref_ambient} + {p_ref}*{r_th_amb_ref} = {theta_ref} C); "
                f"departs from the tabulated 40 C ambient basis "
                f"(table value {row['theta_ref']} C)."
            )

        # 3. Base -> operating handshake (a). Phase 1: Custom base means
        #    lambda_ref IS the rate at the theta_ref just resolved (the user's
        #    own choice), so no reconciliation is possible or needed. When a
        #    base norm emits its own reference temperature that disagrees with
        #    theta_ref and cannot be renormalised, raise ReferenceConditionMismatch
        #    HERE. (Unreachable in Phase 1 by construction.)

        # 4. FAMILY DISPATCH POINT. Phase 1 taxonomy is IC-only => resolved row
        #    is an IC. Flatten row facts (choice 1) + resolved conditions into
        #    the IC family's self-contained conditions (choice b), then evaluate.
        # 4. FAMILY DISPATCH. Resolve the row's family to its plugin, build that
        #    family's self-contained conditions from the row + resolved operating
        #    inputs, then evaluate. The stage is family-BLIND here: it names no
        #    family and knows no family's physics -- it hands the full operating
        #    input set to build_conditions() (each family reads only what it
        #    needs) and calls evaluate(). Adding a family touches only the
        #    registry and that family's plugin, never this line. An unknown/
        #    missing family tag raises (MissingRequiredInput -> 422), never a
        #    silent default.
        plugin = get_plugin(row["family"])
        ctx = OperatingInputs(
            theta_op=theta_op,
            theta_ref=theta_ref,
            u_op=u_op,
            u_op_over_u_rat=u_op_over_u_rat,
            i_op_over_i_rat=i_op_over_i_rat,
            rated_junction_temp=rated_junction_temp,
            relay=relay,
            switch=switch,
        )
        conditions = plugin.build_conditions(row, ctx)
        family_result = plugin.evaluate(conditions)

        # 5. Assemble the family-blind Breakdown (lambda_ref * prod(factors)).
        return assemble(
            lambda_ref=lambda_ref,
            family_result=family_result,
            theta_op=theta_op,
            theta_op_method=theta_op_method,
            theta_ref=theta_ref,
            theta_ref_method=theta_ref_method,
            base_norm=base_norm,
            operating_norm=operating_norm,
            modes_norm=modes_norm,
            extra_flags=stage_flags,
            extra_warnings=stage_warnings,
        )