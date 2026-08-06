# app/engine/injection/__init__.py
"""
Fault injection: IEC 61709 failure modes -> faulted SPICE netlists.

Stage 4 of the engine, and the first stage that is not a calculation. Stages 1-3
turn a component into a failure rate and split it into named modes; this turns
one of those named modes into a circuit you can actually simulate.

It follows the same rules as the rest of `app/engine`: pure functions, no I/O,
no framework. `apply_fault(netlist, spec) -> netlist` needs no database and no
simulator, so the whole layer is testable on its own.

WHAT IT READS, AND WHAT IT NEVER WRITES
    Reads `breakdown.modes[].mode`, `breakdown.modes_detail["mode_group"]` and
    `component.name`. Writes nothing back. Adding fault injection does not change
    a single failure-rate number.

WHERE TOPOLOGY COMES FROM
    The stored netlist (`netlist_imports`), parsed on demand -- not from the
    component rows. Nothing is duplicated, so nothing can drift out of sync with
    the circuit.
"""

from app.engine.injection.netlist import (
    Inventory,
    InventoryComponent,
    build_inventory,
    strip_simulation_directives,
    subckt_pin_names,
)
from app.engine.injection.recipes import (
    MECHANISMS,
    Mechanism,
    injectable_modes,
    is_injectable,
    mechanism,
)
from app.engine.injection.rules import InjectionError, InjectionSpec, apply_fault

__all__ = [
    "Inventory",
    "InventoryComponent",
    "build_inventory",
    "strip_simulation_directives",
    "subckt_pin_names",
    "MECHANISMS",
    "Mechanism",
    "mechanism",
    "is_injectable",
    "injectable_modes",
    "InjectionSpec",
    "InjectionError",
    "apply_fault",
]
