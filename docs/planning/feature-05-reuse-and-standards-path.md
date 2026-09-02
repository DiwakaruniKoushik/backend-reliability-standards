# Feature 5 — Reuse of an Analysis + Standards-only FMEDA path

**Status:** ✅ Scoped & approved (2026-08-31). Implementation deferred until green-lit.

Two related capabilities from one request. **Part B is cross-cutting — it's what lets Feature 1 (BOM-only) actually produce an FMEDA.**

## Goal
- **Part A — Reuse an existing SB-FMEDA:** import an already-analyzed component set (computed FIT/breakdowns) **+ its System Effects & Safety Measures** into another document, as an **add-on component source**, without recomputing FIT. Do **not** carry over the simulation runs, FMEDA sheet, or metrics (redone because the circuit changed).
- **Part B — Standards-only (no-simulation) FMEDA:** a parallel path to produce the FMEDA sheet + metrics **without** SPICE, with an AI variant that reasons *failure mode → possible effects → plausible measure/coverage* instead of from simulation evidence.

## Decisions & assumptions (locked; adjust any if desired)
| Topic | Decision |
|---|---|
| Reuse scope | **Same-project** documents (cross-project deferred; would need an access check). |
| Reuse fidelity | Copy computed components' `request` + `breakdown` **verbatim** (`status="computed"`), **no recompute** — one new service method (the repo already supports inserting a breakdown). |
| Norm gate | Reuse-computed **only if source & target share all four**: base/operating/modes norm **+ environment**. On mismatch → fall back to importing **as drafts** (re-classify + recompute under target norms). |
| Add-on semantics | Import **layers onto** the current document; **skip existing RefDes** (Feature-1 rule); fresh ids + order. |
| Effects/SM | **Union** into target (fresh ids, dedupe by title/name, `source="imported"`, preserve `linkedFmeaEffectId`). |
| Not carried | `fmeda_sheets`, `fault_simulation_runs`/`waves`, metrics, `netlist_imports`. |
| No-sim path selection | Explicit document-level **`analysisMode` ("simulation" \| "standards")** chosen at creation (default "simulation"). "standards" hides Phase 4 + uses the no-sim AI prompt. |
| No-sim math/metrics | **Unchanged** — coverage is a word chosen by AI/user; simulation was only *evidence*, never a computed number. |

---

## Part A — Reuse / import an existing analysis

### What carries over (copy rules)
| Item | Rule |
|---|---|
| Computed component | Copy `request` + `breakdown` **verbatim**, `status="computed"`, **no recompute**. |
| `mappingConfirmed` | Copy from source (already human-reviewed). |
| `valueModel`, quantity/manufacturer/mpn (Feature 1) | Copy. |
| `order` | Fresh (`next_order` append); never copy source order. |
| `_id` / RefDes (`name`) | Fresh `_id`; **skip if `name` already exists in target**, report as skipped. |
| Source drafts | Skipped (only `status=="computed"` rows import). |
| Effects / measures | Union into target, fresh ids, dedupe by title/name, `source="imported"`. |
| Sheet / sim runs / metrics / netlist imports | **Not copied** — redone in target. |

### Norm compatibility (the one real constraint)
A breakdown is computed under the source document's `baseNorm`/`operatingNorm`/`modesNorm`/`environment` (all immutable). The breakdown embeds the three norms **but not environment** — yet environment selects the Annex-A failure-mode column that produced `breakdown.modes`, so it matters too. **Gate:** compare all four; **equal → copy verbatim (computed); any differ → import as drafts** (re-enter Phase 2/Mapping, recompute under target norms). The component list + classification still carries over in the mismatch case.

### Backend
- **New service method** (e.g. `create_computed_component_verbatim`): calls `ReliabilityComponentRepo.create(request=<copied dict>, breakdown=<copied dict>, status="computed", …)` **without** the calculator and **without** `_stamp_norms` (assert norm-equality instead). The repo's `create()` already accepts `breakdown` + `status` — no repo change.
- **New endpoint** `POST /api/v1/reliability-standards/{target_id}/import-from/{source_id}` body `{ include: { components?, systemEffects?, safetyMeasures? } }`. Flow: resolve target+source (404) → norm-compat gate → copy computed components (skip existing RefDes, fresh id/order) → merge effects/SM via `EffectsRepo.get→union→replace` → **never touch** sheet/sim/metrics → return `{ createdComponents, skippedRefDes, mergedSystemEffects, mergedSafetyMeasures }`. Implement over this backend's existing repos/services (the Feature-2 Next.js snapshot gather targets the **legacy** `fmedas` model — not reusable here).
- **Optional provenance:** an `AnalysisImport` record mirroring `record_netlist_import` / the planned `BomImport`.

