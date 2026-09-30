# Per-pin IC rows and adjustable drift — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** give every IC pin its own FMEDA rows (with per-pin failure rate, coverage and a supply-aware stuck-at), and let the user set the drift size (−99…+99 %, campaign value plus per-part override).

**Architecture:**
- One pure module, `app/services/pin_targets.py`, decides which pins a mode applies to and which nets are supply rails. The fault planner and the FMEDA sheet both use it.
- The plan attributes λ to each pin fault (λ_mode / |pins|). The campaign tally, the read-time coverage reweight and the sheet all count detection per pin.
- Drift is a planner input that travels in the plan and run requests, and is written into each drift fault's `params["pct"]`.

**Tech Stack:**
- Backend: FastAPI + Pydantic v2 + pytest.
- Frontend: Next.js 16 + Mantine v8 + TypeScript, with unit tests via `tsx --test`.

**Spec:**
- `docs/planning/feature-11-ic-pin-rows.md` (D1–D12);
- `docs/planning/feature-12-adjustable-drift.md` (D1–D8);
- both on branch `feature/pin-rows-drift` (12da01f).

## Global Constraints

**Repositories**
- Backend worktree: `C:\Users\SundaraSasiKoushikDi\Internship_Projects\SLIKWORKS\_wt-pins-backend`, branch `feature/pin-rows-drift`.
- Frontend worktree: `C:\Users\SundaraSasiKoushikDi\Internship_Projects\SLIKWORKS\_wt-pins-frontend`, branch `feature/pin-rows-drift`.

**Commands**
- Backend tests, from the backend worktree: `PYTHONPATH=. PYTHONUTF8=1 ../backend-reliability-standards/venv/Scripts/python -m pytest <paths> -q -p no:cacheprovider`.
- The full backend suite is the same command without paths. The baseline is 14 pre-existing taxonomy failures (listed below) and 4120 passed. A task must add no new FAILED line.
- Frontend: `npm run test:unit`, `npx tsc --noEmit`, `npx eslint <files you touched>`.

**Git and repository rules**
- Commit author email is `koushik@safelinkinnovations.com` (already configured in both worktrees).
- Never pass `--no-verify`.
- Never add `fcu.gbr` or `live_fmeda_result.json`.
- No push or merge.
- Never touch the main checkouts (`SLIKWORKS/backend-reliability-standards`, `SLIKWORKS/slikworks-frontend`) or the `_wt-golden-*` worktrees: servers are running from them.
- Commit messages end with a `Co-Authored-By:` trailer naming the model that wrote the commit.
- The repos use CRLF in the working tree (`core.autocrlf=true`). Never rewrite a whole file's line endings, and check that `git diff --stat` shows only real changes.

**Standards**
- The numbers of every standard stay unchanged: `tests/test_legacy_paths_unchanged.py` and every golden suite must stay green.
- The SN 29500 PDFs are licensed; never copy them.
- Do not commit vendor SPICE models (LT1963, OP2177 bodies). Fixtures use stub `.subckt` bodies.

**Frontend rules**
- React Compiler rules apply: no ref read or write during render, and no synchronous setState in an effect body.
- User-facing text is plain and neutral; colour marks only something that needs action.

**Frozen names** (used exactly as written):
- Backend fields: `pin`, `pinCount`, `supplyNet` (on PlannedFault), `pinNet`, `driftPct`, `driftOverrides`.
- Frontend: `groupRows`, `modeKey`, `modeHeading`, `validateDrift`, `stripParams`, `remapSelection`, `effectiveDrift`.

**Baseline FAILED lines** (pre-existing; anything else is new):
- `test_discrete_semi.py::test_known_families_are_exactly_ic_and_discrete`
- `test_other_passive.py::test_there_are_eleven_other_passive_leaves`
- `test_taxonomy.py::test_taxonomy_nonempty`
- `test_taxonomy.py::test_row_shape[key230..key239]` (10 lines)
- `test_taxonomy_endpoint.py::test_taxonomy_covers_every_triple`

## Review Focus

- **A netlist with no DC source at all.** The rails are ground plus rail names only, and nothing crashes. Test in B1 (`test_rails_without_any_source_fall_back_to_names`).
- **Runs stored before this change.** They have no `pin`/`pinCount`, and their open circuit ran on one pin. The sheet and the coverage reweight must read them without crashing, taking the pin from the label and counting pins from the entries. Tests in B2 and B3.
- **Narrowing a per-pin campaign.** Totals stay exact, with no double count. Test in B1.
- **A drift override for a part that is deleted or has no drift mode.** It is ignored, with no 422. Test in B4.
- **Changing the drift value after picking faults.** The selection survives, and the preview shows the fault's own params. Test in F2 (`remapSelection`).

## Execution lanes

B1 runs first. Then three lanes run in parallel:
- Lane A: B2, then B4 (backend worktree).
- Lane B: B3 (a second backend worktree, cherry-picked back).
- Lane C: F1, then F2 (frontend worktree; can start immediately).

Last comes T-final (merge, full suites, live checks, docs).

---

### Task B1: Pin targets, supply rails, and per-pin λ in the plan (backend)

**Files:**
- Create: `app/services/pin_targets.py`
- Modify: `app/services/fault_plan_service.py` (`_RAIL_HINTS`, `_is_rail`, `_expand`, `_plan_component`, `_lambda_by_mode`, `restrict_to`, new `pin_sets`)
- Modify: `app/models/fault_simulation.py` (`PlannedFault`, `ExcludedFault`)
- Modify: `app/services/fault_simulation_service.py:233-236` (the per-fault supply net)
- Create: `tests/fixtures/altium/pmic_top.nsx`
- Test: `tests/test_pin_targets.py` (new), `tests/test_fault_plan.py` (update)

**Interfaces:**
- Produces:
  - `PinTarget(pin: int, net: str)` (frozen dataclass);
  - `supply_rails(cards: list[Card], supply_net: str | None = None) -> dict[str, float | None]`, keyed by lower-cased net, valued in volts, or None if the rail is known only by name or setting;
  - `positive_rail(nets: list[str], rails) -> str | None`, returning the net as written in `nets`;
  - `pin_targets(mode, element, mode_group, rails) -> list[PinTarget] | None`, where None means "not expanded per pin";
  - `FaultPlanService.pin_sets(components, netlist_text, supply_net, dialect=None) -> dict[tuple[str, str], list[PinTarget]]`, keyed by `(component name lower-cased, mode)`;
  - `PlannedFault.pin_count` (`pinCount`) and `PlannedFault.supply_net` (`supplyNet`);
  - `ExcludedFault.pin` and `ExcludedFault.pin_count` (`pinCount`).
