# app/services/source_presets.py
"""Suggested failure modes for an independent V / I source (feature batch
13-17, F15 P3).

WHY PRESETS AND NOT A SPLIT
    No standard tabulates failure modes or a distribution for a power supply.
    ISO 26262-5 Annex D lists the fault models of a power-supply element (under
    and over voltage, drift, oscillation, spikes), which justifies the SET of
    modes; the percentages are a starting point the user owns. So these rows are
    OFFERED in the modes view (`presets`) and never applied automatically, and
    every one carries the note "user assignment, no standard basis", like the
    existing bespoke splits.

SHAPE
    Each preset is an effective mode in the C1 shape with source "custom": the
    mode key is the mechanism key it is simulated as, `params` are the mechanism
    params (pct for the scaling mechanisms). Picking one in the editor writes a
    `custom` override.
"""

from __future__ import annotations

from typing import Any, Optional

PRESET_NOTE = "user assignment, no standard basis"

# (mechanism key, label, percent, params) per source kind, in display order.
_VOLTAGE: tuple[tuple[str, str, float, dict[str, float]], ...] = (
    ("over_voltage", "Over-voltage", 25.0, {"pct": 20.0}),
    ("under_voltage", "Under-voltage", 25.0, {"pct": -20.0}),
    ("loss_of_supply", "Loss of supply (open)", 30.0, {}),
    ("output_collapse", "Output collapsed to 0", 20.0, {}),
)
_CURRENT: tuple[tuple[str, str, float, dict[str, float]], ...] = (
    ("over_current", "Over-current", 25.0, {"pct": 20.0}),
    ("under_current", "Under-current", 25.0, {"pct": -20.0}),
    ("loss_of_supply", "Loss of supply (open)", 30.0, {}),
    ("output_collapse", "Output collapsed to 0", 20.0, {}),
)


def source_presets(source_kind: Optional[str]) -> list[dict[str, Any]]:
    """The preset modes for a source kind ("voltage" / "current"), else []."""
    table = {"voltage": _VOLTAGE, "current": _CURRENT}.get(source_kind or "")
    if table is None:
        return []
    return [{"mode": key, "label": label, "percent": pct, "lambda_mode": None,
             "source": "custom", "standard_percent": None, "simulate_as": key,
             "params": dict(params), "note": PRESET_NOTE, "description": None}
            for key, label, pct, params in table]
