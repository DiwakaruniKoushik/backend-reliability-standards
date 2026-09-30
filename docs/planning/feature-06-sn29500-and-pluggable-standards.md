# Feature 6 — SN 29500 as a third standard, on a pluggable standards architecture

**Status:** 🟢 Implemented (backend + frontend). Verified at the API level (Task 19) and in the browser (2026-09-23: 9 components, 2 negative checks and the IEC 62380 regression all pass). The one defect the browser test found, Q27 (out-of-range flags not shown), is fixed per D37. This is a living document, updated as the design discussion goes on.
_Started 2026-09-22 · Last updated 2026-09-24_

---

## 1. Intent (what was asked)

> "Till now in SB FMEDA we have only IEC 62380 and IEC 61709. Now we are going to add SN 29500 as well. The SN norm will be able to get the base failure rates, acceleration factors but not the failure modes and their distribution — that we will get from 61709. … From now on we should be designing the application such that it is extensible, since tomorrow we'll also adapt other standards."

**Stated requirements**
- R1. **SN 29500 supplies the base failure rate** (λ_ref at its reference conditions).
- R2. **SN 29500 supplies the acceleration (stress) factors** (π_T, π_U, π_I, … per its own models and constants).
- R3. **IEC 61709 Annex A still supplies the failure modes and their percentages** for SN 29500 documents.
- R4. **Extensibility.** Adding the next standard (e.g. MIL-HDBK-217F, FIDES, a later IEC 61709/62380 edition) should be additive: a new standard package plus registry entries, with no edits scattered across the service, the models, the API and the frontend.

**Assumptions (confirmed)**
- A1. The IEC 62380 and IEC 61709 paths keep working exactly as they do today. Stored components and documents must read back unchanged.
- A2. The standard is chosen per document and cannot be changed afterwards. This matches the current norm axes and environment.
- A3. SN 29500's own component vocabulary is a first-class taxonomy. A part is not force-fitted into 61709's vocabulary; the 61709 triple is needed **only** to select the Annex A mode table.

---

## 2. How it works today (as-is)

### 2.1 Three independent norm axes
Each document stores `baseNorm`, `operatingNorm`, `modesNorm` and `environment` (immutable) (`app/models/reliability_document.py`). The failure-rate request carries the same three selectors (`app/models/failure_rate.py:58-78`). **`SN29500` is already a value in all three enums, but no axis implements it.** Selecting it returns 501 `UnsupportedNorm`.

| Axis | Stage | Role | Implemented norms |
|---|---|---|---|
| Base | `engine/stages/base/` | produce λ_ref (+ its reference temp) | `Custom` (`custom.py`), `IEC62380` (`iec62380.py`, ~2.4k lines of tables) |
| Operating | `engine/stages/operating/` | λ_op = λ_ref · ∏π | `IEC61709` (`iec61709.py`); `Custom` is a bypass in the service |
| Modes | `engine/stages/modes/` | split λ_op into Annex A modes | `IEC61709` (`iec61709_failuremode.py`); `Custom` = no split |

### 2.2 Call path
`POST /failure-rate` → `FailureRateService.calculate` (`app/services/failure_rate_service.py`):
1. Manual-source short circuit (λ_op = λ_ref · k).
2. `_resolve_base` produces λ_ref, with provenance flags.
3. The operating norm (`IEC61709OperatingNorm.compute`) runs: taxonomy lookup → θ_ref resolution → `registry.get_plugin(row["family"])` → `plugin.build_conditions(row, OperatingInputs)` → `plugin.evaluate()` → `core.assemble` (λ_ref · ∏factors).
4. `FailureModesService.attach` splits by Annex A, keyed on the **61709 triple**.

### 2.3 Why a 62380 document is a hybrid
IEC 62380 supplies **only λ_ref**. Each 62380 row carries `maps_to` (a default 61709 triple, plus `alternatives` / `ambiguous` / `derives`). The request carries **two triples**: `base_component` (62380 vocabulary) and `component` (the confirmed 61709 triple). The 61709 triple drives **both** the operating factors and the modes. The frontend adds a *Mapping* phase only for 62380 documents. `GET /failure-rate/base-taxonomy/{base_norm}` serves the cascade, the default mapping and the override candidates.

### 2.4 Family plugins (the physics)
There are 14 family plugins in `engine/families/` (ic, discrete_semi, optoelectronic, capacitor, resistor, inductor, microwave, other_passive, energy_device, electrical_connection, connector, relay, switch, lamp), dispatched by `registry.py`. Each plugin **fuses two things**:
- the **model form** (for example, π_T = Arrhenius with two activation energies, or π_U = CMOS exponential), built from shared primitives in `stress_factors.py`;
- the **IEC 61709 constants** (for example, `IC_CONSTANTS` in `families/ic.py`, and the pi_U floors), plus row facts from `engine/taxonomy.py` (θ_ref, constant_set, voltage_spec, current_spec).

---

## 3. Extensibility pain points found in the code

These are the places where "IEC 61709 is the operating norm" or "IEC 62380 is the base norm" is hard-wired. Each one would otherwise need an edit for every new standard.

| # | Where | What is hard-wired |
|---|---|---|
| P1 | `services/failure_rate_service.py` `_resolve_base` | `if base == "Custom"` branch; imports `iec62380_lookup` directly; the 62380 provenance and omission flags live in the service. |
| P2 | `services/failure_rate_service.py` `__init__` | The operating registry `{"IEC61709": …}` and the base registry are built inline. There is no single "standard" registration point. |
| P3 | `engine/stages/operating/protocol.py` | The `OperatingNorm.compute` signature is 61709-shaped (`ind_p_rat`, `relay`, `switch`, … as kwargs). The service threads each kwarg by name. |
| P4 | `engine/families/*.py` | The model form and the 61709 constants live in one module. The same π_T equation cannot be reused with SN 29500's constants. |
| P5 | `engine/taxonomy.py`, `engine/ports.py` | Written as "the" taxonomy, but it is really the IEC 61709 taxonomy. `TaxonomyPort` is singular. `iec62380.override_candidates` reaches into the private `_TAXONOMY`. |
| P6 | `models/failure_rate.py:526,564` | The request validators branch on the literals `"IEC62380"` / `"IEC61709"`. |
| P7 | `models/reliability_document.py:135` | `modes_norm == "IEC61709"` hard-codes "this modes norm needs an environment". |
| P8 | `api/v1/failure_rate.py` `_BASE_TAXONOMIES` | A separate per-endpoint registry. The taxonomy endpoint is 61709-only. |
| P9 | `engine/stages/modes/protocol.py` | `ModesResult` is owned by the 61709 module (its own docstring flags this for the "second modes norm"). |
| P10 | `services/reliability_component_service.py:191,206` | Defaults `operatingNorm` to `"IEC61709"`. |
| P11 | Frontend `types/reliabilityStandards.ts:40-80` | The norm unions, `ACTIVE_*_NORMS` (L57-59) and the labels are duplicated client-side. `baseNormHasTaxonomy()` (L783) is `=== "IEC62380"` and gates the Mapping phase. The modes-status text (L774) hard-codes "IEC 61709 Annex A". |
| P12 | Frontend create dialog `reliability-standards/page.tsx` | Defaults to IEC61709 (L145). `modesNorm === "IEC61709"` drives the environment requirement (L246, 615, 630). There is no preset concept: three free Selects (L562-610). |
| P13 | Frontend phases | `Phase2Operating.tsx:514,1286` and `Phase3Review.tsx:196` test `modesNorm === "IEC61709"`. `isBase62380` naming and logic run through `Phase1Base.tsx` (L575, 909-934) and `Phase2Operating.tsx` (L546-613). `BreakdownDetails.tsx:103` tests `operating_norm === "Custom"`. `lib/dev/reliabilityRandomFill.ts:345,474` compares the literals directly. |
| P14 | Frontend `Phase2Operating.tsx` inputs | Mixed. Voltage, current and mode inputs are driven by taxonomy hints (`sub.voltage`/`sub.current`/`sub.mode_input`), but lamp, relay and switch blocks, the θ_op methods (capacitor/resistor/inductor, L729-731) and θ_ref inductor (L742) are hard-coded by **family string**. This is fine if SN reuses the same families and input blocks; it breaks if SN needs different inputs. |
| P15 | Frontend `components/fmeda/FMEDASetupPage.tsx:444,1009-1122` | The **old** FMEDA module compares display strings ("Siemens SN 29500"). It is unrelated to this backend and out of scope, but it is a naming precedent. |

**Frontend flow under 62380, for reference.** `Phase1Base.tsx` has the cascade Selects on `getBaseTaxonomy` (L355-458), λ_die/λ_package for ICs (L840, L1115) and the request build (L1062). `MappingReview.tsx` handles confirm and override from `override_candidates[mapped_family]` (L312); an override un-computes the row through `draft_request`. The page gates unconfirmed mappings at `[documentId]/page.tsx:253-263` and renders them at L450.

---

## 4. Target architecture (approved: approach A, D3)

### 4.1 Core idea: a Standard is a package that declares which axes it provides
```
app/standards/
  registry.py            # the ONE place standards are registered
  protocol.py            # Standard, BaseProvider, OperatingProvider, ModesProvider, Vocabulary
  iec61709/              # operating + modes + vocabulary (today's taxonomy, constants)
  iec62380/              # base + vocabulary + mapping -> iec61709
  sn29500/               # base + operating + vocabulary + mapping -> iec61709 (modes only)
  custom/                # base + operating bypasses
```
Each standard declares:
- `provides = {"base", "operating", "modes"}` (any subset);
- its **vocabulary** (a taxonomy: triples, labels, UI input hints);
- per axis, a provider implementing the axis protocol;
- **capabilities and requirements** as data (needs an environment; needs a mapping to another vocabulary; which operating input blocks it uses). Validators, the API and the frontend read these instead of branching on names (this fixes P1, P6, P7, P8, P10).

### 4.2 Component identity = one triple per vocabulary in play
Generalise today's `component` + `base_component` pair so that each axis's provider gets a triple in its own vocabulary. A document's norm combination decides which vocabularies are in play, and the registry knows which mapping edges exist (e.g. `sn29500 → iec61709` *for modes*, and `iec62380 → iec61709` *for operating + modes*). The Mapping phase becomes generic: "the standard of axis X needs a triple in vocabulary Y".

**Concrete form (as planned):** one triple per axis, backward-compatible with stored requests:
- `base_component`: the base standard's vocabulary (unchanged).
- `component`: the pivot (IEC 61709) triple, used by 61709 operating and by all Annex A modes (unchanged).
- `operating_component` (new): the operating standard's vocabulary when that vocabulary is not the pivot. It is auto-filled from `base_component` when base and operating share a vocabulary.

A generic `{vocabulary: triple}` map was rejected for v1, because three named fields cover every axis and need no stored-data migration.

### 4.3 Separate model forms from norm constants (fixes P4)
Keep the family plugins as **pure model forms** (π_T Arrhenius, π_U CMOS / ratio, π_I, relay/switch π_S, …). Move the **constants** into each standard's data, carried on its vocabulary row or in a constants table. SN 29500 and IEC 61709 are closely related (61709 descends from the SN 29500 models), so most family plugins should be reusable with SN 29500 constants. Families whose SN model form differs get an SN-specific plugin. _This is to be verified per SN part (see Q3)._

### 4.4 Approaches considered
| | Approach | Pros | Cons |
|---|---|---|---|
| **A (recommended)** | **Standard packages + registry + generic identity map.** SN 29500 gets its own vocabulary, base and operating providers, and maps to 61709 for modes. | R4 is met properly: the next standard is additive. Each standard is testable in isolation. Removes P1–P10. | The largest refactor. Needs a migration shim so the stored `component` / `base_component` keep reading. |
| B | **Bolt on SN 29500 like 62380 was.** Add `sn29500.py` in `stages/base` and `stages/operating`, plus `if base == "SN29500"` branches. | Fastest. | Adds a third copy of every hard-wired branch. The next standard costs the same again. Fails R4. |
| C | **SN 29500 constants as extra columns on the 61709 taxonomy rows.** | No new vocabulary; no mapping step. | Forces SN parts into 61709's vocabulary (not 1:1). Couples the standards' data. Breaks when a standard has parts 61709 lacks. |

---

## 5. Combinations: free mixing across axes (D2)
The user picks the **source of each axis independently**. The UI may suggest common combinations, but the backend treats every axis as an independent choice among the standards that provide it. Today's documents are just particular points in that space:

| Example | Base | Operating | Modes | Vocabularies in play |
|---|---|---|---|---|
| IEC 61709 (today) | Custom | IEC61709 | IEC61709 / Custom | 61709 |
| IEC 62380 hybrid (today) | IEC62380 | IEC61709 | IEC61709 / Custom | 62380, 61709 |
| **The case asked for** | **SN29500** | **SN29500** | **IEC61709** | SN, 61709 |
| Mixed (now allowed) | SN29500 | IEC61709 | IEC61709 | SN, 61709 |
| Mixed (now allowed) | IEC62380 | SN29500 | IEC61709 | 62380, SN, 61709 |
| Future | MIL-HDBK-217F / FIDES / … | any provider | any provider | … |

**What free mixing implies (design consequences, to be resolved below)**
- **C1. Part identity must travel across vocabularies.** A component needs a type in *each* vocabulary its chosen providers use (up to three). With N standards, pairwise mappings grow as N². Hence Q8, a pivot vocabulary.
- **C2. Reference conditions must be reconciled.** A base rate from standard A is defined at A's reference conditions (θ_ref, U_ref, …). Stress factors from standard B are normalised to B's. When A ≠ B, λ_ref must be renormalised to B's reference, or the mismatch must be flagged. This is exactly the latent `ReferenceConditionMismatch` seam in the code (Q9).
- **C3. Not every standard's model decomposes into base × ∏π.** SN 29500 and IEC 61709 do. MIL-HDBK-217F adds quality and environment factors (π_Q, π_E). FIDES is a sum of physical-stress contributions with process and part-manufacturing factors, so its "base" and "acceleration" cannot be separated. A standard must therefore be able to declare slots as **fused**: they are only offered together, and the UI/validator refuses to split them (Q10).
- **C4. Valid combinations are declared, not hard-coded.** The registry derives which combinations are legal from what each standard declares (the axes it provides, fused slots, the mappings that exist). Everything else reads the registry: document creation, request validation, API option lists and the frontend.

