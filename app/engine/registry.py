# app/engine/registry.py
"""
Family plugin registry -- the ONE place that maps a taxonomy row's `family`
tag to the plugin module that computes it.

WHY THIS EXISTS (and why it is the only dispatch source of truth)
    The operating stage (stages/operating/iec61709.py) is family-BLIND: it
    resolves a taxonomy row, reads row["family"], looks the plugin up here, and
    calls plugin.build_conditions(...) then plugin.evaluate(...). It never names
    a family. So "what families exist" is answered in exactly one place -- this
    dict -- and nowhere else. Adding a family (#3..12: capacitor, resistor,
    inductor, ...) is ONE new entry here plus that family's plugin module and
    its tagged taxonomy rows. No edit to the stage, core, service, or any other
    plugin.

THE PLUGIN CONTRACT (structural, not inherited)
    A "plugin" here is a MODULE exposing two module-level functions:
        build_conditions(row, *, theta_op, theta_ref, u_op, u_op_over_u_rat,
                         rated_junction_temp) -> <family>Conditions
        evaluate(conditions) -> FamilyResult
    ic.py and discrete_semi.py both satisfy this. The signature of
    build_conditions is UNIFORM across families (the stage passes the full
    operating-input set; each family reads only what it needs) -- see the note
    in ic.build_conditions / discrete_semi.build_conditions.

FAIL LOUD ON AN UNKNOWN / MISSING FAMILY
    get_plugin() raises TaxonomyMiss-adjacent KeyError semantics via a clear
    error rather than defaulting. There is deliberately NO default family: an
    untagged or mis-tagged row is a data defect and must fail loudly, exactly
    like every other "never guess" boundary in this engine (unresolved triple,
    unknown constant_set, unrecognised voltage_spec kind). A silent default to
    "ic" would let a capacitor row compute as an IC -- the one place a data slip
    becomes a wrong NUMBER instead of an error.
"""

from __future__ import annotations

from types import ModuleType

from app.engine.families import switch
from app.engine.exceptions import MissingRequiredInput
from app.engine.families import capacitor, connector, discrete_semi, electrical_connection, energy_device, ic, inductor, lamp, microwave, optoelectronic, other_passive, relay, resistor

# family tag -> plugin module. The ONLY dispatch table. One line per family.
_REGISTRY: dict[str, ModuleType] = {
    "ic": ic,
    "discrete_semi": discrete_semi,
    "optoelectronic": optoelectronic,
    "capacitor": capacitor,
    "resistor": resistor,
    "inductor": inductor,
    "microwave": microwave,
    "other_passive": other_passive,
    "energy_device": energy_device,
    "electrical_connection": electrical_connection,
    "connector": connector,
    "relay": relay,
    "switch": switch,
    "lamp": lamp,
}


def get_plugin(family: str) -> ModuleType:
    """Resolve a row's `family` tag to its plugin module.

    Raises MissingRequiredInput (mapped to 422 upstream) if the family is
    unknown -- a data defect, never a guess. We reuse MissingRequiredInput
    rather than add a new exception type because, from the caller's view, it is
    the same class of failure the plugins already raise on a bad row field: the
    resolved row carries something the engine cannot act on.
    """
    plugin = _REGISTRY.get(family)
    if plugin is None:
        raise MissingRequiredInput(
            "family",
            f"unknown component family {family!r}; expected one of "
            f"{sorted(_REGISTRY)}. A taxonomy row's 'family' tag must name a "
            f"registered plugin; families are never inferred.",
        )
    return plugin


def known_families() -> list[str]:
    """Every registered family tag -- for the golden-suite guard that asserts
    every taxonomy row's `family` resolves to a plugin."""
    return sorted(_REGISTRY)