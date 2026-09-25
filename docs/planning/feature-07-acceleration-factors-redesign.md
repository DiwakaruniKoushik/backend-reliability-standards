# Feature 7 — Acceleration factors step: one accordion per factor

**Status:** 🟢 Implemented (backend + frontend); verified in the browser (2026-09-25).
The browser check found one defect: every live preview returned 422, because the stateless `POST /failure-rate` needs the document's `environment`, which the save path stamps server-side. It was fixed in the frontend: both adapters' `build()` now carry `environment`, like the norms.
_Started 2026-09-25 · Last updated 2026-09-25_

**Mockup (locked):** `SLIKWORKS/_mockups/sbfmeda_acceleration_factors.html`. It is interactive and uses the real SN 29500 / IEC 61709 constants.
**Plan:** [`docs/superpowers/plans/2026-09-25-acceleration-factors-redesign.md`](../superpowers/plans/2026-09-25-acceleration-factors-redesign.md)

## 1. Intent (what was asked)
- Redesign the Acceleration factors step. Each component's standard already fixes its formula and inputs, so the page is built from them.
- Keep the Edit and Table (all) views and the component list on the left.
- In the edit panel, give each acceleration factor an accordion holding its fields. Some fields are auto-filled; the user fills the rest.
- Look professional: neutral colours as in the current app. User's feedback on the first draft: "too colorful".

## 2. As-is
Two separate operating steps, chosen by `operatingInputsKind(catalogue, operatingNorm)` in `[documentId]/page.tsx`:
- `Phase2Operating.tsx` (1,670 lines) handles IEC 61709 and Custom operating documents. It has Edit and Table views, a bulk compute with a report, and the calculation drawer.
  - One long form per component.
  - Family branches for relays, switches and lamps.
  - Separate forms for sources and for Custom λ_op.
- `Phase2SpecOperating.tsx` (450 lines) handles spec-driven standards (SN 29500). It has a list and a flat form, and no Table view.

Values appear only after Compute & save, which persists them.

## 3. Decisions
| # | Date | Decision | Why |
|---|------|----------|-----|
| D1 | 2026-09-25 | **One accordion per factor in the part's model**, in the canonical order `k, λ_op, π_T, π_U, π_I, π_Q, π_D, π_ES, π_S, π_W, modes`. The header shows the factor's value, or what it still needs. **Only the factors that still need input open by default**; the user opens the others. | User: "Lets have factors only needing input open, and the user can open later when he wants". |
| D2 | 2026-09-25 | **Each accordion has two columns: "You enter" and "From the standard".** The right-hand column is read-only: reference conditions, constants, floors and symbolic formulas. It comes from a new read-only endpoint `POST /failure-rate/factor-models`, built from the engine's **own** constant tables (SN `stress_models.yaml` via `sn.STRESS`, and the IEC 61709 family tables). There is no second copy of any number. | Visible whether or not the inputs are complete; it can never disagree with a result. |
| D3 | 2026-09-25 | **Voltage entry is chosen per component.** A part gives either U/U_max directly, or U_op plus U_max (U_rat), and the backend derives the ratio (`resolve_voltage`, unchanged). This applies to SN ratio groups and to the IEC 61709 ratio kinds (`ratio`, `ratio_transistor`, `ratio_cap`). Lamps always take both voltages; CMOS / absolute types always take U. | User: U/U_max differs by component, so the choice belongs to each component. |
| D4 | 2026-09-25 | **The panel header shows the name, the value and the part type only.** It keeps the "little operating experience" badge for bracketed SN rates. The standard, the λ_ref box and the BOM line are dropped; λ_ref sits in the equation strip. | User: the standard is known already; remove the excess information. |
| D5 | 2026-09-25 | **The calculation drawer stays** (`BreakdownDetails`, unchanged), opened from "Full calculation". | User: "The calculation drawer is fine". |
| D6 | 2026-09-25 | **Live values come from the server's stateless calculator.** Once a component has no gaps, the page POSTs `/failure-rate` about 350 ms after typing stops (`calculateFailureRate`, which exists and stores nothing). **Nothing is saved until Compute & save**, and the stored result is the server's. | User chose "Server calculator": exact numbers, one copy of the maths, and every family covered, including relay, switch and lamp tables. |
| D7 | 2026-09-25 | **Table (all) is the bulk editor.** The user ticks rows and sets θ, quality grade or drift once; each value applies only where the part's model uses that input. Single-field inputs can be edited inline; complex ones (θ methods, split voltage, relay/switch blocks) link to the Edit view. Further bulk-edit design is to be discussed later. | User: "Bulk edit is fine for now, but we'll discuss about that later on". |
| D8 | 2026-09-25 | **Neutral look.** The page uses the Mantine dark default, with violet only for primary buttons. Colour appears only for status: green = computed, orange = missing input, yellow = warning, grey = ready / unsaved. | User: "too colorful … make it look professional like how we had previously". |
| D9 | 2026-09-25 | **A single `AccelerationStep` serves both input kinds** through two pure adapters in `lib/acceleration/`: `spec` (SN 29500) and `iec` (IEC 61709, Custom operating and sources). It replaces `Phase2Operating.tsx` and `Phase2SpecOperating.tsx`. | One page, one behaviour; the pure adapters are unit-testable. |
| D10 | 2026-09-25 | **BOM hints.** The BOM import stores each row's Description as a draft-request hint, `bom_description`, next to the existing `parsed_family` / `needs_review` hints. The step then does two things: (a) it pre-fills U_max / U_rat from a rated voltage in the text ("63V" gives 63 V) and tags the field "from BOM"; (b) it *suggests* LL when the text says "long life". A suggestion takes one click and is never applied automatically. The hint is dropped once the component is computed (the request is replaced), and by then the value is in the stored voltage. | Keeps the rule that quality grade and drift are never defaulted. |
| D11 | 2026-09-25 | **Warnings (F6 D37) appear inside the accordion of the factor they concern**, matched by the message's quantity (θ → π_T, U → π_U, …). A warning that matches no factor sits at the top of the panel. | The warning sits next to the input that caused it. |
| D12 | 2026-09-25 | **Pure logic lives in `lib/acceleration/*.ts` and has unit tests** using `node:test`, run through `tsx` (already a devDependency): `npm run test:unit`. These are the frontend's first unit tests, and add no new dependency. | Request building has regressed repeatedly, as the Phase2Operating header comments record, so it should be pinned by tests. |
| D13 | 2026-09-25 | **Golden-run slots:** U_op fields carry an inert "golden run · planned" tag (F6 §5G). | Shows where the future backfill will land. |
| D14 | 2026-09-25 | **List states and filters.** Each row is in one of four states: `needs` (has gaps), `ready` (complete, never computed), `unsaved` (edited since the last save in this session) or `computed`. The list filters are All / Needs input / Computed / Warnings. | Matches the mockup. |

