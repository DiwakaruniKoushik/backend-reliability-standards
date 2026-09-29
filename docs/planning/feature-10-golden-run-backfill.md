# Feature 10 — Operating-point backfill from the golden run

**Status:** 🔍 Investigation (2026-09-29). Questions in §7 are to be settled before a spec and plan.
_Started 2026-09-29 · Last updated 2026-09-29 (Q1, Q3, Q4 decided)_

**Follows:** feature 9 (failure modes from the type; the fault simulation now runs before Acceleration). **Origin:** feature 6 §5G and Q28–Q33.

## 1. Intent (what was asked)
The user, 2026-09-29:
- "the only fields missing in the acceleration factors are the golden run backfill and user input fields like temp of component and all."
- "make a list of all the backfill fields, and what do we need from the golden run depending on the component type, see how can we get that information, like what all additions should we make for the netlist to gather those details?"
- "We dont need high sampling like we do for the graph right?"

## 2. Which inputs a simulation can give, and which it cannot
The engine's operating inputs fall into four classes (source: `app/models/failure_rate.py`, `app/engine/families/*`, `app/engine/stages/operating/sn29500.py`, `stress_models.yaml`, `lib/acceleration/*Adapter.ts`):

| Class | What | Source |
|---|---|---|
| A — operating point | voltage across or at the part, current through it, power it dissipates | **golden run (this feature)** |
| B — the part's own temperature | θ₂ / θ_j: body, surface, winding or junction | derived: θ_U + self-heating. SN 29500-4 §4.2 and SN 29500-3 §4.2 both give θ₂ = θ_U + Δθ, with Δθ = P·R_th |
| C — ratings | U_max / U_rat, P_rat, I_rat, rated temperature, θ_max, R_th | BOM part data (feature 8), datasheet |
| D — mission / judgement | ambient θ_U, W and θ₀ (π_W), quality grade, drift sensitivity, relay switching rate S and load type, environment | the user |

A circuit simulation produces only class A. With the part's R_th (class C) and the ambient temperature (class D), class A also yields class B.

## 3. What each component type needs from the golden run
| Type | SN 29500 input | IEC 61709 input | Golden-run quantity (terminals) | Statistic (proposed, Q1) | Also needs |
|---|---|---|---|---|---|
| Fixed capacitor (ceramic, film, Al / Ta elco) | U / U_max (π_U, eq. 4.4) | U_op / U_rat (π_U) | U = V(a) − V(b) | **peak \|U\|** (DC + ripple) | U_max / U_rat (BOM, F8) |
| Resistor, resistor network | θ₂ via §4.2: Δθ = P·R_th = (θ_max − θ_br)·P/P_max | θ_op via "resistor_computed" (eq. 27): θ_amb + (θ_max − 40)·P_op/P_rat | P = avg(V·I) | average | P_max / P_rat (BOM), θ_max (BOM rated temp), θ_br (datasheet knee, Q4) |
| Inductor, transformer | θ₂ = winding temperature | θ_op (Δt method) | I_rms (copper loss I²·R_DC) | rms | R_DC and R_th: not in v1 → ambient, with a warning |
| Diode (signal, rectifier, Zener, TVS, Schottky) | θ_j,2 = θ_U + P·R_th (no π_U) | θ_op "computed": θ_amb + P·R_th (no π_U) | P = avg(V_AK·I_A) | average | R_th (Q4) |
| BJT | U / U_max (U = U_CE); θ_j from P | U_op / U_rat (U_CE); θ_op "computed" | U_CE = V(c) − V(e); P = avg(V_CE·I_C + V_BE·I_B) | peak \|U_CE\|; P average | U_CE0,max (F8, AI from MPN), R_th |
| MOSFET, JFET | as BJT with U_DS | as BJT with U_DS | U_DS = V(d) − V(s); P = avg(V_DS·I_D) | peak; average | U_DS,max, R_th |
| Digital IC, CMOS B family | U absolute (supply) | U_op absolute (CMOS, U_ref 5 V) | U = V(supply) − V(ground) pins | average | supply-pin identification (Q2) |
| Analog IC (op-amp, comparator, monitor) | U / U_max (U = total supply V+ − V−) | U_op / U_rat (0.7) | U = V(V+) − V(V−) | average | U_max supply rating (F8, AI) |
| Voltage regulator | U / U_max (U = input) | U_op / U_rat | U = V(in) − V(gnd) | peak | max input (F8, AI) |
| Any IC, for θ_j | θ_j,2 = θ_U + P·R_th (Part 2) | θ_op "computed" | P = Σ V_pin·I_pin | average | pin currents need pin names (Q3); R_th |
| LED, IRED | – (not in SN) | I_op / I_rat (π_I) | I_F through the LED | average | I_rat (F8 `ledCurrent`) |
| Phototransistor | – | U_op / U_rat | U_CE | peak | U_rat |
| Lamp | – | U_op / U_rat | U across the lamp | **rms** | U_rat |
| Relay, switch, connector, fuse, crystal, battery | nothing | nothing (ratings + mission only) | – | – | – |

