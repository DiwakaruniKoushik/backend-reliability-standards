# Simulator Plugin Architecture Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn the single hardcoded `LTspiceSimulator` into a plugin system of dialects and engines, with LTspice as the first plugin behaving exactly as it does today, and fix the two netlist defects found while probing.

**Architecture:** A `Dialect` describes a netlist language (detection, normalisation, how outputs are requested). An `Engine` executes a campaign. A registry binds them into a `SimulatorSpec`. Engines whose natural unit is one deck inherit `PerDeckEngine`, which owns the golden-first ordering and budget calibration moved out of `LocalExecutor`. Capabilities are declared as data so generic code never branches on a simulator's name.

**Tech Stack:** Python 3.11, FastAPI, Pydantic v2, pytest, spicelib, numpy.

**Spec:** `docs/superpowers/specs/2026-09-17-altium-simulator-integration-design.md`

**Scope:** This is plan 1 of 3. It ends with LTspice running through the plugin system, unchanged in behaviour, and both parser defects fixed. Plan 2 adds the Altium engine; plan 3 does the frontend. Each is independently shippable.

## Global Constraints

- **No simulator-name branching outside the registry and plugin modules.** Enforced by a test in Task 8. (Spec §5.4)
- **The runner never classifies.** Engines return measurements; `FaultSimulationService` decides detection and coverage. (Spec §2)
- **`test_local_executor_calibrates_fault_budget_from_the_golden` assertions must not change by a character.** Only the object it constructs may change. (Spec §6)
- **Every other existing test passes untouched.**
- Run tests with the repo venv: `./venv/Scripts/python.exe -m pytest` (Windows) — plain `pytest` will fail on `ModuleNotFoundError: spicelib`.
- Commit author email `koushik@safelinkinnovations.com`. Branch: `fc-integrate`.
- `SimulatorSpec.name` is persisted on runs and may never be renamed once shipped.

---

### Task 1: Fix `parse_value` unit-suffix handling

The scale prefix is dropped whenever a unit letter follows, so `100nF` parses as `100.0`. This is wrong on the LTspice path today via `_value_drift` (`rules.py:342`).

**Files:**
- Modify: `app/engine/injection/netlist.py:133-144`
- Test: `tests/test_injection_values.py` (create)

**Interfaces:**
- Consumes: nothing
- Produces: `parse_value(token: str) -> float` — unchanged signature, corrected behaviour.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_injection_values.py
"""SPICE value tokens carry a scale prefix and an optional unit that must be
ignored. Reading the whole letter run as the scale silently dropped the
multiplier: '100nF' parsed as 100, so a drift fault on a 100 nF capacitor
injected 100 farads."""
from __future__ import annotations

import pytest

from app.engine.injection.netlist import parse_value


@pytest.mark.parametrize("token, expected", [
    ("100n", 100e-9),
    ("100nF", 100e-9),       # the unit must not eat the prefix
    ("1u", 1e-6),
    ("1uF", 1e-6),
    ("2.2uF", 2.2e-6),
    ("10m", 10e-3),
    ("10mH", 10e-3),
    ("4.7k", 4700.0),
    ("4.7kOhm", 4700.0),
    ("1Meg", 1e6),           # 'meg' must beat 'm'
    ("1MegOhm", 1e6),
    ("1µF", 1e-6),           # U+00B5 MICRO SIGN
    ("1\u03bcF", 1e-6),      # U+03BC GREEK SMALL LETTER MU
    ("10", 10.0),
    ("1Ohm", 1.0),           # no scale prefix at all
    ("-2.5k", -2500.0),
])
def test_scale_prefix_survives_a_trailing_unit(token, expected):
    assert parse_value(token) == pytest.approx(expected, rel=1e-12)


def test_an_unparseable_token_still_raises():
    with pytest.raises(ValueError):
        parse_value("not-a-number")
```

- [ ] **Step 2: Run it to confirm it fails**

Run: `./venv/Scripts/python.exe -m pytest tests/test_injection_values.py -v`
Expected: FAIL on `100nF`, `1uF`, `2.2uF`, `10mH`, `4.7kOhm`, `1MegOhm`, and both micro variants.

- [ ] **Step 3: Implement the longest-prefix rule**

Replace `parse_value` at `app/engine/injection/netlist.py:133-144`:

```python
#: SPICE scale prefixes, longest first so 'meg' is matched before 'm'.
#: A token is a number, then at most one prefix, then an optional unit that
#: carries no meaning here ('100nF' is 100 nano, not 100). Reading the whole
#: letter run as the key silently dropped the multiplier.
_SCALES: tuple[tuple[str, float], ...] = (
    ("meg", 1e6),
    ("f", 1e-15), ("p", 1e-12), ("n", 1e-9),
    ("u", 1e-6), ("\u00b5", 1e-6), ("\u03bc", 1e-6),
    ("m", 1e-3), ("k", 1e3), ("g", 1e9), ("t", 1e12),
)


def parse_value(token: str) -> float:
    """Parse a SPICE value token ('2.2k', '100nF', '1meg', '10mH') to a float.

    The unit is ignored: SPICE reads the first valid scale prefix and discards
    whatever follows, so '100nF' and '100n' are the same number.
    """
    m = re.match(r"^([-+0-9.eE]+)([a-zA-Z\u00b5\u03bc]*)$", token.strip())
    if m is None:
        raise ValueError(f"cannot parse SPICE value token {token!r}")
    num = float(m.group(1))
    rest = m.group(2).lower()
    for prefix, scale in _SCALES:
        if rest.startswith(prefix):
            return num * scale
    return num
```

- [ ] **Step 4: Run the new test and the full injection suite**

Run: `./venv/Scripts/python.exe -m pytest tests/test_injection_values.py tests/test_injection.py tests/test_fault_plan.py -v`
Expected: PASS. If `test_injection.py` fails, read the failure — an existing test asserting a wrong drifted value is a bug being corrected, but confirm that reading before editing anything.

- [ ] **Step 5: Commit**

```bash
git add app/engine/injection/netlist.py tests/test_injection_values.py
git commit -m "Fix parse_value dropping the scale prefix before a unit

