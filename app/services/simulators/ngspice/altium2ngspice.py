#!/usr/bin/env python3
"""
altium2ngspice.py - convert an Altium Designer SPICE netlist (.nsx) to ngspice.

Usage
-----
    python altium2ngspice.py circuit.nsx                  # writes circuit_ngspice.cir
    python altium2ngspice.py circuit.nsx --run            # convert, run ngspice, write CSV + raw
    python altium2ngspice.py circuit.nsx --run --png      # ... and plot the CSV with matplotlib
    python altium2ngspice.py circuit.nsx --run --ngspice "D:\\Spice64\\bin\\ngspice_con.exe"
    python altium2ngspice.py examples\\*.nsx --run        # several netlists, run in parallel
    python altium2ngspice.py circuit.nsx --interactive    # control block ends in plot commands

ngspice is taken from --ngspice, else the NGSPICE environment variable, else PATH. With --run
the exit code is non-zero when ngspice logs an error or a result file is not written; results
of earlier runs are deleted first, so a failed run never leaves old data behind.

What it does (rule IDs match RULES.md)
--------------------------------------
    R01  keeps the title line (inserts one if the file has none)
    R02  replaces non-ASCII characters in comments
    R03  strips Altium-only .options tokens (MixedSimGenerated)
    R04  removes .PROBE (and Altium's .PLOT {expr}) lines, remembers the signals, uses them
         for output
    R05  rewrites .PRINT =n net1 net2 ... (fatal in ngspice) into probes
    R06  moves .AC/.TRAN/.DC/.OP/... into a generated .control block
    R07  rewrites .LIB "file" (no section) as .include "file" (else models are not loaded)
    R08  translates probe expressions: V(a,b) -> (v(a)-v(b)), I(L1) -> l1#branch,
         I(R1)/I(C1) -> @r1[i] (+ automatic 'save'), I(Vx) -> i(vx)
    R09  rewrites E/G ... VALUE {expr} as B sources
    R10  POLY(n) node lists: parentheses/commas removed (optional, harmless)
    R11  warns about things ngspice cannot run (.STEP, .MC, digital U devices, TABLE ...)
    R12  checks that .include/.lib files exist; converts backslashes to slashes
    R13  drops the Altium '.nsx' user-code marker line
    R14  writes results as CSV (wrdata) and as a binary .raw file per analysis
    R15  PSpice behavioural functions: LIMIT(x,lo,hi) -> min(max(x,lo),hi), IF(c,a,b) -> ternary_fcn
    R16  device references by designator (K, F/H/W controls, .DC/.TF/.NOISE sources, I(x)):
         the doubled first letter is restored (L1 -> LL1)
    R17  E/G ... TABLE -> exact piecewise-linear B source
    R18  unit symbols: 1µF -> 1uF, 10Ω -> 10; any other non-ASCII character outside a comment
         is an error (it would otherwise be written as '?')
    R19  PSpice VSWITCH (S) / ISWITCH (W) switches -> B sources with PSpice's smooth resistance
         law; the model is looked up in the element's .SUBCKT, its enclosing scopes, the top
         level, then the top level of included files. A model file with such switches is
         converted and inlined in place of its .include/.lib line

translate() is convert() without the .control block, for callers that write their own.
"""
from __future__ import annotations

import argparse
import glob
import math
import os
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Callable

# --------------------------------------------------------------------------- #
# Tables
# --------------------------------------------------------------------------- #
ALTIUM_ONLY_OPTIONS = {"mixedsimgenerated"}

ANALYSES = {
    ".ac": "ac", ".tran": "tran", ".dc": "dc", ".op": "op", ".noise": "noise",
    ".tf": "tf", ".pz": "pz", ".sens": "sens", ".disto": "disto",
}

UNSUPPORTED_DIRECTIVES = {
    ".step": "parametric sweep (emulate with a foreach loop in a .control block)",
    ".mc": "Monte Carlo",
    ".wcase": "worst-case analysis",
    ".alter": "PSpice .ALTER",
    ".stimulus": "PSpice stimulus file",
}

INCLUDE_DIRECTIVES = {".include", ".inc", ".lib"}


# --------------------------------------------------------------------------- #
# Data structures
# --------------------------------------------------------------------------- #
@dataclass
class Probe:
    expr: str          # ngspice expression, e.g. v(n3)
    group: int | None  # Altium PLOT(n) number
    line: int
    ac: str | None = None  # expression to use after .AC when expr does not exist there


@dataclass
class Analysis:
    kind: str          # ac, tran, ...
    args: str
    line: int


@dataclass
class Report:
    applied: list[tuple[str, int, str]] = field(default_factory=list)  # (rule, line, msg)
    warnings: list[tuple[int, str]] = field(default_factory=list)

    def rule(self, rule: str, line: int, msg: str) -> None:
        self.applied.append((rule, line, msg))

    def warn(self, line: int, msg: str) -> None:
        self.warnings.append((line, msg))

    def text(self) -> str:
        out = []
        for rule, line, msg in self.applied:
            where = f"line {line}" if line else "file"
            out.append(f"  [{rule}] {where}: {msg}")
        if self.warnings:
            out.append("")
            out.append(f"  WARNINGS ({len(self.warnings)}):")
            for line, msg in self.warnings:
                where = f"line {line}" if line else "file"
                out.append(f"  ! {where}: {msg}")
        return "\n".join(out)


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def read_text(path: str) -> str:
    raw = open(path, "rb").read()
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", errors="replace")


def logical_lines(text: str) -> list[tuple[int, str]]:
    """Join '+' continuation lines. Returns (first physical line number, text)."""
    out: list[tuple[int, str]] = []
    for no, raw in enumerate(text.splitlines(), 1):
        line = raw.rstrip()
        if line.lstrip().startswith("+") and out and not out[-1][1].lstrip().startswith("*"):
            prev_no, prev = out[-1]
            out[-1] = (prev_no, prev + " " + line.lstrip()[1:].strip())
        else:
            out.append((no, line))
    return out


def to_ascii(s: str) -> str:
    return s.encode("ascii", "replace").decode("ascii")


_SCALE = (("meg", 1e6), ("mil", 25.4e-6), ("f", 1e-15), ("p", 1e-12), ("n", 1e-9),
          ("u", 1e-6), ("m", 1e-3), ("k", 1e3), ("g", 1e9), ("t", 1e12))


def spice_value(text: str) -> float | None:
    """'2.2k' -> 2200.0, '1MEG' -> 1e6, '10uF' -> 1e-05. None for an expression."""
    m = re.fullmatch(r"([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)([a-zA-Z]*)", text.strip())
    if not m:
        return None
    unit = m.group(2).lower()
    return float(m.group(1)) * next((f for k, f in _SCALE if unit.startswith(k)), 1.0)


