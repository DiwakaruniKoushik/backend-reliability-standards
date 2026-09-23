"""
SN 29500-4:2004-03 base-failure-rate norm (Stage 1), spec section 5B.

lambda_ref is a pure lookup by the SN triple, with one rule: resistor networks
are rated PER ELEMENT, so lambda_ref = tabulated x element_count. The reference
conditions (theta_1, its basis, U_ref/U_max) are returned with the rate, so a
different operating standard can reconcile against them (spec D19).
"""

from __future__ import annotations

from typing import Optional

from app.engine.data import sn29500 as sn
from app.engine.exceptions import MissingRequiredInput
from app.engine.types import BaseRate, ReferenceConditions


class SN29500BaseNorm:
    def reference_rate(
        self,
        *,
        component_class: str,
        technology: str,
        subtype: str,
        element_count: Optional[int] = None,
    ) -> BaseRate:
        key = (component_class, technology, subtype)
        row = sn.base_row(key)
        if row is None:
            raise MissingRequiredInput(
                "base_component",
                f"no SN 29500 base failure rate for (class={component_class!r}, "
                f"technology={technology!r}, subtype={subtype!r}). Base rates are "
                f"never inferred.",
            )

        flags: list[str] = []
        warnings: list[str] = []
        detail: dict = {
            "standard": "SN29500",
            "edition": row.edition,
            "type": list(key),
            "label": row.label,
            "lambda_tabulated": row.lambda_ref,
        }
        lam = row.lambda_ref
        if row.per_element:
            if element_count is None or element_count < 1:
                raise MissingRequiredInput(
                    "element_count",
                    f"{row.label} is rated PER RESISTOR ELEMENT (SN 29500-4 Table 2); "
                    f"the number of elements (>= 1) is required and is not defaulted.",
                )
            lam = row.lambda_ref * element_count
            detail["element_count"] = element_count
            flags.append(
                f"Base failure rate {row.lambda_ref} FIT per element x {element_count} "
                f"elements = {lam} FIT ({row.label}, {row.edition})."
            )
        else:
            if element_count is not None:
                warnings.append(
                    f"element_count ({element_count}) ignored: {row.label} is not "
                    f"rated per element."
                )
            flags.append(f"Base failure rate {lam} FIT from {row.edition} ({row.label}).")

        if row.theta_1 is None:
            flags.append(
                f"{row.edition} states no reference temperature for this type; "
                f"its failure rate has no temperature dependence."
            )

        if row.bracketed:
            flags.append(
                "SN 29500 marks this rate as based on little operating experience "
                "(bracketed value)."
            )
        if row.notes:
            flags.extend(row.notes)

        return BaseRate(
            lambda_ref=lam,
            reference=ReferenceConditions(
                theta_ref=row.theta_1,
                theta_basis=row.theta_basis,
                u_ref_ratio=row.u_ref_over_u_max,
            ),
            flags=flags,
            detail=detail,
            warnings=warnings,
        )
