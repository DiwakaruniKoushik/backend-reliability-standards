# app/services/pin_targets.py
"""Which pins a failure mode is expanded to, and which nets are supply rails.

ONE RULE, TWO CALLERS
    The fault planner (FaultPlanService) and the FMEDA sheet both ask "which
    pins does this mode apply to?". They must get the same answer, or a sheet
    row would have no fault behind it and a fault no row. So the answer lives
    here, once (feature 11, D4).

RAILS COME FROM THE CIRCUIT (feature 11, D7)
    A net is a supply rail if it is ground, is held by an independent DC voltage
    source to a rail (repeatedly, so a source stacked on a rail is a rail too),
    is the document's supply net, or carries a common rail name. A source with a
    waveform (PULSE, SIN, PWL, EXP, SFFM) or an AC-only source is a stimulus,
    not a rail. Names alone missed real netlists: the PMIC example's op-amp
    supplies are the nets N4 (+5 V) and N5 (-5 V).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from app.engine.injection import mechanism
from app.engine.injection.netlist import Card, parse_value
from app.engine.injection.recipes import PIN_ROLES, RULE_OPEN_TERMINAL

#: Rail names recognised even with no source behind them (voltage unknown).
_GROUND_NAMES = {"0", "gnd", "agnd", "dgnd", "pgnd"}
_SUPPLY_NAMES = {"vcc", "vdd", "vee", "vss", "vbat"}
_WAVEFORMS = ("PULSE", "SIN", "PWL", "EXP", "SFFM", "AM", "FM")


@dataclass(frozen=True)
class PinTarget:
    """One pin of a part: its index in the card's node order, and its net."""

    pin: int
    net: str


def _dc_volts(card: Card) -> Optional[float]:
    """The DC value of an independent voltage source, or None if it has a
    waveform or no DC value (an AC-only source)."""
    rest = card.tokens[3:]
    if any(t.upper().startswith(_WAVEFORMS) for t in rest):
        return None
    if not rest:
        return None
    token = rest[1] if rest[0].upper() == "DC" and len(rest) > 1 else rest[0]
    try:
        return parse_value(token)
    except ValueError:
        return None


def supply_rails(cards: list[Card], supply_net: Optional[str] = None) -> dict[str, Optional[float]]:
    """Every rail net (lower-cased) -> its DC voltage, or None when it is a rail
    by name or setting only."""
    rails: dict[str, Optional[float]] = {"0": 0.0}
    sources = [(c.tokens[1].lower(), c.tokens[2].lower(), v) for c in cards
               if c.ctype == "V" and len(c.tokens) >= 4
               and (v := _dc_volts(c)) is not None]
    changed = True
    while changed:
        changed = False
        for plus, minus, volts in sources:
            if rails.get(minus) is not None and plus not in rails:
                rails[plus] = rails[minus] + volts
                changed = True
            elif rails.get(plus) is not None and minus not in rails:
                rails[minus] = rails[plus] - volts
                changed = True
    for name in _GROUND_NAMES:
        rails.setdefault(name, 0.0)
    for name in _SUPPLY_NAMES:
        rails.setdefault(name, None)
    if supply_net:
        rails.setdefault(supply_net.lower(), None)
    return rails


def positive_rail(nets: list[str], rails: dict[str, Optional[float]]) -> Optional[str]:
    """The highest positive known-voltage rail among `nets` (as written), or
    None. Stuck at 1 means "stuck at the part's own supply" (feature 11, D8)."""
    best: tuple[float, str] | None = None
    for net in nets:
        volts = rails.get(net.lower())
        if volts is not None and volts > 0 and (best is None or volts > best[0]):
            best = (volts, net)
    return best[1] if best else None


def pin_targets(mode: str, element, mode_group: str,
                rails: dict[str, Optional[float]]) -> Optional[list[PinTarget]]:
    """The pins `mode` is expanded to on `element`, or None when the mode stays
    one part-level fault. An empty list means a per-pin mode with no pin left
    (every pin is a rail); the caller keeps its λ as an exclusion."""
    mech = mechanism(mode)
    if mech.per_pin:
        return [PinTarget(i, n) for i, n in enumerate(element.nodes)
                if n.lower() not in rails]
    if (mech.rule == RULE_OPEN_TERMINAL and element.ctype == "X"
            and mode_group not in PIN_ROLES):
        return [PinTarget(i, n) for i, n in enumerate(element.nodes)]
    return None
