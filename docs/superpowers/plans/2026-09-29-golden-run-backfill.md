# Golden-Run Operating-Point Backfill — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The fault-free (golden) run measures every part's stress voltage, LED current and dissipated power, and backfills them into the Acceleration step with provenance. Combined with the user's ambient temperature and R_th, they derive each part's own temperature. The user's entries are never overwritten.

**Architecture:**
- **Probes:** the server builds per-part operating-point probes from the netlist inventory.
- **Golden deck:** deck 0 `.save`s their vectors (or saves everything when an inline IC needs pin currents).
- **Reduction:** the same Python reduction that measures detection signals computes average, peak, rms and power per part, on the runner or the server. Altium's `.sdf` is reduced by the same function; Altium's native device power (`p(x)`) is used where it exists.
- **Simulators:** LTspice and Altium both. Each dialect names its own output requests (LTspice `.save`, Altium `.PLOT`). On Altium, ICs get their supply voltage but no power.
- **Storage:** results are stored on the run and applied to each matched component's new `operatingPoint` envelope field.
- **Frontend:** the Acceleration adapters use it as defaults, tagged `Golden run`, and derive θ through the engine's θ methods, including a new `derating` method.

**Tech Stack:** FastAPI, Pydantic v2, NumPy, spicelib, LTspice 26 and Altium Designer (both installed here: `LTspice.exe` 26.0.2, `C:\Program Files\Altium\ADDevelop\X2.exe`), pytest; Next.js 16, React 19 (React Compiler lint), Mantine v8, `tsx --test`.

**Spec:** `docs/planning/feature-10-golden-run-backfill.md` (D1–D18). Depends on feature 9 (`docs/planning/feature-09-modes-from-type.md`, its step order and `FailureModesService`).

**Repos and branches:**
- Branch `feature/golden-backfill`, created in both worktrees (`SLIKWORKS/_wt-accel-backend`, `SLIKWORKS/_wt-accel-frontend`) from the finished `feature/modes-from-type` HEAD.
- Backend tests: `cd _wt-accel-backend && PYTHONPATH=. ../backend-reliability-standards/venv/Scripts/python -m pytest <path> -q`.
- Frontend: `npm run test:unit`, `npx tsc --noEmit`, `npx eslint <files>`.
- LTspice is installed at `C:\Users\SundaraSasiKoushikDi\AppData\Local\Programs\ADI\LTspice\LTspice.exe` (26.0.2), so the integration test runs here.

## Global Constraints

- Commit author `koushik@safelinkinnovations.com`. Never pass `--no-verify`. Never add `fcu.gbr` or `live_fmeda_result.json`.
- Never touch the main checkouts. They hold uncommitted work: Altium engine edits, a `RUNNER_VERSION` 1.1.2 bump, and frontend `Phase4Simulation` / `FaultWaveChart` edits.
- No push or merge; that is the user's call. At integration, this branch's `RUNNER_VERSION = "1.2.0"` must stack above the user's pending 1.1.2.
- **Altium sequencing** (spec D7): `app/services/simulators/altium/engine.py` is touched **only in Task 4A**. Task 4A starts only after the user's uncommitted Altium work (`altium/engine.py`, `tests/test_altium_engine.py`, `RUNNER_VERSION` 1.1.2) is committed and pushed to `origin/feature/collaboration`. First rebase `feature/golden-backfill` onto it (fast-forward the stack), then edit. If that commit has not landed when Task 4A comes up, **stop and ask the user**: this is the one blocking dependency. Every other task never passes operating-point arguments to an engine without `capabilities.op_point`.
- **No simulator name literals in `app/`** (`tests/test_no_simulator_name_branching.py`). Capability flags decide, never names.
- The circuit and its `.tran` are never modified. The only deck change is on deck 0: `.save` lines, or save-all.
- Numbers of every standard stay unchanged. The golden suites and `tests/test_legacy_paths_unchanged.py` stay green. Existing failures: 14 pre-existing taxonomy failures; add none.
- **Additive protocol keys only** (`opPoint`, `opPointSaveAll`). An older runner must still complete a campaign.
- **Pass new keyword arguments only when there is something to pass** (`op_point` non-empty). Existing fake executors and engines in the tests keep their current signatures.
- Frontend:
  - `Phase4Simulation.tsx` changes stay minimal (Task 10), because the user has uncommitted edits there.
  - React Compiler rules apply: no ref access in render, and no synchronous setState in an effect body.
  - Neutral copy; colour only for action.
- Quantity keys exactly: `u.avg` `u.peak` `u.rms` `i.avg` `i.rms` `p.avg` `uce.avg` `uce.peak` `uce.rms` `ube.avg` `ic.avg` `ib.avg` `uds.avg` `uds.peak` `uds.rms` `id.avg` `supply.avg` `supply.peak`.
- Operating-point field keys exactly: `uOp` `iOp` `pOp` (golden) and `thetaAmb` `rTh` `thetaBr` (user).

## Review Focus

1. **A BOM designator `U1` against an LTspice card `XU1`** must match; so must `R1` against `R1`, and a card with `§` against the stripped BOM name. A BOM row with no card gets nothing and is listed in the warnings. Task 7 test `test_bom_u1_matches_card_xu1_and_missing_rows_are_listed`.
2. **A re-run after the user typed a value** must not overwrite it, while untouched golden fields update. Task 7 test `test_a_user_field_survives_a_rerun_and_golden_fields_refresh`.
3. **An old runner that ignores `opPoint`** must still complete the campaign, and the run reads `runner_outdated`. Task 6 test `test_an_old_runner_without_op_point_marks_runner_outdated`.
4. **A probe whose vector is missing** from the `.raw` (a model that hides a current, or a node LTspice renamed) yields a note, not an exception, and its other quantities still compute. Task 3 test `test_a_missing_vector_is_a_note_not_a_crash`.
5. **An IC on an Altium netlist** gets its supply voltage and a note "IC power is not available from Altium", never a failed deck and never a guessed power. On LTspice, save-all still parses only the wanted vectors (`test_save_all_still_parses_only_the_wanted_vectors`, Task 4). Task 4A test `test_altium_ic_gets_supply_but_no_power`.

---

### Task 1: The `derating` θ method (engine, spec D13)

**Files:**
- Modify: `app/models/failure_rate.py`: add `ThetaOpDerating` to the `theta_op` union, and `"derating"` to `FailureRateBreakdown.theta_op_method` (line ~712).
- Modify: `app/standards/inputs.py` (`collapse_theta_op`) and the `ThetaOpMethod` literal wherever it is defined (`grep -rn "ThetaOpMethod = " app`).
- Test: `tests/test_theta_derating.py` (new)

**Interfaces:** Produces the request shape `{"method": "derating", "theta_amb", "theta_max", "theta_br", "p_op", "p_rat"}`, where θ_op = θ_amb + (θ_max − θ_br)·p_op/p_rat and the method is reported as `"derating"`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_theta_derating.py
"""Feature 10, D13: SN 29500-4 §4.2 resistor self-heating with the datasheet knee."""
import pytest
from pydantic import ValidationError

from app.models.failure_rate import FailureRateRequest
from app.standards.inputs import collapse_theta_op


def _req(**top):
    return FailureRateRequest.model_validate({
        "base_norm": "Custom", "operating_norm": "IEC61709", "modes_norm": "Custom",
        "lambda_ref": 1.0,
        "component": {"component_class": "resistor", "technology": "metal_film", "subtype": "standard"},
        "theta_op": {"method": "derating", **top}})


def test_derating_adds_the_knee_based_rise():
    theta, method = collapse_theta_op(_req(theta_amb=40.0, theta_max=155.0, theta_br=70.0, p_op=0.125, p_rat=0.25))
    assert method == "derating"
    assert theta == pytest.approx(40.0 + (155.0 - 70.0) * 0.5)


def test_a_knee_above_the_maximum_is_rejected():
    with pytest.raises(ValidationError):
        _req(theta_amb=40.0, theta_max=70.0, theta_br=100.0, p_op=0.1, p_rat=0.25)


def test_the_breakdown_reports_the_method():
    from app.deps import get_failure_rate_service
    bd = get_failure_rate_service().calculate(
        _req(theta_amb=40.0, theta_max=155.0, theta_br=70.0, p_op=0.1, p_rat=0.25)).breakdown
    assert bd.theta_op_method == "derating"
    assert bd.theta_op == pytest.approx(40.0 + 85.0 * 0.4)
```

- [ ] **Step 2: Run; expect a validation failure** (unknown method)

- [ ] **Step 3: Implement**

```python
# app/models/failure_rate.py, next to ThetaOpResistorComputed
class ThetaOpDerating(BaseModel):
    """theta_op = theta_amb + (theta_max - theta_br) * (P_op / P_rat)
    (SN 29500-4 section 4.2, feature 10 D13). theta_br is the break point of the
    datasheet's power-derating curve; IEC 61709 eq. 27 is the special case
    theta_br = 40 (resistor_computed)."""
    method: Literal["derating"]
    theta_amb: float = Field(..., description="operating ambient temperature (deg C)")
    theta_max: float = Field(..., description="maximum permissible element temperature (deg C)")
    theta_br: float = Field(..., description="break point of the power-derating curve (deg C)")
    p_op: float = Field(..., ge=0.0, description="operating power dissipation (W)")
    p_rat: float = Field(..., gt=0.0, description="rated power dissipation (W)")

    @model_validator(mode="after")
    def _knee_below_max(self):
        if self.theta_br >= self.theta_max:
            raise ValueError("theta_br must be below theta_max")
        return self