def table_to_b(line: str) -> str | None:
    """R17: E/G ... TABLE {expr} = (x,y) ... -> B source that is exactly piecewise linear.

    Altium evaluates TABLE exactly (example 10: 0 V and slope 0.2 at the breakpoint (0,0),
    the slope of the segment to the right). ngspice's own TABLE rounds every corner (-3.75 mV,
    slope 0.35 there). Outside the table the end values are held, as in PSpice."""
    m = re.match(r"(?i)^\s*([EG]\S*)\s+(\S+)\s+(\S+)\s+TABLE\s*\{(.*)\}\s*=?\s*(.*)$", line)
    if not m:
        return None
    name, n1, n2, expr, tail = m.groups()
    pts = [(spice_value(a), spice_value(b)) for a, b in
           re.findall(r"\(\s*([^,\s()]+)\s*,?\s*([^,\s()]+)\s*\)", tail)]
    if len(pts) < 2 or any(a is None or b is None for a, b in pts) or \
            any(pts[i][0] >= pts[i + 1][0] for i in range(len(pts) - 1)):
        return None
    x = f"({expr})"
    out = repr(pts[-1][1])                                  # held beyond the last point
    for (x0, y0), (x1, y1) in reversed(list(zip(pts, pts[1:]))):
        seg = f"{y0!r}+{(y1 - y0) / (x1 - x0)!r}*({x}-({x0!r}))"
        out = f"ternary_fcn({x}<{x1!r},{seg},{out})"
    out = f"ternary_fcn({x}<{pts[0][0]!r},{pts[0][1]!r},{out})"   # held before the first
    kind = "V" if name[0].upper() == "E" else "I"
    return f"B{name} {n1} {n2} {kind}={{{out}}}"


# PSpice defaults (PSpice A/D Reference Guide, S and W devices)
SWITCH_DEFAULTS = {
    "vswitch": {"ron": "1", "roff": "1e6", "von": "1", "voff": "0"},
    "iswitch": {"ron": "1", "roff": "1e6", "ion": "1e-3", "ioff": "0"},
}
SWITCH_MODEL_RE = re.compile(r"(?i)^\s*\.model\s+(\S+)\s+(vswitch|iswitch)\b\s*\(?(.*?)\)?\s*$")


@dataclass
class SwitchModel:
    kind: str                  # vswitch or iswitch
    params: dict[str, str]     # every parameter, PSpice defaults filled in
    unknown: list[str]         # parameters this converter does not know


def switch_model(line: str) -> tuple[str, SwitchModel] | None:
    """'.MODEL SW1 VSWITCH(RON=1m ROFF=1e8 VON=0 VOFF=0.1)' -> ('sw1', SwitchModel).
    None for any other line."""
    m = SWITCH_MODEL_RE.match(line)
    if not m:
        return None
    kind = m.group(2).lower()
    params = dict(SWITCH_DEFAULTS[kind])
    unknown = []
    for k, v in re.findall(r"(\w+)\s*=\s*(\{[^}]*\}|[^\s,()]+)", m.group(3)):
        if k.lower() not in params:
            unknown.append(k)
        params[k.lower()] = v
    return m.group(1).lower(), SwitchModel(kind, params, unknown)


def switch_to_b(toks: list[str], model: SwitchModel, gmin: float) -> list[str] | str:
    """R19: an S (VSWITCH) or W (ISWITCH) element -> B source with PSpice's resistance law.
    Returns the new lines, or the reason it cannot be translated.

    PSpice A/D Reference Guide, 'Voltage-controlled switch equations' (W: the same with
    currents). Lm = ln(sqrt(RON*ROFF)), Lr = ln(RON/ROFF), Vm = (VON+VOFF)/2, Vd = VON-VOFF:
        Rs = exp(Lm + 3*Lr*(Vc-Vm)/(2*Vd) - 2*Lr*(Vc-Vm)^3/Vd^3)   between VOFF and VON
        Rs = RON beyond VON, ROFF beyond VOFF
    With x = (Vc-Vm)/Vd that is exp(Lm + Lr*x*(1.5-2*x*x)), x clamped to [-0.5, 0.5]: x = 0.5
    is VON, x = -0.5 is VOFF, also when VON < VOFF. The cubic has zero slope at both ends, so
    the clamped law is smooth (no kink for Newton). ngspice's own SW/CSW switch abruptly with
    hysteresis instead. PSpice also puts 1/GMIN across the control nodes of an S switch."""
    s_switch = model.kind == "vswitch"
    if len(toks) != (6 if s_switch else 5):
        return f"expected {'S n+ n- nc+ nc- model' if s_switch else 'W n+ n- Vname model'}"
    name, n1, n2 = toks[:3]
    p = model.params
    on, off = (p["von"], p["voff"]) if s_switch else (p["ion"], p["ioff"])
    ctrl = f"v({toks[3]},{toks[4]})" if s_switch else f"i({toks[3]})"
    vals = [spice_value(v) for v in (p["ron"], p["roff"], on, off)]
    if None in vals:                                # a {parameter} expression: let ngspice do it
        ron, roff, on, off = (f"({v.strip('{}')})" for v in (p["ron"], p["roff"], on, off))
        a, b = f"-0.5*ln({ron}*{roff})", f"-ln({ron}/{roff})"
        mid, diff = f"({on}+{off})/2", f"({on}-{off})"
    else:
        ron, roff, on, off = vals
        if ron <= 0 or roff <= 0:
            return "RON and ROFF must be greater than zero"
        if on == off:
            return "the ON and OFF control values are equal"
        a, b = repr(-0.5 * math.log(ron * roff)), repr(-math.log(ron / roff))
        mid, diff = repr((on + off) / 2), repr(on - off)
    x = f"min(max(({ctrl}-({mid}))/({diff}),-0.5),0.5)"
    out = [f"* {' '.join(toks)}",
           f"B{name} {n1} {n2} I={{v({n1},{n2})*exp({a}+({b})*{x}*(1.5-2*{x}*{x}))}}"]
    if s_switch and toks[3].lower() != toks[4].lower():
        out.append(f"R{name}_gmin {toks[3]} {toks[4]} {1 / gmin!r}")
    return out


def resolver(defined: set[str]):
    """Map a device reference to the instance name ngspice knows.

    Altium names a device by its designator wherever another line refers to it: the
    instance 'RR1' is 'R1' in a K line, an F/H/W control, a .DC/.TF/.NOISE source or a
    current probe. A reference that names no device, while the same name with its first
    letter doubled does, gets the letter back. Anything that already resolves is left alone.
    """
    def resolve(ref: str) -> str:
        if not ref[:1].isalpha() or ref.lower() in defined:
            return ref
        doubled = ref[0] + ref
        return doubled if doubled.lower() in defined else ref
    return resolve


def current_vector(name: str) -> str | None:
    """The ngspice vector that holds the current of device `name`, or None when the device
    has no single current (transistors, subcircuits). Every form verified on ngspice 47;
    the direction is SPICE's (into the first node), as in Altium.

    i(V)                      voltage source
    l#branch e#branch h#branch   devices with a branch equation (true time series)
    @r[i] @c[i] @g[i] @f[i] @b[i]   instance parameter 'i'; needs 'save @dev[i]'
    @d[id]                    diode current
    @i[current]               current source
    """
    kind, low = name[:1].upper(), name.lower()
    if kind == "V":
        return f"i({name})"
    if kind in "LEH":
        return f"{low}#branch"
    if kind in "RCGFB":
        return f"@{low}[i]"
    if kind == "D":
        return f"@{low}[id]"
    if kind == "I":
        return f"@{low}[current]"
    return None