- A per-pin fault's `lambda_mode` is now the pin's SHARE (λ_mode / pinCount).

- [ ] **Step 1: Write the PMIC stub fixture** `tests/fixtures/altium/pmic_top.nsx`. It keeps the top level of the user's PMIC with stub subcircuits and no vendor internals:

```
RLC circuit
*SPICE Netlist generated by Advanced Sim server on 30-09-2026 13:51:50
.options MixedSimGenerated

*Schematic Netlist:
CCin1 0 L1 10uF
XLDO_1 L1 L2 L3 0 L1 LT1963
XOP2177_1 N7 N2 N4 N5 N3 OP2177
RR_X1 0 N2 10k TC1=0 TC2=0
RR_X2 N2 N3 4k TC1=0 TC2=0
RR_X_3 L3 L2 2k TC1=0 TC2=0
RR_X_4 0 L3 1k TC1=0 TC2=0
VV+ N4 0 5 AC 0 0
VV- N5 0 -5 AC 0 0
VV_Batt L1 0 12 AC 0 0
VVin N7 0 SIN(0 1 1k)

.TRAN 0.1u 20u 0 0.1u UIC

.SUBCKT LT1963 1 2 3 5 8
R1 8 1 1
R2 2 3 1k
R3 5 3 1meg
.ENDS LT1963

.SUBCKT OP2177 1 2 99 50 34
R1 1 2 1meg
R2 99 34 10k
R3 50 34 10k
.ENDS OP2177

.END
```

- [ ] **Step 2: Write the failing tests** `tests/test_pin_targets.py`:

```python
"""Which nets are supply rails, and which pins a mode is expanded to."""
from pathlib import Path

import pytest

from app.engine.injection import build_inventory
from app.engine.injection.netlist import parse_cards
from app.services.pin_targets import PinTarget, pin_targets, positive_rail, supply_rails

PMIC = (Path(__file__).parent / "fixtures" / "altium" / "pmic_top.nsx").read_text(encoding="utf-8")


def rails_of(net_text, supply_net=None):
    return supply_rails(parse_cards(net_text), supply_net)


def test_a_dc_source_to_ground_makes_a_rail_with_its_voltage():
    r = rails_of("* t\nV1 a 0 DC 5\nVV+ N4 0 5 AC 0 0\nVV- N5 0 -5 AC 0 0\n.end\n")
    assert r["a"] == 5.0 and r["n4"] == 5.0 and r["n5"] == -5.0 and r["0"] == 0.0


@pytest.mark.parametrize("card", [
    "V2 b 0 PULSE(0 5 0 1n 1n 1u 2u)", "V3 b 0 SIN(0 1 1k)", "V4 b 0 AC 1",
    "V5 b 0 PWL(0 0 1m 5)",
])
def test_a_source_with_a_waveform_is_a_stimulus_not_a_rail(card):
    assert "b" not in rails_of(f"* t\n{card}\n.end\n")


def test_a_dc_source_stacked_on_a_rail_is_a_rail_too():
    r = rails_of("* t\nV2 b a 3\nV1 a 0 5\n.end\n")     # order must not matter
    assert r["b"] == 8.0


def test_rails_without_any_source_fall_back_to_names_and_the_supply_net():
    r = rails_of("* t\nR1 vdd x 1k\nR2 x gnd 1k\nR3 x rail5 1k\n.end\n", supply_net="RAIL5")
    assert set(r) >= {"0", "gnd", "vdd", "rail5"}
    assert "x" not in r
    assert r["vdd"] is None                       # a rail by name, voltage unknown


def test_the_pmic_rails_are_found_from_its_sources():
    r = rails_of(PMIC)
    assert r["l1"] == 12.0 and r["n4"] == 5.0 and r["n5"] == -5.0
    assert "n7" not in r                          # driven by a SIN stimulus
    assert "n2" not in r and "n3" not in r


def test_the_positive_rail_is_the_highest_positive_voltage_among_the_pins():
    r = rails_of(PMIC)
    assert positive_rail(["N7", "N2", "N4", "N5", "N3"], r) == "N4"
    assert positive_rail(["L1", "L2", "L3", "0", "L1"], r) == "L1"
    assert positive_rail(["N7", "N2"], r) is None


def _element(name):
    inv = build_inventory(PMIC)
    return inv.by_designator(name)


def test_stuck_at_goes_to_signal_pins_only():
    r = rails_of(PMIC)
    op = _element("XOP2177_1")
    for mode in ("fixed_to_0", "fixed_to_1"):
        assert pin_targets(mode, op, "ic_digital", r) == [
            PinTarget(0, "N7"), PinTarget(1, "N2"), PinTarget(4, "N3")]


def test_open_circuit_goes_to_every_pin_of_an_ic():
    r = rails_of(PMIC)
    assert [t.pin for t in pin_targets("open_circuit", _element("XLDO_1"), "ic_digital", r)] == [0, 1, 2, 3, 4]


@pytest.mark.parametrize("mode,designator,group", [
    ("open_circuit", "RR_X1", "a6_resistor_film"),   # two-terminal part
    ("open_circuit", "XOP2177_1", "thyristor"),      # a group that declares pin roles
    ("drift", "RR_X1", "a6_resistor_film"),
    ("short_circuit", "CCin1", "a6_capacitor_ceramic"),
])
def test_modes_that_stay_one_part_level_fault(mode, designator, group):
    assert pin_targets(mode, _element(designator), group, rails_of(PMIC)) is None
```

- [ ] **Step 3: Run the tests to see them fail**

Run: `PYTHONPATH=. PYTHONUTF8=1 ../backend-reliability-standards/venv/Scripts/python -m pytest tests/test_pin_targets.py -q -p no:cacheprovider`

Expected: fails, with `ModuleNotFoundError: app.services.pin_targets`.

- [ ] **Step 4: Implement `app/services/pin_targets.py`**

```python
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
```

- [ ] **Step 5: Run the tests to see them pass**

Run: `... -m pytest tests/test_pin_targets.py -q -p no:cacheprovider`

Expected: all pass. If `build_inventory(PMIC)` needs the Altium micro normalisation (the fixture has none) or `by_designator` fails for `XOP2177_1`, adapt the helper, not the assertions.

