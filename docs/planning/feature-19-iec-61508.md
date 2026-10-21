# F19: IEC 61508 as a second functional-safety standard

**Status:** Decisions taken and go given 2026-10-21. In development on branch `feature/iec-61508` (both repos, local only, nothing pushed).
**Repos:** backend-reliability-standards, slikworks-frontend. Base: the batch 13-18 heads (`feature/batch-13-17` locally = what is pushed to `feature/collaboration` / `develop`).
**Tracker rows:** [feature-batch-2026-10.md](feature-batch-2026-10.md), IDs F19-*.

## Intent

Today every SB FMEDA document is ISO 26262. The user wants to pick the functional-safety standard when the document is created: ISO 26262 or IEC 61508.

The whole flow stays the same up to the FMEDA step: base failure rate, mapping, failure modes, simulation, acceleration, effects and measures. Under IEC 61508 two steps change:

- **FMEDA sheet.**
  - Unchanged columns: ID, component failure rate, FM distribution, failure rate for the FM, local effect, global effect, safety measure, safety measure DC, status, recommended action.
  - New judgement columns: Safe or Dangerous, and a rationale.
  - New computed columns: λ_DD, λ_DU and λ_S.
  - The 26262 latent block and DPF go away.
- **Metrics.** The metrics are SFF and the maximum SIL it supports, from IEC 61508-2 Tables 2 and 3. They are worked out from the element type (A/B), the hardware fault tolerance (0/1/2) and the target SIL (1-4). The user enters those three inputs the first time they open Metrics and can edit them afterwards.

## As-is (verified in code 2026-10-21)

- **No functional-safety field exists anywhere.**
  - ISO 26262 is implied only by these:
    - the AI system prompt (`fmeda_ai_service.py:71-74`, "automotive electronics under ISO 26262");
    - the residual/latent columns;
    - the SPFM/LFM/PMHF metrics.
  - The document "norms" (`baseNorm`, `operatingNorm`, `modesNorm`) are reliability data books, not safety standards.
- **Closest precedent:** `analysisMode` (`app/models/reliability_document.py:113-124`). It is fixed at creation and defaulted on read in `_to_api` (`reliability_document_repo.py:102`). The backend branches on it in `_require_document`, `fmeda_sync._analysis_mode` and the AI prompt. On the frontend it is an optional field read through a `getAnalysisMode()` default.
- **No SPF/RF/MPF classification.** A row has two booleans, `residualSafetyViolation` (AI) and `latentSafetyViolation` (user).
- **Coverage is a word, not a number:** None/Low/Medium/High.
  - Residual factors: 0 / 0.6 / 0.9 / 0.99 (`fmeda_math.py:20-27`).
  - These are exactly the IEC 61508-2 Table A.1 DC bands (low 60 %, medium 90 %, high 99 %), so "safety measure DC stays the same" holds with no conversion.
- **Rates.** `apply_rates()` (`fmeda_sheet_service.py:157-176`) calls `row_failure_rates()` and `dpf_detected()`; all rates are server-computed. The PUT (`fmeda_sheet.py:336-388`) restores `_GENERATED_COLUMNS`, works out `residualSource`, and recomputes.
- **Metrics:**
  - computed per system effect (`fmeda_metrics.py:21-147`);
  - external, orphaned and incomplete rows are handled explicitly;
  - the response is an untyped dict;
  - lifetime is a query parameter, not stored;
  - there is no ASIL target and no pass/fail.
- **Row granularity.** A row is (failure mode x pin x system effect), so one failure mode appears once per effect. Summing across effects double counts, which is why metrics are per effect.
- **Document mutability.**
  - `DocumentUpdate` takes only name and status, and the frontend `updateDocument` PATCH has no caller.
  - No persisted store exists for metrics inputs.
