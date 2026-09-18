# Simulator plugins for SB-FMEDA, with Altium as the second

Status: proposed
Date: 2026-09-17

## Goal

Fault-simulation campaigns run on any of several simulators. The application
identifies which one a netlist needs and uses it without being asked. Each path
behaves as it does today: LTspice exactly as now, Altium as the prototype proved
it.

Altium is the second simulator, not the last. The architecture is therefore built
so that **adding the third costs a plugin module, one registry line and a
conformance run — and touches no existing branch.** That target is stated as a
testable invariant in §5.4, not left as an aspiration.

All nine of SB-FMEDA's injectable mechanisms already run in Altium, each verified
against a hand calculation, across R/L/C, IC pins, diodes, BJTs, relay contacts
and thyristors. MOSFETs, JFETs and optocouplers have **not** been run in Altium;
they use the same open/short rules as the BJT, so no new mechanism is expected,
but that is an expectation rather than a measurement and they should be covered
during implementation. What remains is joining this to the service.

## What already exists

The seam this needs was built here and documented in advance.
`app/services/simulators/__init__.py` says why: LTspice is a native binary that
cannot run on the Linux container, so execution was always going to be dispatched
elsewhere, and the interface was kept narrow — deck in, measurements out — so that
change swaps a backend rather than reworking campaign logic.

- **`SlikworksRunner.exe`** (`runner/`, `packaging/`) — a paired Windows tray app
  that long-polls for jobs, because the container cannot reach a laptop.
- **`RunnerCapabilities`** (`app/models/runner.py:52`) — what a machine advertises
  at pairing. The version is stamped on every run so a coverage figure traces to
  the simulator build that produced it.
- **`LocalExecutor` / `AgentExecutor`** (`app/services/executors.py`) — *where* a
  deck runs; the only thing differing between a dev box and the deployed service.

One rule governs the whole design and is preserved everywhere below: **the runner
never classifies.** It returns measurements; this service decides detection and
computes coverage. A machine with a different simulator build legitimately reports
different physics — that is recorded — but it must not produce a different verdict.

What does *not* exist is a simulator *type*. `LTspiceSimulator` is a concrete class
constructed at three sites, and LTspice specifics have leaked into the API layer:
`app/api/v1/fault_simulation.py` imports `find_ltspice`, `tran_directive`,
`can_measure_current` and `save_vectors` directly, and line 129 hardcodes
`"simulator": "LTspice"`.

## Evidence

Every claim below was measured, not assumed. Observed output is in §15.

| # | Question | Finding |
|---|---|---|
| E1 | Do Altium traces feed SB-FMEDA's measurement code? | **Yes, unchanged.** `measure_signal` and `decimate` consumed a real `.sdf`; `pp` matched the prototype's own parser exactly; `rms` 0.7068 ≈ 1/√2 for a 1 V sine. |
| E2 | Can Altium probe device currents? | **Originally reported "No, and silently"**: `I(RR1)`, `I(CC1)`, `I(VVin)`, `@RR1[i]` and a 0 V sense source all produced no wave while every deck reported `ok`. **Correction (2026-09-18): that finding was wrong.** All four probes were written against the netlist CARD name (`RR1`); Altium's `.PROBE` directives take the SCHEMATIC designator (`R1`) instead — Altium doubles the device letter only on the element card, never in the probe it accepts. Altium's own exporter proves it: a real export pairs card `RR1 A B 1k TC1=0 TC2=0` with probe `.PROBE {i(R1)} =PLOT(1) =AXIS(2) =UNITS(A)`. Re-verified against a real Altium run: `.PROBE {i(R1)}` / `.PROBE {i(R2)}` returned waves `['i(r1)', 'i(r2)', 'time', 'v(mid)']`. **Yes** — device currents are measured like any other signal once probed under the schematic name (see `AltiumDialect.request_outputs` / `AltiumEngine._measure`). |
| E3 | Does the injection engine handle an Altium deck? | **No.** Title line became a phantom resistor; `.PROBE` lines stripped; `apply_fault` raised on `1µF`. |
| E4 | Does the component parser handle an Altium deck? | **No.** `NetlistParseError` — rejected at upload, loudly. |
| E5 | Can spicelib read an Altium deck at all? | **Yes**, once line 1 is a comment. Then: designators doubled (`RR`, `CC`), and `µ` mangled to `Âµ` by spicelib's encoding detection. |