- [ ] **Step 6: Update `tests/test_fault_plan.py` for per-pin λ and the new rules.**
  - Change `test_per_pin_expansion_does_not_multiply_the_lambda` to assert each of its 2 faults has `lambda_mode == 4.5` and `pin_count == 2`, with `total_lambda == 9.0`.
  - Change `test_an_ic_open_circuit_is_tried_on_every_pin` to assert each fault has `lambda_mode == 2.25`, with `total_lambda == 9.0`.
  - Add these tests:

```python
from pathlib import Path
from app.services.simulators.dialects.altium_dialect import AltiumDialect

PMIC = (Path(__file__).parent / "fixtures" / "altium" / "pmic_top.nsx").read_text(encoding="utf-8")


def _pmic_plan(components, **kw):
    return FaultPlanService().build(document_id="doc1", components=components,
                                    netlist_text=PMIC, netlist_import_id="imp1",
                                    dialect=AltiumDialect(), **kw)


def _ic(cid, name, lam=5.04):
    return comp(cid, name, [("fixed_to_1", 5.0, lam * 0.05), ("fixed_to_0", 5.0, lam * 0.05),
                            ("open_circuit", 90.0, lam * 0.9)], group="ic_digital")


def test_the_pmic_op_amp_gets_eleven_pin_faults_that_sum_to_its_rate():
    plan = _pmic_plan([_ic("c1", "OP2177_1")], supply_net="L1")
    by_mode = {}
    for f in plan.faults:
        by_mode.setdefault(f.mode, []).append(f.pin)
    assert by_mode == {"fixed_to_1": [0, 1, 4], "fixed_to_0": [0, 1, 4], "open_circuit": [0, 1, 2, 3, 4]}
    assert plan.total_lambda == pytest.approx(5.04)
    assert sum(f.lambda_mode for f in plan.faults) == pytest.approx(5.04)


def test_stuck_at_1_holds_a_pin_at_the_parts_own_supply():
    plan = _pmic_plan([_ic("c1", "OP2177_1"), _ic("c2", "LDO_1")], supply_net="L1")
    nets = {(f.designator, f.mode): f.supply_net for f in plan.faults if f.mode == "fixed_to_1"}
    assert nets[("OP2177_1", "fixed_to_1")] == "N4"     # its own +5 V, not the 12 V battery
    assert nets[("LDO_1", "fixed_to_1")] == "L1"


def test_stuck_at_1_on_a_part_with_no_supply_pin_uses_the_document_supply_net():
    net = "* t\nVCC vcc 0 DC 5\nXU9 a b BUF\n.subckt BUF i o\nR1 i o 1k\n.ends\n.end\n"
    plan = FaultPlanService().build(document_id="d", netlist_text=net, netlist_import_id="i",
                                    supply_net="vcc",
                                    components=[comp("c1", "XU9", [("fixed_to_1", 50.0, 4.0)], group="ic_digital")])
    assert {f.supply_net for f in plan.faults} == {"vcc"}


def test_narrowing_a_per_pin_campaign_keeps_the_total_exact():
    plan = build([comp("c1", "XU1", [("open_circuit", 100.0, 10.0)], group="ic_digital")])
    FaultPlanService.restrict_to(plan, ["XU1:pin0_open_circuit"])
    assert plan.injectable_lambda == pytest.approx(2.5)
    assert plan.excluded_lambda == pytest.approx(7.5)
    assert plan.injectable_lambda + plan.excluded_lambda == pytest.approx(plan.total_lambda)
    assert sorted(e.pin for e in plan.excluded) == [1, 2, 3]


def test_pin_sets_match_the_planned_faults():
    comps = [_ic("c1", "OP2177_1")]
    plan = _pmic_plan(comps, supply_net="L1")
    sets = FaultPlanService().pin_sets(comps, PMIC, "L1", dialect=AltiumDialect())
    for mode in ("fixed_to_1", "fixed_to_0", "open_circuit"):
        assert [t.pin for t in sets[("op2177_1", mode)]] == [f.pin for f in plan.faults if f.mode == mode]
    assert sets[("op2177_1", "open_circuit")][2].net == "N4"
```

- [ ] **Step 7: Run the tests to see them fail**

Run: `... -m pytest tests/test_fault_plan.py -q -p no:cacheprovider`

Expected: the new and changed tests fail.

- [ ] **Step 8: Implement the planner changes** in `app/services/fault_plan_service.py`.
  - **Remove the name-only rail rule.** Delete `_RAIL_HINTS` and `_is_rail`; `supply_rails` replaces them.
  - **Factor out the element lookup.** Move the lookup at the top of `_plan_component` (schematic name first, then `dialect.to_card`) into `_find_element(inventory, designator, dialect, netlist)`, so that `pin_sets` uses the same lookup.
  - **In `build`:** compute `rails = supply_rails(parse_cards(netlist), supply_net)` once and pass it to `_plan_component`.
  - **In `_plan_component`, for each mode**, replace the `_expand` call with `targets = pin_targets(mode, element, mode_group, rails)`:
    - `targets is None`: build one spec exactly as today, with `pin=None`, `pin_count=None`, `supply_net=supply_net`, and the full λ.
    - `targets == []`: keep today's exclusion with its detail text, `INJECTION_FAILED`, and the full λ.
    - Otherwise:
      - `share = lam / len(targets)`;
      - `rail = positive_rail(element.nodes, rails) or supply_net` when `mech.needs_supply_net`, else `supply_net`;
      - for each target, build `InjectionSpec(designator=element.designator, mode, mode_group, pin=t.pin, supply_net=rail, params=dict(mech.params))`, then run the existing `apply_fault` check.
      - On success, add `PlannedFault(..., pin=t.pin, pinCount=len(targets), lambdaMode=share, supplyNet=rail)`.
      - On `InjectionError`, add `ExcludedFault(..., pin=t.pin, pinCount=len(targets), lambdaMode=share, reason=INJECTION_FAILED, detail=...)`.
  - **`_lambda_by_mode`:** key on `(component_id, mode, pin)` and rewrite its docstring: each pin fault carries its own share, so a plain sum per distinct fault is exact.
  - **`restrict_to`:** each dropped fault becomes an `ExcludedFault` that carries `pin`, `pin_count` and its own `lambda_mode` share.
  - **New method `pin_sets`:**