def translate_expr(expr: str, rep: Report, line: int, resolve=None) -> str:
    """Altium probe expression -> ngspice expression."""
    e = re.sub(r"\s+", "", expr)
    n0 = e

    # V(a,b) -> (v(a)-v(b))
    e = re.sub(r"(?i)\bV\(([^(),]+),([^(),]+)\)", r"(v(\1)-v(\2))", e)

    # I(device) -> the ngspice vector holding that device's current
    def current(m: re.Match) -> str:
        name = resolve(m.group(1)) if resolve else m.group(1)
        vec = current_vector(name)
        if vec is None:
            rep.warn(line, f"probe current I({name}) - device type '{name[0].upper()}' not "
                           f"mapped; check the ngspice @{name.lower()}[...] syntax")
            return m.group(0)
        return vec

    e = re.sub(r"(?i)\bI\(([A-Za-z][^(),]*)\)", current, e)
    if e[:1] in "+-":
        # in a wrdata/print list ngspice reads 'a -b' as one subtraction (verified), and
        # '(-b)' as a function call; '0-b' stays a column of its own
        e = "0" + e
    if e != n0:
        rep.rule("R08", line, f"probe expression {n0} -> {e}")
    return e


def _split_top(s: str) -> list[str]:
    """Split on commas that are not inside parentheses."""
    parts, depth, cur = [], 0, ""
    for ch in s:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append(cur)
            cur = ""
        else:
            cur += ch
    parts.append(cur)
    return parts


def fix_functions(s: str) -> str:
    """PSpice behavioural functions -> ngspice.

    LIMIT(x,lo,hi) -> min(max(x,lo),hi)   (ngspice's limit() does NOT clamp; verified)
    IF(c,a,b)      -> ternary_fcn(c,a,b)  (ngspice has no if(); fatal error; verified)
    """
    pat = re.compile(r"(?i)\b(limit|if)\s*\(")
    out, i = "", 0
    while True:
        m = pat.search(s, i)
        if not m:
            return out + s[i:]
        out += s[i:m.start()]
        depth, j = 1, m.end()
        while j < len(s) and depth:
            depth += {"(": 1, ")": -1}.get(s[j], 0)
            j += 1
        if depth:                       # unbalanced: leave the rest alone
            return out + s[m.start():]
        args = [fix_functions(a) for a in _split_top(s[m.end():j - 1])]
        name = m.group(1).lower()
        if len(args) == 3 and name == "limit":
            out += f"min(max({args[0]},{args[1]}),{args[2]})"
        elif len(args) == 3 and name == "if":
            out += f"ternary_fcn({args[0]},{args[1]},{args[2]})"
        else:
            out += s[m.start():j]
        i = j


def scope_ids(body: list[str]) -> list[int]:
    """Scope of every line: 0 for the top level, else 1 + the index of its .SUBCKT line."""
    out, stack = [], [0]
    for i, l in enumerate(body):
        tok = l.split()[0].lower() if l.strip() else ""
        if tok == ".subckt":
            stack.append(i + 1)
        out.append(stack[-1])
        if tok == ".ends" and len(stack) > 1:
            stack.pop()
    return out


def scope_parents(body: list[str]) -> dict[int, int]:
    """Enclosing scope of every .SUBCKT scope (same ids as scope_ids; 0 is the top level)."""
    out, stack = {}, [0]
    for i, l in enumerate(body):
        tok = l.split()[0].lower() if l.strip() else ""
        if tok == ".subckt":
            out[i + 1] = stack[-1]
            stack.append(i + 1)
        elif tok == ".ends" and len(stack) > 1:
            stack.pop()
    return out


INCLUDE_RE = re.compile(r'(?i)^\s*(\.\w+)\s+("([^"]+)"|\'([^\']+)\'|(\S+))(?:\s+(\S+))?\s*$')


def include_target(line: str, srcdir: str) -> tuple[str, str | None] | None:
    """(file path, .LIB section or None) of an .include/.inc/.lib line, else None."""
    m = INCLUDE_RE.match(line)
    if not m or m.group(1).lower() not in INCLUDE_DIRECTIVES:
        return None
    path = (m.group(3) or m.group(4) or m.group(5)).replace("\\", "/")
    section = m.group(6) if m.group(1).lower() == ".lib" else None
    return (path if os.path.isabs(path) else os.path.join(srcdir, path)), section


def included_text(path: str, section: str | None) -> str | None:
    """Text of an included model file, or of one '.LIB <section>' ... '.ENDL' part of it.
    None when the file cannot be read."""
    try:
        text = read_text(path)
    except OSError:
        return None
    if section is None:
        return text
    m = re.search(rf"(?ims)^\s*\.lib\s+{re.escape(section)}\s*$(.*?)^\s*\.endl\b", text)
    return m.group(1) if m else None


def top_level_switch_models(text: str) -> dict[str, SwitchModel]:
    """VSWITCH/ISWITCH models defined outside any .SUBCKT (visible to the whole circuit)."""
    lines = [l for _, l in logical_lines(text)]
    out = {}
    for l, s in zip(lines, scope_ids(lines)):
        sm = switch_model(l) if s == 0 else None
        if sm:
            out[sm[0]] = sm[1]
    return out


def fix_element_refs(line: str, resolve) -> str:
    """R16 for element lines: the controlling source of F/H/W devices (also inside a POLY
    list) and I(x) inside behavioural expressions. Node names (tokens 1-2) are never touched."""
    t = line.split()
    if not t:
        return line
    out = line
    if t[0][0].upper() in "FHW" and len(t) > 3:
        tail = []
        for tok in t[3:]:
            core = tok.strip("(),")
            if re.fullmatch(r"[Vv][^\s(),]*", core):
                tok = tok.replace(core, resolve(core))
            tail.append(tok)
        if tail != t[3:]:
            out = " ".join(t[:3] + tail)
    return re.sub(r"(?i)\bI\(\s*([A-Za-z][^()\s,]*)\s*\)",
                  lambda m: m.group(0).replace(m.group(1), resolve(m.group(1))), out)


def fix_analysis_refs(toks: list[str], kind: str, resolve) -> list[str]:
    """R16 for analyses: the swept source of .DC, the input source of .TF and .NOISE."""
    t = list(toks)
    if kind == "dc":
        first = 2 if len(t) > 1 and t[1].upper() in ("LIN", "DEC", "OCT", "LIST") else 1
        idx = [first, first + 4]
    else:
        idx = {"tf": [2], "noise": [2]}.get(kind, [])
    for i in idx:
        if i < len(t) and t[i][:1].upper() in "VI":
            t[i] = resolve(t[i])
    return t


