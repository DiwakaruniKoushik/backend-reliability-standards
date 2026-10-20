"""Per-part operating-point probes from the netlist inventory (feature 10, D2/D3/D5).

Generic by card letter: nothing here knows a part's type. The backfill policy
(backfill_policy.py) decides later which measured quantity a type needs.
"""
from __future__ import annotations

from app.engine.injection.netlist import build_inventory, subckt_pin_names
from app.models.operating_point import OpProbe

_POS = {"vcc", "vdd", "v+", "vs+", "vcc1", "avdd", "dvdd", "vin", "in", "vbat"}
_NEG = {"gnd", "vss", "vee", "v-", "vs-", "agnd", "dgnd", "0"}


def _named_pair(labels: list[str]) -> list[str] | None:
    pos = next((l for l in labels if l in _POS), None)
    neg = next((l for l in labels if l in _NEG), None)
    return [pos, neg] if pos and neg else None


def build_probes(netlist: str, dialect, namer=None) -> tuple[list[OpProbe], bool]:
    """Probes for every top-level card this module knows how to measure.

    `dialect` reads the deck (card -> schematic name). `namer` spells the
    request and wave names; it defaults to the dialect's own, which is right
    when the dialect's native simulator runs the deck. An engine that executes
    ANOTHER tool's dialect (ngspice runs Altium decks) cannot read that tool's
    spellings, so it passes its own `op_point_names` here (F18).
    """
    op_point_names = namer or dialect.op_point_names
    probes: list[OpProbe] = []
    save_all = False
    for comp in build_inventory(netlist).components:
        letter = (comp.ctype or "").upper()
        card = comp.designator
        ref = dialect.to_schematic(card)
        n = comp.nodes
        def add(kind: str, nodes: dict[str, str], known: bool = False, supply=None) -> None:
            spelled = op_point_names(kind, card, list(nodes), known)
            probes.append(OpProbe(ref=ref, card=card, kind=kind, nodes=nodes,
                                  currents=spelled["currents"], power=spelled["power"],
                                  requests=spelled["requests"], supply=supply, pin_names_known=known))

        if letter in ("R", "C", "L", "D") and len(n) == 2:
            add("two", {"a": n[0], "b": n[1]})
        elif letter == "Q" and len(n) >= 3:
            add("bjt", {"c": n[0], "b": n[1], "e": n[2]})
        elif letter in ("M", "J") and len(n) >= 3:
            add("fet", {"d": n[0], "g": n[1], "s": n[2]})
        elif letter == "X" and n:
            names = subckt_pin_names(netlist, comp.model) if comp.model else []
            known = bool(names) and len(names) == len(n)
            labels = [x.lower() for x in names] if known else [f"p{i + 1}" for i in range(len(n))]
            add("ic", dict(zip(labels, n)), known, _named_pair(labels) if known else None)
    # LTspice's save-all flag (D3). An engine with its own names ignores it.
    save_all = namer is None and any(p.kind == "ic" and p.currents for p in probes)
    return probes, save_all