```python
    def pin_sets(self, components: list[dict[str, Any]], netlist_text: str,
                 supply_net: Optional[str], dialect: Optional[Dialect] = None,
                 ) -> dict[tuple[str, str], list[PinTarget]]:
        """(component name lower-cased, mode) -> the pins that mode expands to,
        for every mode the planner would expand per pin. The FMEDA sheet builds
        its per-pin rows from this, so rows and faults share one rule (D4)."""
        resolved = _resolve_dialect(netlist_text, dialect)
        netlist, _ = resolved.strip_analyses(netlist_text)
        inventory = build_inventory(netlist)
        rails = supply_rails(parse_cards(netlist), supply_net)
        out: dict[tuple[str, str], list[PinTarget]] = {}
        for comp in components:
            name = (comp.get("name") or "").strip()
            element = _find_element(inventory, name, resolved, netlist) if name else None
            if element is None:
                continue
            breakdown = comp.get("breakdown") or {}
            detail = breakdown.get("modes_detail") or breakdown.get("modesDetail") or {}
            for m in breakdown.get("modes") or []:
                targets = pin_targets(m.get("mode", ""), element, detail.get("mode_group") or "", rails)
                if targets:
                    out[(name.lower(), m.get("mode", ""))] = targets
        return out
```

- [ ] **Step 9: Model fields** in `app/models/fault_simulation.py`.
  - `PlannedFault`:
    - `pin_count: Optional[int] = Field(None, alias="pinCount")`;
    - `supply_net: Optional[str] = Field(None, alias="supplyNet")`, commented as "the net a stuck-at-1 fault holds its pin at (D8)".
  - `ExcludedFault`:
    - `pin: Optional[int] = None`;
    - `pin_count: Optional[int] = Field(None, alias="pinCount")`.

- [ ] **Step 10: The run re-injects with the fault's own supply, and the tally sums the shares.**
  - In `fault_simulation_service.py:236`, change `supply_net=plan.supply_net` to `supply_net=planned.supply_net or plan.supply_net`.
  - In `FaultSimulationService._tally`:
    - key `by_mode` on `(f.component_id if f else r.designator, r.mode, f.pin if f else None)`, where `f` is the planned fault;
    - the detected λ is the sum of `lambda_mode` over OK runs that detected;
    - docstring: each pin fault carries its own share, so a mode detected on some pins gets those pins' shares.
  - Add a test to the existing `_tally` tests (`grep -rln "_tally" tests`): two pin faults of one mode, each λ 4.5; pin 0 is detected and pin 1 is not. Then `detected_lambda == 4.5`.

- [ ] **Step 11: Run the tests to see them pass**

Run: `... -m pytest tests/test_pin_targets.py tests/test_fault_plan.py tests/test_fault_plan_drafts.py tests/test_injection.py tests/test_fault_simulation_api.py -q -p no:cacheprovider`, then the full suite.

Expected: everything passes, and the FAILED lines equal the baseline. Existing tests that asserted a per-pin fault's λ equal to the full mode λ must be updated to the share, and the report must list them.

- [ ] **Step 12: Commit**

```bash
git add app/services/pin_targets.py app/services/fault_plan_service.py app/models/fault_simulation.py app/services/fault_simulation_service.py tests/test_pin_targets.py tests/test_fault_plan.py tests/fixtures/altium/pmic_top.nsx
git commit -m "Find supply rails from the circuit and share a mode's rate across its pins"
```

---

### Task B2: Coverage counted per pin (backend, lane A)

**Files:**
- Modify: `app/models/fault_simulation.py` (`FaultRunResult`)
- Modify: `app/services/fault_simulation_service.py` (run construction, lines around 295-310; `_tally` already counts per pin since B1)
- Modify: `app/services/coverage_service.py` (`reweight`, `_lambda_index`)
- Test: the existing tally and coverage tests (find them with `grep -rln "_tally\|reweight" tests`), plus new cases.

**Interfaces:**
- Consumes (B1): `PlannedFault.pin`, `PlannedFault.pin_count`; a per-pin fault's `lambda_mode` is its share.
- Produces:
  - `FaultRunResult.pin: Optional[int] = None`;
  - `FaultRunResult.pin_count: Optional[int] = Field(None, alias="pinCount")`;
  - both copied from the planned fault on the OK path and the FAILED path.

- [ ] **Step 1: Write the failing tests.** Add them to the existing coverage test file (e.g. `tests/test_coverage_service.py`) and to the service tests:
  - **Run records carry the pin:** a campaign over a per-pin fault stores `pin` and `pinCount` on its run entries, on both the OK and the FAILED path.
  - **`reweight`**, with `component λ_mode = 10`, `pinCount = 2`:

```python
def test_reweight_credits_each_detected_pin_its_share():
    run = {"runs": [
        {"designator": "XU1", "mode": "open_circuit", "pin": 0, "pinCount": 2, "status": "ok", "detected": True},
        {"designator": "XU1", "mode": "open_circuit", "pin": 1, "pinCount": 2, "status": "ok", "detected": False}],
        "excluded": []}
    comps = [{"name": "XU1", "status": "computed",
              "breakdown": {"modes": [{"mode": "open_circuit", "lambda_mode": 10.0}]}}]
    out = reweight(run, comps)
    assert out["detectedLambda"] == 5.0 and out["totalLambda"] == 10.0 and out["coverage"] == 0.5


def test_reweight_reads_a_run_stored_before_pins_were_recorded():
    """Older runs have no pin/pinCount: the pin comes from the label and the
    pin count from the distinct pins recorded for that mode."""
    run = {"runs": [
        {"designator": "XU1", "mode": "fixed_to_0", "label": "XU1:pin0_fixed_to_0", "status": "ok", "detected": True},
        {"designator": "XU1", "mode": "fixed_to_0", "label": "XU1:pin2_fixed_to_0", "status": "ok", "detected": False}],
        "excluded": []}
    comps = [{"name": "XU1", "status": "computed",
              "breakdown": {"modes": [{"mode": "fixed_to_0", "lambda_mode": 8.0}]}}]
    out = reweight(run, comps)
    assert out["detectedLambda"] == 4.0 and out["totalLambda"] == 8.0


def test_reweight_is_unchanged_for_part_level_modes():
    run = {"runs": [{"designator": "R1", "mode": "open_circuit", "label": "R1:open_circuit",
                     "status": "ok", "detected": True}], "excluded": []}
    comps = [{"name": "R1", "status": "computed",
              "breakdown": {"modes": [{"mode": "open_circuit", "lambda_mode": 3.0}]}}]
    assert reweight(run, comps)["detectedLambda"] == 3.0
```

  - Also test that an excluded pin entry (with `pin` and `pinCount`) counts its share in the total but not in the detected λ.