- **Frontend:**
  - Create modal: `app/(main)/projects/[projectId]/reliability-standards/page.tsx:517-662`.
  - Steps: `[documentId]/page.tsx:434-580`. The Metrics description is hardcoded "SPFM · LFM · PMHF" (:571).
  - Sheet: `components/reliability-standards/FmedaSheetPhase.tsx`.
    - The header is hardcoded at :336-353 and the cells at :375-407.
    - The edit drawer is at :525-741.
  - Metrics: `components/reliability-standards/FmedaMetricsPhase.tsx`.
  - Types: `types/fmedaSheet.ts`, `types/reliabilityStandards.ts`.
  - Snapshots (route `app/api/snapshots/route.ts:740-790`, viewer `settings/snapshots/[snapshotId]/page.tsx:1485-1643`) hard-code the norms and the residual/latent columns.
  - `ModeEditorPanel.tsx:487` says "Counts in SPFM, LFM and PMHF".
- **Exports:** the Excel export (`fmeda_export.py`) hard-codes `_FMEDA_COLUMNS`, `_METRICS_COLUMNS` and `_FOOTER_ROWS`. ReqIF (`reqif_export.py:196-197`) links the residual and latent measures. There is no PDF.

## Proposed design

### Document

- New field `safetyStandard: "ISO26262" | "IEC61508"`.
  - Set in `DocumentCreate` and fixed after creation, like `analysisMode`.
  - Defaulted to `ISO26262` on read, so existing documents need no migration.
- New field `iec61508: { elementType: "A"|"B", hft: 0|1|2, targetSil: 1|2|3|4 } | null`.
  - Null until the first Metrics visit.
  - Written by `PUT /reliability-standards/{id}/iec61508`. That route returns 422 on an ISO 26262 document and validates the ranges.
  - Only the inputs are stored. The verdict is always computed, never stored, so it cannot go stale.

### FMEDA row (IEC 61508 documents only)

- New judgement field `failureClass: "safe" | "dangerous"`, plus `"noEffect"` if D19-1 says so.
  - A dedicated enum rather than reusing `residualSafetyViolation`: it keeps the 61508 meaning explicit and leaves room for a third value.
- **Reused as-is:**
  - `residualRationale` (rationale);
  - `residualSafetyMeasureId`/`Name` (safety measure);
  - `residualCoverage` (DC band);
  - `residualSource` (ai/user/unavailable provenance);
  - `status` and `recommendedAction`.

  Sync, provenance, F13 mode overlays, ReqIF measure links and the AI "keep the user's judgement" rules then work unchanged.
- **New computed fields** `lambdaS`, `lambdaDD` and `lambdaDU`, in FIT. A field is `null` (N/A) when it does not apply:

| failureClass | λ_S | λ_DD | λ_DU |
|---|---|---|---|
| safe | λ_FM | N/A | N/A |
| dangerous | N/A | λ_FM x DC | λ_FM x (1 - DC) |
| noEffect (if D19-1) | N/A | N/A | N/A (excluded from SFF) |

  - DC is the band factor (None 0, Low 0.6, Medium 0.9, High 0.99).
  - A dangerous row with no measure gives λ_DD = 0 and λ_DU = λ_FM. Those are real zeros, not N/A.
- **Unassessed rows** (AI failed, or no verdict) default to dangerous with DC None. All of λ_FM then lands in λ_DU. This mirrors today's pessimistic `residualSafetyViolation=True`.
- **Hidden under 61508:** the latent block (`latentSafetyViolation`, latent measure and coverage, `latentFailureRate`) and `dpfDetected`. These fields stay in the model, unused.
- **Safe rows:** the safety measure and DC are shown N/A and greyed. The stored values are kept, so flipping back to dangerous restores them.
- **Code changes:**
  - `fmeda_math.iec61508_rates(base, failure_class, coverage) -> (S, DD, DU)`.
  - `apply_rates` branches on the document's standard.
  - `_GENERATED_COLUMNS` gains the three λ fields.
  - `_residual_source` also compares `failureClass`.

