# Feature 1 — BOM Upload (Simulation-Based FMEDA)

**Status:** ✅ Scoped & approved (2026-08-31). Implementation deferred until green-lit.

## Goal
Let a user populate the Phase-1 parts list of an SB-FMEDA by uploading a **Bill of Materials** (Excel/CSV), as a first-class alternative to SPICE-netlist upload and manual entry. A BOM alone can drive a complete **standards-based FMEDA** (FIT → failure modes → FMEDA sheet → metrics); a netlist stays optional and only unlocks Phase-4 SPICE fault-injection.

## Decisions (locked)
| Question | Decision |
|---|---|
| Positioning | **First-class source** — BOM is a peer to the netlist; standalone standards-FMEDA from a BOM, no SPICE required. |
| Upload UX | **Guided import modal** — drop file → auto-detect + editable column mapping → preview/confirm → import. |
| Qty / multiples | **Auto (both)** — expand listed designators into per-part rows; a quantity-only line becomes one row + Qty multiplier (λ×Qty at aggregation). |
| Metadata | Store **Manufacturer + MPN** as optional display-only passthrough (traceability; not engine inputs). |

## The boundary (why this shape)
A component row carries **no node/topology**. Topology for Phase-4 injection is derived from an uploaded netlist at sim time, joined to components by `component.name == netlist RefDes` (`app/engine/injection/netlist.py`). Therefore:
- **BOM drives:** Phase 1 (parts + λ_ref) → Phase 2 (λ_op) → Phase 3 → Effects → FMEDA sheet → Metrics — a full standards-based FMEDA, no SPICE. *(The no-simulation sheet + metrics generation that makes this actually work is scoped in [Feature 5 Part B](feature-05-reuse-and-standards-path.md).)*
- **BOM does _not_ drive:** Phase 4 SPICE injection. BOM-only parts plan as excluded `NO_NETLIST_ELEMENT` until a matching netlist is added.

## User flow (frontend)
1. Phase 1 "Base" toolbar gains an **"Import BOM"** button beside "Upload netlist" (`components/reliability-standards/Phase1Base.tsx`, toolbar ~L1246–1267).
2. **Guided import modal** (new component):
   - Drop `.xlsx/.csv`; parse client-side with `xlsx` (already installed) for preview.
   - **Auto-detect** headers → our fields via a synonym table; show an **editable mapping panel** (our field ← their column dropdown, pre-filled with the guess). Only **RefDes → name** is required; unknown columns ignored.
   - **Preview** the first N resulting rows + a summary (e.g. _"142 parts · 3 grouped lines → 27 rows · 2 qty-only lines → multiplier rows · 12 need a family"_). User can remap and re-preview.
   - **Import** → send raw file + confirmed mapping to the backend.
3. Imported parts appear as **draft rows** in the same autosaving grid; low-confidence classifications carry a **"needs review"** badge (same as netlist imports). User completes gaps → Phase 2 computes → … → Metrics.

Reuse the in-repo Dropzone+preview pattern: `components/scenario-generation/ExcelUpload.tsx` + `lib/api/scenarioGeneration.ts::uploadExcel`.

## Column mapping (our fields)
| Our field | Source | Required | Use |
|---|---|---|---|
| `name` | RefDes / Reference / Designator | ✅ | Unique key + netlist join key |
| `valueModel` | Value / Val / Model | — | Informational; classification signal |
| (classification) | Part Type / Category + Description + MPN | — | Deterministic + LLM → family/base-class |
| `manufacturer` | Manufacturer / Mfr | — | Passthrough (display/traceability) |
| `mpn` | MPN / Mfr Part # | — | Passthrough; classification signal |
| `quantity` | Qty | — | Expansion (designators) or multiplier |

## Parsing & expansion (backend)
- **RefDes → name** required.
- Grouped/range designators (`R1,R2,R3` / `R1-R3`) → **one row per part**.
- Qty>1 without designators → **one row + `quantity` multiplier**.
- Value → `valueModel`; Manufacturer + MPN stored as passthrough.