---

## 5A. Scope of v1: SN 29500-4 passive components (D6, D9)
v1 covers **all of SN 29500-4 Tables 1–4**: capacitors, resistors, inductors and transformers (including the *Variable* rows), and the other passive components of Table 4 (varistors, thermistors, crystals, oscillators, filters, fuses, …). Every other class (ICs, discretes, opto, relays, …) stays on the existing standards until this works. The registry therefore supports **partial coverage**: under an SN 29500 axis, the part cascade lists only the types SN tabulates in this build. Coverage is a per-type fact, so SN 29500-2/-3/… later is purely additive data.

## 5B. Slice 1: SN 29500 base failure rates as a lookup (D7)
**Flow.** The user picks the SN 29500 part cascade (class → technology → subtype). The resolved row **is** λ_ref, filled automatically and read-only. This mirrors today's 62380 behaviour, so there is no hand entry once the type is chosen. The data is in **Appendix A**.

### How λ_ref is obtained from the tables
```
row          = lookup(class, technology, subtype)            # miss -> 422, never guessed
subtype      = auto-selected from a value band if the row family has one (see below)
lambda_ref   = row.lambda_ref x (element_count if row.per_element else 1)
reference    = { theta_ref: row.theta_1, theta_basis: table.theta_basis,
                 u_ref_over_u_max: row.u_ref_over_u_max }   # carried forward to the operating stage
```
Four row-level rules come out of the tables:

