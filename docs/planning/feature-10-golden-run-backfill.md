# Feature 10 — Operating-point backfill from the golden run

**Status:** 🟢 Implemented (backend + frontend), verified against real LTspice and real Altium Designer runs on a scratch document.
_Started 2026-09-29 · Last updated 2026-09-30_

**Plan:** [`docs/superpowers/plans/2026-09-29-golden-run-backfill.md`](../superpowers/plans/2026-09-29-golden-run-backfill.md)
**Follows:** feature 9. Its step order runs the fault simulation before Acceleration: Base → [Mapping] → Failure modes → Fault simulation → Acceleration factors → Effects & measures → FMEDA → Metrics.
**Origin:** feature 6 §5G and Q28–Q33.

## 1. Intent (what was asked)
The user, 2026-09-29:
- "the only fields missing in the acceleration factors are the golden run backfill and user input fields like temp of component and all."
- "make a list of all the backfill fields, and what do we need from the golden run depending on the component type, see how can we get that information, like what all additions should we make for the netlist to gather those details?"
- "We dont need high sampling like we do for the graph right?"
- "So we now can draft the plan for this backfill deature then? Draft it."

Decisions the user made (2026-09-29):
- voltage stress uses the **peak |U|**;
- R_th (and θ_br) are **user input only**;
- IC power for θ_j is **in v1 for inline subcircuits**.
Q2 and Q6–Q9 take the recommendations given in chat, which the user did not change.

On Q5 the user asked "this everything works both on LT spice and altium right?" and chose **"Add Altium to feature 10"** (2026-09-29). The Altium side is verified in §2 and specified in D7.

**Success:** after one fault-free (golden) run, the Acceleration step already holds each part's operating voltage, LED current and dissipated power, tagged `Golden run`. With the ambient temperature and each part's R_th entered by the user, the part temperature θ₂ / θ_j is derived. The user's own entries are never overwritten.

## 2. As-is (verified in code and against LTspice 26.0.2, 2026-09-29)
**The four classes of operating input**, from `app/models/failure_rate.py`, `app/engine/families/*`, `stages/operating/sn29500.py`, `stress_models.yaml`, `lib/acceleration/*Adapter.ts`:

| Class | What | Source |
|---|---|---|
| A — operating point | V, I, P of the part | the golden run |
| B — the part's temperature | θ₂ / θ_j | θ_U + P·R_th. SN 29500-3 and -4 §4.2; for SN resistors Δθ = (θ_max − θ_br)·P/P_max |
| C — ratings | U_max / U_rat, P_rat, I_rat, rated temperature | BOM part data (F8); R_th is not a BOM field |
| D — mission / judgement | ambient θ_U, W / θ₀, quality grade, drift, relay S and load type | the user |

**θ methods already exist on both norms.** `collapse_theta_op` (`app/standards/inputs.py:14`) serves IEC 61709 **and** SN 29500 (`providers.py:194`). It supports:
- `direct`;
- `computed`: θ_amb + P·R_th;
- `delta_t`;
- `resistor_computed`: IEC eq. 27, θ_amb + (θ_max − 40)·P/P_rat.

SN's resistor form with its own knee θ_br is missing.

**The campaign today:**
- **Decks:** deck 0 is the golden run, then one deck per fault.
- **Measurement:** only the user's detection signals (`v` / `vdiff` / `i`) are measured. Each is reduced to `dc` / `rms` / `pp` in Python on the full `.raw` over `t ≥ tsettle` (`ltspice.py` `measure_signal`).
- **Deck edits:** `prepare_deck` appends only `.save` and `.end`. The deck's `.tran` passes through untouched.
- **The runner** receives the whole campaign as one job (`AgentExecutor`) and returns scalars plus waves already decimated for the charts (about 2 000 buckets). The measures are computed before decimation.
- **Parts:** `build_inventory` gives each part's designator, card letter and ordered nodes. `subckt_pin_names` reads an inline `.subckt`'s pin names.

**LTspice check (2026-09-29, throwaway circuit in the session scratchpad):**
- `.save` of `I(R1) I(C1) I(D1) Ic(Q1) Ib(Q1) Ie(Q1) Id(M1)` works.
- The signs are "current into the terminal".
- The power checks out:
  - P_R1 = avg((V(vcc) − V(c))·I(R1));
  - P_Q1 = avg(V(c)·Ic + V(b)·Ib);
  - P_M1 = avg(V_DS·Id).