## Classification (backend, on import)
- Deterministic **Part-Type → IEC** (61709 family / 62380 base-class) synonym table first.
- Ambiguous/unknown rows → the **existing Anthropic classifier** (reuse `app/services/netlist_parser.py` classify infra, `_build_classify_system` ~L199), fed the row's Part Type + Description + MPN + Value.
- Writes `parsed_family` / `parsed_base_class` + `needs_review` onto the draft's `request`, mirroring the netlist route. Unresolved rows remain drafts to finish in-grid. **No LLM in the preview step** — classification runs on import.

## Backend changes
- **New route:** `POST /api/v1/reliability-standards/{document_id}/components/import-bom` (multipart: `file` + `mapping` JSON), mirroring `parse-netlist` (`app/api/v1/reliability_components.py` ~L160–334). Flow: read → sha256 → `parse(file, mapping)` → expand → classify → `create_draft_component` per row (skip existing RefDes) → `record_bom_import` → return `{created, skipped, needs_review, errors, warnings, duplicateOf}`.
- **New service:** `app/services/bom_parser.py` — carry over the Excel/CSV read + header-match skeleton from old `slikworks-fmeda-backend/app/services/bom_parser.py` (`EXPECTED_COLUMNS`, `parse_excel`/`parse_csv`/`_process_rows`); **drop** its MIL-HDBK-217F POC FIT/type data. Add designator expansion + qty logic.
- **New provenance:** `BomImport` model + repo mirroring `NetlistImport` (`app/models/netlist_import.py`, `app/repositories/netlist_import_repo.py`): filename, sha256, mapping, createdComponentIds, duplicateOf, skipped, warnings, statistics. Same-file duplicate detection.
- **Service methods:** reuse `reliability_component_service.create_draft_component` (~L210); add `record_bom_import` mirroring `record_netlist_import` (~L273). Norm/context stamping already exists (`_stamp_norms`, `_stamp_document_context`).
- **Model:** add optional `quantity:int = 1`, `manufacturer:str|None`, `mpn:str|None` to `Component` (`app/models/reliability_component.py` ~L263–289). Engine `request`/`breakdown` contract untouched.
- **Metrics/sheet:** honor `quantity` (λ×Qty) in aggregation — `app/services/fmeda_metrics.py::compute_metrics` (~L92) and FMEDA-sheet generation (`app/api/v1/fmeda_sheet.py`).
- **Deps:** add `openpyxl` to `requirements.txt` (xlsx; csv via stdlib).

## Coexistence (BOM ↔ netlist)
Both importers **skip creating a component whose RefDes already exists** in the document (reported as skipped) and always store their source file. This lets the workflow layer cleanly: BOM for parts+classification+metadata, then a netlist (matching RefDes) to unlock simulation — **no duplicate rows**.

## Frontend changes
- `components/reliability-standards/Phase1Base.tsx` — add "Import BOM" button + wire the modal; refresh grid via `onChanged()`.
- New `components/reliability-standards/ImportBomModal.tsx` (Dropzone + mapping + preview).
- `lib/api/reliabilityStandards.ts` — add `importBom(documentId, file, mapping)` mirroring `parseNetlist` (~L321–347); optionally `listBomImports`/`getBomImport`.
- `types/reliabilityStandards.ts` — add `BomImport` (mirror `NetlistImport` ~L462–516); extend `ReliabilityComponent` with `quantity/manufacturer/mpn`.
- Grid: show Qty where >1, and Manufacturer/MPN (optional columns or detail).

## Out of scope (v1)
- Merging/enriching an existing component from BOM metadata (we skip existing RefDes instead).
- BOM cost/lifecycle/RoHS fields.
- Post-import remapping (re-import instead).

## Rough effort
Backend route + `bom_parser` + classifier-adapter + `BomImport` = **moderate** · model + metrics Qty = **small-moderate** · frontend modal = **moderate** (pattern exists) · grid tweaks = **small**.

## Carry-over source
- `slikworks-fmeda-backend/app/services/bom_parser.py` — Excel/CSV parsing skeleton (reuse structure, drop FIT/type data).