| Rule | Where it occurs | Behaviour |
|---|---|---|
| **Plain lookup** | most rows | λ_ref = the tabulated value. |
| **Value band** | carbon film (≤ / > 100 kΩ); EMC inductors (≤ / > 3 A); LF / HF inductors and transformers (≤ / > 25 kHz) | The bands are subtypes, each declaring `band: {parameter, op, threshold}`. A value exactly on the threshold falls in the **≤** band. If the parameter is known, the subtype is **pre-selected** (resistance parsed from the component's existing `valueModel`, e.g. "220K" → > 100 kΩ). The user can always change it. Current and frequency are not in `valueModel`, so the user picks those bands. |
| **Per element** | resistor networks (Standard 0.1, Custom design 0.5) | λ_ref = tabulated × **element count** (a required integer ≥ 1 for these types only). The breakdown shows the multiplication. |
| **No reference temperature** | all of Table 4 | θ₁ is absent, so no π_T can be referenced to it. The operating stage treats these as stress-free unless SN's stress models (still to come) say otherwise: λ_op = λ_ref, as for `other_passive` today. |

### Where θ₁ (and U_ref/U_max) are used
θ₁ is **the temperature at which λ_ref is defined**. It is not display-only; it feeds five places:
1. **θ_ref of π_T.** π_T = 1 at θ_op = θ₁, so λ_op = λ_ref · π_T(θ_op, θ₁). The breakdown reports it as `theta_ref` with method `table`, exactly like the 61709 path.
2. **What θ_op the user must enter.** Each table states *which* temperature θ₁ is: **capacitor temperature** (Table 1), **resistor element temperature** (Table 2), **average winding temperature** (Table 3). The row carries this as `theta_basis`, and the UI labels the θ_op input accordingly ("Capacitor temperature θ_op"), so the user never enters an ambient temperature where a body temperature is meant. It also selects which θ_op helper methods to offer (ambient + ΔT for capacitors, element-temperature rise for resistors, winding rise for inductors; these methods already exist in the request model).
3. **Cross-standard reconciliation (C2).** When the base rate comes from SN but the stress factors come from another standard (e.g. IEC 61709), λ_ref must be re-expressed at *that* standard's θ_ref: λ_ref′ = λ_ref / π_T,op(θ₁ ; θ_ref,op), using the operating standard's own π_T. If θ₁ equals θ_ref,op, no conversion is needed, and the breakdown records that the reference temperatures agree. This is the point where `ReferenceConditionMismatch` becomes reachable: it fires if the conversion is impossible (the operating standard has no π_T for the type).
4. **U_ref/U_max = the reference voltage-stress ratio of π_U** (capacitors only). π_U = 1 when U_op/U_max equals it. It is 0.5 for film, paper, mica, glass, ceramic and tantalum capacitors, and **0.8 for aluminium electrolytics**. For Variable capacitors it is "–", meaning **no π_U**. The input is labelled with SN's quantity (**U_max**), not 61709's U_rat.
5. **Validation and flags.** A θ_op far from θ₁ is not an error, but a θ_op supplied on a Table-4 type (which has no θ₁) is flagged as unused.

### Provenance (D10)
Per-row table references are **not** stored. The standard is identified once, at package level (`SN 29500-4:2004-03`), and that single string appears in the breakdown's `base_norm` detail. **Why keep even that:** it is not needed to compute anything. But an FMEDA is safety-case evidence (ISO 26262 Part 5), and an assessor asks "which edition were these rates taken from?". It also lets a future edition sit beside this one without silently changing stored results.

**Where the data lives (recommended).** Declarative **data files inside the standard's package**, loaded by one generic loader and validated against a schema at import. They are not Python dicts in a 2k-line module (as in `iec62380.py`), and not Mongo.
```
app/standards/sn29500/
  standard.yaml          # id "SN29500", title, edition "SN 29500-4:2004-03", axes provided
  base_rates.yaml        # one row per SN type: key, label, codes, lambda_ref, theta_1, theta_basis,
                         #   u_ref_over_u_max, per_element, band
  stress_models.yaml     # per type: which factors apply + their constants (see 5C)
```
Import-time invariants: λ_ref > 0; keys unique; every band family covers its parameter without gaps or overlaps; `u_ref_over_u_max` lies in (0, 1] or is null; `per_element` rows only in the networks technology; `theta_basis` is set whenever `theta_1` is set.

**Protocol change.** `BaseNorm.reference_rate` today returns `(lambda_ref, ref_temp)`. It becomes `(lambda_ref, ReferenceConditions)`, a small dataclass `{theta_ref, theta_basis, u_ref_ratio}` with all fields optional. Custom and IEC 62380 return an empty one, so their behaviour is unchanged.

| Option | Why / why not |
|---|---|
| **Data files + schema-validated loader (recommended)** | The transcription is reviewable by a reliability engineer without reading Python, and diffs are clean. **The same loader serves every future standard** (FIDES, MIL-HDBK). Invariants are enforced at startup (λ > 0, keys unique, mapping targets exist), like `iec62380._validate`. Versioned with the code, so a result is reproducible from a commit. |
| Python dict modules (today's pattern) | Consistent with `taxonomy.py` / `iec62380.py`, but data and code are mixed, and every standard reinvents its own row type and validator. |
| MongoDB collection | Editable at runtime, but loses reproducibility and review. Kept as a later option behind the existing `TaxonomyPort`-style seam if customers ever need to edit tables. |

## 5C. Slice 2: SN 29500 acceleration factors as declarative factor specs (D8)
Most of an acceleration model is **fixed per part type**: the equation form and its constants. Only the operating point (θ_op, U_op/U_rat, …) is user input. So a type's stress model is **data that names a form plus its parameters**, and the engine holds a small **library of forms**:

### 5C.1 The SN 29500-4 models (data in Appendix B)
| Eq | Applies to | Model |
|---|---|---|
| (4.1) | capacitors | λ = λ_ref · π_U · π_T · **π_Q** |
| (4.2) | resistors, inductors / transformers | λ = λ_ref · π_T |
| (4.3) | other passive components (Table 4) | λ = λ_ref (no stress factors; resolves Q13) |
| (4.4) | π_U, capacitors | π_U = exp(C₃ · ((U/U_max)^C₂ − (U_ref/U_max)^C₂)) |
| (4.5) | π_T, capacitors, resistors, inductors | π_T = [A·e^(Ea₁·z) + (1−A)·e^(Ea₂·z)] / [A·e^(Ea₁·z_ref) + (1−A)·e^(Ea₂·z_ref)], with z = 11605·(1/T_U,ref − 1/T₂), z_ref = 11605·(1/T_U,ref − 1/T₁), T = θ + 273 K, θ_U,ref = 40 °C |
| (4.6) | intermittent operation, all | λ_W = λ · π_W, π_W = W + R · (λ₀/λ) · (1 − W), λ₀ = λ_ref · π_T(θ₀) (see §5D) |

θ₂ = the **actual** component temperature, of the same kind as θ₁ (capacitor temperature / average resistor surface temperature / average winding temperature). **π_T applies only up to the maximum permissible component temperature.**

### 5C.2 Comparison with the existing IEC 61709 implementation (verified 2026-09-22)
All ~280 tabulated π values in SN Tables 5, 6 and 8 were recomputed from (4.4) and (4.5) with the constants in Appendix B. **Every value matches within table rounding**, including the Ta non-solid row once Ea₂ = 0 (see §5E).

| SN 29500-4 | Existing code | Result |
|---|---|---|
| (4.4) π_U | `stress_factors.pi_u_ratio(ratio, c2, c3, u_ref_ratio)` | **identical form** |
| (4.5) π_T | `stress_factors.pi_t_steps(θ_op, θ_ref, A, Ea1, Ea2)` (pivot 313 K, offset 273) | **identical form** |
| Table 5 (C₂, C₃, U_ref/U_max) | `capacitor.CAP_PI_U` | **identical**, all 10 groups |
| Table 6 (A, Ea₁, Ea₂) | `capacitor.CAP_PI_T` | identical **except Ta non-solid** (SN Ea₂ = 0; code Ea₂ = None; see §5E) |
| Table 7 resistors (0.873, 0.16, 0.44) | `resistor._RESISTOR_*` | **identical** |
| Table 7 inductors (0.996, 0.06, 1.13) | `inductor._INDUCTOR_*` | **identical** |
| 11605 eV⁻¹ (= 1/k) | `1/BOLTZMANN_EV` = 1/8.616e-5 = 11606.3 | differs by 0.01%; worst case in π_T is **0.14%** (polycarbonate, 125 °C). SN uses its own value (D13). |
| π_Q (Table 9) | — | **new** |
| π_W intermittent (4.6, Table 10) | — | **new** |
| Tabulated floors "U/U_max ≤ 0.1", "θ₂ ≤ 25 °C" | 61709: compute below the floor and flag | policy difference (Q15) |

**Consequence:** the SN operating provider needs **no new physics**. It reuses the two existing forms with SN constants and adds two small ones: a categorical lookup (π_Q) and a post-λ blend (π_W).

### 5C.3 Factor specs (shape)
Constants live in named **groups**, and each SN type references the groups it uses. The π_U and π_T groupings differ: KS/KP/KT share π_U constants with each other but use the paper group's π_T constants. So the type → group assignment is per factor (Appendix B.5).
```yaml
# stress_models.yaml (shape; values from Appendix B)
constants: { boltzmann_inv_ev: 11605, kelvin_offset: 273, theta_u_ref: 40 }
groups:
  pi_U:
    film_paper_metallized: { form: voltage_ratio, C2: 1.07, C3: 3.45, u_ref_over_u_max: 0.5 }
    ...
  pi_T:
    cap_paper_group:       { form: arrhenius_2ea, A: 0.999, Ea1: 0.5, Ea2: 1.59, max_tabulated_theta: 125 }
    cap_glass_mica:        { form: arrhenius_2ea, A: 0.86,  Ea1: 0.27, Ea2: 0.84, max_tabulated_theta: 85 }
    ...
  pi_Q:
    capacitor:             { form: categorical, input: quality_grade, values: { LL: 1, GP: 2 } }
types:
  - key: [capacitor, metal_foil, polystyrene]
    factors: { pi_U: film_ks_kp_kt, pi_T: cap_paper_group, pi_Q: capacitor }
  - key: [resistor, metal_film, standard]
    factors: { pi_T: resistor }
  - key: [other_passive, fuse, standard]
    factors: {}                                   # (4.3)
```
- **Form library** (`engine/forms/`): `arrhenius_2ea` (wraps `pi_t_steps`, with the Boltzmann inverse and pivot as parameters so each standard can pass its own), `voltage_ratio` (wraps `pi_u_ratio`), `categorical` (new) and `constant` (new). A standard with a different equation adds one form; it never adds a family module.
- **Ea₂ semantics are explicit in the data:** `Ea2: 0` keeps the (1−A) term; `Ea2: null` means a single-energy model. The loader rejects `A ≠ 1` with `Ea2: null`, because A would then cancel and the row is almost certainly a transcription slip (§5E).
- **Required inputs are derived, not coded.** `arrhenius_2ea` needs θ₂ (labelled by `theta_basis`), `voltage_ratio` needs U/U_max, and `categorical` needs its declared input (quality grade). The API exposes each type's required inputs, and the frontend renders exactly those (fixes P14 for spec-driven standards).
- **The tables are test fixtures, not lookup data (D12).** Tables 5, 6 and 8 are rounded samples of (4.4) and (4.5). Computing from the formula is exact and continuous; interpolating the tables would add error. Every tabulated value becomes a golden assertion (Appendix B.6).
- **Assembly is unchanged:** `core.assemble` multiplies whatever factors it is given. π_W is applied after assembly (§5D).
- **The existing 61709 RLC modules are untouched in v1** (Q6). Because the constants match, they can later be re-expressed as specs, with the golden suites proving the numbers are unchanged.

### 5C.4 Out-of-range handling
| Situation | Proposed SN behaviour |
|---|---|
| U/U_max < 0.1 | Hold π_U at the ratio 0.1, following SN's "≤ 0.1" column, and flag it (D16; the 61709 path keeps compute-and-flag). |
| θ₂ < 25 °C (resistors, inductors) | Hold at 25 °C, following Table 8's "≤ 25", and flag it (D16). Capacitor Table 6 starts at 20 °C with no "≤", so compute and flag below 20. |
| U/U_max > 1 | Compute and flag as beyond rated voltage. Overflow is guarded by the existing `_exp_or_raise`. |
| θ₂ above the type's `max_tabulated_theta` (85 °C for glass, mica and Ta non-solid; 125 °C otherwise) | Compute and flag. The footnote to Table 6 permits (4.5) above 125 °C. If the user gives a rated maximum temperature and θ₂ exceeds it, raise a stronger flag: "beyond the validity of (4.5)". |

### 5C.5 Why this over "an SN copy of each family module"
With specs, SN 29500 is data plus two tiny forms. With copied modules, every standard multiplies the family code by N, and the verified identity with 61709 would be duplicated instead of shared.

## 5D. Intermittent operation, π_W (SN 29500-4 eq. 4.6, Table 10)
λ_W = λ · π_W = W·λ + R·(1 − W)·λ₀, with λ₀ = λ_ref · π_T(θ₀).
- **W** is the ratio of component stress duration to equipment operating time (0 ≤ W ≤ 1). **θ₀** is the wait-state (idle) component temperature. **R** is per type (Table 10): Al and Ta electrolytic 0.50, other capacitors 0.10, resistors 0.05, inductors 0.05, surge arrester 1.00, other passives 0.08.
- **It is a post-λ stage, not a ∏ factor**, because π_W depends on λ itself. Standards declare it as an optional `duty_cycle` capability. Continuous operation (W = 1, the default) gives π_W = 1 and no change, so it is fully backward-compatible. The breakdown shows W, θ₀, R, λ₀ and π_W.
- **For Table 4 parts**, π_T is absent, so λ₀ = λ_ref and π_W = W + R·(1 − W)·λ_ref/λ, which reduces to W + R·(1 − W).
- **In v1, optional (D17); λ₀ = λ_ref · π_T(θ₀) literally.**

## 5E. Finding in the existing IEC 61709 code (outside this feature)
`app/engine/families/capacitor.py:85` has `"cap_tantalum_nonsolid": (0.35, 0.54, None)`. SN 29500-4 Table 6 gives **Ea₂ = 0**, and SN's own tabulated π_T values are reproduced **only** with Ea₂ = 0: at 80 °C, SN tabulates 4, Ea₂ = 0 gives 4.03, and Ea₂ = None gives 9.67. With Ea₂ = None, A = 0.35 cancels and the model degenerates to single-energy, which contradicts A ≠ 1. **The 61709 path therefore likely overstates Ta non-solid π_T by up to ~2.5× at 80–85 °C.** This is to be confirmed against IEC 61709 Table 39/40 (Q17), and fixed as a **separate change** with its own golden test, not inside this feature.

## 5F. Auto-filling the pre-simulation phases from the part type (proposal, D27)
**Goal (user, 2026-09-23):** keep today's flow, but have the system fill as many fields as possible before the Effects and Simulation steps, from each component's technology and subtype: failure rates, acceleration factors, and failure modes.

**Where each field's value comes from:**
| Source | Fields | How they get filled |
|---|---|---|
| **A. The standard itself (fully automatic from the type)** | λ_ref, θ_ref (θ₁ / θ_vj,1), U_ref / U_max ratio, which factors apply (the model equation), every constant (A, Ea₁, Ea₂, C₁–C₃), R, the default IEC 61709 mapping, the Annex A mode table, and derived mode inputs (e.g. ceramic class) | A lookup, as in Appendices A–E. No user input. |
| **B. Mission profile (once per document)** | mean ambient θ_U, environment E1/E2/E3 (already per document), duty cycle W and wait-state θ₀ (optional) | A new document-level mission profile. It applies to every component, and a component can override it. |
| **C. Part data (per component; BOM or datasheet)** | IC complexity (bits / gates / transistors), rated voltage U_max, rated power / R_th, capacitor quality grade (LL/GP), resistor-network element count, resistance value (band) | Pre-filled where the BOM carries it (value → band, already planned; SN codes → type). Otherwise the user enters it. |
| **D. Circuit operating point (simulation-derivable)** | operating voltage U across the part (→ U/U_max, CMOS-B supply U), power dissipation P (→ θ₂ = θ_U + P·R_th) | From a **nominal (fault-free) simulation run**, where the netlist exists. Otherwise the user enters it. |
| **E. Engineering judgement** | drift sensitivity (π_D = 1 or 2) | The user decides. Never defaulted. |

**Provisional mode (to close the gap before C and D exist).** Every component can be computed immediately **at reference conditions**: θ₂ = θ_ref and U = U_ref, so π_T = π_U = 1 and λ_op = λ_ref · (π_Q, π_D where given). The result is marked `provisional: reference conditions` in the breakdown and on the sheet, so a pre-simulation FMEDA is complete but visibly unrefined. Each field is replaced by its real value as B, C and D arrive.
- This is **opt-in and flagged, never silent.** The codebase's rule (the Phase 2 `numOrNull` history) is that a blank must never quietly become a number.
- Reference conditions are **optimistic** for hot or high-voltage parts, which is exactly why they are flagged.

## 5G. Operating-point backfill: bulk temperature plus a golden run (discussion 2026-09-24, follow-on to D28)
**Implemented as feature 10** ([feature-10-golden-run-backfill.md](feature-10-golden-run-backfill.md), 🟢). The discussion below is kept for its context; the decisions and verified build live in that doc.

**Direction (user):** the user supplies temperature, with a **bulk edit** that sets one value on many components at once. The operating voltage U_op comes from a **golden (fault-free) run** and is backfilled into the acceleration step, since simulating the nominal circuit needs no failure rates.

**What the type lookup does and does not give.** The SN data gives the *reference* ratio U_ref/U_max (for example 0.5 for film capacitors and 0.8 for non-solid aluminium), the curve constants C₂ and C₃, and U_ref = 5 V for CMOS B. It does **not** give the part's own maximum voltage U_max. That is a rating of the specific part: 63 V for C1, V_CEO for a transistor, the maximum supply for an op-amp. So the ratio U/U_max needs U_op from the golden run **and** U_max from part data (source C in §5F): parsed from the BOM description where present (the test BOM carries "63V", "25V", "50V"), otherwise a rated-voltage column that can be bulk-edited. CMOS B uses the absolute U and needs no U_max.

**Temperature is the component's own, not ambient.** SN's θ₂ is the capacitor or resistor body temperature, or the virtual junction temperature for semiconductors and ICs. For small-signal parts, ambient is close. For power parts, θ_j = θ_amb + P·R_th can be tens of degrees higher, which π_T amplifies. The same golden run can supply P for each part. _Proposal:_ the bulk edit sets the **ambient** θ_amb. θ₂ = θ_amb + P·R_th wherever P (golden run) and R_th (part data) are known. Otherwise θ₂ = θ_amb, with a warning (D37) that ambient was used. The IEC 61709 path already has this "computed" θ_op method.

**What today's code does and does not allow** (`app/services/fault_simulation_service.py`, `fault_plan_service.py`):
- The golden run exists, but only as deck 0 of a **fault campaign**. The campaign is built from the fault plan, and the plan comes from the failure modes, which exist only after λ_op is computed. So the backfill needs a **standalone operating-point run** that can be triggered from the acceleration step, before any λ exists.
- The golden run measures only the **requested output signals** used for detection. The backfill needs a different set: the terminal voltage and the power of **every component**, derived from the netlist topology. It is joined to BOM rows by `name == RefDes`, as simulation already is.

**Resulting flow:** upload the BOM → pick the types (λ_ref fills itself) → mapping → acceleration step:
1. Bulk-set the ambient temperature, quality grade and drift sensitivity on selected rows.
2. Click *Backfill from golden run*, which fills U_op, P and so θ₂ for every part found in the netlist.
3. Click *Compute all ready*.

What stays manual: ambient temperature, quality grade, drift sensitivity (never defaulted), and U_max where the BOM does not carry it.

## 6. Decisions log
| # | Date | Decision | Why |
|---|---|---|---|
| D1 | 2026-09-22 | Modes for SN 29500 documents come from IEC 61709 Annex A. | Stated requirement R3. |
| D2 | 2026-09-22 | **Free mixing:** the user chooses the provider of base, operating and modes independently. SN 29500 is offered alongside the existing standards; FIDES, MIL-HDBK and others follow on the same mechanism. | The user's definition of extensibility: "the base from one, acc factors from one, FMs from one". |
| D3 | 2026-09-22 | Approach A (standard packages + registry) is the direction. The exact mechanics remain an implementation topic. | Follows from D2; approaches B and C cannot support free mixing. |
| D4 | 2026-09-22 | SN 29500 provides **base + operating only**. It is never listed as a modes option. The option lists per axis come from what each standard declares. | SN 29500 has no failure-mode distributions. |
| D5 | 2026-09-22 | The Mapping step stays, but becomes **dynamic**: what is mapped, to which vocabulary and for which axis follows from the selected providers. The details are to be discussed (Q8 is parked until then). | User: "this we'll discuss". |
| D6 | 2026-09-22 | ~~v1 = RLC only~~ (superseded by D9) (resistors, capacitors, inductors). Other classes follow once RLC works. The registry supports per-type partial coverage. | User scope decision. |
| D7 | 2026-09-22 | SN base rate = **lookup by (class, technology, subtype)**, auto-filled and read-only, with provenance. Stored as schema-validated data files in the standard package (confirmed). | "More or less fixed" data; reviewable and reusable across standards. |
| D8 | 2026-09-22 | SN acceleration factors = **declarative factor specs** (form + constants per type) evaluated by a shared form library. Required operating inputs are derived from the specs (confirmed). | Most of each model is fixed per type; avoids N copies of the family modules. |
| D9 | 2026-09-22 | v1 scope widened to **all passive components of SN 29500-4** (Tables 1–4), including transformers, Variable rows and Table 4. | User: "they are also passive components … add them". |
| D10 | 2026-09-22 | Transcription confirmed accurate (Appendix A). **No per-row table references.** Only one edition string at package level: `SN 29500-4:2004-03`. | User: references not needed. The edition is kept for safety-case traceability and future editions. |
| D11 | 2026-09-22 | θ₁ semantics: capacitor temperature (T1), resistor element temperature (T2), average winding temperature (T3). The Variable capacitor θ₁ = 40 °C. | User confirmation. |
| D12 | 2026-09-22 | SN stress factors are **computed from equations (4.4) and (4.5)**. Tables 5, 6 and 8 are golden test fixtures, not lookup data. Table 9 (π_Q) and Table 10 (R) are lookup data. | The tables are rounded samples of the formulas; all ~280 values verified to match. |
| D13 | 2026-09-22 | Physical constants are **per standard**: SN uses 11605 eV⁻¹, 273 K and θ_U,ref = 40 °C, as SN writes them. IEC 61709 keeps 1/8.616e-5. | Reproduce each standard's own tables exactly (Δ ≤ 0.14%). |
| D15 | 2026-09-22 | **π_Q:** the quality grade (LL / GP) is a **required** input for every SN capacitor, with no default. | Q14. A silent GP default would double λ unseen; a silent LL default would halve it. |
| D16 | 2026-09-22 | **Below-table floors follow SN:** U/U_max < 0.1 is held at 0.1, and θ₂ < 25 °C (resistors, inductors) is held at 25 °C. Both are flagged. Recorded as a per-standard policy in the SN data (the 61709 path keeps compute-and-flag). | Q15. SN tabulates "≤" columns. |
| D17 | 2026-09-22 | **π_W is in v1**, optional: W defaults to 1 (continuous), which is a no-op. λ₀ = λ_ref · π_T(θ₀), **literally as the formula states** (no π_U or π_Q). | Q16. |
| D18 | 2026-09-22 | The **Ta non-solid Ea₂** discrepancy in the 61709 code is tracked as a **separate change**: confirm against IEC 61709 Table 39/40, then fix `capacitor.py:85` with a golden test. It is not part of this feature. | Q17. It keeps this feature from changing existing 61709 numbers. |
| D19 | 2026-09-22 | **Cross-standard reconciliation (Q9):** when the base and operating standards differ, λ_ref is converted to the operating standard's θ_ref: λ_ref′ = λ_ref / π_T,op(θ_ref,base ; θ_ref,op). The conversion is recorded in the breakdown. It is a no-op when the θ_refs agree. If the operating standard has no π_T for the type, the rate is temperature-independent under that model, so no conversion is needed and a flag records it. _(Refined while planning: an error would reject a valid, temperature-independent case.)_ | The recommendation was accepted. |
| D20 | 2026-09-22 | **Migration (Q6):** Custom, IEC 62380 and IEC 61709 are *registered behind* the new standards registry now (one dispatch path). Their computation modules (`iec62380.py`, `taxonomy.py`, the family plugins, `iec61709_failuremode.py`) are wrapped by adapters, **not rewritten**. The existing golden suites must pass unchanged. | The recommendation was accepted. |
| D21 | 2026-09-22 | **Frontend (Q7):** metadata-driven norm selection, Mapping step and operating-input form, served by a new `GET /standards` catalogue. The hard-coded `"IEC62380"` / `"IEC61709"` branches (P11–P14) are removed. The legacy `components/fmeda/*` is out of scope. | The recommendation was accepted. |
| D22 | 2026-09-22 | **Mapping (Q8 / D5):** the IEC 61709 vocabulary is the pivot. Each standard declares its mapping to the pivot once (a default, alternatives, `derives`, ambiguity), as 62380 already does. The Mapping step shows, per component, the vocabularies the chosen providers need. Direct pair overrides are allowed but not needed in v1. | The recommendation was accepted. |
| D23 | 2026-09-22 | **Fused slots (Q10):** the registry schema allows a standard to declare `fused: [base, operating]`, and the validator enforces it. Nothing uses it in v1. | The recommendation was accepted; FIDES-ready. |
| D24 | 2026-09-22 | **SAW filter (Q18):** the default mapping is `other_passive / filter / standard` (the `passive_filter` mode group), with `saw_vco` as the alternative, marked ambiguous. | `saw_vco`'s modes (tuning loss, no output) describe an oscillator, not a filter. |
| D28 | 2026-09-23 | **Q21:** option (c) is the target: a golden (fault-free) run measures operating voltage and power and updates the ratings. It is **planned as a follow-on feature**. This feature ships source A (the standard's data) plus the existing user-entered operating inputs. The provisional reference-condition mode is not in this feature. | User: "I want option c … we'll plan and implement down the line." |
| D29 | 2026-09-23 | **Q23:** op-amps, comparators and voltage monitors use eq. 4.1 (π_U·π_T·π_D). Every other Table 4 row, including HF ICs, uses eq. 4.2 (π_T·π_D). | §4 wording: "extended operating-voltage range" vs "fixed supply voltage". |
| D30 | 2026-09-23 | **Q24:** the last PLD row is **one group** (`eeprom_flash_basis`) spanning G1–G5. | The numbers are identical either way; one group keeps every tabulated cell selectable. |
| D31 | 2026-09-23 | **Q25:** PLDs with an EPROM or EEPROM/FLASH basis use the **special** π_T constants (0.3 / 0.3 / 0.6). | Same memory technology; consistent with our IEC 61709 code. |
| D32 | 2026-09-23 | **Q26 and the extras:** out of scope, recorded as data notes. These are π_F (early failures), the bare-chip multiplier, the SRAM soft-error rate, and pulsed operation. The "consult manufacturer" power-semiconductor row is **not in the SN vocabulary** in v1; the user can use the Custom base norm for it. | None of these is a constant tabulated rate. |
| D33 | 2026-09-23 | **IC complexity columns are modelled as subtypes:** one SN triple per (type × complexity column), each with its own λ_ref and θ_vj,1. "—" cells are simply absent. | This reuses the triple lookup, the per-triple θ, the mapping and the UI cascade unchanged; there is no new complexity input. |
| D34 | 2026-09-23 | **Part 2 Table 3, CMOS row, is split** into CMOS B types (π_U with U_ref = 5 V, eq. 4.3) and HCMOS/ACMOS types (π_T only). Analog switches also get π_D (CMOS B analog switch: π_U·π_T·π_D). | Footnote 3 applies U_ref only to CMOS B; footnote 2 applies π_D to analog switches. |
| D35 | 2026-09-23 | **Drift sensitivity:** a new request input `drift_sensitive: bool`, **required** wherever π_D applies (π_D = 2 if true, 1 if false). Never defaulted. | A ×2 factor must be a stated engineering decision (§5F source E). |
| D36 | 2026-09-23 | **Editions are per part:** each SN row carries its own edition (`SN 29500-2:2010-09`, `-3:2009-06`, `-4:2004-03`). The catalogue shows `SN 29500-2:2010-09 / -3:2009-06 / -4:2004-03`. | Three parts, three editions. |
| D37 | 2026-09-23 | **Warnings are separate from method notes (Q27):** a breakdown carries `warnings` (findings about this component's inputs, always shown) apart from `flags` (method notes, not shown). A message lives in exactly one list. `warnings` holds: the SN §5C.4 hold-and-flag cases (θ, U/U_max and U held at a floor, values outside the tabulated range, U/U_max > 1, rated temperature exceeded); a supplied input the chosen standards do not use; and, on the IEC 61709 path, θ_op above the rated temperature, a custom θ_ref and a π_U/π_I below the table floor. The drawer opens with a "Check this input" callout, and each row gets a warning marker whose tooltip lists the messages (operating and review steps). Stored breakdowns without the field load with an empty list and pick it up on recompute. | The UI had hidden every flag because of the method prose, which hid the findings that matter too; splitting them at the source fixes this without filtering by prefix in the UI. |
| D27 | 2026-09-23 | **Proposal (pending):** auto-fill the pre-simulation phases per §5F. The standard's data (source A) fills automatically; B, C and D pre-fill where available; E is always a user decision. An opt-in, flagged provisional computation at reference conditions is available. | User: "most of the fields can be filled right?" Yes: source A covers every constant and table value. |
| D26 | 2026-09-23 | **Extraction method for SN 29500 PDFs:** a hybrid of three checks. (1) Programmatic extraction (pdfplumber) supplies all numbers. (2) Rendered page images settle merged cells, footnote references and formulas. (3) Every tabulated π value is recomputed from the standard's own equation. Validated on Part 4: 190 of 190 confirmed values reproduced, 0 mismatches. Across Parts 2 and 3, 796 tabulated π cells were formula-checked; the only disagreements are 3 errors in the source itself (Q20). | The PDFs are born-digital (a Word text layer, no scans), but the German/English two-column layout interleaves prose, and the symbol font drops λ/θ/π. The numbers extract cleanly; the layout needs eyes. |
| D25 | 2026-09-23 | **Scope widened:** also integrate **SN 29500-2 (integrated circuits)** and **SN 29500-3 (discrete semiconductors)**. The rest of the norm (opto, relays, connectors, …) stays out of scope. The data is to be extracted from the user's PDFs. | User: "we dont need to integrate the entire norm, but lets integrate active and ICs part". |
| D14 | 2026-09-22 | The SN operating provider reuses the existing `pi_t_steps` / `pi_u_ratio` forms (parameterised) and adds `categorical` (π_Q) and a post-λ `duty_cycle` stage (π_W). No new family modules. | §5C.2: the forms and nearly all constants are identical to 61709. |

## 7. Open questions
- ~~Q1. Which combinations?~~ → resolved by D2 (free mixing).
- ~~Q11. Transformers and Variable rows in scope?~~ → yes, plus all of Table 4 (D9).
- ~~Q12. SN 29500-4 data~~ → received: base rates (Appendix A) and stress models (Appendix B).
- ~~Q13. Table 4 stress factors?~~ → none: λ = λ_ref (eq. 4.3).
- ~~Q3. Does the SN model form match the 61709 plugins?~~ → yes (§5C.2).
- ~~Q14–Q17~~ → resolved by D15–D18 (the recommendations were accepted).
- ~~Q18. Appendix C mapping + SAW filter~~ → approved; SAW filter per D24.
- ~~Q5, Q6, Q7, Q8, Q9, Q10~~ → resolved by D19–D23. (Q5: every SN type has a 61709 parent, per Appendix C.)
- **Q20. Errors found in the source documents** (verified against the page images; they affect only the golden-test fixtures, since π values are computed from the equations):
  - (a) SN 29500-3 Table 7, row θ_j,1 = 160 °C: the 30 °C and 35 °C cells are swapped (0.0054 / 0.0044; the formula gives 0.0044 / 0.0054).
  - (b) SN 29500-2 Table 7: π_U at 11 V is printed as 1.7, but exp(0.1·6) = 1.82, while its neighbours fit the formula.
  - (c) SN 29500-3 Table 2: the Z-diode rows cite footnotes 4)/3) in the opposite order to the footnote texts.
- **Q19. SN 29500-2 / -3 data (D25):** the draft transcription is in **Appendices D and E**, awaiting confirmation. All 170 base-rate values were machine-checked against the extraction.
- **Q21. Auto-fill scope (§5F):** which of the sources B (mission profile), C (BOM parsing) and D (operating point from a nominal simulation run) are in this feature, and is the provisional reference-condition mode wanted?
- **Q22. IEC 61709 logic-family θ_ref in our code vs SN 29500-2 Table 3.**
  - Ours: ECL 100k 70 °C, ECL 10(LV)E(L) 75 °C; SN: 75 °C and 60 °C.
  - SN's bipolar RS422/RS232 bus-driver rows have no counterpart in our code.
  - This is either a real difference between the standards or a transcription slip. Verify against IEC 61709 Table 7, as a separate change (like §5E).
- **Q23.** Confirm the row → model mapping in Appendix E.5: eq. 4.1 for op-amps, comparators and voltage monitors; eq. 4.2 for all other analog ICs.
- **Q24.** Appendix E.6, last row: is "EEPROM basis / FLASH-EPROM" one PLD group spanning two rows, or two groups?
- **Q25.** Do PLDs with an EPROM / EEPROM / FLASH basis use the special π_T constants (Table 9 names only the memory types)?
- **Q26.** Is the early-failure factor π_F (Part 2 Table 12, Part 3 Table 9) in scope? It depends on operating time, not a constant rate. _Recommendation: out of scope for a constant-rate FMEDA; record it as a note._ To extract: the base-rate tables and their reference conditions (θ_ref at the junction), the π_U / π_T / π_I models and constants, any complexity bands (transistor / gate / bit counts), and the edition string of each part. Then compare against the existing IEC 61709 `ic` / `discrete_semi` plugins, as §5C.2 did for the passives.
- ~~**Q27. Surfacing per-component warnings (found in the browser test, 2026-09-23).**~~ → Resolved by D37. Original question: The SN operating stage flags its §5C.4 hold-and-flag cases. Examples: U1 at 2.5 V is held at 3 V (π_U 0.819, which is correct), θ is held at 25 °C, U/U_max is held at the lowest ratio, and an input that was supplied but not used is reported as ignored. But `BreakdownDetails.tsx` has deliberately rendered no `breakdown.flags` since the module was first built. The reason is that the IEC 62380 path fills them with method text that is the same for every part of a type. So the user sees a clamped result with no notice. _Recommendation: add a separate `warnings` list for findings about this one component. The SN stage writes its clamp, out-of-range and ignored-input messages there. The drawer renders them, and the row gets a warning marker. Method notes stay in `flags`, and the legacy paths emit no warnings, so their UI stays as it is. Optionally, the two per-component cases on the IEC 62380 path that are hidden today move into `warnings` as well: θ_op above the rated junction temperature, and a custom θ_ref._
- **Q28. Bulk temperature (§5G):** does the bulk edit set ambient θ_amb, with θ₂ derived as θ_amb + P·R_th, or θ₂ directly? _Recommendation: ambient, and derive θ₂._
- **Q29. Source of U_max:** BOM description parsing, a rated-voltage column in the base step, or both? For transistors and op-amps, which rating counts: V_CEO / V_DS,max, or the maximum supply?
- **Q30. Which voltage the golden run reports per kind of part:** across the terminals for two-terminal parts, V_CE / V_DS for transistors, the supply pin for ICs. And which statistic of the transient: the DC operating point, the mean, or the peak? _Recommendation: peak, as the conservative choice for ripple._
- **Q31. BOM parts missing from the netlist** (joined by RefDes): they stay manual and carry a warning. Confirm.
- **Q32. Provenance and re-runs:** each input records whether it was user-entered or backfilled from golden run N. A re-run never overwrites a value the user edited. Confirm.
- **Q33. Operating modes:** one golden run for the document, or one per mission-profile mode (which would also feed π_W and the duty cycle)?
- Q8 (parked per D5). How do part identities cross vocabularies? Pairwise mappings (A→B for every pair) or one **pivot vocabulary**, where each standard maps its types to the pivot once?
- Q9. Reference-condition reconciliation when the base and operating standards differ: renormalise λ_ref (using the operating standard's own π_T between the two θ_refs), or flag, or block?
- Q10. Fused slots (FIDES-like): confirm that a standard may declare base + operating as inseparable.
- ~~Q2. Edition and parts?~~ → SN 29500-4:2004-03 (passive components) for v1. The other parts come later.
- ~~Q4. SN reference conditions?~~ → θ₁ and U_ref/U_max per type (§5B). Cross-standard renormalisation is still covered by Q9.
- Q5. For SN types with no clean 61709 equivalent: no mode split (flagged, `status=no_table`), or a manual mode assignment?
- Q6. Migration: refactor the existing 62380 / 61709 paths onto the new registry in this feature, or only build the new abstraction and move the old paths later?
- Q7. Frontend scope: is the norm/phase UI made fully metadata-driven now?

## 8. Implementation plan
**Detailed plan (20 tasks, with code and tests):** [`docs/superpowers/plans/2026-09-22-sn29500-pluggable-standards.md`](../superpowers/plans/2026-09-22-sn29500-pluggable-standards.md). Part A has the backend Tasks 0–12; Part B has the frontend Tasks 13–19. The build is subagent-driven. The outline below is the original skeleton, kept for reference.
1. Standards registry and protocols (no behaviour change; the existing norms are registered behind it; golden tests stay green).
2. _(Deferred per §5C: the existing 61709 family modules are not rewritten in v1. The SN path uses factor specs; migrating 61709 to specs is Q6.)_
3. Generic component-identity map + read shim for stored `component` / `base_component`.
4. Metadata-driven validators, taxonomy endpoints and document-creation options.
5. Generic standard-data loader + schema (base-rate rows, factor specs, provenance) with import-time validation.
6. SN 29500 **RLC** vocabulary + base-rate data file (§5B).
7. Form library (`engine/forms/`: `arrhenius_2ea` and `voltage_ratio` wrapping the existing `stress_factors.py` primitives with per-standard constants; new `categorical` and `constant`), a generic spec-driven operating provider, SN 29500-4 `stress_models.yaml` (Appendix B), out-of-range policies (§5C.4), and a required-inputs endpoint.
7a. The post-λ `duty_cycle` stage (π_W, §5D), if Q16 = v1.
8. Dynamic mapping between vocabularies per the selected providers (IEC 61709 as the pivot, D22; SN mapping per Appendix C).
9. Frontend: metadata-driven norm selection, a spec-driven operating-inputs form, and a generic Mapping phase.
10. Golden tests: all 51 base rates (Appendix A), all ~280 π values from Tables 5, 6 and 8 (Appendix B.6), π_Q and π_W worked examples, and regression of the 62380 / 61709 goldens.

---

## Appendix A — SN 29500-4:2004-03 base failure rates (confirmed transcription)
λ_ref is in FIT (1 FIT = 1 failure per 10⁹ component hours). The keys are the proposed `(class, technology, subtype)`; the final spelling is fixed at implementation. The **codes** are stored as aliases for later BOM auto-classification.

### A.1 Table 1: Capacitors (θ₁ = capacitor temperature, 40 °C for every row)
| class / technology / subtype | Label (SN) | Codes | λ_ref | θ₁ | U_ref/U_max |
|---|---|---|---|---|---|
| capacitor / metal_foil / polystyrene | Metal foil, polystyrene | KS | 1 | 40 | 0.5 |
| capacitor / metal_foil / polypropylene | Metal foil, polypropylene | KP | 1 | 40 | 0.5 |
| capacitor / metal_foil / polycarbonate | Metal foil, polycarbonate | KC | 2 | 40 | 0.5 |
| capacitor / metal_foil / pet | Metal foil, polyethylene terephthalate | KT | 1 | 40 | 0.5 |
| capacitor / metallized_film / pet | Metallized film, PET | MKT | 0.7 | 40 | 0.5 |
| capacitor / metallized_film / polycarbonate | Metallized film, polycarbonate | MKC | 0.7 | 40 | 0.5 |
| capacitor / metallized_film / polypropylene | Metallized film, polypropylene | MKP | 0.7 | 40 | 0.5 |
| capacitor / metallized_film / acetyl_cellulose | Metallized film, acetyl cellulose | MKU | 0.7 | 40 | 0.5 |
| capacitor / metallized_paper / standard | Metallized paper (film) | MP, MKV | 2 | 40 | 0.5 |
| capacitor / mica / standard | Mica | — | 1 | 40 | 0.5 |
| capacitor / glass / standard | Glass | — | 2 | 40 | 0.5 |
| capacitor / ceramic / ldc | Ceramic, low dielectric constant (NDK) | C0G, NP0 | 1 | 40 | 0.5 |
| capacitor / ceramic / mdc | Ceramic, medium dielectric constant (MDK) | X7R, X5R | 2 | 40 | 0.5 |
| capacitor / ceramic / hdc | Ceramic, high dielectric constant (HDK) | Z5U, Y5V, Y4T | 5 | 40 | 0.5 |
| capacitor / aluminium_electrolytic / non_solid | Al electrolytic, non-solid electrolyte | — | 5 | 40 | **0.8** |
| capacitor / aluminium_electrolytic / solid | Al electrolytic, solid electrolyte | — | 3 | 40 | **0.8** |
| capacitor / tantalum_electrolytic / non_solid | Ta electrolytic, non-solid electrolyte | — | 10 | 40 | 0.5 |
| capacitor / tantalum_electrolytic / solid | Ta electrolytic, solid electrolyte | — | 1 | 40 | 0.5 |
| capacitor / variable / standard | Variable | — | 10 | 40 | **— (no π_U)** |

### A.2 Table 2: Resistors (θ₁ = resistor element temperature)
| class / technology / subtype | Label (SN) | Rule | λ_ref | θ₁ |
|---|---|---|---|---|
| resistor / carbon_film / le_100k | Carbon film ≤ 100 kΩ | band R ≤ 100 kΩ | 0.3 | 55 |
| resistor / carbon_film / gt_100k | Carbon film > 100 kΩ | band R > 100 kΩ | 1 | 55 |
| resistor / metal_film / standard | Metal film | — | 0.2 | 55 |
| resistor / network / standard | Network (film circuit), standard | **per element** | 0.1 | 55 |
| resistor / network / custom | Network (film circuit), custom design | **per element** | 0.5 | 55 |
| resistor / metal_oxide / standard | Metal oxide | — | 5 | 85 |
| resistor / wire_wound / standard | Wire-wound | — | 5 | 85 |
| resistor / variable / standard | Variable | — | 30 | 55 |

### A.3 Table 3: Inductors and transformers (θ₁ = average winding temperature)
| class / technology / subtype | Label (SN) | Rule | λ_ref | θ₁ |
|---|---|---|---|---|
| inductor / emc / le_3a | Inductor for EMC applications ≤ 3 A | band I ≤ 3 A | 1.5 | 60 |
| inductor / emc / gt_3a | Inductor for EMC applications > 3 A | band I > 3 A | 3 | 85 |
| inductor / signal / low_frequency | LF inductors and transformers ≤ 25 kHz | band f ≤ 25 kHz | 3 | 55 |
| inductor / signal / high_frequency | HF inductors and transformers > 25 kHz | band f > 25 kHz | 5 | 55 |
| inductor / power_transformer / standard | Mains transformers and SMPS transformers | — | 10 | 85 |

### A.4 Table 4: Other passive components (no θ₁)
| class / technology / subtype | Label (SN) | Codes | λ_ref |
|---|---|---|---|
| other_passive / varistor / standard | Varistor | — | 1 |
| other_passive / ptc_thermistor / measuring | PTC thermistor, measuring applications | — | 5 |
| other_passive / ptc_thermistor / heating_starting | PTC thermistor, heating and starting applications | — | 5 |
| other_passive / ntc_thermistor / standard | NTC thermistor | — | 3 |
| other_passive / surge_arrester / standard | Surge arrester | — | 1 |
| other_passive / ceramic_resonator / standard | Ceramic resonator | — | 5 |
| other_passive / filter / standard | Filter | — | 10 |
| other_passive / saw / filter | Surface wave filter | OFW, SAW | 20 |
| other_passive / saw / oscillator | Surface wave oscillator | SAW | 30 |
| other_passive / oscillator / vco | Voltage-controlled oscillator | VCO | 40 |
| other_passive / piezoelectric / transducer_sensor | Piezoelectric transducers and sensors | — | 30 |
| other_passive / crystal / standard | Crystal | — | 15 |
| other_passive / crystal_oscillator / xo | Crystal oscillator, clock | XO | 30 |
| other_passive / crystal_oscillator / vcxo | Crystal oscillator, voltage controlled | VCXO | 60 |
| other_passive / crystal_oscillator / tcxo | Crystal oscillator, temperature compensated | TCXO | 100 |
| other_passive / crystal_oscillator / ocxo | Crystal oscillator, oven controlled | OCXO | 200 |
| other_passive / feed_through / capacitor | Feed-through capacitor | DUKO | 5 |
| other_passive / feed_through / filter | Feed-through filter | DUFI | 5 |
| other_passive / fuse / standard | Fuse | — | 25 |

**Row count:** 19 capacitors + 8 resistors + 5 inductors/transformers + 19 other passives = **51 rows**. The golden test asserts every row's λ_ref against this appendix.

---

## Appendix B — SN 29500-4:2004-03 stress models (confirmed transcription)
Decimal commas are converted to points. All tabulated π values below were reproduced from eqs. (4.4) and (4.5) within table rounding on 2026-09-22.

### B.1 Table 5: capacitor π_U constants, eq. (4.4)
| π_U group | SN types | U_ref/U_max | C₂ | C₃ |
|---|---|---|---|---|
| `film_paper_metallized` | Paper, metallized paper (MP), metallized film (MKP, MKT, MKU), MKV | 0.5 | 1.07 | 3.45 |
| `film_polycarbonate` | Polycarbonate film metal foil (KC), metallized polycarbonate (MKC) | 0.5 | 1.5 | 4.56 |
| `film_ks_kp_kt` | PET film metal foil (KT), polypropylene film metal foil (KP), polystyrene (KS) | 0.5 | 1.29 | 4 |
| `glass` | Glass | 0.5 | 1.11 | 4.33 |
| `mica` | Mica | 0.5 | 1.12 | 2.98 |
| `ceramic` | Ceramic (all classes) | 0.5 | 1 | 4 |
| `al_non_solid` | Al electrolytic, non-solid | 0.8 | 1 | 1.36 |
| `al_solid` | Al electrolytic, solid | 0.8 | 1.9 | 3 |
| `ta_non_solid` | Ta electrolytic, non-solid | 0.5 | 1 | 1.05 |
| `ta_solid` | Ta electrolytic, solid | 0.5 | 1.04 | 9.80 |
| — | Variable | no π_U | | |

### B.2 Table 6: capacitor π_T constants, eq. (4.5); θ_U,ref = 40 °C, θ₁ = 40 °C
| π_T group | SN types | A | Ea₁ (eV) | Ea₂ (eV) | Tabulated up to |
|---|---|---|---|---|---|
| `cap_paper_group` | MP, MKP, MKT, MKU, MKV, KT, KP, KS (paper, metallized films, film metal foils) | 0.999 | 0.5 | 1.59 | 125 °C |
| `cap_polycarbonate` | KC, MKC | 0.998 | 0.57 | 1.63 | 125 °C |
| `cap_glass_mica` | Glass, mica | 0.86 | 0.27 | 0.84 | **85 °C** |
| `cap_ceramic` | Ceramic | 1 | 0.35 | — (single energy) | 125 °C |
| `cap_al_non_solid` | Al non-solid | 0.87 | 0.5 | 0.95 | 125 °C |
| `cap_al_solid` | Al solid | 0.4 | 0.14 | **0** | 125 °C |
| `cap_ta_non_solid` | Ta non-solid | 0.35 | 0.54 | **0** | **85 °C** |
| `cap_ta_solid` | Ta solid | 0.961 | 0.27 | 1.1 | 125 °C |
| `cap_variable` | Variable | 1 | 0.15 | — (single energy) | 125 °C |

Footnote 1 of Table 6: the relationship applies only up to the rated capacitor temperature. Above 125 °C, π_T may be calculated with (4.5) using the constants of this table.

### B.3 Table 7: resistor and inductor π_T constants, eq. (4.5)
| π_T group | Component | A | Ea₁ (eV) | Ea₂ (eV) | θ_U,ref |
|---|---|---|---|---|---|
| `resistor` | Resistors (all Table 2 types) | 0.873 | 0.16 | 0.44 | 40 °C |
| `inductor` | Inductors, transformers (all Table 3 types) | 0.996 | 0.06 | 1.13 | 40 °C |

θ₁ comes from the base-rate row (Appendix A): resistors 55 or 85 °C, inductors 55, 60 or 85 °C.

### B.4 Table 9: capacitor π_Q; Table 10: intermittent-operation constant R
| Capacitors | π_Q, LL | π_Q, GP |
|---|---|---|
| Metallized film (MKC, MKT), polystyrene (KS), polypropylene (KP), Al electrolytic, others | 1 | 2 |

LL = long life (Al electrolytic) / encapsulated (film). GP = general purpose (Al electrolytic) / non-encapsulated (film); see IEC 60384-1, 2.2.4. **All capacitor types: LL = 1, GP = 2.**

| Component | R |
|---|---|
| Capacitors: Al electrolytic | 0.50 |
| Capacitors: Ta electrolytic | 0.50 |
| Capacitors: others | 0.10 |
| Resistors | 0.05 |
| Inductors | 0.05 |
| Other passive: surge arrester | 1.00 |
| Other passive: others | 0.08 |

### B.5 Type → factor assignment (every Appendix A row)
| SN type (Appendix A key) | π_U group | π_T group | π_Q | R |
|---|---|---|---|---|
| capacitor / metal_foil / polystyrene (KS) | film_ks_kp_kt | cap_paper_group | yes | 0.10 |
| capacitor / metal_foil / polypropylene (KP) | film_ks_kp_kt | cap_paper_group | yes | 0.10 |
| capacitor / metal_foil / polycarbonate (KC) | film_polycarbonate | cap_polycarbonate | yes | 0.10 |
| capacitor / metal_foil / pet (KT) | film_ks_kp_kt | cap_paper_group | yes | 0.10 |
| capacitor / metallized_film / pet (MKT) | film_paper_metallized | cap_paper_group | yes | 0.10 |
| capacitor / metallized_film / polycarbonate (MKC) | film_polycarbonate | cap_polycarbonate | yes | 0.10 |
| capacitor / metallized_film / polypropylene (MKP) | film_paper_metallized | cap_paper_group | yes | 0.10 |
| capacitor / metallized_film / acetyl_cellulose (MKU) | film_paper_metallized | cap_paper_group | yes | 0.10 |
| capacitor / metallized_paper / standard (MP, MKV) | film_paper_metallized | cap_paper_group | yes | 0.10 |
| capacitor / mica / standard | mica | cap_glass_mica | yes | 0.10 |
| capacitor / glass / standard | glass | cap_glass_mica | yes | 0.10 |
| capacitor / ceramic / ldc, mdc, hdc | ceramic | cap_ceramic | yes | 0.10 |
| capacitor / aluminium_electrolytic / non_solid | al_non_solid | cap_al_non_solid | yes | 0.50 |
| capacitor / aluminium_electrolytic / solid | al_solid | cap_al_solid | yes | 0.50 |
| capacitor / tantalum_electrolytic / non_solid | ta_non_solid | cap_ta_non_solid | yes | 0.50 |
| capacitor / tantalum_electrolytic / solid | ta_solid | cap_ta_solid | yes | 0.50 |
| capacitor / variable / standard | — | cap_variable | yes | 0.10 |
| resistor / * (all 8 rows) | — | resistor | — | 0.05 |
| inductor / * (all 5 rows) | — | inductor | — | 0.05 |
| other_passive / surge_arrester / standard | — | — | — | 1.00 |
| other_passive / * (the other 18 rows) | — | — | — | 0.08 |

Consistency check: the U_ref/U_max values in Table 1 (Appendix A.1) equal the Table 5 group values for every type. The loader asserts this.

### B.6 Golden fixtures (tabulated π values, SN Tables 5, 6 and 8)
**Table 5, π_U vs U/U_max**
| Group | ≤0.1 | 0.2 | 0.3 | 0.4 | 0.5 | 0.6 | 0.7 | 0.8 | 0.9 | 1.0 |
|---|---|---|---|---|---|---|---|---|---|---|
| film_paper_metallized | 0.26 | 0.36 | 0.5 | 0.71 | 1 | 1.4 | 2 | 2.9 | 4.2 | 6.1 |
| film_polycarbonate | 0.23 | 0.3 | 0.42 | 0.63 | 1 | 1.7 | 2.9 | 5.2 | 9.8 | 19 |
| film_ks_kp_kt | 0.24 | 0.32 | 0.45 | 0.66 | 1 | 1.5 | 2.4 | 3.9 | 6.4 | 11 |
| glass | 0.19 | 0.28 | 0.42 | 0.64 | 1 | 1.6 | 2.5 | 4 | 6.3 | 10 |
| mica | 0.32 | 0.42 | 0.55 | 0.74 | 1 | 1.4 | 1.9 | 2.6 | 3.6 | 5 |
| ceramic | 0.2 | 0.3 | 0.45 | 0.67 | 1 | 1.5 | 2.2 | 3.3 | 5 | 7.4 |
| al_non_solid | 0.39 | 0.44 | 0.51 | 0.58 | 0.66 | 0.76 | 0.87 | 1 | 1.1 | 1.3 |
| al_solid | 0.15 | 0.16 | 0.19 | 0.24 | 0.31 | 0.44 | 0.64 | 1 | 1.6 | 2.8 |
| ta_non_solid | 0.66 | 0.73 | 0.81 | 0.9 | 1 | 1.1 | 1.2 | 1.4 | 1.5 | 1.7 |
| ta_solid | 0.021 | 0.053 | 0.14 | 0.37 | 1 | 2.7 | 7.4 | 20 | 56 | 154 |

**Table 6, capacitor π_T vs θ₂ (θ₁ = 40 °C)**
| Group | 20 | 30 | 40 | 50 | 60 | 70 | 80 | 85 | 90 | 100 | 105 | 110 | 120 | 125 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| cap_paper_group | 0.28 | 0.54 | 1 | 1.8 | 3.1 | 5.2 | 9 | 12 | 16 | 33 | 49 | 77 | 206 | 346 |
| cap_polycarbonate | 0.24 | 0.5 | 1 | 1.9 | 3.6 | 6.7 | 13 | 18 | 27 | 63 | 103 | 173 | 514 | 900 |
| cap_glass_mica | 0.45 | 0.67 | 1 | 1.54 | 2.48 | 4.2 | 7.45 | 10 | – | – | – | – | – | – |
| cap_ceramic | 0.41 | 0.65 | 1 | 1.5 | 2.2 | 3.1 | 4.4 | 5.1 | 6 | 8.1 | 9.3 | 10.7 | 14 | 16 |
| cap_al_non_solid | 0.26 | 0.51 | 1 | 1.9 | 3.7 | 7.2 | 14 | 20 | 28 | 55 | 77 | 107 | 206 | 286 |
| cap_al_solid | 0.88 | 0.94 | 1 | 1.07 | 1.15 | 1.23 | 1.32 | 1.37 | 1.42 | 1.52 | 1.6 | 1.63 | 1.75 | 1.81 |
| cap_ta_non_solid | 0.74 | 0.83 | 1 | 1.3 | 1.8 | 2.7 | 4 | 5 | – | – | – | – | – | – |
| cap_ta_solid | 0.49 | 0.7 | 1 | 1.45 | 2.2 | 3.7 | 7 | 10 | 15 | 32 | 49 | 73 | 165 | 245 |
| cap_variable | 0.68 | 0.83 | 1 | 1.2 | 1.4 | 1.6 | 1.9 | 2 | 2.2 | 2.5 | 2.6 | 2.8 | 3.1 | 3.3 |

**Table 8, resistor and inductor π_T vs θ₂**
| Component | θ₁ | ≤25 | 30 | 40 | 50 | 60 | 70 | 80 | 90 | 100 | 110 | 120 | 125 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Resistors | 55 | 0.49 | 0.56 | 0.71 | 0.89 | 1.1 | 1.4 | 1.8 | 2.2 | 2.8 | 3.6 | 4.6 | 5.1 |
| Resistors | 85 | 0.25 | 0.28 | 0.35 | 0.45 | 0.56 | 0.71 | 0.89 | 1.1 | 1.4 | 1.8 | 2.3 | 2.6 |
| Inductors, transformers | 55 | 0.79 | 0.82 | 0.89 | 0.96 | 1.1 | 1.2 | 1.5 | 2.3 | 4.3 | 8.8 | 19 | 29 |
| Inductors, transformers | 60 | 0.75 | 0.78 | 0.84 | 0.91 | 1 | 1.1 | 1.5 | 2.2 | 4 | 8.4 | 18 | 27 |
| Inductors, transformers | 85 | 0.43 | 0.44 | 0.48 | 0.52 | 0.57 | 0.66 | 0.83 | 1.3 | 2.3 | 4.8 | 10 | 15 |

**Golden tolerance:** each computed value must round to the tabulated value at the table's printed precision (relative error ≤ half a unit in the last printed digit, with a floor of ±6% for two-significant-figure entries). A "–" cell asserts the out-of-range flag, not a value.

---

## Appendix C — Proposed SN 29500-4 → IEC 61709 mapping, for the modes axis (draft for review, Q18)
This is used only to pick the IEC 61709 Annex A failure-mode table when a document's modes norm is IEC 61709 (D1). Derived from the live 61709 taxonomy on 2026-09-22. Nearly every mapping is **many-to-one and unambiguous**: SN splits finer than 61709 (value bands, film sub-types, oscillator kinds), so each SN type has exactly one 61709 parent. The Mapping step shows these as pre-confirmed defaults; the user can still override.

| SN type | → IEC 61709 leaf | Note |
|---|---|---|
| capacitor / metal_foil / polystyrene, polypropylene, pet (KS, KP, KT) | capacitor / film / polystyrene_pp_pet | |
| capacitor / metal_foil / polycarbonate (KC); metallized_film / polycarbonate (MKC) | capacitor / film / polycarbonate | |
| capacitor / metallized_film / pet, polypropylene, acetyl_cellulose (MKT, MKP, MKU); metallized_paper (MP, MKV) | capacitor / film / paper_metallized | |
| capacitor / mica; glass; variable | same-named 61709 leaf | |
| capacitor / ceramic / ldc | capacitor / ceramic / standard | **derives `ceramic_class = class1`** (Annex A.6 discriminator) |
| capacitor / ceramic / mdc, hdc | capacitor / ceramic / standard | **derives `ceramic_class = class2`** |
| capacitor / aluminium_electrolytic / non_solid, solid | same-named 61709 leaf | |
| capacitor / tantalum_electrolytic / non_solid, solid | same-named 61709 leaf | |
| resistor / carbon_film / le_100k, gt_100k | resistor / carbon_film / standard | |
| resistor / metal_film; metal_oxide; wire_wound; variable | same-named 61709 leaf | |
| resistor / network / standard, custom | resistor / network_film / standard | |
| inductor / emc / le_3a, gt_3a | same-named 61709 leaf | |
| inductor / signal / low_frequency | inductor / low_frequency / standard | |
| inductor / signal / high_frequency | inductor / high_frequency / standard | |
| inductor / power_transformer / standard | inductor / mains_smps_transformer / standard | |
| other_passive / varistor; surge_arrester; ceramic_resonator; filter; piezoelectric; crystal; fuse | same-named 61709 leaf | |
| other_passive / ptc_thermistor / measuring, heating_starting | other_passive / thermistor / ptc | |
| other_passive / ntc_thermistor / standard | other_passive / thermistor / ntc | |
| other_passive / saw / oscillator; oscillator / vco | other_passive / saw_vco / standard | |
| other_passive / saw / filter | other_passive / filter / standard (default); alternative saw_vco / standard | `ambiguous: true` (D24) |
| other_passive / crystal_oscillator / xo, vcxo, tcxo, ocxo | other_passive / crystal_oscillator / standard | |
| other_passive / feed_through / capacitor (DUKO), filter (DUFI) | other_passive / feedthrough / capacitor, filter | |

61709 passive leaves with **no SN source**: capacitor / hybrid / deposited; capacitor / aluminium_electrolytic / polymer; resistor / thin_film_hybrid and thick_film_hybrid; and all of the `microwave` family. They are not selectable under an SN base or operating axis in v1.

---

## Appendix D — SN 29500-3:2009-06 discrete semiconductors (DRAFT transcription, pending confirmation)
Extracted with the D26 method: the numbers come from the PDF text layer, merged cells were settled against the extracted grid and the page image, and every π table was recomputed from the equation. Decimal commas are converted to points. Values in **(brackets)** are rates the standard marks as based on little operating experience. Keys are proposals; final spellings are fixed at implementation.

### D.1 Reference conditions (§2)
- Operating time: more than 1 000 h.
- Operating voltage: **50 % of the maximum permissible voltage** for transistors, i.e. U_ref/U_max = 0.5.
- Junction temperature θ_j,1: given per type in Tables 1–3. It was determined at a mean ambient θ_U = 40 °C with free convection.
- Mean ambient θ_U,ref = 40 °C.
- Environment: IEC 60721-3 classes 3K3 / 3M3 / 3C2 / 3S2 (transport 2K4 / 2M2 / 2C2 / 2S2; storage 1K5 / 1M3 / 1C2 / 1S2).
- Operating mode: continuous duty under constant stress.
- Applies to wired and SMT parts.
- **Bare chips:** multiply the rate by **at least 2** if there is no own experience with the mounting technology. Applies to all three tables.

### D.2 Table 1: Transistors (λ_ref in FIT, θ_j,1 in °C)
| class / technology / subtype | Label (SN) | λ_ref | θ_j,1 | Model | π_D? |
|---|---|---|---|---|---|
| transistor / bipolar_universal / standard | Bipolar, universal (e.g. TO18, TO92, SOT(D)(3)23 or similar), low frequency | 3 | 55 | 4.1 | yes |
| transistor / bipolar_array / standard | Transistor arrays, low frequency | 12 | 55 | 4.1 | yes |
| transistor / bipolar_low_power / standard | Bipolar, low power (e.g. TO5, TO39, SOT223, SO8, SMA–SMC) | 20 | 85 | 4.2 | — |
| transistor / bipolar_power / standard | Bipolar, power (e.g. TO3, TO220, D(D)-Pack) | 60 | 100 | 4.2 | — |
| transistor / fet / junction | FET, junction | 5 | 55 | 4.2 | — |
| transistor / fet / mos | FET, MOS | 5 | 55 | 4.2 | — |
| transistor / mos_power / standard | MOS, power (SIPMOS) (e.g. TO3, TO220, D(D)-Pack) | 60 | 100 | 4.2 | — |
| transistor / igbt_power / standard | IGBT, power (e.g. TO3, TO220, D(D)-Pack) — **not in IEC 61709** | 60 | 100 | 4.2 | — |
| transistor / bipolar_microwave / small_signal | Microwave (RF > 800 MHz), bipolar, wide band small signal | 10 | 55 | 4.2 | — |
| transistor / bipolar_microwave / power | Microwave, bipolar, power | 200 | 125 | 4.2 | — |
| transistor / gaas_fet / low_noise | Microwave, GaAs FET, small signal low noise | 25 | 95 | 4.2 | — |
| transistor / gaas_fet / medium_power | Microwave, GaAs FET, medium power | 50 | 110 | 4.2 | — |
| transistor / gaas_fet / high_power | Microwave, GaAs FET, high power | 250 | 145 | 4.2 | — |
| transistor / mosfet_microwave / small_signal | Microwave, MOSFET, wide band small signal | 10 | 55 | 4.2 | — |
| transistor / mosfet_microwave / power | Microwave, MOSFET, power | 200 | 125 | 4.2 | — |

Footnote 1) applies to bipolar universal and arrays: for drift-sensitive circuits, apply π_D (§4.3).

### D.3 Table 2: Diodes
| class / technology / subtype | Label (SN) | λ_ref | θ_j,1 | Model | π_D? |
|---|---|---|---|---|---|
| diode / universal / standard | Universal diode (also with avalanche characteristics) | 1 | 55 | 4.3 | yes |
| diode / schottky / standard | Schottky diode | 1 | 55 | 4.3 | yes |
| diode / limiting_suppressor / standard | Limiting diode (suppressor diode) | 7 | 40 | 4.4 | — |
| diode / zener / voltage_protection | Z-diode (P_tot < 1 W), voltage protection | 1 | 40 | 4.4 | — |
| diode / zener / power_stabilization | Z-diode, power, stabilization | 25 | 100 | 4.4 | — |
| diode / reference / standard | Reference diode | 7 | 45 | 4.4 | — |
| diode / microwave_signal / detector | Microwave diode, small signal, detector | 20 | 45 | 4.4 | — |
| diode / microwave_signal / capacitance | Microwave diode, small signal, capacitance | 10 | 45 | 4.4 | — |
| diode / microwave_signal / mixer | Microwave diode, small signal, mixer | 20 | 70 | 4.4 | — |
| diode / microwave_signal / pin | Microwave diode, small signal, PIN | 5 | 55 | 4.4 | — |
| diode / microwave_power / storage_varactor | Microwave diode, power, storage varactor | 200 | 100 | 4.4 | — |
| diode / microwave_power / gunn | Microwave diode, power, Gunn | 500 | 160 | 4.4 | — |
| diode / microwave_power / impatt | Microwave diode, power, IMPATT | **(500)** | 180 | 4.4 | — |
| diode / microwave_power / pin | Microwave diode, power, PIN | 50 | 100 | 4.4 | — |
| diode / hv_rectifier / standard | High-voltage rectifier diode | **(200)** | 85 | 4.4 | — |

Footnotes:
- 3) Voltage protection may be calculated without self-heating (θ_j,1 = 40 °C).
- 4) Stabilization must include self-heating.
- In the source, the Z-diode rows cite these the opposite way round (Q20c). The texts are unambiguous about which applies to which.
- Reference and microwave diodes use the **transistor π_T constants** (Table 6); all other diodes use the diode constants.