### AI fill

- A second system prompt and task in `fmeda_ai_service.py`.
  - The system prompt reads: "functional-safety engineer completing an FMEDA under IEC 61508", with no automotive wording.
  - The task asks for `failureClass` (safe or dangerous, plus noEffect if D19-1), a rationale, a `safetyMeasureId` from the user's list, and a `coverage` band.
  - The prompt carries the IEC 61508-4 definitions:
    - dangerous: can put the safety function in a failed state or prevent it from acting on demand;
    - safe: leads to a spurious trip, or moves to the safe state;
    - no effect: neither of the above.
  - It asks for the measure only on dangerous rows.
- Validation mirrors today's code:
  - an unknown class gives the unassessed default;
  - an unknown measure id is dropped;
  - an unknown band becomes None.
- The standard is passed down through `generate_sheet` and `sync_component_rows`, which today pass only `simulated=`.

### Metrics

- **New module** `app/services/iec61508.py`. It holds:
  - the Table 2 (type A) and Table 3 (type B) lookups as data;
  - `max_sil(element_type, hft, sff) -> 0..4`, where 0 = "not allowed";
  - `required_sff(element_type, hft, target_sil)`, giving the lowest band that reaches the target, or "not reachable at this HFT" plus the HFT that would reach it.
- **One system SFF** (D19-2): each (component, mode key, pin) counted once through its worst row (see Decisions):
  - `SFF = (Σλ_S + Σλ_DD) / (Σλ_S + Σλ_DD + Σλ_DU)`;
  - the same external, orphaned and incomplete handling as today;
  - a zero denominator gives SFF `null` ("no data"), never 100 %;
  - bands are compared on the unrounded value. The display is truncated, not rounded, so 89.96 % never shows as "90.0 %" in the 60-90 band.
- **Response.** `GET .../fmeda/metrics` branches on the standard; under 61508 it returns one system-level object (the `Iec61508Metrics` shape in the Contract section), carrying:
  - `{ sumS, sumDD, sumDU, sff, band, maxSil, targetSil, meetsTarget, requiredSff, duBudget, topDuContributors[] }`;
  - `duBudget` is the largest Σλ_DU that would still meet the required SFF, so the gap can be stated in FIT;
  - `topDuContributors` lists the rows with the largest λ_DU, which are where a safety measure gains the most.

  The table itself ships in the response, so the frontend never keeps a second copy. Both metrics shapes get Pydantic response models.
- The lifetime input is not used under 61508. PFDavg and PFH are out of scope (see below).

### Exports

- **Excel:**
  - a 61508 FMEDA column set: ID ... global effect, Safe/Dangerous, rationale, safety measure, DC, λ_DD, λ_DU, λ_S, status, recommended action;
  - a 61508 metrics sheet: inputs, per-effect sums, SFF, band, max SIL, target, verdict, required SFF, λ_DU budget;
  - footer notes cite IEC 61508-2 Table 2 or 3.
- **ReqIF:** link the safety measure only on dangerous rows, and never a latent link.

### Frontend

- **Create modal.** A "Functional safety standard" dropdown (Select): "ISO 26262 (automotive)" or "IEC 61508 (industrial / general)". It is added to the `createDocument` payload and covered by the existing "fixed after creation" note.
- **Document page:**
  - a standard badge next to the norms in the header;
  - the Metrics step description becomes "SPFM · LFM · PMHF" or "SFF · SIL";
  - `safetyStandard` is passed to the FMEDA and Metrics steps.
- **FMEDA sheet.** Refactor the hardcoded header and cells into one column config per standard (`lib/fmeda/columns.ts`), and branch the drawer:
  - classification segmented control;
  - rationale;
  - measure;
  - DC select showing the %;
  - read-only λ_S, λ_DD and λ_DU;
  - status;
  - recommended action.

  `ResidualPatch`, `isJudgement` and `rateInputKey` gain `failureClass`.