### Frontend
- `components/reliability-standards/Phase1Base.tsx` toolbar: add **"Import from existing analysis"** button beside "Upload netlist". Opens a **picker modal** → `reliabilityStandardsApi.listDocuments(document.projectId)` (exclude current) → choose source + include set → new `importFromAnalysis(targetId, sourceId, include)` → `onChanged()` refresh. Surface the norm-mismatch block/draft choice.
- `lib/api/reliabilityStandards.ts`: add `importFromAnalysis(...)`.

---

## Part B — Standards-only (no-simulation) FMEDA path

### Key finding
The pipeline **already generates a sheet with zero simulation.** `FmedaSheetService.generate(..., run=None)` is the default; with no completed run each real row gets `localEffect=NOT_SIMULATED`, `simulated=False`, `simulationDetected=None`, and **the AI still assesses every row**. Coverage/rates/metrics are simulation-independent (`fmeda_math.py`, `fmeda_metrics.py` read only coverage words + rates; `simulationDetected` feeds no number). So the risk isn't that a no-sim sheet fails — it's that today it feeds the AI a *"not simulated"* string under a *"circuit simulation observed"* heading. The no-sim **prompt variant** is the substantive change; the rest is selection plumbing + UI copy.

### The changes
1. **AI prompt variant** — `app/services/fmeda_ai_service.py`: add a no-sim branch to `_prompt` that **drops the "LOCAL EFFECT (what circuit simulation observed…)" block** and reframes the task as *failure mode → plausible system effect → would any listed measure detect it, at what coverage*. Keep the JSON schema, measure-id validation, and `_mark_unassessed` safety semantics **identical**. Thread a `mode`/`simulated` flag through `fill_rows(...)` and its two callers (`generate_sheet`, `add_failure_mode`). *(Enhancement: `fill_rows` currently ignores its `effects` param; the no-sim prompt could feed the full effects list so the AI reasons over which effects are possible.)*
2. **Path representation** — add **`analysisMode: "simulation" | "standards"`** to `DocumentCreate`/`Document` (`app/models/reliability_document.py`) + the frontend type. `generate_sheet` reads it to pick the prompt (and skip the run lookup). Default `"simulation"` (current behavior).
3. **Frontend stepper** — `app/(main)/…/reliability-standards/[documentId]/page.tsx`: make **`PHASE_SIMULATION` conditional** (mirror the existing `hasMappingStep` derived-index pattern) so the Fault-simulation step is hidden for a `"standards"` document.
4. **Copy tweaks** — reword the `FmedaSheetPhase.tsx` empty-state text and the `generateSheet` doc comment (both currently name simulation as an input).

### What stays the same
`generate()` (already handles `run=None`), `fmeda_math.py`, `fmeda_metrics.py`, the `FmedaRow`/`FmedaSheet` models, generate/PUT/metrics endpoint contracts, AI safety semantics (unassessed → full rate), autosave.

### Cross-feature links
- **Enables Feature 1:** a `"standards"` document + BOM upload → components → (no-sim) sheet → metrics. This is the mechanism behind Feature 1's "BOM drives Phase 1→3 → sheet → metrics."
- **Composes with Part A:** reuse a standards analysis's computed components into a **new simulation document** to add topology + simulate — i.e. the "upgrade path" instead of mutating `analysisMode` in place.

---

## Implementation surface (files)
**Part A backend:** `app/services/reliability_component_service.py` (verbatim copy method + import orchestration), `app/api/v1/reliability_components.py` or a new imports router (import-from endpoint), optional `AnalysisImport` model/repo. **Part A frontend:** `Phase1Base.tsx` (button + picker modal), `lib/api/reliabilityStandards.ts` (`importFromAnalysis`).
**Part B backend:** `app/services/fmeda_ai_service.py` (no-sim prompt + flag), `app/api/v1/fmeda_sheet.py` (pass mode to `fill_rows`; skip run lookup), `app/models/reliability_document.py` (`analysisMode`). **Part B frontend:** `[documentId]/page.tsx` (conditional simulation step), `types/reliabilityStandards.ts` (`analysisMode`), `FmedaSheetPhase.tsx` + `lib/api/fmedaSheet.ts` (copy). Document-create UI (list page) to pick the mode.

## Out of scope
Cross-project reuse; changing `analysisMode` after creation (to "upgrade" standards→simulation, reuse into a new sim document via Part A); selective per-component reuse UI beyond the include set; auto-suggesting norm-compatible source documents.

## Rough effort
Part A: verbatim-copy method + import endpoint + picker modal = **moderate**. Part B: no-sim AI prompt + `analysisMode` flag + conditional stepper + copy = **small-moderate** (the pipeline already tolerates no-sim).
