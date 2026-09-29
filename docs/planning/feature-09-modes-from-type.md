# Feature 9 — Failure modes from the part type, before λ

**Status:** 🟢 Implemented (backend + frontend), verified at the API level and in unit tests.
_Started 2026-09-29 · Last updated 2026-09-29_

## Verification (Task 9, 2026-09-29)
- **Commits:** backend `feature/modes-from-type` implementation `e88c33e..64fd601` (`f303953`…`64fd601`, 6 commits: the modes view/split/added-modes machinery, the fault-plan and coverage re-weighting), docs `bfa0d13`, plus the fix wave after this final review (coverage_service.py's `pendingModes` counting a computed row's own "-" exclusion, and this doc correction); frontend `feature/modes-from-type` HEAD `de0db98` (`0dae02c`, `c7a16da`, `de0db98`) plus that same fix wave (`FailureModesStep.tsx`'s mode-input editing and mapping badge, `Phase4Simulation.tsx`'s pair-counted detection message, `faultSimulation.ts`'s doc comments, `specAdapter.test.ts`'s regression test).
- **Gates:**
  - Full backend suite: `14 failed, 4039 passed, 41 skipped` — the same 14 pre-existing taxonomy `FAILED` lines as the `baseline-backend.txt` snapshot at `e88c33e` (4004 passed there; the extra passes are this feature's own new tests). No new failures.
  - Frontend `npm run test:unit`: `76 pass, 0 fail`. `npx tsc --noEmit`: clean. `npx eslint` on every file touched since `9bb7c76` (21 files, excluding the deleted `Phase3Review.tsx` and `package.json`): 0 errors/warnings.
- **Live API check** (scratch document "F9 modes e2e", Custom/IEC61709/IEC61709/E2, deleted afterwards; `TestClient` against the shared preview database): importing the demo BOM (23 rows) and reading `GET /failure-modes` before any compute showed C1 `split` (film, short/open 10/90), C3 `split` (X7R → `ceramic_class=class2_3`, source `rule`), C4 `split` (C0G → `class1`, source `rule`), C2 `split` (25 V → `nominal_voltage_v=25`, source `rule`), K1 `split`, and LED1 `needs_input` (`package_type`) — no row returned a 500. `PUT /components/{id}/mode-input` filled LED1's package (`window`) and its status flipped to `split` with three modes. `PATCH /components/{id}` with a minimal operating input (`theta_op` direct + `voltage.u_op_over_u_rat`, since the draft only carried taxonomy/rated data, not an operating point) computed C1: `status: computed`, and its modes' `lambda_mode` changed from `null` (pre-compute) to a present numeric value (`0.0`, since the document's Custom base norm was given no `lambda_ref` in this minimal scratch input — the coupling itself, null→present on compute, is what was being verified).
- **Chrome check:** skipped — no dev servers were running and the controller instructed not to restart anything killed for memory.

**Plan:** [`docs/superpowers/plans/2026-09-29-modes-from-type.md`](../superpowers/plans/2026-09-29-modes-from-type.md)
**Follows:** feature 8 (BOM prefill). **Enables:** feature 10, the golden-run backfill (feature 6 §5G), which reads the campaign's golden run.

## 1. Intent (what was asked)
The user, 2026-09-29:
- "can we not get the failure modes only from the type and subtype already? Like do we need to do the acceleration factors fill? Because right now thats what the flow looks like."
- Step order chosen: "λ after the simulation", then refined (2026-09-29): "Base failure rate -> mapping -> failure modes -> fault simulation -> acceleration factors -> effects and measures -> FMEDA -> metrics".
- "Perfect, this flow looks good now."

Success:
- A user imports a BOM, confirms the mappings, and sees every row's failure modes and their shares **before** filling any acceleration factor.
- The fault simulation, including its golden run, can run before any λ exists.
- λ and the λ-weighted numbers fill in once the Acceleration step computes.

## 2. As-is (2026-09-29, verified in code)
- **Mode shares depend only on the type.** `compute_failure_modes` (`app/engine/stages/modes/iec61709_failuremode.py:1155`) maps the IEC 61709 triple to an Annex A mode group, resolves a table, and returns `(mode, label, percent)` rows. λ_op only multiplies: λ_mode = percent / 100 × λ_op.
- **Other inputs a split can need:**
  - the document environment, which only Table A.1 (digital ICs) uses and which is fixed at document creation;
  - for a few groups, one mode-only input (`FailureModeInput`, `app/models/failure_rate.py:366`): `ceramic_class`, `package_type`, `nominal_voltage_v` or `material`. None of them is an acceleration input.
- **`tabulated_modes()` already lists a type's modes without λ.** The FMEDA sheet's Add-failure-mode offer uses it (`app/api/v1/fmeda_sheet.py:538`).
- **The split runs only inside the compute call.** `FailureModesService.attach` runs right after λ_op (`app/services/failure_rate_service.py:103/139/161`), and the result is stored in `breakdown`, which a draft does not have. The Failure-modes step (`Phase3Review.tsx`) reads only `breakdown.modes` of computed rows.
- **The coupling also runs backwards.** A missing mode-only input raises `MissingRequiredInput`, which returns a 422 and so blocks λ_op, which does not use it.
- **Drafts already carry what a split needs.** After a BOM import (feature 8, `merge.py:242-249`) or a Mapping confirm, `request.component` holds the IEC 61709 triple and `request.failure_mode` the derived mode input.
- **Downstream:**
  - Effects & measures are document-level and read no modes.
  - The fault plan (`fault_plan_service.py:160`) reads `breakdown.modes` and `modes_detail.mode_group`. It uses λ only to weight coverage.
  - The campaign stores λ totals as they were at run time (`SimulationRun.total_lambda` / `detected_lambda`).
  - The FMEDA sheet joins simulation results by (designator, mode) and reads λ when it is generated.
- **Bug: added modes are lost on a recompute.** `add_failure_mode` appends the mode to `breakdown.modes` (`fmeda_sheet.py:607`). Every recompute replaces `breakdown` (`reliability_component_service.py:1145`), and a draft edit clears it. So a mode the user added is silently deleted.

## 3. Decisions
| # | Decision | Why |
|---|---|---|
| D1 | **Step order:**<br>- simulation documents: Base → [Mapping] → **Failure modes** → **Fault simulation** → **Acceleration factors** → Effects & measures → FMEDA → Metrics;<br>- standards documents: Base → [Mapping] → Failure modes → Acceleration factors → Effects & measures → FMEDA → Metrics.<br>Step indices stay derived. Next stays gated on unconfirmed mappings. | The user's order (§1). Each step needs only what came before it:<br>- the simulation needs the modes and no λ;<br>- Acceleration reads the golden run (feature 10);<br>- FMEDA needs the system effects, which still precede it.<br>Verified: the simulation step reads no effects or measures; the old "effects before simulation" order was only a comment's guidance. |
| D2 | **One server-side view of a row's modes** (`FailureModesService.view`):<br>- a computed row returns its stored `breakdown.modes`;<br>- a draft returns the shares from its IEC 61709 type, mode-only input and document environment, with λ_mode = null, plus its added modes (D7).<br>Status is one of `split`, `needs_input` (naming the input), `not_tabulated`, `no_type`, `no_split` (Custom modes norm).<br>It is derived on every read, never stored, so a type change can never leave stale modes. | A single source for the modes step, the fault plan and the sheet. |
| D3 | **New read-only endpoint** `GET /reliability-standards/{document_id}/failure-modes` returns every row's view, in `order`. | The modes step needs drafts' modes; the component list stays unchanged. |
| D4 | **A missing mode-only input no longer blocks λ.** `attach` catches the discriminator's `MissingRequiredInput`: λ_op is kept, `modes = []`, `modes_detail.status = "needs_input"` with `input`, and one per-component warning (D37 style). A missing environment, an unsupported modes norm and a table defect stay hard errors. | λ_op does not use the input. The row stays visibly unsplit, so nothing is hidden. |
| D5 | **Setting a mode input** has its own endpoint, `PUT /components/{component_id}/mode-input`, body `{key, value}` (`value: null` clears it):<br>- A draft merges the value into `request.failure_mode` and stays a draft.<br>- A computed row sets it, then re-splits the stored λ_op in place: no operating recompute, status stays `computed`, and added modes are kept.<br>- When the key has a part-data field (`ceramic_class` → `ceramicClass`, `package_type` → `packageType`, `material` → `material`), that field becomes source `user`, as in feature 8 D10. | The draft PATCH would clear λ; a full recompute would need every operating input. |
| D6 | **Mode inputs move to the Failure-modes step.** The Acceleration step drops its "Failure-mode input" section and that gap. Its compute sends the stored `failure_mode` unchanged. | The input belongs to the modes; D4 means it no longer gates λ. |
| D6a | **The effective mode input is resolved on the server:**<br>- the stored `request.failure_mode[key]` if set;<br>- otherwise the part-data value (`ceramicClass`, `packageType`, `material`, or `ratedVoltage` for `nominal_voltage_v`), with its source (`rule` / `ai`).<br>The view (D2) reports it with that source. The two compute sites fill a missing discriminator the same way before calculating. | Feature 8 keeps a BOM's mode input only in `partData`; today only the Acceleration form reads it. Resolving it once on the server keeps the view, the compute and the fault plan consistent. |
| D7 | **Added modes survive:**<br>- `add_failure_mode` also writes the mode to a new envelope field `addedModes` (a list);<br>- every compute merges `addedModes` into the fresh `breakdown.modes`, rescaled to the new λ_op, skipping a mode key the new split already has;<br>- a draft's view (D2) lists them with λ = null;<br>- reuse copies them with the row. | Fixes the data-loss bug of §2. With simulation before Acceleration, going back and recomputing becomes routine. |
| D8 | **The Failure-modes step:**<br>- lists every row, with its status, modes, shares and FIT per mode ("—" until λ);<br>- has a summary line: N split · N need an input · N not tabulated · N no type;<br>- rows needing an input show it inline (`ModeInputField`, with the feature 8 `BOM` / `AI` tag and `BOM says …` chip), with a *Needs input* filter;<br>- a row whose mapping is unconfirmed shows its modes marked "mapping not confirmed".<br>The "Sum of computed λ_op" block moves to the Acceleration step. | Modes are reviewed where they are decided. The λ total would be empty on the first visit here. |
| D9 | **The fault plan uses D2 for drafts.** The API passes each draft's view as its `breakdown` (`modes` with λ_mode 0 and `modes_detail.mode_group`), so `FaultPlanService` stays pure and unchanged. The plan reports `pendingModes`, the distinct (component, mode) pairs with no λ yet. Confirmation is still required (`require_confirmed`). | Lets the campaign, including its golden run, run before λ. |
| D10 | **Coverage is re-weighted when a run is read.** `GET /simulations/{run_id}` and the run list recompute `totalLambda`, `detectedLambda`, `excludedLambda` and `coverage` from the rows' current λ. They match by the same (component, mode) pairs the run stored, keep each mode counted once, and add `pendingModes`. The stored figures are left as they were. | Detection verdicts do not depend on λ, so coverage appears once Acceleration is done, with no re-run. |
| D11 | **Unchanged:**<br>- the FMEDA sheet and metrics, which already read the current λ;<br>- the golden-run deck, which feature 10 extends;<br>- the numbers of every standard. | Scope. |
| D12 | **Testing:**<br>- backend unit tests for D2 (every status), D3, D4, D5, D7, D9, D10;<br>- frontend unit tests for the step order and the modes-view helpers, plus tsc and eslint;<br>- a live check on a scratch document ("F9 modes e2e", deleted afterwards) with the demo BOM, where the modes show before any compute;<br>- a short Chrome check of the new order and the modes step. | As feature 8. |

## 4. Architecture
**Backend (`backend-reliability-standards`):**
- **`app/services/failure_modes_service.py`:**
  - `effective_failure_mode(request, part_data) -> (dict, dict)`: the mode input and the source of each key, which is D6a;
  - `FailureModesService.view(component, *, environment, modes_norm) -> ModesView`, which is D2;
  - `attach` catches a discriminator's `MissingRequiredInput`, which is D4;
  - `resplit(breakdown, failure_mode, *, environment, modes_norm, added)`, which is D5.
- **`app/models/failure_modes_view.py`** (new): `ModeRow`, `ModesView` and `ModeInputBody`.
- **`app/api/v1/failure_modes.py`** (new router): `GET /reliability-standards/{document_id}/failure-modes` and `PUT /components/{component_id}/mode-input`.
- **`app/models/reliability_component.py`** and the repo: an `addedModes` envelope field.
- **`app/services/reliability_component_service.py`:** its two compute sites merge `addedModes` into the breakdown (D7).
- **`app/api/v1/fmeda_sheet.py`:** `add_failure_mode` also appends to `addedModes`.
- **`app/api/v1/fault_simulation.py`:**
  - `build_plan` / `start_simulation` pass drafts' views (D9);
  - `get_simulation` / `list_simulations` re-weight coverage (D10), with the helper in `app/services/coverage_service.py`.
- **`app/models/fault_simulation.py`:** `FaultPlan.pending_modes`.

**Frontend (`slikworks-frontend`):**
- **`app/(main)/projects/[projectId]/reliability-standards/[documentId]/page.tsx`:** the new order (D1).
- **`lib/modes/view.ts`** (new): pure helpers for summary counts, filtering and FIT display.
- **`components/reliability-standards/FailureModesStep.tsx`** (new, replaces `Phase3Review.tsx`): D8.
- **API and types:** `getFailureModes`, `setModeInput`, `ModesView`, `ModeRow`, `pendingModes`.
- **`lib/acceleration/specAdapter.ts` / `iecAdapter.ts`, `SpecSectionInputs.tsx` / `IecSectionInputs.tsx`, `sections.ts`:** the modes section and gap removed (D6).
- **`AccelerationStep.tsx`:** the λ_op total (D8).
- **`Phase4Simulation.tsx`:** the pending-λ wording (D9, D10).

## 5. Out of scope
- The golden-run backfill itself (feature 10).
- Placeholder rows for drafts in the FMEDA sheet.
- Moving Add-failure-mode out of the FMEDA sheet.
- Deleting an added mode.
- Mode splits from a norm other than IEC 61709 Annex A.
