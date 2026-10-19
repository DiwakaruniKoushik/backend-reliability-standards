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
from typing import Optional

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
# independent sources (feature 15)
# --------------------------------------------------------------------------
#
# A source's LEVELS are scaled and its TIMES are left alone, so "+20 %" on a
# PULSE(0 5 1u ...) supply gives PULSE(0 6 1u ...): the same edges at a higher
# rail. Only the spans that carry levels are rewritten; everything else on the
# card (an AC small-signal spec, LTspice's Rser=, Cpar=) passes through as
# written, because those are not what "the supply is damaged" changes.

#: waveform function -> indices of its LEVEL arguments (None = every odd index,
#: PWL's (time, value) pairs).
_SOURCE_LEVELS: dict[str, Optional[tuple[int, ...]]] = {
    "PULSE": (0, 1),   # V1 V2 TD TR TF PW PER
    "SIN": (0, 1),     # VO VA FREQ TD THETA PHASE
    "SINE": (0, 1),    # LTspice spelling of SIN
    "EXP": (0, 1),     # V1 V2 TD1 TAU1 TD2 TAU2
    "SFFM": (0, 1),    # VO VA FC MDI FS
    "PWL": None,       # t1 v1 t2 v2 ...
}
_SOURCE_FUNC = re.compile(r"(?i)\b(PULSE|SINE|SIN|EXP|SFFM|PWL)\s*\(([^()]*)\)")
_DC_VALUE = re.compile(r"(?i)\bDC\s+(\S+)")


def _scaled_level(token: str, factor: float, designator: str) -> str:
    """One level argument multiplied by `factor`. A `{param}` expression is
    scaled symbolically, so a deck driven by .param keeps working in LTspice
    and ngspice; anything else that is not a number is refused by name."""
    t = token.strip()
    if t.startswith("{") and t.endswith("}"):
        return "{(" + t[1:-1] + ")*" + fmt(factor) + "}"
    try:
        return fmt(parse_value(t) * factor)
    except ValueError as exc:
        raise InjectionError(
            f"{designator}: cannot scale the source level {t!r} -- it is neither "
            "a number nor a {{parameter}} expression") from exc


def _scale_source_text(rest: str, factor: float, designator: str) -> str:
    """The text after a source card's two nodes, with every level scaled."""
    scaled_any = False

    def scale_func(m: re.Match) -> str:
        nonlocal scaled_any
        name, inner = m.group(1).upper(), m.group(2)
        args = [a for a in re.split(r"[\s,]+", inner.strip()) if a]
        levels = _SOURCE_LEVELS[name]
        idx = (range(1, len(args), 2) if levels is None
               else [i for i in levels if i < len(args)])
        for i in idx:
            args[i] = _scaled_level(args[i], factor, designator)
            scaled_any = True
        return f"{m.group(1)}({' '.join(args)})"

    out = _SOURCE_FUNC.sub(scale_func, rest)
    if re.search(r"(?i)\bPWL\s*\(\s*file\s*=", rest):
        raise InjectionError(
            f"{designator}: a PWL source read from a file cannot be scaled here")

    def scale_dc(m: re.Match) -> str:
        nonlocal scaled_any
        scaled_any = True
        return "DC " + _scaled_level(m.group(1), factor, designator)

    out = _DC_VALUE.sub(scale_dc, out, count=1)

    # A bare leading value ("V1 a b 5", Altium's "VV+ N4 0 5 AC 0 0") is the
    # DC level when no DC keyword or waveform came first.
    head = out.split(None, 1)
    if head and not scaled_any:
        first = head[0]
        if first.upper() not in ("AC", "DC") and not _SOURCE_FUNC.match(first + "()"):
            try:
                is_level = first.startswith("{") or parse_value(first) is not None
            except ValueError:
                is_level = False
            if is_level:
                rest_tail = head[1] if len(head) > 1 else ""
                out = _scaled_level(first, factor, designator) + (
                    " " + rest_tail if rest_tail else "")
                scaled_any = True

    if not scaled_any:
        raise InjectionError(
            f"{designator}: no DC value or waveform level found to change on "
            f"{rest.strip()!r}")
    return out


def _require_source(card: Card, applies_to: str, mode: str) -> None:
    allowed = {
        recipes.APPLIES_VOLTAGE_SOURCE: ("V",),
        recipes.APPLIES_CURRENT_SOURCE: ("I",),
        recipes.APPLIES_SOURCE: ("V", "I"),
    }.get(applies_to)
    if allowed is not None and card.ctype not in allowed:
        kind = {"V": "a voltage source", "I": "a current source"}
        need = " or ".join(kind[c] for c in allowed)
        raise InjectionError(
            f"{mode!r} applies to {need}; {card.designator} is not one")


def _rewrite_source(netlist: str, card: Card, factor: float) -> str:
    toks = card.tokens
    if len(toks) < 4:
        raise InjectionError(f"{card.designator} has no value to change")
    rest = " ".join(toks[3:])
    new_rest = _scale_source_text(rest, factor, card.designator)
    new_line = " ".join(toks[:3] + [new_rest])
    # A long PWL is often wrapped onto `+` continuation lines, which the card
    # already absorbed: replace the card's whole raw block so no stale
    # continuation is left behind to append the old levels again.
    if "\n" in card.raw and card.raw in netlist:
        return netlist.replace(card.raw, new_line, 1)
    return _replace_line(netlist, card.designator, new_line)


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
    _require_source(card, mech.applies_to, spec.mode)

    if mech.rule == recipes.RULE_SOURCE_SCALE:
        return _rewrite_source(netlist, card, 1.0 + float(params["pct"]) / 100.0)

    if mech.rule == recipes.RULE_SOURCE_SET_ZERO:
        return _rewrite_source(netlist, card, 0.0)

    if mech.rule == recipes.RULE_SOURCE_DISCONNECT:
        if card.ctype == "I":
            return _rewrite_source(netlist, card, 0.0)
        return _open_terminal(netlist, card, 0, nodes[0])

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