- [ ] **Step 2: Run the tests to see them fail.**

- [ ] **Step 3: Implement.**
  - **Run records:** set `pin=planned.pin, pinCount=planned.pin_count` in both `FaultRunResult(...)` constructions.
  - **`reweight`:**
    - pairs become triples `(designator lower-cased, mode, pin)`;
    - the pin comes from the `pin` field, else from the label `re.search(r":pin(\d+)_", label)`, else None;
    - `pinCount` comes from the field, else from the number of distinct pins recorded for that `(designator, mode)` across runs and exclusions;
    - a triple's λ is `idx[(designator, mode)] / pinCount` when the pin is set, else the full λ;
    - `pendingModes` still counts distinct `(designator, mode)` pairs, not pins.
  - Update the module docstring: "each (designator, mode) pair counts once" becomes "each pin counts its share".

- [ ] **Step 4: Run the tests** in the touched files plus `tests/test_fault_simulation_api.py`, then the full suite, and compare with the baseline.

- [ ] **Step 5: Commit**

```bash
git commit -m "Record each run's pin and reweigh stored coverage per pin"
```

---

### Task B3: FMEDA rows per pin, drift wording, and export columns (backend, lane B)

**Files:**
- Modify: `app/services/fmeda_sheet_service.py` (`generate`, `_index_simulation`, `_observe`)
- Modify: `app/models/fmeda_sheet.py` (`FmedaRow`)
- Modify: `app/api/v1/fmeda_sheet.py` (`generate_sheet`, `add_failure_mode`, `_GENERATED_COLUMNS`)
- Modify: `app/services/fmeda_export.py` (`_FMEDA_COLUMNS`)
- Modify: `app/services/reqif_export.py` (the failure-mode key)
- Test: `tests/test_fmeda_generation.py`, `tests/test_fmeda_sheet_api.py`, and the export tests (`grep -rln "_FMEDA_COLUMNS\|reqif" tests`)

**Interfaces:**
- Consumes (B1): `PinTarget`, and `FaultPlanService().pin_sets(components, netlist_text, supply_net, dialect=None)`.
- Consumes (B2): run entries MAY carry `pin` / `pinCount`. When absent, the pin is read from `label` with `:pin(\d+)_`.
- Produces:
  - `FmedaRow.pin: Optional[int] = None`;
  - `FmedaRow.pin_net: Optional[str] = Field(None, alias="pinNet")`;
  - `FmedaSheetService.generate(document_id, components, effects, run=None, pin_sets=None)`.

- [ ] **Step 1: Write the failing tests** in `tests/test_fmeda_generation.py`:

```python
from app.services.pin_targets import PinTarget


def test_an_ic_mode_gets_one_row_per_pin_with_its_share():
    comps = [comp("c1", "XU1", 10.0, [("fixed_to_0", 50.0, 5.0)])]
    pins = {("xu1", "fixed_to_0"): [PinTarget(0, "N7"), PinTarget(2, "N3")]}
    rows = FmedaSheetService().generate("d", comps, EFFECTS[:1], None, pin_sets=pins).rows
    assert [(r.pin, r.pin_net) for r in rows] == [(0, "N7"), (2, "N3")]
    assert all(r.failure_mode == "fixed_to_0" for r in rows)
    assert [r.failure_mode_distribution for r in rows] == [25.0, 25.0]
    assert sum(r.failure_rate_fm for r in rows) == 5.0


def test_each_pin_row_takes_its_own_pins_verdict():
    comps = [comp("c1", "XU1", 10.0, [("fixed_to_0", 50.0, 5.0)])]
    pins = {("xu1", "fixed_to_0"): [PinTarget(0, "N7"), PinTarget(2, "N3")]}
    run = {"runs": [
        {"designator": "XU1", "mode": "fixed_to_0", "pin": 0, "label": "XU1:pin0_fixed_to_0",
         "status": "ok", "detected": True, "reasons": ["dc out of band on v(a)"]},
        {"designator": "XU1", "mode": "fixed_to_0", "label": "XU1:pin2_fixed_to_0",   # older run: no pin field
         "status": "ok", "detected": False, "reasons": []}]}
    rows = FmedaSheetService().generate("d", comps, EFFECTS[:1], run, pin_sets=pins).rows
    assert [(r.pin, r.simulation_detected) for r in rows] == [(0, True), (2, False)]
    assert rows[0].local_effect == "dc out of band on v(a)"


def test_a_pin_row_the_last_campaign_did_not_run_reads_as_not_simulated():
    comps = [comp("c1", "XU1", 10.0, [("open_circuit", 90.0, 9.0)])]
    pins = {("xu1", "open_circuit"): [PinTarget(0, "vcc"), PinTarget(1, "0")]}
    run = {"runs": [{"designator": "XU1", "mode": "open_circuit", "label": "XU1:open_circuit",
                     "status": "ok", "detected": True, "reasons": ["x"]}]}      # pre-66461ec run
    rows = FmedaSheetService().generate("d", comps, EFFECTS[:1], run, pin_sets=pins).rows
    assert all(r.simulated is False for r in rows)
    assert all("not simulated" in r.local_effect.lower() for r in rows)


def test_the_quantity_multiplies_each_pin_row():
    c = comp("c1", "XU1", 10.0, [("fixed_to_0", 50.0, 5.0)]); c["quantity"] = 2
    pins = {("xu1", "fixed_to_0"): [PinTarget(0, "a"), PinTarget(1, "b")]}
    rows = FmedaSheetService().generate("d", [c], EFFECTS[:1], None, pin_sets=pins).rows
    assert [r.failure_rate_fm for r in rows] == [5.0, 5.0]


def test_a_drift_row_names_the_drift_size_it_was_simulated_at():
    comps = [comp("c1", "R1", 10.0, [("drift", 40.0, 4.0)])]
    run = {"runs": [{"designator": "R1", "mode": "drift", "label": "R1:drift[pct=-20]",
                     "status": "ok", "detected": True, "reasons": ["dc out of band on v(out)"]}]}
    row = FmedaSheetService().generate("d", comps, EFFECTS[:1], run).rows[0]
    assert row.local_effect == "at -20% drift: dc out of band on v(out)"
```

  Also add:
  - one test in `test_fmeda_sheet_api.py` showing that `pin` / `pinNet` are generated columns, so a PUT cannot change them;
  - one API test that stores a netlist import and an IC component and gets pin rows back from `POST /fmeda/generate`. Follow that file's existing fake-DB pattern.
  - one export test: the Excel sheet has a "Pin" column holding `pin 2 (N4)` for a pin row and empty for a part-level row, and the ReqIF export has two Failure Mode objects for two pins of one mode.