'100nF' parsed as 100.0, so a drift fault on a 100 nF capacitor injected
100 farads with no warning. The whole trailing letter run was looked up as
a scale key; 'nf' is not one, so the multiplier silently became 1.0.

Now takes the longest valid prefix ('meg' before 'm') and ignores the unit,
which is what SPICE does. Accepts both micro code points."
```

---

### Task 2: Stop both parsers mishandling the SPICE title line

Line 1 of a SPICE deck is the title, whatever it looks like. `build_inventory` treats it as a component card, inventing a phantom part from the project name.

**Files:**
- Modify: `app/engine/injection/netlist.py:229-270` (`parse_cards`)
- Test: `tests/test_injection_title_line.py` (create)

**Interfaces:**
- Consumes: nothing
- Produces: `parse_cards(netlist)` and `build_inventory(netlist)` skip line 1.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_injection_title_line.py
"""Line 1 of a SPICE deck is the TITLE, never an element.

LTspice writes it as a comment so the bug never showed; Altium writes a bare
title ("RLC circuit"), which was tokenized into a resistor named RLC whose
only node was the word "circuit".
"""
from __future__ import annotations

from app.engine.injection import build_inventory

BARE_TITLE = """RLC circuit
VV W 0 DC 5
RR W X 12k
.end
"""

COMMENT_TITLE = """* RLC circuit
VV W 0 DC 5
RR W X 12k
.end
"""


def test_a_bare_title_line_is_not_a_component():
    names = [c.designator for c in build_inventory(BARE_TITLE).components]
    assert names == ["VV", "RR"]


def test_a_commented_title_still_works():
    names = [c.designator for c in build_inventory(COMMENT_TITLE).components]
    assert names == ["VV", "RR"]


def test_the_title_word_does_not_become_a_node():
    assert "circuit" not in build_inventory(BARE_TITLE).nodes
```

- [ ] **Step 2: Run it to confirm it fails**

Run: `./venv/Scripts/python.exe -m pytest tests/test_injection_title_line.py -v`
Expected: FAIL — `names == ["RLC", "VV", "RR"]`.

- [ ] **Step 3: Skip line 1 in `parse_cards`**

In `app/engine/injection/netlist.py`, change the loop header at line 240 and add the skip. Replace:

```python
    for raw in netlist.split("\n"):
        s = raw.strip()
```

with:

```python
    for index, raw in enumerate(netlist.split("\n")):
        # SPICE line 1 is the TITLE, never an element. LTspice writes it as a
        # comment so this never showed there; Altium writes a bare title, which
        # tokenized into a phantom component named after the project.
        if index == 0:
            continue
        s = raw.strip()
```

- [ ] **Step 4: Run the new test plus every injection consumer**

Run: `./venv/Scripts/python.exe -m pytest tests/test_injection_title_line.py tests/test_injection.py tests/test_fault_plan.py tests/test_fault_simulation_api.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add app/engine/injection/netlist.py tests/test_injection_title_line.py
git commit -m "Treat SPICE line 1 as the title, not a component card

A deck whose first line starts with a letter produced a phantom component
named after the project ('RLC circuit' -> resistor RLC on node 'circuit').
Dialect-independent; it stayed hidden because LTspice comments its title."
```

---

### Task 3: Declare capabilities and the plugin protocols

No behaviour change — this task only introduces the types the rest of the plan implements against.

**Files:**
- Create: `app/services/simulators/base.py`
- Test: `tests/test_simulator_base.py` (create)

**Interfaces:**
- Consumes: `Deck` from `app.services.executors`, `MeasurementSignal`, `SimResult`.
- Produces:
  - `EngineCapabilities(signal_kinds, analyses, exclusive, headless, unsupported_reason)`
  - `Dialect` protocol: `name`, `detect`, `normalize`, `to_schematic`, `request_outputs`, `strip_analyses`
  - `Engine` protocol: `name`, `capabilities`, `discover`, `version`, `run_campaign`, `close`
  - `check_signals(engine, signals) -> None` raising `UnmeasurableSignal`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_simulator_base.py
"""Capabilities are DATA, so generic code can refuse a signal without knowing
which engine it is holding. This is what keeps simulator names out of the
services (spec 5.4)."""
from __future__ import annotations

import pytest

from app.models.fault_simulation import MeasurementSignal
from app.services.simulators.base import EngineCapabilities, check_signals
from app.services.simulators.ltspice import UnmeasurableSignal


class _Engine:
    name = "stub"
    capabilities = EngineCapabilities(
        signal_kinds=frozenset({"v", "vdiff"}),
        analyses=frozenset({"tran"}),
        exclusive=False,
        headless=True,
        unsupported_reason={"i": "the stub engine cannot probe device currents"},
    )


def test_a_supported_kind_passes():
    check_signals(_Engine(), [MeasurementSignal(kind="v", a="out")])


def test_an_unsupported_kind_is_refused_with_the_engines_own_reason():
    with pytest.raises(UnmeasurableSignal) as exc:
        check_signals(_Engine(), [MeasurementSignal(kind="i", a="R1", device="R1")])
    assert "cannot probe device currents" in str(exc.value)


def test_the_refusal_names_the_signal_so_a_user_can_find_it():
    with pytest.raises(UnmeasurableSignal) as exc:
        check_signals(_Engine(), [MeasurementSignal(kind="i", a="R1", device="R1")])
    assert "i(R1)" in str(exc.value)