E2's original caveat noted it was tested only with externally supplied `.nsx` decks,
and that a current probe placed on an Altium schematic itself might behave
differently. That distinction turned out not to matter: the bug was the probe's
device name (card vs. schematic), not where the deck came from, and the corrected
probe form works on the externally supplied decks this design already targets.

## Decisions

| Decision | Choice | Why |
|---|---|---|
| Extension model | Dialect and engine as separate plugins, bound in a registry | §5.1 — they vary independently, and the likeliest third simulator proves it |
| Where execution plugs in | Campaign-level protocol | Altium pays ~49 s of startup once per session. Per-deck, a 10-fault campaign costs ~8 min instead of ~100 s |
| `parse_value` unit bug | Fix in the engine, with tests | It is wrong on the LTspice path today (§7.1) |
| Simulator choice | Project setting defaults; the file decides | The parser runs at upload, before any simulation choice exists. But a file is evidence and a setting is a memory |
| Device currents on Altium | ~~Refuse up front, from declared capability~~ Superseded 2026-09-18: measure them, probed under the schematic designator | E2, as originally (mis)measured. A wrong answer is worse than a missing one — the rule already stated in `rules.py:59` — but E2 itself was the wrong answer: the probe was written with the netlist card name instead of the schematic designator Altium's `.PROBE` actually takes. Corrected, currents behave like any other signal (§11) |

---

# 5. Architecture: simulators as plugins

## 5.1 Dialect and engine are different axes

A **dialect** is a netlist language. An **engine** is a program that executes a deck.
Today the two are 1:1, which makes it tempting to model them as one class. That
would be a mistake, and the likeliest third simulator shows why.

**ngspice** is already on this codebase's radar as a *dialect* concern — a `.control`
block is called out as an ngspice idiom at `fault_simulation.py:272`, and `@R1[i]`
as ngspice current syntax at `ltspice.py:11`. `runner/discovery.py` rejects ngspice
as a **silent fallback**, deliberately, while leaving explicit selection open. It
reads broadly the same dialect as LTspice but is a completely different engine —
and, unlike both current simulators, it runs headless on Linux, so it could execute
*inside the container* with no runner at all.

Fusing dialect and engine would force ngspice either to duplicate LTspice's entire
dialect layer or to inherit from it awkwardly. Separating them costs one extra
interface now and makes that case a small plugin.

```python
class Dialect(Protocol):
    name: str                                            # "ltspice" | "altium"
    def detect(self, netlist: str) -> int: ...           # confidence score, 0 = no
    def normalize(self, netlist: str) -> str: ...        # µ -> u, title line, encoding
    def to_schematic(self, card_name: str) -> str: ...   # RR1 -> R1, X§U1 -> XU1
    def request_outputs(self, netlist: str, signals) -> str: ...   # .save vs .PROBE
    def strip_analyses(self, netlist: str) -> tuple[str, list[str]]: ...

class Engine(Protocol):
    name: str                                            # "ltspice" | "altium"
    capabilities: EngineCapabilities
    def discover(self) -> str | None: ...                # executable path
    def version(self, exe: str) -> str | None: ...
    def run_campaign(self, decks: list[Deck], *, tsettle: float,
                     signals: list[MeasurementSignal], workdir: Path,
                     progress) -> dict[int, SimResult]: ...
    def close(self) -> None: ...                         # before artifact cleanup
```

## 5.2 The registry

One module binds them, with explicit registration. No import-time scanning and no
entry points: for a safety tool, the set of installed simulators should be readable
in one file rather than assembled by magic.

```python
@dataclass(frozen=True)
class SimulatorSpec:
    name: str                    # stable id, persisted on runs
    label: str                   # "LTspice", "Altium Designer"
    dialect: Dialect
    engine: Callable[[], Engine]
    file_extensions: tuple[str, ...]      # feeds the upload accept list

REGISTRY = {s.name: s for s in (LTSPICE, ALTIUM)}
```

`name` is persisted on every run, so it is a stable identifier and may not be
renamed once shipped. `label` is display-only and may change freely.

