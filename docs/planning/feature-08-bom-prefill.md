# Feature 8 — BOM upload pre-fills everything up to the failure modes

**Status:** 🟢 Implemented (2026-09-28), verified at the API level (live key) and in the browser.
_Started 2026-09-28 · Last updated 2026-09-28_

**Plan:** [`docs/superpowers/plans/2026-09-28-bom-prefill.md`](../superpowers/plans/2026-09-28-bom-prefill.md)
**Follows:** feature 6 §5F, where this is source C ("part data, per component; BOM or datasheet"). **Next:** the golden-run backfill (feature 6 §5G, source D).

## 1. Intent (what was asked)
The user, 2026-09-28:
- "make every field in acceleration factor filled if possible by the BOM upload. Also try to get the technology and sub type as well."
- "the user can upload a BOM and in the best case, almost everything till the failure modes are already prefilled, and he just has to fill some residual fields either as his input, or if there was a mismatch."

Success: a user imports a BOM, and each row arrives with:
- its base-standard type (class / technology / subtype) and its IEC 61709 mapping;
- every part-data input of the Acceleration step and the failure-mode inputs.

The user then fills only:
- operating-point and mission inputs;
- drift sensitivity;
- rows flagged as uncertain or contradictory.

## 2. As-is (2026-09-28, verified in code)
- **Import.** `POST /reliability-standards/{document_id}/components/import-bom` (`app/api/v1/reliability_components.py`) parses via `app/services/bom_parser.py`.
  - The mappable fields are `name, valueModel, partType, description, manufacturer, mpn, quantity`.
  - Classification resolves only the **class level**, always in IEC vocabulary: an IEC 61709 `family` and an IEC 62380 `base_class`. It uses the `DETERMINISTIC_PART_TYPE` table, then the Claude classifier (`llm_client.complete_json`). Technology and subtype are never chosen.
- **Hints on a draft `request`:**
  - `parsed_family`, `parsed_base_class` and `needs_review` are set by the importer. The Base step reads `parsed_*` as pre-selections; nothing in the frontend reads `needs_review`.
  - `bom_description` feeds the feature 7 U_max / U_rat pre-fill.
  - These survive Base-step saves, because a `draft_request` PATCH merges. They are dropped at the first full compute, because the `request` PATCH replaces and `FailureRateRequest` ignores extra keys.
- **No place for per-part data outside `request`.** The component envelope holds only `name, valueModel, mappingConfirmed, quantity, manufacturer, mpn, order, status, request, breakdown`.
- **Base taxonomies:**
  - SN 29500: 247 leaves.
  - IEC 62380: 151 leaves.
  - Custom: base λ_ref is user-entered, over the IEC 61709 pivot taxonomy (240 leaves).
  - `GET /failure-rate/base-taxonomy/{norm}` exposes `codes` (said to be "for BOM matching", unused), `band` (value bands), `per_element`, `default_mapping`, `ambiguous` and `alternatives`.
- **Mapping.** Every SN / 62380 leaf has one default IEC 61709 mapping; 15 SN leaves are `ambiguous`. `mappingConfirmed` is workflow state only, never auto-set.
- **Failure-mode inputs** live in `request.failure_mode`: `ceramic_class`, `nominal_voltage_v`, `package_type`, `material`.