```

- [ ] **Step 2: Run it to confirm it fails**

Run: `./venv/Scripts/python.exe -m pytest tests/test_simulator_base.py -v`
Expected: FAIL with `ModuleNotFoundError: app.services.simulators.base`.

- [ ] **Step 3: Write `base.py`**

```python
# app/services/simulators/base.py
"""What a simulator plugin is.

TWO AXES, NOT ONE
    A DIALECT is a netlist language -- how a deck is written, how outputs are
    requested, how a designator is spelled. An ENGINE is a program that executes
    a deck. They are 1:1 today and will not stay that way: ngspice reads broadly
    LTspice's dialect with a completely different engine, and unlike either
    current engine it runs headless on Linux. Fusing the two would make that a
    duplication instead of a plugin.

CAPABILITIES ARE DATA
    Everything that differs behaviourally is declared, so generic code acts on it
    without knowing which engine it holds. Altium refusing device currents is a
    set-membership test here, not an `if altium` somewhere in a service.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional, Protocol, runtime_checkable

from app.models.fault_simulation import MeasurementSignal
from app.services.simulators.ltspice import SimResult, UnmeasurableSignal


@dataclass(frozen=True)
class EngineCapabilities:
    """What an engine can actually do, declared rather than discovered.

    `unsupported_reason` carries the sentence a user reads when a signal kind is
    refused, so the refusal explains itself instead of naming a code path.
    """

    signal_kinds: frozenset[str]
    analyses: frozenset[str]
    #: A GUI-driven engine is a machine-wide singleton: two campaigns at once
    #: would fight over the foreground window.
    exclusive: bool = False
    #: True if it can run without a desktop session -- i.e. in the container.
    headless: bool = False
    unsupported_reason: dict[str, str] = field(default_factory=dict)


@runtime_checkable
class Dialect(Protocol):
    name: str

    def detect(self, netlist: str) -> int:
        """Confidence that this netlist is written in this dialect. 0 = not."""

    def normalize(self, netlist: str) -> str:
        """Make the deck safe for downstream parsers without changing meaning."""

    def to_schematic(self, card_name: str) -> str:
        """Netlist card name -> the designator a user would recognise."""

    def request_outputs(self, netlist: str, signals) -> str:
        """Return the deck with the measured signals requested."""

    def strip_analyses(self, netlist: str) -> tuple[str, list[str]]:
        """Remove directives that must not survive injection; report them."""


@runtime_checkable
class Engine(Protocol):
    name: str
    capabilities: EngineCapabilities

    def discover(self) -> Optional[str]: ...
    def version(self, exe: str) -> Optional[str]: ...
    def close(self) -> None: ...

    def run_campaign(self, decks, *, tsettle: float,
                     signals: list[MeasurementSignal], workdir: Path,
                     progress: Optional[Callable[[int, int], None]] = None,
                     ) -> dict[int, SimResult]: ...


def check_signals(engine, signals) -> None:
    """Refuse a signal the engine cannot measure, BEFORE anything runs.

    An engine that silently returns nothing for a signal it does not support
    produces a campaign whose faults all look undetected -- a wrong answer
    rather than a missing one, which is the failure `rules.py` already forbids.
    """
    kinds = engine.capabilities.signal_kinds
    for s in signals:
        if s.kind in kinds:
            continue
        reason = engine.capabilities.unsupported_reason.get(
            s.kind, f"{engine.name} cannot measure a '{s.kind}' signal")
        raise UnmeasurableSignal(f"{s.key()}: {reason}")
```

- [ ] **Step 4: Run the test**

Run: `./venv/Scripts/python.exe -m pytest tests/test_simulator_base.py -v`
Expected: PASS (3 tests).

- [ ] **Step 5: Commit**

```bash
git add app/services/simulators/base.py tests/test_simulator_base.py
git commit -m "Add simulator plugin protocols with capabilities as data

Dialect and Engine are separate protocols because they vary independently:
ngspice reads LTspice's dialect with a different engine and, unlike either
current engine, runs headless.

check_signals refuses an unmeasurable signal from declared capability, so no
service needs to know which engine it is holding."
```

---

### Task 4: Move the calibrating loop into `PerDeckEngine`

The golden-first ordering and budget calibration currently live in `LocalExecutor`. They are not LTspice-specific — any per-deck engine wants them — so they become a reusable base.

**Files:**
- Modify: `app/services/executors.py:93-148` (`LocalExecutor`)
- Create: `app/services/simulators/per_deck.py`
- Modify: `tests/test_fault_sim_binary_and_guards.py:288-307` (construction line only)

**Interfaces:**
- Consumes: `EngineCapabilities` (Task 3), `Deck`, `SimResult`, the budget constants from `executors.py`.
- Produces: `PerDeckEngine` with `run_campaign(decks, *, tsettle, signals, workdir, progress)` and abstract `run_deck(netlist, *, tsettle, signals, workdir, timeout, raw_budget, is_golden) -> SimResult`.

- [ ] **Step 1: Move the existing assertions onto the new home**

Edit `tests/test_fault_sim_binary_and_guards.py`. The **assertions must not change**. Replace only the stub class and the construction, lines 292-303:

```python
    calls: list[tuple[bool, int]] = []

    class StubEngine(PerDeckEngine):
        name = "stub"
        capabilities = EngineCapabilities(
            signal_kinds=frozenset({"v", "vdiff", "i"}),
            analyses=frozenset({"tran"}),
        )

        def run_deck(self, netlist, *, tsettle, signals, workdir, timeout,
                     raw_budget, is_golden):
            calls.append((is_golden, raw_budget))
            size = golden_mb * MB if is_golden else 0
            return SimResult("ok", seconds=1.0, raw_bytes=size)

    decks = [Deck(0, "golden", _NET), Deck(1, "f1", _NET), Deck(2, "f2", _NET)]
    StubEngine().run_campaign(
        decks, tsettle=0.0, signals=_SIGNALS, workdir=tmp_path)
```

Add to that file's imports:

```python
from app.services.simulators.base import EngineCapabilities
from app.services.simulators.per_deck import PerDeckEngine
```

Leave lines 305-307 (the three `assert` statements) exactly as they are.

- [ ] **Step 2: Run it to confirm it fails**

Run: `./venv/Scripts/python.exe -m pytest tests/test_fault_sim_binary_and_guards.py -v`
Expected: FAIL with `ModuleNotFoundError: app.services.simulators.per_deck`.

- [ ] **Step 3: Write `per_deck.py`, moving the loop verbatim**

```python
# app/services/simulators/per_deck.py
"""Campaign behaviour for engines whose natural unit is one deck.

WHY THIS IS NOT INSIDE LTSPICE
    The golden-first ordering and the budget calibration are not properties of
    LTspice; they are properties of running a campaign one deck at a time. The
    likeliest third engine (ngspice) is per-deck too and inherits this unchanged.
    An engine that runs a whole campaign in one session -- Altium, which pays its
    startup once -- implements run_campaign directly instead.