- [ ] **Step 2: Run the tests to see them fail.**

- [ ] **Step 3: Implement.**
  - **`generate(..., pin_sets=None)`:** for each mode, `targets = (pin_sets or {}).get((name.lower(), mode))`.
    - If present, emit rows per target × effect:
      - `failureModeDistribution = alpha / n`;
      - `failureRateFm = lambda_mode * quantity / n`;
      - `pin=t.pin`, `pinNet=t.net`;
      - the verdict comes from the index key `(name.lower(), mode, t.pin)`.
    - If absent, today's behaviour, unchanged.
  - **`_index_simulation`:**
    - keep the part-level grouping (the `_observe` multi-run text) under `(designator, mode)`;
    - ALSO index each run under `(designator, mode, pin)`, with the pin from the field or the label, using the single-run branch of `_observe`;
    - a pin row with no entry gets `NOT_SIMULATED`.
  - **Drift wording:** when a run's label carries `[pct=<v>]` and the mode is `drift`, prefix the observed text with `at {v:+g}% drift: `. Apply it in `_observe`'s single-run OK branch and in the pin branch.
  - **`FmedaRow`:** `pin: Optional[int] = None`, `pin_net: Optional[str] = Field(None, alias="pinNet")`. Add both to `_GENERATED_COLUMNS` (`("pin", "pin")`, `("pin_net", "pinNet")`).
  - **API:** `generate_sheet` and `add_failure_mode` compute `pin_sets`.
    - Load the latest netlist import through `NetlistImportRepo(db).get_latest_by_document(document_id)`. With no import or no content, use `pin_sets = {}`, without raising (a standards document has none).
    - `supply_net` is the newest campaign run's `settings.supplyNet` if there is one, else None.
    - Call `FaultPlanService().pin_sets(components, content, supply_net)` and pass the result to `generate`.
  - **Exports:**
    - Excel: add `_Column("Pin", lambda r: f"pin {r.pin} ({r.pin_net})" if r.pin is not None else "", 12)` right after "Failure Mode".
    - ReqIF: the failure-mode key and title include the pin when set: `f"{component}: {mode} · pin {pin} ({net})"`.

- [ ] **Step 4: Run the tests** in the touched files plus `tests/test_fmeda_ai.py`, then the full suite, and compare with the baseline.

- [ ] **Step 5: Commit**

```bash
git commit -m "Give each IC pin its own FMEDA rows, and name the drift size in the sheet"
```

---

### Task B4: Adjustable drift size (backend, lane A, after B2)

**Files:**
- Modify: `app/models/fault_simulation.py` (`SimulationRequest`, new `PlanSettings`)
- Modify: `app/services/fault_plan_service.py` (`build(..., drift_pct, drift_overrides)`, drift params)
- Modify: `app/api/v1/fault_simulation.py` (`build_plan` route: body; `start_simulation`: pass the drift settings and store them)
- Test: `tests/test_fault_plan.py`, `tests/test_fault_simulation_api.py`, `tests/test_injection_values.py` (or wherever drift injection is tested)

**Interfaces:**
- Produces:
  - `SimulationRequest.drift_pct: float = Field(50.0, alias="driftPct")`;
  - `SimulationRequest.drift_overrides: dict[str, float] = Field(default_factory=dict, alias="driftOverrides")`;
  - `PlanSettings(supplyNet: str | None, requireConfirmed: bool = True, driftPct: float = 50.0, driftOverrides: dict[str, float] = {})`;
  - a shared validator: −99 ≤ pct ≤ 99, pct ≠ 0, with the message "drift must be between -99 and +99 %, and not 0";
  - `FaultPlanService.build(..., drift_pct: float = 50.0, drift_overrides: dict[str, float] | None = None)`;
  - the run's `settings` gains `driftPct` and `driftOverrides`.

- [ ] **Step 1: Write the failing tests.**

```python
# tests/test_fault_plan.py
def test_the_campaign_drift_size_goes_into_the_fault_and_its_label():
    plan = build([comp("c1", "R1", [("drift", 100.0, 5.0)])], drift_pct=-20.0)
    [f] = plan.faults
    assert f.params == {"pct": -20.0}
    assert f.label == "R1:drift[pct=-20]"


def test_a_per_part_override_wins_over_the_campaign_value():
    plan = build([comp("c1", "R1", [("drift", 100.0, 5.0)])],
                 drift_pct=-20.0, drift_overrides={"c1": 30.0})
    assert plan.faults[0].params == {"pct": 30.0}


def test_an_override_for_an_unknown_part_is_ignored():
    plan = build([comp("c1", "R1", [("drift", 100.0, 5.0)])], drift_overrides={"gone": 10.0})
    assert plan.faults[0].params == {"pct": 50.0}
```

```python
# tests/test_fault_simulation_api.py (follow the file's client/fake-DB pattern)
# - POST /simulation/plan with JSON {"driftPct": -20} -> the drift fault's label ends "[pct=-20]"
# - the query form ?supply_net=... still works with no body
# - POST /simulation/plan with {"driftPct": 0} -> 422 whose detail mentions "-99 and +99"
# - {"driftOverrides": {"c1": 100}} -> 422
# - POST /simulation stores settings.driftPct and settings.driftOverrides on the run
```

```python
# injection at the range ends (rules.RULE_VALUE_DRIFT)
def test_drift_at_the_range_ends_gives_a_valid_value():
    net = "* t\nV1 a 0 1\nR1 a 0 10k\n.end\n"
    low = apply_fault(net, InjectionSpec(designator="R1", mode="drift", params={"pct": -99.0}))
    high = apply_fault(net, InjectionSpec(designator="R1", mode="drift", params={"pct": 99.0}))
    assert "R1 a 0 100" in low            # 10k x 0.01
    assert "R1 a 0 19.9k" in high         # 10k x 1.99
```

  Adapt the expected text to `fmt()`'s real output (e.g. `19.9k` or `19900`); the values must be 100 Ω and 19.9 kΩ.

- [ ] **Step 2: Run the tests to see them fail.**