### D.4 Table 3: Power semiconductors
| class / technology / subtype | Label (SN) | λ_ref | θ_j,1 | Model |
|---|---|---|---|---|
| power_semiconductor / rectifier / standard | Rectifier diodes (also with avalanche characteristics) | 2 | 70 | 4.4 |
| power_semiconductor / bridge / standard | Rectifier bridges | 10 | 85 | 4.4 |
| power_semiconductor / schottky / standard | Schottky diodes (power) | 10 | 85 | 4.4 |
| power_semiconductor / thyristor / standard | Thyristors | 50 | 85 | 4.4 |
| power_semiconductor / triac_diac / standard | Triacs, Diacs | 75 | 85 | 4.4 |
| power_semiconductor / igbt_module / full_pack | IGBT module, full-pack (6-pulse line rectifier + 6-pulse motor inverter) — **not in IEC 61709** | 70 | 100 | 4.4 |
| power_semiconductor / igbt_module / six_pack | IGBT module, six-pack — **not in IEC 61709** | 70 | 100 | 4.4 |
| power_semiconductor / igbt_module / two_pack | IGBT module, two-pack — **not in IEC 61709** | 70 | 100 | 4.4 |
| power_semiconductor / igbt_module / one_pack | IGBT module, one-pack — **not in IEC 61709** | 70 | 100 | 4.4 |
| power_semiconductor / specialized / standard | Specialized and custom-made power semiconductors | **consult manufacturer** | **consult manufacturer** | 4.4 |