THE BUDGETS ARE CALIBRATED, NOT FIXED
    A fault is bounded relative to the fault-free run of the SAME circuit: its
    runtime bounds their time, its output size bounds their raw file. "Slow" and
    "large" mean nothing absolute for an arbitrary netlist.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional

from app.models.fault_simulation import MeasurementSignal
from app.services.simulators.ltspice import (
    MAX_RAW_BYTES,
    MissingAnalysis,
    SimResult,
)

#: Ceiling for the fault-free run. Generous, because it has nothing to be
#: measured against yet -- there is no "normal" for this circuit until it
#: finishes, so the only safe bound is an absolute one.
GOLDEN_TIMEOUT = 600.0
FAULT_TIMEOUT_FLOOR = 30.0
FAULT_TIMEOUT_FACTOR = 6.0
RUNAWAY_GOLDEN_MULTIPLE = 4
RUNAWAY_FLOOR_BYTES = 64 * 1024 * 1024


class PerDeckEngine:
    """Runs every deck in this process, one at a time.

    Serial by design: a simulator parallelises internally, and running several
    instances against one machine makes each slower without finishing sooner.
    """

    def run_deck(self, netlist: str, *, tsettle: float, signals, workdir: Path,
                 timeout: float, raw_budget: int, is_golden: bool) -> SimResult:
        raise NotImplementedError

    def close(self) -> None:
        """Nothing to release: each deck is its own process."""

    def run_campaign(self, decks, *, tsettle: float,
                     signals: list[MeasurementSignal], workdir: Path,
                     progress: Optional[Callable[[int, int], None]] = None,
                     ) -> dict[int, SimResult]:
        results: dict[int, SimResult] = {}
        total = len(decks)
        # The golden deck sets the budgets for the rest, so it must go first.
        ordered = sorted(decks, key=lambda d: d.fault_id)
        fault_timeout = FAULT_TIMEOUT_FLOOR
        # Until the golden run proves the healthy output size, faults get the
        # absolute cap; the golden run itself always gets the absolute cap.
        fault_raw_budget = MAX_RAW_BYTES

        for n, deck in enumerate(ordered, start=1):
            is_golden = deck.fault_id == 0
            timeout = GOLDEN_TIMEOUT if is_golden else fault_timeout
            raw_budget = MAX_RAW_BYTES if is_golden else fault_raw_budget
            try:
                res = self.run_deck(
                    deck.netlist, tsettle=tsettle, signals=signals,
                    workdir=workdir / f"deck_{deck.fault_id:04d}",
                    timeout=timeout, raw_budget=raw_budget, is_golden=is_golden)
            except MissingAnalysis as exc:
                # A deck problem, not an environment one, so it becomes a FAILED
                # result rather than aborting the campaign. SimulatorUnavailable
                # still propagates: "no simulator here" is not something a single
                # deck can be judged on.
                res = SimResult("failed", error=str(exc))
            results[deck.fault_id] = res
            if is_golden and res.status == "ok":
                fault_timeout = max(FAULT_TIMEOUT_FLOOR,
                                    res.seconds * FAULT_TIMEOUT_FACTOR)
                fault_raw_budget = min(
                    MAX_RAW_BYTES,
                    max(RUNAWAY_FLOOR_BYTES,
                        RUNAWAY_GOLDEN_MULTIPLE * res.raw_bytes))
            if progress:
                progress(n, total)
        return results
```

- [ ] **Step 4: Re-export the constants from `executors.py` so nothing else breaks**

`executors.py` currently defines `GOLDEN_TIMEOUT`, `FAULT_TIMEOUT_FLOOR`, `FAULT_TIMEOUT_FACTOR`, `RUNAWAY_GOLDEN_MULTIPLE`, `RUNAWAY_FLOOR_BYTES` and other modules import them. Delete those five definitions (lines 53-68) and import them instead, keeping `AGENT_STALL_TIMEOUT` where it is:

```python
from app.services.simulators.per_deck import (
    FAULT_TIMEOUT_FACTOR,
    FAULT_TIMEOUT_FLOOR,
    GOLDEN_TIMEOUT,
    RUNAWAY_FLOOR_BYTES,
    RUNAWAY_GOLDEN_MULTIPLE,
)
```

Then replace the body of `LocalExecutor.execute` (lines 107-148) with delegation, leaving `__init__` and `provenance` alone for now:

```python
    def execute(self, decks: list[Deck], *, tsettle: float,
                signals: list[MeasurementSignal], workdir: Path,
                progress: Optional[Callable[[int, int], None]] = None,
                ) -> dict[int, SimResult]:
        return self.simulator.run_campaign(
            decks, tsettle=tsettle, signals=signals, workdir=workdir,
            progress=progress)
```

- [ ] **Step 5: Run the whole suite**

Run: `./venv/Scripts/python.exe -m pytest tests/ -v`
Expected: PASS except tests needing a real LTspice (skipped). `LTspiceSimulator` has no `run_campaign` yet, so `test_fault_simulation.py` may fail — that is Task 5's job; note it and continue.

- [ ] **Step 6: Commit**

```bash
git add app/services/simulators/per_deck.py app/services/executors.py \
        tests/test_fault_sim_binary_and_guards.py
git commit -m "Move the campaign loop into a reusable PerDeckEngine

Golden-first ordering and the calibrated time/size budgets were in
LocalExecutor, which made them look LTspice-specific. They are properties of
running a campaign one deck at a time, so ngspice will inherit them too.