## 5.3 Capabilities are data, not code

Everything that differs *behaviourally* between engines is declared, so generic
code can act on it without knowing which engine it holds:

```python
@dataclass(frozen=True)
class EngineCapabilities:
    signal_kinds: frozenset[str]   # {"v","vdiff","i"} for both engines (§11)
    analyses: frozenset[str]       # {"tran"} for both today
    exclusive: bool                # GUI singleton -> machine-wide lock
    headless: bool                 # can run without a desktop session
    unsupported_reason: dict[str, str]   # kind -> why, shown to the user
```

`check_signals` then becomes one generic implementation: reject any signal whose
kind is absent from `signal_kinds`, quoting `unsupported_reason`. A future engine
that genuinely cannot measure some kind (§11) needs no engine-specific code path
for that refusal — it is a set membership test against declared data.

Likewise `exclusive` drives the runner lock, and `headless` decides whether an
engine may run in the container rather than on a paired machine.

## 5.4 The invariant

> **No code outside `app/services/simulators/registry.py` and the plugin modules
> may branch on a simulator's name.**

This is the whole extensibility guarantee, and it is enforced by a test that
greps the tree for `== "altium"`, `== "ltspice"`, `if simulator ==` and similar
outside the permitted modules. Without such a test, name comparisons accumulate
quietly in services, routes and components, and simulator #3 becomes a
multi-week change instead of a plugin.

Each place a branch would otherwise appear, and what replaces it:

| Would-be branch | Replaced by |
|---|---|
| finding the executable | `Engine.discover()` |
| which signals are measurable | `capabilities.signal_kinds` |
| `.save` vs `.PROBE` | `Dialect.request_outputs()` |
| which directives to strip | `Dialect.strip_analyses()` |
| designator shape | `Dialect.to_schematic()` |
| whether to take a machine lock | `capabilities.exclusive` |
| recognising a netlist | `Dialect.detect()` scoring (§10) |
| which extensions to accept on upload | `SimulatorSpec.file_extensions` |
| what the frontend offers | `GET /simulators` (§9) |

## 5.5 What adding a simulator costs

The acceptance test for this architecture, stated so it can be checked:

**Required:** a plugin module implementing `Dialect` and `Engine`, one line in the
registry, discovery added to the runner agent, and a passing conformance run (§14).

**Must not be required:** any change to `executors.py`, `fault_simulation_service.py`,
the API routes, the frontend, or the runner's job protocol.

### 5.5.1 Where that is true today, and where it is not

Corrected after plan 1 shipped, because the claim above was measured and found
overstated. It describes the finished state, not the state after plan 1.

**True after plan 1 — the execution path is pluggable.** The campaign loop, the
budget calibration and `LocalExecutor` are engine-agnostic; `app/` contains no
simulator-name literal at all, enforced by a test; the registry resolves the
engine; and a real LTspice campaign proves the refactor moved no numbers.

**Not yet true.** Adding a third engine today would still touch:

| Area | Why |
|---|---|
| `tests/test_no_simulator_name_branching.py` | a new plugin module must join `ALLOWED`, and its name join `_LITERAL` |
| `app/api/v1/fault_simulation.py` | imports `find_ltspice`, `can_measure_current`, `tran_directive` straight from `ltspice.py` |
| `SimulationRequest` / the route | has no `simulator` field, so nothing can *select* a second engine |
| `app/engine/injection/*` | `strip_simulation_directives`, `normalize_designator`, `parse_cards` are LTspice-flavoured, and `Dialect.normalize`/`to_schematic`/`strip_analyses` have no call sites yet |
| `check_signals` | declared but unwired, so a new engine's capabilities are decorative until it is called |
| the runner path | `runner/jobrunner.py` constructs LTspice directly; `runner_repo` queries `capabilities.ltspice`; `executors.py` and the route key on `ltspiceVersion` |

Plan 2 closes these. Stating it this way costs nothing and stops the next reader
trusting a seam that is only half built.

---

# 6. Execution: campaign-level

The existing `LocalExecutor` loop — golden-first ordering, `GOLDEN_TIMEOUT`, the
fault time budget calibrated off the golden run, and the `.raw` size budget —
moves **verbatim in its logic** into a reusable base:

