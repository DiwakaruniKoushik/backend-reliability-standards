"""Feature 10, D4: per-part operating-point quantities from ONE transient run.

Shared by the server and the paired runner (it imports this module), exactly
like measure_signal. Power is averaged AFTER multiplying: avg(v)*avg(i) is wrong
for anything that switches.
"""
from __future__ import annotations

from typing import Iterable, Optional

import numpy as np

from app.models.operating_point import OpProbe, OpResult
from app.services.simulators.ltspice import measure_signal

_STATS = ["dc", "rms", "max", "min"]


def probe_vectors(probes: Iterable[OpProbe]) -> list[str]:
    """The output REQUESTS a golden deck must write for these probes: each
    node voltage plus `p.requests`. Nothing else -- `currents`/`power` are
    read-back WAVE NAMES, not deck requests, and on Altium they differ from
    the request in spelling (`R1[p]` requests, `p(r1)` is the wave that comes
    back). This list is also what `prepare_deck`'s `extra` writes into the
    deck's `.save` line (LTspice) or a `.PLOT` builder (Altium, Task 4A), so
    mixing in a wave-only name here would inject a bogus request.
    """
    out: list[str] = []
    seen: set[str] = set()
    for p in probes:
        for net in p.nodes.values():
            if net != "0":
                v = f"V({net})"
                if v.lower() not in seen:
                    seen.add(v.lower()); out.append(v)
        for vec in p.requests:
            if vec.lower() not in seen:
                seen.add(vec.lower()); out.append(vec)
    return out


def parse_vectors(probes: Iterable[OpProbe]) -> list[str]:
    """Every wave `reduce_op_point` will need to read back for these probes:
    `probe_vectors` (the requests) plus each probe's `currents`/`power`
    READ-BACK names. The two lists diverge for an IC's pin currents (D3):
    LTspice never `.save`-requests `Ix(card:pin)` -- it writes that vector
    only under save-all, with no request of its own -- so it is absent from
    `probe_vectors` but still has to survive `parse_raw`'s `wanted` filter or
    a save-all deck's own currents are silently dropped from the parsed
    `.raw`.
    """
    out = probe_vectors(probes)
    seen = {v.lower() for v in out}

    def add(vec: str) -> None:
        if vec.lower() not in seen:
            seen.add(vec.lower()); out.append(vec)

    for p in probes:
        for vec in p.currents.values():
            add(vec)
        if p.power:
            add(p.power)
    return out


def _stats(x, y, tsettle) -> dict[str, float]:
    m = measure_signal(x, y, _STATS, tsettle)
    return {"avg": m["dc"], "rms": m["rms"], "peak": max(abs(m["max"]), abs(m["min"]))}


def reduce_op_point(x: np.ndarray, data: dict[str, np.ndarray], probes: Iterable[OpProbe],
                    tsettle: float) -> dict[str, dict]:
    zero = np.zeros_like(x)
    out: dict[str, dict] = {}
    for p in probes:
        res = OpResult(kind=p.kind)

        def v(net: str) -> Optional[np.ndarray]:
            if net == "0":
                return zero
            arr = data.get(f"v({net})".lower())
            if arr is None:
                res.notes.append(f"V({net}) was not in the results")
            return arr

        def i(role: str) -> Optional[np.ndarray]:
            vec = p.currents.get(role)
            if vec is None:
                return None
            arr = data.get(vec.lower())
            if arr is None:
                res.notes.append(f"{vec} was not in the results")
            return arr

        def put(prefix: str, y: Optional[np.ndarray], which: tuple[str, ...]) -> None:
            if y is None:
                return
            s = _stats(x, y, tsettle)
            for k in which:
                if np.isfinite(s[k]):
                    res.q[f"{prefix}.{k}"] = float(s[k])

        def power(fallback: Optional[np.ndarray]) -> None:
            """The simulator's own power wave wins (Altium p(x)); else v*i."""
            if p.power:
                arr = data.get(p.power.lower())
                if arr is not None:
                    put("p", arr, ("avg",))
                    return
                res.notes.append(f"{p.power} was not in the results")
            if fallback is not None:
                put("p", fallback, ("avg",))

        def have(*arrs) -> bool:
            # NOT `None not in (...)`: that compares numpy arrays with == and raises.
            return all(a is not None for a in arrs)

        if p.kind == "two":
            a, b = v(p.nodes["a"]), v(p.nodes["b"])
            u = a - b if a is not None and b is not None else None
            cur = i("a")
            put("u", u, ("avg", "peak", "rms"))
            put("i", cur, ("avg", "rms"))
            power(u * cur if have(u, cur) else None)
        elif p.kind == "bjt":
            c, b, e = v(p.nodes["c"]), v(p.nodes["b"]), v(p.nodes["e"])
            uce = c - e if have(c, e) else None
            ube = b - e if have(b, e) else None
            ic, ib = i("c"), i("b")
            put("uce", uce, ("avg", "peak", "rms")); put("ube", ube, ("avg",))
            put("ic", ic, ("avg",)); put("ib", ib, ("avg",))
            power(uce * ic + ube * ib if have(uce, ube, ic, ib) else None)
        elif p.kind == "fet":
            d, s = v(p.nodes["d"]), v(p.nodes["s"])
            uds = d - s if have(d, s) else None
            idd = i("d")
            put("uds", uds, ("avg", "peak", "rms")); put("id", idd, ("avg",))
            power(uds * idd if have(uds, idd) else None)
        else:   # ic
            volts = {lab: v(net) for lab, net in p.nodes.items()}
            present = {lab: arr for lab, arr in volts.items() if arr is not None}
            pair = p.supply if p.supply and all(l in present for l in p.supply) else None
            if pair:
                res.pair, res.pair_by = list(pair), "names"
            elif len(present) >= 2:
                avgs = {lab: _stats(x, arr, tsettle)["avg"] for lab, arr in present.items()}
                hi = max(avgs, key=avgs.get); lo = min(avgs, key=avgs.get)
                res.pair, res.pair_by = [hi, lo], "extremes"
            if res.pair:
                put("supply", present[res.pair[0]] - present[res.pair[1]], ("avg", "peak"))
            # Power needs every pin's current, not the pins' names: sum(v*i)
            # over all pins is the same whatever they are called. LTspice
            # only has pin currents when the names are known (Ix(card:pin));
            # ngspice reads them from sense sources on every pin (F18).
            if (p.currents and all(lab in p.currents for lab in p.nodes)
                    and len(present) == len(p.nodes)):
                curs = {lab: i(lab) for lab in p.nodes}
                if all(c is not None for c in curs.values()):
                    put("p", sum(present[lab] * curs[lab] for lab in p.nodes), ("avg",))
            else:
                res.notes.append("IC power not measured: this simulator or netlist gives no pin currents")
        out[p.ref] = res.model_dump(by_alias=True)
    return out
