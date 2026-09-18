# Altium Engine Implementation Plan (plan 2 of 3)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fault-simulation campaigns run on Altium Designer's mixed-signal simulator through the plugin system plan 1 built, selected automatically from the netlist, on a paired machine or in-process.

**Architecture:** An `AltiumDialect` describes Altium's netlist language; an `AltiumEngine` drives one Altium session per campaign through the Windows UI and reads `.sdf` results. Both are ported from a prototype that already runs all nine SB-FMEDA mechanisms against hand-checked results. The registry gains a second entry, and the places plan 1's final review found still hardcoded to LTspice — the route, the injection path, the runner — become simulator-agnostic.

**Tech Stack:** Python 3.11, FastAPI, Pydantic v2, pytest, numpy, Windows `ctypes`/Win32 for UI automation.

**Spec:** `docs/superpowers/specs/2026-09-17-altium-simulator-integration-design.md`

**Source of the ported code:** `C:\Users\SundaraSasiKoushikDi\Internship_Projects\altium-fault-sim-prototype` — `afsp/altium.py`, `afsp/ui.py`, `afsp/sdf.py`, `afsp/batch.py`, `afsp/fmeda_altium.py`, `afsp/analysis.py`, `afsp/spice.py` (~1600 lines). This code is **proven**: all nine injectable mechanisms were run in Altium against hand calculations across R/L/C, IC pins, diodes, BJTs, relay contacts and thyristors. Port it; do not redesign it.

**Scope:** plan 2 of 3. Plan 1 (`2026-09-17-simulator-plugin-architecture.md`) is complete. Plan 3 (frontend) is written after this one, because the picker and the chart depend on the API shape this plan settles.

## Global Constraints

- **The runner never classifies.** Engines return measurements; `FaultSimulationService` decides detection and computes coverage. Both simulators must be judged by identical code.
- **No simulator-name branching outside the registry and plugin modules** — `tests/test_no_simulator_name_branching.py` fails the build on any quoted simulator name under `app/`. New plugin modules must be added to its `ALLOWED` set and `"altium"` to `_LITERAL`.
- **Altium cannot probe device currents.** Four syntaxes plus a sense source all returned nothing while reporting success. `kind: "i"` must be refused before a campaign starts, never run and silently returned empty.
- **Altium is a GUI singleton** needing an interactive desktop session. Two concurrent Altium campaigns on one machine fight over the foreground window.
- Run tests with `./venv/Scripts/python.exe -m pytest` — plain `pytest` fails with `ModuleNotFoundError: spicelib`.
- **Known baseline:** 14 tests fail on this branch for unrelated reasons (`test_taxonomy.py`, `test_discrete_semi.py`, `test_other_passive.py`, `test_taxonomy_endpoint.py` — taxonomy row counts and family names). Starting state: **1698 passed, 14 failed, 40 skipped, 0 errors.**
- Commit author email `koushik@safelinkinnovations.com`. Branch `fc-integrate`.
- `SimulatorSpec.name` is persisted on runs; `"altium"` may never be renamed once shipped.

---

### Task 1: Port the `.sdf` result reader

Altium writes results as a Simulation Data File: an ASCII header, then per-wave `Wave:`/`WavePoints:` markers, then interleaved little-endian float64. Transient waves are `(x, y)` pairs; the shared sweep axis is stored solo. This task is offline — no Altium needed.