```

Add `ThetaOpDerating` to the discriminated union that `FailureRateRequest.theta_op` uses; find it with `grep -n "ThetaOpResistorComputed" app/models/failure_rate.py`. Add `"derating"` to the `theta_op_method` Literal on the breakdown and to `ThetaOpMethod`. In `collapse_theta_op`, before the resistor fallback:

```python
    if top.method == "derating":   # SN 29500-4 4.2, feature 10 D13
        return top.theta_amb + (top.theta_max - top.theta_br) * (top.p_op / top.p_rat), "derating"
```

Import `model_validator` if the module does not already.

- [ ] **Step 4: Run the new tests, `tests/test_legacy_paths_unchanged.py` and `tests/test_sn29500_*.py`; expect a pass**

- [ ] **Step 5: Commit**: `git commit -m "Add the derating θ method: SN 29500-4 resistor self-heating with the datasheet knee"`

---

### Task 2: The operating-point model and probe builder (backend, D2, D3, D5)

**Files:**
- Create: `app/models/operating_point.py`
- Create: `app/services/operating_point/__init__.py` (empty) and `app/services/operating_point/probes.py`
- Modify: `app/services/simulators/base.py` (the `Dialect` protocol gains `op_point_names`), `app/services/simulators/dialects/ltspice_dialect.py`, and `app/services/simulators/dialects/altium_dialect.py` (`op_point_names`, `request_expressions`). **Not** `altium/engine.py`.
- Create: `tests/fixtures/op_point_demo.net` and `tests/fixtures/altium/op_point_demo.nsx` (below)
- Test: `tests/test_op_probes.py` (new)

**Interfaces:**
- Produces:
  - `OpProbe(ref, card, kind: Literal["two","bjt","fet","ic"], nodes: dict[str,str], currents: dict[str,str], power: Optional[str], requests: list[str], supply: Optional[list[str]], pin_names_known: bool)`:
    - `currents` and `power` are **wave names as the simulator writes them** (compared lower-case);
    - `requests` are the **output-request expressions** to write into the deck for this probe's currents and power. Voltages are requested as `V(net)` by `probe_vectors`.
  - `Dialect.op_point_names(kind: str, card: str, pin_labels: list[str], pin_names_known: bool) -> dict` returning `{"requests": [...], "currents": {role: wave}, "power": wave | None}`, implemented by both dialects:
    - **LTspice** (`dialects/ltspice_dialect.py`):
      - two: `{"requests": ["I(R1)"], "currents": {"a": "I(R1)"}, "power": None}`;
      - bjt: `Ic(Q1)`, `Ib(Q1)`;
      - fet: `Id(M1)`;
      - ic with names: `Ix(xu1:<pin>)` per pin (empty without names).
    - **Altium** (`dialects/altium_dialect.py`), with `sch = self.to_schematic(card)`:
      - two: `{"requests": [f"i({sch})", f"{sch}[p]"], "currents": {"a": f"i({sch.lower()})"}, "power": f"p({sch.lower()})"}`;
      - two on a **diode** card: `D1[id]` read back as `id(d1)` (Altium writes no `i(D1)`; verified 2026-09-29);
      - bjt: requests `[f"{sch}[ic]", f"{sch}[ib]", f"{sch}[p]"]`, waves `ic(q1)`, `ib(q1)`, power `p(q1)`;
      - fet: requests `[f"{sch}[id]", f"{sch}[p]"]`, wave `id(m1)`, power `p(m1)`;
      - ic: nothing (spec §2: Altium exposes no subcircuit current or power).
  - `AltiumDialect.request_expressions(netlist: str, exprs: list[str]) -> str`: a public wrapper over `_ensure_probed` for raw expressions (Task 4A uses it).
  - `OpResult(kind, q: dict[str, float], pair: Optional[list[str]], pair_by: Optional[str], notes: list[str])` (aliases camelCase).
  - `build_probes(netlist: str, dialect) -> tuple[list[OpProbe], bool]`, where the bool is `needs_save_all`: true only when some ic probe has pin currents (LTspice with an inline `.subckt`).
  - Constants `GOLDEN_KEYS = ("uOp", "iOp", "pOp")`, `USER_KEYS = ("thetaAmb", "rTh", "thetaBr")`, `OP_FIELD_KEYS = GOLDEN_KEYS + USER_KEYS`.

- [ ] **Step 1: Add the fixture netlist** (own content, from the 2026-09-29 LTspice check)

```spice
* tests/fixtures/op_point_demo.net -- feature 10 golden-run fixture
V1 vcc 0 12
V2 in 0 SINE(2 1 1k)
R1 vcc c 1k
C1 vcc 0 10u
Q1 c b 0 QN
R2 in b 10k
M1 vcc g s s NM
R3 s 0 100
V3 g 0 5
D1 vcc dk DX
R4 dk 0 2k
XU1 vcc 0 a LOAD
.subckt LOAD VCC GND OUT
Rl VCC OUT 500
Ro OUT GND 500
.ends LOAD
.model QN NPN(BF=100)
.model NM NMOS(VTO=2 KP=1m)
.model DX D
.tran 0 5m 0 5u
.end
```

The Altium twin, the exact deck of the 2026-09-29 Altium check (spec §2), in Altium's own card style:

```spice
opspike
*SPICE Netlist generated by Advanced Sim server
.options MixedSimGenerated
*Schematic Netlist:
VV1 VCC 0 12
RR1 VCC C 1K
CC1 VCC 0 10U
QQ1 C B 0 QN
RR2 VCC B 100K
MM1 VCC G S S NM
RR3 S 0 100
VV3 G 0 5
DD1 VCC DK DX
RR4 DK 0 2K
XU1 VCC 0 A LOAD
.SUBCKT LOAD VCC GND OUT
RL VCC OUT 500
RO OUT GND 500
.ENDS LOAD
.MODEL QN NPN(BF=100)
.MODEL NM NMOS(VTO=2 KP=1M)
.MODEL DX D
*Selected Circuit Analyses:
.TRAN 1E-5 1E-3
.END
```

- [ ] **Step 2: Write the failing tests**

```python
# tests/test_op_probes.py
from pathlib import Path

from app.services.operating_point.probes import build_probes
from app.services.simulators.registry import get

NET = (Path(__file__).parent / "fixtures" / "op_point_demo.net").read_text()


def _probes():
    return build_probes(NET, get("ltspice").dialect)


def test_every_part_gets_a_probe_by_its_card_letter():
    probes, save_all = _probes()
    by = {p.card: p for p in probes}
    assert by["R1"].kind == "two" and by["R1"].nodes == {"a": "vcc", "b": "c"}
    assert by["R1"].currents == {"a": "I(R1)"} and by["R1"].requests == ["I(R1)"] and by["R1"].power is None
    assert by["Q1"].kind == "bjt" and by["Q1"].nodes == {"c": "c", "b": "b", "e": "0"}
    assert by["Q1"].currents == {"c": "Ic(Q1)", "b": "Ib(Q1)"}
    assert by["M1"].kind == "fet" and by["M1"].currents == {"d": "Id(M1)"}
    assert "V1" not in by and "V2" not in by          # sources are not parts
    assert save_all is True                             # XU1 has an inline .subckt


def test_an_inline_subcircuit_gets_named_pins_currents_and_its_supply_pair():
    probes, _ = _probes()
    u1 = next(p for p in probes if p.card == "XU1")
    assert u1.kind == "ic" and u1.pin_names_known
    assert u1.nodes == {"vcc": "vcc", "gnd": "0", "out": "a"}
    assert u1.currents == {"vcc": "Ix(xu1:vcc)", "gnd": "Ix(xu1:gnd)", "out": "Ix(xu1:out)"}
    assert u1.supply == ["vcc", "gnd"]


def test_a_library_subcircuit_has_positional_pins_and_no_save_all():
    net = "* t\nV1 a 0 5\nXU2 a 0 b OPAMP\n.lib opamp.lib\n.tran 1m\n.end\n"
    probes, save_all = build_probes(net, get("ltspice").dialect)
    u2 = probes[0]
    assert u2.nodes == {"p1": "a", "p2": "0", "p3": "b"} and not u2.pin_names_known
    assert u2.currents == {} and u2.supply is None and save_all is False

def test_altium_probes_use_schematic_names_its_power_wave_and_skip_ic_currents():
    net = (Path(__file__).parent / "fixtures" / "altium" / "op_point_demo.nsx").read_text()
    probes, save_all = build_probes(net, get("altium").dialect)
    by = {p.ref: p for p in probes}
    assert by["R1"].card == "RR1" and by["R1"].currents == {"a": "i(r1)"}
    assert by["R1"].power == "p(r1)" and by["R1"].requests == ["i(R1)", "R1[p]"]
    assert by["Q1"].requests == ["Q1[ic]", "Q1[ib]", "Q1[p]"] and by["Q1"].power == "p(q1)"
    assert by["M1"].currents == {"d": "id(m1)"}
    assert by["D1"].requests == ["D1[id]", "D1[p]"] and by["D1"].currents == {"a": "id(d1)"}
    assert by["U1"].kind == "ic" and by["U1"].currents == {} and by["U1"].power is None
    assert by["U1"].supply == ["vcc", "gnd"]          # pin names still come from the inline .SUBCKT
    assert save_all is False
