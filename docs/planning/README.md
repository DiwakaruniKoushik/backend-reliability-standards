# SB-FMEDA — Feature Planning

Central planning index for features being added to **Simulation-Based FMEDA** (the "reliability standards" module). **Planning-only** — implementation is deferred until explicitly green-lit.

_Last updated: 2026-09-29_

## Where the module lives
- **Backend:** `backend-reliability-standards/` (FastAPI, Motor/MongoDB, Supabase auth). All routes under `/api/v1`. Frontend dev base URL: `NEXT_PUBLIC_RELIABILITY_STANDARDS_API_URL` (fallback `http://localhost:5010/api/v1`).
- **Frontend:** `slikworks-frontend/` — route `app/(main)/projects/[projectId]/reliability-standards/`, components in `components/reliability-standards/`, API in `lib/api/reliabilityStandards.ts`, types in `types/reliabilityStandards.ts`.
- **User-facing name:** _Simulation-Based FMEDA_ (the directory/route is `reliability-standards`).
- Distinct from: `slikworks-fmeda-backend/` (**old FMEDA**, MIL-HDBK-217F) and `slikworks-reliability-backend/` (**Reliability Analysis** — RBD/MTTF/warranty, railway).

## Architecture facts (shared context for all features)
- **Envelope + separate components:** the `Document` (`app/models/reliability_document.py`) is an envelope `{name, baseNorm, operatingNorm, modesNorm, environment, status, version}`. Component rows live in a **separate** Mongo collection `reliability_components` keyed by `documentId`. Effects, the FMEDA sheet, and simulation runs are further data attached to the document. **Any snapshot of an SB-FMEDA must capture document + components + effects + sheet + (optionally) sim runs.**
- **Taxonomy:** parts are classified by **IEC 61709** (operating) + **IEC 62380** (base/data-book) or **Custom** — _not_ MIL-HDBK-217F.
- **Phase flow (Mantine Stepper):** Base → [Mapping — 62380 only] → Acceleration factors (operating) → Failure-modes review → Effects & measures → Fault simulation → FMEDA sheet → Metrics.
  _Planned by feature 9:_ Base → [Mapping] → Failure modes → [Fault simulation] → Acceleration factors → Effects & measures → FMEDA → Metrics.
- **Topology boundary:** components carry no node/topology. Phase-4 SPICE injection derives topology from an uploaded netlist, joined to components by `name == RefDes`. A parts list alone (BOM) drives the standards path but not simulation.
- **Runner:** heavy SPICE runs on a paired local desktop runner (LTspice); the server computes detection/coverage.

## Features
| # | Feature | Status | Doc |
|---|---------|--------|-----|
| 1 | BOM Upload | ✅ Implemented (backend + frontend) | [feature-01-bom-upload.md](feature-01-bom-upload.md) |
| 2 | Version Control | ✅ Implemented (frontend-only, snapshots route + viewer) | [feature-02-version-control.md](feature-02-version-control.md) |
| 3 | Excel Export | ✅ Implemented (backend + frontend) | [feature-03-excel-export.md](feature-03-excel-export.md) |
| 4 | ReqIF Import/Export | ✅ Implemented (backend + frontend) | [feature-04-reqif-import-export.md](feature-04-reqif-import-export.md) |
| 5 | Reuse Analysis + No-Sim FMEDA | ✅ Implemented (5A reuse + 5B standards path, backend + frontend) | [feature-05-reuse-and-standards-path.md](feature-05-reuse-and-standards-path.md) |
| 6 | SN 29500 + pluggable standards architecture | 🟢 Implemented (backend + frontend), verified at the API level and in the browser; per-component warnings shown (D37) | [feature-06-sn29500-and-pluggable-standards.md](feature-06-sn29500-and-pluggable-standards.md) |
| 7 | Acceleration factors step: one accordion per factor | 🟢 Implemented (backend + frontend) | [feature-07-acceleration-factors-redesign.md](feature-07-acceleration-factors-redesign.md) |
| 8 | BOM upload pre-fills everything up to the failure modes | 🟢 Implemented (backend + frontend) | [feature-08-bom-prefill.md](feature-08-bom-prefill.md) |
| 9 | Failure modes from the part type, before λ (new step order) | 📝 Planned | [feature-09-modes-from-type.md](feature-09-modes-from-type.md) |
| 10 | Operating-point backfill from the golden run | 📝 Planned (after 9) | [feature-10-golden-run-backfill.md](feature-10-golden-run-backfill.md) |

