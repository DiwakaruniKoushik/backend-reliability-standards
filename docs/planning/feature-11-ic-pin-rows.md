# Feature 11 — Failure-mode rows for each pin of an IC

**Status:** 🟢 Implemented (backend + frontend), verified against real LTspice and the PMIC Altium netlist (2026-10-01). Branch `feature/pin-rows-drift`, stacked on `feature/golden-backfill` (66461ec). Not pushed.

## 1. Intent (what was asked)

> "I am seeing only 3 failure modes for this component, but it should be 3 for each pin in this component."

The FMEDA sheet shows OP2177_1 with three rows: fixed_to_1, fixed_to_0 and open_circuit, each for the whole part. The user wants those modes for each pin.

User choices (2026-09-30):
- Signal pins get all three modes. Supply and ground pins get open circuit only.
- The per-pin rows appear in the FMEDA sheet.

## 2. As-is (verified in code, 2026-09-30)

- **The standard is part-level.** IEC 61709 Annex A Table A.1 splits an IC's λ into part-level modes: E1 is 50/50 stuck at 1 / stuck at 0; E2/E3 is 5/5/90 with open circuit (`iec61709_failuremode.py:110-119`). It names no pin.
- **The simulation already expands per pin.** `FaultPlanService._expand` runs stuck-at on each non-rail pin, and open circuit on every pin of a subcircuit with no declared pin roles (66461ec). Every pin fault carries the mode's FULL λ; plan totals de-duplicate by (component, mode).
- **The sheet folds the pins back.** `FmedaSheetService.generate` makes one row per (component, mode, system effect). A mode's pin runs become one verdict, "detected on pins 0, 1; not detected on pin 2" (66461ec).
- **Supply pins are recognised by name only.** `_RAIL_HINTS` (vcc, vdd, gnd, …) plus the document's supply net. On the PMIC netlist the op-amps' ±5 V nets are `N4` and `N5`, so OP2177_1's plan has 15 faults: its two supply pins are treated as signal pins.
- **Stuck at 1 uses the wrong supply.** It holds a pin at the ONE document supply net. For OP2177_1 with supply net `L1`, that is the 12 V battery, not the op-amp's own +5 V.
- **Narrowing a campaign double-counts λ.** An open circuit of λ 10 on XU1, narrowed to pin 0 only, gives injectable 10 + excluded 10 = 20 while the total says 10 (`FaultPlanService.restrict_to`).
- **Regenerating replaces the sheet.** It keeps no user edits (`api/v1/fmeda_sheet.py`, "Replaces any existing sheet"). The AI assesses each row with one call (`FmedaAiService.fill_rows`).
- **The frontend groups rows** by `componentId|failureMode` (`FmedaSheetPhase.tsx:285`).

## 3. Decisions

- **D1 — Which parts.** Pin rows are made exactly where the plan expands a mode per pin (D4):
  - the stuck-at modes, which Annex A tabulates only for ICs;
  - open circuit on a subcircuit instance whose mode group declares no pin roles (an IC).
  
  Resistors, capacitors, diodes, transistors and role-declaring subcircuits (thyristor, relay) keep part-level rows.
- **D2 — Which pins get which modes** (user choice). Stuck at 1 and stuck at 0 go on signal pins; open circuit goes on every pin.
- **D3 — A pin's share.** For a mode that applies to the pin set P:
  - λ_pin = λ_mode / |P|;
  - the row's FM distribution = α / |P|.
  
  The part's total is unchanged, so the SPFM and LFM denominators do not move.
- **D4 — One pin rule.** `pin_targets(mode, element, mode_group, rails)` decides P. The fault plan and the FMEDA sheet both call it, so rows and simulated faults cannot diverge.
- **D5 — λ is counted per pin in the plan.**
  - `PlannedFault` and `ExcludedFault` carry `pin` and the pin's λ share.
  - Plan totals become plain sums over faults and exclusions, de-duplicated by (component, mode, pin).
  - This removes the narrowing double count in §2.
- **D6 — Coverage per pin.**
  - Detected λ = Σ λ_pin over pins whose run detected the fault.
  - `FaultSimulationService._tally`, `coverage_service.reweight` and the sheet all use this rule. It replaces "detected if any pin is": stricter, and it matches the rows.
  - Run records carry `pin` and `pinCount`. For older runs, the pin is read from the fault label (`XU1:pin2_fixed_to_0`).