```

(Check that `AltiumDialect.to_schematic("XU1")` returns `"U1"`, and adjust the `by["U1"]` key to what it really returns, per its docstring at `altium_dialect.py:210`.)

(`get("ltspice")` in a **test** is fine: the no-name rule scans `app/` only.)

- [ ] **Step 3: Implement the model**

```python
# app/models/operating_point.py
"""Feature 10: the golden run's per-part operating point (spec D2-D4, D10)."""
from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

GOLDEN_KEYS: tuple[str, ...] = ("uOp", "iOp", "pOp")
USER_KEYS: tuple[str, ...] = ("thetaAmb", "rTh", "thetaBr")
OP_FIELD_KEYS: tuple[str, ...] = GOLDEN_KEYS + USER_KEYS
OP_RANGES: dict[str, tuple[float, float]] = {
    "uOp": (0.0, 20000.0), "iOp": (0.0, 100.0), "pOp": (0.0, 10000.0),
    "thetaAmb": (-60.0, 250.0), "rTh": (0.0, 5000.0), "thetaBr": (-60.0, 400.0),
}


class OpProbe(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    ref: str                                   # the BOM-facing designator
    card: str                                  # the netlist card name
    kind: Literal["two", "bjt", "fet", "ic"]
    nodes: dict[str, str]                      # role or pin label -> net
    currents: dict[str, str] = Field(default_factory=dict)   # role -> wave name as written
    power: Optional[str] = None                # the simulator's own power wave, if any
    requests: list[str] = Field(default_factory=list)       # output requests for currents/power
    supply: Optional[list[str]] = None         # [pos, neg] pin labels, when named
    pin_names_known: bool = Field(False, alias="pinNamesKnown")


class OpResult(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    kind: str
    q: dict[str, float] = Field(default_factory=dict)
    pair: Optional[list[str]] = None
    pair_by: Optional[Literal["names", "extremes"]] = Field(None, alias="pairBy")
    notes: list[str] = Field(default_factory=list)


def apply_op_patch(stored: Optional[dict[str, Any]],
                   patch: dict[str, Optional[dict[str, Any]]]) -> dict[str, Any]:
    """A user's edit: key -> None deletes, key -> {value} sets it as source 'user'."""
    out = {k: dict(v) for k, v in (stored or {}).items() if isinstance(v, dict)}
    for key, p in patch.items():
        if key not in OP_FIELD_KEYS:
            raise ValueError(f"unknown operatingPoint field {key!r}")
        if p is None:
            out.pop(key, None)
            continue
        v = float(p["value"])
        lo, hi = OP_RANGES[key]
        if not (lo <= v <= hi):
            raise ValueError(f"{key}={v} is outside {lo}..{hi}")
        out[key] = {"value": v, "source": "user", "evidence": "entered by the user"}
    return out


def merge_golden(stored: Optional[dict[str, Any]], golden: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """D11: golden fields replaced, user fields never touched, a golden field
    the new run no longer measures is dropped."""
    out = {k: dict(v) for k, v in (stored or {}).items()
           if isinstance(v, dict) and v.get("source") == "user"}
    for key, f in golden.items():
        if key in out:          # the user's own value wins
            continue
        out[key] = f
    return out
```

- [ ] **Step 4: Implement `probes.py`**

```python
# app/services/operating_point/probes.py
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


def build_probes(netlist: str, dialect) -> tuple[list[OpProbe], bool]:
    probes: list[OpProbe] = []
    save_all = False
    for comp in build_inventory(netlist).components:
        letter = (comp.ctype or "").upper()
        card = comp.designator
        ref = dialect.to_schematic(card)
        n = comp.nodes
        def add(kind: str, nodes: dict[str, str], known: bool = False, supply=None) -> None:
            names = dialect.op_point_names(kind, card, list(nodes), known)
            probes.append(OpProbe(ref=ref, card=card, kind=kind, nodes=nodes,
                                  currents=names["currents"], power=names["power"],
                                  requests=names["requests"], supply=supply, pin_names_known=known))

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
    save_all = any(p.kind == "ic" and p.currents for p in probes)
    return probes, save_all
```

`dialect.to_schematic` is `normalize_designator` on LTspice (`ltspice_dialect.py:40`) and strips Altium's doubled letter (`altium_dialect.py:210`).

The two `op_point_names` implementations:

```python
# dialects/ltspice_dialect.py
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

# dialects/altium_dialect.py
    def op_point_names(self, kind, card, pin_labels, pin_names_known):
        """Feature 10: Altium .PLOT expressions against the SCHEMATIC designator,
        and the .sdf wave names they produce (verified 2026-09-29, spec 2).
        Altium computes device power itself ([p]); it exposes nothing for a
        subcircuit instance."""
        sch = self.to_schematic(card)
        low = sch.lower()
        if kind == "two":
            if sch[:1].upper() == "D":     # a diode's current is its [id] parameter: i(D1) is not written
                return {"requests": [f"{sch}[id]", f"{sch}[p]"],
                        "currents": {"a": f"id({low})"}, "power": f"p({low})"}
            return {"requests": [f"i({sch})", f"{sch}[p]"],
                    "currents": {"a": f"i({low})"}, "power": f"p({low})"}
        if kind == "bjt":
            return {"requests": [f"{sch}[ic]", f"{sch}[ib]", f"{sch}[p]"],
                    "currents": {"c": f"ic({low})", "b": f"ib({low})"}, "power": f"p({low})"}
        if kind == "fet":
            return {"requests": [f"{sch}[id]", f"{sch}[p]"],
                    "currents": {"d": f"id({low})"}, "power": f"p({low})"}
        return {"requests": [], "currents": {}, "power": None}

    def request_expressions(self, netlist: str, exprs: list[str]) -> str:
        """Feature 10: probe raw expressions (e.g. Q1[ic]) the way request_outputs
        probes signals -- additive and idempotent."""
        return _ensure_probed(netlist, list(exprs))
```

Add `op_point_names` to the `Dialect` protocol in `base.py`, with a docstring. Read `_ensure_probed` before relying on it. The spec §2 check wrote `.PLOT {Q1[ic]} =PLOT(1) =AXIS(1)` lines and they worked; make sure `request_expressions` produces the same line shape.

- [ ] **Step 5: Run the tests; expect a pass**

- [ ] **Step 6: Commit**: `git commit -m "Build per-part operating-point probes from the netlist inventory"`

---

### Task 3: The operating-point reducer (shared by server and runner, D4)

**Files:**
- Create: `app/services/simulators/op_point.py`
- Test: `tests/test_op_point_reduce.py` (new)

**Interfaces:**
- Consumes: `OpProbe`, `OpResult` (Task 2); `measure_signal` (`ltspice.py`).
- Produces:
  - `probe_vectors(probes) -> list[str]`: every `V(net)` except net `0`, plus each probe's `requests` (current and power requests in the simulator's own syntax), de-duplicated, in order.
  - `reduce_op_point(x, data: dict[str, np.ndarray], probes, tsettle) -> dict[str, dict]`: `ref` → `OpResult.model_dump(by_alias=True)`. `data` keys are lower-case vector names.

- [ ] **Step 1: Write the failing tests** (synthetic data, exact arithmetic)

```python
# tests/test_op_point_reduce.py
import numpy as np
import pytest

from app.models.operating_point import OpProbe
from app.services.simulators.op_point import probe_vectors, reduce_op_point

T = np.linspace(0.0, 1.0, 2001)
TWO = OpProbe(ref="R1", card="R1", kind="two", nodes={"a": "n1", "b": "n2"}, currents={"a": "I(R1)"},
              requests=["I(R1)"])


def test_vectors_skip_ground_and_deduplicate():
    q1 = OpProbe(ref="Q1", card="Q1", kind="bjt", nodes={"c": "n1", "b": "b", "e": "0"},
                 currents={"c": "Ic(Q1)", "b": "Ib(Q1)"}, requests=["Ic(Q1)", "Ib(Q1)"])
    assert probe_vectors([TWO, q1]) == ["V(n1)", "V(n2)", "I(R1)", "V(b)", "Ic(Q1)", "Ib(Q1)"]


def test_two_terminal_avg_peak_rms_and_power_multiplied_before_averaging():
    u = 5.0 + np.sin(2 * np.pi * 10 * T)           # 5 V DC + 1 V ripple
    i = u / 1000.0
    data = {"time": T, "v(n1)": u, "v(n2)": np.zeros_like(T), "i(r1)": i}
    r = reduce_op_point(T, data, [TWO], 0.0)["R1"]
    assert r["q"]["u.avg"] == pytest.approx(5.0, abs=1e-3)
    assert r["q"]["u.peak"] == pytest.approx(6.0, abs=1e-3)
    assert r["q"]["p.avg"] == pytest.approx((25.0 + 0.5) / 1000.0, rel=1e-3)   # not 25/1000


def test_bjt_power_includes_the_base_term():
    q1 = OpProbe(ref="Q1", card="Q1", kind="bjt", nodes={"c": "c", "b": "b", "e": "0"},
                 currents={"c": "Ic(Q1)", "b": "Ib(Q1)"})
    data = {"time": T, "v(c)": np.full_like(T, 6.0), "v(b)": np.full_like(T, 0.7),
            "ic(q1)": np.full_like(T, 0.01), "ib(q1)": np.full_like(T, 1e-4)}
    r = reduce_op_point(T, data, [q1], 0.0)["Q1"]
    assert r["q"]["uce.peak"] == pytest.approx(6.0)
    assert r["q"]["p.avg"] == pytest.approx(6.0 * 0.01 + 0.7 * 1e-4)


def test_ic_supply_by_names_and_power_from_pin_currents():
    u1 = OpProbe(ref="XU1", card="XU1", kind="ic", nodes={"vcc": "vcc", "gnd": "0", "out": "a"},
                 currents={"vcc": "Ix(xu1:vcc)", "gnd": "Ix(xu1:gnd)", "out": "Ix(xu1:out)"},
                 supply=["vcc", "gnd"], pin_names_known=True)
    data = {"time": T, "v(vcc)": np.full_like(T, 12.0), "v(a)": np.full_like(T, 6.0),
            "ix(xu1:vcc)": np.full_like(T, 0.012), "ix(xu1:gnd)": np.full_like(T, -0.012),
            "ix(xu1:out)": np.zeros_like(T)}
    r = reduce_op_point(T, data, [u1], 0.0)["XU1"]
    assert r["q"]["supply.avg"] == pytest.approx(12.0) and r["pairBy"] == "names"
    assert r["q"]["p.avg"] == pytest.approx(0.144)


def test_ic_without_names_uses_the_extremes_and_says_so():
    u2 = OpProbe(ref="XU2", card="XU2", kind="ic", nodes={"p1": "a", "p2": "0", "p3": "b"})
    data = {"time": T, "v(a)": np.full_like(T, 5.0), "v(b)": np.full_like(T, 2.5)}
    r = reduce_op_point(T, data, [u2], 0.0)["XU2"]
    assert r["pair"] == ["p1", "p2"] and r["pairBy"] == "extremes"
    assert r["q"]["supply.avg"] == pytest.approx(5.0)
    assert "p.avg" not in r["q"] and any("power" in n for n in r["notes"])


def test_a_simulator_power_wave_is_used_when_present():
    """Altium writes p(r1) itself; it wins over v*i (deliberately different here)."""
    alt = OpProbe(ref="R1", card="RR1", kind="two", nodes={"a": "n1", "b": "0"},
                  currents={"a": "i(r1)"}, power="p(r1)", requests=["i(R1)", "R1[p]"])
    data = {"time": T, "v(n1)": np.full_like(T, 2.0), "i(r1)": np.full_like(T, 0.001),
            "p(r1)": np.full_like(T, 0.5)}
    assert reduce_op_point(T, data, [alt], 0.0)["R1"]["q"]["p.avg"] == pytest.approx(0.5)


def test_a_missing_power_wave_falls_back_to_v_times_i_with_a_note():
    alt = OpProbe(ref="R1", card="RR1", kind="two", nodes={"a": "n1", "b": "0"},
                  currents={"a": "i(r1)"}, power="p(r1)", requests=["i(R1)", "R1[p]"])
    data = {"time": T, "v(n1)": np.full_like(T, 2.0), "i(r1)": np.full_like(T, 0.001)}
    r = reduce_op_point(T, data, [alt], 0.0)["R1"]
    assert r["q"]["p.avg"] == pytest.approx(0.002) and any("p(r1)" in n for n in r["notes"])


def test_a_missing_vector_is_a_note_not_a_crash():
    data = {"time": T, "v(n1)": np.full_like(T, 3.0), "v(n2)": np.zeros_like(T)}   # no I(R1)
    r = reduce_op_point(T, data, [TWO], 0.0)["R1"]
    assert r["q"]["u.peak"] == pytest.approx(3.0)
    assert "p.avg" not in r["q"] and any("I(R1)" in n for n in r["notes"])


def test_tsettle_excludes_the_startup():
    u = np.where(T < 0.5, 100.0, 5.0)
    data = {"time": T, "v(n1)": u, "v(n2)": np.zeros_like(T), "i(r1)": u / 1e3}
    assert reduce_op_point(T, data, [TWO], 0.5)["R1"]["q"]["u.peak"] == pytest.approx(5.0)
```

- [ ] **Step 2: Run; expect an ImportError**

- [ ] **Step 3: Implement**

```python
# app/services/simulators/op_point.py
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
            if p.pin_names_known and p.currents and len(present) == len(p.nodes):
                curs = {lab: i(lab) for lab in p.nodes}
                if all(c is not None for c in curs.values()):
                    put("p", sum(present[lab] * curs[lab] for lab in p.nodes), ("avg",))
            else:
                res.notes.append("IC power not measured: this simulator or netlist gives no pin currents")
        out[p.ref] = res.model_dump(by_alias=True)
    return out
```

- [ ] **Step 4: Run the tests; expect a pass**

- [ ] **Step 5: Commit**: `git commit -m "Reduce each part's voltage, current and power from one transient run"`

---

### Task 4: LTspice measures the operating point on the golden deck (D3, D7)

**Files:**
- Modify: `app/services/simulators/base.py`:
  - `EngineCapabilities.op_point: bool = False`;
  - `SimResult.op_point: Optional[dict[str, dict]] = None`.
- Modify: `app/services/simulators/ltspice.py`:
  - `LTspiceEngine.capabilities` gets `op_point=True`;
  - `prepare_deck(netlist, signals, extra=(), save_all=False)`;
  - `run_deck(..., op_point=None, op_point_save_all=False)`.
- Modify: `app/services/simulators/per_deck.py`: `run_campaign(..., op_point=None, op_point_save_all=False)` forwards to the golden deck only.
- Test: `tests/test_op_point_ltspice.py` (new; the integration part is skipped without LTspice)

**Interfaces:**
- Consumes: `probe_vectors` and `reduce_op_point` (Task 3), `build_probes` (Task 2).
- Produces: `SimResult.op_point` for deck 0. It is `None` when no probes were passed, `{}` when there was nothing to measure, otherwise ref → result.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_op_point_ltspice.py
from pathlib import Path

import pytest

from app.services.operating_point.probes import build_probes
from app.services.simulators.ltspice import LTspiceEngine, prepare_deck
from app.services.simulators.per_deck import PerDeckEngine
from app.services.simulators.registry import get
from app.services.simulators.base import SimResult

NET = (Path(__file__).parent / "fixtures" / "op_point_demo.net").read_text()


def test_prepare_deck_adds_the_probe_vectors_or_saves_everything():
    deck = prepare_deck(NET, [], extra=["V(vcc)", "I(R1)"])
    assert ".save V(vcc) I(R1)" in deck
    assert ".save" not in prepare_deck(NET, [], extra=["V(vcc)"], save_all=True)


def test_only_the_golden_deck_receives_the_probes():
    seen = []

    class Fake(PerDeckEngine):
        def run_deck(self, netlist, *, tsettle, signals, workdir, timeout, raw_budget, is_golden, **kw):
            seen.append((is_golden, kw.get("op_point")))
            return SimResult("ok", measures={"x": 1.0}, seconds=0.1)

    from app.services.executors import Deck
    Fake().run_campaign([Deck(0, "g", NET), Deck(1, "f", NET)], tsettle=0.0, signals=[],
                        workdir=Path("."), op_point=["P"], op_point_save_all=False)
    assert seen == [(True, ["P"]), (False, None)]


def test_ltspice_declares_operating_point_support():
    assert LTspiceEngine.capabilities.op_point is True


LT = LTspiceEngine()


@pytest.mark.skipif(not LT.exe, reason="LTspice is not installed")
def test_the_golden_run_measures_the_fixture_like_the_hand_check(tmp_path):
    probes, save_all = build_probes(NET, get("ltspice").dialect)
    res = LT.run_deck(NET, tsettle=1e-3, signals=[], workdir=tmp_path, op_point=probes,
                      op_point_save_all=save_all, is_golden=True)
    assert res.status == "ok", res.error
    op = res.op_point
    assert op["R1"]["q"]["p.avg"] == pytest.approx(0.0896, rel=0.03)
    assert op["C1"]["q"]["u.peak"] == pytest.approx(12.0, rel=1e-3)
    assert op["Q1"]["q"]["p.avg"] == pytest.approx(0.0145, rel=0.05)
    assert op["M1"]["q"]["p.avg"] == pytest.approx(0.0409, rel=0.03)
    assert op["XU1"]["q"]["p.avg"] == pytest.approx(0.144, rel=1e-3)
    assert op["XU1"]["q"]["supply.avg"] == pytest.approx(12.0, rel=1e-3)


@pytest.mark.skipif(not LT.exe, reason="LTspice is not installed")
def test_save_all_still_parses_only_the_wanted_vectors(tmp_path, monkeypatch):
    import app.services.simulators.ltspice as lt
    asked = {}
    real = lt.parse_raw

    def spy(path, wanted=None):
        asked["wanted"] = wanted
        return real(path, wanted)

    monkeypatch.setattr(lt, "parse_raw", spy)
    probes, _ = build_probes(NET, get("ltspice").dialect)
    LT.run_deck(NET, tsettle=0.0, signals=[], workdir=tmp_path, op_point=probes,
                op_point_save_all=True, is_golden=True)
    assert asked["wanted"] is not None and "Ix(xu1:vcc)" in asked["wanted"]
```

- [ ] **Step 2: Run; expect failures**

- [ ] **Step 3: Implement**
  1. **`base.py`:** add the two fields, with a comment citing feature 10 D6/D7.
  2. **`ltspice.py`, `prepare_deck`:**
     ```python
     def prepare_deck(netlist: str, signals, extra: Iterable[str] = (), save_all: bool = False) -> str:
         ...  # existing .tran check unchanged
         vectors, _ = save_vectors(signals)
         seen = {v.lower() for v in vectors}
         vectors += [v for v in extra if v.lower() not in seen]
         net = _END.sub("", netlist).rstrip("\n")
         # save_all (feature 10, D3): LTspice cannot .save a subcircuit pin
         # current by name, and writes Ix(card:pin) only when nothing restricts it.
         save_line = "" if save_all else (".save " + " ".join(vectors) if vectors else "")
         return "\n".join(x for x in [net, save_line, ".end"] if x) + "\n"
     ```
  3. **`run_deck`:**
     - Add `op_point=None, op_point_save_all: bool = False`.
     - Compute `extra = probe_vectors(op_point) if op_point else []` and pass `extra` / `save_all` to `prepare_deck`.
     - Read with `parse_raw(raw, vectors + extra)`, the same `wanted` list even when saving everything.
     - After the existing measures, `op = reduce_op_point(x, data, op_point, tsettle) if op_point else None`, and return it as `op_point=op` on the ok `SimResult`.
     - Import `probe_vectors` / `reduce_op_point` **inside** `run_deck` to avoid a circular import (`op_point.py` imports `measure_signal` from this module).
  4. **`per_deck.py`, `run_campaign`:** add `op_point=None, op_point_save_all=False`. For the golden deck only, when `op_point` is truthy, call `self.run_deck(..., op_point=op_point, op_point_save_all=op_point_save_all)`. Otherwise call it exactly as today, without the new keywords, so fake engines in the tests keep working.

- [ ] **Step 4: Run the new tests plus `tests/test_simulator_*.py`, `tests/test_fault_simulation.py` and `tests/test_deck_preparation.py`; expect a pass** (the integration tests run here, since LTspice is installed)

- [ ] **Step 5: Commit**: `git commit -m "Measure each part's operating point on the golden LTspice deck"`

---

### Task 4A: Altium measures the operating point on the golden deck (D2, D7)

**Precondition (a blocking dependency):** the user's uncommitted Altium work must be committed and on `origin/feature/collaboration`: `app/services/simulators/altium/engine.py`, `tests/test_altium_engine.py`, and `RUNNER_VERSION` 1.1.2 (the empty-`.sdf` deck fix). Then rebase `feature/golden-backfill` (and `feature/modes-from-type` under it) onto it and re-run the suite.
- If it has not landed when this task comes up, **run Tasks 5–10 first**; they do not depend on this one. Until this task lands, `AltiumEngine.capabilities.op_point` stays False and Altium runs read `unsupported_simulator`.
- If it still has not landed after Task 10, **stop and ask the user**.

**Files:**
- Modify: `app/services/simulators/altium/engine.py`:
  - `capabilities` gets `op_point=True`;
  - `run_campaign(..., op_point=None, op_point_save_all=False)` (the save-all flag is ignored on Altium);
  - `_measure(..., op_point=None)`.
- Create: `tests/test_op_point_altium.py` (unit test plus an integration test skipped without Altium)

**Interfaces:**
- Consumes: `probe_vectors`, `reduce_op_point` (Task 3); `AltiumDialect.request_expressions` and the Altium `op_point_names` (Task 2); the fixture `tests/fixtures/altium/op_point_demo.nsx`.
- Produces: `SimResult.op_point` for deck 0 on Altium.

**Verified numbers** (the plan's own probes and reducer on a real Altium run of the fixture, 2026-09-29):

| Part | Quantity | Value |
|---|---|---|
| C1 | `u.peak` | 12.0 |
| R1 | `u.avg` | 11.1634 |
| R1 | `p.avg` | 0.124621 |
| Q1 | `ic.avg` | 0.011163 |
| Q1 | `p.avg` | 0.009433 |
| M1 | `id.avg` | 0.003509 |
| M1 | `p.avg` | 0.040875 |
| D1 | `p.avg` | 0.003954 |
| D1 | `i.avg` (`D1[id]` → `id(d1)`) | 0.00565 |
| U1 | `supply.avg` | 12.0, pair `vcc`/`gnd` by names, no `p.avg`, and a note |

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_op_point_altium.py
from pathlib import Path

import pytest

from app.services.operating_point.probes import build_probes
from app.services.simulators.altium.driver import find_altium
from app.services.simulators.altium.engine import AltiumEngine
from app.services.simulators.registry import get

NSX = (Path(__file__).parent / "fixtures" / "altium" / "op_point_demo.nsx").read_text()


def test_altium_declares_operating_point_support():
    assert AltiumEngine.capabilities.op_point is True


def test_only_deck_0_is_given_the_probe_requests(tmp_path, monkeypatch):
    """Fake the batch so no GUI starts: capture the netlists Altium would open."""
    import app.services.simulators.altium.engine as eng
    written = {}

    def fake_batch(driver, netlists, progress=None, **kw):
        for d, path in netlists.items():
            written[d] = Path(path).read_text()
        class R: results = {}
        return R()

    monkeypatch.setattr(eng, "simulate_batch", fake_batch)
    monkeypatch.setattr(eng, "AltiumDriver", lambda **kw: object())
    e = AltiumEngine(exe="X2.exe", work_root=tmp_path)
    monkeypatch.setattr(e, "_measure", lambda *a, **kw: None)
    probes, _ = build_probes(NSX, get("altium").dialect)
    from app.services.executors import Deck
    e.run_campaign([Deck(0, "g", NSX), Deck(1, "f", NSX)], tsettle=0.0, signals=[],
                   workdir=tmp_path, op_point=probes)
    assert "{Q1[ic]}" in written[0] and "{R1[p]}" in written[0]
    assert "[ic]" not in written[1]


ALT = find_altium()


@pytest.mark.skipif(ALT is None, reason="Altium Designer is not installed here")
def test_the_golden_run_measures_the_fixture_on_altium(tmp_path):
    from app.services.executors import Deck, LocalExecutor
    probes, save_all = build_probes(NSX, get("altium").dialect)
    res = LocalExecutor(AltiumEngine()).execute(
        [Deck(0, "golden", NSX)], tsettle=1e-4, signals=[], workdir=tmp_path,
        op_point=probes, op_point_save_all=save_all)[0]
    assert res.status == "ok", res.error
    op = res.op_point
    assert op["R1"]["q"]["p.avg"] == pytest.approx(0.124621, rel=1e-3)
    assert op["Q1"]["q"]["p.avg"] == pytest.approx(0.009433, rel=1e-3)
    assert op["M1"]["q"]["p.avg"] == pytest.approx(0.040875, rel=1e-3)
    assert op["D1"]["q"]["i.avg"] == pytest.approx(0.00565, rel=1e-3)
    assert op["C1"]["q"]["u.peak"] == pytest.approx(12.0, rel=1e-4)


@pytest.mark.skipif(ALT is None, reason="Altium Designer is not installed here")
def test_altium_ic_gets_supply_but_no_power(tmp_path):
    from app.services.executors import Deck, LocalExecutor
    probes, _ = build_probes(NSX, get("altium").dialect)
    res = LocalExecutor(AltiumEngine()).execute(
        [Deck(0, "golden", NSX)], tsettle=1e-4, signals=[], workdir=tmp_path, op_point=probes)[0]
    u1 = res.op_point["U1"]
    assert u1["q"]["supply.avg"] == pytest.approx(12.0, rel=1e-4) and "p.avg" not in u1["q"]
    assert any("IC power" in n for n in u1["notes"])
```

Adjust the fake-batch test to the real `run_campaign` / `_measure` internals **as committed by the user**; read the rebased `altium/engine.py` first. What must hold is that deck 0 gets `request_expressions(netlist, probe_vectors(op_point))` and fault decks do not.

- [ ] **Step 2: Run; expect failures**

- [ ] **Step 3: Implement**
  - In `run_campaign`, after `netlist = self._dialect.request_outputs(deck.netlist, signals)`: `if op_point and deck.fault_id == 0: netlist = self._dialect.request_expressions(netlist, probe_vectors(op_point))`.
  - In `_measure` for deck 0, after the existing measures, build the data dict from the `.sdf`: `{name: np.asarray(wave.y)}` over `SimData.signal_names`, with `x = np.asarray(first_wave.x)`. Put any wave whose `x` differs in length onto that axis with `np.interp`. Then `op = reduce_op_point(x, data, op_point, tsettle)` and return it as `SimResult(op_point=op)`.
  - Keep the user's empty-`.sdf` handling exactly as committed: a deck with no data points fails only that deck.
  - Import `probe_vectors` / `reduce_op_point` inside the functions, as Task 4 does, to avoid import cycles.

- [ ] **Step 4: Run the new tests plus `tests/test_altium_engine.py`, `tests/test_altium_end_to_end.py`, `tests/test_dialect_altium.py` and `tests/test_simulator_*.py`; expect a pass** (the integration tests open Altium Designer here, about 1 minute each)

- [ ] **Step 5: Commit**: `git commit -m "Measure each part's operating point on the golden Altium deck"`

---

### Task 5: The executor and runner carry the operating point (D6)

**Files:**
- Modify: `app/services/executors.py`:
  - `LocalExecutor.execute(..., op_point=None, op_point_save_all=False)` forwards only when `self.simulator.capabilities.op_point`;
  - `AgentExecutor.execute` adds `opPoint` / `opPointSaveAll` to the payload only when `op_point` is given;
  - `_decode` reads `opPoint` into `SimResult.op_point`, leaving it `None` when the key is absent.
- Modify: `app/models/runner.py`: `JobRequest.op_point: list[dict] = Field(default_factory=list, alias="opPoint")`, `op_point_save_all: bool = Field(False, alias="opPointSaveAll")`, `DeckResult.op_point: Optional[dict[str, dict]] = Field(None, alias="opPoint")`.
- Modify: `runner/jobrunner.py`: `execute_job` validates `job.get("opPoint")` into `OpProbe`s, passes them to `LocalExecutor.execute`, and adds `"opPoint": res.op_point` to a row when it is not None.
- Modify: `runner/__init__.py`: `RUNNER_VERSION = "1.2.0"`, with a comment line: "1.2.0: measures each part's operating point on the golden deck (feature 10); an older runner ignores opPoint and the run reads runner_outdated."
- Test: `tests/test_op_point_protocol.py` (new)

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_op_point_protocol.py
from app.models.operating_point import OpProbe
from app.services.executors import AgentExecutor, Deck, LocalExecutor
from app.services.simulators.base import EngineCapabilities, SimResult

P = OpProbe(ref="R1", card="R1", kind="two", nodes={"a": "n1", "b": "0"}, currents={"a": "I(R1)"})


def test_decode_keeps_op_point_and_marks_its_absence():
    res = AgentExecutor._decode({"results": [
        {"faultId": 0, "status": "ok", "measures": {}, "opPoint": {"R1": {"kind": "two", "q": {"p.avg": 0.1}}}},
        {"faultId": 1, "status": "ok", "measures": {}}]}, [Deck(0, "g", ""), Deck(1, "f", "")])
    assert res[0].op_point["R1"]["q"]["p.avg"] == 0.1
    assert res[1].op_point is None


def test_local_executor_does_not_pass_probes_to_an_engine_without_support():
    got = {}

    class NoOp:
        capabilities = EngineCapabilities(signal_kinds=frozenset({"v"}), analyses=frozenset({"tran"}))
        def run_campaign(self, decks, *, tsettle, signals, workdir, progress=None):   # old signature
            got["called"] = True
            return {0: SimResult("ok", measures={"x": 1.0})}
        def close(self):
            pass

    out = LocalExecutor(NoOp()).execute([Deck(0, "g", "")], tsettle=0.0, signals=[],
                                        workdir=".", op_point=[P])
    assert got["called"] and out[0].op_point is None


def test_job_request_round_trips_the_probes():
    from app.models.runner import JobRequest
    j = JobRequest.model_validate({"jobId": "j", "decks": [], "tsettle": 0.0, "signals": [],
                                   "opPoint": [P.model_dump(by_alias=True)], "opPointSaveAll": True})
    assert j.op_point[0]["ref"] == "R1" and j.op_point_save_all
```

Extend `tests/test_runner_e2e.py` the way it already fakes the runner's execution. Add a case where the job carries `opPoint` and the returned row carries `opPoint`, plus one where an old-style row without `opPoint` still completes. Read that file's setup (lines 1-60, 130-190) before editing.

- [ ] **Step 2: Run; expect failures**

- [ ] **Step 3: Implement** as listed under Files. In `LocalExecutor.execute`:

```python
        kwargs = {}
        if op_point and getattr(getattr(self.simulator, "capabilities", None), "op_point", False):
            kwargs = {"op_point": op_point, "op_point_save_all": op_point_save_all}
        try:
            return self.simulator.run_campaign(decks, tsettle=tsettle, signals=signals,
                                               workdir=workdir, progress=progress, **kwargs)
```

- [ ] **Step 4: Run the new tests plus `tests/test_runner_e2e.py`, `tests/test_simulator_availability_from_runner.py` and `tests/test_no_simulator_name_branching.py`; expect a pass**

- [ ] **Step 5: Commit**: `git commit -m "Carry operating-point probes to the runner and back (runner 1.2.0)"`

---

### Task 6: The campaign collects the operating point; golden-only runs (D8, D9)

**Files:**
- Modify: `app/models/fault_simulation.py`:
  - `SimulationRequest.golden_only: bool = Field(False, alias="goldenOnly")`; `signals` becomes `Field(default_factory=list)`, with a validator requiring at least one signal unless `golden_only`;
  - `SimulationRun` gains `op_point: dict[str, dict] = Field(default_factory=dict, alias="opPoint")`, `op_point_status: str = Field("none", alias="opPointStatus")` and `op_point_warnings: list[str] = Field(default_factory=list, alias="opPointWarnings")`.
- Modify: `app/services/fault_simulation_service.py`:
  - `run_campaign(..., op_probes=None, op_save_all=False)` → `_run` passes `op_point` / `op_point_save_all` to `executor.execute` only when `op_probes` is non-empty;
  - the golden gate `if not golden.measures` applies only `if request.signals`;
  - `CampaignOutcome.op_point: Optional[dict] = None`, set from `golden.op_point`.
- Modify: `app/api/v1/fault_simulation.py`:
  - `start_simulation`: when `request.golden_only`, skip the plan-has-faults checks and run an empty plan (`FaultPlan(document_id=..., netlist_import_id=import_id)`), with coverage fields 0 and `settings.goldenOnly: true`;
  - compute the probes with `build_probes(stripped_netlist, dialect)` only when `_spec(simulator_name).engine.capabilities.op_point`;
  - pass them to `_execute`, which passes them to `run_campaign`;
  - after the campaign, set `opPointStatus`: `"none"` with no probes; `"unsupported_simulator"` when the capability is off (Altium until Task 4A lands; no engine after it); `"runner_outdated"` when probes were sent but `outcome.op_point is None`; otherwise `"ok"`;
  - store `opPoint` and the status with `repo.finish(...)`. Task 7 then applies it.
- Test: `tests/test_golden_only.py` (new)

- [ ] **Step 1: Write the failing tests**

Use the fake-executor pattern of `tests/test_fault_simulation.py` (read its fixtures first):
- `test_golden_only_runs_one_deck_with_no_signals`: the fake executor receives exactly one deck with `fault_id` 0 and `signals == []`, and `outcome.runs == []`.
- `test_probes_reach_the_executor_and_come_back`: the fake executor records the `op_point` keyword and returns `SimResult("ok", op_point={"R1": {...}})`; `outcome.op_point["R1"]` is set.
- `test_an_old_runner_without_op_point_marks_runner_outdated`: the fake executor ignores `op_point` and returns `op_point=None`. Through the route helper that maps the status (factor it as `op_point_status(probes, capability, outcome) -> str` in `fault_simulation.py` so it is unit-testable), the status is `"runner_outdated"`, and the campaign itself succeeds.
- `test_signals_are_still_required_for_a_normal_campaign`: `SimulationRequest(signals=[])` without `goldenOnly` raises `ValidationError`.

- [ ] **Step 2: Run; expect failures**
- [ ] **Step 3: Implement** as listed under Files
- [ ] **Step 4: Run the new tests plus `tests/test_fault_simulation*.py`, `tests/test_runner_e2e.py` and `tests/test_signal_capability_check.py`; expect a pass**
- [ ] **Step 5: Commit**: `git commit -m "Collect the operating point on every campaign's golden deck, and allow golden-only runs"`

---

### Task 7: Apply the run to components (backend, D10–D12, D17)

**Files:**
- Modify: `app/models/reliability_component.py`:
  - `Component.operating_point: dict[str, Any] = Field(default_factory=dict, alias="operatingPoint")`;
  - `ComponentUpdate.operating_point: Optional[dict[str, Optional[dict]]] = Field(None, alias="operatingPoint")`, validated against `OP_FIELD_KEYS`.
- Modify: the repo's `_to_api`, `create`, `create_many` and `update` gain `operatingPoint` / `operating_point`, following the `partData` pattern.
- Modify: `app/services/reliability_component_service.py`: `update_component(..., operating_point=None)` applies `apply_op_patch`, orthogonal to the compute mode, as `part_data` is. Reuse (`create_computed_component_verbatim`) copies `operatingPoint`.
- Modify: `app/api/v1/reliability_components.py`: PATCH threads `operating_point`; a `ValueError` from `apply_op_patch` → 422.
- Create: `app/services/backfill_policy.py`, with `golden_fields(component, result, run_id, evidence_prefix) -> tuple[dict[str, dict], list[str]]` (D12).
- Create: `app/services/backfill_service.py`, with `async apply_run(db, document_id, run) -> dict` returning `{applied, missingFromNetlist, notes}` and writing via the repo.
- Create: `app/api/v1/backfill.py` for `POST /reliability-standards/{document_id}/backfill` (body `{runId?}`; the default is the latest run with `opPointStatus == "ok"`, else 409). Mount it in `app/main.py`.
- Modify: `app/api/v1/fault_simulation.py` `_execute`: when the status is `"ok"`, call `apply_run` and store its `missingFromNetlist` / `notes` in `opPointWarnings`.
- Test: `tests/test_backfill_policy.py` and `tests/test_backfill_api.py` (new)

**Interfaces:**
- **Policy by the pivot class** (`request.component.component_class`) and the probe kind:

  | Class | kind | Field ← quantity |
  |---|---|---|
  | `capacitor` | two | `uOp` ← `u.peak` |
  | `transistor`, `opto_receiver` (subtype `phototransistor`) | bjt / fet | `uOp` ← `uce.peak` / `uds.peak` |
  | `analog` with a subtype containing `regulator` | ic | `uOp` ← `supply.peak` |
  | `analog`, `analog_hf`, `logic`, `memory`, `microprocessor`, `asic*` | ic | `uOp` ← `supply.avg` |
  | `lamp` | two | `uOp` ← `u.rms` |
  | `opto_emitter` with technology `led`, `ired` or `display_led` | two | `iOp` ← `i.avg` |
  | any | any | `pOp` ← `p.avg` when present |

  A class / kind mismatch adds the note "<ref>: <class> on a <kind> card; U_op not taken".
- **Each field** is `{"value": float, "source": "golden", "runId": run_id, "stat": "<quantity key>", "evidence": "golden run <runId[:8]> · <quantity>"}`. When `pairBy == "extremes"`, the evidence ends with "· supply pins guessed (check)".
- **Matching:** probe `ref` ↔ component `name`, compared with `normalize_designator(...).lower()`. A card key that starts with `x` also matches without its leading `x` (LTspice `XU1` ↔ BOM `U1`).

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_backfill_policy.py
from app.services.backfill_policy import golden_fields

CAP = {"name": "C1", "request": {"component": {"component_class": "capacitor", "technology": "ceramic", "subtype": "standard"}}}
Q = {"name": "Q1", "request": {"component": {"component_class": "transistor", "technology": "bipolar_universal", "subtype": "standard"}}}
LED = {"name": "D2", "request": {"component": {"component_class": "opto_emitter", "technology": "led", "subtype": "standard"}}}
IC = {"name": "U1", "request": {"component": {"component_class": "logic", "technology": "cmos", "subtype": "standard"}}}


def test_capacitor_takes_the_peak_voltage_and_the_power():
    f, notes = golden_fields(CAP, {"kind": "two", "q": {"u.peak": 12.3, "u.avg": 12.0, "p.avg": 0.0}}, "run1")
    assert f["uOp"]["value"] == 12.3 and f["uOp"]["stat"] == "u.peak"
    assert f["uOp"]["source"] == "golden" and f["uOp"]["runId"] == "run1"
    assert f["pOp"]["value"] == 0.0 and notes == []


def test_transistor_takes_uce_peak():
    f, _ = golden_fields(Q, {"kind": "bjt", "q": {"uce.peak": 9.1, "p.avg": 0.05}}, "r")
    assert f["uOp"]["value"] == 9.1 and f["pOp"]["value"] == 0.05


def test_led_takes_the_average_current_not_a_voltage():
    f, _ = golden_fields(LED, {"kind": "two", "q": {"i.avg": 0.012, "u.peak": 2.0, "p.avg": 0.024}}, "r")
    assert f["iOp"]["value"] == 0.012 and "uOp" not in f


def test_ic_supply_from_guessed_pins_says_check():
    f, _ = golden_fields(IC, {"kind": "ic", "q": {"supply.avg": 5.0}, "pairBy": "extremes"}, "r")
    assert f["uOp"]["value"] == 5.0 and "check" in f["uOp"]["evidence"]


def test_a_capacitor_on_a_subcircuit_card_takes_nothing_and_says_why():
    f, notes = golden_fields(CAP, {"kind": "ic", "q": {"supply.avg": 5.0}}, "r")
    assert "uOp" not in f and notes and "C1" in notes[0]
```

`tests/test_backfill_api.py` uses the Mongo fixtures as in `tests/test_failure_modes_api.py`. Seed one document and components `R1`, `C1`, `U1` (logic cmos) and `K1` (not in the netlist). Seed a finished run with `opPointStatus "ok"` and `opPoint` for `R1`, `C1` and `XU1`. Then:
- `test_bom_u1_matches_card_xu1_and_missing_rows_are_listed`: POST backfill; U1 has `operatingPoint.uOp` from `XU1`, and `missingFromNetlist == ["K1"]`.
- `test_a_user_field_survives_a_rerun_and_golden_fields_refresh`: PATCH `C1` `operatingPoint: {uOp: {value: 10}}` (becoming user); re-apply a second run with `u.peak` 13 → `C1.uOp` stays 10 (user). Same for `R1`'s `pOp`, which is golden → it takes the new value.
- `test_patch_rejects_an_unknown_or_out_of_range_field`: `{"foo": {"value": 1}}` → 422; `{"rTh": {"value": -1}}` → 422.
- `test_no_ok_run_is_409`.

- [ ] **Step 2: Run; expect failures**
- [ ] **Step 3: Implement** as listed. `apply_run` loads the components, builds a name index, and for every probe result computes `golden_fields`. It then writes `operating_point=merge_golden(stored, fields)` for each matched row, where `merge_golden` keeps user fields. It collects `missingFromNetlist`: component rows that have a type but no matching probe, excluding sources.
- [ ] **Step 4: Run the new tests plus `tests/test_reliability_components.py`, `tests/test_part_data.py` and `tests/test_import_from_analysis.py`; expect a pass**
- [ ] **Step 5: Commit**: `git commit -m "Apply the golden run's operating point to each part, keeping the user's own values"`

---

### Task 8: Frontend types, API and operating-point helpers

**Files:**
- Modify: `types/reliabilityStandards.ts`:
  - `OpKey = "uOp" | "iOp" | "pOp" | "thetaAmb" | "rTh" | "thetaBr"`;
  - `OpField { value: number; source: "golden" | "user"; runId?: string; stat?: string; evidence?: string }`;
  - `ReliabilityComponent.operatingPoint?: Partial<Record<OpKey, OpField>>`;
  - `OperatingPointPatch = Partial<Record<OpKey, { value: number } | null>>`.
- Modify: `types/faultSimulation.ts`: `SimulationRun.opPointStatus?`, `opPointWarnings?`, `opPoint?`, and the request's `goldenOnly?: boolean`.
- Modify: `lib/api/reliabilityStandards.ts`: `updateComponent` accepts `operatingPoint`; new `backfill(documentId, runId?)`.
- Modify: `lib/api/faultSimulation.ts`: the start call passes `goldenOnly`.
- Create: `lib/acceleration/operatingPoint.ts`: `opField(c, key)`, `opNumber(c, key): Prefill<number> | null` (`from` = `"golden"` or `"user"`), and `opOverridePatch(c, inputs: Partial<Record<OpKey, { value: Num; stored: number | null }>>)`, which returns the keys whose value the user changed away from the op field. A new value on a key with no op field also becomes a user field.
- Modify: the `PartSource` type (in `types/reliabilityStandards.ts` or `lib/acceleration/partData.ts`): add `"golden"`, so `PrefillTag` / `Tagged` render `Golden run`.
- Test: `lib/acceleration/operatingPoint.test.ts`

- [ ] **Step 1: Write the failing tests**

```ts
// lib/acceleration/operatingPoint.test.ts
import { test } from "node:test";
import assert from "node:assert/strict";
import { comp } from "./fixtures";
import { opNumber, opOverridePatch } from "./operatingPoint";

const withOp = comp({ operatingPoint: { uOp: { value: 12.3, source: "golden", runId: "r", stat: "u.peak" },
                                        rTh: { value: 250, source: "user" } } });

test("reads a golden value with its source", () => {
    assert.deepEqual(opNumber(withOp, "uOp"), { value: 12.3, from: "golden", evidence: null });
});
test("a typed value away from the golden one becomes a user patch", () => {
    assert.deepEqual(opOverridePatch(withOp, { uOp: { value: 10, stored: 12.3 } }), { uOp: { value: 10 } });
});
test("keeping the golden value, or an unchanged user value, patches nothing", () => {
    assert.equal(opOverridePatch(withOp, { uOp: { value: 12.3, stored: 12.3 }, rTh: { value: 250, stored: null } }), null);
});
test("a new ambient with no op field is recorded as the user's", () => {
    assert.deepEqual(opOverridePatch(withOp, { thetaAmb: { value: 40, stored: null } }), { thetaAmb: { value: 40 } });
});
```

(Check the `comp()` fixture helper in `lib/acceleration/fixtures.ts` for how it takes overrides.)

- [ ] **Step 2: Run `npm run test:unit`; expect a failure**
- [ ] **Step 3: Implement** as listed
- [ ] **Step 4: Run `npm run test:unit` and `npx tsc --noEmit`; expect a pass**
- [ ] **Step 5: Commit**: `git commit -m "Add operating-point types, the backfill API and golden-run read helpers"`

---

### Task 9: The adapters default from the golden run and derive θ (frontend, D14, D15)

**Files:**
- Modify: `lib/acceleration/specAdapter.ts`, `lib/acceleration/iecAdapter.ts`, `lib/acceleration/types.ts` (`CellKey` and `BulkField` gain `"thetaAmb"` and `"rTh"`; `Adapter.opInputs(ctx, c, f)`).
- Modify: `components/reliability-standards/acceleration/AccelerationStep.tsx` (the save sends `operatingPoint: opOverridePatch(c, adapter.opInputs(ctx, c, f))` next to feature 8's `partData`).
- Test: `lib/acceleration/specAdapter.test.ts`, `lib/acceleration/iecAdapter.test.ts` (extend)

**Behaviour (spec D14):**
- **U_op.**
  - Golden fields: `uOp` becomes the form's U_op. Where a CMOS-B / IEC absolute voltage applies, it is the absolute `u`. For ratio types it is `uOp` in split mode (`uMode` becomes `"split"` when `uOp` is golden and a U_max / U_rat exists). It is tagged `golden`.
  - The golden value applies even when the saved request holds another number. The form then differs from the stored request, so the row reads changed-since-compute, and `tags.uOp = "golden"` plus `updatedFrom = <old value>` for the note.
  - A `user` op field, or a typed edit (the tag is dropped on edit, as in feature 8), wins.
- **LED (IEC):** `iOp` in `iMode: "split"` with `iRat` from feature 8's part data.
- **θ on SN forms.** New SpecForm fields: `thetaMode: "direct" | "derived"`, `thetaAmb`, `rTh`, `thetaBr`, `pOp`. When `thetaAmb` is present (op field or typed), `thetaMode` is `"derived"`.
  - `build()` sends `theta_op`:
    - `{method: "derating", theta_amb, theta_max: rated temperature, theta_br, p_op, p_rat: ratedPower part data}` for resistors with `thetaBr`, `pOp`, rated temperature and rated power;
    - otherwise `{method: "computed", theta_amb, p_op, r_th_amb: rTh}` when `pOp` and `rTh` are present;
    - otherwise `{method: "direct", theta_op: thetaAmb}`, with `ambientOnly: true` for the "ambient used — add R_th" note.
  - The `rated` and quality logic is unchanged.
- **θ on IEC forms.** The existing `thetaOpMethod` is chosen automatically once `thetaAmb` is present:
  - `resistor_computed` (resistor with P_rat and θ_max);
  - `computed` (IC / discrete / opto with `rTh`);
  - `delta_t` with `deltaT = pOp·rTh` (capacitor / inductor with `rTh`);
  - otherwise `direct` = θ_amb with `ambientOnly`.
  - `pOp` defaults from the golden field; `thetaAmb` / `rThAmb` from the op fields.
- **Gaps:** a derived θ needs only `thetaAmb`; everything else is optional. The ambient-only fallback is a note, not a gap. Existing θ gaps stay as they are for `direct`.
- **Bulk:** `cells()` exposes `thetaAmb` and `rTh` wherever θ applies; `setCell` sets them (the tag becomes user). `applyBulk` needs no change.
- **`opInputs`:** returns `uOp`, `iOp`, `pOp`, `thetaAmb`, `rTh`, `thetaBr`, each `{value, stored}`, where `stored` is the op field value or null.

- [ ] **Step 1: Write the failing adapter tests.** At minimum:
  - an SN film capacitor with golden `uOp` 12.3, U_max 63 and ambient 40: `build()` gives `voltage {u_op: 12.3, u_rat: 63}` and `theta_op {method: "direct", theta_op: 40}` with `ambientOnly`;
  - with `rTh` 100 and `pOp` 0.05 it gives `theta_op {method: "computed", theta_amb: 40, p_op: 0.05, r_th_amb: 100}`;
  - an SN resistor with `thetaBr` 70, rated 155 °C and P_rat 0.25 W gives `method "derating"`;
  - an IEC LED gets `current.i_op_over_i_rat = iOp / iRat`;
  - a saved `u_rat` differs from nothing but the saved `u_op` 10 differs from golden 12.3: the form holds 12.3 with `updatedFrom` 10;
  - a `user` op field 10 wins over a golden-run value;
  - `cells()` has `thetaAmb` for any θ-bearing row.
- [ ] **Step 2: Run `npm run test:unit`; expect failures**
- [ ] **Step 3: Implement**
- [ ] **Step 4: Run `npm run test:unit`, `npx tsc --noEmit` and eslint on the touched files; expect a pass**
- [ ] **Step 5: Commit**: `git commit -m "Default acceleration inputs from the golden run and derive the part temperature"`

---

### Task 10: The UI: tags, θ inputs, the golden-run header, golden-only runs (frontend, D16)

**Files:**
- Modify: `components/reliability-standards/acceleration/SpecSectionInputs.tsx` and `IecSectionInputs.tsx`:
  - replace `GoldenTag` ("golden run · planned") with `<Tagged … from="golden">` / `PrefillTag`;
  - the π_T section shows Ambient θ_U, R_th (K/W) and, for SN resistors, θ_br (°C), with the derived θ₂ line "θ₂ = 40 + 0.05 W × 100 K/W = 45 °C", or the ambient-only note;
  - the `updatedFrom` note reads "updated from the golden run (was 10 V)".
- Modify: `components/reliability-standards/acceleration/Prefill.tsx`: the `golden` label ("Golden run"), neutral colour.
- Modify: `AccelerationStep.tsx`: a header line "Golden run <date> applied to N parts" with a *Re-apply* button (`backfill(documentId)`, then `onChanged()`), shown when any component has a golden op field. Bulk-bar entries: Ambient θ_U and R_th.
- Modify: `Phase4Simulation.tsx`, minimal:
  - a *Golden run only* button next to the start button (`goldenOnly: true`, no signals needed);
  - under a finished run, one line: "Operating point: N parts measured · M BOM parts not in the netlist", or the `runner_outdated` text "Update the SLIKWORKS runner to measure the operating point", or the `unsupported_simulator` text "Operating point not measured for this simulator"; on Altium, append "IC power is not available from Altium" when any IC probe carries that note;
  - an optional `onRunFinished?: () => void` prop, called when a run reaches `done`.
- Modify: `app/(main)/projects/[projectId]/reliability-standards/[documentId]/page.tsx`: pass `onRunFinished={refreshComponents}`.

- [ ] **Step 1: Implement**
- [ ] **Step 2: Run `npx tsc --noEmit`, eslint on the touched files and `npm run test:unit`**
- [ ] **Step 3: Commit**: `git commit -m "Show golden-run values in Acceleration, and add golden-only runs to the simulation step"`

---

### Task 11: Docs, live check and Chrome check

**Files:**
- Modify: `docs/planning/feature-10-golden-run-backfill.md` (🟢 plus a verification note), `docs/planning/README.md` (row 10), and `docs/planning/feature-06-sn29500-and-pluggable-standards.md` §5G (a pointer: "implemented as feature 10").
- Create (committed test fixture): `tests/fixtures/op_point_demo_bom.csv` with rows R1–R4, C1, Q1, M1, D1, U1 (types matching the fixture netlist; C1 "10uF 25V"; U1 as a CMOS logic IC).

- [ ] **Step 1: Full backend suite.** Expect only the 14 pre-existing failures; the LTspice integration tests pass here.
- [ ] **Step 2: Frontend gates.**
- [ ] **Step 3: Live check.** Use a scratch TestClient script in the scratchpad (as in feature 8's `f8_doc.py`). Create "F10 golden e2e" (SN 29500 base, E2). Import the fixture BOM, then the fixture netlist. Run a golden-only campaign locally (LTspice is present). Check:
  - `opPointStatus == "ok"`;
  - the components' `operatingPoint` values (C1 `uOp` 12, R1 `pOp` ≈ 0.09, U1 `uOp` 12 and `pOp` 0.144 from `XU1`);
  - after a PATCH of ambient 40 and R_th, one compute returns `theta_op_method "computed"`.

  Delete the scratch document afterwards.
- [ ] **Step 3b: Altium live check.** Repeat Step 3 with `tests/fixtures/altium/op_point_demo.nsx` on a second scratch document. Altium opens on the desktop; the run takes about 1 minute. Expect the Task 4A numbers and U1 with supply but no `pOp`.
- [ ] **Step 4: Chrome check,** only if the servers are running or the user asks: Fault simulation → Golden run only → Acceleration shows `Golden run` tags and the derived θ₂ line.
- [ ] **Step 5: Commit the docs.**