**Row count:** 15 transistors + 15 diodes + 10 power semiconductors = **40 types**. (This corrects the chat summary, which said 13 transistors and 16 diodes; the Z-diodes are 2 rows and the microwave power diodes 4.)

### D.5 Models (§4)
| Eq | Applies to | Model |
|---|---|---|
| 4.1 | bipolar universal transistors, transistor arrays | λ = λ_ref · π_U · π_T · π_D |
| 4.2 | all other transistors | λ = λ_ref · π_U · π_T |
| 4.3 | universal and Schottky diodes (Table 2) | λ = λ_ref · π_D · π_T |
| 4.4 | all other diodes and power semiconductors | λ = λ_ref · π_T |
| 4.5 | π_U, transistors | π_U = exp{C₃ · ((U/U_max)^C₂ − (U_ref/U_max)^C₂)} |
| 4.6 | π_T, all | the two-energy Arrhenius form, z = 11605·(1/T_U,ref − 1/T₂); T₁ = θ_j,1 + 273, T₂ = θ_j,2 + 273, T_U,ref = 313 K |
| — | junction temperature | θ_j,2 = θ_U + ΔT, ΔT = P · R_th (junction–ambient) |
| 4.8 | intermittent operation | λ_W = λ · π_W, π_W = W + R · (λ₀/λ) · (1 − W), **R = 0.08** (all discretes), λ₀ = λ_ref · π_T(θ₀) |