## 3. Decisions
| # | Decision | Why |
|---|---|---|
| D1 | **Hybrid extraction.** Deterministic rules first. Then **one batched Claude call per import** (batches of ≤ 60 rows) picks the leaf from the **document's own base taxonomy** and reads ratings from description + MPN. | User choice "Hybrid (Recommended)". Rules are exact where the text says it; Claude covers terse rows and MPN knowledge. |
| D2 | **Precedence:** a value the user entered > rule > AI. When rule and AI disagree on a field, the rule's value is kept and the row is flagged `needs review` with both values recorded. | A value the text states outranks an inference, and the user's own value outranks both. |
| D3 | **Every extracted value is validated before use.** A leaf must exist in the document's base taxonomy. Numbers must be positive and within per-field ranges (§5). Enums must be allowed values. LL needs an evidence string. Anything invalid is dropped and noted. | AI output is untrusted input. |
| D4 | **Part data lives on a new component envelope field `partData`**, outside `request`, so no compute drops it. Each field is `{value, source: "rule" \| "ai" \| "user", evidence, confidence}`. | Survives computes; enables mismatch display and re-import rules. |
| D5 | **Selections are written in; doubts are flagged** (user choice "Write in, flag doubts"). At import the base type triple, element count, value band and (Custom) λ_ref are merged into the draft request as the real selections, and `parsed_*` hints are cleared when the triple is set. A row is `needs review` when the leaf is low-confidence, rule and AI disagree, or the part type contradicts the chosen class. | The user wants residual work only. |
| D6 | **Mapping is auto-confirmed** (`mappingConfirmed = true`, tagged `auto`) only when the base leaf is **not** `ambiguous` **and** the leaf pick is high-confidence. Otherwise it waits for the user's Confirm, as today. | The review gate stays where the standard itself is unsure. |
| D7 | **Quality grade LL is filled when the BOM shows it:** the text says long life / LL, or Claude cites a known long-life series as evidence. It is tagged with its source. GP is never inferred from missing text; with no evidence the field stays empty. | User choice "Fill when the BOM shows it". Supersedes F7 D10's "suggestion only". |
| D8 | **Voltage is a rating only where it is one.** Capacitor rated voltage → U_max / U_rat and, for Al electrolytics, `nominal_voltage_v`. It is never taken from relay coil voltage, a regulator's output or a Zener / TVS working voltage. Transistor U_CE,max and analog IC supply max come only from Claude's MPN knowledge, tagged `ai`. | F7 final review: "5V LDO regulator" would have pre-filled U_rat = 5 V. |
| D9 | **Rules read Value + Description + the new optional columns** (Voltage, Power, Temperature, Dielectric, Package, λ_ref FIT). Today only Description is read. | "100nF 50V" in the Value column was missed. |
| D10 | **Re-import** keeps the merge rule (same value → keep classification and computed FIT; changed value → replace the row). `partData` is refreshed from the new BOM **except** fields whose source is `user`. | A re-import must never overwrite the user's own entries. |
| D11 | **No API key, or Claude fails:** rules only. The import summary says so and rows without a leaf are `needs review`. Never a 500. | The existing degrade-and-flag pattern (`bom_parser.py`). |
| D12 | **UI shows provenance and doubt, neutrally (F7 D8):**<br>- a small `BOM` / `AI` tag on each pre-filled field;<br>- a per-row `needs review` marker with its reason, plus a Needs-review filter in the Base step;<br>- an `auto` tag on auto-confirmed mappings;<br>- a `BOM says …` chip where a saved value differs from `partData`;<br>- an import summary: types found, ratings filled, rows needing review, AI used or not. | The user must see what was guessed. |
| D13 | **Always left to the user:**<br>- θ_op / θ₂, U_op, P_op, I_op, the relay switching rate S and load type, W / θ₀: circuit and mission values, which are the golden-run feature;<br>- drift sensitivity (engineering judgement, never defaulted);<br>- IEC 62380 IC λ_die / λ_package (nothing in a BOM derives them). | Not part data. |
| D14 | **Testing:**<br>- backend unit tests of every rule against the user's 267-row sample BOM and the SN test BOM;<br>- AI validation with a mocked client;<br>- import integration, including re-import;<br>- a live backend check with the real API key on a scratch document ("F8 prefill e2e"), deleted afterwards;<br>- a short Chrome check that the frontend accepts a BOM and follows the flow. | User: "verifying everything is working in the backend is fine … a simple frontend test". |

## 4. Architecture
**Backend (`backend-reliability-standards`):**
- **`app/services/bom_enrichment/`**, a new package:
  - `rules.py` holds the pure extractors: `rated_voltage`, `rated_power`, `dielectric` → ceramic class, `rated_temperature`, `long_life`, `element_count`, `package`, `resistance`, plus matching of SN `codes`.
  - `candidates.py` lists the base-taxonomy leaves for a document's base norm, with label, codes, band, `per_element`, `ambiguous` and default mapping.
  - `ai.py` builds the batched Claude prompt and validates the response (D3).
  - `merge.py` applies D2, D5, D6 and D7 per row and produces the draft-request patch plus `partData`.