The budget test's assertions are unchanged; only what it constructs moved."
```

---

### Task 5: `LTspiceEngine` on the new base

**Files:**
- Modify: `app/services/simulators/ltspice.py:433-535` (`LTspiceSimulator`)
- Test: `tests/test_ltspice_engine.py` (create)

**Interfaces:**
- Consumes: `PerDeckEngine` (Task 4), `EngineCapabilities` (Task 3).
- Produces: `LTspiceEngine` with `name = "ltspice"`, declared capabilities, `discover()`, `version(exe)`, `run_deck(...)`. `LTspiceSimulator` stays as an alias so existing imports keep working.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_ltspice_engine.py
"""LTspice as a plugin. Behaviour is unchanged; only its shape is."""
from __future__ import annotations

from app.services.simulators.ltspice import LTspiceEngine, LTspiceSimulator
from app.services.simulators.per_deck import PerDeckEngine


def test_it_is_a_per_deck_engine():
    assert issubclass(LTspiceEngine, PerDeckEngine)


def test_it_declares_its_name_and_the_signals_it_supports():
    caps = LTspiceEngine.capabilities
    assert LTspiceEngine.name == "ltspice"
    assert caps.signal_kinds == frozenset({"v", "vdiff", "i"})
    assert caps.analyses == frozenset({"tran"})


def test_it_is_not_exclusive_and_is_not_headless():
    caps = LTspiceEngine.capabilities
    assert caps.exclusive is False      # several may run at once
    assert caps.headless is False       # a native binary, not in the container


def test_the_old_name_still_resolves():
    assert LTspiceSimulator is LTspiceEngine
```

- [ ] **Step 2: Run it to confirm it fails**

Run: `./venv/Scripts/python.exe -m pytest tests/test_ltspice_engine.py -v`
Expected: FAIL with `ImportError: cannot import name 'LTspiceEngine'`.

- [ ] **Step 3: Reshape the class**

In `app/services/simulators/ltspice.py`, change the class statement at line 433 and add the plugin members. Rename the existing `run` method to `run_deck` (its body and signature are otherwise unchanged — it already takes exactly `netlist, *, tsettle, signals, workdir, timeout, capture_waves, raw_budget, is_golden`):

```python
class LTspiceEngine(PerDeckEngine):
    """Runs decks through a local LTspice, one subprocess each."""

    name = "ltspice"
    PARAMS = ["dc", "pp", "rms"]
    capabilities = EngineCapabilities(
        signal_kinds=frozenset({"v", "vdiff", "i"}),
        analyses=frozenset({"tran"}),
        exclusive=False,
        headless=False,
    )

    def __init__(self, exe: Optional[str] = None):
        self.exe = exe or find_ltspice()

    @property
    def available(self) -> bool:
        return bool(self.exe)

    def discover(self) -> Optional[str]:
        return find_ltspice()

    def version(self, exe: str) -> Optional[str]:
        from runner.discovery import version as _v
        return _v(exe)

    def run_deck(self, netlist: str, *, tsettle: float, signals, workdir: Path,
                 timeout: float = 600.0, capture_waves: bool = True,
                 raw_budget: int = MAX_RAW_BYTES,
                 is_golden: bool = False) -> SimResult:
        # ... body unchanged from the former `run` ...


#: The name three call sites and several tests already import.
LTspiceSimulator = LTspiceEngine
```

Add near the top of the file:

```python
from app.services.simulators.base import EngineCapabilities
from app.services.simulators.per_deck import PerDeckEngine
```

**Watch for an import cycle:** `per_deck.py` imports `SimResult`, `MAX_RAW_BYTES` and `MissingAnalysis` from `ltspice.py`. If Python complains, move those three definitions into `base.py` and have both import from there — do not paper over it with a deferred import.

- [ ] **Step 4: Run the suite**

Run: `./venv/Scripts/python.exe -m pytest tests/ -v`
Expected: PASS, including `test_fault_sim_binary_and_guards.py` in full.

- [ ] **Step 5: Commit**

```bash
git add app/services/simulators/ltspice.py tests/test_ltspice_engine.py
git commit -m "Make LTspice the first engine plugin

Same behaviour, declared shape: run() becomes run_deck() under PerDeckEngine,
and what it can measure is now data rather than a check buried in save_vectors.
LTspiceSimulator remains an alias so existing imports keep working."
```

---

### Task 6: The LTspice dialect

**Files:**
- Create: `app/services/simulators/dialects/__init__.py`
- Create: `app/services/simulators/dialects/ltspice_dialect.py`
- Test: `tests/test_dialect_ltspice.py` (create)

**Interfaces:**
- Consumes: `Dialect` (Task 3), `save_vectors`/`prepare_deck`/`tran_directive` from `ltspice.py`, `strip_simulation_directives` and `normalize_designator` from `app.engine.injection`.
- Produces: `LTspiceDialect` with `name = "ltspice"`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_dialect_ltspice.py
"""The LTspice dialect wraps behaviour that already existed, so that Altium's
can differ without either one branching on a name."""
from __future__ import annotations

from app.services.simulators.dialects.ltspice_dialect import LTspiceDialect

LT = """* C:\\work\\board.asc
V1 vcc 0 DC 5
R1 vcc out 1k
.tran 0 1m 0 1u
.backanno
.end
"""

ALTIUM = """RLC circuit
*SPICE Netlist generated by Advanced Sim server
.options MixedSimGenerated
RR W X 12k TC1=0 TC2=0
.PROBE {V(X)} =PLOT(1) =AXIS(1) =UNITS(V)
.TRAN 400.0u 50.00m 0 400.0u
.END
"""


def test_it_recognises_its_own_dialect():
    assert LTspiceDialect().detect(LT) > 0


def test_it_does_not_claim_an_altium_deck():
    assert LTspiceDialect().detect(ALTIUM) == 0


def test_a_section_sign_designator_maps_to_the_schematic_name():
    assert LTspiceDialect().to_schematic("X\u00a7U1") == "XU1"


def test_normalize_leaves_an_ltspice_deck_alone():
    assert LTspiceDialect().normalize(LT) == LT


def test_request_outputs_adds_a_save_line():
    from app.models.fault_simulation import MeasurementSignal
    out = LTspiceDialect().request_outputs(
        LT, [MeasurementSignal(kind="v", a="out")])
    assert ".save V(out)" in out
```

- [ ] **Step 2: Run it to confirm it fails**

Run: `./venv/Scripts/python.exe -m pytest tests/test_dialect_ltspice.py -v`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement it**

```python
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
    (re.compile(r"\u00a7"), 2),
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

    def request_outputs(self, netlist: str, signals) -> str:
        return prepare_deck(netlist, signals)

    def strip_analyses(self, netlist: str) -> tuple[str, list[str]]:
        return strip_simulation_directives(netlist)