def ac_resistor_currents(body: list[str], probes: list[Probe]) -> None:
    """ngspice has no @r1[i] after .AC (verified), but Altium plots resistor currents there.
    For a top-level resistor with a numeric value the AC current is (v(a)-v(b))/R, the same
    direction as @r[i] (from the first node to the second)."""
    top = {}
    for l, s in zip(body, scope_ids(body)):
        t = l.split()
        if s == 0 and len(t) >= 4 and t[0][0] in "Rr":
            top[t[0].lower()] = t
    for p in probes:
        m = re.fullmatch(r"(0-)?@(r[^\[]*)\[i\]", p.expr)
        t = top.get(m.group(2)) if m else None
        value = spice_value(t[3]) if t else None
        if value:
            v = [("0" if n == "0" else f"v({n})") for n in t[1:3]]
            p.ac = f"{m.group(1) or ''}(({v[0]}-{v[1]})/{value!r})"


def fix_k_references(body: list[str], rep: Report) -> None:
    """R16: coupled-inductor references.

    Altium drops the doubled prefix from device names (LL1 is stored as L1) and looks up the
    inductors named on a K line by that stripped name, so its netlist writes 'KK1 L1 L2 k'.
    ngspice needs the real instance names ('LL1'). Add the missing prefix when that is what
    makes the reference resolve. Names are looked up in the K line's own scope (top level or
    its .SUBCKT), so an 'L2' inside a vendor model does not hide the top-level 'LL2'. A K line
    may couple more than two inductors (PSpice form, accepted by ngspice).
    """
    scope = scope_ids(body)
    inductors: dict[int, set[str]] = {}
    for l, s in zip(body, scope):
        t = l.split()
        if t and t[0][0] in "Ll":
            inductors.setdefault(s, set()).add(t[0].lower())
    for i, (l, s) in enumerate(zip(body, scope)):
        t = l.split()
        if len(t) < 4 or t[0][0] not in "Kk":
            continue
        defined = inductors.get(s, set())
        n = 1
        while n < len(t) and t[n][0] in "Ll":
            n += 1
        refs = t[1:n]
        fixed = [r[0] + r if r.lower() not in defined and (r[0] + r).lower() in defined else r
                 for r in refs]
        if fixed != refs:
            body[i] = " ".join([t[0], *fixed, *t[n:]])
            rep.rule("R16", 0, f"{t[0]}: inductor reference(s) {' '.join(refs)} -> "
                               f"{' '.join(fixed)} (doubled prefix restored for ngspice)")


def check_include(path: str, srcdir: str, rep: Report, line: int) -> str:
    fixed = path.replace("\\", "/")
    if fixed != path:
        rep.rule("R12", line, f"path separators changed: {path} -> {fixed}")
    full = fixed if os.path.isabs(fixed) else os.path.join(srcdir, fixed)
    if not os.path.exists(full):
        rep.warn(line, f"model file not found: {fixed} (Altium library paths do not exist "
                       f"outside Altium - copy the file next to the netlist or fix the path)")
    return fixed


def rebase_include(path: str, srcdir: str, outdir: str | None, rep: Report, line: int) -> str:
    """ngspice resolves a relative include from the folder it runs in, which is the folder of
    the converted netlist. Re-base the path when that is not the folder of the .nsx."""
    same = os.path.normcase(os.path.abspath(srcdir)) == os.path.normcase(os.path.abspath(outdir or srcdir))
    if same or os.path.isabs(path):
        return path
    full = os.path.join(srcdir, path)
    try:
        new = os.path.relpath(full, outdir).replace("\\", "/")
    except ValueError:                                   # other drive on Windows
        new = os.path.abspath(full).replace("\\", "/")
    rep.rule("R12", line, f"relative path {path} -> {new} (output written to another folder)")
    return new


# --------------------------------------------------------------------------- #
# Core conversion
# --------------------------------------------------------------------------- #
@dataclass
class Translation:
    """A translated circuit without its .control block, for callers that write their own
    (the SB FMEDA ngspice engine saves only the vectors it measures)."""
    title: str
    body: list[str]
    analyses: list[Analysis]
    probes: list[Probe]
    report: Report
    resolve: Callable[[str], str]   # top-level designator -> instance name (R16)

    def circuit(self) -> str:
        """Title and circuit lines; no .control block and no .end."""
        return "\n".join([self.title, "* Converted from Altium netlist by altium2ngspice.py",
                          "", *self.body]) + "\n"

    def expr(self, altium_expr: str) -> str:
        """An Altium probe expression (V(a), V(a,b), I(R1)) as an ngspice expression."""
        return translate_expr(altium_expr, self.report, 0, self.resolve)


def convert(text: str, srcdir: str = ".", base: str = "result", interactive: bool = False,
            outdir: str | None = None) -> tuple[str, Report, list[Analysis], list[Probe]]:
    """outdir: folder the converted netlist is written to (default: srcdir)."""
    t = translate(text, srcdir, outdir)
    control, notes = build_control(t.analyses, t.probes, base, interactive)
    for n in notes:
        t.report.warn(0, n)
    if not t.probes:
        t.report.rule("R14", 0, "no probes found - writing all node voltages (wrdata ... all)")
    out = [t.title, "* Converted from Altium netlist by altium2ngspice.py", "", *t.body,
           "", *control, "", ".end", ""]
    return "\n".join(out), t.report, t.analyses, t.probes


def ascii_line(line: str, rep: Report, no: int) -> str:
    """R18: SPICE reads ASCII only. Unit symbols become SPICE letters (1µF -> 1uF, 10Ω -> 10;
    Altium simulates both spellings identically). Any other non-ASCII character outside a
    comment is an error naming the line: writing it as '?' would silently change the value."""
    head, sep, tail = line.partition(";")              # ';' starts an inline comment
    fixed = head
    for ch, rep_with in (("µ", "u"), ("μ", "u"), ("Ω", ""), ("Ω", "")):
        fixed = fixed.replace(ch, rep_with)
    if fixed != head:
        rep.rule("R18", no, "unit symbol(s) replaced by SPICE letters: " + fixed.strip())
    bad = sorted({c for c in fixed if ord(c) > 127})
    if bad:
        raise ValueError(f"line {no}: non-ASCII character(s) {' '.join(bad)} in "
                         f"'{fixed.strip()}'. SPICE reads ASCII only; replace them in the "
                         f"netlist (comments may contain any character)")
    return fixed + sep + to_ascii(tail)


def translate(text: str, srcdir: str = ".", outdir: str | None = None) -> Translation:
    """Everything convert() does except building the .control block."""
    return _translate(text, srcdir, outdir, {}, frozenset())


