# Feature 4 — ReqIF Import / Export (Simulation-Based FMEDA)

**Status:** ✅ Scoped & approved (2026-08-31). Implementation deferred until green-lit. **Scoped without clarifying questions per user instruction — assumptions are stated explicitly below.**

## Goal
- **Import:** parse a (dummy) ReqIF file to create **System Effects (SE)** and **Safety Measures (SM)** in the Effects phase.
- **Export:** emit **Failure Mode → Safety Measure** links as ReqIF (the FM→SM mapping lives on the FMEDA sheet).
- **UI:** replace the loose Effects-phase entry buttons with **HARA-style "Actions" dropdowns**.
- Dummy / MVP now; the pipeline is built to extend toward real requirements-management interchange later.

## Decisions & assumptions (locked; adjust any if desired)
| Topic | Decision |
|---|---|
| Import placement | **Effects phase** — an "Import ReqIF" action in the Actions dropdown; parses SE **and** SM from one file, routes each to its list via a review modal. |
| Export placement | **FMEDA sheet phase** — a ReqIF export in an **Export dropdown shared with the Feature-3 Excel export** (FM→SM lives on `FmedaRow`, not the effects lists). |
| Import library | Python **`reqif`** (strictdoc, Apache-2.0) — tolerant parser + `value_stripped_xhtml` helper. Pin the version (0.1.0, pre-1.0). |
| Export builder | **lxml** element tree (precise namespace/ordering control; `reqif` brings lxml transitively), **validated in tests with `reqif validate --use-reqif-schema`**. |
| File flavor | Plain **`.reqif`** (XML) for MVP — no `.reqifz`/embedded images. |
| Classification | Import tells SE from SM by **`SPEC-OBJECT-TYPE` `LONG-NAME`** ("System Effect" / "Safety Measure"); lenient fallback presents unmatched objects for manual routing. |
| Relation semantics | `SPEC-RELATION` type **"mitigatedBy"**, **SOURCE = Failure Mode, TARGET = Safety Measure**. |
| Review before add | ReqIF-imported rows are **candidates** (source `"reqif"`) shown in the existing review-modal pattern; nothing persists until the user confirms + autosave fires. |
| Excel import | **Does not exist today** in this phase. Included as a **disabled "Import Excel" stub** in the dropdown (HARA-style); wiring a real SE/SM Excel parser is a small optional follow-up. |

