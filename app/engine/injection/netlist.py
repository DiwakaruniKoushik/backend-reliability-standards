# app/engine/injection/netlist.py
"""
Netlist primitives: tokenize a SPICE deck into cards, and derive an inventory.

WHY THIS EXISTS SEPARATELY FROM services/netlist_parser.py
    That parser answers "what PARTS are in this circuit" -- refdes, family,
    value/model -- which is all the BOM needs. Injection needs something the BOM
    never did: TOPOLOGY. To short a diode you must know which two nets it sits
    between; to open pin 2 of an IC you must know what pin 2 is connected to.

    Rather than widen the BOM parser (and change a contract three UI phases
    depend on), topology is derived HERE, on demand, from the stored netlist
    text. `netlist_imports` keeps the original file, so this is always
    re-derivable and can never drift out of sync with the circuit.

SCOPE
    Top-level cards only. Components declared inside a `.subckt` body are
    deliberately invisible: a fault is injected on an instance, not on a
    definition shared by every instance of it.

PORTED FROM
    FaultLab (faultlab/parser/cards.py, inventory.py, sanitize.py,
    util/numfmt.py), which this repo's fault injection is derived from. Kept as
    a faithful port rather than a rewrite so the behaviour matches the engine
    those modules were verified against.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

# "K" (mutual inductance) is NOT topological: its tokens are inductor NAMES
# (`K1 L1 L2 1`), not nets. It must contribute zero nodes or the coupled
# inductor names leak into the node list as nets that do not exist.
_NODE_COUNT = {
    "R": 2, "C": 2, "L": 2, "D": 2, "V": 2, "I": 2,
    "Q": 3, "J": 3, "M": 4, "K": 0, "X": None,
}

# Directives that describe a SIMULATION rather than a circuit. Stripped before
# injection so the deck carries only topology and the one analysis that will run.
#
# `.tran` IS DELIBERATELY NOT IN THIS SET
#     It used to be, and the run's own tstep/tstop were written back in its
#     place. That silently discarded everything the second and later fields of
#     the user's directive carried -- above all Tmaxstep, which is the FOURTH
#     positional field (`.tran <Tstep> <Tstop> [<Tstart> [<Tmaxstep>]]`) and the
#     only one that bounds the integrator. The SECOND field is a plotting
#     increment LTspice does not step to, so the two-field line set no ceiling
#     at all and LTspice fell back to its own default of Tstop/1024.
#
#     Measured on a real LTspice 26.0.2, with the UI's old default tstop=1ms
#     (ceiling 976ns): a 5.5MHz Clapp oscillator collapsed to pp=0.000V -- a
#     flat DC line -- and a 2.25MHz Colpitts survived but reported 3.71V DC
#     against a true 11.80V. So the damage scales with how fast the circuit is
#     relative to Tstop/1024, and it is silent: LTspice exits 0 with no warning.
#     Both decks, run with their own `.tran 0 100u 0 1n`, now reproduce a direct
#     LTspice run to the sample.
#
#     The modifiers (`uic`, `startup`) were lost to the same rewrite and are
#     preserved for the same reason -- a deck that needs one must get it. They
#     are NOT the mechanism here, and adding one is not the repair: appending
#     `startup` to the regenerated line made both oscillators flatter, not
#     healthier, because the resolution ceiling is untouched by it.
#
#     So the deck's own `.tran` is now authoritative and passes through
#     untouched. Every OTHER analysis is still stripped: a campaign is a
#     transient comparison, and a stray `.ac`/`.op`/`.step` would either produce
#     a .raw this code cannot read or multiply one run into many.
_STRIP_DIRECTIVES = {
    ".ac", ".dc", ".op", ".meas", ".measure", ".save", ".print",
    ".plot", ".four", ".fourier", ".wrdata", ".probe", ".noise", ".tf",
    ".sens", ".step", ".backanno",
}
_STRIP_BARE = {"run", "quit", "shell", "wrdata", "write", "plot", "print"}


def node_count(ctype: str) -> int | None:
    """Node count for an element letter; None means variable (subcircuits)."""
    return _NODE_COUNT.get(ctype.upper(), 2)


# LTspice writes a subcircuit instance name with a SECTION SIGN (U+00A7) when it
# exports a schematic -- `X§U1`. spicelib strips it when it reads the refdes, so
# the BOM row is `XU1` while the stored netlist card is still `X§U1`. The two are
# joined by name (by_designator here, _find_card in rules.py), so both sides are
# reduced to this canonical form before comparison. It is ONLY for the join: the
# raw token is what edits the netlist text, so a fault still lands on the real
# line, and the § never leaks into an injected name (see rules.py `_safe`).
def normalize_designator(designator: str) -> str:
    """Canonical refdes for matching a BOM name to a netlist card."""
    return designator.replace("§", "")


def _strip_inline_comment(line: str) -> str:
    """Drop a trailing `;` or `$` comment, respecting quotes.

    LTspice appends pin annotations to an element line as a `;§pnba ...` comment.
    Left in, those tokens read as extra nets -- and for a subcircuit the subckt
    name lands BEFORE the comment, so subckt_name()/nodes_of() would otherwise
    take a comment word as the name and every real net after it as a pin. Mirrors
    services/netlist_parser._remove_inline_comment so the injection tokenizer and
    the BOM parser agree on where a card's tokens end.
    """
    in_single = in_double = False
    out: list[str] = []
    for ch in line:
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        if not in_single and not in_double and ch in ";$":
            break
        out.append(ch)
    return "".join(out).rstrip()


def fmt(x: float) -> str:
    """Deterministic %.9g formatting; collapses -0.0 to '0'.

    Raises on nan/inf rather than emitting a bare `nan` token, which would be a
    syntactically valid but meaningless netlist value.
    """
    if math.isnan(x) or math.isinf(x):
        raise ValueError(f"fmt: non-finite value {x!r}")
    if x == 0:
        x = 0.0
    return "%.9g" % x


#: SPICE scale prefixes, longest first so 'meg' is matched before 'm'.
#: A token is a number, then at most one prefix, then an optional unit that
#: carries no meaning here ('100nF' is 100 nano, not 100). Reading the whole
#: letter run as the key silently dropped the multiplier.
_SCALES: tuple[tuple[str, float], ...] = (
    ("meg", 1e6),
    ("mil", 25.4e-6),   # thousandth of an inch, matched before the bare 'm'
    ("f", 1e-15), ("p", 1e-12), ("n", 1e-9),
    ("u", 1e-6), ("µ", 1e-6), ("μ", 1e-6),
    ("m", 1e-3), ("k", 1e3), ("g", 1e9), ("t", 1e12),
)


def parse_value(token: str) -> float:
    """Parse a SPICE value token ('2.2k', '100nF', '1meg', '10mH') to a float.

    The unit is ignored: SPICE reads the first valid scale prefix and discards
    whatever follows, so '100nF' and '100n' are the same number.
    """
    m = re.match(r"^([-+0-9.eE]+)([a-zA-Zµμ]*)$", token.strip())
    if m is None:
        raise ValueError(f"cannot parse SPICE value token {token!r}")
    num = float(m.group(1))
    rest = m.group(2).lower()
    for prefix, scale in _SCALES:
        if rest.startswith(prefix):
            return num * scale
    return num


@dataclass
class Card:
    """One tokenized top-level element line."""

    raw: str
    designator: str
    ctype: str
    tokens: list[str]


@dataclass
class InventoryComponent:
    """A component as the NETLIST describes it -- topology, not taxonomy.

    Deliberately distinct from models.reliability_component.Component: that one
    carries the failure-rate request and breakdown. This one carries nets. They
    are joined on designator == component.name.
    """

    designator: str
    ctype: str
    nodes: list[str]
    value: str | None = None
    model: str | None = None


@dataclass
class Inventory:
    components: list[InventoryComponent] = field(default_factory=list)
    nodes: list[str] = field(default_factory=list)

    def by_designator(self, designator: str) -> InventoryComponent | None:
        """Case-insensitive lookup: SPICE is case-insensitive but a BOM row's
        `name` is free text, so `r1` must still find `R1`. Designators are also
        normalised (see normalize_designator) so a spicelib-stripped BOM name
        `XU1` finds a netlist card `X§U1`."""
        key = normalize_designator(designator).lower()
        return next(
            (c for c in self.components
             if normalize_designator(c.designator).lower() == key), None)


def strip_simulation_directives(text: str) -> tuple[str, list[str]]:
    """Remove `.control` blocks and simulation directives, keeping topology.

    Returns (netlist, removed) so the caller can report what it dropped rather
    than silently changing the user's deck.

    Only TOP-LEVEL directives are scanned. Content behind `.include`/`.lib` is
    not followed here.

    LINE 1 IS NEVER INSPECTED
        SPICE line 1 is the deck's TITLE, not a command or directive, exactly
        as parse_cards() treats it (see its own comment) -- whatever word it
        starts with is text, not an instruction. Scanning it here used to strip
        a title beginning with a word like "print" or "write" as a bare
        control command. On its own that just mis-described a title line as
        "removed"; composed with parse_cards() -- which unconditionally skips
        index 0 as the title -- it silently deleted the deck's first real
        component: parse_cards() skipped the (now-shifted) title-less line 0,
        which was actually the first component.
    """
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out: list[str] = []
    removed: list[str] = []
    control_depth = 0

    for index, raw in enumerate(lines):
        line = raw.rstrip()
        if index == 0:
            out.append(line)
            continue
        low = line.strip().lower()
        first = low.split()[0] if low else ""
        if first == ".control":
            control_depth += 1
            removed.append(f".control block: {line.strip()}")
            continue
        if first == ".endc":
            control_depth = max(0, control_depth - 1)
            continue
        if control_depth > 0:
            continue
        if first in _STRIP_DIRECTIVES:
            removed.append(f"simulation directive: {line.strip()}")
            continue
        if first in _STRIP_BARE:
            removed.append(f"control command: {line.strip()}")
            continue
        out.append(line)

    if control_depth > 0:
        removed.append("unterminated .control block (missing .endc)")
    return "\n".join(out).strip("\n") + "\n", removed


def parse_cards(netlist: str) -> list[Card]:
    """Tokenize top-level element lines.

    Skips blanks, `*` comments, `.`-directives, and everything between
    `.subckt` and `.ends` (depth-counted, so nested definitions are handled).
    `+` continuation lines append their tokens to the previous card.
    """
    cards: list[Card] = []
    depth = 0
    continuable = False

    for index, raw in enumerate(netlist.split("\n")):
        # SPICE line 1 is the TITLE, never an element. LTspice writes it as a
        # comment so this never showed there; Altium writes a bare title, which
        # tokenized into a phantom component named after the project.
        if index == 0:
            continue
        s = raw.strip()
        if not s or s.startswith("*"):
            continuable = False
            continue
        low = s.lower()
        if low.startswith(".subckt"):
            depth += 1
            continuable = False
            continue
        if low.startswith(".ends"):
            depth = max(0, depth - 1)
            continuable = False
            continue
        if s.startswith(".") or depth > 0:
            continuable = False
            continue
        if s.startswith("+"):
            if continuable and cards:
                cards[-1].tokens.extend(_strip_inline_comment(s[1:]).split())
                cards[-1].raw += "\n" + raw
            continue
        toks = _strip_inline_comment(s).split()
        if not toks:                      # the line was only an inline comment
            continuable = False
            continue
        cards.append(
            Card(raw=raw, designator=toks[0], ctype=toks[0][0].upper(), tokens=toks)
        )
        continuable = True
    return cards


def subckt_name(card: Card) -> str | None:
    """Subcircuit name of an X instance: its last non-parameter token."""
    if card.ctype != "X":
        return None
    for t in reversed(card.tokens[1:]):
        if "=" not in t:
            return t
    return None


def nodes_of(card: Card) -> list[str]:
    """The nets this card connects to, in pin order."""
    n = node_count(card.ctype)
    if n is None:
        # X: everything between the designator and the subckt name, stopping at
        # the first `key=value` (parameters always follow the subckt name).
        name = subckt_name(card)
        body = card.tokens[1:]
        if name is not None and name in body:
            body = body[: body.index(name)]
        pins: list[str] = []
        for t in body:
            if "=" in t:
                break
            pins.append(t)
        return pins
    return card.tokens[1: 1 + n]


def subckt_pin_names(netlist: str, subname: str) -> list[str]:
    """Pin NAMES from a `.subckt` definition, in declaration order.

    This is what makes semantic injection on a subcircuit possible at all: the
    taxonomy knows a part is a thyristor but not which pin is the anode, while
    the `.subckt` line names its pins. Available because the netlist is stored.
    """
    for raw in netlist.split("\n"):
        s = raw.strip()
        if not s.lower().startswith(".subckt"):
            continue
        toks = s.split()
        if len(toks) >= 2 and toks[1].lower() == subname.lower():
            return [t for t in toks[2:] if "=" not in t]
    return []


def _value_or_model(card: Card) -> tuple[str | None, str | None]:
    ct = card.ctype
    if ct == "X":
        return None, subckt_name(card)
    if ct in ("Q", "M", "J", "D"):
        pins = node_count(ct) or 0
        rest = card.tokens[1 + pins:]
        return None, next((t for t in rest if "=" not in t), None)
    rest = card.tokens[3:]
    return (rest[0] if rest else None), None


def build_inventory(netlist: str) -> Inventory:
    """Derive components and nets from a netlist. Pure; no I/O."""
    comps: list[InventoryComponent] = []
    nodes: set[str] = set()
    for card in parse_cards(netlist):
        n = nodes_of(card)
        nodes.update(n)
        value, model = _value_or_model(card)
        comps.append(
            InventoryComponent(
                designator=card.designator, ctype=card.ctype,
                nodes=n, value=value, model=model,
            )
        )
    comps.sort(key=lambda c: c.designator)
    return Inventory(components=comps, nodes=sorted(nodes))