### Implementation notes (what landed where)
- **Feature 3 (Excel):** `app/services/fmeda_export.py` + `GET .../fmeda/export`; frontend `exportSheet` in `lib/api/fmedaSheet.ts`, Export menu on `FmedaSheetPhase.tsx`, Export button on `FmedaMetricsPhase.tsx`. Tests: `tests/test_fmeda_export.py`.
- **Feature 4 (ReqIF):** `app/services/reqif_import.py` (uses the `reqif` library) + `POST .../effects/import-reqif`; `app/services/reqif_export.py` (lxml, validated with `reqif validate --use-reqif-schema`) + `GET .../fmeda/export-reqif`; dep `reqif==0.1.0`. Frontend: `importReqif`/`exportReqif`, Actions dropdowns + review modal on `EffectsPhase.tsx`, ReqIF item in the `FmedaSheetPhase.tsx` Export menu. Tests: `tests/test_reqif_import.py`, `tests/test_reqif_export.py`.
- **Feature 5A (reuse):** `ReliabilityComponentService.import_from_analysis` + `create_computed_component_verbatim` + `POST .../{target}/import-from/{source}`; frontend `importFromAnalysis` + `ReuseAnalysisModal.tsx` wired into `Phase1Base.tsx`. Tests: `tests/test_import_from_analysis.py`.
- **Feature 5B (standards path)** and **Feature 1 (BOM)** landed in earlier commits (F5B, F1.1, F1.2).
- **Feature 6 (SN 29500 + pluggable standards, backend):** catalogue `app/standards/catalogue.py` (`GET /standards`); providers `app/standards/providers.py`; SN data `app/engine/data/sn29500/*.yaml` (loader `app/engine/standard_data.py`), namely `base_rates_part{2,3,4}.yaml`, `stress_models.yaml`, `pivot_mapping.yaml`; forms `app/engine/forms.py`; stages `engine/stages/{base,operating}/sn29500.py`; endpoints `GET /failure-rate/base-taxonomy/SN29500`, `GET /failure-rate/operating-taxonomy/SN29500`. Per-component `warnings` vs method `flags` on every breakdown (D37; `tests/test_breakdown_warnings.py`). Tests: `tests/test_sn29500_*.py` (including `tests/test_sn29500_part2.py`, `tests/test_sn29500_part3.py`, `tests/test_sn29500_active_operating.py`), `tests/test_standard*.py`, `tests/test_legacy_paths_unchanged.py`.
- **Feature 6 (SN 29500 + pluggable standards, frontend):** `components/reliability-standards/Phase2SpecOperating.tsx` (operating inputs, including supply voltage and drift sensitivity) and `lib/standards/*` (catalogue-driven form helpers).
- **Feature 7 (acceleration step, backend):** `POST /failure-rate/factor-models`, built by `app/standards/factor_models.py` from the engine's own constant tables (SN `sn.STRESS`; the IEC 61709 family tables) with models in `app/models/factor_model.py`; the BOM import keeps each row's Description as the draft hint `request.bom_description`. Tests: `tests/test_factor_models.py`, `tests/test_factor_models_endpoint.py`, `tests/test_bom_parser.py`.
- **Feature 7 (acceleration step, frontend):**
  - `components/reliability-standards/acceleration/AccelerationStep.tsx` replaces `Phase2Operating.tsx` and `Phase2SpecOperating.tsx`. It includes Edit and Table (all), accordions per factor, live previews and bulk θ / grade / drift.
  - The pure logic lives in `lib/acceleration/*.ts`, with unit tests run by `npm run test:unit`.
- **Feature 8 (BOM prefill):** `app/services/bom_enrichment/` (`rules`, `candidates`, `ai`, `merge`, `pipeline`) runs inside `POST .../components/import-bom`; part data persists as the envelope's `partData` (`app/models/part_data.py`), patchable via `PATCH /components/{id}`. Tests: `tests/test_bom_*.py`, `tests/test_part_data.py`.

## Carry-over sources (other repos)
- **Old FMEDA** `slikworks-fmeda-backend/` — has BOM upload, MIL-HDBK-217F, and (likely) FMEDA Excel export.
- **FMEA / HARA / STPA / HAZOP** backends, **project-level** backend, and frontend `app/api/snapshots` — candidate sources for version-control patterns.