```

Create `app/services/simulators/dialects/__init__.py` containing:

```python
# app/services/simulators/dialects/__init__.py
"""Netlist languages. One module per dialect; see base.Dialect."""
```

- [ ] **Step 4: Run the test**

Run: `./venv/Scripts/python.exe -m pytest tests/test_dialect_ltspice.py -v`
Expected: PASS (5 tests).

- [ ] **Step 5: Commit**

```bash
git add app/services/simulators/dialects/ tests/test_dialect_ltspice.py
git commit -m "Name LTspice's netlist handling as a dialect

No new behaviour -- the same detection, designator and directive handling,
gathered behind the Dialect protocol so a second dialect can differ without
either of them branching on a simulator name."
```

---

### Task 7: The registry and dialect detection

**Files:**
- Create: `app/services/simulators/registry.py`
- Test: `tests/test_simulator_registry.py` (create)

**Interfaces:**
- Consumes: `LTspiceEngine` (Task 5), `LTspiceDialect` (Task 6).
- Produces: `SimulatorSpec`, `REGISTRY: dict[str, SimulatorSpec]`, `get(name)`, `all_specs()`, `detect_dialect(netlist, default=None) -> DetectionResult(name, confident, considered)`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_simulator_registry.py
"""Detection is a scored vote, not a chain of conditionals, so it still works
at five dialects. The file is evidence; the project setting is a memory."""
from __future__ import annotations

import pytest

from app.services.simulators.registry import REGISTRY, detect_dialect, get

LT = "* board.asc\nV1 vcc 0 DC 5\n.tran 0 1m 0 1u\n.backanno\n.end\n"
UNKNOWN = "V1 vcc 0 DC 5\nR1 vcc out 1k\n.end\n"


def test_ltspice_is_registered_under_a_stable_name():
    assert "ltspice" in REGISTRY
    assert get("ltspice").label == "LTspice"


def test_an_unknown_name_raises_rather_than_defaulting():
    with pytest.raises(KeyError):
        get("spectre")


def test_an_ltspice_deck_is_detected_confidently():
    got = detect_dialect(LT)
    assert got.name == "ltspice"
    assert got.confident is True


def test_an_unmarked_deck_falls_back_to_the_project_default():
    got = detect_dialect(UNKNOWN, default="ltspice")
    assert got.name == "ltspice"
    assert got.confident is False       # a fallback, and it says so


def test_an_unmarked_deck_with_no_default_names_nothing():
    got = detect_dialect(UNKNOWN)
    assert got.name is None
    assert got.confident is False
```

- [ ] **Step 2: Run it to confirm it fails**

Run: `./venv/Scripts/python.exe -m pytest tests/test_simulator_registry.py -v`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement it**

```python
# app/services/simulators/registry.py
"""The one place that knows which simulators exist.

Registration is EXPLICIT -- no entry points, no import-time scanning. For a
safety tool the installed set should be readable in one file rather than
assembled by magic.

This module and the plugin modules are the only places allowed to name a
simulator; see tests/test_no_simulator_name_branching.py.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional

from app.services.simulators.dialects.ltspice_dialect import LTspiceDialect
from app.services.simulators.ltspice import LTspiceEngine


@dataclass(frozen=True)
class SimulatorSpec:
    #: Stable identifier, persisted on every run. Never rename once shipped.
    name: str
    #: Display only; safe to change.
    label: str
    dialect: object
    engine: Callable[[], object]
    file_extensions: tuple[str, ...]


@dataclass(frozen=True)
class DetectionResult:
    """`confident` separates "the file says so" from "nothing said, so I used
    the default" -- the caller needs to tell a user which happened."""

    name: Optional[str]
    confident: bool
    considered: dict[str, int]


LTSPICE = SimulatorSpec(
    name="ltspice",
    label="LTspice",
    dialect=LTspiceDialect(),
    engine=LTspiceEngine,
    file_extensions=(".net", ".cir", ".sp", ".txt"),
)

REGISTRY: dict[str, SimulatorSpec] = {s.name: s for s in (LTSPICE,)}


def get(name: str) -> SimulatorSpec:
    return REGISTRY[name]


def all_specs() -> list[SimulatorSpec]:
    return list(REGISTRY.values())


def accepted_extensions() -> tuple[str, ...]:
    seen: list[str] = []
    for spec in REGISTRY.values():
        for ext in spec.file_extensions:
            if ext not in seen:
                seen.append(ext)
    return tuple(seen)


def detect_dialect(netlist: str, default: Optional[str] = None) -> DetectionResult:
    """Which dialect wrote this netlist.

    Every dialect scores it and the highest wins. A tie or an all-zero result is
    not a guess: it falls back to `default` and reports that it did.
    """
    scores = {s.name: s.dialect.detect(netlist) for s in REGISTRY.values()}
    best = max(scores.values(), default=0)
    winners = [n for n, v in scores.items() if v == best and v > 0]
    if len(winners) == 1:
        return DetectionResult(winners[0], True, scores)
    return DetectionResult(default, False, scores)
```

- [ ] **Step 4: Run the test**

Run: `./venv/Scripts/python.exe -m pytest tests/test_simulator_registry.py -v`
Expected: PASS (5 tests).

- [ ] **Step 5: Commit**

```bash
git add app/services/simulators/registry.py tests/test_simulator_registry.py
git commit -m "Add the simulator registry with scored dialect detection

Explicit registration, so the installed set is readable in one file. Detection
is a scored vote rather than a conditional chain, which is what keeps it
working at five dialects, and it distinguishes 'the file says so' from 'nothing
said, so I used the project default'."
```

---

### Task 8: Enforce the no-name-branching invariant

This is the whole extensibility guarantee. Without it, `if simulator == "altium"` accumulates quietly and simulator #3 becomes a rewrite.

**Files:**
- Test: `tests/test_no_simulator_name_branching.py` (create)
- Modify: `app/api/v1/fault_simulation.py:129` (the hardcoded `"simulator": "LTspice"`)