```python
class PerDeckEngine:
    """run_campaign for engines whose natural unit is one deck.

    Owns golden-first ordering and the budget calibration. Subclasses implement
    run_deck() and inherit the campaign behaviour unchanged.
    """
    def run_campaign(self, decks, *, tsettle, signals, workdir, progress): ...
    def run_deck(self, netlist, *, tsettle, signals, workdir, timeout,
                 raw_budget, is_golden) -> SimResult: ...   # abstract
```

It belongs here rather than inside LTspice because it is not LTspice-specific:
ngspice, the likeliest third engine (§5.1), is per-deck too and inherits it free.
`LTspiceEngine` extends it; `AltiumEngine` implements `run_campaign` directly,
opening one session, running every deck in it and closing it — the prototype's
proven path, including in-session retries and a fresh-session retry round for
lost keystrokes.

`LocalExecutor` shrinks to a `run_campaign` call plus provenance. `AgentExecutor`
is unchanged except that its payload names the simulator.

**The guard on this move — stated accurately.** An earlier draft of this spec
claimed the existing executor tests would pass untouched. That is false and was
checked: `test_local_executor_calibrates_fault_budget_from_the_golden`
(`tests/test_fault_sim_binary_and_guards.py:288`) constructs
`LocalExecutor(simulator=StubSim())` where the stub exposes a per-deck `run()`,
which is exactly the seam that moves. The real guard is therefore narrower and
stricter:

> That test's **assertions must not change by a character**. Only the object it
> constructs may change — from `LocalExecutor` to a stub `PerDeckEngine` — and
> the calibration it asserts must still hold. If an assertion needs editing, the
> move is wrong, not the test.

Every other executor test must pass untouched.

# 7. Injection and dialect

`app/engine/injection/` remains the single implementation of every failure mode.
The prototype's vendored copy (`afsp/sbfmeda/`) is **deleted**; it existed only so
the prototype could run standalone, and keeping it would invite drift.

Dialect differences are handled in front of the engine, never inside it. In
particular, `strip_simulation_directives` removing `.PROBE` is *correct* for
LTspice and *wrong* for Altium, where `.PROBE` is the only way to request output —
so directive handling moves behind `Dialect` rather than staying global.

## 7.1 Defects fixed on the way

These are pre-existing and two affect LTspice today.

**`parse_value` drops the scale prefix whenever a unit letter follows**
(`app/engine/injection/netlist.py:133`). The whole trailing letter run is looked up
as a scale key, so `nf` is not found and the multiplier silently becomes 1.0:

```
100nF   → 100.0     (want 1e-7)    10⁹× high
1uF     → 1.0       (want 1e-6)    10⁶× high
10mH    → 10.0      (want 0.01)    10³× high
4.7kOhm → 4.7       (want 4700)
100n    → 1e-07     correct — no unit letter, which is why this survived
```

It reaches `_value_drift` at `rules.py:342`, so **a drift fault on any component
whose value carries a unit is injected at the wrong magnitude, on the LTspice path,
today, with no warning.** Fix: longest-valid-prefix rule (`meg` before `m`), ignore
trailing unit letters, accept both micro code points (U+00B5 and U+03BC).

Consequence to state plainly: saved LTspice runs with unit-suffixed drift values
will produce different numbers after this fix. They change because they are
currently wrong. Accepted by the product owner on 2026-09-17: the application is
still in its test phase, so no existing run needs preserving or migrating.

**Both parsers mishandle the SPICE title line, in opposite directions.**

| Parser | Line 1 of an Altium deck | Today |
|---|---|---|
| `netlist_parser.py` | requires `*` or `.title` | rejects the file (E4) |
| `injection/netlist.py` | treats it as a card | invents a phantom component (E3) |

One missing concept — line 1 of a SPICE deck is the title, whatever it looks like —
causing two failures. The phantom-component half is dialect-independent: any
netlist whose first line starts with a letter is affected.

# 8. Component parser

Three targeted changes, not a rewrite (E5 showed spicelib itself is capable), all
expressed through `Dialect.normalize` so they generalise:

1. Prefix line 1 as a comment when it is neither `*` nor `.title`.
2. Normalise `µ` before handing content to spicelib, which otherwise detects the
   encoding wrongly and yields `1ÂµF` — unparseable by anything downstream.