- **Metrics.** Split into `Iso26262Metrics` (today's code) and `Iec61508Metrics`.
  - A first-visit modal appears when `document.iec61508` is null. It cannot be dismissed without values, because no SIL verdict is possible without them.
  - An "Edit system parameters" button reopens the modal.
  - Each effect shows an SFF card, the SIL verdict, the gap in FIT, and the Table 2 or 3 grid with the current cell highlighted and the target row marked.
- **Copy elsewhere.** The text in `ModeEditorPanel` (external sources "count in SPFM, LFM and PMHF") becomes standard-aware.
- **Snapshots.** The route freezes `safetyStandard` and `iec61508`; the viewer gets a 61508 column set and a 61508 metadata panel.

## UI sketch

```
Create New Document
  Name                         [ Motor drive board        ]
  Analysis path                ( Simulation | Standards only )
  Functional safety standard   [ IEC 61508 (industrial)  v ]   <- new
  Base failure rate (λ_ref)    [ SN 29500               v ]
  Operating failure rate       [ SN 29500               v ]
  Failure mode split           [ IEC 61709              v ]
  These standards and the environment are fixed after creation.
```

```
FMEDA (IEC 61508)
ID | λ comp | FM dist | λ FM | Local effect | Global effect | Safe/Dangerous | Rationale | Safety measure | DC        | λ_DD  | λ_DU  | λ_S  | Status      | Recommended action
R1 | 2.0    | 40 %    | 0.80 | Vout high    | Loss of trip  | Dangerous      | ...       | Window comp.   | High 99 % | 0.792 | 0.008 | N/A  | In Review   | -
R1 | 2.0    | 60 %    | 1.20 | Vout low     | Loss of trip  | Safe           | ...       | N/A            | N/A       | N/A   | N/A   | 1.20 | Completed   | -
C3 | 1.0    | 100 %   | 1.00 | none         | Loss of trip  | Dangerous      | ...       | (none)         | None 0 %  | 0     | 1.00  | N/A  | In Progress | Add a measure
```

```
Metrics (IEC 61508)                         Type B · HFT 0 · target SIL 2   [Edit system parameters]
Loss of trip (safety function)
  Σλ_S 1.20 FIT   Σλ_DD 0.79 FIT   Σλ_DU 1.01 FIT
  SFF 66.4 %   -> band 60 % - < 90 %   -> max SIL 1   ✗ target SIL 2 not met
  Need SFF >= 90 %: Σλ_DU must drop to <= 0.30 FIT (now 1.01). Largest λ_DU: C3 1.00, R1 0.008
  Table 3 (type B)        HFT 0         HFT 1   HFT 2
    < 60 %               Not allowed    SIL 1   SIL 2
    60 % - < 90 %        [SIL 1]        SIL 2   SIL 3
    90 % - < 99 %         SIL 2 (target)  SIL 3   SIL 4
    >= 99 %               SIL 3         SIL 4   SIL 4
```

## SIL tables (IEC 61508-2:2010, from the user's screenshots)

| SFF | A HFT0 | A HFT1 | A HFT2 | B HFT0 | B HFT1 | B HFT2 |
|---|---|---|---|---|---|---|
| < 60 % | SIL 1 | SIL 2 | SIL 3 | Not allowed | SIL 1 | SIL 2 |
| 60 % - < 90 % | SIL 2 | SIL 3 | SIL 4 | SIL 1 | SIL 2 | SIL 3 |
| 90 % - < 99 % | SIL 3 | SIL 4 | SIL 4 | SIL 2 | SIL 3 | SIL 4 |
| >= 99 % | SIL 3 | SIL 4 | SIL 4 | SIL 3 | SIL 4 | SIL 4 |

Targets that no SFF can reach at a given HFT:
- Type A, HFT 0: SIL 4 (needs HFT 1).
- Type B, HFT 0: SIL 4 (needs HFT 1).
- The verdict says so instead of naming a band.

## Edge cases

- An existing document has no `safetyStandard`: it reads as ISO 26262, with no visible change.
- 61508 metrics opened before any sheet exists: the inputs modal still appears and is saved; each effect shows "no data".
- Every row safe: SFF 100 % is a real result. Show the sums so it is clearly not "no data".
- Placeholder (incomplete) rows have zero rate, so they do not move SFF. The incomplete banner says the SFF is not final.
- External source rows (F15) are left out of SFF, as they are left out of SPFM today.
- A custom mode (F13) or a sweep variant (F14) behaves like any other row.
- Regenerate keeps the user's judgements under the same rules as today (`residualSource` "user" wins).
- Excel export before the inputs are set: the metrics sheet shows SFF and "system parameters not set" instead of a verdict.

## Out of scope (first cut)

- PFDavg / PFH (random hardware failure probability) and the route 2H requirements.
- Splitting λ_S into λ_SD/λ_SU, and the Table 3 NOTE 5 combination rule for redundant elements. This tool works on one element, so the HFT is user-entered.
- Switching the standard of an existing document. A switch would need either "copy as new document" or re-assessing every row.
- An organisation-wide default standard.

## Decisions (user, 2026-10-21: "all the recommendations sound good")

- **D19-1** Three classes: Safe / Dangerous / No effect. No effect: all three λ columns N/A, row left out of SFF.
- **D19-2 (revised after the user's question)** ONE system SFF, not per effect. Rows are (mode x pin x effect) and each carries the mode's full rate, so the SFF counts each (componentId, failureModeKey, pin) group once, through its worst row: dangerous > safe > noEffect; among dangerous rows the lowest DC; ties -> lowest rowNumber. Other rows of the group are marked `sffExcludedBy` = the counted row's id and the sheet says "not counted". Element type, HFT and target SIL are entered once per document. With one global effect (the usual 61508 case) nothing is excluded.
- **D19-3** Standard locked after creation.
- **D19-4** Safe / no-effect rows: safety measure and DC shown N/A and greyed; stored values kept.
- **D19-5** The inputs modal cannot be dismissed without values.
- **D19-6** DC stays the None/Low/Medium/High bands (0/60/90/99 %).

## Contract (shared by the parallel implementers)

Foundation already in code (controller, 2026-10-21):
- backend `app/models/reliability_document.py`: `SafetyStandard`, `Iec61508Inputs {elementType A|B, hft 0..2, targetSil 1..4}`, `DocumentCreate.safetyStandard` (default ISO26262), `Document.safetyStandard`, `Document.iec61508`.
- backend `app/models/fmeda_sheet.py`: `FmedaRow.failureClass`, `lambdaS`, `lambdaDD`, `lambdaDU`, `sffExcludedBy`.
- frontend `types/reliabilityStandards.ts`: `SafetyStandard`, `SAFETY_STANDARD_OPTIONS`, `Iec61508Inputs`, `getSafetyStandard()`, document fields.
- frontend `types/fmedaSheet.ts`: row fields, `FailureClass`, `FAILURE_CLASSES`, `DC_FACTOR_61508`, `Iec61508Metrics` (the exact metrics JSON shape the backend returns).

API:
- `POST /projects/{pid}/reliability-standards` accepts `safetyStandard`; GET returns it (default ISO26262) and `iec61508` (null until set).
- `PUT /reliability-standards/{id}/iec61508` body `Iec61508Inputs` -> the updated `Document`. 404 unknown doc, 422 on an ISO 26262 doc or out-of-range values.
- `GET /reliability-standards/{id}/fmeda/metrics`: ISO 26262 -> today's dict plus `"standard": "ISO26262"`; IEC 61508 -> exactly the `Iec61508Metrics` shape.
- `app/services/iec61508.py`: `BANDS`, `SIL_TABLE`, `band_index(sff)`, `max_sil(element_type, hft, sff)`, `required_sff(element_type, hft, target_sil)`, `rates(base, failure_class, coverage) -> (S, DD, DU)`, `mark_sff_representatives(rows)` (sets `sffExcludedBy` in place on dict rows), `compute_metrics(rows, effects, inputs) -> dict`.
- AI: `FmedaAiService.fill_rows(..., standard="ISO26262")`; under IEC61508 it writes `failureClass` and the residual rationale/measure/coverage/source fields. Unassessed -> dangerous, coverage None, source "unavailable".
- Excel: `build_fmeda_workbook(..., standard=..., iec61508_metrics=...)` picks the 61508 column set and metrics sheet. ReqIF links the measure only on dangerous rows of a 61508 sheet and never a latent link there.
- On 61508 rows the server derives `residualSafetyViolation = failureClass == "dangerous"` and sets residualFailureRate / latentFailureRate / dpfDetected to 0.

## Verification

- **pytest:**
  - `iec61508_rates` for each class and band;
  - all 24 table cells plus the band boundaries (59.999, 60, 89.999, 90, 98.999, 99);
  - `required_sff` and the unreachable cases;
  - SFF with zero rows, all-safe, external, orphaned and incomplete rows;
  - create and default of `safetyStandard`;
  - the PUT recomputes λ_S/λ_DD/λ_DU and keeps user judgements;
  - the inputs PUT returns 422 on a 26262 document;
  - the AI 61508 prompt and validation, with the LLM mocked;
  - the 61508 Excel columns and metrics sheet;
  - ReqIF links only dangerous rows;
  - every existing 26262 test passes unchanged.
- **API e2e (local Mongo, never the preview DB):**
  - create a 61508 document;
  - import the BOM;
  - go through base, modes, effects and generate;
  - set the inputs;
  - check that the metrics match a hand calculation.
- **Browser:**
  - create one document per standard;
  - the 26262 document looks exactly as today;
  - in the 61508 document:
    - the sheet columns and drawer;
    - flipping safe/dangerous moves λ between columns;
    - the first-visit modal;
    - editing the inputs changes the verdict and the highlighted cell;
    - Excel export;
    - snapshot.

## As built (2026-10-21)

Branch `feature/iec-61508` in both repos, committed locally, not pushed.

- Backend: `app/services/iec61508.py` (tables, bands on SFF rounded to 9 decimals, `rates`, `live_rows` / `annotate_sff` as the one source of the "counted in SFF" mark, `compute_metrics`); `apply_rates(sheet, standard, effect_ids)`; standard threaded through generate, PUT, sync and add-mode; GET /fmeda re-marks against the current effects; `PUT /reliability-standards/{id}/iec61508`; 61508 AI prompt (a measure and DC only on dangerous rows, unknown measure -> DC None); 61508 Excel columns + metrics sheet; ReqIF dangerous-only links. ISO 26262 AI calls, Excel and ReqIF output are byte-identical to before.
- Frontend: standard dropdown on create, header badge, column config per standard (`lib/fmeda/columns.ts`), 61508 drawer, `Iec61508MetricsView` + `SystemParametersModal` (forced on first visit for editors only; viewers see a banner), SIL grid from the response, snapshots.
- Tests: backend `tests/test_iec61508*.py` (165 incl. the opt-in live-AI test, `RUN_LIVE_AI=1`), `tests/conftest.py` pins every test run to the local mongod; full suite 4680 passed, 14 pre-existing taxonomy failures. Frontend tsc clean, 228 unit tests.
- Reviewed by independent backend and frontend reviewers; fixed: stale counted marks after an effect delete, band-edge float noise, viewers could set the system parameters, the target marker in the SIL grid, test runs able to reach the .env database at startup.
- Open: browser end-to-end pass; backend has no role check on the inputs PUT (like every other route in this service).