- **Table 4, π_U constants (transistors):** U_ref/U_max = 0.5, C₂ = 8, C₃ = 1.4. These equal the existing IEC 61709 transistor form (`stress_factors.pi_u_transistor`).
- **Table 6, π_T constants:**

| Group | Applies to | A | Ea₁ (eV) | Ea₂ (eV) | θ_U,ref |
|---|---|---|---|---|---|
| `transistor_ref_microwave` | transistors, reference diodes, microwave diodes | 0.9 | 0.3 | 0.7 | 40 |
| `diode_power` | diodes (except reference and microwave), power semiconductors | 1 | 0.4 | — (single energy) | 40 |

These equal the existing IEC 61709 `discrete_semi.DISCRETE_CONSTANTS` (`transistor_hf_diode`, `diode_power`).

- **π_D (§4.3):** 1 for circuits that are not drift-sensitive, **2** for drift-sensitive circuits. It applies only to bipolar universal transistors, transistor arrays, and universal and Schottky diodes.
- **Pulsed operation (§5):** the standard gives **no values**. Power semiconductors with bond connections in pulsed operation are expected to fail significantly more often; the values are to be obtained from the manufacturer under "alternating load frequency".
- **Early failures (§6, Table 9), π_F** (for parts conforming to SN 72500):