def _translate(text: str, srcdir: str, outdir: str | None, outer_switches: dict[str, SwitchModel],
               seen: frozenset[str]) -> Translation:
    """translate(); outer_switches are switch models visible from outside this text (an inlined
    library sees the netlist's top-level ones), seen the libraries being inlined (no loops)."""
    rep = Report()
    lines = logical_lines(text)
    body: list[str] = []
    analyses: list[Analysis] = []
    probes: list[Probe] = []

    # ---- title (R01) ------------------------------------------------------
    first_idx = next((i for i, (_, l) in enumerate(lines) if l.strip()), None)
    if first_idx is None:
        raise ValueError("empty netlist")
    first_no, first = lines[first_idx]
    if first.lstrip().startswith("."):
        title = "Converted from Altium netlist"
        rep.rule("R01", first_no, "no title line found; inserted one (ngspice ignores line 1)")
        rest = lines[first_idx:]
    else:
        title = first.strip().lstrip("*").strip() or "Converted from Altium netlist"
        rest = lines[first_idx + 1:]

    in_subckt = 0
    # model name -> type (D, NPN, URC, ...), used to tell URC lines from digital 'U' devices
    model_types = {}
    for _, l in lines:
        mm = re.match(r"(?i)\s*\.model\s+(\S+)\s+([A-Za-z]\w*)", l)
        if mm:
            model_types[mm.group(1).lower()] = mm.group(2).lower()

    # device names per scope (top level / each .SUBCKT), to resolve designator references (R16)
    scope_of = dict(zip((no for no, _ in lines), scope_ids([l for _, l in lines])))
    names: dict[int, set[str]] = {}
    for no, l in rest:
        t = l.split()
        if t and t[0][0].isalpha():
            names.setdefault(scope_of[no], set()).add(t[0].lower())
    resolvers = {s: resolver(n) for s, n in names.items()}

    def resolve_at(no: int):
        return resolvers.get(scope_of.get(no, 0), lambda ref: ref)

    # PSpice VSWITCH/ISWITCH models (R19): per scope, then the top level, then the top level of
    # included files, then whatever the including netlist can see
    parent_of = scope_parents([l for _, l in lines])
    switches: dict[int, dict[str, SwitchModel]] = {}
    gmin = 1e-12                                        # PSpice default; .OPTIONS GMIN= wins
    included: dict[str, SwitchModel] = {}
    for no, l in rest:
        sm = switch_model(l)
        if sm:
            switches.setdefault(scope_of[no], {})[sm[0]] = sm[1]
        g = re.search(r"(?i)^\s*\.opt\w*\s.*\bgmin\s*=\s*(\S+)", l)
        if g and spice_value(g.group(1)):
            gmin = spice_value(g.group(1))
        inc = include_target(l, srcdir)
        if inc and scope_of[no] == 0:
            lib = included_text(*inc)
            if lib is not None:
                included.update(top_level_switch_models(lib))
    visible_outside = {**outer_switches, **included, **switches.get(0, {})}

    def switch_at(no: int, name: str) -> SwitchModel | None:
        s = scope_of.get(no, 0)
        while s:
            if name in switches.get(s, {}):
                return switches[s][name]
            s = parent_of.get(s, 0)
        return visible_outside.get(name)

    def inline_switch_library(no: int, s: str) -> list[str] | None:
        """R19 for a model file with PSpice switches: its converted text replaces the include
        line, so the netlist needs no converted copy of the library on disk. Other model
        files stay included as they are."""
        inc = include_target(s, srcdir)
        lib = included_text(*inc) if inc else None
        if lib is None or not any(switch_model(l) for _, l in logical_lines(lib)):
            return None
        full, section = inc
        key = os.path.normcase(os.path.abspath(full)) + "|" + (section or "").lower()
        if key in seen:
            rep.warn(no, f"{s}: the library includes itself; left as an include")
            return None
        shown = os.path.basename(full) + (f" section {section}" if section else "")
        sub = _translate(f"library {shown}\n{lib}", os.path.dirname(full) or ".",
                         outdir or srcdir, visible_outside, seen | {key})
        for r, l, msg in sub.report.applied:
            rep.rule(r, no, f"{shown}" + (f" line {l - 1}" if l and not section else "") + f": {msg}")
        for l, msg in sub.report.warnings:
            rep.warn(no, f"{shown}" + (f" line {l - 1}" if l and not section else "") + f": {msg}")
        if sub.analyses or sub.probes:
            rep.warn(no, f"{shown}: analyses/probes inside the library are ignored")
        rep.rule("R19", no, f"{s} -> converted library text inlined (it has PSpice "
                            "VSWITCH/ISWITCH switches, which ngspice cannot read)")
        return [f"* R19: begin of {shown}, inlined by altium2ngspice (was: {s})",
                *sub.body, f"* R19: end of {shown}"]

    for no, line in rest:
        s = line.strip()
        if not s:
            body.append("")
            continue

        # ---- comments (R02) ----
        if s.startswith("*"):
            a = to_ascii(line)
            if a != line:
                rep.rule("R02", no, "non-ASCII character(s) in comment replaced")
            body.append(a)
            continue

        line = ascii_line(line, rep, no)                             # R18
        s = line.strip()

        # ---- PSpice behavioural functions (R15) ----
        fixed = fix_functions(line)
        if fixed != line:
            rep.rule("R15", no, "LIMIT()/IF() rewritten for ngspice: " + fixed.strip())
            line, s = fixed, fixed.strip()

        toks = s.split()
        tok = toks[0].lower()

        # ---- dot directives ----
        if tok.startswith("."):
            if tok == ".nsx":                                        # R13
                rep.rule("R13", no, "dropped Altium '.nsx' user-code marker")
                continue
            if tok == ".end":
                continue                                             # re-added at the end
            if tok == ".subckt":
                in_subckt += 1
            elif tok == ".ends":
                in_subckt = max(0, in_subckt - 1)

            if tok in (".options", ".option", ".opts"):              # R03
                kept = [t for t in toks[1:] if t.split("=")[0].lower() not in ALTIUM_ONLY_OPTIONS]
                removed = [t for t in toks[1:] if t not in kept]
                if removed:
                    rep.rule("R03", no, f"removed Altium-only option(s): {' '.join(removed)}")
                    if kept:
                        body.append(f"{toks[0]} {' '.join(kept)}")
                    else:
                        body.append(f"* removed by altium2ngspice: {s}")
                    continue
                body.append(line)
                continue

            # Altium writes either '.PROBE {V(x)} =PLOT(1)' or '.PLOT {V(x)} =PLOT(1)' depending
            # on version and settings; both are plot requests. A SPICE '.plot tran v(x)' is not.
            altium_plot = tok == ".plot" and ("{" in s or re.search(r"(?i)=PLOT\(", s))
            if tok == ".probe" or altium_plot:                       # R04
                m = re.search(r"\{(.*?)\}", s)
                if m:
                    exprs = [m.group(1)]
                else:
                    exprs = [t for t in toks[1:] if not t.startswith("=")]
                g = re.search(r"=PLOT\((\d+)\)", s, re.I)
                group = int(g.group(1)) if g else None
                for ex in exprs:
                    probes.append(Probe(translate_expr(ex, rep, no, resolve_at(no)), group, no))
                rep.rule("R04", no, f"removed {toks[0]}, kept signal(s): {', '.join(exprs)}")
                body.append(f"* removed by altium2ngspice: {s}")
                continue

            if tok == ".print":                                      # R05
                m = re.match(r"(?i)\.print\s+=(\d+)\s+(.*)$", s)
                if m:
                    group = int(m.group(1))
                    for net in m.group(2).split():
                        probes.append(Probe(f"v({net})", group, no))
                    rep.rule("R05", no, f"Altium '.PRINT =n' is fatal in ngspice; converted to "
                                        f"probe(s): {m.group(2)}")
                else:
                    rep.warn(no, f"unrecognised .PRINT form, commented out: {s}")
                body.append(f"* removed by altium2ngspice: {s}")
                continue

            if tok in ANALYSES:                                      # R06
                fixed_toks = fix_analysis_refs(toks, ANALYSES[tok], resolve_at(no))
                if fixed_toks != toks:
                    rep.rule("R16", no, f"source reference: {s} -> {' '.join(fixed_toks)} "
                                        "(Altium names devices by designator)")
                analyses.append(Analysis(ANALYSES[tok], " ".join(fixed_toks[1:]), no))
                rep.rule("R06", no, f"{s} -> moved into .control block")
                body.append(f"* moved to .control by altium2ngspice: {s}")
                continue

            if tok in UNSUPPORTED_DIRECTIVES:                        # R11
                rep.warn(no, f"{toks[0]} ({UNSUPPORTED_DIRECTIVES[tok]}) is not supported by "
                             f"ngspice netlists; commented out")
                body.append(f"* UNSUPPORTED in ngspice: {s}")
                continue

            if tok in INCLUDE_DIRECTIVES:                            # R07 / R12
                m = re.match(r'(?i)(\.\w+)\s+("([^"]+)"|\'([^\']+)\'|(\S+))(?:\s+(\S+))?\s*$', s)
                if m:
                    path = m.group(3) or m.group(4) or m.group(5)
                    section = m.group(6)
                    inlined = inline_switch_library(no, s)                   # R19
                    if inlined:
                        body += inlined
                        continue
                    path = check_include(path, srcdir, rep, no)
                    path = rebase_include(path, srcdir, outdir, rep, no)
                    if tok == ".lib" and section is None:
                        rep.rule("R07", no, '.LIB "file" without a section -> .include '
                                            "(ngspice would not load the models)")
                        body.append(f'.include "{path}"')
                    elif tok == ".lib":
                        body.append(f'.lib "{path}" {section}')
                    else:
                        body.append(f'.include "{path}"')
                else:
                    body.append(line)
                continue

            sm = switch_model(s)                                     # R19
            if sm:
                if sm[1].unknown:
                    rep.warn(no, f"switch model {toks[1]}: parameter(s) "
                                 f"{' '.join(sm[1].unknown)} not translated")
                rep.rule("R19", no, f"{sm[1].kind.upper()} model {toks[1]} commented out "
                                    "(ngspice has no such model type; its switches are B sources)")
                body.append(f"* {s}")
                continue

            body.append(line)                                        # .model .subckt .ic .param ...
            continue

        # ---- element lines ----
        first = toks[0][0].upper()

        fixed = fix_element_refs(line, resolve_at(no))                         # R16
        if fixed != line:
            rep.rule("R16", no, f"device reference: {s} -> {fixed.strip()} "
                                "(Altium names devices by designator)")
            line, s = fixed, fixed.strip()
            toks = s.split()

        model = switch_at(no, toks[-1].lower()) if first in "SW" and len(toks) > 3 else None
        if model and model.kind == ("vswitch" if first == "S" else "iswitch"):      # R19
            new = switch_to_b(toks, model, gmin)
            if isinstance(new, str):
                rep.warn(no, f"switch {toks[0]} not translated: {new}")
            else:
                rep.rule("R19", no, f"{toks[0]}: PSpice {model.kind.upper()} switch -> B source "
                                    "with PSpice's smooth resistance law")
                body += new
                continue

        if first in "EGFH" and re.search(r"(?i)\bPOLY\s*\(\s*\d+\s*\)", s):   # R10
            m = re.search(r"(?i)\bPOLY\s*\(\s*\d+\s*\)", s)
            head, tail = s[:m.end()], s[m.end():]
            new_tail = " ".join(re.sub(r"[(),]", " ", tail).split())
            new = f"{head} {new_tail}"
            if " ".join(s.split()) != " ".join(new.split()):
                rep.rule("R10", no, "POLY node list: removed parentheses/commas (optional)")
            body.append(new)
            continue

        if first in "EG":                                            # R09
            m = re.match(r"(?i)^(\S+)\s+(\S+)\s+(\S+)\s+VALUE\s*=?\s*\{(.*)\}\s*$", s)
            if m:
                name, n1, n2, expr = m.groups()
                kind = "V" if first == "E" else "I"
                new = f"B{name} {n1} {n2} {kind}={{{expr}}}"
                rep.rule("R09", no, f"{name} VALUE{{}} -> B source ({new})")
                body.append(new)
                continue
            b = table_to_b(s)                                        # R17
            if b:
                rep.rule("R17", no, f"{toks[0]} TABLE -> exact piecewise-linear B source "
                                    "(ngspice's TABLE rounds the corners; Altium does not)")
                body += [f"* {s}", b]
                continue

        if first in "UA" and in_subckt == 0:                      # R11
            plain = [t for t in toks[1:] if "=" not in t]
            is_urc = first == "U" and plain and model_types.get(plain[-1].lower()) == "urc"
            if not is_urc:        # U with a URC model is a valid distributed RC line
                rep.warn(no, f"digital/mixed-signal device {toks[0]} cannot be converted "
                             f"(ngspice uses XSPICE 'A' models with different syntax)")

        body.append(line)

    fix_k_references(body, rep)                                      # R16
    ac_resistor_currents(body, probes)                               # R08
    return Translation(to_ascii(title), body, analyses, probes, rep,
                       resolvers.get(0, lambda ref: ref))