3. Map doubled designators to schematic names via `Dialect.to_schematic`, keeping
   the card name for injection matching.

The upload accept list is assembled from `SimulatorSpec.file_extensions` rather
than hardcoded, so a new dialect's extension appears without touching the route.

# 9. Runner capabilities and dispatch

`RunnerCapabilities.ltspice: bool` does not scale — five simulators would mean five
booleans and five version fields, each a schema change. It becomes a map:

```python
simulators: dict[str, str | None]    # name -> version
# {"ltspice": "24.0.12", "altium": "26.10.1.6"}
```

`ltspice` and `ltspiceVersion` remain as **derived, deprecated** aliases so
already-paired agents and the current frontend keep working: an old agent pairing
with `{ltspice: true, ltspiceVersion: "x"}` is mapped into the map on receipt, and
the aliases are populated from it on the way out.

- `runner/discovery.py` discovers every registered engine rather than LTspice alone.
- `JobRequest` gains `simulator`; `JobResult` gains `simulatorVersion`.
- `_choose_runner(db, user, simulator)` only offers a job to a machine advertising
  that simulator and currently online.
- **A per-machine lock for `exclusive` engines.** Altium is a GUI singleton driven
  through the foreground window; two concurrent Altium campaigns on one machine
  would fight over focus. The lock is taken from declared capability, not from the
  name, so any future GUI-driven simulator inherits it.
- `GET /simulators` returns the registry as data — name, label, availability,
  where it would run, and why not when unavailable. The frontend renders whatever
  it returns, so a new simulator needs no frontend change.

An engine with `headless=True` may run in the container with no runner at all.
Neither current engine qualifies; ngspice would.

# 10. Choosing a simulator

Project setup asks which simulator the project uses. That answer is the **default**
everywhere: the preselected picker, and the expected dialect.

How a netlist is **parsed** comes from the file's own markers, because the file is
evidence and the setting is a memory. Detection is a **scored vote**, not a chain
of conditionals: every registered dialect scores the netlist from its markers, the
highest wins, and a tie or an all-zero result falls back to the project setting
with the ambiguity reported. This is what keeps detection working at five dialects.

**An unmarked deck is genuinely ambiguous, and that is not a detection defect.**
Found during implementation: a plain LTspice-exported netlist carrying no
`.backanno`, no `.asc` path comment and no `§` scores zero — because such a deck
*is* valid input for both simulators, so no marker set can identify it without
guessing. Detection recognises positively marked dialects and says honestly when
it cannot tell. Altium decks are strongly marked; plain SPICE decks are not. So
in a mixed project the unmarked ones are decided by the project setting, and the
UI must say which happened:

> Identified from your project setting, not from the file.

Loosening the markers to force a verdict would trade an honest "not confident"
for a confident guess. In a safety tool that is strictly worse.

When file and setting disagree, the file wins and the mismatch is shown, never
resolved silently:

> This project is set to LTspice, but this netlist was generated by Altium.
> Parsed as Altium.

A stale setting therefore costs a visible warning, never a wrong component list in
a safety document.

`SimulationRequest.simulator: str | None` (`None` = auto), validated against the
registry rather than an enum, so it needs no edit per simulator. Persisted in
`settings.simulator` and stamped on `executedOn`, so every coverage figure says
which engine produced it.

# 11. Signals