- **A subcircuit pin current cannot be `.save`d by name.** `Ix(XU1:VCC)`, `Ix(U1:VCC)`, `Ix(XU1:*)` and the lower-case forms all yield nothing. LTspice writes `Ix(xu1:vcc)` only when the deck has **no** `.save` line, which means save-all. With that, Σ V_pin·Ix(pin) = 0.144 W for a 12 V / 1 kΩ load, exactly as expected, and Σ Ix = 0.

**Altium check (2026-09-29, Altium Designer at `C:\Program Files\Altium\ADDevelop\X2.exe`, three single-deck runs through `AltiumDriver` / `simulate_batch`):**
- These `.PLOT` expressions return waves:

  | `.PLOT` expression | Wave in the `.sdf` |
  |---|---|
  | `V(VCC)` | `v(vcc)` |
  | `i(R1)` | `i(r1)` |
  | `Q1[ic]`, `Q1[ib]` | `ic(q1)`, `ib(q1)` |
  | `M1[id]` | `id(m1)` |
  | `D1[id]` (`i(D1)` gives nothing) | `id(d1)` = 5.65 mA, equal to the series `i(R4)` |
  | `R1[p]`, `Q1[p]`, `M1[p]`, `D1[p]`, `C1[p]` | `p(r1)`, `p(q1)`, `p(m1)`, `p(d1)`, `p(c1)` |

  Every expression uses the **schematic** designator (the card lines read `RR1`, `QQ1`, …).
- **Altium computes device power itself.** Its numbers match LTspice's Σ V·I: D1 3.954 mW against 3.955 mW; M1 40.88 mW against 40.88 mW.
- **Nothing is exposed for a subcircuit instance.** `U1[p]`, `XU1[p]`, `U1[vcc]`, `U1[1]`, `i(U1:VCC)`, `XU1[vcc]` and internal names (`U1:RL[p]`, `XU1.RL[p]`, `XU1_RL[p]`, `RL_XU1[p]`, …) all yield no wave. So IC power cannot be measured on Altium.
- A deck with unknown `.PLOT` expressions still runs; they are simply absent from the `.sdf`.
- **The plan's own probes and reducer, run end to end on both simulators** (throwaway copy, 2026-09-29), gave the expected numbers:
  - LTspice: R1 89.6 mW, Q1 14.5 mW, M1 40.9 mW, IC 0.144 W at 12 V supply;
  - Altium: R1 124.6 mW, Q1 9.43 mW, M1 40.9 mW, D1 5.65 mA, U1 supply 12 V with no power (the Altium fixture biases Q1 with a resistor rather than a sine source);
  - Q1 on LTspice: U_CE averages 3.3 V but peaks at 9.9 V, which is why the peak is used (Q1).