def build_control(analyses: list[Analysis], probes: list[Probe], base: str,
                  interactive: bool) -> tuple[list[str], list[str]]:
    notes: list[str] = []
    if not analyses:
        notes.append("no analysis directive (.AC/.TRAN/...) found - nothing will be simulated")
    # filetype=binary: the Windows spinit sets ascii, which makes .raw files 3x larger and
    # roughly doubles the run time of long transients (measured on ngspice 47)
    c = [".control", "set filetype=binary", "set wr_singlescale", "set wr_vecnames",
         "set units=degrees"]
    # device-current vectors like @r1[i] are only stored if requested before the run
    saves = sorted({m for p in probes for m in re.findall(r"@[\w#]+\[\w+\]", p.expr)})
    saved = False
    seen: dict[str, int] = {}
    total: dict[str, int] = {}
    for a in analyses:
        total[a.kind] = total.get(a.kind, 0) + 1

    # Run small-signal analyses first: once '@dev[i]' vectors are saved they make
    # 'write' of an AC plot fail (verified), and 'save' cannot be undone within a run.
    ordered = sorted(analyses, key=lambda x: x.kind in ("tran", "dc", "op"))
    for a in ordered:
        seen[a.kind] = seen.get(a.kind, 0) + 1
        tag = f"{base}_{a.kind}" + (str(seen[a.kind]) if total[a.kind] > 1 else "")
        if saves and not saved and a.kind in ("tran", "dc", "op"):
            c.append("save all " + " ".join(saves))
            saved = True
        c.append(f"{a.kind} {a.args}".rstrip())

        if a.kind == "noise":
            # ngspice creates two plots per run: noiseN (spectra) and noiseN+1 (totals)
            k = seen["noise"] * 2 - 1
            c += [f"setplot noise{k}",
                  f"wrdata {tag}.csv onoise_spectrum inoise_spectrum",
                  f"write {tag}.raw",
                  f"setplot noise{k + 1}",
                  f"wrdata {tag}_total.csv onoise_total inoise_total",
                  "print onoise_total inoise_total"]
            continue

        sigs = [p.expr for p in probes]
        if a.kind == "ac":
            # verified: @r1[i] / @c1[i] do not exist after an AC run. A resistor current is
            # written as (v(a)-v(b))/R instead (Probe.ac); anything else is skipped.
            sigs = [p.ac or p.expr for p in probes]
            bad = [e for e in sigs if "@" in e]
            if bad:
                notes.append(f"AC analysis: device-current probe(s) {', '.join(bad)} skipped "
                             f"(ngspice has no @dev[i] after .AC; probe a voltage source, an "
                             f"inductor or a resistor instead)")
                sigs = [e for e in sigs if "@" not in e]
        if a.kind == "ac" and sigs:
            # db() of an exact zero is a fatal "argument out of range" in ngspice (verified;
            # happens for any probe on a node without AC excitation) -> floor at -600 dB
            cols = [f"20*log10(mag({e})+1e-30)" for e in sigs] + [f"ph({e})" for e in sigs]
            c.append(f"wrdata {tag}.csv " + " ".join(cols))
        elif a.kind in ("tran", "dc") and sigs:
            c.append(f"wrdata {tag}.csv " + " ".join(sigs))
        elif a.kind in ("tran", "dc", "ac"):
            c.append(f"wrdata {tag}.csv all")
        elif a.kind == "op" and sigs:
            # one row; an OP plot has no scale, so wrdata repeats the first signal as column 1
            c.append(f"wrdata {tag}.csv " + " ".join(sigs))
            c.append("print " + " ".join(sigs))
        elif a.kind == "tf":
            # transfer_function, output_impedance_at_<out>, <src>#input_impedance (one row)
            c.append(f"wrdata {tag}.csv all")
            c.append("print all")
        elif a.kind == "op":
            c.append("print all")
        else:
            notes.append(f".{a.kind.upper()} results are only written to the .raw file")
        c.append(f"write {tag}.raw")

        if interactive and sigs:
            groups: dict[int | None, list[str]] = {}
            for p in probes:
                e = p.ac if a.kind == "ac" and p.ac else p.expr
                if e in sigs:               # same filtering as the CSV (no @dev[i] after .AC)
                    groups.setdefault(p.group, []).append(e)
            for exprs in groups.values():
                if a.kind == "ac":
                    c.append("plot " + " ".join(f"20*log10(mag({e})+1e-30)" for e in exprs) + " xlog")
                else:
                    c.append("plot " + " ".join(exprs))
    c.append(".endc")
    return c, notes