## 4. Architecture
**Backend (`backend-reliability-standards`).**
- `app/services/bom_parser.py::BomComponent.to_draft_payload` adds `request["bom_description"]` when the row has a description (D10).
- `app/standards/factor_models.py`: `describe(operating_norm, triple) -> dict | None`.
  - **SN:** built from `sn.base_row`, `sn.type_model` and `sn.STRESS`.
  - **IEC 61709:** built from `app.engine.taxonomy.lookup(...)` plus each family module's constants (`IC_CONSTANTS`, `DISCRETE_CONSTANTS`, `CAP_PI_T/CAP_PI_U`, resistor/inductor constants, `OPTO_EA1`, `RELAY_PI_T`, the lamp Table 61 points) and the `stress_factors` π_U/π_I constants.
- `app/models/factor_model.py`: `FactorReferenceOut`, `FactorDescriptionOut`, `FactorModelOut`, `FactorModelsRequest`, `FactorModelsResponse`.
- `POST /api/v1/failure-rate/factor-models`, body `{operating_norm, components: [triple]}`. It returns one model per requested triple, in order, with `found: false` for an unknown type. An operating norm other than `SN29500` / `IEC61709` returns 404.

**Frontend (`slikworks-frontend`).**
- `lib/acceleration/`:
  - `num.ts`, `types.ts`, `suggestions.ts`;
  - `specAdapter.ts` and `iecAdapter.ts`, both implementing `Adapter<F>`;
  - `sections.ts`: section meta, status, open defaults, warning attribution and row state;
  - `bulk.ts`, `latest.ts`: the stale-response guard.
  - Each module has a `*.test.ts`.
- `components/reliability-standards/acceleration/`:
  - `AccelerationStep.tsx`, the shell: forms, dirty flags, previews, bulk compute, drawer;
  - `ComponentList.tsx`, `EditPanel.tsx`, `FactorAccordion.tsx`, `EquationStrip.tsx`, `AccelerationTable.tsx`;
  - `SpecSectionInputs.tsx`, `IecSectionInputs.tsx`;
  - `usePreviewMap.ts`.
- `page.tsx` renders `<AccelerationStep>` for every operating kind.
- `Phase2Operating.tsx` and `Phase2SpecOperating.tsx` are deleted.

## 5. Behaviours worth pinning
- **A blank field is a gap, never 0.** This keeps the `numOrNull` rule: `Number("") === 0` once produced optimistic π_T.
- **U_max ≤ 0 in split mode is a gap**, so nothing divides by zero, and **W outside [0, 1] is a gap**.
- **A full-replace request carries forward** every field the Base and Mapping steps own: `base_component`, `component`, `element_count`, `lambda_die` / `lambda_package`, `source_kind`, `failure_mode`, and (IEC) the stored `quality_grade` / `drift_sensitive`.
- **A slow preview response for old inputs never overwrites a newer one.** A per-component sequence guard handles this.
- **Edits survive switching components and list refreshes.** Forms are kept per component id, and only a successful save clears the unsaved flag.

## 6. Out of scope
- The golden-run backfill of U_op / P (F6 §5G, Q28–Q33).
- Bulk edit beyond θ / grade / drift in Table (all), to be discussed later.
- Mapping-step ambiguity markers, which the user declined on 2026-09-25.

## 7. Open questions
- None blocking. Bulk edit will be discussed later (D7).