- [ ] **Step 3: Implement.**
  - **Planner:** in `_plan_component`, for a mode whose `mechanism(mode).rule == RULE_VALUE_DRIFT`, set `params = {**mech.params, "pct": effective}`, where `effective = drift_overrides.get(comp_id, drift_pct)`. Thread `drift_pct` / `drift_overrides` from `build`. Overrides are keyed by component id; unknown ids are simply never looked up.
  - **Models:** `SimulationRequest` gets `drift_pct` and `drift_overrides` with a `field_validator` that applies the shared rule to the value and to every override. `PlanSettings` is a new model with the same validator.
  - **Plan route:** accept `settings: PlanSettings | None = Body(None)` alongside the existing query parameters. Body values win when a body is sent. Pass `drift_pct` / `drift_overrides` to `_PLANNER.build`.
  - **Start route:** pass `request.drift_pct` / `request.drift_overrides` to `_PLANNER.build`, and add `"driftPct"` and `"driftOverrides"` to the stored `settings`.

- [ ] **Step 4: Run the tests** in the touched files, then the full suite, and compare with the baseline.

- [ ] **Step 5: Commit**

```bash
git commit -m "Let the user set the drift size for a campaign and per part"
```

---

### Task F1: FMEDA pin rows in the page (frontend, lane C)

**Files:**
- Create: `lib/fmeda/grouping.ts`, `lib/fmeda/grouping.test.ts`
- Modify: `components/reliability-standards/FmedaSheetPhase.tsx` (move `ModeGroup`, `ComponentGroup`, `modeKey` and `groupRows` out to `lib/fmeda/grouping.ts`; use `modeHeading`)
- Modify: `types/fmedaSheet.ts` (`FmedaRow`: `pin?: number | null; pinNet?: string | null`)
- Modify: `package.json` (`test:unit` adds `"lib/fmeda/*.test.ts"`)

**Interfaces:**
- Consumes (B3): rows may carry `pin` and `pinNet`.
- Produces:
  - `groupRows(rows: FmedaRow[]): ComponentGroup[]`;
  - `modeKey(componentId: string, failureMode: string, pin?: number | null): string`, returning `componentId|failureMode|pin` (the pin part is empty when there is no pin);
  - `modeHeading(mode: { failureMode: string; pin?: number | null; pinNet?: string | null }): string`.
- `ModeGroup` gains `pin: number | null` and `pinNet: string | null`.

- [ ] **Step 1: Write the failing tests** `lib/fmeda/grouping.test.ts`:

```ts
import { test } from "node:test";
import assert from "node:assert/strict";
import { groupRows, modeKey, modeHeading } from "./grouping";
import type { FmedaRow } from "@/types/fmedaSheet";

const row = (over: Partial<FmedaRow>): FmedaRow => ({
    id: Math.random().toString(36), rowNumber: 1, componentId: "c1", componentName: "OP2177_1",
    componentFailureRate: 5.04, failureMode: "fixed_to_1", failureModeDistribution: 1.67,
    failureRateFm: 0.084, systemEffectId: "se1", incomplete: false, ...over,
} as FmedaRow);

test("pin rows of one mode become separate mode groups", () => {
    const groups = groupRows([row({ pin: 0, pinNet: "N7" }), row({ pin: 1, pinNet: "N2" }),
                              row({ pin: 0, pinNet: "N7", systemEffectId: "se2" })]);
    assert.equal(groups[0].modes.length, 2);
    assert.equal(groups[0].modes[0].rows.length, 2);
    assert.equal(groups[0].rowCount, 3);
});

test("part-level rows group exactly as before", () => {
    const groups = groupRows([row({}), row({ systemEffectId: "se2" }), row({ failureMode: "open_circuit" })]);
    assert.deepEqual(groups[0].modes.map((m) => [m.failureMode, m.pin]), [["fixed_to_1", null], ["open_circuit", null]]);
});

test("the mode key includes the pin", () => {
    assert.notEqual(modeKey("c1", "fixed_to_1", 0), modeKey("c1", "fixed_to_1", 1));
    assert.equal(modeKey("c1", "fixed_to_1"), modeKey("c1", "fixed_to_1", null));
});

test("a pin row's heading names the pin and its net", () => {
    assert.equal(modeHeading({ failureMode: "fixed_to_1", pin: 2, pinNet: "N4" }), "fixed_to_1 · pin 2 (N4)");
    assert.equal(modeHeading({ failureMode: "open_circuit", pin: null }), "open_circuit");
});
```

  Adapt the `row()` required fields to the real `FmedaRow` type; the assertions stay.

- [ ] **Step 2: Run `npm run test:unit` to see them fail** (the module is not found).

- [ ] **Step 3: Implement.**
  - Move the grouping code into `lib/fmeda/grouping.ts` unchanged, then:
    - match a mode on `failureMode` AND `pin ?? null`;
    - carry `pin` / `pinNet` on the `ModeGroup`;
    - add `modeHeading`.
  - In `FmedaSheetPhase.tsx`:
    - import them;
    - render `Failure Mode: {modeHeading(mode) || "(not yet specified)"}` in the header (line ~356);
    - pass `mode.pin` to `modeKey` everywhere it is called (lines ~524 and ~1451);
    - in the flat-table cell (line ~612), show `modeHeading(row)`.

- [ ] **Step 4: Run** `npm run test:unit`, `npx tsc --noEmit` and `npx eslint lib/fmeda components/reliability-standards/FmedaSheetPhase.tsx types/fmedaSheet.ts`. All must be clean.

- [ ] **Step 5: Commit**

```bash
git commit -m "Show an IC's FMEDA rows per pin"
```

---

### Task F2: Drift size input and per-part override (frontend, lane C, after F1)

**Files:**
- Create: `lib/simulation/drift.ts`, `lib/simulation/drift.test.ts`
- Modify: `lib/api/faultSimulation.ts` (`buildPlan`: JSON body)
- Modify: `types/faultSimulation.ts`:
  - `SimulationRequest.driftPct?`, `SimulationRequest.driftOverrides?`;
  - the run `settings` gains `driftPct?`, `driftOverrides?`;
  - `PlannedFault.pinCount?: number | null`, `PlannedFault.supplyNet?: string | null`;
  - `ExcludedFault.pin?`, `ExcludedFault.pinCount?`.
- Modify: `components/reliability-standards/Phase4Simulation.tsx`

**Interfaces:**
- Consumes (B4):
  - `POST /simulation/plan` with JSON body `{supplyNet, driftPct, driftOverrides}`;
  - `SimulationRequest.driftPct` / `driftOverrides`;
  - run `settings.driftPct` / `driftOverrides`.
