# app/models/mode_contract.py
"""The effective-failure-mode contract (feature batch 13-17, contract C1).

WHY THIS MODULE EXISTS
    One entry of `breakdown.modes` now carries two different things that used
    to be the same string: the mode's IDENTITY (`mode`, the key FMEDA rows,
    simulation runs and overrides link up on) and the MECHANISM used to inject
    it (`simulate_as`). A user can remap a standard mode ("No output" simulated
    as `open_circuit`) or add a custom mode with no mechanism at all, so every
    reader that used `mode` for both now has to ask for each separately.

    Rows stored before this batch do not carry `source`, `simulate_as` or
    `params`. The helpers below are the single place that decides what such a
    row means, so the planner, the injector, the FMEDA sync and the modes view
    cannot each invent a slightly different fallback.

READ RAW DICTS, NOT THE PYDANTIC MODEL
    `simulate_as` distinguishes "key absent" (legacy row: use the default) from
    "present and null" (the user chose not to simulate this mode). Validating a
    mode through `FailureModeOut` fills the default and loses that distinction,
    so callers pass the stored dict to `mode_simulate_as`.
"""

from __future__ import annotations

import secrets
from typing import Any, Literal, Mapping, Optional, Union

#: Where an effective mode came from. "standard": the standard's own row,
#: untouched. "edited": a standard row the user changed (percent, label,
#: mechanism, params or note). "custom": a mode the user added.
ModeSource = Literal["standard", "edited", "custom"]

#: The sources whose identity key is a standard's mode key, so their default
#: mechanism is that key itself.
STANDARD_SOURCES: frozenset[str] = frozenset({"standard", "edited"})

#: Prefix of a server-generated custom mode key. Legacy custom modes added
#: before this batch keep their old key (their name), so a key without this
#: prefix is not proof that a mode is standard: use `mode_source`.
CUSTOM_KEY_PREFIX = "cm_"

#: A mode's mechanism params: a number, or a list of numbers for a sweep.
ModeParams = dict[str, Union[float, list[float]]]


def new_custom_key() -> str:
    """A fresh custom-mode identity key: "cm_" + 8 lowercase hex characters."""
    return CUSTOM_KEY_PREFIX + secrets.token_hex(4)


def mode_source(m: Mapping[str, Any]) -> ModeSource:
    """The mode's source, reading legacy rows.

    A stored `source` wins. A row without one was written before this batch:
    the old Add-failure-mode endpoint marked its modes with a truthy `custom`
    flag, and everything else came from the standard.
    """
    source = m.get("source")
    if source:
        return source
    if m.get("custom"):
        return "custom"
    return "standard"


def mode_simulate_as(m: Mapping[str, Any]) -> Optional[str]:
    """The mechanism key used to inject this mode, or None (not simulated).

    A present `simulate_as` key is the answer even when it is None: that is
    the user saying "do not simulate this mode". Without the key the default
    applies: a standard or edited mode is injected as its own key, a custom
    mode is not simulated.
    """
    if "simulate_as" in m:
        return m["simulate_as"]
    if mode_source(m) in STANDARD_SOURCES:
        return m.get("mode")
    return None


def mode_params(m: Mapping[str, Any]) -> ModeParams:
    """The mode's own mechanism params. {} means "use the mechanism defaults"."""
    return m.get("params") or {}