| Operating time | π_F | π_F,max |
|---|---|---|
| up to 30 h | 2.9 | 3 |
| 30 – 300 h | 2.2 | 3 |
| 300 – 1 000 h | 1.3 | 3 |
| above 1 000 h | 1 | 1 |

### D.6 Golden fixtures (recomputed from eqs. 4.5 / 4.6: 467 cells, all within 6 % except Q20a)
**Table 5, π_U for transistors vs U/U_max:** ≤0.3: 1 · 0.4: 1 · 0.5: 1 · 0.6: 1 · 0.7: 1.1 · 0.8: 1.3 · 0.9: 1.8 · 1.0: 4

**Table 7, π_T for transistors, reference and microwave diodes (A 0.9, Ea₁ 0.3, Ea₂ 0.7).** Rows are θ_j,1 = 40, 45, 55, 70, 85, 95, 100, 110, 125, 145, 160, 180. Columns are θ_j,2 = ≤25, 30, 35, 40, 45, 50, 55, 60, 65, 70, 75, 80, 85, 90, 95, 100, 110, 120, 125, 130, 140, 145, 150, 160, 175, 180, 200.
| θ_j,1 | values |
|---|---|
| 40 | 0.54 0.67 0.82 1 1.2 1.5 1.8 2.2 2.7 3.3 4.1 5.1 6.3 7.7 9.6 12 18 28 35 44 67 83 102 153 275 332 689 |
| 45 | 0.44 0.54 0.67 0.82 1 1.2 1.5 1.8 2.2 2.7 3.4 4.1 5.1 6.3 7.8 9.7 15 23 29 36 55 68 83 125 225 272 563 |
| 55 | 0.3 0.37 0.45 0.55 0.67 0.82 1 1.2 1.5 1.8 2.3 2.8 3.4 4.2 5.3 6.5 10 16 19 24 37 45 56 84 150 182 377 |
| 70 | 0.16 0.2 0.24 0.3 0.37 0.45 0.54 0.67 0.82 1 1.2 1.5 1.9 2.3 2.9 3.6 5.5 8.5 11 13 20 25 30 46 82 99 206 |
| 85 | 0.087 0.11 0.13 0.16 0.2 0.24 0.29 0.36 0.44 0.54 0.66 0.81 1 1.2 1.5 1.9 2.9 4.5 5.6 7 11 13 16 24 44 53 110 |
| 95 | 0.057 0.07 0.085 0.10 0.13 0.16 0.19 0.23 0.29 0.35 0.43 0.53 0.65 0.81 1 1.2 1.9 3 3.7 4.6 7 8.6 11 16 29 35 72 |
| 100 | 0.046 0.056 0.069 0.084 0.1 0.13 0.15 0.19 0.23 0.28 0.35 0.43 0.53 0.65 0.81 1 1.5 2.4 3.0 3.7 5.6 6.9 8.5 13 23 28 58 |
| 110 | 0.03 0.036 0.045 0.055 0.067 0.081 0.099 0.12 0.15 0.18 0.22 0.28 0.34 0.42 0.52 0.65 1 1.5 1.9 2.4 3.6 4.5 5.6 8.3 15 18 38 |
| 125 | 0.015 0.019 0.023 0.028 0.035 0.043 0.052 0.063 0.078 0.095 0.12 0.14 0.18 0.22 0.27 0.34 0.52 0.81 1 1.2 1.9 2.3 2.9 4.3 7.8 9.4 20 |
| 145 | 0.0066 0.0081 0.0099 0.012 0.015 0.018 0.022 0.027 0.033 0.041 0.05 0.061 0.076 0.094 0.12 0.14 0.22 0.34 0.43 0.53 0.81 1 1.2 1.85 3.3 4.0 8.3 |
| 160 | 0.0035 **0.0054 0.0044** 0.0066 0.0080 0.0098 0.012 0.015 0.018 0.022 0.027 0.033 0.041 0.051 0.063 0.074 0.12 0.19 0.24 0.3 0.44 0.54 0.67 1 1.87 2.2 4.6 — *the two bold cells are swapped in the source (Q20a)* |
| 180 | 0.0016 0.0020 0.0025 0.0030 0.0037 0.0045 0.0055 0.0067 0.0082 0.01 0.012 0.015 0.019 0.023 0.029 0.036 0.055 0.085 0.11 0.13 0.2 0.25 0.31 0.46 0.83 1 2.1 |

**Table 8, π_T for diodes (except reference and microwave) and power semiconductors (A 1, Ea₁ 0.4).** The columns are the same as Table 7.
| θ_j,1 | values |
|---|---|
| 40 | 0.47 0.61 0.79 1 1.3 1.6 2 2.4 3 3.7 4.4 5.4 6.5 7.7 9.2 11 15 20 24 27 36 41 47 61 87 98 151 |
| 55 | 0.24 0.31 0.4 0.51 0.64 0.80 1 1.2 1.5 1.9 2.3 2.7 3.3 3.9 4.7 5.5 7.6 10 12 14 18 21 24 31 44 50 77 |
| 70 | 0.13 0.17 0.21 0.27 0.35 0.43 0.54 0.67 0.82 1 1.2 1.5 1.8 2.1 2.5 3.0 4.1 5.6 6.5 7.5 9.9 11.3 13 17 24 27 41 |
| 85 | 0.074 0.095 0.12 0.16 0.2 0.25 0.31 0.38 0.46 0.57 0.69 0.83 1 1.2 1.4 1.7 2.3 3.2 3.7 4.3 5.6 6.4 7.3 9.5 14 15 23 |
| 100 | 0.044 0.056 0.072 0.092 0.12 0.15 0.18 0.22 0.28 0.34 0.41 0.49 0.59 0.71 0.84 1 1.4 1.9 2.2 2.5 3.3 3.8 4.4 5.6 8.0 9.0 14 |

**Floors:** both π_T tables start at "≤ 25 °C" and Table 5 at "≤ 0.3", so hold and flag per D16.

---

## Appendix E — SN 29500-2:2010-09 integrated circuits (DRAFT transcription, pending confirmation)
Same method and conventions as Appendix D. **"—"** means the standard gives no rate for that complexity, so the type/complexity combination is **not selectable**. θ_vj,1 is the reference *virtual (equivalent)* junction temperature. When the θ_vj,1 differs between complexity ranges of one type, it is shown per range.

### E.1 Reference conditions (§2)
- Operating time: more than **3 000 h**.
- Operating voltage: **rated voltage**, unless Tables 1–5 state otherwise (e.g. U_ref = 5 V for CMOS B, U_ref/U_max = 0.7 for op-amps).
- θ_vj,1: per type in Tables 1–5, determined at θ_U = 40 °C with free convection.
- θ_U,ref = 40 °C.
- Environment classes, operating mode, and wired + SMT applicability as in D.1.
- **Bare chips:** multiply by up to 2 if there is no own experience with the mounting technology. Table 4's German text says "mindestens 2" (*at least* 2) while its English says "up to two", which is a DE/EN inconsistency.
- λ_ref values are expected values for the lot population. Individual lots may deviate by up to about 2.5×.

### E.2 Table 1: Memories (complexity in bits)
The columns are bit-count ranges: **C1** 512–16K · **C2** 32K–64K · **C3** 128K–256K · **C4** 512K–1M · **C5** 2M–4M · **C6** 8M–16M · **C7** 32M–64M · **C8** 128M–256M · **C9** 512M–1G · **C10** 2G–4G.

| Type | C1 | C2 | C3 | C4 | C5 | C6 | C7 | C8 | C9 | C10 | θ_vj,1 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Bipolar RAM / FIFO, static | 50 | 60 | — | — | — | — | — | — | — | — | 75 |
| Bipolar PROM | 60 | 80 | — | — | — | — | — | — | — | — | 75 (merged) |
| MOS/CMOS/BiCMOS RAM, dynamic | 50 | 30 | 20 | 10 | 10 | 15 | 20 | 25 | 70 | (100) | **55 for C1–C8; 70 for C9–C10** |
| MOS/CMOS/BiCMOS RAM / FIFO, static slow (≥ 30 ns) | 15 | 10 | 10 | 10 | 10 | 30 | 50 | — | — | — | 55 |
| MOS/CMOS/BiCMOS RAM / FIFO, static fast (< 30 ns) | 30 | 25 | 15 | 25 | 40 | 55 | 90 | — | — | — | 70 |
| ROM, mask | 50 | 30 | 15 | 15 | 15 | 15 | 25 | — | — | — | 55 |
| EPROM, OTPROM (UV erasable) | 30 | 30 | 20 | 20 | 20 | 20 | 40 | — | — | — | 55 (merged) |
| FLASH | — | — | 30 | 30 | 40 | 50 | 70 | (100) | (200) | — | **55 for C3–C8; 70 for C9** |
| EEPROM, EAROM | 30 | 30 | 30 | 50 | — | — | — | — | — | — | 55 |