**Interfaces:**
- Consumes: `REGISTRY` (Task 7).
- Produces: nothing importable; a guard.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_no_simulator_name_branching.py
"""No code outside the registry and the plugin modules may branch on a
simulator's name (spec 5.4).

Without this test such comparisons accumulate in services, routes and
components, and adding the third simulator stops being a plugin change.
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

#: The only places allowed to name a simulator.
ALLOWED = {
    Path("app/services/simulators/registry.py"),
    Path("app/services/simulators/ltspice.py"),
    Path("app/services/simulators/dialects/ltspice_dialect.py"),
}

#: A comparison against a literal simulator name, in any of the shapes it
#: tends to take. Matching the NAMES rather than a keyword catches the ones
#: spelled as dict lookups and membership tests too.
_NAMES = r'"(?:ltspice|altium|ngspice)"|\'(?:ltspice|altium|ngspice)\''
_BRANCH = re.compile(
    rf"(?:==|!=|\bin\b|\bis\b)\s*(?:\[|\{{|\()?\s*(?:{_NAMES})", re.I)


def _python_files():
    for path in (ROOT / "app").rglob("*.py"):
        rel = path.relative_to(ROOT)
        if "__pycache__" in rel.parts or rel in ALLOWED:
            continue
        yield rel, path.read_text(encoding="utf-8", errors="replace")


def test_no_module_branches_on_a_simulator_name():
    offenders: list[str] = []
    for rel, text in _python_files():
        for n, line in enumerate(text.split("\n"), start=1):
            if line.lstrip().startswith("#"):
                continue
            if _BRANCH.search(line):
                offenders.append(f"{rel}:{n}: {line.strip()}")
    assert not offenders, (
        "Simulator names must not be compared outside the registry and plugin "
        "modules -- add a capability or a Dialect method instead:\n  "
        + "\n  ".join(offenders)
    )
```

- [ ] **Step 2: Run it and read what it catches**

Run: `./venv/Scripts/python.exe -m pytest tests/test_no_simulator_name_branching.py -v`
Expected: FAIL, listing at least `app/api/v1/fault_simulation.py:129`.

- [ ] **Step 3: Fix the offender**

At `app/api/v1/fault_simulation.py:129`, the capability response hardcodes the simulator. Replace the literal with the registry's label. The surrounding dict currently reads `"simulator": "LTspice" if (exe or runner) else None` — change it to resolve through the registry:

```python
from app.services.simulators.registry import get as _spec

        "simulator": _spec("ltspice").label if (exe or runner) else None,
```

This is a temporary shape: Task 14 of plan 2 replaces the whole capability payload with a per-simulator list. Keeping the literal out of a route now is what stops it spreading.

If the test lists any other file, fix each the same way — a capability or a `Dialect` method, never a name comparison.

- [ ] **Step 4: Run it plus the API tests**

Run: `./venv/Scripts/python.exe -m pytest tests/test_no_simulator_name_branching.py tests/test_fault_simulation_api.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add tests/test_no_simulator_name_branching.py app/api/v1/fault_simulation.py
git commit -m "Forbid simulator-name branching outside the registry

This is the extensibility guarantee made testable. Name comparisons otherwise
accumulate in services and routes until adding a simulator is a rewrite rather
than a plugin.

Fixes the one existing offender: a hardcoded 'LTspice' in the capability route."
```

---

### Task 9: Wire the registry into `LocalExecutor` and confirm nothing moved

**Files:**
- Modify: `app/services/executors.py:100-105` (`LocalExecutor.__init__`)
- Test: `tests/test_local_executor_delegates.py` (create)

**Interfaces:**
- Consumes: `REGISTRY`, `get` (Task 7).
- Produces: `LocalExecutor(simulator=None, *, simulator_name="ltspice")` resolving through the registry; `provenance` gains `"simulator"`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_local_executor_delegates.py
"""LocalExecutor decides WHERE, never WHICH. It resolves the engine from the
registry and records which one produced the numbers, because a coverage figure
that cannot be traced to a simulator build is not evidence a reviewer can check.
"""
from __future__ import annotations

from pathlib import Path

from app.services.executors import Deck, LocalExecutor
from app.services.simulators.ltspice import SimResult


class _Engine:
    name = "stub"

    def __init__(self):
        self.seen = None

    def run_campaign(self, decks, *, tsettle, signals, workdir, progress=None):
        self.seen = [d.fault_id for d in decks]
        return {d.fault_id: SimResult("ok") for d in decks}

    def close(self):
        pass


def test_it_hands_the_whole_campaign_to_the_engine(tmp_path):
    engine = _Engine()
    decks = [Deck(0, "golden", "x"), Deck(1, "f1", "x")]
    out = LocalExecutor(simulator=engine).execute(
        decks, tsettle=0.0, signals=[], workdir=Path(tmp_path))
    assert engine.seen == [0, 1]
    assert set(out) == {0, 1}


def test_it_records_which_simulator_ran(tmp_path):
    ex = LocalExecutor(simulator=_Engine())
    ex.execute([Deck(0, "golden", "x")], tsettle=0.0, signals=[],
               workdir=Path(tmp_path))
    assert ex.provenance["ranOn"] == "server"
    assert ex.provenance["simulator"] == "stub"


def test_it_defaults_to_the_registry_when_given_no_engine():
    assert LocalExecutor().simulator.name == "ltspice"
```

- [ ] **Step 2: Run it to confirm it fails**

Run: `./venv/Scripts/python.exe -m pytest tests/test_local_executor_delegates.py -v`
Expected: FAIL — `provenance` has no `"simulator"` key.

- [ ] **Step 3: Implement**

Replace `LocalExecutor.__init__` and the docstring at `app/services/executors.py:93-105`:

```python
class LocalExecutor:
    """Runs a campaign in this process.

    WHERE, NOT WHICH
        Which engine runs is the registry's decision; this class only knows that
        it runs here rather than on a paired machine.
    """

    def __init__(self, simulator=None, *, simulator_name: str = "ltspice"):
        if simulator is None:
            from app.services.simulators.registry import get
            simulator = get(simulator_name).engine()
        self.simulator = simulator
        #: Where these numbers came from. Read by the caller after execute() and
        #: stored on the run, because a coverage figure that cannot be traced to
        #: a simulator build is not evidence a reviewer can check.
        self.provenance: dict[str, Any] = {
            "ranOn": "server", "simulator": getattr(simulator, "name", None)}
```

and make `execute` release the engine when it is done, so artifact cleanup can follow (spec §12):

```python
    def execute(self, decks: list[Deck], *, tsettle: float,
                signals: list[MeasurementSignal], workdir: Path,
                progress: Optional[Callable[[int, int], None]] = None,
                ) -> dict[int, SimResult]:
        try:
            return self.simulator.run_campaign(
                decks, tsettle=tsettle, signals=signals, workdir=workdir,
                progress=progress)
        finally:
            # A GUI engine holds its files open; the campaign's scratch
            # directory cannot be removed until it lets go.
            self.simulator.close()
```

- [ ] **Step 4: Run the full suite**

Run: `./venv/Scripts/python.exe -m pytest tests/ -v`
Expected: PASS (LTspice-dependent tests skip without the binary).

- [ ] **Step 5: Commit**

```bash
git add app/services/executors.py tests/test_local_executor_delegates.py
git commit -m "Resolve the engine through the registry and record it on the run

LocalExecutor decides where a campaign runs, never which engine runs it, and
now stamps the engine's name into provenance. It also closes the engine when
the campaign ends, which is what lets a GUI engine's files be cleaned up."
```

---

### Task 10: Confirm LTspice behaviour is unchanged end to end

A pure verification task. It adds no production code; it is the gate that says the refactor was behaviour-preserving before plan 2 builds on it.

**Files:**
- Test: `tests/test_ltspice_unchanged.py` (create)

**Interfaces:**
- Consumes: everything above.
- Produces: nothing.

- [ ] **Step 1: Write the test**

```python
# tests/test_ltspice_unchanged.py
"""The plugin refactor must not have moved a number.