- Consumes (B1): `PlannedFault.supplyNet` (the preview must send it) and `params` (the preview must send them).
- Produces:
  - `validateDrift(value: number | string | null | undefined): string | null`, the error text or null;
  - `stripParams(label: string): string`;
  - `remapSelection(selected: string[], labels: string[]): string[]`;
  - `effectiveDrift(componentId: string, campaign: number, overrides: Record<string, number>): number`.

- [ ] **Step 1: Write the failing tests** `lib/simulation/drift.test.ts`:

```ts
import { test } from "node:test";
import assert from "node:assert/strict";
import { validateDrift, stripParams, remapSelection, effectiveDrift } from "./drift";

test("drift must be between -99 and +99 and not 0", () => {
    assert.equal(validateDrift(-99), null);
    assert.equal(validateDrift(99), null);
    assert.equal(validateDrift(-20.5), null);
    for (const bad of [0, 100, -100, "", null, undefined, "abc"]) {
        assert.equal(typeof validateDrift(bad as never), "string", `rejects ${String(bad)}`);
    }
});

test("a label's parameters are stripped for matching", () => {
    assert.equal(stripParams("R1:drift[pct=50]"), "R1:drift");
    assert.equal(stripParams("XU1:pin0_open_circuit"), "XU1:pin0_open_circuit");
});

test("a selection survives a change of drift size", () => {
    const now = ["R1:drift[pct=-20]", "XU1:pin0_open_circuit", "C1:drift[pct=-20]"];
    assert.deepEqual(remapSelection(["R1:drift[pct=50]", "XU1:pin0_open_circuit"], now),
                     ["R1:drift[pct=-20]", "XU1:pin0_open_circuit"]);
});

test("a part's override wins over the campaign value", () => {
    assert.equal(effectiveDrift("c1", -20, { c1: 30 }), 30);
    assert.equal(effectiveDrift("c2", -20, { c1: 30 }), -20);
});
```

- [ ] **Step 2: Run `npm run test:unit` to see them fail.**

- [ ] **Step 3: Implement `lib/simulation/drift.ts`:**

```ts
/** Drift size rules shared by the Fault simulation step (feature 12). */
export const DRIFT_DEFAULT = 50;

/** null when valid; otherwise the text to show under the input. */
export function validateDrift(value: number | string | null | undefined): string | null {
    const n = typeof value === "number" ? value : value === "" || value == null ? NaN : Number(value);
    if (!Number.isFinite(n)) return "Enter a drift between -99 and +99 %.";
    if (n === 0) return "A drift of 0 % changes nothing; enter a value between -99 and +99 %.";
    if (n < -99 || n > 99) return "Drift must be between -99 and +99 %.";
    return null;
}

/** A fault label without its [..] parameters: "R1:drift[pct=50]" -> "R1:drift". */
export const stripParams = (label: string): string => label.replace(/\[[^\]]*\]$/, "");

/** Keep every selected fault whose label only changed in its parameters. */
export function remapSelection(selected: string[], labels: string[]): string[] {
    const wanted = new Set(selected.map(stripParams));
    return labels.filter((l) => wanted.has(stripParams(l)));
}

export const effectiveDrift = (componentId: string, campaign: number,
                               overrides: Record<string, number>): number =>
    overrides[componentId] ?? campaign;
```

- [ ] **Step 4: Wire it up.**
  - **`buildPlan`:** POST a JSON body `{ supplyNet, requireConfirmed, driftPct, driftOverrides }`, with no query string. Use the `post` helper's body argument, as `startSimulation` does.
  - **`Phase4Simulation.tsx` state and planning:**
    - add `const [driftPct, setDriftPct] = useState<number | string>(DRIFT_DEFAULT)` and `const [driftOverrides, setDriftOverrides] = useState<Record<string, number>>({})`;
    - `loadPlan` sends both, but only when `validateDrift(driftPct) === null` and every override is valid; add them to its dependency list.
  - **Controls:**
    - a Mantine `NumberInput` labelled "Drift size (%)" next to the Supply net control, with min −99, max 99, and an `error` from `validateDrift`;
    - in the fault table, for a fault with `f.mode === "drift"`, render a small `NumberInput` (placeholder: the campaign value; empty means no override) in the Failure mode cell, showing `effectiveDrift(f.componentId, Number(driftPct), driftOverrides)`. Clearing it deletes the override.
  - **Selection:** the effect at ~253-262 maps `restoredSelection` and the current selection through `remapSelection` when the plan's labels change, instead of an exact `includes`.
  - **Restore:** in `showRun`, `setDriftPct(s.driftPct ?? DRIFT_DEFAULT)` and `setDriftOverrides(s.driftOverrides ?? {})`.
  - **Start:** `start` sends `driftPct: Number(driftPct), driftOverrides`. The Start buttons are disabled while any drift value is invalid.
  - **Preview:** `openPreview` sends the fault's `params` and `supplyNet: f.supplyNet ?? plan?.supplyNet ?? null`. Change its signature to take the `PlannedFault`.
  - **Wording:** update the supply-net comment and help text. Stuck at 1 now uses each part's own supply pin when it has one; the Supply net setting is the fallback.

- [ ] **Step 5: Run** `npm run test:unit`, `npx tsc --noEmit` and `npx eslint` on the touched files. All must be clean.

- [ ] **Step 6: Commit**

```bash
git commit -m "Let the user set the drift size for a campaign and override it per part"
```

---

### Task T-final: Merge the lanes, verify live, update the docs (controller)

- [ ] **Step 1:** Cherry-pick lane B's commits onto `feature/pin-rows-drift`, after lane A. Resolve nothing by hand without re-running the suite. Run the full backend suite (baseline only) and the frontend `test:unit`, `tsc` and eslint.
- [ ] **Step 2: Live checks.**
  - The PMIC plan through the Altium dialect: OP2177_1 has 11 faults, with stuck at 1 at N4.
  - An LTspice campaign on `tests/fixtures/op_point_demo.net` with the IC's modes and one resistor at drift −20%: the faulted deck shows R × 0.8, and the sheet has per-pin rows with per-pin verdicts.
- [ ] **Step 3: Docs.**
  - Features 11 and 12 get status 🟢 and a §Verification with the date and results.
  - The planning README rows 11 and 12 are updated.
- [ ] **Step 4:** Commit the docs. Report to the user; no push.