Footnotes:
- The values come from memories that are not continuously written or read.
- Bare memory chips: multiply by up to 2.
- 1) Memories below 512 bits are treated as MSI family circuits of the same technology (Table 3).
- 2) Static memories can have sporadic soft-error failures, removable by error correction or reloading. For these, **up to 1 000 FIT/Mbit** can be expected, depending on the application and technology. This is **not** included in λ_ref.
- π_T: EPROM, OTPROM, FLASH, EEPROM and EAROM use the **special** constants (Table 9); all others use the general constants.

### E.3 Table 2: Microprocessors and peripherals, microcontrollers, signal processors (degree of integration)
The columns are gates / transistors: **G1** ≤ 1k / ≤ 5k · **G2** > 1k–10k / > 5k–50k · **G3** > 10k–100k / > 50k–500k · **G4** > 100k–1M / > 500k–5M · **G5** 1M–10M / 5M–50M · **G6** 10M–100M / > 50M–500M.

| Technology | G1 | G2 | G3 | G4 | G5 | G6 | θ_vj,1 |
|---|---|---|---|---|---|---|---|
| Bipolar | 50 | — | — | — | — | — | 70 |
| NMOS | 50 | 60 | 100 | — | — | — | **70 for G1–G2 (merged with Bipolar); 90 for G3** |
| CMOS | 25 | 30 | 50 | 80 | 120 | (150) | **50 for G1; 60 for G2; 80 for G3; 90 for G4–G6** |
| BiCMOS | — | — | — | 50 | — | — | 75 |

### E.4 Table 3: Digital logic families, bus interfaces, bus drivers and receivers
The columns are **SSI/MSI** (1–100 gates / 5–500 transistors) and **LSI** (> 100 gates / > 500 transistors).

| Technology | Family / function | SSI/MSI | LSI | θ_vj,1 | U_ref |
|---|---|---|---|---|---|
| Bipolar | TTL, -LS, -A(L)S, -F, logic | 2 | 4 | **45 for SSI/MSI; 55 for LSI** | — |
| Bipolar | TTL, -LS, -A(L)S, -F, bus interface ¹⁾ | 5 | — | 55 | — |
| Bipolar | TTL S, logic + bus interface ¹⁾ | 10 | — | 80 | — |
| Bipolar | ECL 10k | 10 | — | 65 | — |
| Bipolar | ECL 100k | 15 | — | 75 | — |
| Bipolar | ECL 10(LV)E(L) / 100(LV)E(L)(P) | 15 | — | 60 | — |
| Bipolar | Bus driver / receiver RS422, RS423, RS485, CAN etc. | 15 | — | 70 | — |
| Bipolar | Bus driver / receiver RS232, RS644/899, CML etc. | 25 | — | 85 | — |
| CMOS | HCMOS, CMOS B, ACMOS (FCT, HC, A(U)C, LVX, LVC, LCX, LV, VCX, ALVC, AVC, AHC, VHC), logic | 3 | 5 | 45 | **5 V ³⁾** |
| CMOS | same families: analog switches ²⁾, bus interface ¹⁾ | 5 | 8 | 45 (merged) | **5 V ³⁾** (merged) |
| CMOS | Bus interface ¹⁾ GTL(p) | 8 | 12 | 50 | — |
| CMOS | Bus driver / receiver RS422, RS423, RS485, CAN etc. | 10 | — | 50 (merged) | — |
| CMOS | Bus driver / receiver RS232, RS644/899, CML etc. | 15 | — | 55 | — |
| BiCMOS | Logic | 3 | 5 | 45 | — |
| BiCMOS | Bus interface ¹⁾ ABT, BCT | 6 | 8 | 50 | — |
| BiCMOS | Bus interface ¹⁾ LVT, ALVT | 6 | 10 | 50 (merged) | — |
| BiCMOS | Bus interface ¹⁾ GTL(p) | 8 | 12 | 50 (merged) | — |
| BiCMOS | Bus interface ¹⁾ BTL, ETL | 50 | 80 | 95 | — |
| BiCMOS | Bus driver / receiver RS422, RS423, RS485 etc. | 8 | — | 55 | — |

Footnotes:
- Bare chips: multiply by up to 2.
- 1) Bus drivers and receivers with ≤ 10 inputs and outputs count as SSI/MSI; with > 10 they count as LSI. Above about 5 MHz switching, the junction temperature must include the dynamic, load-dependent dissipation as well as the static one.
- 2) Drift-sensitive circuits: apply π_D.
- 3) **U_ref = 5 V applies to CMOS B only**, and only CMOS B uses π_U (eq. 4.3).

### E.5 Table 4: Analog integrated circuits (transistor count)
The columns are **T1** ≤ 30 · **T2** > 30–300 · **T3** > 300–3k · **T4** > 3k.

| Type | Technology | T1 | T2 | T3 | T4 | θ_vj,1 | U_ref/U_max | Model |
|---|---|---|---|---|---|---|---|---|
| Operational amplifiers, comparators, voltage monitors | bipolar, BIFET | 3 | 6 | 12 | — | 55 | **0.7** | 4.1 |
| Operational amplifiers, comparators, voltage monitors | CMOS | 2 | 4 | 8 | — | 45 | **0.7** (merged) | 4.1 |
| Reference elements | all technologies | 3 | 6 | — | — | 45 | — | 4.2 |
| Switched regulators | all technologies | — | 10 | 20 | — | 55 | — | 4.2 |
| Power amplifiers and regulators ¹⁾, ≤ 1 W | all technologies | 10 | 20 | 40 | — | 70 | — | 4.2 |
| Power amplifiers and regulators ¹⁾, > 1 W | all technologies | 25 | 50 | 100 | — | 90 | — | 4.2 |
| HF ²⁾ modulator, demodulator, PLL, VCO | bipolar | — | (25) | — | — | 65 | — | 4.2 |
| HF ²⁾ modulator, demodulator, PLL, VCO | CMOS, BiCMOS | — | 15 | 20 | 25 | 45 | — | 4.2 |
| HF ²⁾ transmitter, receiver | bipolar | — | 20 | 25 | — | 70 | — | 4.2 |
| HF ²⁾ transmitter, receiver | CMOS, BiCMOS | — | — | — | 25 | 45 | — | 4.2 |
| HF ²⁾ power amplifier / receiver | GaAs | (100) | (110) | — | — | 80 | — | 4.2 |

Footnotes:
- Drift-sensitive circuits can have a failure rate several times the tabulated value, so apply π_D.
- 1) No thermal cycling. In intermittent operation a significant rise is to be expected, depending on the switching frequency and the resulting junction-temperature cycles.
- 2) High frequency means > 100 MHz.
- The model column follows §4: eq. 4.1 for analog ICs with an extended operating-voltage range (op-amps, comparators, voltage monitors), and eq. 4.2 for all other analog ICs with a fixed supply voltage. This row-to-model assignment is my reading, to be confirmed (Q23).

### E.6 Table 5: Application-specific ICs (ASICs; degree of integration)
The columns are the same gate / transistor ranges as Table 2 (G1 ≤ 1k / ≤ 5k … G6 10M–100M / > 50M–500M). G1 is labelled "10 – 1k gates / 50 – 5k transistors" (MSI/LSI), G2 VLSI, G3 ULSI and G4 SLSI.

| Group | Technology / type | G1 | G2 | G3 | G4 | G5 | G6 | θ_vj,1 |
|---|---|---|---|---|---|---|---|---|
| ASICs, full custom, gate arrays, telecom ICs, A/D converters ¹⁾ | Bipolar TTL | 20 | 30 | — | — | — | — | 55 |
| (same) | Bipolar ECL | 40 | 60 | — | — | — | — | 70 |
| (same) | Bipolar HV (> 50 V) ²⁾³⁾ | — | 40 | — | — | — | — | 80 |
| (same) | NMOS | 25 | 30 | — | — | — | — | 55 |
| (same) | CMOS / BiCMOS, digital, analog / mixed ³⁾ | 20 | 25 | 60 | 70 | 80 | 120 | **55 for G1–G2; 70 for G3–G5; 80 for G6** |
| (same) | CMOS / BiCMOS HV (> 50 V) ²⁾³⁾ | — | 30 | — | — | — | — | 75 |
| Programmable ASICs (PLD) ⁵⁾, non-erasable | Bipolar TTL | 50 | — | — | — | — | — | 80 |
| (same) | Bipolar ECL | 70 | — | — | — | — | — | 85 |
| (same) | CMOS (antifuses) | — | 80 | 90 | 120 | — | — | 80 |
| Programmable ASICs (PLD) ⁵⁾, erasable | MOS/CMOS, RAM basis | — | 60 | 80 | 100 | (150) | (200) | 80 |
| (same) | MOS/CMOS, EPROM basis ⁶⁾ | 40 | 50 | 80 | — | — | — | **70 for G1; 80 for G2–G3** |
| (same) | MOS/CMOS, EEPROM basis / FLASH-EPROM | 40 | 60 | 90 | 120 | (160) | — | **70 for G1; 80 for G2–G5** (see note) |

Footnotes:
- 1) Monolithic technology (no modules).
- 2) The rates apply to the typical application: full load for 10 % of the operating time.
- 3) Drift-sensitive: apply π_D.
- 4) Rate determined depending on complexity. This footnote is not referenced by any visible row.
- 5) For PLDs, only the gates of the logic function count.
- 6) Also valid for non-erasable versions in plastic packages.
- **Note on the last row:** the label cell lists "EEPROM basis" beside the G1 value and "FLASH-EPROM" beside the G2–G5 values. It is either one group spanning two rows, or two groups: EEPROM (G1 only) and FLASH (G2–G5 only). The numbers are identical either way; only which sizes are selectable for each label differs (Q24).

### E.7 Models (§4)
| Eq | Applies to | Model |
|---|---|---|
| 4.1 | analog ICs with an extended operating-voltage range (op-amps, comparators, voltage monitors) | λ = λ_ref · π_U · π_T · π_D |
| 4.2 | all other analog ICs (fixed supply voltage) | λ = λ_ref · π_T · π_D |
| 4.3 | digital CMOS B families | λ = λ_ref · π_U · π_T |
| 4.4 | all other ICs | λ = λ_ref · π_T |
| 4.5 | π_U, CMOS B | π_U = exp{C₁ · (U^C₂ − U_ref^C₂)}, C₁ = 0.1 /V, C₂ = 1, U_ref = 5 V, i.e. π_U = exp(0.1 · (U − 5)) |
| 4.6 | π_U, analog | π_U = exp{C₃ · ((U/U_max)^C₂ − (U_ref/U_max)^C₂)}, U_ref/U_max = 0.7, C₂ = 4.4, C₃ = 1.4 |
| 4.7 | π_T | the same Arrhenius form as D.5 (11605, T_U,ref = 313 K), with θ_vj |
| — | junction temperature | θ_vj,2 = θ_U + P · R_th (junction–environment); CMOS self-heating is also frequency-dependent |
| 4.8 | intermittent operation | π_W = W + R · (λ₀/λ) · (1 − W), **R = 0.08**, λ₀ = λ_ref · π_T(θ₀) |

- **Table 6, π_U constants** (as above). Both forms equal the existing IEC 61709 `pi_u_cmos` and `pi_u_analog`.
- **Table 9, π_T constants:**

| Group | Applies to | A | Ea₁ | Ea₂ | θ_U,ref |
|---|---|---|---|---|---|
| `ic_general` | all ICs except EPROM, FLASH-EPROM, OTPROM, EEPROM, EAROM | 0.9 | 0.3 | 0.7 | 40 |
| `ic_special` | EPROM, FLASH-EPROM, OTPROM, EEPROM, EAROM | 0.3 | 0.3 | 0.6 | 40 |

These equal the existing IEC 61709 `ic.IC_CONSTANTS` (`general`, `special`). Whether the *PLD* rows with an EPROM / EEPROM / FLASH basis take `ic_special` is not stated. Our IEC 61709 code applies `special` to them (Q25).

- **π_D (§4.3):** 1 for circuits that are not drift-sensitive, **2** for drift-sensitive circuits. It applies to analog circuits and circuits with analog parts.
- **Early failures (§5, Table 12), π_F** (for ICs conforming to SN 72500):

| Operating time | π_F | π_F,max |
|---|---|---|
| up to 100 h | 2.9 | 3 |
| 100 – 1 000 h | 2.2 | 3 |
| 1 000 – 3 000 h | 1.3 | 3 |
| above 3 000 h | 1 | 1 |

### E.8 Golden fixtures (recomputed from eqs. 4.5–4.7: 329 cells, all within 6 % except Q20b)
**Table 7, π_U for CMOS B vs U (V):** ≤3: 0.8 · 4: 0.9 · 5: 1 · 6: 1.1 · 7: 1.2 · 8: 1.3 · 9: 1.5 · 10: 1.6 · **11: 1.7 (formula 1.82, Q20b)** · 12: 2 · 13: 2.2 · 14: 2.5 · 15: 2.7

**Table 8, π_U for analog ICs vs U/U_max:** ≤0.3: 0.75 · 0.4: 0.77 · 0.5: 0.8 · 0.6: 0.87 · 0.7: 1 · 0.8: 1.3 · 0.9: 1.8 · 1.0: 3

**Tables 10 and 11, π_T.** Table 10 (general constants) has rows θ_vj,1 = 40, 45, 50, …, 100 in steps of 5. Table 11 (special constants) has a single row at θ_vj,1 = 55. Both have columns θ_vj,2 = ≤25, 30, 35, …, 100, 110, 120, 130, 140, 150, 175. All 308 cells reproduce within 4.4 %. The cell values are kept in the extraction output, and the golden test regenerates and asserts them. Printing 308 numbers here would add review burden without adding information, because they are fully determined by the Table 9 constants, which *are* printed above.

**Floors:** "≤ 3 V" (Table 7), "≤ 0.3" (Table 8) and "≤ 25 °C" (Tables 10 and 11): hold and flag per D16.