Runs a real campaign through the new path and asserts the same physics the
pre-refactor suite asserted: opening the series resistor kills the branch.
Skipped without LTspice, like the rest of the end-to-end tests.
"""
from __future__ import annotations

import pytest

from app.engine.injection import InjectionSpec, apply_fault
from app.services.executors import Deck, LocalExecutor
from app.services.simulators import find_ltspice

NET = """* plugin refactor guard
VCC vcc 0 DC 5
Rs vcc nled 100
D1 nled 0 DLED
Rload nled 0 10k
.model DLED D(IS=1e-20 N=2 RS=5)
.tran 0 1m 0 1u
.end
"""

pytestmark = pytest.mark.skipif(
    find_ltspice() is None, reason="LTspice is not installed on this machine")


def test_opening_the_series_resistor_collapses_the_node(tmp_path):
    from app.models.fault_simulation import MeasurementSignal

    faulted = apply_fault(NET, InjectionSpec(designator="Rs", mode="open_circuit"))
    decks = [Deck(0, "golden", NET), Deck(1, "Rs open", faulted)]
    signals = [MeasurementSignal(kind="v", a="nled")]

    out = LocalExecutor().execute(
        decks, tsettle=5e-4, signals=signals, workdir=tmp_path)

    assert out[0].status == "ok"
    assert out[1].status == "ok"
    golden_dc = out[0].measures["v(nled).dc"]
    open_dc = out[1].measures["v(nled).dc"]
    assert golden_dc > 0.5                      # the LED branch conducts
    assert open_dc < golden_dc / 10             # opening Rs kills it


def test_the_run_records_which_engine_produced_it(tmp_path):
    ex = LocalExecutor()
    ex.execute([Deck(0, "golden", NET)], tsettle=5e-4, signals=[],
               workdir=tmp_path)
    assert ex.provenance["simulator"] == "ltspice"
```

- [ ] **Step 2: Run it**

Run: `./venv/Scripts/python.exe -m pytest tests/test_ltspice_unchanged.py -v`
Expected: PASS, or SKIP on a machine without LTspice. If it fails on a machine that has LTspice, the refactor changed behaviour — stop and fix before continuing.

- [ ] **Step 3: Run the entire suite one final time**

Run: `./venv/Scripts/python.exe -m pytest tests/ -v`
Expected: PASS. Note the skip count and confirm it matches what it was before Task 1.

- [ ] **Step 4: Commit**

```bash
git add tests/test_ltspice_unchanged.py
git commit -m "Guard that the plugin refactor moved no numbers

Runs a real LTspice campaign through the new path and asserts the same physics
the pre-refactor suite asserted. This is the gate plan 2 builds on."
```

---

## Plan self-review

**Spec coverage.** §5.1 Dialect/Engine split → Tasks 3, 6. §5.2 registry → Task 7. §5.3 capabilities as data → Tasks 3, 5. §5.4 invariant → Task 8. §6 campaign-level execution → Tasks 4, 5, 9. §7.1 defects → Tasks 1, 2. §10 detection → Task 7. §11 signals → Task 3.

**Deferred to plan 2** (Altium): §7 dialect adapter, §8 component parser, §9 runner capabilities and dispatch, §12 artifact cleanup beyond `close()`, §14 conformance suite. **Deferred to plan 3** (frontend): §13 chart, §10's picker, `GET /simulators`.

**Known incompleteness, deliberate.** `EngineCapabilities.analyses` is declared but nothing reads it until plan 2, and `Dialect.request_outputs` is not yet called by `LTspiceEngine.run_deck` (which still calls `prepare_deck` directly). Both are wired in plan 2 when a second dialect exists to make the indirection meaningful; wiring them now would be indirection with one implementation.

**Type consistency.** `run_deck(netlist, *, tsettle, signals, workdir, timeout, raw_budget, is_golden) -> SimResult` is used identically in Tasks 4, 5 and the edited guard test. `run_campaign(decks, *, tsettle, signals, workdir, progress) -> dict[int, SimResult]` is used identically in Tasks 4, 9 and 10. `detect_dialect(netlist, default=None) -> DetectionResult(name, confident, considered)` appears only in Task 7.
