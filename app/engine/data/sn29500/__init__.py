"""
SN 29500-4:2004-03 (passive components) as loaded, validated data.

The tables live in the YAML files beside this module and are transcribed from
the standard (spec Appendices A-C). This module only loads them, runs the
cross-file checks, and exposes lookups. Import fails loudly on any defect.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from app.engine.standard_data import BaseRateRow, Triple, load_yaml, parse_base_rates

_DIR = Path(__file__).parent

EDITION, BASE_RATES = parse_base_rates(load_yaml(_DIR / "base_rates.yaml"))


def base_row(key: Triple) -> Optional[BaseRateRow]:
    return BASE_RATES.get(tuple(key))


def all_keys() -> list[Triple]:
    return list(BASE_RATES)
