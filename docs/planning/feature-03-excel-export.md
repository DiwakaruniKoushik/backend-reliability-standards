# Feature 3 — Excel Export (Simulation-Based FMEDA)

**Status:** ✅ Scoped & approved (2026-08-31). Implementation deferred until green-lit.

## Goal
Export the SB-FMEDA to a downloadable **`.xlsx`** — the FMEDA form sheet + the metrics — reflecting the analysis's current state.

## Decision (locked)
| Question | Decision |
|---|---|
| How generated | **Backend, minimal** — new backend endpoint; FMEDA + Metrics as clean tables with light styling (bold header, column widths, freeze panes, number formats); **no cover sheet, no components sheet**. |

## Findings (what exists)
**No `.xlsx` export exists anywhere in the platform** — every `openpyxl`/`pandas` use is import-side or test fixtures; the only real download endpoints emit CSV (lifecycle FSR export) or the runner-installer binary. So this is a **compose** job: reuse the proven download/stream patterns and add a new Excel-writing layer.
- **Endpoint/stream template:** `slikworks-lifecycle-backend/app/api/v1/fsr.py::export_fsrs` (Response + `Content-Disposition`) and — inside the target repo — `app/api/v1/runners.py::download_installer` (`StreamingResponse` + Supabase auth + `Content-Disposition`/`Content-Length`).
- **Frontend download flow:** `slikworks-frontend/lib/utils/helpers.ts::downloadFile` and the blob→anchor pattern in `components/requirements/TraceabilityStep.tsx` (~L429-445); authed-blob fetch in `lib/api/faultSimulation.ts::downloadInstaller` (~L129-148).
- **Target has neither** an export endpoint nor a spreadsheet dep — `openpyxl` will be added (house library across every sibling backend; `xlsxwriter` is used nowhere).

## Implementation surface

### Backend (`backend-reliability-standards`)
- **New route:** `GET /api/v1/reliability-standards/{document_id}/fmeda/export` in `app/api/v1/fmeda_sheet.py`, guarded by `verify_supabase_token` + `_require_document` (like the sibling routes). Query param `lifetimeHours: float = Query(10000, gt=0)` (match the metrics endpoint ~L317) so exported metrics equal what the UI shows.
- **Data assembly (reuse):** `rows = FmedaSheetRepo(db).get(document_id)` → if none, `400/409 "Generate the FMEDA sheet first"`; `effects = EffectsRepo(db).get(document_id)`; `metrics = compute_metrics(rows, systemEffects, lifetimeHours)` (`app/services/fmeda_metrics.py`).
- **Workbook:** `openpyxl.Workbook()` → `io.BytesIO`; return `StreamingResponse` (mirror `runners.py::download_installer` ~L148-181): `media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"`, `Content-Disposition: attachment; filename="fmeda_{document_id}.xlsx"`.
- **Deps:** add `openpyxl` to `requirements.txt`.

### Sheet "FMEDA" (one row per `FmedaRow`, from `app/models/fmeda_sheet.py`)
Columns, in order:
`Row # · Component · λ (FIT) · Failure Mode · α (%) · λ×α (FIT) · Local Effect · Simulated · Sim. Detected · System Effect · Residual Safety Violation · Residual Coverage · Residual Measure · Residual Rationale · Residual Source · Residual FIT · Latent Safety Violation · Latent Coverage · Latent Measure · Latent FIT · DPF Detected (FIT) · Status · Recommended Action`
- **Incomplete / "(not analysed)" rows** render **blank**, not `0` (server-owned placeholder rows).

### Sheet "Metrics" (one row per `systemEffectMetrics[]`)
`System Effect · Total FIT · Safety-Related FIT · Non-Safety FIT · Residual FIT · Latent FIT · DPF Detected · SPFM · LFM · PMHF (1/h) · Has Data`
- **Footer rows:** `lifetimeHours`, `orphanedRows{count, failureRate}`, `incompleteRows{count}`.
- Note the house SPFM convention: denominator is **total** rate (safety + non-safety), copied from old FMEDA (`fmeda_metrics.py` docstring L5-12) — export as-is.

### Light styling
Bold header (`Font(bold=True)` + `PatternFill`), `freeze_panes="A2"`, column widths, number formats (FIT `#,##0.000`; percent `0.0`; PMHF scientific `0.00E+00`).

### Frontend
- `lib/api/fmedaSheet.ts`: add `exportSheet(documentId, lifetimeHours?)` — authed `fetch` (`getAuthHeaders`) → `r.blob()` (mirror `faultSimulation.ts::downloadInstaller`; the JSON helpers there call `.json()`, so copy the blob variant).
- **Export button** in `components/reliability-standards/FmedaSheetPhase.tsx` (~L994) and `FmedaMetricsPhase.tsx` (~L191); download via `lib/utils/helpers.ts::downloadFile`. Disable until a sheet is generated.

## Column source of truth
`app/models/fmeda_sheet.py` `FmedaRow` (camelCase aliases; frontend mirror `types/fmedaSheet.ts`); metrics from `fmeda_metrics.compute_metrics`; coverage constants in `app/services/fmeda_math.py`.

## Out of scope (v1)
Cover/summary sheet, Components-breakdown sheet, rich conditional formatting, PDF export, exporting a specific saved version (exports current state only).

## Rough effort
Backend endpoint + workbook builder = **moderate** · frontend button + api = **small** · add `openpyxl` dep.

## Carry-over sources
Endpoint/stream: `slikworks-lifecycle-backend/app/api/v1/fsr.py` + `backend-reliability-standards/app/api/v1/runners.py`. Frontend blob flow: `slikworks-frontend/components/requirements/TraceabilityStep.tsx` / `lib/utils/helpers.ts::downloadFile`.