# --------------------------------------------------------------------------- #
# Running ngspice and plotting
# --------------------------------------------------------------------------- #
def find_ngspice(explicit: str | None) -> str | None:
    """--ngspice, else the NGSPICE environment variable, else PATH, else common install folders."""
    explicit = explicit or os.environ.get("NGSPICE")
    if explicit:
        return explicit if os.path.exists(explicit) else shutil.which(explicit)
    for name in ("ngspice_con", "ngspice", "ngspice_con.exe", "ngspice.exe"):
        p = shutil.which(name)
        if p:
            return p
    for d in (r"C:\Spice64\bin", r"D:\Spice64\bin", r"C:\Program Files\Spice64\bin"):
        for exe in ("ngspice_con.exe", "ngspice.exe"):
            p = os.path.join(d, exe)
            if os.path.exists(p):
                return p
    return None


def prettify_csv_header(path: str, renames: dict[str, str] | None = None) -> None:
    """Make wrdata headers readable: 20*log10(mag(X)+1e-30) -> db(X); .TF vectors get role
    names (output_impedance_at_v(x) -> output_impedance, vin#input_impedance -> input_impedance)."""
    lines = open(path).read().splitlines()
    if not lines:
        return
    head = re.sub(r"20\*log10\(mag\((.*?)\)\+1e-30\)(?=\s|$)", r"db(\1)", lines[0])
    head = re.sub(r"(?i)\boutput_impedance_at_\S+", "output_impedance", head)
    head = re.sub(r"(?i)\S+#input_impedance\b", "input_impedance", head)
    for old, new in (renames or {}).items():     # AC stand-ins keep the probe's own name
        head = head.replace(old, new)
    if head != lines[0]:
        lines[0] = head
        open(path, "w").write("\n".join(lines) + "\n")


def control_outputs(netlist: str) -> list[tuple[str, str]]:
    """(analysis kind, file name) for every file the .control block writes, in run order."""
    out, kind, inside = [], "", False
    for l in netlist.splitlines():
        t = l.split()
        if not t:
            continue
        word = t[0].lower()
        if word == ".control":
            inside = True
        elif word == ".endc":
            inside = False
        elif inside and word in ANALYSES.values():
            kind = word
        elif inside and word in ("wrdata", "write") and len(t) > 1:
            out.append((kind, t[1]))
    return out


def clean_outputs(outdir: str, base: str) -> None:
    """Delete the results of earlier runs, so a failed run cannot leave old data that looks
    current (compare_results.py would happily pass against it)."""
    pat = re.compile(rf"{re.escape(base)}_(?:{'|'.join(ANALYSES.values())})\d*(?:_total)?"
                     rf"\.(?:csv|raw|png)", re.I)
    for fn in os.listdir(outdir):
        if pat.fullmatch(fn):
            os.remove(os.path.join(outdir, fn))


# PROBLEM lines are shown to the user; ERROR lines also make the run count as failed
PROBLEM_RE = re.compile(r"(?i)\berror\b|fatal|singular|no convergence|timestep too small")
ERROR_RE = re.compile(r"(?i)\berror\b|fatal")


def run_ngspice(netlist: str, exe: str) -> tuple[int, str, list[str]]:
    """Run ngspice in batch mode. Returns (exit code, version, problem lines from the log).

    ngspice exits with 0 even when a command in the .control block fails, so the caller must
    also look at the problem lines and at the files that should have been written."""
    log = os.path.splitext(netlist)[0] + ".log"
    if os.path.exists(log):
        os.remove(log)
    cwd = os.path.dirname(os.path.abspath(netlist))
    proc = subprocess.run([exe, "-b", "-o", log, os.path.basename(netlist)],
                          cwd=cwd, capture_output=True, text=True, errors="replace")
    version = re.search(r"ngspice-\S+", proc.stdout)
    lines = proc.stderr.splitlines()
    if os.path.exists(log):
        with open(log, errors="replace") as f:
            lines = f.read().splitlines() + lines
    problems = [l.rstrip() for l in lines if PROBLEM_RE.search(l)]
    return proc.returncode, version.group(0) if version else "version unknown", problems