## 3. Decisions
| # | Decision | Why |
|---|---|---|
| D1 | **What is backfilled:**<br>- the part's stress voltage **U_op**;<br>- the LED forward current **I_op**;<br>- the dissipated power **P_op**.<br>θ₂ / θ_j is **derived** from the user's ambient θ_U and R_th (or θ_br) plus the golden P, never measured. Class D stays with the user. | The simulation produces only class A (§2). |
| D2 | **The operating-point probes are built on the server from the netlist inventory, by card letter:**<br>- two-terminal R / C / L / D: `V(n1)`, `V(n2)`, `I(card)`;<br>- BJT `Q`: c / b / e with `Ic`, `Ib`;<br>- MOSFET `M` and JFET `J`: d / g / s with `Id`;<br>- subcircuit `X`: every pin voltage, plus pin currents when the `.subckt` is inline.<br>Sources and other letters are skipped. Node `0` is 0 V.<br>The **names** come from the dialect (`Dialect.op_point_names`). Each probe carries the output requests to write into the deck and the wave names to read back:<br>- LTspice: `.save I(R1) Ic(Q1) Id(M1) Ix(xu1:pin)`; power is computed as Σ v·i;<br>- Altium: `.PLOT {i(R1)} {Q1[ic]} {Q1[ib]} {M1[id]} {R1[p]}` against the schematic designator, read back as `i(r1)`, `ic(q1)`, `id(m1)`, `p(r1)`. A diode's current is `D1[id]` → `id(d1)`, because Altium writes no `i(D1)`. Its native device power is used; subcircuits get voltages only (§2). | The inventory already knows every part's nodes. No type knowledge is needed to measure, so measurement stays generic, and each simulator's own names stay inside its dialect. |
| D3 | **Measured on the golden deck only.** Deck 0 `.save`s exactly the probe vectors plus the detection signals. When any subcircuit probe needs pin currents, deck 0 has **no `.save` line** (save-all), because LTspice cannot `.save` a pin current (§2). Fault decks are unchanged. The circuit and its `.tran` are never modified: no B-sources, `.op` or `.meas`. | Keeps fault decks small and the circuit exactly as the user drew it. |
| D4 | **The reduction is shared Python, `app/services/simulators/op_point.py`,** on the full-resolution data over `t ≥ tsettle`.<br>- Per voltage pair: `avg`, `peak` (max \|·\|) and `rms`.<br>- Per current: `avg` and `rms`.<br>- `p` = the average of the simulator's own power wave when the probe has one (Altium `p(x)`); otherwise the average of Σ vₖ·iₖ, taken before averaging.<br>Result per part: `{kind, q: {name: value}, pair?, pairBy?, notes[]}`. | The same arithmetic as the detection measures. avg(v)·avg(i) is wrong for anything that switches. |
| D5 | **IC supply pair:**<br>- by pin names from an inline `.subckt`: positive `VCC, VDD, V+, VS+, VCC1, AVDD, DVDD, VIN, IN, VBAT`; negative `GND, VSS, VEE, V-, VS-, AGND, DGND, 0`;<br>- otherwise the pins with the highest and lowest average voltage, recorded as `pairBy: "extremes"` and shown as "check". | User-approved recommendation (Q2). |
| D6 | **Runner protocol:**<br>- `JobRequest.opPoint` carries the probes (deck 0 only), and `DeckResult.opPoint` returns the per-part results, with no waves for probe vectors;<br>- `RUNNER_VERSION` becomes `1.2.0`;<br>- an older runner ignores `opPoint`, and the run then records `opPointStatus: "runner_outdated"` with an update message. | Only scalars cross the wire (§6). Additive keys keep old runners working. |
| D7 | **Both LTspice and Altium in v1.** An engine declares `EngineCapabilities.op_point`, and both engines set it.<br>- The Altium engine adds the probe requests to deck 0 only (through the dialect's `.PLOT` mechanism) and reduces its `.sdf` waves with the same `reduce_op_point`.<br>- On Altium an IC gets its supply voltage but no power; the run notes "IC power is not available from Altium" and θ_j stays manual for ICs.<br>- A simulator without the capability records `opPointStatus: "unsupported_simulator"`.<br>- **Sequencing:** the Altium engine change is built only after the user's uncommitted Altium work (`altium/engine.py`, `tests/test_altium_engine.py`, runner 1.1.2) is committed, and on top of it. | User: "Add Altium to feature 10". Verified in §2: Altium exposes voltages, two-terminal and transistor currents and device power, but nothing for subcircuits. Stacking on the user's pending Altium work avoids conflicting edits. |
| D8 | **"Golden run only"** is `SimulationRequest.golden_only`. It runs deck 0 alone: no faults, no detection signals required, no coverage. Every normal campaign also collects the operating point on its deck 0. | The backfill must not require choosing faults or measures first (§5G). |
| D9 | **Stored on the run:** `opPoint` (per designator), `opPointStatus` (`ok` / `runner_outdated` / `unsupported_simulator` / `none`) and `opPointWarnings`. | The run is the evidence; the numbers are traceable to it. |
| D10 | **A new envelope field `operatingPoint` on each component,** like feature 8's `partData`:<br>- `{field: {value, source: "golden" \| "user", runId?, stat?, evidence}}`;<br>- golden fields: `uOp` (V), `iOp` (A), `pOp` (W);<br>- user fields: `thetaAmb` (°C), `rTh` (K/W), `thetaBr` (°C);<br>- patched through `PATCH /components/{id}` (`operatingPoint`), where a value becomes source `user`. | Outside `request`, so no compute drops it. Provenance per field (Q7). |
| D11 | **When a run finishes with `opPointStatus: ok`, the server applies it to every matched row:**<br>- golden fields are replaced; `user` fields are never touched;<br>- rows are matched by `name == RefDes` (Altium card names via the dialect, as the fault plan does);<br>- BOM rows missing from the netlist get nothing and are listed in the run's `opPointWarnings`.<br>`POST /reliability-standards/{id}/backfill {runId?}` re-applies the latest or a chosen run. | Q6, Q7. |
| D12 | **Which measured quantity fills which field** (`backfill_policy.py`), by the row's IEC 61709 pivot class (`request.component`):<br>- **`uOp`:**<br>&nbsp;&nbsp;- capacitor: `u.peak`;<br>&nbsp;&nbsp;- transistor, and an opto_receiver phototransistor: `uce.peak` / `uds.peak`;<br>&nbsp;&nbsp;- analog regulator subtypes: `supply.peak`;<br>&nbsp;&nbsp;- analog, logic, memory, microprocessor, asic*, analog_hf: `supply.avg`;<br>&nbsp;&nbsp;- lamp: `u.rms`.<br>- **`iOp`:** opto_emitter led / ired / display_led: `i.avg`.<br>- **`pOp`:** every probe with `p`.<br>A card kind that does not fit the class (for example a capacitor row on an `X` card) fills nothing, with a note. | User: peak for voltage stress (Q1); averages for supply, current and power; rms for lamps. |
| D13 | **A new θ method `derating`** `{theta_amb, theta_max, theta_br, p_op, p_rat}` → θ = θ_amb + (θ_max − θ_br)·P_op/P_rat, added to `collapse_theta_op` and the models. IEC keeps `resistor_computed` (its fixed 40 °C). | SN 29500-4 §4.2's resistor formula uses the datasheet's own derating knee θ_br. |
| D14 | **The Acceleration adapters default from `operatingPoint`,** as feature 8's partData does:<br>- a `golden` field is the form's value, tagged **Golden run**, even when an older value is saved;<br>- the row then reads "changed since compute" with a note "updated from the golden run (was …)";<br>- a `user` field or a typed edit wins; a save sends an `operatingPoint` override patch;<br>- **θ:** with `thetaAmb` present the form derives θ:<br>&nbsp;&nbsp;- SN: `computed` (P·R_th), or `derating` for resistors with θ_br;<br>&nbsp;&nbsp;- IEC: `computed` / `resistor_computed` / `delta_t` with ΔT = P·R_th;<br>&nbsp;&nbsp;- without R_th (or θ_br): `direct` θ = θ_U, with a visible "ambient used — add R_th for self-heating" note. | Re-runs refresh the inputs the user did not type (Q7). The golden values reach the compute. |
| D15 | **Bulk edit in Table (all)** gains ambient **θ_U** and **R_th**, which set the user fields on the ticked rows. Selecting all gives a document-wide ambient. | Q9: once per document, per-row override. |
| D16 | **UI:**<br>- **Fault simulation:** a *Golden run only* button and one summary line: "Operating point: N parts measured · M BOM parts not in the netlist · K ICs with power", plus the outdated-runner or Altium message.<br>- **Acceleration:** a header line naming the golden run applied, with a *Re-apply* button.<br>- The "golden run · planned" badges are replaced by the real `Golden run` tag.<br>- The page refreshes the components when a run finishes. | The user must see where each number came from. |
| D17 | **One golden run per document**; the latest applied run wins. | Q8. |
| D18 | **Testing:**<br>- unit tests for the probes, the reducer (synthetic arrays), the policy, the writer (user fields kept), `derating`, the runner protocol and the golden-only path;<br>- an **LTspice integration test**, skipped without LTspice, on a committed fixture netlist, asserting the §2 numbers;<br>- frontend adapter tests plus tsc and eslint;<br>- a live check on a scratch document "F10 golden e2e" with the fixture netlist and a matching BOM, deleted afterwards;<br>- a Chrome check if the servers are up. | As features 8 and 9. |

## 4. Field reference: what each type gets
| Type | U_op (D12) | P_op | Derived θ | Also needs |
|---|---|---|---|---|
| Fixed capacitor | peak \|U\| across | avg v·i (≈ 0 unless ESR is modelled) | θ_U + P·R_th (usually θ_U) | U_max / U_rat (F8) |
| Resistor, network | – | avg v·i | SN `derating` (θ_max, θ_br, P_rat) or `computed` (R_th); IEC `resistor_computed` | P_rat, θ_max (F8), θ_br or R_th (user) |
| Inductor, transformer | – | avg v·i | `delta_t` = P·R_th, else θ_U | R_th (user) |
| Diode (all kinds) | – | avg V_AK·I_A | `computed` | R_th (user) |
| BJT | peak \|U_CE\| | avg (V_CE·I_C + V_BE·I_B) | `computed` | U_CE0,max (F8 AI), R_th |
| MOSFET, JFET | peak \|U_DS\| | avg V_DS·I_D | `computed` | U_DS,max, R_th |
| CMOS-B / digital IC | avg supply (absolute U) | Σ V·I (inline subckt, LTspice only) | `computed` | R_th |
| Analog IC | avg supply | Σ V·I (inline subckt, LTspice only) | `computed` | max supply (F8 AI), R_th |
| Regulator | peak input − gnd | Σ V·I (inline subckt, LTspice only) | `computed` | max input (F8 AI), R_th |
| LED, IRED (IEC) | I_op = avg I_F | avg v·i | `computed` | I_rat (F8), R_th |
| Phototransistor (IEC) | peak \|U_CE\| | avg | `computed` | U_rat |
| Lamp (IEC) | rms U | – | – | U_rat |
| Relay, switch, connector, fuse, crystal, battery | – | – | – | ratings and mission only |

## 5. Architecture
**Backend:**
- `app/standards/inputs.py`, `app/models/failure_rate.py`: the `derating` θ method (D13).
- `app/models/operating_point.py`, new:
  - `OpProbe` and `OpResult`;
  - `OP_FIELD_KEYS`, `GOLDEN_KEYS`, `USER_KEYS`;
  - `apply_op_patch` and `merge_golden`.
- `app/services/operating_point/probes.py`, new: `build_probes(netlist, dialect) -> (probes, needs_save_all)` (D2, D3, D5).
- `app/services/simulators/base.py` (`Dialect.op_point_names`) and the two dialects, `dialects/ltspice_dialect.py` and `dialects/altium_dialect.py`: the per-simulator request and wave names (D2).
- `app/services/simulators/op_point.py`, new: `probe_vectors(probes)` and `reduce_op_point(x, data, probes, tsettle)` (D4).
- `app/services/simulators/ltspice.py`: `supports_op_point`; `prepare_deck(..., extra=, save_all=)`; `run_deck(..., op_point=)`.
- `per_deck.py`, `executors.py`, `base.py` (`SimResult.op_point`, `EngineCapabilities.op_point`), `runner/jobrunner.py`, `app/models/runner.py`, `runner/__init__.py` (`1.2.0`): D6, D7.
- `app/services/simulators/altium/engine.py`: deck 0 requests the probes, and `_measure` reduces them. Built after the user's pending Altium commit (D7).
- `app/models/fault_simulation.py` (`golden_only`, run fields), `app/services/fault_simulation_service.py`, `app/api/v1/fault_simulation.py`: D8, D9, D11.
- `app/services/backfill_policy.py` and `app/services/backfill_service.py`, new: D11, D12.
- `app/api/v1/backfill.py`, new: `POST .../backfill`.
- Component model, repo and the `PATCH` body: `operatingPoint` (D10).

**Frontend:**
- Types and API: `OpField`, `operatingPoint`, `backfill`, `goldenOnly`, and the run's `opPoint*` fields.
- `lib/acceleration/operatingPoint.ts`, new: read helpers and `opOverridePatch`.
- `specAdapter.ts` / `iecAdapter.ts`: defaults, tags and θ derivation (D14); `bulk.ts` / `types.ts`: `thetaAmb` and `rTh` bulk fields (D15).
- `SpecSectionInputs.tsx` / `IecSectionInputs.tsx`, `AccelerationStep.tsx`, `Phase4Simulation.tsx` (minimal) and the page: D16.

## 6. Sampling ("we don't need high sampling like the graph, right?")
Right:
- **The graph doesn't matter.** Its ~2 000-bucket decimation happens after measuring, for display.
- **Measurements use every simulator point.** The backfill needs no waveform: only 2–6 numbers per part cross the wire.
- **What sets the accuracy** is the deck's own `.tran` maximum timestep (for peaks) and the settled window (averages over whole cycles).
- **No extra simulation time.** The only additions are one `.save` list (or save-all) on the golden deck.

## 7. Out of scope
- Inductor winding temperature from I²·R_DC.
- Capacitor ripple self-heating.
- Datasheet PDF parsing.
- One golden run per mission mode (π_W).
- IC (subcircuit) power on Altium: Altium exposes nothing for a subcircuit instance (§2).
- R_th from the BOM or AI.

## 8. Verification (2026-09-30)
Built task-by-task with subagent-driven SDD (`.superpowers/sdd/2026-09-29-golden-run-backfill/`), each task's own RED/GREEN tests plus a review pass; see `progress.md` in that folder for the full ledger of rulings (G-R1..G-R6) and per-task review findings.

**Backend** (`backend-reliability-standards`, branch `feature/golden-backfill`, stacked on feature 9 at `64fd601`): 11 commits, `3540fa4`..`43ec52a` --
`3540fa4` derating θ method, `664fbf9` probe builder, `b084340` op_point reducer, `6a1325f`+`c48309b` LTspice measurement (probe/parse split fix), `38a8faa` runner protocol 1.2.0, `3199054`+`752dd83` golden-only campaigns + op_point_status fix, `a2cb9e6`+`37a40bc` backfill apply + stuck-run guard, `43ec52a` Altium measurement (Task 4A, after the user's Altium commit landed). Plus this task's docs + fixture commit.
14 new/changed test files, ~1020 lines. Full suite: `4088 passed, 41 skipped, 14 failed` -- the 14 failures are exactly the pre-existing baseline in `global-constraints.md` (taxonomy-count tests unrelated to this feature); no new failures.

**Frontend** (`slikworks-frontend`, branch `feature/golden-backfill`, stacked on feature 9 at `1a59e23`): 5 commits, `ef33e08`..`6913099` --
`ef33e08` operating-point types/API/read helpers, `8ce4eee` Acceleration defaults from the golden run + derived θ, `e16b2ba` keep hand-typed θ inputs / save comparison, `c9745f6` golden-run values in Acceleration UI + golden-only runs in the simulation step, `6913099` review fix round (not-found wording, `opPointSummary` extracted to a tested module, SN θ_U clear-to-direct). `npm run test:unit`: 109/109 passing. `npx tsc --noEmit`: clean.

**Live check, LTspice** (2026-09-30, scratch document "F10 golden e2e", deleted after): imported `tests/fixtures/op_point_demo_bom.csv` then `tests/fixtures/op_point_demo.net` through the real API (Supabase auth overridden), ran a real local LTspice `goldenOnly: true` campaign end to end. Result: `opPointStatus: "ok"`; backfilled onto the components -- R1 pOp 0.0897 W, U1 (`XU1`) uOp 12.0 V / pOp 0.144 W, C1 uOp 12.0 V (after classifying C1 in the Base step, as the real step order requires, so its IEC 61709 pivot exists for the U_op policy). A follow-up PATCH of C1's ambient (40 °C) and R_th (5 K/W) onto R1's `theta_op` (`method: "computed"`) recomputed with `theta_op_method: "computed"` in one call, confirming the golden P_op feeds the θ derivation end to end.

**Live check, Altium** (2026-09-30, second scratch document, deleted after): same flow with `tests/fixtures/altium/op_point_demo.nsx` (accepted directly by `parse-netlist` -- `.nsx` is a registered dialect extension, not a GUI file pick). Altium Designer opened on the desktop and ran the golden deck. Result: `opPointStatus: "ok"`, matching the Task 4A numbers exactly -- R1 pOp 0.1246 W, U1 supply 12.0 V with **no** pOp (Altium exposes no subcircuit power, per D7/§2) and a note "IC power not measured: this simulator or netlist gives no pin currents", C1 uOp 12.0 V.

**Chrome check:** skipped. No dev servers were running for either the frontend or a reliability-standards backend at verification time, and per the controller's instruction they were not started for this task.