`check_signals` rejects any signal kind absent from the engine's declared
`signal_kinds`, before a campaign starts, raising the existing `UnmeasurableSignal`
with the engine's own reason. This design originally scoped that mechanism around
Altium refusing `kind: "i"` (E2) — device currents were measured as unsupported
because every probe tried was written against the netlist CARD name (`RR1`, `CC1`,
`VVin`) rather than the SCHEMATIC designator (`R1`, `C1`, `Vin`) Altium's `.PROBE`
directives actually take. **Correction (2026-09-18):** that was a naming bug in how
the probe was written, not a property of the simulator. Probed under the schematic
name — `AltiumDialect.request_outputs` now runs a current signal's device through
`to_schematic` before emitting `.PROBE {i(<name>)}`, and `AltiumEngine._measure`
resolves the resulting `.sdf` wave under either the schematic or card spelling —
device currents are measured on Altium exactly like a node voltage. `signal_kinds`
for both engines is therefore `{"v", "vdiff", "i"}`; `unsupported_reason` stays as a
mechanism (E2's original evidence is kept, corrected, in §2) for a future kind that
turns out to be genuinely unsupported.

Node voltages (`v`), differential voltages (`vdiff`), and device currents (`i`)
work on both engines today.

A later option, explicitly out of scope: derive a resistor's current as `vdiff / R`,
exact for resistors only — no longer needed for Altium specifically now that `i` is
measured directly, but still a legitimate cross-engine convenience.

# 12. Artifact lifecycle

Every engine matches what LTspice already does:

| Artifact | Policy |
|---|---|
| Fault decks | temp directory, removed in a `finally` when the campaign ends |
| Raw output (`.raw`, `.sdf`, …) | removed with that directory |
| Decimated waves | persisted to `fault_simulation_waves`, removed only with the document |

The reason is already written in `runner/jobrunner.py`: the decks are someone's
circuit and have no reason to outlive the campaign.

Cleanup is generic, which is why `Engine.close()` exists: Altium holds `.nsx` and
`.sdf` open, so on Windows the directory cannot be removed until the session ends.
Cleanup runs after `close()` and tolerates retry. That `close()` actually frees the
handles must be verified, not assumed.

# 13. Waveform chart

The prototype's chart is better than the current one, and the improvement applies
to **every** simulator — it is a chart upgrade, not an Altium feature.

`FaultWaveChart.tsx` already has the golden-vs-fault overlay, drag-to-zoom and a
merged time axis. Added:

- measurement markers on the trace — the final-value point and the min/max band —
  so a reader sees *what the threshold actually read*
- a measurements on/off toggle
- engineering-unit formatting (`9.23 mV`, `1.00 ms`)
- a verdict caption beneath the chart

**The caption renders SLIKWORKS's own `reasons` and `measures`, not the prototype's
percentages.** The prototype normalises deltas to the golden peak, a workaround for
near-zero references. `classify()` does not need it: it uses an absolute threshold
on DC and a ratio band on amplitude, with an explicit ε guard reporting "amplitude
appeared from ~0". Porting the prototype's percentages would make the chart
contradict the verdict printed beside it.

Example caption:

> DETECTED · DC shift on V(E): 0.009235 → -4.95 (time-weighted mean) ·
> pp out of band on V(E): 1.995 → 10.05 (peak-to-peak)

# 14. The conformance suite

This is the part that makes extension safe rather than merely easy, and it matters
more here than in ordinary software: a new engine that quietly reports different
physics would change a safety argument.

A shared suite runs the **same circuits and the same faults** through every
registered engine and asserts:

- every fault the suite declares detectable is detected, on every engine
- every fault declared undetectable stays undetected, on every engine
- measured values agree across engines within a stated tolerance
- declared capabilities are truthful — a signal kind an engine claims to support
  must actually come back with data. This is what originally caught Altium's own
  bug the other way round: currents claimed unsupported (E2) were, once probed
  under the schematic designator instead of the netlist card name, measurable
  all along (corrected 2026-09-18, §11) — the same truthfulness check would
  equally catch a real capability lie in either direction

Registering a simulator without a passing conformance run is the one thing this
architecture forbids. Where engines legitimately disagree, the suite records the
tolerance rather than hiding it — two simulators are allowed to differ on physics,
and that difference becomes visible and reviewed instead of inferred.

# 15. Observed output

Abbreviated — the calls are named, not reproduced verbatim. All were run against
`altium-fault-sim-prototype/examples/rlc_tran.nsx` (and `ad8040_tran.nsx` for E4)
using this repo's `venv`.

**E1** — `read_sdf` (prototype) → `measure_signal` / `decimate` (this repo), on a
golden AD8040 deck:

```
{'dc': 0.009285, 'rms': 0.706815, 'pp': 1.995181}
decimate -> 133 pts, envelope kept: True
```

`pp` equals the prototype parser's own `peak_to_peak` to every printed digit, and
`rms` ≈ 1/√2 for a 1 V-amplitude sine.

**E2** — four current-probe spellings plus a 0 V sense source, run in Altium:

```
v_b.sdf -> ['time', 'v(mid)']      # .PROBE {@RR1[i]}    dropped
v_c.sdf -> ['time', 'v(mid)']      # .PROBE {I(VVsense)} dropped
```

Both decks reported `ok`.

**Correction (2026-09-18):** every spelling above probed the netlist CARD name
(`RR1`, `VVsense`). Re-run with the SCHEMATIC designator instead —
`.PROBE {i(R1)}` / `.PROBE {i(R2)}` — the waves came back:
`['i(r1)', 'i(r2)', 'time', 'v(mid)']`. The original E2 log is kept above
verbatim because it is what was actually run; the conclusion drawn from it
("Altium cannot probe device currents") was wrong. See §11 and the Evidence
table above.

**E3** — `build_inventory` and `apply_fault`:

```
RLC   R   nodes=['circuit'] value=None        # from the title line "RLC circuit"
CC    C   nodes=['X','Y']   value='1µF'       # Altium's doubled letter
strip_simulation_directives removed: .PROBE {V(Y)} =PLOT(1) =AXIS(1) =UNITS(V)
apply_fault(CC, drift) → InjectionError: cannot parse SPICE value token '1µF'
```

**E4** — `NetlistParser().parse(...)`:

```
NetlistParseError: does not appear to be a valid SPICE netlist. Expected
LTSpice/PSpice/standard SPICE format starting with a title line (usually a
comment beginning with '*').
```

**E5** — `spicelib.SpiceEditor` directly:

```
as-is            → EncodingDetectError: pattern "^(?:\*|\.title)" not found
title commented  → ['CC','LL','RR','VV'];  CC value='1ÂµF'
```

# 16. Testing

- **Regression guard on §6:** every executor test passes untouched except
  `test_local_executor_calibrates_fault_budget_from_the_golden`, whose
  construction line changes and whose assertions must not.
- **The §5.4 invariant:** a test failing on any simulator-name comparison outside
  the registry and plugin modules.
- **Plugin conformance:** §14, run for every registered simulator.
- **`parse_value`:** unit tests over `100n`, `100nF`, `1uF`, `10mH`, `4.7kOhm`,
  `1Meg`, `1MegOhm`, both micro code points.
- **Title line:** both parsers, Altium and LTspice decks, no phantom component and
  no rejection.
- **Dialect detection:** every example deck, asserting the winning score and that
  an unrecognised deck falls back rather than guessing.
- **Capability truthfulness:** `check_signals` accepts every signal kind an
  engine declares in `signal_kinds` and rejects, before any session opens,
  every kind that is not declared (superseded 2026-09-18: a current signal on
  Altium is now one of the accepted kinds, not the rejected one — see §11).
- **Cleanup:** after a campaign the work directory is gone — asserted on Altium,
  where open file handles make it able to fail.
- **Back-compat:** an old runner pairing with `{ltspice: true}` still dispatches.
- **End-to-end:** one Altium campaign through the real service, verdicts equal to
  the prototype's verified results for the same circuit.

# 17. Risks

| Risk | Mitigation |
|---|---|
| Moving budget logic out of `LocalExecutor` changes campaign behaviour | Its test's assertions must survive character-identical; only what it constructs may change (§6) |
| `parse_value` fix changes saved LTspice results | True and intended; they are wrong today. Accepted 2026-09-17 — test phase, no runs to preserve |
| Abstraction built for two simulators fits the third badly | The dialect/engine split is justified against a real candidate (ngspice, §5.1), and §5.5 states the cost of adding one as a checkable target |
| Simulator-name branches creep back in | The §5.4 test |
| Altium file handles defeat cleanup | `Engine.close()` before cleanup, verified by test |
| Altium GUI automation loses keystrokes | Already solved in the prototype: focus verification, in-session retry, fresh-session retry round |
| Relaxing the title check removes a loud failure | Detection plus the mismatch warning keeps it visible |

# 18. Out of scope

- AC analysis. SB-FMEDA is transient-only; `parse_raw` refuses complex `.raw`.
- ngspice itself. It is the worked example that justifies the dialect/engine split
  (§5.1), not a deliverable here.
- Deriving currents from `vdiff / R`.
- Any change to how faults are planned, classified, or weighted.