- **D7 — Supply pins from the circuit.** A net is a rail if it is any of:
  - ground (`0` or a ground name);
  - held by an independent DC voltage source (a V card with no PULSE/SIN/PWL/EXP/SFFM waveform) to a rail — applied repeatedly, so a DC source stacked on a rail also makes a rail;
  - the document's supply net;
  - an existing rail name (vcc, vdd, …).
- **D8 — Stuck at 1 means the part's own supply.** The pin is held at the highest positive DC rail among the part's own pins. If the part has no positive rail pin, the document supply net is used. If neither exists, the fault is excluded: "needs the supply net".
- **D9 — Display.**
  - `FmedaRow` gains `pin` (the index in the part's pin order, the same number as in the fault label) and `pinNet`.
  - The FMEDA page groups rows as component → mode → pin, labelled like "fixed_to_1 · pin 2 (N4)".
  - The Excel and ReqIF exports get a Pin column.
- **D10 — Pins come from the stored netlist.** The generate route loads the document's netlist import and computes the pin sets. A document with no netlist (the standards path) keeps part-level rows.
- **D11 — The Failure modes step stays part-level.** It shows the standard's split; per-pin rows are an FMEDA-sheet view.
- **D12 — Older campaigns.** A pin row with no matching pin run reads "not simulated in the last campaign". Re-running the campaign fills it. A run made before 66461ec opened only pin 0 for open circuit, so only that pin's row is filled.
  - How: a pinless `open_circuit` run maps to pin 0 when the part has pin sets.
  - The run list's coverage figure (`reweight`) has no netlist, so it cannot know the pin count of such an old run. It still credits the old run's open circuit with the mode's full λ. For a campaign made before 66461ec, the run list can therefore read higher than the sheet until the campaign is re-run. New campaigns agree.

## 4. Worked example: OP2177_1 (PMIC netlist, E2/E3, λ = 5.04 FIT)

Pins in card order (`XOP2177_1 N7 N2 N4 N5 N3`, `.SUBCKT OP2177 1 2 99 50 34`):

| Pin | Net | Role | Rail? |
|---|---|---|---|
| 0 | N7 | + input | no |
| 1 | N2 | − input | no |
| 2 | N4 | V+ (+5 V, `VV+`) | yes |
| 3 | N5 | V− (−5 V, `VV-`) | yes |
| 4 | N3 | output | no |

| Mode | α (part) | Pins | α per pin row | λ per pin row (FIT) |
|---|---|---|---|---|
| fixed_to_1 | 5% | 0, 1, 4 | 1.67% | 0.084 |
| fixed_to_0 | 5% | 0, 1, 4 | 1.67% | 0.084 |
| open_circuit | 90% | 0–4 | 18% | 0.907 |

That gives 11 mode rows (× each system effect), summing to 5.04 FIT. Stuck at 1 holds a pin at N4 (+5 V), not at the 12 V battery.

LDO_1 (`XLDO_1 L1 L2 L3 0 L1`) has rails L1 (12 V, `VV_Batt`) and 0, and signal pins 1 and 2. That gives 2 + 2 + 5 = 9 rows. Pins 0 and 4 share net L1 but are separate pins, so they get separate rows.

**Scale for the PMIC:** 15 IC mode rows become 51. Regenerating the sheet costs about 3× the AI calls for the ICs.

## 5. Architecture

**Backend**
- `app/services/pin_targets.py` (new):
  - `supply_rails(netlist_cards, supply_net) -> dict[net, volts | None]`;
  - `pin_targets(mode, element, mode_group, rails) -> list[int]`.
  - Pure functions, used by the plan and the sheet.
- `app/services/fault_plan_service.py`:
  - `_expand` delegates to `pin_targets`;
  - λ is shared per pin, and `ExcludedFault` gets a `pin`;
  - stuck at 1 takes the part's own positive rail (D8);
  - the per-(component, mode) de-duplication becomes per-(component, mode, pin).
- `app/models/fault_simulation.py`: `pin` / `pinCount` on `PlannedFault`, `ExcludedFault` and `FaultRunResult`, all optional so stored documents still load.
- `app/services/fault_simulation_service.py`: `_tally` counts per pin, and run records carry the pin.
- `app/services/coverage_service.py`: `reweight` counts per pin, with the current λ_mode / pinCount.
- `app/services/fmeda_sheet_service.py`:
  - `generate(..., pin_sets)` makes rows per pin for IC modes;
  - the verdict is keyed by (designator, mode, pin);
  - part-level behaviour is kept when `pin_sets` has no entry.
- `app/api/v1/fmeda_sheet.py`: generate and add-failure-mode load the netlist and pass the pin sets.
- `app/models/fmeda_sheet.py`: `pin`, `pinNet` on `FmedaRow`.
- `app/services/fmeda_export.py`, `app/services/reqif_export.py`: a Pin column.

**Frontend**
- `types/fmedaSheet.ts` (and `types/fmeda.ts` where the row type is shared): `pin`, `pinNet`.
- `components/reliability-standards/FmedaSheetPhase.tsx`: group key `componentId|failureMode|pin`, and a pin label in the mode header.
- `lib/fmeda/grouping.ts` (new): the grouping, moved out of `FmedaSheetPhase.tsx` and unit-tested.
- `components/fmeda/FMEDAFormSheetTab.tsx` is NOT changed. It renders the separate FMEDA module's components, not reliability-standards `FmedaRow`s (corrected 2026-10-01).

## 6. Edge cases

- **A part whose pins are all rails:** stuck-at keeps one part-level exclusion row carrying its full λ ("no input or output to hold"); open circuit still gets its per-pin rows.
- **One pin's injection fails:** that pin's row keeps its λ share and reads "not simulated: <reason>".
- **Two pins on the same net:** separate rows, since the pins are different.
- **BOM quantity:** the multiplier applies to each pin row, as it does to each mode row today.
- **An IC-group part that is not a subcircuit** (a primitive card): its stuck-at modes still get pin rows, because the plan expands them per pin. Its open circuit stays one part-level row (D1).

## 7. Out of scope

- Pin-to-pin shorts.
- Weighting pins by role or from datasheet data.
- Editing the detected rails in the UI.
- Datasheet pin numbers: pins are numbered in netlist order.

## 8. Verification

**Unit tests**
- Rails on the PMIC: 0, L1, N4, N5 are rails; N10 (held only by `VV_batt1`) is a rail; N7, N2, N3 are signal pins.
- `pin_targets` for each mode.
- λ sums per part.
- Narrowing a campaign keeps the total.
- `_tally` and `reweight` per pin.
- Sheet rows and verdicts, including runs from older campaigns.
- Export Pin column.

**Live and browser**
- The PMIC plan through the Altium dialect.
- An LTspice run of the demo IC.
- The FMEDA regenerated in the browser: OP2177_1 shows 11 mode rows summing to 5.04 FIT.

**Results (2026-10-01)**
- **Backend suite:** 14 failed (the pre-existing taxonomy baseline), 4168 passed.
- **Frontend:** unit 136/136; tsc and eslint clean.
- **PMIC netlist** (Altium dialect, document supply net L1):
  - OP2177_1 has 11 pin faults that sum to 5.04 FIT, and stuck at 1 is held at N4 (+5 V);
  - LDO_1 has 9 faults, held at L1.
- **LTspice demo campaign:**
  - each IC pin row carries its own verdict (open circuit is detected on pins 0 and 1, not on pin 2);
  - the sheet's λ total equals the plan total.
- **Reviews:** every task review was clean, and a final whole-branch review led to one fix wave (`781519f`, `d27f9c9`):
  - a stale plan could drop drift faults;
  - ReqIF IDs had changed;
  - newly injectable faults were not selected;
  - D12's pin-0 mapping was missing;
  - standards documents got pin rows.
- **Browser check:** pending. The local test servers still run `feature/golden-backfill`.
- **Real-Altium tests:** the three on this machine currently hang. The pre-branch code hangs the same way, so the Altium install is stuck, probably on a startup dialog; it is not this feature.
- **Known limit (D7 as written):** a top-level DC source used as a stimulus (e.g. `Vin in 0 2.5`) makes its net a rail. An IC input driven only by it gets no stuck-at rows.