So the golden run supplies three kinds of number: a **voltage between two terminals**, a **current through a part**, and a **power** (the average of the instantaneous v·i).

## 4. How the golden run gets them (verified in code, 2026-09-29)
**Today's pipeline** (`app/services/fault_simulation_service.py`, `app/services/simulators/ltspice.py`, `runner/`):
- **The decks:** deck 0 is the unfaulted netlist (the golden run); decks 1..N are faults.
- **What is measured:** only the user-selected detection signals (`v`, `vdiff`, `i`), each reduced to `dc` (time-weighted average), `rms` and `pp`. The reduction happens in Python on the full-resolution `.raw` over the settled window `tsettle` (`measure_signal`, `ltspice.py:299`).
- **Deck edits:** `prepare_deck` appends only `.save <vectors>` and `.end`. The user's own `.tran` is passed through verbatim. `.op` and `.meas` are stripped from the stored netlist.
- **The runner:** it gets the whole campaign as one job and returns per-deck scalars plus waves already decimated to about 2 000 buckets (`WAVE_BUCKETS`) for the charts. The measures are computed **before** decimation.
- **Parts:** the netlist inventory (`build_inventory`) knows every top-level part's designator, card letter (R/C/L/D/Q/M/J/X…) and ordered nodes. `subckt_pin_names` reads the pin names of an inline `.subckt`. Nothing maps an IC's pins to supply or ground (only a name hint list, `_RAIL_HINTS`).
- **What does not exist yet:** per-part power, `.meas`, `.op` and log parsing.

**The additions needed.** Nothing in the circuit changes: no B-sources, no `.op`, no `.meas`, and the user's `.tran` stays as it is.
1. **An operating-point signal set per part**, built from the inventory:

   | Part | Terminal voltages | Currents |
   |---|---|---|
   | Two-terminal R / C / L / D | `V(n1)`, `V(n2)` | `I(X)` |
   | BJT | `V(c)`, `V(b)`, `V(e)` | `Ic(Q)`, `Ib(Q)` |
   | MOSFET, JFET | `V(d)`, `V(g)`, `V(s)` | `Id(M)` |
   | Subcircuit | every pin voltage | `Ix(U:pin)` only when pin names are known |
2. **`.save` those vectors, on the golden deck only.** The fault decks keep saving just the detection signals, so their `.raw` files stay small.
3. **New derived quantities, computed in the same Python reduction** (shared by LTspice and Altium):
   - the voltage difference: average, peak |·| and rms;
   - the current: average and rms;
   - the **power**: the average of v(t)·i(t). It must be multiplied before averaging, because avg(v)·avg(i) is wrong for anything that switches.
4. **No waves for these signals.** The runner returns only the scalars, about 2 to 6 numbers per part. Today it returns decimated waves for every saved signal; with about 3 vectors × 300 parts that would be about 900 traces × 4 000 points, too heavy for the payload.
5. **Back on the server,** join the scalars to BOM rows by `name == RefDes` (the Altium card-name mapping as in `fault_plan_service`). Write them into the Acceleration inputs with provenance `golden` (Q7).