def plot_csv(csv_path: str, kind: str) -> str | None:
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        print("matplotlib not installed - skipping PNG (pip install matplotlib)")
        return None
    rows = [l.split() for l in open(csv_path) if l.strip()]
    if len(rows) < 2:
        return None
    names, data = rows[0], rows[1:]
    cols = list(zip(*[[float(x) for x in r] for r in data]))
    x, ys = cols[0], cols[1:]
    ynames = names[1:]
    if kind == "noise":
        fig, ax = plt.subplots(figsize=(9, 5))
        for y, n in zip(ys, ynames):
            ax.loglog(x, y, label=n)
        ax.set_xlabel("frequency (Hz)")
        ax.set_ylabel("noise (V/sqrt(Hz))")
        ax.grid(True, which="both", alpha=.3)
        ax.legend()
    elif kind == "ac":
        half = len(ys) // 2
        fig, ax = plt.subplots(2, 1, sharex=True, figsize=(9, 6))
        for y, n in zip(ys[:half], ynames[:half]):
            ax[0].semilogx(x, y, label=n)
        for y, n in zip(ys[half:], ynames[half:]):
            ax[1].semilogx(x, y, label=n)
        ax[0].set_ylabel("magnitude (dB)")
        ax[1].set_ylabel("phase (deg)")
        ax[1].set_xlabel("frequency (Hz)")
        for a in ax:
            a.grid(True, which="both", alpha=.3)
            a.legend()
    else:
        fig, ax = plt.subplots(len(ys), 1, sharex=True, figsize=(9, 2.2 * len(ys) + 1))
        ax = [ax] if len(ys) == 1 else ax
        for a, y, n in zip(ax, ys, ynames):
            a.plot(x, y)
            a.set_ylabel(n)
            a.grid(True, alpha=.3)
        ax[-1].set_xlabel(names[0])
    fig.tight_layout()
    png = os.path.splitext(csv_path)[0] + ".png"
    fig.savefig(png, dpi=110)
    plt.close(fig)
    return png


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
@dataclass
class Result:
    netlist: str                                              # the .nsx
    rc: int
    text: str                                                 # report printed for this netlist
    csvs: list[tuple[str, str]] = field(default_factory=list)  # (analysis kind, path) written


def process(src: str, output: str | None, interactive: bool, exe: str | None) -> Result:
    """Convert one netlist and, when exe is given, run it. Prints nothing (safe in a thread)."""
    say: list[str] = []
    src = os.path.abspath(src)
    stem = os.path.splitext(os.path.basename(src))[0]
    out = os.path.abspath(output or os.path.join(os.path.dirname(src), f"{stem}_ngspice.cir"))
    outdir = os.path.dirname(out)
    base = os.path.splitext(os.path.basename(out))[0].replace("_ngspice", "")

    netlist, rep, analyses, probes = convert(read_text(src), os.path.dirname(src), base,
                                             interactive, outdir)
    os.makedirs(outdir, exist_ok=True)
    with open(out, "w", encoding="ascii", errors="replace", newline="\n") as f:
        f.write(netlist)

    say.append(f"Converted {src}\n      -> {out}")
    say.append(f"Analyses: {', '.join(f'.{a.kind} {a.args}' for a in analyses) or 'none'}")
    say.append(f"Probes:   {', '.join(p.expr for p in probes) or 'none'}")
    say.append("Rules applied:")
    say.append(rep.text())
    if not exe:
        return Result(src, 0, "\n".join(say))

    outputs = control_outputs(netlist)
    clean_outputs(outdir, base)
    rc, version, problems = run_ngspice(out, exe)
    say.append(f"\nRan {exe} ({version})")
    say.append(f"ngspice exit code {rc}; log: {os.path.splitext(out)[0]}.log")
    if problems:
        say.append("ngspice reported problems:")
        say += [f"    {p}" for p in problems[:10]]
    missing = [fn for _, fn in outputs if not os.path.exists(os.path.join(outdir, fn))]
    if missing:
        say.append(f"result file(s) not written: {', '.join(missing)}")
    csvs = [(k, os.path.join(outdir, fn)) for k, fn in outputs
            if fn.endswith(".csv") and fn not in missing]
    for kind, path in csvs:
        if kind in ("ac", "tf"):
            prettify_csv_header(path, {p.ac: p.expr for p in probes if p.ac})
    if rc == 0 and (missing or any(ERROR_RE.search(p) for p in problems)):
        rc = 1
    say.append("FAILED: see the problems above and the log" if rc else "OK")
    return Result(src, rc, "\n".join(say), csvs)


def expand(patterns: list[str]) -> list[str]:
    """Expand wildcards here, because the Windows shells pass them through unexpanded."""
    paths: list[str] = []
    for p in patterns:
        hits = sorted(glob.glob(p)) if any(c in p for c in "*?[") else []
        paths += hits or [p]
    return paths


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Convert Altium .nsx netlists to ngspice")
    ap.add_argument("netlist", nargs="+",
                    help="Altium .nsx file(s); wildcards such as examples\\*.nsx are expanded")
    ap.add_argument("-o", "--output", help="output .cir path, one netlist only "
                                           "(default: <name>_ngspice.cir next to the .nsx)")
    ap.add_argument("--run", action="store_true", help="run ngspice (batch) after converting")
    ap.add_argument("--ngspice", help="path to ngspice_con.exe (default: the NGSPICE environment "
                                      "variable, else PATH, else Spice64 folders)")
    ap.add_argument("--png", action="store_true", help="plot the CSV results to PNG (needs --run)")
    ap.add_argument("--interactive", action="store_true",
                    help="add plot commands to the control block (for interactive ngspice)")
    ap.add_argument("-j", "--jobs", type=int, default=os.cpu_count() or 1,
                    help="netlists simulated at the same time (default: number of CPUs)")
    args = ap.parse_args(argv)

    paths = expand(args.netlist)
    if args.output and len(paths) > 1:
        ap.error("-o/--output works with a single netlist")
    exe = None
    if args.run:
        exe = find_ngspice(args.ngspice)
        if not exe:
            print("Could not find ngspice. Pass --ngspice <full path to ngspice_con.exe> or set "
                  "the NGSPICE environment variable.")
            return 2

    def one(path: str) -> Result:
        try:
            return process(path, args.output, args.interactive, exe)
        except (OSError, ValueError) as e:                   # missing file, empty netlist
            return Result(os.path.abspath(path), 2, f"{path}: {e}")

    results = []
    jobs = max(1, min(args.jobs, len(paths)))
    with ThreadPoolExecutor(jobs) as pool:
        for i, r in enumerate(pool.map(one, paths)):      # in input order, as they finish
            print(("\n" + "=" * 78 + "\n" if i else "") + r.text)
            if args.png:                                    # matplotlib stays on this thread
                for kind, csv_path in r.csvs:
                    png = plot_csv(csv_path, kind)
                    if png:
                        print("plot:", png)
            results.append(r)

    if len(results) > 1:
        print("\n" + "=" * 78 + "\nSummary:")
        for r in results:
            print(f"  {'OK    ' if r.rc == 0 else 'FAILED'}  {os.path.basename(r.netlist)}")
        print(f"{sum(r.rc == 0 for r in results)}/{len(results)} OK")
    return next((r.rc for r in results if r.rc), 0)


if __name__ == "__main__":
    sys.exit(main())
