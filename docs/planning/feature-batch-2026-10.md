# Feature batch 2026-10: editable failure modes, parameter sweeps, source faults, IC rate overrides, uppercase import names

**Status:** Implemented on local branches feature/batch-13-17 (backend + frontend), 2026-10-19. Backend 4494 tests pass (14 pre-existing failures), live ngspice campaign test passes, frontend tsc clean + 197 unit tests. Browser end-to-end check pending the user's go.
**Started:** 2026-10-19
**Branches:** backend `feature/collaboration`, frontend `develop` (the pushed branches). All other local branches were deleted on 2026-10-19 after a full backup to `SLIKWORKS/_backup-local-branches-2026-10-19/` (git bundles of every ref and stash, uncommitted patches, untracked files).

User numbering vs repo numbering:

| User's name | Repo feature | Section |
|---|---|---|
| Feature 1: custom failure modes | 13 | [F13](#f13-editable-and-custom-failure-modes) |
| Multiple simulations per mode (drift +20/-20/+45/-45) | 14 | [F14](#f14-parameter-sweeps-several-simulations-under-one-mode) |
| Failure modes for voltage / current sources | 15 | [F15](#f15-failure-modes-for-voltage-and-current-sources) |
| Custom failure rate for ICs (override λ_ref and each factor) | 16 | [F16](#f16-manual-overrides-of-λ_ref-and-acceleration-factors) |
| Small fix: BOM names uppercase, like the netlist | 17 | [F17](#f17-uppercase-designators-on-every-import) |
| Acceleration fields from the golden run on ngspice | 18 | [F18](#f18-operating-point-from-the-golden-run-on-ngspice) |
| IEC 61508 as a second functional-safety standard | 19 | [feature-19-iec-61508.md](feature-19-iec-61508.md) |

---

## Tracker

Update this table as work lands. One line per deliverable; link the commit.

| ID | Deliverable | Repo | Status | Commit |
|---|---|---|---|---|
| F13-B1 | `modeOverrides` model + migration from `addedModes` | backend | implemented | see .superpowers ledger / git log |
| F13-B2 | Overlay applied at every compute site (create, recompute, resplit, view, plan-from-type, reuse import) | backend | implemented | see .superpowers ledger / git log |
| F13-B3 | Mode CRUD endpoints + bulk apply to same-type parts | backend | implemented | see .superpowers ledger / git log |
| F13-B4 | `simulateAs` + per-mode params through plan, run, preview, pin targets | backend | implemented | see .superpowers ledger / git log |
| F13-B5 | FMEDA rows: `failureModeKey`, in-place sync, sum warnings | backend | implemented | see .superpowers ledger / git log |
| F13-B6 | Exports, AI prompt, snapshot-relevant fields | backend | implemented | see .superpowers ledger / git log |
| F13-F1 | Failure-modes step becomes the editor | frontend | implemented | see .superpowers ledger / git log |
| F13-F2 | FMEDA "Add failure mode" reuses the editor; rows keyed by mode key | frontend | implemented | see .superpowers ledger / git log |
| F13-F3 | Simulation step shows simulate-as; snapshots capture overlay | frontend | implemented | see .superpowers ledger / git log |
| F14-B1 | Variant dimension end to end (plan, label, selection, tally, FMEDA index) | backend | implemented | see .superpowers ledger / git log |
| F14-B2 | Sweep values: campaign, part, mode levels | backend | implemented | see .superpowers ledger / git log |
| F14-F1 | Sweep editor + variant rows in simulation, FMEDA and waveform picker | frontend | implemented | see .superpowers ledger / git log |
| F15-B1 | Source mechanisms + waveform-aware injection rules (LTspice, Altium, ngspice) | backend | implemented | see .superpowers ledger / git log |
| F15-B2 | Source mode presets, in/out-of-metrics flag | backend | implemented | see .superpowers ledger / git log |
| F15-F1 | Source rows: preset modes, flag, simulation display | frontend | implemented | see .superpowers ledger / git log |
| F16-B1 | `rateOverrides` envelope field + PATCH, carried by reuse import and snapshots | backend | implemented | see .superpowers ledger / git log |
| F16-B2 | Service applies overrides at every compute (stored and stateless preview); `breakdown.overrides` audit | backend | implemented | see .superpowers ledger / git log |
| F16-B3 | Engine skips overridden factors and the inputs only they need (IC families first, see Q) | backend | implemented | see .superpowers ledger / git log |
| F16-B4 | FMEDA rows pick up a changed λ in place; Excel export marks overridden values | backend | implemented | see .superpowers ledger / git log |
| F16-F1 | Override control on the λ_ref box and on each factor accordion; inputs of an overridden factor greyed; adapter gaps honour overrides | frontend | implemented | see .superpowers ledger / git log |
| F16-F2 | Base step λ_ref override for data-book rows; drawer, table and snapshot viewer show overrides | frontend | implemented | see .superpowers ledger / git log |
| F17-B1 | Uppercase designators in the BOM and Gerber parsers and the netlist alias path; lowercase-first designators aliased | backend | implemented | see .superpowers ledger / git log |
| F18-B1 | Engine-owned op-point probe names (ngspice spellings) | backend | implemented | local, not pushed |
| F18-B2 | ngspice engine measures the golden deck's operating point, IC pins sensed, fallback without probes | backend | implemented | local, not pushed |
| F18-B3 | `op_point=True` on the ngspice engine | backend | implemented | local, not pushed |
| F18-R1 | Runner 1.4.0 rebuilt and published | runner | version bumped; build and publish waiting for the user | |
| F19-B1 | `safetyStandard` + `iec61508` inputs on the document; inputs PUT | backend | implemented | local branch feature/iec-61508, not pushed |
| F19-B2 | `failureClass` + λ_S/λ_DD/λ_DU rates, PUT/sync/provenance | backend | implemented | local branch feature/iec-61508, not pushed |
| F19-B3 | 61508 AI prompt and validation | backend | implemented | local branch feature/iec-61508, not pushed |
| F19-B4 | `iec61508.py` SIL tables, SFF metrics, typed metrics responses | backend | implemented | local branch feature/iec-61508, not pushed |
| F19-B5 | 61508 Excel columns + metrics sheet; ReqIF dangerous-only links | backend | implemented | local branch feature/iec-61508, not pushed |
| F19-F1 | Standard dropdown on create; header badge; step description | frontend | implemented | local branch feature/iec-61508, not pushed |
| F19-F2 | Column config per standard; 61508 sheet + drawer | frontend | implemented | local branch feature/iec-61508, not pushed |
| F19-F3 | 61508 metrics view, first-visit inputs modal, SIL grid | frontend | implemented | local branch feature/iec-61508, not pushed |
| F19-F4 | Snapshots route + viewer; standard-aware copy | frontend | implemented | local branch feature/iec-61508, not pushed |
| ALL-T | E2E verification (local Mongo, never the preview DB) | both | todo | |

---

## Shared as-is (verified in code on the pushed branches, 2026-10-19)

**Where modes come from**
- IEC 61709 Annex A tables in `app/engine/stages/modes/iec61709_failuremode.py`, picked from the taxonomy triple plus environment plus mode-only inputs (package type, ceramic class, nominal voltage, material).
- SN 29500 provides base and operating only; its documents take modes from IEC 61709.
- The "Custom" modes norm means no split at all.

**Existing extensions (feature 9)**
- User-added modes are stored on the component envelope as `addedModes`, and `merge_added()` re-applies them after every compute or re-split (`app/services/failure_modes_service.py`).
- A mode can be added only from the FMEDA sheet: `POST /reliability-standards/{doc}/components/{id}/failure-modes` (`app/api/v1/fmeda_sheet.py`, `add_failure_mode`).
- `GET .../available-modes` lists the standard modes the part does not have yet.
- The Failure-modes step reads `GET /reliability-standards/{doc}/failure-modes` (`ModesView`). Its only editable field is the mode-only input (`PUT /components/{id}/mode-input`).

**What cannot be done today**
- Nothing edits or deletes a mode, or edits a percentage. This holds in both the backend and the frontend.
- The percentages of a component's modes are never checked to sum to 100%. Adding a mode may push the sum over 100%.

**Simulation link**
- The recipe for a mode is looked up by its key: `recipes.mechanism(mode)` (`app/engine/injection/recipes.py`).
- 9 mode keys are injectable: `open_circuit`, `short_circuit`, `welded`, `drift`, `fixed_to_0`, `fixed_to_1`, `forward_leakage_current_drift`, `short_circuit_reverse_degradation`, `short_circuit_forward_degradation`. The other 22 standard keys carry a reason why not.
- A custom mode's key is its name, so it falls through to "unrecognised failure mode" and is excluded as `not_representable`. That message is misleading.
- The mode key is used for both identity and mechanism lookup in these places:
  - `fault_plan_service._plan_component` / `_inject_one`
  - `pin_targets.pin_targets`
  - `fault_simulation_service` (re-injection, `_tally`)
  - `api/v1/fault_simulation.py` (preview)
  - `fmeda_sheet_service._index_simulation`, including a literal `"open_circuit"` check at `:344`

**FMEDA sheet**
- Rows hold `failureMode` text and no stable mode id.
- The frontend groups rows by `componentId | failureMode | pin` (`lib/fmeda/grouping.ts`).
- `failureModeDistribution` is a generated column that a PUT cannot change.

**Snapshots**
- `slikworks-frontend/app/api/snapshots/route.ts` freezes components as `{id, name, valueModel, mappingConfirmed, order, status, request, breakdown}`.
- `addedModes`, `partData` and `operatingPoint` are not captured.

**Edge cases that drop added modes**
- `FailureModesService.view` returns `no_split` for the Custom modes norm and ignores added modes.
- No-type and not-tabulated rows show added modes only on the draft path.

**Sources**
- The netlist parser keeps V/I cards as draft rows (`SOURCE_PREFIXES`) tagged `request.source_kind = voltage|current`.
- Their λ comes from the manual path `lambda_op = lambda_ref × k` (`ManualSourceInput`).
- They have no taxonomy triple, so the modes stage records `no_component` and they get no modes. In the FMEDA sheet they become `incomplete` placeholder rows.
- Dependent sources (E/F/G/H/B) are excluded at import.

**Drift (feature 12)**
- One signed pct per drift fault: a campaign value (`driftPct`, default +50) plus per-part overrides (`driftOverrides`).
- The label carries it: `R1:drift[pct=-20]`.
- Selection, `_tally` and the FMEDA index all ignore the `[...]` suffix. As a result, two drift faults on one part that differ only by pct collapse into one.
- Sweeps were explicitly out of scope in feature 12.

**Detection (results)**
- `classify()` compares each measured signal (`v`, `vdiff`, `i`) against the golden run. It detects on:
  - a DC shift greater than `dc_delta` volts;
  - peak-to-peak or RMS outside the ratio band `amp_ratio_lo` to `amp_ratio_hi`;
  - amplitude appearing from about 0.
- Coverage is λ-weighted: detected λ / total λ, where the total includes excluded modes.

---

## F13: Editable and custom failure modes

### Intent

> "Users can have their own failure modes, and can adjust the percentages... map it to our existing failure modes for simulation, they should be able to delete our failure modes as well... all the failure modes should be changeable."

### Decisions (user, 2026-10-19)

- **D1 Scope.**
  - Edits live per component.
  - An "apply to all parts of this type in this document" action copies one component's overrides to every component with the same taxonomy triple (or the same `source_kind`, for sources).
  - An org-level library is deferred.
- **D2 Sum rule.** Saving is always allowed. The editor shows the running sum and offers "normalise to 100%". The FMEDA sheet and metrics carry a warning that names every component whose sum is not 100%. The rule is warn, never block, never auto-normalise.
- **D3 Justification.** An optional note on any change to a standard value (edit or remove). It is shown in the audit trail and in the Excel and ReqIF exports.
- **D4 Simulation params.** A mapped mode carries its own mechanism parameters, for example two drift modes on one part at +20% and -20%, or a chosen leakage resistance. Defaults come from the mechanism.
- **D4a Every document setting gets the full editor** (user, 2026-10-19: "it's to be present for all the settings of the project; if a user selects a standard, even there we should have the custom failure mode options"). Whatever standards the document was created with, the user can edit, remove and add failure modes.

  | Document setting | What the standard gives | What the user gets |
  |---|---|---|
  | Modes = IEC 61709 (any base / operating, incl. SN 29500 and IEC 62380 base) | Annex A split | Edit or remove standard modes and add custom ones (overlay) |
  | Modes = IEC 61709, type not tabulated / no type / needs mode input | No split yet | Custom modes; the standard modes join when the input is set |
  | Modes = Custom | No split | Custom modes only (the overlay is the whole list) |
  | Operating = Custom (λ_op typed) | Split from the modes standard | Same as the modes row above |
  | Manual V/I source | No split | Custom modes plus the F15 source presets |
  | Analysis = standards (no simulation) | as above | Full editor. "Simulate as" and its params are hidden; the FMEDA sheet uses the modes as normal |
  | Analysis = simulation | as above | Full editor including "Simulate as" |

  Gaps in today's code this closes:
  - **Custom modes norm.** `FailureModesService.view` returns `no_split` and drops added modes, so the Failure-modes step and draft fault planning (`effective_components.py`) never see them.
  - **Misleading tooltip.** `FailureModesStep.tsx` shows "Custom, no split" and a tooltip telling the user to create an IEC 61709 document. It is replaced with the editor and a "no standard split; add your own modes" hint.
  - **Create path.** `merge_added` runs only in `update_component`'s request path. The overlay must also apply on create, reuse import and resplit (D6).
- The document's standards stay immutable after creation, as today. Only the failure modes become editable.

### Proposed design

- **D5 Overlay model.** `addedModes` is replaced by `modeOverrides: list[ModeOverride]` on the component envelope. Each entry has one of three kinds:
  - `edit`: `{kind:"edit", mode:<standard key>, percent?, label?, simulateAs?, params?, note?}`
  - `remove`: `{kind:"remove", mode:<standard key>, note?}`. A soft delete that can be restored.
  - `custom`: `{kind:"custom", id:"cm_<8 hex>", label, percent, description?, simulateAs?, params?}`
- **D6 Effective modes.** `apply_overrides(standard_split, overrides, lambda_op)` returns the effective modes. It is applied wherever the split is produced today:
  - create and recompute (`reliability_component_service`)
  - `resplit`
  - `FailureModesService.view`, both the computed and draft paths
  - fault plan from a draft's type (feature 9, D9)
  - `import_from_analysis` (copy the overrides)

  It also applies when the modes norm is Custom, or the part is not tabulated or has no type. In those cases the standard split is empty and the overlay is the whole list.
- **D7 Each effective mode carries:**
  - `mode` (identity key: the standard key, or `cm_*`)
  - `label`, `percent`, `lambda_mode`
  - `source: standard|edited|custom`
  - `standardPercent` (audit; null for custom)
  - `simulateAs`, `params`, `note`

  Removed modes stay in the audit (`removed: true`) but are excluded from λ and from FMEDA rows.
- **D8 Identity versus mechanism.**
  - `simulateAs` defaults to the mode's own key for standard modes, and to null (not simulated) for custom modes.
  - A standard mode can be remapped too, for example "No output" simulated as `open_circuit`.
  - Every place that uses the mode key for both identity and mechanism (listed in the as-is) switches to `mechanism(simulateAs)` for injection while keeping `mode` for identity.
  - `PlannedFault`, `FaultRunResult` and `ExcludedFault` gain `simulateAs`.
- **D9 Unmapped modes.** A custom mode with no `simulateAs` is excluded with a new `ExclusionReason.NOT_MAPPED`, detail "no simulation fault type chosen". Its λ stays in the denominator.
- **D10 Params precedence for a fault.** The mode's own `params` win, then the feature 12 per-part drift override, then the campaign value, then the mechanism default. The label keeps carrying the effective params.
- **D11 FMEDA rows.**
  - `FmedaRow` gains `failureModeKey` (the identity key). `failureMode` stays the display label.
  - Edits sync in place, with no full regenerate:
    - a percent change re-rates the mode's rows and keeps the residual and latent judgements;
    - a rename updates `failureMode` text;
    - a removal drops the mode's rows;
    - an add generates rows for the new mode only, as `add_failure_mode` does today;
    - a `simulateAs` or params change marks the mode's stored simulation evidence as stale (`localEffect` prefixed "stale: re-run simulation").
- **D12 Endpoints.** These sit beside the existing failure-modes router:
  - `PUT /components/{id}/modes`: replace the overrides list. Validated: percent ≥ 0, labels unique per component, `simulateAs` must be an injectable key, params in range.
  - `POST /reliability-standards/{doc}/components/{id}/modes/apply-to-type`: bulk copy (D1).
  - `GET /simulation/mechanisms`: the injectable mechanisms with their params, ranges and defaults, for the simulate-as dropdown.
  - `POST .../failure-modes` (add) stays for compatibility and writes a `custom` or `edit` override.
- **D13 Migration.** Read-time compatibility plus a one-off script that converts each existing `addedModes` entry to a `custom` override. The entry keeps its current `mode` key, so its existing FMEDA rows and simulation runs still link up.

### UI

- **Failure-modes step (`FailureModesStep.tsx`).** The drawer's `ModeTable` becomes an editor, with one row per mode showing:
  - label (editable) and % (editable)
  - λ_mode
  - a source tag (standard, edited, custom)
  - the standard % shown greyed when it was edited
  - a "Simulate as" select and its params
  - a note
  - delete or restore

  Below the rows: "Add custom mode", the running sum with a warning when it is not 100% and a "Normalise" button, "Reset to standard", and "Apply to all <type>".
- **FMEDA sheet.** "Add failure mode" opens the same editor. Rows group by `failureModeKey`. Warnings list the components whose sum is not 100%.
- **Simulation step.** The fault table shows "simulated as X" when the mapping differs from the mode. The excluded table shows `not_mapped`.
- **Snapshots.** Capture `modeOverrides`, and `partData` and `operatingPoint` while there. The viewer shows the source tag.

### Edge cases

- Removing every mode leaves the component with λ but no rows. It becomes an `incomplete` placeholder, as today.
- A custom mode with 0%: allowed, but it adds nothing to λ, and the warning names it.
- Editing a mode after a campaign: coverage is re-weighted at read time by the current λ (already true since 64fd601); a mapping change marks the mode stale (D11).
- A component's type changes: the standard split changes, and `edit` or `remove` overrides whose key no longer exists are reported as orphaned in the editor (kept, inactive), never applied silently.
- Two users edit the same component: the last write wins, as for all component fields today.

### Out of scope

- An org-level library.
- Per-pin percentages. Per-pin rows keep sharing their mode's λ equally (feature 11).

---

## F14: Parameter sweeps (several simulations under one mode)

### Intent

> "For drift can I do multiple simulations in the same heading? Like +20, -20, +45, -45 and so on?"

### As-is

- Feature 12 gives one signed pct per drift fault.
- Two values for one mode collapse to a single result at three places:
  - selection and `restrict_to` (`_strip_label_params`);
  - `_tally`, keyed `(component, mode, pin)`;
  - `fmeda_sheet_service._index_simulation`, keyed `(designator, mode)`.
- The waveform picker lists runs by label.

### Proposed design

- **S1 Variant dimension.**
  - A sweepable mode expands into N faults, one per value, much as an IC mode expands per pin.
  - Each fault carries `variant` (its index) and `variantParams`.
  - The label becomes `R1:drift#2[pct=-20]`. The variant index sits before the stripped `[...]` so selection survives a value edit.
  - `PlannedFault`, `FaultRunResult` and `ExcludedFault` gain `variant` and `variantCount`.
  - `_tally`, `_index_simulation` and the frontend selection key on `(component, mode, pin, variant)`.
- **S2 Which mechanisms sweep.** Every parametric mechanism:
  - `drift` (pct)
  - `forward_leakage_current_drift` and `short_circuit_reverse_degradation` (ohms)
  - `short_circuit_forward_degradation` (severity)
  - the new F15 `source_scale` mechanisms (pct)
- **S3 Where values are set.** The same cascade as D10, each level now a list:
  - campaign default list per mechanism (for example drift `[+50]`, kept as today's default);
  - per-part override list;
  - per-mode `params` list (F13 D4).

  The UI offers quick presets such as "±20 ±45".
- **S4 Run count.** The plan header shows the deck count before Start ("38 faults, 92 decks incl. 54 sweep variants"). There is a soft warning above a configurable number.
- **S5 FMEDA presentation.** One heading per mode, as asked, with the variants as sub-rows: "Drift at +20%: detected, DC shift on v(out) ...".
- **S6 Waveform picker.** It lists variants under their mode, so the +20% and -20% traces can be compared against the golden trace.

### Decisions (user, 2026-10-19)

- **D14-1 Conservative roll-up, one heading.**
  - A swept mode counts as detected only if every variant ran OK and was detected. One undetected or failed variant makes the mode "not detected".
  - λ is not split across variants: the mode keeps its full λ_mode.
  - Each variant's result is shown as a sub-row under the mode heading, as evidence.
  - With IC pins (feature 11), pins still share λ, and within one pin the variants roll up conservatively.
  - The campaign coverage (`_tally`) applies the same rule, so the sheet and the coverage figure always agree (the lesson from feature 11).
- **D14-2 Every parametric mechanism is sweepable** (the S2 list).

---

## F15: Failure modes for voltage and current sources

### Intent

> "Can we add failure modes for voltage sources, or current sources? Similar to drift, ± % voltage as over or under voltage, so we can also simulate if the supply is damaged, what's the result?"

### As-is

- Sources reach the component list as `source_kind` drafts. They have a manual λ and no modes, so they appear only as `incomplete` placeholders in FMEDA and as `no_modes_computed` in the fault plan.
- Injection:
  - `RULE_VALUE_DRIFT` can already scale a plain `V1 a b DC 5` / `I1 a b DC 10u` card, via `_value_index`, which skips `DC`/`AC`.
  - It fails on waveform sources: `PULSE(`, `SIN(` / LTspice `SINE(`, `PWL(`, `EXP(`, `SFFM(`. The first token containing a digit is `PULSE(0`, which does not parse, so the result is `injection_failed`.
- `pin_targets.supply_rails` already reads DC source values to find rails.
- No standard tabulates failure modes or distributions for power supplies. ISO 26262-5 Annex D lists the fault models for a power supply element: under and over voltage, drift, oscillation, power spikes. That list can justify the mode set; the percentages must come from the user.

### Proposed design

- **P1 New mechanisms.** Only for V/I cards. Each is injectable on LTspice, Altium and ngspice decks.

  | Key | Label | Rule | Params | Applies to |
  |---|---|---|---|---|
  | `over_voltage` | Over-voltage | `source_scale` | pct > 0 (default +20) | V |
  | `under_voltage` | Under-voltage | `source_scale` | pct < 0 (default -20) | V |
  | `over_current` / `under_current` | Over- / under-current | `source_scale` | pct | I |
  | `loss_of_supply` | Loss of supply (open) | `open_terminal` (exists) | none | V, I |
  | `output_collapse` | Output collapsed to 0 | `source_set_zero` | none | V (0 V), I (0 A) |

  Deferred (D15-2): `ripple` (series SIN source on the supply) and `spike` (series pulses). Both are representable in a transient run and can be added later as new rules.

- **P2 `source_scale` is waveform-aware.** It multiplies every level parameter and leaves every timing parameter alone:
  - DC value
  - `PULSE` V1/V2
  - `SIN` VO/VA
  - `PWL` values (not times)
  - `EXP` V1/V2
  - LTspice `SINE`

  Dialect quirks go through the existing `Dialect` layer: LTspice `Rser=` and other trailing options, Altium card naming. ngspice receives the converted Altium deck. A source it cannot parse fails with a named reason, never silently.
- **P3 Presets.** When a source row is created or opened, the editor offers its preset list. With F13, the user picks which modes to keep and sets the percentages.
  - Suggested starting split for V: over-voltage 25%, under-voltage 25%, loss of supply 30%, output collapse 20%. For I, the same split with over-current and under-current in place of the voltage modes.
  - The preset is flagged "user assignment, no standard basis", like the existing bespoke splits.
- **P4 Sweeps.** `source_scale` is sweepable (F14), for example a supply at ±5%, ±10%, ±20%.
- **P5 Results.** These are the same results as any fault:
  - for each measured signal, golden versus faulted DC, peak-to-peak and RMS;
  - detected or not, with reasons such as "DC shift on v(out): 3.30 -> 3.63";
  - the waveform overlay.

  "Not detected" for a supply fault is also informative: it can mean the downstream regulation absorbed it. The FMEDA local effect wording for source faults names the applied change, for example "at +20% over-voltage: ...".
- **P6 Metrics inclusion** (see D15-1).
  - A supply that is part of the item (an on-board regulator modelled as a V source) has a real λ.
  - An external supply (a bench source, the vehicle battery) is outside the item. Its faults are evidence about robustness, not part of the hardware metrics.

### Edge cases

- A user deleted the source row at import. It has no row to hang modes on, so offer "add source rows from netlist" (re-scan V/I cards).
- A source that defines a rail other faults use: `fixed_to_1` reads the rail value from the clean netlist, which is unaffected.
- AC-only small-signal sources (an `AC 1` stimulus): these are test stimuli, not supplies. They are excluded from source presets by default, and the user can still add modes by hand.
- Behavioural and dependent sources (B/E/F/G/H) stay excluded, as now.

### Decisions (user, 2026-10-19)

- **D15-1 Per-source toggle.** Each source row carries `sourceScope: item | external`.
  - **`item`**: needs λ (the manual λ_ref × k path) and mode percentages, and counts in SPFM, LFM and PMHF like any part.
  - **`external`**: still simulated, but its λ is fixed at 0. Its FMEDA rows are labelled "external supply, robustness evidence" and are excluded from every metric total. They are never counted as coverage and never as a gap.
  - The default for a newly imported source is `external`, because most schematic sources are test supplies. This default is still to be confirmed with the user at the go.
- **D15-2 First cut.** Over/under voltage and current (`source_scale`, sweepable), loss of supply (`open_terminal`) and output collapse (`source_set_zero`). Ripple and spikes are deferred.

---

## F16: Manual overrides of λ_ref and acceleration factors

### Intent

> "The customer requested to have a custom failure rate for ICs... In an IC, from the lambda ref to all the acceleration factors can be manually edited. We'll by default give the calculated fields, but if a user overrides it, then forget the underlying formula and have that saved. Even upon resimulation."

### As-is (verified 2026-10-19)

**How λ is formed**
- `FailureRateService.calculate` (`app/services/failure_rate_service.py`) runs three stages: the base provider resolves λ_ref (`app/standards/providers.py`), the operating provider computes the factors, and `engine/core.assemble` sets λ_op = λ_ref × ∏ factors. That last step is the single place λ is formed.
- **λ_ref for an IC**, by base norm:
  - Custom: typed by the user.
  - IEC 62380 (`base_rate_source = user_die_package`): λ_die + λ_package, both typed by the user. The backend ignores `lambda_ref` under a data-book base.
  - SN 29500: a table value.
- **IC factors:**
  - IEC 61709 gives `{pi_T, pi_U}` (`app/engine/families/ic.py`).
  - SN 29500 gives `{pi_U, pi_T, pi_Q, pi_D}` (`app/engine/stages/operating/sn29500.py`, `_FACTOR_ORDER`), plus π_W for duty cycle.

**Input checks block the calculation**
- Required-input checks (`MissingRequiredInput`) are spread across 13 family plugins, the operating stages (θ_ref / θ_op resolution) and the base stages.
- So a missing θ_op blocks the whole calculation even when the user wants to type π_T.

**What is typeable today**
- `manual_source.k` (sources only).
- `custom_operating {lambda_op, factors, note}`. This is a document-level operating norm, and its factors are audit-only and never applied.
- λ_ref under a data-book base is read-only (`Phase1Base.tsx` λ_ref cell).
- No factor value is editable anywhere.

**Saving, recomputing and the backfill**
- The Acceleration step's Compute & save PATCHes a full replacement `request`. Each adapter's `build()` (`lib/acceleration/iecAdapter.ts`, `specAdapter.ts`) must carry every field forward or it is lost.
- Base-step edits go through `draft_request` and clear the breakdown.
- Feature 9 already uses the envelope fields `partData`, `operatingPoint` and `addedModes` because they survive both write paths.

**Golden-run backfill**
- The backfill (`app/services/backfill_service.py`, `apply_run`) writes only `operatingPoint` (golden fields, never over user fields).
- It does not recompute. The frontend marks affected rows "changed", and the stored λ updates only on the next Compute & save or Recompute all.

**Where λ_ref, factors and λ_op are shown**
- The calculation drawer (`BreakdownDetails.tsx`).
- The Acceleration EquationStrip, factor accordions and the Table (all) π columns.
- The Failure-modes step (λ_op).
- The FMEDA sheet. Its λ is a snapshot taken at Generate.
- Metrics, the Excel export, and the snapshot viewer (λ_op only).

### Proposed design

- **O1 Storage.** A new envelope field `rateOverrides` on the component:

  ```
  rateOverrides: {
    lambdaRef?: { value, note?, setAt, setBy },
    lambdaOp?:  { value, note?, setAt, setBy },        // D16-2
    factors: { pi_T?: {...}, pi_U?: {...}, pi_Q?: {...}, pi_D?: {...}, pi_W?: {...}, ... }
  }
  ```

  - It lives next to `partData`, `operatingPoint` and `modeOverrides`, so neither a full-replace `request` nor a draft edit can drop it.
  - It is patched through `PATCH /components/{id}` with `{rateOverrides: patch}`, where `null` on a key resets it to the calculated value.
  - Validation: λ_ref ≥ 0. A factor must be > 0; 0 is refused, because it would silently zero λ.
- **O2 Applying overrides when computing.**
  - `calculate(req, overrides)` is called from every stored compute site (create, the update request path, reuse import) and from the stateless `POST /failure-rate` used by the live preview (new optional body field `rate_overrides`).
  - **λ_ref override**: replaces the base provider's result. The base provider is not run, so λ_die and λ_package stop being required.
  - **Factor override**: the operating provider is told which factors are fixed. It skips computing them and skips requiring the inputs that only those factors use (O3). The stored value is put into `factors`, and `assemble` forms λ_op as usual.
- **O3 Engine "fixed factors" contract.**
  - Families and operating stages take a `fixed: frozenset[str]`. They skip a fixed factor's computation and its input checks.
  - Example: π_T fixed means θ_op / θ_ref resolution is skipped for a part whose only θ consumer is π_T.
  - The `factor_models.py` input-to-factor map is the reference for which inputs each factor uses, and is cross-checked by a test.
  - If every factor and λ_ref are fixed, no stress inputs are needed at all.
- **O4 Audit.**
  - `breakdown.overrides = {key: {value, computed, note}}`, where `computed` is what the standard formula gives when its inputs are present (otherwise null). This lets the UI show "π_T = 3.2 (override; standard gives 2.71)".
  - A flag records each override.
  - An input supplied but unused because its factor is overridden produces a warning (existing `_unused_input_warnings` pattern), e.g. "θ_op not used: π_T is overridden".
- **O5 Re-simulation.**
  - The golden-run backfill keeps writing `operatingPoint`. Overridden factors ignore those inputs, so a re-run can never change an overridden value.
  - Non-overridden factors still update on the next compute. That is the intended split: the formula stays live only where the user has not taken over.
- **O6 Downstream.**
  - A changed λ_op flows to the Failure-modes split (λ_mode), the fault-plan λ, and the FMEDA rows. FMEDA rows refresh their λ in place (same sync as F13 D11), so no regenerate is needed and judgements are kept.
  - The Excel export gains a "λ source" note (calculated, or overridden: λ_ref / π_T ...).
  - Snapshots capture `rateOverrides`.
  - Reuse import copies them verbatim.
- **O7 UI, Acceleration step.**
  - The EquationStrip λ_ref box and each FactorAccordion header get an "Override" action, which opens a value input, a note and "Reset to calculated".
  - An overridden accordion shows "π_T = 3.2 · overridden (calc 2.71)". Its "You enter" inputs are greyed with "not used while overridden".
  - The adapter gap logic drops gaps that only feed overridden factors, so the row can be computed.
  - Table (all) marks overridden cells. Bulk override of the selected rows is optional.
- **O8 UI, Base step.** The read-only data-book λ_ref cell and the λ_die / λ_package pair get the same "Override λ_ref" action. The drawer (`BreakdownDetails`) labels each overridden term. The snapshot viewer shows an "overridden" marker.

### Edge cases

- **Part type or base norm changed after an override.** The overrides are kept (the user's explicit data) but flagged in the panel: "set before the type changed". See Q.
- **A factor the new standard does not have** (an SN `pi_Q` override after switching the operating norm to IEC 61709). It is kept, inactive, and listed as not applicable, never multiplied in.
- **Custom operating documents.** These already take λ_op directly, so overrides apply only to λ_ref. The audit-only `custom_operating.factors` stay as they are.
- **Sources.** `k` is already a manual factor, so sources are out of scope.
- **Concurrent edits.** The last write wins, as for other envelope fields.

### Decisions (user, 2026-10-19)

- **D16-1 ICs only.**
  - Overrides are offered and accepted only for integrated circuits. That means rows whose operating family is `ic` under IEC 61709, and SN 29500 IC types.
  - The backend rejects `rateOverrides` on any other row with a 422 naming the row.
  - O3's "fixed factors" contract is implemented for the IC paths only: `families/ic.py`, the IEC 61709 θ resolution for ICs, the SN 29500 IC factor branch, and the IEC 62380 / SN base for ICs.
  - The contract is written generically, so other families can opt in later without redesign.
- **D16-2 λ_op override as well.**
  - `rateOverrides.lambdaOp` is a per-component final value. It wins over the formula and over any λ_ref or factor override.
  - When it is set, nothing upstream is required. The audit still shows what λ_ref × ∏ factors (with any λ_ref or factor overrides) would give, when computable, as "calc".
  - The UI shows it as an override on the λ_op result box, and greys the factor accordions with "not used while λ_op is overridden".
  - Clearing it returns to λ_ref × ∏ factors, keeping any λ_ref or factor overrides.
- **D16-3 Type or base change.**
  - The overrides are kept and stay applied.
  - The panel flags "set for <old type>" with a one-click reset.
  - A factor the new standard lacks becomes inactive and is listed, never multiplied in.
  - Changing the row to a non-IC type makes all its overrides inactive (D16-1); they are kept so the user can switch back.
- **D16-4 Optional note** on each override. It is shown in the drawer and the Excel export, the same as F13 D3.

---

## F17: Uppercase designators on every import

### Intent

> "When we do a BOM upload, it's treating them as a new component since there is case mismatch. Convert the BOM fields also to uppercase so that there is consistency."

### As-is (reproduced 2026-10-19 with the real parsers)

- **Netlist upload uppercases names.** spicelib 1.6.3 `SpiceEditor.get_components()` returns every refdes uppercased, and `NetlistParser._extract_raw` (`app/services/netlist_parser.py`) stores what it gets.
  - LTspice: `Rload` becomes `RLOAD`, `Cfilt` becomes `CFILT`.
  - `tests/fixtures/altium/pmic_top.nsx`: `CCin1` becomes `CIN1`, `VV_Batt` becomes `V_BATT`, `VVin` becomes `VIN`.
- **Except** designators routed through `_alias_awkward_designators` (e.g. LTspice `D§Led1`). Their name comes from the original text, so the case survives: `DLed1`.
- **A designator whose first letter is lowercase** (`rload`) makes spicelib reject the whole file: "Component must start with one of these letters".
- **BOM upload keeps case.** `BomParser.parse` / `_expand_designators` (`app/services/bom_parser.py`) returns `Rload`, `Cin1`, `rb2`, `U_Ldo`. Ranges keep case too: `r1-r3` gives `r1, r2, r3`.
- **Gerber upload keeps case** (`app/services/gerber_parser.py`, `comp = {"name": cur_ref, ...}`).
- **The merge is case-sensitive.** All importers share `ReliabilityComponentService.merge_components`, which matches by exact name (`existing_by_name = {c["name"]: c ...}`). So a BOM `Rload` plus a netlist `RLOAD` becomes two rows. That is the reported bug.
- **Downstream already ignores case.** The fault plan, simulation-to-FMEDA matching and the golden backfill compare names case-insensitively, so only the component list and the merge are affected.
- **The frontend does not change name case** (checked `ImportBomModal.tsx`, `Phase1Base.tsx`, `lib/api/reliabilityStandards.ts`).

### Decisions (user, 2026-10-19)

- **D17-1 Uppercase the designator on every import**, matching the netlist:
  - BOM: in `BomParser`, after range expansion.
  - Gerber: in `gerber_parser`.
  - Netlist alias path: the schematic name is uppercased (`DLed1` becomes `DLED1`). Without this, an uppercased BOM `DLED1` would still miss it.

  The netlist `card_name` keeps the netlist's own spelling, because injection edits that exact line.
- **D17-2 Only the designator (`name`).** Value, MPN, manufacturer, description and every other BOM field are left untouched. Upper-casing a value would turn `1mF` (milli) into `1MF`, which reads as mega in engineering notation, and an MPN's case can be significant.
- **D17-3 Imports only.** Names typed by hand in the Base step (a new row or a rename) keep what the user typed.
- **D17-4 New uploads only.** No migration. Merge matching stays exact (case-sensitive), so existing documents keep their names and behave as before.

### Also in scope

- **Lowercase-first designators.** These go through the existing alias path (`_alias_awkward_designators`), so an `rload` card no longer fails the whole upload and comes in as `RLOAD`. This is a one-line widening of what counts as "awkward".

### Known limitations (accepted by D17-3 / D17-4)

- A hand-typed `Rload` (manual row) followed by a netlist upload still gives a second row `RLOAD`, because merge stays exact.
- A document whose BOM was imported before this fix (mixed case) still duplicates on a later netlist upload. Re-importing the BOM after the fix gives uppercase rows, and the old mixed-case rows remain until the user deletes them.

### Verification

- **pytest**:
  - a BOM with `Rload`, `Cin1`, `"Rb1, rb2"`, `r1-r3` gives `RLOAD`, `CIN1`, `RB1`, `RB2`, `R1`, `R2`, `R3`;
  - a Gerber refdes is uppercased;
  - the netlist alias path gives `DLED1` while `card_name` stays `D§Led1`;
  - a lowercase `rload` card parses;
  - value, MPN and description are unchanged.
- **API end to end (local Mongo)**:
  - import the BOM CSV, then the netlist, into one document: there are no duplicate rows and every BOM row is matched (`updated`/`unchanged`, not `created`);
  - the same in reverse order (netlist first, then BOM).
- **Browser**: upload the BOM and then the netlist in the Base step; the component list shows one uppercase row per part.

---

## F18: Operating point from the golden run on ngspice

**Status:** implemented and backend-tested 2026-10-20 on the local branch (not pushed). Runner 1.4.0 is versioned in code but not built or published (D18-4).

### Intent

A full simulation on ngspice should fill the Acceleration step's operating-point fields (U_op, I_op, P_op, tagged "Golden run") the same way an LTspice or Altium run does (feature 10). Today an ngspice run fills nothing, and the run summary says "Operating point not measured for this simulator".

### As-is (verified in code 2026-10-20)

The feature 10 chain, and where ngspice drops out of it:

1. `start_simulation` builds probes only if the resolved engine declares `capabilities.op_point` (`app/api/v1/fault_simulation.py:595`). `NgspiceEngine.capabilities` (`app/services/simulators/ngspice/engine.py:371`) does not set it, so it inherits `op_point=False` from `base.py:132`. No probes are built.
2. The executor hands the probes to the engine only when the capability is true (`app/services/executors.py:142`). For a paired runner they travel as the `opPoint` / `opPointSaveAll` job keys (`executors.py:235`) and the runner passes them to the same `LocalExecutor` (`runner/jobrunner.py:81`).
3. The engine measures the golden deck (deck 0 only) and reduces it with `reduce_op_point` (`app/services/simulators/op_point.py`). LTspice and Altium both do this; ngspice's `build_deck` only writes the detection signals (`fmeda_sig_N`) and `read_raw` only reads those.
4. `op_point_status` (`fault_simulation.py:105`) gives `unsupported_simulator` for ngspice. The automatic `apply_run` backfill runs only on `ok` (`fault_simulation.py:783`).
5. `backfill_policy.golden_fields` picks the quantity per IEC 61709 class: capacitor `u.peak`, transistor `uce.peak` / `uds.peak`, IC `supply.avg` (regulator `supply.peak`), lamp `u.rms`, LED `i.avg`, and `p.avg` for every part.

The probe names come from the deck's dialect: `build_probes` calls `dialect.op_point_names` (`app/services/operating_point/probes.py:30`). ngspice runs Altium (and LTspice-style) decks, so the dialect would hand it Altium `.PLOT` spellings (`R1[p]`, `p(r1)`) that ngspice cannot read. The names have to come from the engine that executes the deck, not from the netlist's dialect. This is the one design change outside the ngspice engine.

On the site, Railway has no ngspice, so ngspice campaigns run on the paired runner (1.3.0), which bundles this engine code. Changing the server alone does nothing for the site: the runner must be rebuilt.

### Feasibility check (ngspice 47, 2026-10-20)

A hand-written deck with Altium-style doubled card names (`RR1`, `CC1`, `LL1`, `DD1`, `QQ1`, `MM1`), run with `save` + `tran` + `let` + `write` exactly as the engine's control block does:

| Quantity | ngspice vector | Result |
|---|---|---|
| Resistor / capacitor current | `@rr1[i]`, `@cc1[i]` | R1 4.000 mA = (12-8)/1k |
| Inductor current | `ll1#branch` | 120 mA = 12/100 |
| Diode current | `@dd1[id]` | 11.28 mA |
| BJT collector / base current | `@qq1[ic]`, `@qq1[ib]` | 11.16 mA / 0.1116 mA (β 100) |
| MOSFET drain current | `@mm1[id]` | 10.32 mA |
| Power, ngspice's own | `@rr1[p]`, `@qq1[p]`, `@mm1[p]` | 16.00 mW, 9.433 mW, 17.30 mW |
| Power, v·i | from the above | identical to ngspice's own to 4 digits |

All of these are vectors the converter already knows (`altium2ngspice.current_vector`, "verified on ngspice 47", direction into the first node as in Altium), and card names survive translation unchanged. Subcircuit (`X`) pins have no current vector in ngspice, the same gap Altium has.

### Proposed design

- **F18-B1 Engine-owned probe names.** Add an optional `op_point_names(kind, card, pin_labels, known)` on the engine, and have `build_probes` prefer it over the dialect's when the resolved engine has one. LTspice and Altium keep using their dialects unchanged. ngspice names:
  - `two`: R / C → `@card[i]`, L → `card#branch`, D → `@card[id]` (reuse `current_vector`);
  - `bjt`: `@card[ic]`, `@card[ib]`;
  - `fet` (M and J): `@card[id]`;
  - power `None`, so `reduce_op_point` uses v·i (D18-3);
  - `ic`: see D18-2.
- **F18-B2 ngspice engine measures the golden deck.**
  - `run_deck` accepts `op_point` / `op_point_save_all` (the save-all flag is an LTspice concept and is ignored).
  - On the golden deck, `build_deck` adds the probe vectors: node voltages through `tr.expr("V(net)")`, device vectors as `save` entries, each copied to a reserved `fmeda_op_N` vector with `let` and written with the signals.
  - `read_raw` returns those too. They are mapped back to the probe names (lower case) and reduced with `reduce_op_point` inside a try/except like LTspice's, so a failure costs only the operating point, never the golden deck.
  - A probe vector ngspice rejects becomes a note, not a failed golden run.
  - The Gear retry carries the same probes.
- **F18-B3 Capability.** Set `op_point=True` on `NgspiceEngine` and update the comments that say only LTspice and Altium have it (`executors.py:136`).
- **F18-R1 Runner 1.4.0.**
  - Bump `RUNNER_VERSION`, rebuild with `packaging/build_runner.ps1 -NgspiceDir` (ngspice 47), and publish with `scripts/publish_runner_installer.py` (D18-4).
  - A 1.3.0 runner ignores the probes, so the run reads `runner_outdated`, and the UI already shows "Update the SLIKWORKS runner to measure the operating point". It degrades cleanly.
- **Frontend.** Nothing required. `opPointSummary.ts`, the Acceleration "Golden run" tags and *Re-apply* already handle any engine.
- **Existing documents.** Past ngspice runs have no operating point. Run *Golden run only* (or a full run) once after the update. The backfill writes the fields, and λ updates after *Compute & save* or *Recompute all*, as with LTspice and Altium.

### Edge cases

- A transistor modelled as a subcircuit (`X` card) is probed as an IC: voltages only. Same on Altium.
- Devices inside subcircuits are not probed (top level only), as on the other engines.
- LED I_op takes `i.avg` with SPICE's sign (into the first node), the same convention as Altium. A part drawn reversed reads negative.
- A golden deck that only Gear finishes is measured from the Gear run. `GEAR_WARNING` is already on the golden warnings.
- The extra vectors raise ngspice's memory only on the golden deck, which runs under the absolute cap, not the golden-relative budget.
- Sweep variants and source faults are unaffected: the operating point comes from deck 0 only.

### Decisions needed

Decided by the user on 2026-10-20 ("go ahead with your recommendations"):

- **D18-1 Parity target.** Match Altium as the baseline: currents and power for R, C, L, D, BJT and FET; supply voltage for ICs. **Accepted.**
- **D18-2 IC power on ngspice.** Optionally insert a 0 V sense source at every subcircuit pin, in the golden deck only, to read pin currents and so IC P_op (and θ for ICs). This goes beyond Altium and matches what LTspice gives.
  - Electrically identical, but the golden deck then differs from the fault decks by those sources.
  - Power Σ v·i does not need pin names, so it also works for ICs whose `.SUBCKT` is not in the netlist.
  - **Accepted: yes.** ICs are where F16's overrides and θ matter most.
- **D18-3 Power source.** v·i for every kind, one rule shared with LTspice. **Accepted.** ngspice's own `@dev[p]` agreed to 4 digits.
- **D18-4 Release.** Nothing is published until the user says so (2026-10-20): no push, no runner build or upload yet. Preview-only vs production is decided then.

### As built (2026-10-20)

- `app/services/simulators/ngspice/engine.py`: `op_point_names`, `sense_source`, `insert_sense_sources`, `op_vectors`, `read_op`; `build_deck(op_point=...)`; `run_deck` takes the probes, runs `_run` (default method, then Gear) and, if a golden deck fails WITH probes on a translate or ngspice error, runs it once without them and returns `op_point={}` with a warning.
- `app/services/operating_point/probes.py`: `build_probes(netlist, dialect, names=None)`; the save-all flag is only computed for dialect names.
- `app/services/simulators/op_point.py`: IC power needs a current for every pin, not known pin names (unchanged for LTspice and Altium, which give pin currents only with names or not at all).
- `app/api/v1/fault_simulation.py`: passes the resolved engine's `op_point_names` when it has one.
- One thing found while building: an unknown vector makes ngspice log `Error: RHS "..." invalid`, which fails the deck. Hence the fallback; it is covered by a live test.
- Tests: `tests/test_op_point_ngspice.py` (17: names, sense-source rewrite, deck lines, reserved names, IC power rule, fallback and no-retry on timeout, live parity with Altium's and LTspice's fixtures, detection signals unchanged by the sense sources, runner job, old runner -> `runner_outdated`); `tests/test_op_point_ngspice_e2e.py` (3: real server + local Mongo + paired runner on ngspice, full campaign with faults, `opPointStatus` `ok`, and the component rows' `operatingPoint` filled with the Altium-verified values).

### Verification

- **pytest:**
  - ngspice probe names per kind;
  - `build_deck` with probes writes the `save` / `let` / `write` lines and refuses nothing it did not refuse before;
  - `op_point_status` is `ok` for ngspice;
  - an old runner (no `opPoint` in the result) still reads `runner_outdated`.
- **Live ngspice** (`NGSPICE_PATH` = v47):
  - the Altium divider and a transistor deck give hand-calculated U / I / P;
  - an LTspice-style deck gives the same operating point on ngspice as on LTspice, within 1 %;
  - `test_runner_e2e` carries the probes through the runner protocol.
- **Browser** (local services, simulator confirmed `ngspice` on the run):
  - full simulation on the PMIC document; the run summary shows the measured count;
  - Acceleration shows "Golden run" values;
  - compare with the stored Altium run's `opPoint` for the same document where one exists.

---

## Verification plan (all features)

- **Backend unit and integration tests (pytest)**:
  - the overlay algebra and migration;
  - each compute site honours the overlay;
  - plan, run and preview use `simulateAs`;
  - variant keys through tally and FMEDA;
  - each source rule against DC, PULSE, SIN, PWL and EXP cards in the LTspice and Altium dialects.
- **Live**: one LTspice campaign and one ngspice campaign on an Altium netlist (PMIC). They must cover:
  - a custom mode mapped to `short_circuit`;
  - a drift sweep ±20/±45;
  - a supply over/under-voltage sweep.

  The faulted decks must show the expected values.
- **Browser (frontend `develop`)**:
  - edit, remove and restore a standard mode;
  - add a custom mode;
  - normalise;
  - apply to type;
  - run the campaign;
  - FMEDA rows, warnings, the Excel export and a snapshot show the overrides.
  - Repeat the add, edit and FMEDA steps in documents created with each setting in F13 D4a:
    - IEC 61709 modes with an SN 29500 base;
    - IEC 61709 modes with an IEC 62380 base;
    - Custom modes;
    - Custom operating;
    - a standards-only (no simulation) document.
- **F16**:
  - pytest: an override of λ_ref, π_T and λ_op, each alone and combined, under IEC 61709 and SN 29500 IC paths;
  - θ_op not required when π_T is fixed;
  - an override survives Compute & save, a draft edit, a golden-run backfill followed by Recompute all, and a reuse import;
  - a non-IC row gets a 422.
  
  Browser: override π_T on an IC, run a golden-only simulation, Recompute all, and the value is unchanged while π_U updates.
- **Database**: all live tests run against a local mongod. The backend `.env` points at the Railway preview database; override `MONGODB_URL` for tests.