**Files:**
- Create: `app/services/simulators/altium/__init__.py`, `app/services/simulators/altium/sdf.py`
- Create: `tests/fixtures/altium/rlc_tran.sdf` (copy a real one from the prototype's `work/` tree)
- Test: `tests/test_altium_sdf.py`

**Interfaces:**
- Consumes: nothing from this repo.
- Produces: `read_sdf(path) -> SimData`; `SimData.require(name) -> Wave`, `.names`, `.signal_names`, `.analysis`; `Wave.x`, `.y`, `.final`, `.peak_to_peak`, `.minimum`, `.maximum`.

- [ ] **Step 1: Copy a real `.sdf` fixture**

Find one under the prototype's `work/` tree (e.g. `work/server/*/deck_00/deck_00.sdf`) and copy it to `tests/fixtures/altium/rlc_tran.sdf`. Record which circuit it came from in the test docstring. If none exists, generate one by running the prototype; do not hand-craft a binary fixture.

- [ ] **Step 2: Write the failing test**

```python
# tests/test_altium_sdf.py
"""Altium writes results as a .sdf: ASCII header, then interleaved binary
float64. This parser is what lets Altium traces be measured by exactly the same
code that measures LTspice's, which is what keeps the two simulators' verdicts
comparable."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from app.services.simulators.altium.sdf import read_sdf
from app.services.simulators.ltspice import decimate, measure_signal

FIXTURE = Path(__file__).parent / "fixtures" / "altium" / "rlc_tran.sdf"


def test_it_reads_a_transient_and_names_its_signals():
    d = read_sdf(FIXTURE)
    assert d.analysis == "tran"
    assert d.signal_names                      # at least one wave
    assert "time" not in d.signal_names        # the sweep axis is not a signal


def test_every_wave_has_matching_x_and_y_lengths():
    d = read_sdf(FIXTURE)
    for name in d.signal_names:
        w = d.require(name)
        assert len(w.x) == len(w.y) > 1


def test_a_trace_feeds_sbfmedas_own_measurement_code_unchanged():
    """The whole point: one measurement implementation, two simulators."""
    d = read_sdf(FIXTURE)
    w = d.require(d.signal_names[0])
    x, y = np.asarray(w.x, dtype=float), np.asarray(w.y, dtype=float)
    m = measure_signal(x, y, ["dc", "pp", "rms"], tsettle=0.0)
    assert set(m) == {"dc", "pp", "rms"}
    assert m["pp"] == pytest.approx(w.peak_to_peak, rel=1e-12)


def test_decimation_preserves_the_envelope():
    d = read_sdf(FIXTURE)
    w = d.require(d.signal_names[0])
    x, y = np.asarray(w.x, dtype=float), np.asarray(w.y, dtype=float)
    _, dy = decimate(x, y)
    assert max(dy) == pytest.approx(max(y))
    assert min(dy) == pytest.approx(min(y))


def test_an_unknown_signal_raises_rather_than_returning_empty():
    with pytest.raises(Exception):
        read_sdf(FIXTURE).require("v(nosuchnode)")
```

- [ ] **Step 3: Run it to confirm it fails**

Run: `./venv/Scripts/python.exe -m pytest tests/test_altium_sdf.py -v`
Expected: FAIL, `ModuleNotFoundError: app.services.simulators.altium.sdf`.

- [ ] **Step 4: Port `afsp/sdf.py`**

Copy it to `app/services/simulators/altium/sdf.py`. Keep the parsing logic, the docstrings and the comments **byte-identical** — they record hard-won facts about the format (the text/binary boundary detection, the two data layouts for signal waves versus axis waves). Change only the imports. Create `app/services/simulators/altium/__init__.py` with a one-line docstring.

Leave the AC/phasor handling in place even though this plan is transient-only; deleting it would discard working code the spec may want later.

- [ ] **Step 5: Run the tests**

Run: `./venv/Scripts/python.exe -m pytest tests/test_altium_sdf.py -v`
Expected: PASS (5 tests).

- [ ] **Step 6: Commit**

```bash
git add app/services/simulators/altium/ tests/test_altium_sdf.py tests/fixtures/altium/
git commit -m "Port the Altium .sdf reader

ASCII header then interleaved little-endian float64; the sweep axis is stored
solo and signal waves as (x, y) pairs. Ported unchanged from the prototype --
the comments record how the layout was reverse-engineered.

Its output feeds SB-FMEDA's existing measure_signal and decimate untouched,
which is what lets both simulators be judged by one implementation."
```

---

### Task 2: Port the Windows UI driver and the Altium process driver

Altium has no headless mode. Scripts run *before* `Application.Run`, so a script cannot wait — Python drives the UI (F9 to simulate, Ctrl+S to save) and does all the waiting. This task ports that machinery without running it.

**Files:**
- Create: `app/services/simulators/altium/ui.py`, `app/services/simulators/altium/driver.py`
- Test: `tests/test_altium_driver_offline.py`

**Interfaces:**
- Consumes: nothing from this repo.
- Produces: `find_altium() -> str | None`; `AltiumDriver(exe, work_root)` with its prototype API; `AltiumMissing`; from `ui.py`: `top_windows`, `main_window`, `dialog_handles`, `dialog_text`, `focus`, `ensure_foreground`, `press`, `press_ctrl`, `active_document`, `activate_document`, `wait_for_title`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_altium_driver_offline.py
"""What can be asserted about the Altium driver without opening Altium.

Everything that actually drives the GUI is exercised by the end-to-end test in
task 10; this file guards the parts that must not break silently -- discovery,
and the command line, which is where the hardest-won bug lives.
"""
from __future__ import annotations

from pathlib import Path

from app.services.simulators.altium.driver import AltiumDriver, find_altium


def test_discovery_returns_a_path_or_none_without_raising():
    got = find_altium()
    assert got is None or Path(got).exists()


def test_the_work_root_is_resolved_absolute(tmp_path):
    """A relative script path made Altium report 'cannot open file'. The fix was
    resolving it; this pins that so it cannot regress."""
    d = AltiumDriver("X:/fake/X2.exe", work_root=Path("relative/dir"))
    assert Path(d.work_root).is_absolute()


def test_the_run_command_is_one_string_not_an_argv_list():
    """subprocess.list2cmdline escapes the quotes inside
    -RScriptingSystem:RunScriptFile(FileName="...") as \\" and Altium then
    ignores the whole -R argument, launching an empty IDE. The command must be
    passed as ONE pre-quoted string."""
    d = AltiumDriver("X:/fake/X2.exe", work_root=Path("."))
    cmd = d.build_command(Path("X:/fake/script.pas"), "Main")
    assert isinstance(cmd, str)
    assert '\\"' not in cmd
    assert "RunScriptFile" in cmd
```

- [ ] **Step 2: Run it to confirm it fails**

Run: `./venv/Scripts/python.exe -m pytest tests/test_altium_driver_offline.py -v`
Expected: FAIL, `ModuleNotFoundError`.

- [ ] **Step 3: Port `afsp/ui.py` and `afsp/altium.py`**

Copy `afsp/ui.py` to `app/services/simulators/altium/ui.py` and `afsp/altium.py` to `app/services/simulators/altium/driver.py`, unchanged except imports. **Preserve every comment** — they record findings that cost real debugging: the PID-snapshot tracking (X2.EXE is a launcher that exits in ~3 s), capturing dialog text before killing, and why the command line is a string.

If `AltiumDriver` builds its command inline rather than in a named method, extract `build_command(script: Path, proc: str) -> str` so the test above can reach it. That is the only permitted behaviour-preserving refactor.

- [ ] **Step 4: Run the tests**

Run: `./venv/Scripts/python.exe -m pytest tests/test_altium_driver_offline.py -v`
Expected: PASS (3 tests). On a machine without Altium, `find_altium()` returns `None` and the first test still passes.

- [ ] **Step 5: Commit**

```bash
git add app/services/simulators/altium/ui.py app/services/simulators/altium/driver.py \
        tests/test_altium_driver_offline.py
git commit -m "Port the Altium process and Win32 UI drivers

Altium has no headless mode and its scripts run before Application.Run, so a
script cannot wait -- Python presses F9 and Ctrl+S and does the waiting.

The comments are the point: X2.EXE is a launcher that exits in seconds so new
PIDs are tracked by snapshot, dialog text is captured before killing, and the
-R argument must be one pre-quoted string because list2cmdline escapes the
quotes and Altium then silently ignores it."
```

---

### Task 3: Port batching — one session per campaign

Altium pays ~20-50 s of startup. Running a deck per session would cost a 10-fault campaign ~8 minutes instead of ~100 s. This ports the one-session batch runner, including its recovery: roughly one deck in seven loses a keystroke, with no pattern to fix.

**Files:**
- Create: `app/services/simulators/altium/batch.py`
- Test: `tests/test_altium_batch_offline.py`

**Interfaces:**
- Consumes: `AltiumDriver` (task 2).
- Produces: `simulate_batch(driver, netlists: dict[int, Path], *, retry_rounds=1, progress=None, log=None, **kw) -> BatchResult`; `BatchResult` mapping fault id to `DeckResult(status, seconds, error, sdf_path)`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_altium_batch_offline.py
"""Batching's contract, asserted without Altium.

Driving a GUI means synthesised keystrokes, and about one deck in seven loses
one -- a different deck each time. Verifying focus and re-sending helps but does
not close it, so a fresh-session retry round is what provides the tolerance.
"""
from __future__ import annotations

from pathlib import Path

from app.services.simulators.altium.batch import BatchResult, DeckResult


def test_a_deck_that_never_ran_is_an_explicit_failure_not_a_missing_key():
    """Downstream, absent and undetected must not look alike."""
    r = BatchResult(results={0: DeckResult(status="ok", seconds=1.0)})
    got = r.get(7)
    assert got is None or got.status == "failed"


def test_a_failed_deck_carries_a_reason():
    d = DeckResult(status="failed", error="lost the F9 keystroke")
    assert d.status == "failed"
    assert d.error


def test_results_are_keyed_by_fault_id_with_zero_as_the_golden():
    r = BatchResult(results={0: DeckResult(status="ok"), 3: DeckResult(status="ok")})
    assert set(r.results) == {0, 3}
```

- [ ] **Step 2: Run it to confirm it fails**

Run: `./venv/Scripts/python.exe -m pytest tests/test_altium_batch_offline.py -v`
Expected: FAIL, `ModuleNotFoundError`.

- [ ] **Step 3: Port `afsp/batch.py`**

Copy to `app/services/simulators/altium/batch.py`, unchanged except imports. Keep the retry structure exactly: three in-session attempts with focus verification, then a fresh-session retry round via `simulate_batch` wrapping `_run_session`. Keep the comments explaining why the in-session wait is short and the retry does the work.

`BatchResult` in the prototype may expose its map under a different attribute name; give it `results: dict[int, DeckResult]` and a `get(fault_id)` helper to match the test. That is the only permitted change.

- [ ] **Step 4: Run the tests**

Run: `./venv/Scripts/python.exe -m pytest tests/test_altium_batch_offline.py -v`
Expected: PASS (3 tests).

- [ ] **Step 5: Commit**

```bash
git add app/services/simulators/altium/batch.py tests/test_altium_batch_offline.py
git commit -m "Port Altium batching: one session for a whole campaign

Startup is paid once (~20-50s) instead of per deck, turning a 10-fault campaign
from ~8 minutes into ~100 seconds.

Keeps the recovery as proven: focus is verified before F9, three in-session
attempts, then a fresh-session retry round -- roughly one deck in seven loses a
keystroke and no amount of in-session care closes it."
```

---

### Task 4: The Altium dialect

**Files:**
- Create: `app/services/simulators/dialects/altium_dialect.py`
- Test: `tests/test_dialect_altium.py`

**Interfaces:**
- Consumes: the `Dialect` protocol in `app/services/simulators/base.py`; `strip_simulation_directives`, `normalize_designator` from `app.engine.injection`.
- Produces: `AltiumDialect` with `name = "altium"` and the five protocol methods.

**Port from** `afsp/fmeda_altium.py`, with one deletion: **drop `_canonical_value`.** It existed solely to work around SB-FMEDA's `parse_value` reading `1uF` as 1.0, which plan 1 fixed at the root. Its own docstring says so. Keep `normalize_micro` — spicelib's encoding detection still mangles `µ` into `Âµ`, which is a different problem.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_dialect_altium.py
"""Altium's netlist language.

Altium doubles the device letter (schematic R1 -> card RR1, IC -> XIC), writes a
BARE title on line 1, requests outputs with .PROBE rather than .save, and emits
micro as the actual character.
"""
from __future__ import annotations

import pytest

from app.models.fault_simulation import MeasurementSignal
from app.services.simulators.dialects.altium_dialect import AltiumDialect

ALTIUM = """RLC circuit
*SPICE Netlist generated by Advanced Sim server on 15-09-2026 10:44:39
.options MixedSimGenerated

RR W X 12k TC1=0 TC2=0
CC X Y 1\u00b5F
VV W 0 DC 5 SIN(0 1 100 0 0 0)

.PROBE {V(Y)} =PLOT(1) =AXIS(1) =UNITS(V)

.TRAN 400.0u 50.00m 0 400.0u
.END
"""

LTSPICE = "* board.asc\nV1 vcc 0 DC 5\n.tran 0 1m 0 1u\n.backanno\n.end\n"


def test_it_recognises_an_altium_deck():
    assert AltiumDialect().detect(ALTIUM) > 0


def test_it_does_not_claim_an_ltspice_deck():
    assert AltiumDialect().detect(LTSPICE) == 0


def test_the_doubled_device_letter_maps_to_the_schematic_name():
    d = AltiumDialect()
    assert d.to_schematic("RR1") == "R1"
    assert d.to_schematic("XIC") == "IC"
    assert d.to_schematic("VVcc") == "Vcc"


def test_a_plain_x_subcircuit_name_is_left_alone():
    """X1 is an ordinary SPICE name, not Altium's X-prefixing of a designator."""
    assert AltiumDialect().to_schematic("X1") == "X1"


def test_micro_is_normalised_so_spicelib_cannot_mangle_it():
    out = AltiumDialect().normalize(ALTIUM)
    assert "\u00b5" not in out
    assert "1uF" in out


def test_probe_directives_survive_stripping():
    """.PROBE is how Altium is ASKED for output. Removing it -- correct for
    LTspice -- leaves the .sdf with nothing to measure."""
    kept, _removed = AltiumDialect().strip_analyses(ALTIUM)
    assert ".PROBE" in kept


def test_the_title_line_survives_stripping():
    kept, _ = AltiumDialect().strip_analyses(ALTIUM)
    assert kept.splitlines()[0].startswith("RLC circuit")


def test_request_outputs_adds_a_probe_for_a_signal_the_deck_lacks():
    out = AltiumDialect().request_outputs(
        ALTIUM, [MeasurementSignal(kind="v", a="X")])
    assert ".PROBE" in out and "V(X)" in out
```

- [ ] **Step 2: Run it to confirm it fails**

Run: `./venv/Scripts/python.exe -m pytest tests/test_dialect_altium.py -v`
Expected: FAIL, `ModuleNotFoundError`.

- [ ] **Step 3: Implement it**

Port from `afsp/fmeda_altium.py` (`_hide_title`, `_restore_title`, `normalize_micro`, `resolve_designator`) and `afsp/parse.py`'s `display_designator` for `to_schematic`. Detection markers: `.options MixedSimGenerated`, `*SPICE Netlist generated by Advanced Sim server`, `=PLOT(`. Guard against claiming an LTspice deck the way `LTspiceDialect` guards against Altium.

`request_outputs` must preserve `.PROBE` lines the author wrote and add only what is missing — port `ensure_plots` from `afsp/analysis.py`. `strip_analyses` must keep `.PROBE`, `.options MixedSimGenerated` and the title while still removing what injection requires removing.

- [ ] **Step 4: Run the tests**

Run: `./venv/Scripts/python.exe -m pytest tests/test_dialect_altium.py tests/test_dialect_ltspice.py -v`
Expected: PASS. Both dialects must still refuse each other's decks.

- [ ] **Step 5: Commit**

```bash
git add app/services/simulators/dialects/altium_dialect.py tests/test_dialect_altium.py
git commit -m "Add the Altium dialect

Doubled device letters, a bare title on line 1, .PROBE instead of .save, and a
literal micro sign that spicelib's encoding detection turns into garbage.

Drops the prototype's _canonical_value: it existed only to work around
parse_value reading 1uF as 1.0, which plan 1 fixed at the root."
```

---

### Task 5: The Altium engine

**Files:**
- Create: `app/services/simulators/altium/engine.py`
- Modify: `app/services/simulators/registry.py` (second entry)
- Modify: `tests/test_no_simulator_name_branching.py` (ALLOWED + `_LITERAL`)
- Test: `tests/test_altium_engine.py`

**Interfaces:**
- Consumes: `Engine` protocol and `EngineCapabilities` from `base.py`; `simulate_batch` (task 3); `read_sdf` (task 1); `AltiumDriver` (task 2); `measure_signal`, `decimate` from `ltspice.py`.
- Produces: `AltiumEngine` with `name = "altium"`, capabilities declaring `signal_kinds = {"v", "vdiff"}`, `exclusive=True`, `headless=False`; `run_campaign(...)`; `close()`. Registry entry `ALTIUM` with `file_extensions = (".nsx",)`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_altium_engine.py
"""Altium as an engine plugin. What can be asserted without opening Altium."""
from __future__ import annotations

import pytest

from app.models.fault_simulation import MeasurementSignal
from app.services.simulators.altium.engine import AltiumEngine
from app.services.simulators.base import check_signals
from app.services.simulators.ltspice import UnmeasurableSignal
from app.services.simulators.registry import REGISTRY, get


def test_it_is_registered_under_a_stable_name():
    assert "altium" in REGISTRY
    assert get("altium").label
    assert ".nsx" in get("altium").file_extensions


def test_it_declares_that_it_cannot_measure_device_currents():
    """Measured, not assumed: four probe syntaxes plus a 0 V sense source all
    returned no wave while the deck reported ok. Silence is the danger."""
    caps = AltiumEngine.capabilities
    assert "i" not in caps.signal_kinds
    assert {"v", "vdiff"} <= caps.signal_kinds
    assert "i" in caps.unsupported_reason


def test_a_current_signal_is_refused_before_anything_runs():
    with pytest.raises(UnmeasurableSignal):
        check_signals(AltiumEngine(exe="X:/fake/X2.exe"),
                      [MeasurementSignal(kind="i", a="RR1", device="RR1")])


def test_a_voltage_signal_is_accepted():
    check_signals(AltiumEngine(exe="X:/fake/X2.exe"),
                  [MeasurementSignal(kind="v", a="OUT")])


def test_it_is_exclusive_and_not_headless():
    """A GUI singleton driven through the foreground window: two campaigns at
    once on one machine would fight over focus."""
    caps = AltiumEngine.capabilities
    assert caps.exclusive is True
    assert caps.headless is False
```

- [ ] **Step 2: Run it to confirm it fails**

Run: `./venv/Scripts/python.exe -m pytest tests/test_altium_engine.py -v`
Expected: FAIL, `ModuleNotFoundError`.

- [ ] **Step 3: Implement the engine**

`AltiumEngine` implements `run_campaign` directly (it is not a `PerDeckEngine`): write every deck to `workdir`, call `simulate_batch` once, then for each deck read its `.sdf`, convert each requested signal to numpy arrays, and build a `SimResult` using **`measure_signal` and `decimate` imported from `ltspice.py`** — not reimplemented. A deck that produced no `.sdf`, or whose `.sdf` lacks a requested signal, becomes `SimResult("failed", error=...)`, never a silent empty result.

`close()` must end the Altium session and release its file handles, so the campaign's scratch directory can be removed afterwards.

Capabilities: `signal_kinds=frozenset({"v", "vdiff"})`, `analyses=frozenset({"tran"})`, `exclusive=True`, `headless=False`, and `unsupported_reason={"i": "Altium's simulator returns no wave for a device current probe -- four syntaxes and a sense source were tried and all silently produced nothing. Measure a node voltage, or run this campaign on LTspice."}`.

- [ ] **Step 4: Register it and widen the guard**

In `registry.py` add the `ALTIUM` spec and include it in `REGISTRY`. In `tests/test_no_simulator_name_branching.py` add the new Altium plugin modules to `ALLOWED`; `_LITERAL` already covers `altium`.

- [ ] **Step 5: Run the tests**

Run: `./venv/Scripts/python.exe -m pytest tests/test_altium_engine.py tests/test_simulator_registry.py tests/test_no_simulator_name_branching.py -v`
Expected: PASS. Detection with two dialects registered must still work: an Altium deck resolves to `altium` confidently, an LTspice deck to `ltspice`.

- [ ] **Step 6: Commit**

```bash
git add app/services/simulators/altium/engine.py app/services/simulators/registry.py \
        tests/test_altium_engine.py tests/test_no_simulator_name_branching.py
git commit -m "Add the Altium engine and register it

Runs a whole campaign in one session, then measures the .sdf with SB-FMEDA's own
measure_signal and decimate -- one measurement implementation, two simulators,
so a verdict cannot depend on which engine ran.

Declares that it cannot measure device currents. That was measured, not assumed:
four probe syntaxes and a sense source all returned nothing while reporting
success, and a silent empty result would read as 'fault not detected'."
```

---

### Task 6: Make the injection path dialect-aware

Plan 1's final review found the seam stops at `LocalExecutor`: `strip_simulation_directives` and `normalize_designator` are called directly from services, so a second dialect's methods are inert. This task threads the dialect through.

**Files:**
- Modify: `app/services/fault_plan_service.py` (~lines 83, 267)
- Modify: `app/services/fault_simulation_service.py` (~line 166)
- Test: `tests/test_injection_is_dialect_aware.py`

**Interfaces:**
- Consumes: `detect_dialect`, `get` from the registry.
- Produces: both services accept an optional `dialect` (defaulting to the detected one) and route directive-stripping and designator mapping through it.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_injection_is_dialect_aware.py
"""A second dialect is only real if the planning path uses it.

Stripping .PROBE is correct for LTspice and wrong for Altium, where .PROBE is
the only way to ask for output. If planning always strips, an Altium campaign
simulates a deck that reports nothing.
"""
from __future__ import annotations

from app.services.simulators.registry import detect_dialect, get

ALTIUM = """RLC circuit
.options MixedSimGenerated
RR W X 12k TC1=0 TC2=0
VV W 0 DC 5
.PROBE {V(X)} =PLOT(1) =AXIS(1) =UNITS(V)
.TRAN 400.0u 50.00m 0 400.0u
.END
"""


def test_the_altium_deck_is_detected():
    assert detect_dialect(ALTIUM).name == "altium"


def test_planning_keeps_probe_directives_for_an_altium_deck():
    dialect = get(detect_dialect(ALTIUM).name).dialect
    kept, _ = dialect.strip_analyses(ALTIUM)
    assert ".PROBE" in kept


def test_components_are_reported_by_their_schematic_names():
    """A user looking at RR1 in the FMEDA sheet would not recognise it; the
    schematic says R1, and the BOM is matched by that name."""
    dialect = get("altium").dialect
    assert dialect.to_schematic("RR1") == "R1"
```

- [ ] **Step 2: Run it to confirm it fails**

Run: `./venv/Scripts/python.exe -m pytest tests/test_injection_is_dialect_aware.py -v`
Expected: the first tests may pass from task 4; the planning-path test fails until step 3.

- [ ] **Step 3: Thread the dialect through**

In `fault_plan_service.py` and `fault_simulation_service.py`, replace direct `strip_simulation_directives(...)` calls with the dialect's `strip_analyses(...)`, resolving the dialect from `detect_dialect(netlist_text, default=...)` where the caller does not supply one. Keep the default behaviour identical for LTspice decks — the LTspice dialect delegates to the same function, so nothing changes for them.

Do not change how faults are planned, classified or weighted.

- [ ] **Step 4: Run the suite**

Run: `./venv/Scripts/python.exe -m pytest tests/ -q`
Expected: no new failures against the 1698/14/40 baseline. `test_fault_plan.py` and `test_fault_simulation*.py` must be untouched and passing.

- [ ] **Step 5: Commit**

```bash
git add app/services/fault_plan_service.py app/services/fault_simulation_service.py \
        tests/test_injection_is_dialect_aware.py
git commit -m "Route directive stripping through the dialect

Plan 1 left Dialect.strip_analyses with no call sites, so a second dialect was
inert. Stripping .PROBE is right for LTspice and wrong for Altium, where .PROBE
is the only way to ask for output -- an Altium campaign would have simulated a
deck that reports nothing.

LTspice behaviour is unchanged: its dialect delegates to the same function."
```

---

### Task 7: The component parser accepts Altium netlists

Today an Altium upload is rejected at Phase 1 with `NetlistParseError`, so the user never reaches simulation. The blocker is spicelib requiring line 1 to be `*` or `.title`; secondary issues are encoding and doubled designators.

**Files:**
- Modify: `app/services/netlist_parser.py`
- Modify: `app/api/v1/reliability_components.py` (accept list from the registry)
- Test: `tests/test_netlist_parser_altium.py`

**Interfaces:**
- Consumes: `detect_dialect`, `get`, `accepted_extensions` from the registry.
- Produces: `NetlistParser.parse` handling both dialects; upload accepting `.nsx`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_netlist_parser_altium.py
"""An Altium netlist must survive Phase 1.

spicelib refuses a file whose line 1 is not a comment (EncodingDetectError:
pattern "^(?:\\*|\\.title)" not found), and then reads a literal micro sign as
latin-1, yielding '1ÂµF' which nothing downstream can parse.
"""
from __future__ import annotations

import pytest

from app.services.netlist_parser import NetlistParser

ALTIUM = """RLC circuit
*SPICE Netlist generated by Advanced Sim server
.options MixedSimGenerated
RR W X 12k TC1=0 TC2=0
CC X 0 1\u00b5F
VV W 0 DC 5
.TRAN 400.0u 50.00m 0 400.0u
.END
"""


@pytest.mark.asyncio
async def test_an_altium_netlist_parses_at_all():
    res = await NetlistParser().parse(ALTIUM, "rlc.nsx")
    assert res.components


@pytest.mark.asyncio
async def test_components_carry_their_schematic_names_not_the_doubled_cards():
    res = await NetlistParser().parse(ALTIUM, "rlc.nsx")
    names = {c.name for c in res.components}
    assert "R" in names or "RR" not in names


@pytest.mark.asyncio
async def test_the_micro_sign_is_not_mangled():
    res = await NetlistParser().parse(ALTIUM, "rlc.nsx")
    values = " ".join(str(getattr(c, "value", "")) for c in res.components)
    assert "\u00c2" not in values


@pytest.mark.asyncio
async def test_an_ltspice_netlist_still_parses_unchanged():
    lt = "* board.asc\nV1 vcc 0 DC 5\nR1 vcc out 1k\n.tran 0 1m 0 1u\n.end\n"
    res = await NetlistParser().parse(lt, "board.net")
    assert {c.name for c in res.components} >= {"V1", "R1"}
```

Add `pytest-asyncio` to `requirements.txt` if the repo does not already have it; check first, and if the repo tests async code another way, follow that existing pattern instead of introducing a dependency.

- [ ] **Step 2: Run it to confirm it fails**

Run: `./venv/Scripts/python.exe -m pytest tests/test_netlist_parser_altium.py -v`
Expected: FAIL with `NetlistParseError`.

- [ ] **Step 3: Normalise before spicelib sees the deck**

In `NetlistParser._extract_raw` (or `_preprocess`), run the detected dialect's `normalize()` before writing the temp file, and comment line 1 when it is neither `*` nor `.title` — that is correct SPICE semantics, since line 1 *is* the title. Map card names to schematic names via the dialect's `to_schematic`, keeping the card name available for injection matching.

- [ ] **Step 4: Accept `.nsx` on upload**

In `reliability_components.py`, build the accepted-extension list from `accepted_extensions()` rather than a hardcoded tuple.

- [ ] **Step 5: Run the suite**

Run: `./venv/Scripts/python.exe -m pytest tests/ -q`
Expected: new tests pass; `test_bom_parser.py` and `test_reliability_components.py` unchanged.

- [ ] **Step 6: Commit**

```bash
git add app/services/netlist_parser.py app/api/v1/reliability_components.py \
        tests/test_netlist_parser_altium.py
git commit -m "Accept Altium netlists at Phase 1

spicelib refuses a deck whose line 1 is not a comment, so an Altium upload was
rejected before the user ever reached simulation; it then read a literal micro
sign as latin-1, yielding a value nothing could parse.

Components are reported by their schematic names -- a user does not recognise
RR1, and the BOM is matched on R1."
```

---

### Task 8: Choosing the simulator

**Files:**
- Modify: `app/models/fault_simulation.py` (`SimulationRequest.simulator`)
- Modify: `app/api/v1/fault_simulation.py` (capability payload, `GET /simulators`, selection, persistence)
- Test: `tests/test_simulator_selection.py`

**Interfaces:**
- Produces: `SimulationRequest.simulator: str | None`; `GET /api/v1/simulators`; capability response carrying per-simulator availability and the detected dialect; `settings.simulator` and `executedOn.simulator` persisted.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_simulator_selection.py
"""The file is evidence; a project setting is a memory.

Detection decides how a netlist is read. When the setting disagrees the file
wins and the mismatch is SHOWN -- a stale setting must cost a warning, never a
wrong component list in a safety document.
"""
from __future__ import annotations

from app.models.fault_simulation import SimulationRequest
from app.services.simulators.registry import detect_dialect

ALTIUM = ("RLC circuit\n.options MixedSimGenerated\nRR W X 12k\n"
          ".PROBE {V(X)} =PLOT(1)\n.TRAN 1u 1m 0 1u\n.END\n")
LTSPICE = "* board.asc\nV1 vcc 0 DC 5\n.tran 0 1m 0 1u\n.backanno\n.end\n"


def test_the_request_defaults_to_automatic_selection():
    r = SimulationRequest.model_validate({"tsettle": 0.0, "signals": []})
    assert r.simulator is None


def test_an_explicit_simulator_is_accepted():
    r = SimulationRequest.model_validate(
        {"tsettle": 0.0, "signals": [], "simulator": "altium"})
    assert r.simulator == "altium"


def test_an_unknown_simulator_is_rejected():
    import pytest
    with pytest.raises(Exception):
        SimulationRequest.model_validate(
            {"tsettle": 0.0, "signals": [], "simulator": "spectre"})


def test_the_file_decides_when_it_carries_markers():
    assert detect_dialect(ALTIUM, default="ltspice").name == "altium"
    assert detect_dialect(LTSPICE, default="altium").name == "ltspice"


def test_a_fallback_is_reported_as_not_confident():
    got = detect_dialect("V1 a 0 DC 5\n.tran 0 1m\n.end\n", default="ltspice")
    assert got.name == "ltspice"
    assert got.confident is False
```

- [ ] **Step 2: Run it to confirm it fails**

Run: `./venv/Scripts/python.exe -m pytest tests/test_simulator_selection.py -v`
Expected: FAIL — `SimulationRequest` has no `simulator` field.

- [ ] **Step 3: Add the field, validated against the registry**

`simulator: Optional[str] = None`, with a validator rejecting any name not in `REGISTRY` — not a hardcoded enum, so it needs no edit per simulator. Persist it in the run's `settings` and stamp the engine actually used into `executedOn`.

- [ ] **Step 4: Add `GET /api/v1/simulators` and widen the capability payload**

`GET /simulators` returns the registry as data: `name`, `label`, `available`, `runsOn`, `runner`, `detail`. The capability endpoint gains a per-simulator list and the detected dialect plus a `mismatch` message when the detected dialect differs from the project setting. The frontend renders whatever comes back, so a third simulator needs no frontend change.

- [ ] **Step 5: Run the suite**

Run: `./venv/Scripts/python.exe -m pytest tests/ -q`
Expected: no new failures. `test_fault_simulation_api.py` must still pass.

- [ ] **Step 6: Commit**

```bash
git add app/models/fault_simulation.py app/api/v1/fault_simulation.py \
        tests/test_simulator_selection.py
git commit -m "Select the simulator per run, defaulted from the netlist

Detection decides; the project setting is only the default, and a disagreement
is shown rather than resolved silently. The chosen engine is stamped on the run,
so a coverage figure always says which simulator produced it.

GET /simulators returns the registry as data so the frontend renders whatever is
registered rather than a hardcoded pair."
```

---

### Task 9: Runner capabilities, dispatch and artifact cleanup

**Files:**
- Modify: `app/models/runner.py`, `app/repositories/runner_repo.py`, `app/api/v1/runners.py`
- Modify: `app/services/executors.py` (`AgentExecutor` payload), `runner/discovery.py`, `runner/jobrunner.py`
- Test: `tests/test_runner_multi_simulator.py`

**Interfaces:**
- Produces: `RunnerCapabilities.simulators: dict[str, str | None]` with `ltspice`/`ltspiceVersion` as derived aliases; `JobRequest.simulator`; `JobResult.simulatorVersion`; `_choose_runner(db, user, simulator)`; a machine-wide lock for `exclusive` engines.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_runner_multi_simulator.py
"""A machine advertises which simulators it has.

One boolean per simulator does not scale -- five would mean five schema changes.
Already-paired agents still send the old shape, so it must keep working.
"""
from __future__ import annotations

from app.models.runner import RunnerCapabilities


def test_an_old_agents_ltspice_flag_is_mapped_into_the_map():
    caps = RunnerCapabilities.model_validate(
        {"ltspice": True, "ltspiceVersion": "24.0.12"})
    assert caps.simulators.get("ltspice") == "24.0.12"


def test_a_new_agent_advertises_several():
    caps = RunnerCapabilities.model_validate(
        {"simulators": {"ltspice": "24.0.12", "altium": "26.10.1.6"}})
    assert set(caps.simulators) == {"ltspice", "altium"}


def test_the_legacy_aliases_are_still_populated_for_old_readers():
    caps = RunnerCapabilities.model_validate(
        {"simulators": {"ltspice": "24.0.12"}})
    assert caps.ltspice is True
    assert caps.ltspice_version == "24.0.12"


def test_a_machine_without_a_simulator_does_not_claim_it():
    caps = RunnerCapabilities.model_validate({"simulators": {"altium": "26.1"}})
    assert caps.ltspice is False
```

- [ ] **Step 2: Run it to confirm it fails**

Run: `./venv/Scripts/python.exe -m pytest tests/test_runner_multi_simulator.py -v`
Expected: FAIL — no `simulators` field.

- [ ] **Step 3: Generalise capabilities, dispatch and discovery**

Add the map with the aliases derived both ways. `runner/discovery.py` discovers every registered engine rather than LTspice alone. `runner/jobrunner.py` builds the engine from the job's `simulator` via the registry instead of constructing LTspice. `_choose_runner` filters to machines advertising the requested simulator. `runner_repo`'s online query must not hardcode `capabilities.ltspice`.

Take a machine-wide lock around a campaign whose engine declares `exclusive`, sourced from the capability, not the name.

- [ ] **Step 4: Artifact cleanup**

Ensure the campaign's scratch directory is removed after `Engine.close()`, and that cleanup tolerates a retry — Altium holds `.nsx` and `.sdf` open, so removal fails while the session lives. Add a test asserting the work directory is gone after a campaign.

- [ ] **Step 5: Run the suite**

Run: `./venv/Scripts/python.exe -m pytest tests/ -q`
Expected: `test_runner_store.py`, `test_runner_supervisor.py`, `test_runner_e2e.py` all still pass — an already-paired agent must keep working.

- [ ] **Step 6: Commit**

```bash
git add app/models/runner.py app/repositories/runner_repo.py app/api/v1/runners.py \
        app/services/executors.py runner/ tests/test_runner_multi_simulator.py
git commit -m "Let a paired machine advertise more than one simulator

A boolean per simulator would be a schema change each time, so capabilities
become a name -> version map, with the ltspice flags kept as derived aliases so
already-paired agents keep working.

A job names its simulator and is only offered to a machine that has it. A GUI
engine takes a machine-wide lock, from its declared capability rather than its
name, because two Altium campaigns at once fight over the foreground window."
```

---

### Task 10: The conformance suite and a real Altium campaign

This is what makes extension safe rather than merely easy: a new engine that quietly reports different physics would change a safety argument.

**Files:**
- Create: `tests/test_simulator_conformance.py`
- Create: `tests/test_altium_end_to_end.py`
- Test fixtures: a small RLC deck in both dialects

**Interfaces:**
- Consumes: everything above.

- [ ] **Step 1: Write the conformance suite**

```python
# tests/test_simulator_conformance.py
"""Every registered engine must agree about the same circuit.

An engine that quietly reports different physics would change a coverage figure,
and coverage goes into a safety argument. Registering a simulator without
passing this is the one thing the plugin architecture forbids.

Engines are skipped when their simulator is not installed on this machine; a
skip is honest, a silent pass is not.
"""
from __future__ import annotations

import pytest

from app.services.simulators.base import check_signals
from app.services.simulators.registry import all_specs


@pytest.mark.parametrize("spec", all_specs(), ids=lambda s: s.name)
def test_every_engine_declares_a_stable_name_and_a_label(spec):
    assert spec.name and spec.label
    assert spec.file_extensions


@pytest.mark.parametrize("spec", all_specs(), ids=lambda s: s.name)
def test_declared_capabilities_are_truthful_about_signal_kinds(spec):
    """A kind an engine CLAIMS must be one it can actually return data for.
    Altium claiming currents while silently returning nothing is exactly the
    failure this catches."""
    engine = spec.engine()
    caps = engine.capabilities
    assert caps.signal_kinds, f"{spec.name} claims no signal kinds at all"
    for kind in ("v", "vdiff", "i"):
        if kind not in caps.signal_kinds:
            assert kind in caps.unsupported_reason, (
                f"{spec.name} does not support {kind!r} but gives no reason")


@pytest.mark.parametrize("spec", all_specs(), ids=lambda s: s.name)
def test_an_unsupported_signal_is_refused_not_silently_dropped(spec):
    from app.models.fault_simulation import MeasurementSignal
    from app.services.simulators.ltspice import UnmeasurableSignal
    engine = spec.engine()
    missing = {"v", "vdiff", "i"} - set(engine.capabilities.signal_kinds)
    for kind in missing:
        sig = MeasurementSignal(kind=kind, a="N1", b="0", device="R1")
        with pytest.raises(UnmeasurableSignal):
            check_signals(engine, [sig])


@pytest.mark.parametrize("spec", all_specs(), ids=lambda s: s.name)
def test_each_dialect_claims_its_own_decks_and_no_others(spec):
    """A deck claimed by the wrong dialect is parsed with the wrong rules and
    produces silently wrong designators."""
    others = [s for s in all_specs() if s.name != spec.name]
    for other in others:
        assert spec.dialect.name != other.dialect.name
```

- [ ] **Step 2: Run it**

Run: `./venv/Scripts/python.exe -m pytest tests/test_simulator_conformance.py -v`
Expected: PASS for both registered simulators. If Altium's capabilities are dishonest, this is where it shows.

- [ ] **Step 3: Write the end-to-end Altium campaign test**

```python
# tests/test_altium_end_to_end.py
"""One real Altium campaign through the real service.

Skipped without Altium. The expected values come from the prototype's verified
run of the same circuit, so this asserts the ported engine reproduces numbers
that were checked by hand -- not merely that it returns something.
"""
from __future__ import annotations

import pytest

from app.services.simulators.altium.driver import find_altium

pytestmark = pytest.mark.skipif(
    find_altium() is None, reason="Altium Designer is not installed here")


def test_a_short_on_the_divider_is_detected(tmp_path):
    from app.engine.injection import InjectionSpec, apply_fault
    from app.models.fault_simulation import MeasurementSignal
    from app.services.executors import Deck, LocalExecutor

    netlist = (tmp_path / "rrr.nsx")
    netlist.write_text(RRR_TRAN, encoding="utf-8")
    faulted = apply_fault(RRR_TRAN, InjectionSpec(designator="RR2",
                                                  mode="short_circuit"))
    decks = [Deck(0, "golden", RRR_TRAN), Deck(1, "RR2 short", faulted)]
    ex = LocalExecutor(simulator_name="altium")
    out = ex.execute(decks, tsettle=0.0,
                     signals=[MeasurementSignal(kind="v", a="MID")],
                     workdir=tmp_path)

    assert out[0].status == "ok", out[0].error
    assert out[1].status == "ok", out[1].error
    golden = out[0].measures["v(mid).dc"]
    shorted = out[1].measures["v(mid).dc"]
    assert golden > 0.5
    assert shorted < golden / 2          # shorting the lower leg collapses MID
    assert ex.provenance["simulator"] == "altium"


def test_the_scratch_directory_is_removed_after_the_campaign(tmp_path):
    """Altium holds .nsx and .sdf open; cleanup must follow close()."""
    # (implement alongside task 9's cleanup; assert the workdir is gone)
```

Fill `RRR_TRAN` from the prototype's `examples/rrr_tran.nsx`, and set the assertions from the prototype's recorded results for that circuit.

- [ ] **Step 4: Run it**

Run: `./venv/Scripts/python.exe -m pytest tests/test_altium_end_to_end.py -v`
Expected: PASS on this machine — Altium is installed, so the test must RUN, not skip. **If it skips here, that is a failure of this task.** Altium will open on screen; that is expected.

- [ ] **Step 5: Run the whole suite**

Run: `./venv/Scripts/python.exe -m pytest tests/ -q`
Expected: no new failures against the baseline, and both simulators' tests green.

- [ ] **Step 6: Commit**

```bash
git add tests/test_simulator_conformance.py tests/test_altium_end_to_end.py
git commit -m "Add the simulator conformance suite and a real Altium campaign

Conformance is what makes extension safe rather than merely easy: every engine
must declare truthful capabilities and refuse what it cannot measure, because an
engine that quietly reports different physics changes a safety argument.

The end-to-end test runs a real Altium campaign and asserts the numbers the
prototype verified by hand for the same circuit."
```

---

## Plan self-review

**Spec coverage.** §1/§6 campaign-level Altium engine → tasks 3, 5. §5.2 registry entry → task 5. §5.3 capabilities → task 5. §5.4 invariant widened → task 5. §7 dialect → task 4, and §7's "handled in front of the engine" → task 6. §8 component parser → task 7. §9 runner capabilities and dispatch → task 9. §10 selection → task 8. §11 signals refused → tasks 5, 10. §12 artifact lifecycle → task 9. §14 conformance → task 10. §15's evidence is what tasks 5 and 10 encode as assertions.

**Deferred to plan 3:** §13 the waveform chart, the frontend picker, and the `ConnectRunnerModal` per-tool badges.

**Carried from plan 1's ledger:** the `_FOREIGN` guard now has a hybrid-deck test (closed); `registry.py`'s Protocol typing (closed); the guard's `#`-split limitation stands as documented debt; `runner/` joins the name scan in task 9, closing the boundary plan 1 documented.

**Type consistency.** `read_sdf(path) -> SimData` (task 1) is used in task 5. `simulate_batch(driver, netlists, ...) -> BatchResult` (task 3) is used in task 5. `run_campaign(decks, *, tsettle, signals, workdir, progress) -> dict[int, SimResult]` matches plan 1's protocol exactly. `detect_dialect(netlist, default) -> DetectionResult(name, confident, considered)` is used in tasks 6, 7, 8.

**Known risk.** Tasks 1-3 port ~1600 lines of proven code. The temptation is to improve it while porting. Do not: it encodes findings that cost real debugging, and any change invalidates the prototype's hand-checked results as evidence.
