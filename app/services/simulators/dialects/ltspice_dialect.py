# app/services/simulators/dialects/ltspice_dialect.py
"""LTspice-flavoured SPICE.

Nothing here is new behaviour: it is the handling that was already spread across
ltspice.py and the injection engine, named as a dialect so a second one can
differ without either branching on a simulator name.
"""
from __future__ import annotations

import re

from app.engine.injection import strip_simulation_directives
from app.engine.injection.netlist import normalize_designator
from app.services.simulators.ltspice import prepare_deck

#: Markers only LTspice writes. `.backanno` is emitted into every netlist it
#: exports; the section sign appears in subcircuit instance names.
_MARKERS = (
    (re.compile(r"^\s*\.backanno\b", re.I | re.M), 3),
    (re.compile(r"§"), 2),
    (re.compile(r"^\*\s*[A-Za-z]:\\.*\.asc\s*$", re.M), 2),
)

#: Markers that mean this is NOT an LTspice deck, however LTspice-ish it looks.
_FOREIGN = re.compile(r"MixedSimGenerated|=PLOT\(", re.I)


class LTspiceDialect:
    name = "ltspice"

    def detect(self, netlist: str) -> int:
        if _FOREIGN.search(netlist):
            return 0
        return sum(w for pat, w in _MARKERS if pat.search(netlist))

    def normalize(self, netlist: str) -> str:
        """Already the dialect every parser here was written against."""
        return netlist

    def to_schematic(self, card_name: str) -> str:
        return normalize_designator(card_name)

    def to_card(self, schematic_name: str, netlist: str) -> str:
        """No doubled letter in this dialect -- `§`-stripping is symmetric, and
        `Inventory.by_designator` / `rules._find_card` already normalize both
        sides before comparing. So this is a no-op in effect: today's LTspice
        behaviour must not move. `netlist` is unused -- kept only to satisfy
        the shared Dialect contract, which resolves against the real cards for
        dialects (Altium) where that verification is not optional.
        """
        del netlist
        return normalize_designator(schematic_name)

    def request_outputs(self, netlist: str, signals) -> str:
        return prepare_deck(netlist, signals)

    def strip_analyses(self, netlist: str) -> tuple[str, list[str]]:
        return strip_simulation_directives(netlist)

    def op_point_names(self, kind, card, pin_labels, pin_names_known):
        """Feature 10: LTspice .save names. Power is computed from v*i (no power
        wave). A subcircuit pin current is written only with save-all (spec 2),
        as Ix(card:pin), so it is never a .save request."""
        cur = {"two": {"a": f"I({card})"},
               "bjt": {"c": f"Ic({card})", "b": f"Ib({card})"},
               "fet": {"d": f"Id({card})"}}.get(kind)
        if cur is None:   # ic
            cur = ({lab: f"Ix({card.lower()}:{lab})" for lab in pin_labels}
                   if pin_names_known else {})
            return {"requests": [], "currents": cur, "power": None}
        return {"requests": list(cur.values()), "currents": cur, "power": None}
