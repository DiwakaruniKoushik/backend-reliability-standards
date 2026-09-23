"""
SN 29500-4:2004-03 (passive components) as loaded, validated data.

The tables live in the YAML files beside this module, transcribed from the
standard (spec Appendices A-C). This module loads them, runs the CROSS-FILE
checks no single parser can make, and exposes lookups. Import fails loudly on
any defect, so a transcription slip can never become a wrong number.
"""

from __future__ import annotations

from pathlib import Path
from typing import Mapping, Optional

from app.engine.standard_data import (
    BaseRateRow,
    PivotMapping,
    StandardDataError,
    StressModels,
    Triple,
    TypeModel,
    VoltageAbsoluteGroup,
    VoltageRatioGroup,
    load_yaml,
    merge_base_rates,
    parse_base_rates,
    parse_pivot_mapping,
    parse_stress_models,
)

_DIR = Path(__file__).parent

EDITIONS = {
    "2": "SN 29500-2:2010-09",
    "3": "SN 29500-3:2009-06",
    "4": "SN 29500-4:2004-03",
}

# One base-rate file per SN 29500 part. Tasks 21 and 22 append Part 3 (discrete
# semiconductors) and Part 2 (ICs) here; only Part 4 (passives) exists so far.
_PART_FILES: tuple[tuple[str, str], ...] = (
    ("4", "base_rates_part4.yaml"),
)

BASE_RATES: dict[Triple, BaseRateRow] = merge_base_rates(
    [parse_base_rates(load_yaml(_DIR / filename)) for _part, filename in _PART_FILES]
)
STRESS: StressModels = parse_stress_models(load_yaml(_DIR / "stress_models.yaml"))
PIVOT: dict[Triple, PivotMapping] = parse_pivot_mapping(load_yaml(_DIR / "pivot_mapping.yaml"))


def base_row(key: Triple) -> Optional[BaseRateRow]:
    return BASE_RATES.get(tuple(key))


def type_model(key: Triple) -> Optional[TypeModel]:
    return STRESS.types.get(tuple(key))


def pivot(key: Triple) -> Optional[PivotMapping]:
    return PIVOT.get(tuple(key))


def all_keys() -> list[Triple]:
    return list(BASE_RATES)


def cross_validate(
    base_rates: Mapping[Triple, BaseRateRow],
    stress: StressModels,
    pivot_map: Mapping[Triple, PivotMapping],
    taxonomy: Mapping,
) -> None:
    """Invariants that span files. Pure, so tests can feed it broken copies."""
    keys = set(base_rates)
    if set(stress.types) != keys or set(pivot_map) != keys:
        raise StandardDataError(
            "SN 29500 keys differ between files: "
            f"base-only {sorted(keys - set(stress.types))}, "
            f"stress-only {sorted(set(stress.types) - keys)}, "
            f"pivot mismatch {sorted(keys ^ set(pivot_map))}"
        )
    for key, row in base_rates.items():
        model = stress.types[key]
        if (model.pi_T is None) != (row.theta_1 is None):
            raise StandardDataError(
                f"{key}: a type has a pi_T model exactly when it has a theta_1 "
                f"(pi_T={model.pi_T!r}, theta_1={row.theta_1!r})"
            )
        if model.pi_U is not None:
            group = stress.pi_U[model.pi_U]
            if isinstance(group, VoltageRatioGroup):
                if row.u_ref_over_u_max != group.u_ref_over_u_max:
                    raise StandardDataError(
                        f"{key}: U_ref/U_max in Table 1 ({row.u_ref_over_u_max}) differs "
                        f"from its Table 5 group {model.pi_U!r} ({group.u_ref_over_u_max})"
                    )
            elif isinstance(group, VoltageAbsoluteGroup):
                if row.u_ref_over_u_max is not None:
                    raise StandardDataError(
                        f"{key}: has U_ref/U_max in Table 1 but its pi_U group "
                        f"{model.pi_U!r} is voltage_absolute (U_ref is a volts value, "
                        f"not a ratio)"
                    )
            else:
                raise StandardDataError(f"{key}: unknown pi_U group type {group!r}")
        elif row.u_ref_over_u_max is not None:
            raise StandardDataError(f"{key}: has U_ref/U_max in Table 1 but no pi_U model")
    for key, m in pivot_map.items():
        for target in (m.maps_to, *m.alternatives):
            trow = taxonomy.get(target)
            if trow is None or trow.get("deprecated"):
                raise StandardDataError(
                    f"{key}: pivot target {target} is not a selectable IEC 61709 leaf"
                )


def _check() -> None:
    from app.engine.taxonomy import _TAXONOMY
    cross_validate(BASE_RATES, STRESS, PIVOT, _TAXONOMY)


_check()