## ReqIF format primer (condensed — full research in session notes)
- **OMG standard**, current **v1.2** but the **XSD is frozen at `20110401`** — namespace `http://www.omg.org/spec/ReqIF/20110401/reqif.xsd`, and `REQ-IF-VERSION` is written `1.0`. `.reqif` files are equivalent across 1.0.1/1.1/1.2.
- **`.reqif`** = one self-contained UTF-8 XML file. **`.reqifz`** = ZIP with `.reqif`(s) + attachment binaries (embedded images/OLE). MVP uses plain `.reqif`.
- **Structure:** `REQ-IF` → `THE-HEADER`(`REQ-IF-HEADER`) + `CORE-CONTENT`(`REQ-IF-CONTENT`) + optional `TOOL-EXTENSIONS`. `REQ-IF-CONTENT` children **in this schema order**: `DATATYPES` → `SPEC-TYPES` → `SPEC-OBJECTS` → `SPEC-RELATIONS` → `SPECIFICATIONS` → `SPEC-RELATION-GROUPS`.
- **Objects & links:** a requirement is a `SPEC-OBJECT` with a `TYPE`→`SPEC-OBJECT-TYPE-REF` and `VALUES` (`ATTRIBUTE-VALUE-STRING`/`-XHTML`/`-ENUMERATION`, each pointing to its `ATTRIBUTE-DEFINITION-*` via `DEFINITION`). A link is a `SPEC-RELATION` (`TYPE`, `SOURCE`, `TARGET`). A `SPECIFICATION` imposes a tree (`SPEC-HIERARCHY` nodes referencing objects) — **objects not in any specification are silently dropped by some importers**, so always emit one.
- **Rules that break strict importers if wrong:** element ordering (e.g. `SPEC-RELATIONS` before `SPECIFICATIONS`; `VALUES` then `TYPE` inside a `SPEC-OBJECT`); every Identifiable element needs a unique `IDENTIFIER` (GUID starting with letter/`_`) and a `LAST-CHANGE` dateTime; all `*-REF`s are string-equality (dangling ref = #1 corruption); XHTML in `THE-VALUE` must be well-formed and may use prefix `xhtml:` **or** `reqif-xhtml:` (accept both on read).
- **Interop:** use well-known attribute long-names **`ReqIF.Name`** (title) and **`ReqIF.Text`** (body) for clean mapping into DOORS/Polarion.

## Minimal shape we generate (FM→SM)
```
DATATYPES:  STRING (_dt-str), XHTML (_dt-xhtml)
SPEC-TYPES: SPEC-OBJECT-TYPE "Failure Mode" (_sot-fm: ReqIF.Name, ReqIF.Text)
            SPEC-OBJECT-TYPE "Safety Measure" (_sot-sm: ReqIF.Name, ReqIF.Text)
            SPEC-RELATION-TYPE "mitigatedBy" (_srt-mit)
            SPECIFICATION-TYPE "FMEDA Module" (_spt)
SPEC-OBJECTS:   one per distinct Failure Mode, one per distinct Safety Measure
SPEC-RELATIONS: SPEC-RELATION(mitigatedBy, SOURCE=FM, TARGET=SM) per FM–SM pair
SPECIFICATIONS: one SPECIFICATION whose SPEC-HIERARCHY lists every FM & SM object
```
(A full verified minimal `.reqif` example + the `reqif`-library import snippet were produced during research and should be pasted into the implementation ticket.)

---

## Part A — Import (SE + SM) → Effects phase

**Backend** (`backend-reliability-standards`):
- **New route** `POST /api/v1/reliability-standards/{document_id}/effects/import-reqif` (multipart `UploadFile`), mirroring the existing image-extract route (`app/api/v1/effects.py:174-235`): `verify_supabase_token`, size limit (~5 MB), parse, return candidates. **Returns `{ "systemEffects": [...], "safetyMeasures": [...] }`** with `source: "reqif"`, ids `se_<hex>` / `sm_<hex>`.
- **New service** `app/services/reqif_import.py`: `ReqIFParser.parse(tmp)` → build `{type id → LONG-NAME}` and `{attr-def id → LONG-NAME}` maps → classify each `SPEC-OBJECT` (SE vs SM by type long-name) → extract Title/Description (prefer `attr.value_stripped_xhtml`) → dicts. Inspect `bundle.exceptions`.
- **Dep:** add pinned `reqif` to `requirements.txt` (pulls `lxml`, `jinja2`, `xmlschema`, `openpyxl`).

**Frontend:**
- `lib/api/effects.ts`: add `importReqif(documentId, file)` → POST multipart (mirror `extractFromImage`, lines 54-71).
- `components/reliability-standards/EffectsPhase.tsx`: an **"Import ReqIF"** item in the Actions dropdown(s) → triggers a hidden file input → uploads → shows the **existing review modal** (`EffectsPhase.tsx:441-484`) **extended to list SE and SM candidates together** (checkbox opt-out) → `confirmExtract` appends selected to each list → autosave persists.
- `types/effects.ts`: add `"reqif"` to the `source` union (lines 12, 20); add label/color in `SOURCE_LABEL`/`SOURCE_COLOR` (`EffectsPhase.tsx:93-98`). Backend `source` is a free `str`, so no backend model change needed.

## Part B — Export (FM→SM) → FMEDA sheet phase

**Backend:**
- **New route** `GET /api/v1/reliability-standards/{document_id}/fmeda/export-reqif` in `app/api/v1/fmeda_sheet.py` (sibling to the Feature-3 xlsx export), `verify_supabase_token` + `_require_document`. Returns `StreamingResponse` (`media_type="application/xml"`, `Content-Disposition: attachment; filename="fmeda_{document_id}.reqif"`).
- **New service** `app/services/reqif_export.py` (lxml): read `FmedaSheetRepo(db).get(document_id)` rows + `EffectsRepo(db).get()` safety measures. **Dedupe** Failure Modes by `(componentName, failureMode)` and Safety Measures by id; emit a `SPEC-OBJECT` per distinct FM and SM (title=`ReqIF.Name`, description=`ReqIF.Text`), a `SPEC-RELATION` "mitigatedBy" for each row's **residual** and **latent** SM link, and a `SPECIFICATION` hierarchy listing all objects. **Stable GUIDs** derived from component/mode/SM ids so re-export is diff-stable. **Tolerate unresolved SM ids** (deleted SM leaves a stale `*SafetyMeasureId` on rows).
- **Tests:** validate output with `reqif validate --use-reqif-schema` and round-trip via `reqif passthrough`.

**Frontend:**
- `components/reliability-standards/FmedaSheetPhase.tsx`: add an **Export dropdown** (Menu) with **Excel (.xlsx)** [Feature 3] and **ReqIF (.reqif)** items (mirror HARA's export menu `HARARiskAssessmentTab.tsx:678-687`).
- `lib/api/fmedaSheet.ts`: add `exportReqif(documentId)` (authed blob fetch, mirror `faultSimulation.ts::downloadInstaller`); download via `lib/utils/helpers.ts::downloadFile`.

## Part C — Actions dropdown restructure (Effects phase UI)
Mirror HARA's Menu pattern (`components/hara/HARAHazardsOSTab.tsx:1137-1159`): `<Menu shadow="md" width={220-240}>`, target `<Button size="xs" rightSection={<IconChevronDown/>}>Actions</Button>`, `Menu.Label` section headers, icon'd `Menu.Item`s, disabled stubs for not-yet-built, red destructive items.

Replace the current inline header buttons with a per-panel Actions dropdown:
- **System Effects** → *Add Data:* Manual entry (`IconPlus`) · Import from FMEA (`IconLink`) · Extract from image (`IconPhoto`) · Import ReqIF (`IconFileCode`) · *(disabled)* Import Excel (`IconFileSpreadsheet`).
- **Safety Measures** → *Add Data:* Manual entry · Extract from image · Import ReqIF · *(disabled)* Import Excel. *(No FMEA import — SE only.)*

**Implementation note:** mount hidden `<input type="file">` refs **outside** the `Menu` and trigger via `ref.current?.click()` from `Menu.Item onClick` — a Mantine `FileButton` inside a `Menu.Item` unmounts before its change event fires (same gotcha handled in `Phase1Base.tsx`'s netlist upload). Per-row delete stays as-is (no bulk-delete in v1).

## Implementation surface (files)
**Backend** (`backend-reliability-standards`): `app/api/v1/effects.py` (+import-reqif), `app/api/v1/fmeda_sheet.py` (+export-reqif), new `app/services/reqif_import.py` + `reqif_export.py`, `requirements.txt` (+`reqif`).
**Frontend** (`slikworks-frontend`): `components/reliability-standards/EffectsPhase.tsx` (Actions dropdowns + review-modal extension + hidden inputs), `FmedaSheetPhase.tsx` (Export dropdown), `lib/api/effects.ts` (+importReqif), `lib/api/fmedaSheet.ts` (+exportReqif), `types/effects.ts` (source union).
**Reference/carry-over:** HARA `HARAHazardsOSTab.tsx` (Actions menu) + `HARARiskAssessmentTab.tsx` (Export menu); `ExportHARAModal.tsx::exportToReqIF` (frontend, string-template, export-only — shape reference only, superseded by the backend lxml builder).

## Out of scope (v1)
`.reqifz` / embedded images; guaranteed byte-perfect round-trip of foreign files; importing arbitrarily complex ReqIF (dummy-level classification only); a real Excel→SE/SM parser (disabled stub); bulk delete; per-row FM→SM link editing.

## Rough effort
Import (reqif lib + endpoint + review-modal extension) = **moderate** · export (lxml builder + endpoint) = **moderate** · Actions-dropdown restructure = **small-moderate** · `reqif` dep = **trivial**.
