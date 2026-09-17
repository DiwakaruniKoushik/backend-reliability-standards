# Altium as a second simulator for SB-FMEDA

Status: proposed
Date: 2026-09-17

## Goal

Fault-simulation campaigns can run on Altium Designer's mixed-signal simulator as
well as LTspice. The application identifies which simulator a netlist needs and
uses it without being asked. Each path then behaves as it does today: LTspice
exactly as now, Altium as the prototype proved it.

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
elsewhere, and the interface was kept narrow — deck in, measurements out — so
that change swaps a backend rather than reworking campaign logic.

- **`SlikworksRunner.exe`** (`runner/`, `packaging/`) — a paired Windows tray app
  that long-polls for jobs, because the container cannot reach a laptop.
- **`RunnerCapabilities`** (`app/models/runner.py:52`) — what a machine advertises
  at pairing: `ltspice: bool`, `ltspiceVersion`. The version is stamped on every
  run so a coverage figure traces to the simulator build that produced it.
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

Every claim below was measured, not assumed. Reproductions are in §9.

| # | Question | Finding |
|---|---|---|
| E1 | Do Altium traces feed SB-FMEDA's measurement code? | **Yes, unchanged.** `measure_signal` and `decimate` consumed a real `.sdf`; `pp` matched the prototype's own parser exactly; `rms` 0.7068 ≈ 1/√2 for a 1 V sine. |
| E2 | Can Altium probe device currents? | **No, and silently.** `I(RR1)`, `I(CC1)`, `I(VVin)`, `@RR1[i]` and a 0 V sense source all produced no wave. Every deck reported `ok`. |
| E3 | Does the injection engine handle an Altium deck? | **No.** Title line became a phantom resistor; `.PROBE` lines stripped; `apply_fault` raised on `1µF`. |
| E4 | Does the component parser handle an Altium deck? | **No.** `NetlistParseError` — rejected at upload, loudly. |
| E5 | Can spicelib read an Altium deck at all? | **Yes**, once line 1 is a comment. Then: designators doubled (`RR`, `CC`), and `µ` mangled to `Âµ` by spicelib's encoding detection. |

E2 carries a caveat: it was tested with externally supplied `.nsx` decks. A current
probe placed on an Altium schematic may behave differently; that was not tested.

## Decisions

| Decision | Choice | Why |
|---|---|---|
| Where Altium plugs in | Campaign-level simulator protocol | Altium pays ~49 s of startup once per session. Per-deck, a 10-fault campaign costs ~8 min instead of ~100 s. |
| `parse_value` unit bug | Fix in the engine, with tests | It is wrong on the LTspice path today (§3.1). |
| Simulator choice | Project setting defaults; the file decides | The parser runs at upload, before any simulation choice exists. But a file is evidence and a setting is a memory. |
| Device currents on Altium | Refuse up front | E2. A wrong answer is worse than a missing one — the rule already stated in `rules.py:59`. |

## 1. The simulator becomes a real type

```python
class Simulator(Protocol):
    name: str                                   # "ltspice" | "altium"
    available: bool
    def version(self) -> str | None: ...
    def check_signals(self, signals) -> None:   # raises UnmeasurableSignal
    def run_campaign(self, decks: list[Deck], *, tsettle: float,
                     signals: list[MeasurementSignal], workdir: Path,
                     progress) -> dict[int, SimResult]: ...
```

`LTspiceSimulator.run_campaign` **is the existing `LocalExecutor` loop, moved
verbatim** — golden-first ordering, `GOLDEN_TIMEOUT`, the fault time budget
calibrated off the golden run, and the `.raw` size budget. Those constants are
LTspice-shaped (`raw_budget` has no Altium analogue), so they move with it.

`LocalExecutor` shrinks to a `run_campaign` call plus provenance. `AgentExecutor`
is unchanged except that its payload names the simulator.

**The guard on this move:** the existing executor tests must pass untouched. If
they need editing, the move is wrong, not the tests.

`AltiumSimulator.run_campaign` opens one Altium session, runs every deck in it,
and closes it — the prototype's proven path, including its in-session retries and
fresh-session retry round for lost keystrokes.

## 2. One injection engine, one dialect adapter

`app/engine/injection/` remains the single implementation of every failure mode.
The prototype's vendored copy (`afsp/sbfmeda/`) is **deleted**; it existed only so
the prototype could run standalone, and keeping it would invite drift.

Dialect differences are handled in front of the engine, not inside it:

- **Detection** — `detect_dialect(netlist) -> "altium" | "ltspice" | None`, keyed on
  `.options MixedSimGenerated` and `=PLOT(n)` for Altium, `.backanno` and `§` for
  LTspice.
- **Directives** — `strip_simulation_directives` removing `.PROBE` is *correct* for
  LTspice and *wrong* for Altium, where `.PROBE` is the only way to request output.
  Directive handling becomes a per-simulator `prepare()` step rather than a global one.
- **Designators** — Altium doubles the device letter (`R1` → `RR1`, `IC` → `XIC`).
  Components store the **schematic** name for display and BOM matching and the
  **netlist card** name for injection matching.
- **Values** — `µ` normalised to `u` before the value ever reaches spicelib or
  `parse_value`.

### 2.1 Defects fixed on the way

These are pre-existing and two of them affect LTspice today.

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
currently wrong.

**Both parsers mishandle the SPICE title line, in opposite directions.**