Items 2 to 4 change the runner job and its result contract (`app/models/runner.py`, `runner/jobrunner.py`, `app/services/executors.py`). That means a **new runner release**. The main backend checkout has an uncommitted `RUNNER_VERSION` bump from another session (`runner/__init__.py`), so this must be coordinated with it.

## 5. Sampling ("we don't need high sampling like the graph, right?")
Right, and the two are separate:
- **The graph's resolution does not matter.** Its ~2 000-bucket decimation is applied *after* measuring, for display only. Every measure is computed on every time point the simulator produced.
- **No waveform is needed at all.** The backfill needs only scalars (averages, peaks, rms) per part, so nothing waveform-sized is stored or sent for it.
- **What sets the accuracy** is the simulator's own time step, bounded by the `.tran` maximum timestep the user's deck already carries, plus the settled window:
  - a **peak** needs the step to resolve the ripple;
  - an **average or rms** of a switching circuit should span whole cycles (window ≫ period);
  - a DC-only circuit settles within the first steps.
- **Consequence:** no extra simulation time, no denser sampling, one extra `.save` list on the golden deck.

## 6. Where the golden run executes
The golden deck already runs as deck 0 of every campaign, and feature 9 places the simulation before Acceleration. Proposal: **deck 0 carries the operating-point signal set** (§4). Add a **"golden run only"** start: a campaign with zero faults and no detection signals required. A user who only wants the backfill then doesn't have to choose faults or measures first. One mechanism, not two.

## 7. Questions to settle
- ~~**Q1. The statistic per quantity.**~~ → **Decided 2026-09-29: peak |U|** for voltage stress (user: "Peak |U|"). Averages stay for IC supply, LED current and power; lamps use rms. Original question:
  - Voltage stress (capacitors, transistors, regulators): peak |U| (conservative; it includes the ripple peak) or average? _Recommendation: peak._
  - IC supply, LED current and power: average.
  - Lamp voltage: rms.
- **Q2. IC supply pins.** Take pin names from an inline `.subckt` (VCC / VDD / V+ / VS+ against GND / VSS / VEE / V−). Otherwise use the highest minus the lowest pin average, flagged "check". _Recommendation: that order, with the user able to pick._
- ~~**Q3. IC power, for θ_j**~~ → **Decided 2026-09-29: yes, in v1, for inline subcircuits** (LTspice, pin names known). Otherwise θ_j stays manual with a note. Original question: IC power (Σ V_pin·I_pin). This needs pin names, available for inline subcircuits in LTspice. In v1, or later? _Recommendation: v1 for inline subcircuits; otherwise θ_j stays manual._
- ~~**Q4. The thermal data behind θ₂ = θ_U + P·R_th.**~~ → **Decided 2026-09-29: user input only** (user: "User input only"). R_th (and θ_br for SN resistors) are typed per part, with bulk edit. Without them, θ₂ = θ_U and a warning. No new BOM fields and no AI estimate. Original question: R_th (and θ_br for SN resistors) are not BOM fields today. Options:
  - (a) add `thermalResistance` and `deratingKnee` to part data: a BOM column, plus Claude from package and MPN, tagged `ai`;
  - (b) user-only.
  With neither, θ₂ = θ_U and a warning (as §5G proposed). _Recommendation: (a)._
- **Q5. Altium netlists.** Are device currents available through `.PROBE`? This needs verifying against a real Altium export. _Recommendation: LTspice first; Altium gets voltages only until verified._
- **Q6** (was Q31). BOM parts missing from the netlist stay manual and carry a warning. Confirm.
- **Q7** (was Q32). Each backfilled value records source `golden` and the run id. A re-run never overwrites a value the user edited. Confirm.
- **Q8** (was Q33). One golden run per document, or one per mission-profile mode (which would also feed π_W)? _Recommendation: one per document in v1._
- **Q9.** The ambient θ_U is set once per document, with a per-row override through the existing bulk edit. Confirm.

## 8. Out of scope (proposed)
- Inductor winding temperature from I²·R_DC.
- Capacitor ripple self-heating.
- Datasheet PDF parsing.
- One golden run per mission mode.
