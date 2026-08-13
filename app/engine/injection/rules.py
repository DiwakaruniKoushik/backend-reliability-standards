# app/engine/injection/rules.py
"""
Turn one failure mode into one faulted netlist.

PURE. No I/O, no database, no simulator. `apply_fault(netlist, spec) -> netlist`
is a total function of its inputs, which is what lets the whole injection layer
be tested without LTspice installed.

DESIGN NOTES worth keeping (each of these was a bug once)

  Stuck-at uses an ideal ZERO-VOLT SOURCE, not a small resistor to the rail.
      A resistor does not hold the node -- the driver keeps pulling against it
      and the result settles wherever the two balance, which is not what "stuck"
      means. It also puts a huge conductance into the MNA matrix, which is where
      non-convergence comes from. A 0 V source is an ideal short with a built-in
      ammeter: the net stops being a free variable and the current needed to hold
      it becomes the solved unknown.

  Stuck-at holds the NET, unless the net is already hard-driven.
      Forcing a net that already carries a voltage source puts two ideal sources
      in parallel at different values, which is singular. Physically the upstream
      driver still owns that net and what is stuck is the part's CONNECTION to
      it, so the pin is isolated first and the device side is held.

  Open circuit renames the pin and bridges 1 G, rather than deleting the device.
      Deleting it would remove its junction capacitance too. A lifted bond wire
      does not do that, and in a transimpedance stage that capacitance sets the
      noise gain.

  Model drift CLONES the model, preserving type and untouched parameters.
      Emitting a bare `D(IS=...)` would silently drop everything else the
      original model declared, and get the device type wrong for anything that
      is not a diode.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.engine.injection import recipes
from app.engine.injection.netlist import (
    Card,
    fmt,
    node_count,
    nodes_of,
    normalize_designator,
    parse_cards,
    parse_value,
)

R_SHORT = 1e-3
R_OPEN = 1e9

#: SPICE defaults for diode parameters we scale that may be absent from a model.
_DIODE_DEFAULTS = {"IS": 1e-14, "N": 1.0, "RS": 0.0}


class InjectionError(Exception):
    """A fault that cannot be applied to this netlist.

    Raised rather than returning the netlist unchanged: an un-injected fault
    that silently produced an identical deck would simulate as "not detected",
    which is a wrong answer rather than a missing one.
    """


@dataclass(frozen=True)
class InjectionSpec:
    """One fault to inject.

    designator : the netlist refdes to act on (joined from component.name)
    mode       : IEC 61709 mode key, e.g. "open_circuit"
    mode_group : Annex A group from breakdown.modes_detail, selects pin roles
    pin        : pin index, for per-pin modes (stuck-at); None otherwise
    supply_net : the Ucc net, required by fixed_to_1
    params     : mechanism parameters (ohms, pct, severity)
    """

    designator: str
    mode: str
    mode_group: str = ""
    pin: int | None = None
    supply_net: str | None = None
    params: dict[str, float] = field(default_factory=dict)

    def label(self) -> str:
        p = ",".join(f"{k}={v:g}" for k, v in sorted(self.params.items()))
        pin = f"pin{self.pin}_" if self.pin is not None else ""
        return f"{self.designator}:{pin}{self.mode}" + (f"[{p}]" if p else "")


# --------------------------------------------------------------------------
# netlist edits
# --------------------------------------------------------------------------

def _find_card(cards: list[Card], designator: str) -> Card:
    # Normalised match so a fault the plan stored under the BOM name `XU1` finds
    # the netlist card `X§U1` (see netlist.normalize_designator). The RAW card is
    # returned, so every downstream edit still targets the real netlist line.
    key = normalize_designator(designator).lower()
    card = next(
        (c for c in cards if normalize_designator(c.designator).lower() == key),
        None)
    if card is None:
        raise InjectionError(
            f"no netlist element named {designator!r}. The component row and the "
            "stored netlist have diverged -- most likely the row was renamed "
            "after import."
        )
    return card


def _replace_line(netlist: str, designator: str, new_line: str) -> str:
    low = designator.lower()
    out = []
    for line in netlist.split("\n"):
        head = line.strip().split()[:1]
        if head and head[0].lower() == low:
            out.append(new_line)
        else:
            out.append(line)
    return "\n".join(out)


def _insert_before_end(netlist: str, line: str) -> str:
    out, done = [], False
    for l in netlist.split("\n"):
        if not done and l.strip().lower() == ".end":
            out.append(line)
            done = True
        out.append(l)
    if not done:
        out.append(line)
    return "\n".join(out)


def _value_index(card: Card) -> int:
    """Index of the value token.

    For `R1 a b 10k` that is 3, but for `I1 a b DC 10u` token 3 is the literal
    `DC`. Assuming position 3 corrupts every source card.
    """
    for i in range(3, len(card.tokens)):
        t = card.tokens[i]
        if t.lower() in ("dc", "ac"):
            continue
        if any(ch.isdigit() for ch in t):
            return i
    raise InjectionError(
        f"cannot locate a value token on {card.designator!r}: {card.raw.strip()!r}"
    )


def _set_value(netlist: str, card: Card, value: float) -> str:
    toks = card.tokens[:]
    toks[_value_index(card)] = fmt(value)
    return _replace_line(netlist, card.designator, " ".join(toks))


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_]", "_", name)


# Injected element and node names embed the designator. It is _safe()'d so a
# section sign (or any non-alphanumeric) in the raw refdes -- e.g. LTspice's
# `X§U1` -- becomes `X_U1` in the fresh names, never a stray § in the deck. The
# _replace_line calls below still use the RAW card.designator, because that is
# what matches the actual netlist line being edited.
def _add_parallel_r(netlist: str, card: Card, n1: str, n2: str, ohms: float) -> str:
    return _insert_before_end(
        netlist, f"Rflt_{_safe(card.designator)} {n1} {n2} {fmt(ohms)}"
    )


def _open_terminal(netlist: str, card: Card, index: int, node: str) -> str:
    new_node = f"{_safe(card.designator)}_pin{index}_open"
    toks = card.tokens[:]
    toks[1 + index] = new_node
    net = _replace_line(netlist, card.designator, " ".join(toks))
    return _insert_before_end(
        net, f"Rflt_{_safe(card.designator)} {node} {new_node} {fmt(R_OPEN)}"
    )


def _force_node(netlist: str, cards: list[Card], card: Card,
                index: int, node: str, ref_net: str) -> str:
    if node == ref_net:
        raise InjectionError(
            f"pin {index} of {card.designator} is already net {node!r}; holding "
            "it there is a self-loop and means nothing"
        )
    driven = any(c.ctype == "V" and node in nodes_of(c) for c in cards)
    if not driven:
        name = f"Vflt_{_safe(card.designator)}_{_safe(node)}"
        return _insert_before_end(netlist, f"{name} {node} {ref_net} DC 0")

    # Net is hard-driven: isolate the pin and hold the DEVICE side (see module
    # docstring). Forcing the net itself would be singular.
    stuck = f"{_safe(card.designator)}_pin{index}_stuck"
    toks = card.tokens[:]
    toks[1 + index] = stuck
    net = _replace_line(netlist, card.designator, " ".join(toks))
    return _insert_before_end(
        net, f"Vflt_{_safe(card.designator)}_{_safe(stuck)} {stuck} {ref_net} DC 0"
    )


def _model_name(card: Card) -> str:
    pins = node_count(card.ctype) or 0
    for t in card.tokens[1 + pins:]:
        if "=" not in t:
            return t
    raise InjectionError(f"no model name on card {card.designator!r}")


def _find_model(netlist: str, name: str) -> tuple[str, dict[str, str]]:
    lines = netlist.split("\n")
    for i, raw in enumerate(lines):
        s = raw.strip()
        if not s.lower().startswith(".model"):
            continue
        parts = s.split(None, 2)
        if len(parts) < 3 or parts[1].lower() != name.lower():
            continue
        body = parts[2]
        j = i + 1
        while j < len(lines) and lines[j].strip().startswith("+"):
            body += " " + lines[j].strip()[1:]
            j += 1
        m = re.match(r"^\s*([A-Za-z_]\w*)\s*\((.*)\)\s*$", body, re.S)
        if m is None:
            bare = re.match(r"^\s*([A-Za-z_]\w*)\s*$", body)
            if bare:
                return bare.group(1), {}
            raise InjectionError(f"cannot parse .model for {name!r}: {body!r}")
        params = {
            k.upper(): v
            for k, v in re.findall(r"([A-Za-z_]\w*)\s*=\s*(\S+)", m.group(2))
        }
        return m.group(1), params
    raise InjectionError(
        f"no .model card for {name!r}. It probably comes from an unresolved "
        ".include/.lib, whose parameters cannot be degraded."
    )


def _model_scale(netlist: str, card: Card, scale: dict[str, float]) -> str:
    model = _model_name(card)
    mtype, params = _find_model(netlist, model)
    merged = dict(params)
    for key, mult in scale.items():
        k = key.upper()
        cur = merged.get(k)
        base = parse_value(cur) if cur is not None else _DIODE_DEFAULTS.get(k, 0.0)
        merged[k] = fmt(base * mult)

    clone_name = f"{model}_flt"
    body = " ".join(f"{k}={v}" for k, v in merged.items())
    toks = card.tokens[:]
    toks[toks.index(model)] = clone_name
    net = _replace_line(netlist, card.designator, " ".join(toks))
    return _insert_before_end(net, f".model {clone_name} {mtype}({body})")


def _forward_drift_scale(severity: float) -> dict[str, float]:
    """Multipliers for forward degradation at 0..1 severity.

    Raising IS and lowering N shift the I-V curve left -- the same current now
    needs less voltage, which is what forward degradation does.
    """
    s = max(0.0, min(1.0, severity))
    return {"IS": 10.0 ** (4.0 * s), "N": 1.0 - 0.3 * s, "RS": 1.0 - 0.9 * s}


# --------------------------------------------------------------------------
# dispatch
# --------------------------------------------------------------------------

def apply_fault(netlist: str, spec: InjectionSpec) -> str:
    """Return `netlist` with `spec` injected. Raises InjectionError if it cannot."""
    mech = recipes.mechanism(spec.mode)
    if mech.rule is None:
        raise InjectionError(
            f"failure mode {spec.mode!r} has no circuit representation: {mech.reason}"
        )

    cards = parse_cards(netlist)
    card = _find_card(cards, spec.designator)
    nodes = nodes_of(card)
    if not nodes:
        raise InjectionError(
            f"{spec.designator} contributes no nets, so there is nothing to fault"
        )

    params = {**mech.params, **spec.params}

    if mech.rule == recipes.RULE_FORCE_NODE:
        if spec.pin is None:
            raise InjectionError(f"{spec.mode!r} is per-pin but no pin was given")
        if spec.pin >= len(nodes):
            raise InjectionError(
                f"{spec.designator} has {len(nodes)} pins; pin {spec.pin} requested"
            )
        ref = "0"
        if mech.needs_supply_net:
            if not spec.supply_net:
                raise InjectionError(
                    f"{spec.mode!r} needs the supply net, which is not set for "
                    "this document"
                )
            ref = spec.supply_net
        return _force_node(netlist, cards, card, spec.pin, nodes[spec.pin], ref)

    if mech.rule == recipes.RULE_OPEN_TERMINAL:
        idx = spec.pin if spec.pin is not None else recipes.pin_role_index(
            spec.mode_group, "anode", 0)
        if idx >= len(nodes):
            raise InjectionError(
                f"{spec.designator} has {len(nodes)} pins; pin {idx} requested")
        return _open_terminal(netlist, card, idx, nodes[idx])

    if mech.rule == recipes.RULE_SHORT_PINS:
        a = recipes.pin_role_index(spec.mode_group, "anode", 0)
        k = recipes.pin_role_index(spec.mode_group, "cathode", 1)
        if max(a, k) >= len(nodes):
            raise InjectionError(
                f"{spec.designator} has {len(nodes)} pins; cannot short {a}-{k}")
        return _add_parallel_r(netlist, card, nodes[a], nodes[k], R_SHORT)

    if mech.rule == recipes.RULE_PARALLEL_R:
        a = recipes.pin_role_index(spec.mode_group, "anode", 0)
        k = recipes.pin_role_index(spec.mode_group, "cathode", 1)
        if max(a, k) >= len(nodes):
            raise InjectionError(
                f"{spec.designator} has {len(nodes)} pins; cannot bridge {a}-{k}")
        return _add_parallel_r(netlist, card, nodes[a], nodes[k],
                               float(params["ohms"]))

    if mech.rule == recipes.RULE_VALUE_DRIFT:
        try:
            base = parse_value(card.tokens[_value_index(card)])
        except (InjectionError, ValueError) as exc:
            raise InjectionError(
                f"{spec.designator} has no driftable numeric value: {exc}") from exc
        return _set_value(netlist, card, base * (1.0 + float(params["pct"]) / 100.0))

    if mech.rule == recipes.RULE_DIODE_FORWARD_DRIFT:
        return _model_scale(netlist, card,
                            _forward_drift_scale(float(params["severity"])))

    raise InjectionError(f"no implementation for rule {mech.rule!r}")
