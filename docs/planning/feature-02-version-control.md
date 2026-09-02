# Feature 2 — Version Control (Simulation-Based FMEDA)

**Status:** ✅ Scoped & approved (2026-08-31). Implementation deferred until green-lit.

## Goal
Let a user **save and browse named versions** of an SB-FMEDA analysis, matching the platform's existing snapshots feature. **View-only** — the same capability the other six modules already have (no restore/diff, by decision).

## Decision (locked)
| Question | Decision |
|---|---|
| Scope | **Save & view (parity)** — carry over the existing view-only snapshots system; no restore/rollback/diff. |

## What exists in the platform (the thing we carry over)
- **One system:** the frontend **`snapshots`** Mongo collection, written by Next.js routes ([app/api/snapshots](../../../slikworks-frontend/app/api/snapshots)) directly into the shared DB. Used by `fmea | fmeda | hazop | stpa | hara | scenario`.
- **Manual "Save Version"** per analysis → **full JSON copy** of the whole analysis (gathered across its collections) with a monotonic `snapshotVersion`, optional `versionName`, `createdBy`, and `stats`.
- Browsed in **Settings → Snapshots** (`slikworks-frontend/app/(main)/settings/snapshots/`) — a global table + read-only viewer.
- **View-only:** no restore, no diff, no delete, no retention cap. The `POST /api/snapshots` route **gathers server-side** across collections (see `route.ts` STPA/HARA/HAZOP gather ~L416-443); the client just posts identifiers.

## Snapshot contents for SB-FMEDA (proposed)
All keyed by `documentId` in the shared DB:
- `reliability_documents` (envelope **+ embedded `effects`**)
- `reliability_components`
- `fmeda_sheets` (the generated sheet — already carries the sim verdicts `localEffect`/`simulationDetected`)
- `netlist_imports` — **freeze the netlist text into the snapshot** (avoids the existing system's "diagram re-read live / not truly versioned" gap)
- **Excluded:** `fault_simulation_runs` + `fault_simulation_waves` (heavy waveform data; the verdicts that matter are already in the frozen sheet). Runner infra (`runners`, pairing, jobs) is global — never snapshotted.

## Implementation surface (frontend only — no new backend)
- **`app/api/snapshots/route.ts`** (`POST` ~L296, `GET` list ~L128): add `reliability_standards` to the accepted `analysisType`; implement its **gather** (the four collections above) and `stats` (`componentCount`, `failureModeCount`, `rowCount = sheet rows`, `snapshotSizeKB`). Version bump reuses the existing "latest + 1" logic.
- **`app/api/snapshots/[snapshotId]/route.ts`**: returns the full snapshot payload generically — confirm it needs no special-casing for the new type.
- **SB-FMEDA page** `app/(main)/projects/[projectId]/reliability-standards/[documentId]/page.tsx`: add a **"Save Version"** button in the header, calling `snapshotsApi.create({ analysisType: "reliability_standards", analysisId: documentId, analysisName, projectId, versionName? })` — mirrors the button in `FMEDATabs.tsx`/`HAZOPTabs.tsx`. (Confirm the create payload contract: the route gathers, so the button passes identifiers only.)
- **`app/(main)/settings/snapshots/page.tsx`**: add the type to the SegmentedControl filter.
- **`app/(main)/settings/snapshots/[snapshotId]/page.tsx`** (viewer): add a **read-only render** for an SB-FMEDA snapshot (components table + FMEDA sheet + metrics). **This is the main frontend work.**

## Optional cleaner alternative (not required for parity)
Instead of the Next.js route reaching into SB-FMEDA's collections directly, add a read-only **gather endpoint** in `backend-reliability-standards` (mirroring STPA's `GET /analyses/{id}/snapshot`, `slikworks-STPA-backend/app/api/v1/analyses.py:218`) and have the route call it — keeps collection knowledge in the owning service. Deferred; parity uses the existing direct-gather pattern.

## Version counter
Use the snapshot's own `snapshotVersion` (per-analysis, monotonic), as every other module does. Leave `Document.version` inert (currently hardcoded `1`, never bumped).

## Out of scope (this feature)
Restore/rollback, diff/compare, delete, retention cap — **none exist in the platform today**. A "full version control (+ restore)" upgrade is a separate future feature (restore is net-new and best built inside `backend-reliability-standards`; see the fork discussed during scoping).

## Rough effort
Route gather for `reliability_standards` = **small-moderate** · "Save Version" button = **small** · read-only viewer render for SB-FMEDA = **moderate** · filter option = **trivial** · backend = **none**.

## Carry-over source
`slikworks-frontend/app/api/snapshots/**` — especially the multi-collection gather in `route.ts` (~L416-443) and the viewer in `settings/snapshots/`.
