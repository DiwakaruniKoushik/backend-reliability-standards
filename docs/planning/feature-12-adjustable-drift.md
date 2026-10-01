# Feature 12 — Adjustable drift size

**Status:** 🟢 Implemented (backend + frontend), verified against real LTspice (2026-10-01). Branch `feature/pin-rows-drift`, after feature 11. Not pushed.

## 1. Intent (what was asked)

> "Right now the drift is fixed at +50% I think, can you verify that once. But the idea is that the user should be able to enter his preferred value from -99 to +99%."

User choices (2026-09-30):
- One drift value for the campaign, plus an optional override for individual parts.
- One signed value per fault: no ± pair.

## 2. As-is (verified in code, 2026-09-30)

- **Drift is always +50%.**
  - `recipes.py:86-91`: `"drift": Mechanism(..., RULE_VALUE_DRIFT, params={"pct": 50.0})`. The note calls the 50% "our modelling choice, not the standard's".
  - `rules.py:346`: the injected value is `value × (1 + pct/100)`, so it only ever drifts upward, by 50%.
  - Nothing lets a user change it.
- **Which parts it reaches.** The `drift` mode appears in 23 Annex A rows (resistors, capacitors, inductors, …). It injects only on a card with a numeric value token; a model name (a diode) gives `injection_failed`.
- **How the value travels today.**
  - The plan copies `mech.params` into each spec and each `PlannedFault.params`.
  - The label carries it: `R1:drift[pct=50]`.
  - The run re-injects from the planned params.
  - `restrict_to` selects faults by label.
- **How settings travel today.**
  - `POST /simulation/plan` takes `supply_net` as a query parameter (`api/v1/fault_simulation.py:304-323`).
  - `SimulationRequest` has no drift field.
  - The run stores its settings (`"supplyNet": request.supply_net`, `fault_simulation.py:532`).
  - The frontend restores them from the last run (`Phase4Simulation.tsx:208`) and re-plans when the supply net changes (`:179-189`).
- **Other drift-like modes are separate.** They use other parameters: leakage (`ohms`), forward degradation (`severity`).

## 3. Decisions

- **D1 — Campaign value.**
  - `driftPct` defaults to +50, so behaviour is unchanged until someone edits it.
  - Range −99 … +99. 0 is refused: a 0% "drift" leaves the circuit unchanged and would read as "not detected".
  - Decimals are allowed.
- **D2 — Per-part override.**
  - `driftOverrides: {componentId: pct}`, with the same range and the same refusal of 0.
  - A part without an entry uses the campaign value.
  - It applies to that part's `drift` mode (a part has one).
- **D3 — Where the value is applied.**
  - The planner writes the effective pct into each drift fault's params, so the label reads `R1:drift[pct=-20]`.
  - Injection is unchanged: `rules.py` already reads `params["pct"]`.
- **D4 — Transport.**
  - `POST /simulation/plan` accepts an optional JSON body `{supplyNet, driftPct, driftOverrides}`. The existing query parameters still work.
  - `SimulationRequest` gains `driftPct` and `driftOverrides`.
  - The run stores both next to `supplyNet`.
- **D5 — Validation.** The backend's Pydantic model enforces the range and rejects 0 with a 422 that names the part. The frontend shows the same rule inline and blocks Start until it is met.
- **D6 — UI (Fault simulation step).**
  - A "Drift size (%)" number input next to Supply net.
  - In the fault table, each drift fault row shows its % with an input to override that part's value; clearing the input returns to the campaign value.
  - Both are restored from the last run, like the supply net.
  - Changing either re-plans. A fault stays selected when only its drift value changed: selection is matched on the label without its `[…]` parameters.
- **D7 — Reporting.** The FMEDA row for a drift mode names the value, e.g. "at −20% drift: <what the simulation observed>". It is read from the fault label's `pct`, so runs from before this feature read "at +50% drift".
- **D8 — Scope.** Only the `drift` mode (`RULE_VALUE_DRIFT`) is adjustable. The other drift-like modes are unchanged.

## 4. Architecture

**Backend**
- `app/models/fault_simulation.py`:
  - validated fields `drift_pct` (alias `driftPct`, default 50.0) and `drift_overrides` (alias `driftOverrides`, `dict[str, float]`) on `SimulationRequest`;
  - a `PlanSettings` body model for the plan route with the same two fields plus `supplyNet`;
  - one shared validator: −99 ≤ pct ≤ 99 and pct ≠ 0.
- `app/services/fault_plan_service.py`: `build(..., drift_pct=50.0, drift_overrides=None)`; `_expand` sets `params["pct"]` for a `drift` mode.
- `app/api/v1/fault_simulation.py`: the plan route reads the body; the start route passes the settings to the planner and stores them on the run.
- `app/services/fmeda_sheet_service.py`: the drift wording from the label (D7).

**Frontend**
- `lib/api/faultSimulation.ts`: the plan call sends the JSON body.
- `types/faultSimulation.ts`: `driftPct`, `driftOverrides`.
- `components/reliability-standards/Phase4Simulation.tsx`:
  - the campaign input;
  - the per-row override;
  - restore from the last run;
  - selection that survives a re-plan.
- A small pure helper (e.g. `lib/simulation/drift.ts`) for validation and for stripping label parameters, with unit tests.

## 5. Edge cases

- **−99%** multiplies the value by 0.01 and **+99%** by 1.99. Both are valid part values, never zero or negative.
- **An override for a part with no drift mode** is ignored: it is stored, but has no fault to apply to.
- **An override for a part that is later deleted** is dropped when the plan is built.
- **Runs from before this feature** have no stored drift settings; the restore falls back to +50%.

## 6. Out of scope

- Sweeping several drift values.
- Running a ± pair.
- Defaults per technology.
- Making the leakage and degradation parameters adjustable.

## 7. Verification

**Unit tests**
- Planner params and labels for the campaign value and for an override.
- The rejection of 0 and of ±100.
- Injection at −99 and +99.
- The plan route's body and query forms.
- The run stores the settings.
- The FMEDA wording.
- The frontend helper: validation and label matching.

**Live and browser**
- An LTspice run of a resistor drift at −20%: the faulted deck shows value × 0.8.
- In the browser: set the campaign value to −20% and override one part to +30%; the labels, the run and the FMEDA text match.

**Results (2026-10-01)**
- **Backend and frontend:** suite and unit results as in feature 11 §8.
- **LTspice:** at a campaign value of −20%, R1 (1 kΩ) becomes 800 Ω. Its FMEDA row reads "at -20% drift: DC shift on v(c): 3.327 -> 4.015".
- **The final review's fix wave:**
  - selection now matches labels without their `[…]` parameters, on the server (`restrict_to`) as well as the client;
  - `loadPlan` applies only the latest response, and Start is disabled while a plan is building;
  - an invalid override's 422 names the part (D5).
- **Browser check:** pending, as in feature 11.