- **Model and storage:**
  - `app/models/reliability_component.py` gains `partData: Optional[dict]` on the stored and output models. `update_component` accepts a `partData` patch, used when the user overrides a field.
  - The repo persists it.
- **Import route:**
  - It resolves the document's norms and runs the enrichment after parsing.
  - It merges per D10.
  - Its response adds `prefill: {typesFound, ratingsFilled, needsReview, aiUsed, aiError?}` and a per-row `reviewReasons`.
- **`bom_parser.MAPPABLE_FIELDS`** gains `ratedVoltage, ratedPower, ratedTemperature, dielectric, package, lambdaRef`.

**Frontend (`slikworks-frontend`):**
- **Types / API:** `PartData` and `PartField`, `BomImportResult.prefill`.
- **`ImportBomModal.tsx`:** the new optional columns (with synonyms) and the prefill summary.
- **`Phase1Base.tsx`:** provenance tags, the needs-review marker and reason, and a Needs-review filter. It reads the triple already written into the request.
- **`MappingReview.tsx`:** the `auto` tag on auto-confirmed rows (they stay un-confirmable).
- **`lib/acceleration/partData.ts`**, new: typed read helpers. `specAdapter` / `iecAdapter` `init` use `partData` as defaults when the request lacks a value: U_max / U_rat, LL, rated temperature, P_rat, θ_max, rated θ_j,max, LED I_rat, relay / switch contact ratings and construction, and the mode inputs. They keep a per-field `from` tag for the UI, and a `mismatch` when the stored value differs.
- **The section inputs** show `BOM` / `AI` tags and the `BOM says …` chip.

## 5. Field reference (what can come from a BOM)
| Field | Where it lands | Rule source | AI | Range check |
|---|---|---|---|---|
| Base leaf (class / tech / subtype) | draft `base_component` (SN / 62380) or `component` (Custom) | SN `codes`, part type, value band | ✔ picks from the doc's leaf list | must exist |
| Value band (e.g. resistor ≤ 100 kΩ) | subtype choice | `valueModel` → Ω / F / H | – | band descriptor |
| Element count | draft `element_count` | "8 elements", "4x", "array of 4" | ✔ | 1–64 |
| λ_ref (Custom base) | draft `lambda_ref` | λ_ref FIT column | – | > 0, < 1e6 |
| Rated voltage | U_max (SN) / U_rat (IEC ratio_cap); Al elco `nominal_voltage_v` | V / kV / VDC in Value, Description, Voltage column (capacitors only) | ✔, incl. transistors U_CE,max and analog IC supply max (tagged ai) | 0.5–20 000 V |
| Rated power P_rat | IEC resistor θ "computed" | "1/10W", "0.25 W", "350 mW", Power column (resistors) | ✔ | 0.001–1 000 W |
| Rated / max temperature | SN rated component temperature; IEC resistor θ_max, rated θ_j,max | "105 °C", "-55~125°C", Temperature column | ✔ | 40–400 °C |
| Dielectric → ceramic class | `failure_mode.ceramic_class` | C0G / NP0 → class1; X7R / X5R / X6S / Y5V / Z5U → class2_3; Dielectric column | ✔ | enum |
| Quality grade LL | SN `quality_grade` | "long life", "long-life", "LL" | ✔ with cited evidence | enum |
| Package | `partData` only (display) | 0201…2512, SOT-23, SOD-123, TO-220, SOIC, QFN… | ✔ | – |
| LED rated current I_rat | IEC LED current ratio | "20 mA" (LED rows) | ✔ | 0.1 mA–10 A |
| Relay / switch contact U_rat, I_rat, construction | IEC relay / switch blocks | "5A 250VAC" (contact wording) | ✔ | U 1–1 000 V, I 0.001–100 A |
| Opto package type (window / fibre) | `failure_mode.package_type` | "fibre", "window" | ✔ | enum |
| Microwave diode material (si / gaas) | `failure_mode.material` | "GaAs", "Si" | ✔ | enum |

## 6. Out of scope
- The operating point (θ, U_op, P, I_op): the golden-run backfill, next feature.
- Document-level mission profile.
- IEC 62380 λ_die / λ_package derivation.
- Datasheet download / PDF parsing.