| Parser | Line 1 of an Altium deck | Today |
|---|---|---|
| `netlist_parser.py` | requires `*` or `.title` | rejects the file (E4) |
| `injection/netlist.py` | treats it as a card | invents a phantom component (E3) |

One missing concept — line 1 of a SPICE deck is the title, whatever it looks like —
causing two failures. The phantom-component half is dialect-independent: any
netlist whose first line starts with a letter is affected.

## 3. Component parser

Three targeted changes, not a rewrite (E5 showed spicelib itself is capable):

1. Prefix line 1 as a comment when it is neither `*` nor `.title`.
2. Normalise `µ` before handing content to spicelib, which otherwise detects the
   encoding wrongly and yields `1ÂµF` — unparseable by anything downstream.
3. Map doubled designators to schematic names, keeping the card name for injection.

Upload accepts `.nsx` alongside `.net`, `.cir`, `.sp`, `.txt`.

## 4. Altium as a runner capability

No new dispatch machinery — this is the capability mechanism that already exists.

- `RunnerCapabilities` gains `altium: bool` / `altiumVersion`. `ltspice` and
  `ltspiceVersion` stay, so already-paired agents keep working.
- `runner/discovery.py` gains Altium discovery beside `find_ltspice`.
- `JobRequest` gains `simulator`; `JobResult` gains `simulatorVersion`, keeping the
  `ltspiceVersion` alias for older agents.
- `_choose_runner(db, user, simulator)` only offers a job to a machine advertising
  that tool and currently online.
- **A per-machine Altium lock.** Altium is a GUI singleton driven through the
  foreground window; two concurrent Altium campaigns on one machine would fight
  over focus. LTspice has no such constraint and keeps none.

The Altium runner needs an interactive desktop session. The tray app already runs
in the user's session, so this is satisfied — but it means Altium cannot be run
from a Windows service, and that limit should be stated in the UI.

## 5. Choosing a simulator

Project setup asks which simulator the project uses. That answer is the **default**
everywhere: the preselected picker, and the expected dialect.

How a netlist is **parsed** comes from the file's own markers, because the file is
evidence and the setting is a memory. When they disagree the file wins and the
mismatch is shown, never resolved silently:

> This project is set to LTspice, but this netlist was generated by Altium.
> Parsed as Altium.

A stale setting therefore costs a visible warning, never a wrong component list in
a safety document.

`SimulationRequest.simulator: "ltspice" | "altium" | None` (`None` = auto).
Persisted in `settings.simulator` and stamped on `executedOn`, so every coverage
figure says which engine produced it.

## 6. Signals

Altium rejects `kind: "i"` in `check_signals` before a campaign starts, raising the
existing `UnmeasurableSignal` with a reason naming the limitation (E2). It must
never run and return nothing, which is what Altium does on its own.

Node voltages (`v`) and differential voltages (`vdiff`) work on both simulators.

A later option, explicitly out of scope: derive a resistor's current as
`vdiff / R`, exact for resistors only.

## 7. Artifact lifecycle

Altium matches what LTspice already does:

| Artifact | Policy |
|---|---|
| Fault decks (`.net` / `.nsx`) | temp directory, removed in a `finally` when the campaign ends |
| Raw output (`.raw` / `.sdf`) | removed with that directory |
| Decimated waves | persisted to `fault_simulation_waves`, removed only with the document |

The reason is already written in `runner/jobrunner.py`: the decks are someone's
circuit and have no reason to outlive the campaign.

**Altium-specific:** Altium holds `.nsx` and `.sdf` open, so cleanup must follow
session close and tolerate retry. That the session close actually frees the handles
must be verified, not assumed.

## 8. Waveform chart

The prototype's chart is better than the current one, and the improvement applies
to **both** simulators — it is a chart upgrade, not an Altium feature.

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

## 9. Observed output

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
v_b.sdf -> ['time', 'v(mid)']      # .PROBE {@RR1[i]}   dropped
v_c.sdf -> ['time', 'v(mid)']      # .PROBE {I(VVsense)} dropped
```

Both decks reported `ok`.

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

## 10. Testing

- **Regression guard on §1:** existing executor tests pass unedited.
- **`parse_value`:** unit tests over `100n`, `100nF`, `1uF`, `10mH`, `4.7kOhm`,
  `1Meg`, `1MegOhm`, both micro code points.
- **Title line:** both parsers, Altium and LTspice decks, no phantom component and
  no rejection.
- **Dialect detection:** every example deck in both dialects.
- **Altium signal refusal:** a current signal raises before any session opens.
- **Cleanup:** after a campaign, the work directory is gone — asserted on Altium,
  where file handles make it able to fail.
- **End-to-end:** one Altium campaign through the real service, verdicts equal to
  the prototype's verified results for the same circuit.

## 11. Risks

| Risk | Mitigation |
|---|---|
| Moving budget logic out of `LocalExecutor` changes campaign behaviour | Existing tests must pass unedited |
| `parse_value` fix changes saved LTspice results | True and intended; they are wrong today. Call it out in release notes |
| Altium file handles defeat cleanup | Verified by test, not assumed |
| Altium GUI automation loses keystrokes | Already solved in the prototype: focus verification, in-session retry, fresh-session retry round |
| Relaxing the title check removes a loud failure | Detection plus the mismatch warning keeps it visible |

## 12. Out of scope

- AC analysis. SB-FMEDA is transient-only; `parse_raw` refuses complex `.raw`.
- Deriving currents from `vdiff / R`.
- Any change to how faults are planned, classified, or weighted.
