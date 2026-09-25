# Acceleration Factors Step Redesign Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the two acceleration-factor steps with one step that shows an accordion per factor, with Edit and Table (all) views. It is fed by a new read-only factor-model endpoint and by live server previews.

**Architecture:**
- **Backend:** adds a `bom_description` draft-request hint, and `POST /failure-rate/factor-models`. That endpoint returns descriptions of each part type's model, built from the engine's **own** constant tables.
- **Frontend:** moves all per-standard logic into pure, unit-tested adapters in `lib/acceleration/`, and renders one `AccelerationStep` for every operating-input kind.
- **Live values:** come from the existing stateless `POST /failure-rate`. Only Compute & save persists anything.

**Tech Stack:**
- Backend: FastAPI, Pydantic v2, pytest.
- Frontend: Next.js 16, React, Mantine v8, TypeScript; unit tests use `node:test` via `tsx` (already a devDependency).

**Spec:** `backend-reliability-standards/docs/planning/feature-07-acceleration-factors-redesign.md`, which is binding (D1–D14). The locked mockup is `SLIKWORKS/_mockups/sbfmeda_acceleration_factors.html`.

## Global Constraints
- **Repos and branches.** There are two repos, and every task names the one it works in:
  - Backend: `backend-reliability-standards`, branch `feature/acceleration-redesign` off `origin/feature/collaboration`, worktree `SLIKWORKS/_wt-accel-backend`.
  - Frontend: `slikworks-frontend`, branch `feature/acceleration-redesign` off `origin/develop`, worktree `SLIKWORKS/_wt-accel-frontend`.
  - The main checkouts hold the user's uncommitted edits. **Never** switch branches, stash or commit in them.
- **Commits.** The author email is `koushik@safelinkinnovations.com`. Never pass `--no-verify`. Never add `fcu.gbr` or `live_fmeda_result.json`. Never push or merge without the user's consent.
  - Every commit message ends with a blank line, then `Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>`.
- **Backend tests.** Run them from the worktree with the main checkout's venv: `PYTHONUTF8=1 ../backend-reliability-standards/venv/Scripts/python -m pytest -q -p no:cacheprovider -p no:warnings`.
  - Baseline: 14 failed / 3846 passed / 41 skipped. The 14 are pre-existing taxonomy tests (`test_taxonomy.py`, `test_taxonomy_endpoint.py`, `test_discrete_semi.py::test_known_families_are_exactly_ic_and_discrete`, `test_other_passive.py::test_there_are_eleven_other_passive_leaves`).
  - **The failure count must stay 14.**
- **React lint rules.** Frontend lint runs `eslint-plugin-react-hooks` 7, which includes the React Compiler rules:
  - never read or write a ref during render (`react-hooks/refs`);
  - never call `setState` synchronously in an effect body (`react-hooks/set-state-in-effect`). Set state from async callbacks and event handlers only.
- **Frontend gates.** `npx tsc --noEmit` exits 0. `npx eslint <touched files>` has no errors in new files, and no more errors in modified files than at the base. `npm run test:unit` is green from Task 5 on.
- **A blank form value means "not supplied", never 0.** Parse every value with `numOrNull` (`lib/acceleration/num.ts`), and never call `Number()` on a form value directly.
- **Quality grade and drift sensitivity are never defaulted.** A BOM "long life" hint is only a one-click suggestion (D10).
- **The server's result is the one stored.** Previews use `reliabilityStandardsApi.calculateFailureRate`, which is stateless and never writes.
- **Look (D8).** Use Mantine defaults. Colour appears only for status: green = computed, orange = missing input, yellow = warning, gray = ready or unsaved. Primary buttons use the theme's primary colour.
- **Canonical section order:** `k, lambda_op, pi_T, pi_U, pi_I, pi_Q, pi_D, pi_ES, pi_S, pi_W, modes`.
- **`factor_models.py` imports model numbers from the engine's constant tables. It never re-types a table constant.**

## Review Focus
1. **U_max of 0 or blank in split voltage mode.** It must be a gap labelled `U_max (V) > 0` (IEC: `U_rat (V) > 0`), never a division. Pinned in the Task 6 and Task 7 tests.
2. **W typed outside [0, 1]**, for example `25` meaning 25 %. It must be a gap, not a request the backend rejects with a 422. Pinned in the Task 6 test.
3. **A slow preview for old inputs arriving after a newer one.** It must be ignored. Pinned by the Task 8 `latest.test.ts`.
4. **Edits surviving a switch and a refresh.** The user edits component A, switches to B, and B is saved, which refreshes the list. A's edits and its unsaved flag must survive. Pinned by the Task 8 `rowState` test plus the Task 11 manual check.
5. **Full-replace carry-forward.** When a computed IEC row with a stored `quality_grade`, `drift_sensitive` or `element_count` is recomputed from this step, those fields must be carried forward. Pinned in the Task 7 test.

## File Structure
**Backend (`_wt-accel-backend`)**
- Modify `app/services/bom_parser.py`, where `BomComponent.to_draft_payload` adds `request["bom_description"]`.
- Create `app/models/factor_model.py`, with the Pydantic output models.
- Create `app/standards/factor_models.py`, with `describe(operating_norm, triple)` and the SN and IEC 61709 builders.
- Modify `app/api/v1/failure_rate.py`, adding the `POST /failure-rate/factor-models` route.
- Tests:
  - `tests/test_bom_parser.py` (extend);
  - `tests/test_factor_models.py`;
  - `tests/test_factor_models_endpoint.py`.
- Docs:
  - `docs/planning/feature-07-acceleration-factors-redesign.md` (spec);
  - `docs/planning/README.md` (row and notes).

**Frontend (`_wt-accel-frontend`)**
- `package.json`: add the `test:unit` script.
- `types/reliabilityStandards.ts`: add the `FactorModel` types.
- `lib/api/reliabilityStandards.ts`: add `getFactorModels`.
- `lib/acceleration/`:
  - `num.ts`, `types.ts`, `suggestions.ts`, `fixtures.ts` (test fixtures only);
  - `specAdapter.ts`, `iecAdapter.ts`, `sections.ts`, `bulk.ts`, `latest.ts`;
  - a `*.test.ts` for each logic module.
- `components/reliability-standards/acceleration/`:
  - `usePreviewMap.ts`, `FactorAccordion.tsx`, `EquationStrip.tsx`, `ComponentList.tsx`, `ModeInputField.tsx`;
  - `SpecSectionInputs.tsx`, `IecSectionInputs.tsx`;
  - `EditPanel.tsx`, `AccelerationTable.tsx`, `AccelerationStep.tsx`.
- `components/reliability-standards/BreakdownDetails.tsx`: export `prettyMessage`.
- `app/(main)/projects/[projectId]/reliability-standards/[documentId]/page.tsx`: render `AccelerationStep`.
- Delete `components/reliability-standards/Phase2Operating.tsx` and `Phase2SpecOperating.tsx`.

---

## PART A — Backend (`backend-reliability-standards`)

### Task 0: Worktrees, docs and baseline

**Files:** none (git setup); moves the spec and this plan into the new branch.

- [ ] **Step 1: Create the backend worktree and commit the docs**

```bash
cd /c/Users/SundaraSasiKoushikDi/Internship_Projects/SLIKWORKS/backend-reliability-standards
git fetch origin
git worktree add -b feature/acceleration-redesign ../_wt-accel-backend origin/feature/collaboration
mkdir -p ../_wt-accel-backend/docs/superpowers/plans
mv docs/planning/feature-07-acceleration-factors-redesign.md ../_wt-accel-backend/docs/planning/
mv docs/superpowers/plans/2026-09-25-acceleration-factors-redesign.md ../_wt-accel-backend/docs/superpowers/plans/
cd ../_wt-accel-backend
git add docs/planning/feature-07-acceleration-factors-redesign.md docs/superpowers/plans/2026-09-25-acceleration-factors-redesign.md
git commit -q -F - <<'EOF'
Plan the acceleration-factors redesign (feature 7)

Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>
EOF
git log --oneline -1
```
Expected: the worktree is created, and one commit sits on `feature/acceleration-redesign`.

- [ ] **Step 2: Record the backend baseline**

Run: `cd ../_wt-accel-backend && PYTHONUTF8=1 ../backend-reliability-standards/venv/Scripts/python -m pytest -q -p no:cacheprovider -p no:warnings 2>&1 | tail -1`
Expected: `14 failed, 3846 passed, 41 skipped`.

- [ ] **Step 3: Create the frontend worktree, link node_modules, record the baseline**

```bash
cd /c/Users/SundaraSasiKoushikDi/Internship_Projects/SLIKWORKS/slikworks-frontend
git fetch origin
git worktree add -b feature/acceleration-redesign ../_wt-accel-frontend origin/develop
cmd //c "mklink /J C:\\Users\\SundaraSasiKoushikDi\\Internship_Projects\\SLIKWORKS\\_wt-accel-frontend\\node_modules C:\\Users\\SundaraSasiKoushikDi\\Internship_Projects\\SLIKWORKS\\slikworks-frontend\\node_modules"
cd ../_wt-accel-frontend && npx tsc --noEmit; echo "tsc exit $?"
```
Expected: `tsc exit 0`. **Cleanup rule for the end of the feature:** remove the junction with `cmd //c "rmdir <worktree>\\node_modules"` *before* any `git worktree remove`. That leaves the real `node_modules` untouched.

---

### Task 1: BOM description travels as a draft-request hint (D10)

**Files:**
- Modify: `app/services/bom_parser.py` (`BomComponent.to_draft_payload`, around L420–L445)
- Test: `tests/test_bom_parser.py`

**Interfaces:**
- Produces: a draft component's `request["bom_description"]` (a string), present only when the BOM row has a non-blank Description. The frontend's `bomDescription()` (Task 5) reads it.

- [ ] **Step 1: Write the failing tests** (append to `tests/test_bom_parser.py`)

```python
# --- description hint (feature 7, D10) -----------------------------------------

def test_description_travels_as_a_draft_request_hint():
    content = _csv_bytes([_row(name="C1", value="100nF", part_type="Capacitor",
                               desc="Film capacitor MKT 63V")])
    payload = _parse(content, "bom.csv").components[0].to_draft_payload()
    assert payload["request"]["bom_description"] == "Film capacitor MKT 63V"


def test_blank_description_adds_no_hint():
    content = _csv_bytes([_row(name="R1")])
    payload = _parse(content, "bom.csv").components[0].to_draft_payload()
    assert "bom_description" not in payload["request"]
```

- [ ] **Step 2: Run them to verify they fail**

Run: `PYTHONUTF8=1 ../backend-reliability-standards/venv/Scripts/python -m pytest tests/test_bom_parser.py -q -p no:cacheprovider -k description`
Expected: `test_description_travels_as_a_draft_request_hint` FAILS with `KeyError: 'bom_description'`.

- [ ] **Step 3: Implement.** In `to_draft_payload`, directly after `request["needs_review"] = self.needs_review`, add:

```python
        # The row's free-text Description, kept as a HINT beside the two above.
        # The acceleration step reads a rated voltage ("63V") and "long life"
        # from it (feature 7, D10). Not an engine input: FailureRateRequest
        # ignores it, so it is dropped the first time the row is computed --
        # by which time any voltage taken from it is in the stored request.
        if self.description:
            request["bom_description"] = self.description
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `PYTHONUTF8=1 ../backend-reliability-standards/venv/Scripts/python -m pytest tests/test_bom_parser.py -q -p no:cacheprovider`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add app/services/bom_parser.py tests/test_bom_parser.py
git commit -q -F - <<'EOF'
Keep each BOM row's description as a draft-request hint

The acceleration step reads a rated voltage and "long life" from it.

Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>
EOF
```

---

### Task 2: Factor-model output models and the SN 29500 builder (D2)

**Files:**
- Create: `app/models/factor_model.py`
- Create: `app/standards/factor_models.py`
- Test: `tests/test_factor_models.py`

**Interfaces:**
- Consumes:
  - `sn.base_row(key)`, `sn.type_model(key)` and `sn.STRESS`, from `app.engine.data.sn29500`. `STRESS` provides `pi_T[g]` (`.A .ea1 .ea2 .min_tabulated_theta .max_tabulated_theta .hold_below`), `pi_U[g]` (`VoltageAbsoluteGroup`: `.c1 .c2 .u_ref .hold_below`, or ratio: `.c2 .c3 .u_ref_over_u_max .hold_below`), `pi_Q[g].values`, `pi_D[g].values`, `.theta_u_ref .kelvin_offset .inv_k`.
  - `_BASIS_LABEL`, from `app.standards.sn29500_taxonomy`.
- Produces:
  - `describe(operating_norm: str, triple: tuple[str, str, str]) -> dict | None`. The dict has keys `component_class technology subtype found equation note factors`.
  - Each factor is a dict with keys `key symbol title subtitle reference formula auto optional`, where `reference` is a list of `{label, value}`.
  - Pydantic models `FactorReferenceOut`, `FactorDescriptionOut`, `FactorModelOut`, `FactorModelsRequest`, `FactorModelsResponse`.

- [ ] **Step 1: Write the failing tests** — `tests/test_factor_models.py`

```python
"""Feature 7 (D2): read-only factor-model descriptions, built from the engine's
own constant tables. Expected strings are the tables' values as _fmt renders
them (f"{v:g}")."""

from app.standards.factor_models import describe


def _keys(m):
    return [f["key"] for f in m["factors"]]


def _ref(factor, label):
    return next(r["value"] for r in factor["reference"] if r["label"] == label)


# --- SN 29500 ----------------------------------------------------------------

def test_sn_film_capacitor_model():
    m = describe("SN29500", ("capacitor", "metallized_film", "pet"))
    assert m["found"] is True
    assert _keys(m) == ["pi_T", "pi_U", "pi_Q", "pi_W"]
    assert m["equation"] == "λ_op = λ_ref · π_T · π_U · π_Q"
    t, u, q, w = m["factors"]
    assert t["title"] == "Temperature"
    assert t["subtitle"] == "Capacitor temperature against the reference θ₁ = 40 °C"
    assert _ref(t, "Reference θ₁") == "40 °C"
    assert _ref(t, "A · Ea₁ · Ea₂") == "0.999 · 0.5 eV · 1.59 eV"
    assert _ref(t, "Tabulated range") == "20 – 125 °C"
    assert _ref(t, "T_U,ref · 1/k") == "313 K · 11605 1/eV"
    assert _ref(u, "Reference U_ref / U_max") == "0.5"
    assert _ref(u, "C₂ · C₃") == "1.07 · 3.45"
    assert _ref(u, "Below 0.1") == "held at 0.1"
    assert _ref(q, "LL") == "π_Q = 1" and _ref(q, "GP") == "π_Q = 2"
    assert w["optional"] is True and _ref(w, "R (this type)") == "0.1"


def test_sn_resistor_holds_below_25():
    m = describe("SN29500", ("resistor", "metal_film", "standard"))
    t = m["factors"][0]
    assert t["subtitle"] == "Resistor element temperature against the reference θ₁ = 55 °C"
    assert _ref(t, "Below 25 °C") == "held at 25 °C"


def test_sn_cmos_b_absolute_voltage():
    m = describe("SN29500", ("logic", "cmos_b_logic", "ssi_msi"))
    t = m["factors"][0]
    assert _ref(t, "Reference θ_vj,1") == "45 °C"
    u = next(f for f in m["factors"] if f["key"] == "pi_U")
    assert u["title"] == "Supply voltage"
    assert _ref(u, "U_ref") == "5 V"
    assert _ref(u, "C₁ · C₂") == "0.1 · 1"
    assert _ref(u, "Below 3 V") == "held at 3 V"


def test_sn_diode_single_activation_energy_and_drift():
    m = describe("SN29500", ("diode", "universal", "standard"))
    assert _keys(m) == ["pi_T", "pi_D", "pi_W"]
    t, d, _w = m["factors"]
    assert _ref(t, "Model") == "one activation energy"
    assert _ref(t, "Ea") == "0.4 eV"
    assert t["formula"].startswith("π_T = e^(Ea·(z − z_ref))")
    assert _ref(d, "Drift-sensitive") == "π_D = 2"


def test_sn_fuse_has_no_stress_factors():
    m = describe("SN29500", ("other_passive", "fuse", "standard"))
    assert _keys(m) == ["pi_W"]
    assert m["equation"] == "λ_op = λ_ref"
    assert m["note"] == "SN 29500 gives this type no stress factors: λ_op = λ_ref."


def test_every_sn_leaf_is_described():
    from app.engine.data import sn29500 as sn
    for key in sn.all_keys():
        m = describe("SN29500", key)
        assert m is not None and m["found"], key


def test_unknown_sn_type_is_none():
    assert describe("SN29500", ("capacitor", "nope", "nope")) is None


def test_norm_without_a_factor_model_is_none():
    assert describe("Custom", ("capacitor", "film", "paper_metallized")) is None
```

- [ ] **Step 2: Run them to verify they fail**

Run: `PYTHONUTF8=1 ../backend-reliability-standards/venv/Scripts/python -m pytest tests/test_factor_models.py -q -p no:cacheprovider`
Expected: collection error, `ModuleNotFoundError: No module named 'app.standards.factor_models'`.

- [ ] **Step 3: Create `app/models/factor_model.py`**

```python
# app/models/factor_model.py
"""Read-only factor-model descriptions for the acceleration step (feature 7, D2).
Static reference data: what each part type's acceleration-factor model is made
of. Nothing here is computed."""

from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field

from app.models.failure_rate import ComponentType


class FactorReferenceOut(BaseModel):
    label: str
    value: str


class FactorDescriptionOut(BaseModel):
    key: str = Field(..., description="factor key as in breakdown.factors, e.g. 'pi_T'")
    symbol: str
    title: str
    subtitle: str
    reference: list[FactorReferenceOut] = Field(default_factory=list)
    formula: str
    auto: bool = Field(False, description="nothing for the user to enter")
    optional: bool = Field(False, description="applies only when the user opts in (pi_W)")


class FactorModelOut(BaseModel):
    component_class: str
    technology: str
    subtype: str
    found: bool
    equation: str
    note: Optional[str] = None
    factors: list[FactorDescriptionOut] = Field(default_factory=list)


class FactorModelsRequest(BaseModel):
    operating_norm: str
    components: list[ComponentType] = Field(..., max_length=1000)


class FactorModelsResponse(BaseModel):
    operating_norm: str
    models: list[FactorModelOut]
```

- [ ] **Step 4: Create `app/standards/factor_models.py`** (SN part; Task 3 adds IEC 61709)

```python
# app/standards/factor_models.py
"""
Read-only descriptions of each part type's acceleration-factor model, for the
acceleration step's "From the standard" column (feature 7, D2).

Every number is read from the SAME tables the engine computes with -- SN 29500's
stress_models.yaml (via `sn.STRESS`) and the IEC 61709 family constant tables --
so a description can never disagree with a result, and no constant is typed
twice. Nothing here evaluates a factor: a description says what a type's model
is made of (reference conditions, constants, floors, the symbolic formula).

`describe(operating_norm, triple)` returns a dict shaped like
app.models.factor_model.FactorModelOut, or None when the norm has no factor
model (Custom) or the triple is unknown to it.
"""

from __future__ import annotations

from typing import Optional

from app.engine.data import sn29500 as sn
from app.engine.standard_data import VoltageAbsoluteGroup
from app.standards.sn29500_taxonomy import _BASIS_LABEL

Triple = tuple[str, str, str]

#: Operating norms that have a factor model to describe.
SUPPORTED = ("SN29500", "IEC61709")

SYMBOL = {
    "pi_T": "π_T", "pi_U": "π_U", "pi_I": "π_I", "pi_Q": "π_Q", "pi_D": "π_D",
    "pi_ES": "π_ES", "pi_S": "π_S", "pi_W": "π_W",
}

# SN's reference-temperature symbol per basis (the theta_2 symbols live in
# sn29500_taxonomy._THETA2_SYMBOL).
_THETA1_SYMBOL = {
    "capacitor_temperature": "θ₁",
    "resistor_element_temperature": "θ₁",
    "winding_temperature": "θ₁",
    "junction_temperature": "θ_j,1",
    "virtual_junction_temperature": "θ_vj,1",
}

_TWO_EA = ("π_T = [A·e^(Ea₁·z) + (1−A)·e^(Ea₂·z)] / "
           "[A·e^(Ea₁·z_ref) + (1−A)·e^(Ea₂·z_ref)]")
_ONE_EA = "π_T = e^(Ea·(z − z_ref))"


def _fmt(v: float) -> str:
    """Shortest faithful text for a table constant: 0.999, 1.59, 313, 11605."""
    return f"{v:g}"


def _ref(label: str, value: str) -> dict:
    return {"label": label, "value": value}


def _factor(key: str, title: str, subtitle: str, reference: list[dict], formula: str,
            *, auto: bool = False, optional: bool = False) -> dict:
    return {"key": key, "symbol": SYMBOL[key], "title": title, "subtitle": subtitle,
            "reference": reference, "formula": formula, "auto": auto, "optional": optional}


def _model(triple: Triple, factors: list[dict], note: Optional[str] = None) -> dict:
    symbols = [SYMBOL[f["key"]] for f in factors if not f["optional"]]
    cc, tech, st = triple
    return {
        "component_class": cc, "technology": tech, "subtype": st, "found": True,
        "equation": "λ_op = λ_ref" + "".join(f" · {s}" for s in symbols),
        "note": note, "factors": factors,
    }


def _arrhenius_refs(a: float, ea1: float, ea2: Optional[float]) -> list[dict]:
    if ea2 is None:
        return [_ref("Model", "one activation energy"), _ref("Ea", f"{_fmt(ea1)} eV")]
    return [_ref("Model", "two activation energies"),
            _ref("A · Ea₁ · Ea₂", f"{_fmt(a)} · {_fmt(ea1)} eV · {_fmt(ea2)} eV")]


# --- SN 29500 ------------------------------------------------------------------

def _sn_model(key: Triple) -> Optional[dict]:
    row, model = sn.base_row(key), sn.type_model(key)
    if row is None or model is None:
        return None
    s = sn.STRESS
    factors: list[dict] = []

    if model.pi_T:
        g = s.pi_T[model.pi_T]
        basis = _BASIS_LABEL.get(row.theta_basis, "Component temperature")
        sym = _THETA1_SYMBOL.get(row.theta_basis, "θ₁")
        t_ref = s.theta_u_ref + s.kelvin_offset
        refs = [_ref(f"Reference {sym}", f"{_fmt(row.theta_1)} °C"),
                *_arrhenius_refs(g.A, g.ea1, g.ea2),
                _ref("Tabulated range",
                     f"{_fmt(g.min_tabulated_theta)} – {_fmt(g.max_tabulated_theta)} °C")]
        if g.hold_below is not None:
            refs.append(_ref(f"Below {_fmt(g.hold_below)} °C", f"held at {_fmt(g.hold_below)} °C"))
        refs.append(_ref("T_U,ref · 1/k", f"{_fmt(t_ref)} K · {_fmt(s.inv_k)} 1/eV"))
        formula = ((_ONE_EA if g.ea2 is None else _TWO_EA)
                   + f", z = {_fmt(s.inv_k)}·(1/{_fmt(t_ref)} − 1/T)")
        factors.append(_factor(
            "pi_T", "Temperature",
            f"{basis} against the reference {sym} = {_fmt(row.theta_1)} °C", refs, formula))

    if model.pi_U:
        g = s.pi_U[model.pi_U]
        if isinstance(g, VoltageAbsoluteGroup):
            refs = [_ref("U_ref", f"{_fmt(g.u_ref)} V"),
                    _ref("C₁ · C₂", f"{_fmt(g.c1)} · {_fmt(g.c2)}")]
            if g.hold_below is not None:
                refs.append(_ref(f"Below {_fmt(g.hold_below)} V", f"held at {_fmt(g.hold_below)} V"))
            factors.append(_factor(
                "pi_U", "Supply voltage",
                f"absolute supply voltage against U_ref = {_fmt(g.u_ref)} V",
                refs, "π_U = exp[C₁·(U^C₂ − U_ref^C₂)]"))
        else:
            refs = [_ref("Reference U_ref / U_max", _fmt(g.u_ref_over_u_max)),
                    _ref("C₂ · C₃", f"{_fmt(g.c2)} · {_fmt(g.c3)}")]
            if g.hold_below is not None:
                refs.append(_ref(f"Below {_fmt(g.hold_below)}", f"held at {_fmt(g.hold_below)}"))
            factors.append(_factor(
                "pi_U", "Voltage",
                f"operating voltage against U_ref / U_max = {_fmt(g.u_ref_over_u_max)}",
                refs, "π_U = exp[C₃·((U/U_max)^C₂ − (U_ref/U_max)^C₂)]"))

    if model.pi_Q:
        values = s.pi_Q[model.pi_Q].values
        refs = [_ref(grade, f"π_Q = {_fmt(v)}") for grade, v in values.items()]
        refs.append(_ref("Source", "SN 29500-4 Table 9"))
        factors.append(_factor(
            "pi_Q", "Quality grade", "long life / encapsulated (LL) or general purpose (GP)",
            refs, "π_Q = table value for the grade"))

    if model.pi_D:
        values = s.pi_D[model.pi_D].values
        factors.append(_factor(
            "pi_D", "Drift sensitivity", "is the circuit sensitive to this part's parameter drift?",
            [_ref("Not drift-sensitive", f"π_D = {_fmt(values['no'])}"),
             _ref("Drift-sensitive", f"π_D = {_fmt(values['yes'])}")],
            "π_D = table value for the choice"))

    note = None if factors else "SN 29500 gives this type no stress factors: λ_op = λ_ref."
    # pi_W (eq. 4.6) is optional for every SN type: it applies only when the
    # user says the part is switched off part of the time.
    factors.append(_factor(
        "pi_W", "Intermittent operation", "optional · continuous operation unless set",
        [_ref("R (this type)", _fmt(model.r))], "π_W = W + R·(λ₀/λ)·(1 − W)", optional=True))
    return _model(key, factors, note)


def describe(operating_norm: str, triple) -> Optional[dict]:
    """The factor model of one part type under an operating norm, or None."""
    key = tuple(triple)
    if operating_norm == "SN29500":
        return _sn_model(key)
    return None
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `PYTHONUTF8=1 ../backend-reliability-standards/venv/Scripts/python -m pytest tests/test_factor_models.py -q -p no:cacheprovider`
Expected: 8 passed.

- [ ] **Step 6: Commit**

```bash
git add app/models/factor_model.py app/standards/factor_models.py tests/test_factor_models.py
git commit -q -F - <<'EOF'
Describe each SN 29500 type's acceleration-factor model

Read-only reference data for the acceleration step's "From the standard"
column, built from the same stress-model tables the engine computes with.

Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>
EOF
```

---

### Task 3: The IEC 61709 factor-model builder (D2)

**Files:**
- Modify: `app/standards/factor_models.py` (the imports, a new `_iec_model`, and `describe`)
- Test: `tests/test_factor_models.py` (append)

**Interfaces:**
- Consumes the engine tables. `app.engine.taxonomy.lookup(cc, tech, st)` returns a row dict with `family`, `constant_set`, `theta_ref`, `voltage_spec.kind`, `current_spec.kind`, `relay_class`, `switch_category` and `lamp_type`. The constants come from:
  - `ic.IC_CONSTANTS`, `ic._CMOS_U_OP_FLOOR`, `ic._ANALOG_RATIO_FLOOR`;
  - `discrete_semi.DISCRETE_CONSTANTS`, `discrete_semi._TRANSISTOR_RATIO_FLOOR`;
  - `capacitor.CAP_PI_T`, `capacitor.CAP_PI_U`, `capacitor._PI_U_FLOOR`;
  - `resistor._RESISTOR_A/_EA1/_EA2`, `inductor._INDUCTOR_A/_EA1/_EA2`;
  - `optoelectronic.OPTO_EA1`, `optoelectronic._RATIO_FLOOR`;
  - `relay.RELAY_PI_T`, `lamp._LAMP_PI_U`, `lamp._LAMP_FLOOR`;
  - `stress_factors._CMOS_*`, `_ANALOG_*`, `_TRANSISTOR_*`, `_LED_*`;
  - `constants.BOLTZMANN_EV`, `constants.T0_KELVIN`.
- Produces: `describe("IEC61709", triple)`. Every IEC 61709 leaf is described. Families with no stress model return `factors == []` and a `note`.

- [ ] **Step 1: Write the failing tests** (append to `tests/test_factor_models.py`)

```python
# --- IEC 61709 -----------------------------------------------------------------

def test_iec_resistor_model():
    m = describe("IEC61709", ("resistor", "metal_oxide", "standard"))
    assert _keys(m) == ["pi_T"]
    assert m["equation"] == "λ_op = λ_ref · π_T"
    t = m["factors"][0]
    assert t["subtitle"] == "θ_op against θ_ref = 85 °C"
    assert _ref(t, "θ_ref (table)") == "85 °C"
    assert _ref(t, "A · Ea₁ · Ea₂") == "0.873 · 0.16 eV · 0.44 eV"
    assert _ref(t, "T₀ · k₀") == "313 K · 8.616e-05 eV/K"


def test_iec_cmos_logic_absolute_voltage():
    m = describe("IEC61709", ("logic", "cmos", "logic_analog_switch_bus"))
    u = next(f for f in m["factors"] if f["key"] == "pi_U")
    assert u["title"] == "Supply voltage"
    assert _ref(u, "U_ref") == "5 V"
    assert _ref(u, "Below 3 V") == "computed, with a warning"


def test_iec_capacitor_uses_its_constant_set():
    m = describe("IEC61709", ("capacitor", "film", "paper_metallized"))
    t, u = m["factors"]
    assert _ref(t, "A · Ea₁ · Ea₂") == "0.999 · 0.5 eV · 1.59 eV"
    assert _ref(u, "U_ref / U_rat") == "0.5"
    assert _ref(u, "C₂ · C₃") == "1.07 · 3.45"


def test_iec_led_has_a_current_factor():
    m = describe("IEC61709", ("opto_emitter", "led", "standard"))
    assert _keys(m) == ["pi_T", "pi_I"]
    assert _ref(m["factors"][1], "I_ref / I_rat") == "0.5"


def test_iec_relay_has_three_factors():
    m = describe("IEC61709", ("relay", "general_purpose", "standard"))
    assert _keys(m) == ["pi_T", "pi_ES", "pi_S"]
    assert m["equation"] == "λ_op = λ_ref · π_T · π_ES · π_S"
    t, es, _s = m["factors"]
    assert _ref(t, "Plastic construction") == "A 1 · Ea 0.175 eV"
    assert _ref(es, "Lookup") == "Table 53"


def test_iec_dip_fix_switch_is_automatic():
    m = describe("IEC61709", ("switch", "dip_fix_coding_foil", "standard"))
    (es,) = m["factors"]
    assert es["key"] == "pi_ES" and es["auto"] is True


def test_iec_lamp_lists_table_61_points():
    m = describe("IEC61709", ("lamp", "halogen", "standard"))
    (u,) = m["factors"]
    assert _ref(u, "Table 61") == "0.95→0.6 · 1→1 · 1.05→1.7 · 1.1→3"


def test_iec_family_without_a_stress_model_explains_itself():
    m = describe("IEC61709", ("other_passive", "varistor", "standard"))
    assert m["factors"] == []
    assert m["equation"] == "λ_op = λ_ref"
    assert m["note"].startswith("IEC 61709 §13.2")


def test_iec_passive_optical_component_has_no_factors():
    m = describe("IEC61709", ("opto_emitter", "display_lcd_vfd", "standard"))
    assert m["factors"] == [] and "Eq (20)" in m["note"]


def test_every_iec_leaf_is_described():
    from app.engine.taxonomy import all_keys
    for key in all_keys():
        m = describe("IEC61709", key)
        assert m is not None and m["found"], key
```

- [ ] **Step 2: Run them to verify they fail**

Run: `PYTHONUTF8=1 ../backend-reliability-standards/venv/Scripts/python -m pytest tests/test_factor_models.py -q -p no:cacheprovider -k iec`
Expected: all 10 FAIL (`TypeError: 'NoneType' object is not subscriptable`).

- [ ] **Step 3: Implement.** Replace the imports block at the top of `app/standards/factor_models.py` with:

```python
from app.engine import stress_factors as sf
from app.engine.constants import BOLTZMANN_EV, T0_KELVIN
from app.engine.data import sn29500 as sn
from app.engine.families import (
    capacitor, discrete_semi, ic, inductor, lamp, optoelectronic, relay, resistor,
)
from app.engine.standard_data import VoltageAbsoluteGroup
from app.engine.taxonomy import lookup as iec_lookup
from app.standards.sn29500_taxonomy import _BASIS_LABEL
```

Replace `describe` with the IEC section below plus a new `describe`:

```python
# --- IEC 61709 -------------------------------------------------------------------

_NO_MODEL_NOTE = {
    "microwave": "IEC 61709 §12.2 gives this type no stress model: λ_op = λ_ref.",
    "other_passive": "IEC 61709 §13.2 gives this type no stress model: λ_op = λ_ref.",
    "electrical_connection": "IEC 61709 §14.2 gives this type no stress model: λ_op = λ_ref.",
    "connector": "IEC 61709 §15.2 gives this type no stress model: λ_op = λ_ref.",
    "energy_device": ("IEC 61709 has no stress model for this part: λ_op = λ_ref "
                      "(the base rate is carried through unchanged)."),
}
_WARNED = "computed, with a warning"
_RELAY_TABLE = {"low_current": "Table 52", "general_purpose": "Table 53", "automotive": "Table 54"}
_SWITCH_TABLE = {"light_current": "Table 58", "higher_load": "Table 59"}


def _label(key: str) -> str:
    return key.replace("_", " ")


def _theta_ref_text(theta_ref: Optional[float]) -> str:
    return (f"{_fmt(theta_ref)} °C" if theta_ref is not None
            else "none — consult the manufacturer, or use Custom")


def _k0_ref() -> dict:
    return _ref("T₀ · k₀", f"{_fmt(T0_KELVIN)} K · {_fmt(BOLTZMANN_EV)} eV/K")


def _iec_formula(ea2: Optional[float]) -> str:
    return (_ONE_EA if ea2 is None else _TWO_EA) + f", z = (1/k₀)·(1/{_fmt(T0_KELVIN)} − 1/T)"


def _iec_pi_t(a: float, ea1: float, ea2: Optional[float], theta_ref: Optional[float]) -> dict:
    subtitle = (f"θ_op against θ_ref = {_fmt(theta_ref)} °C" if theta_ref is not None
                else "θ_op against a custom θ_ref")
    refs = [_ref("θ_ref (table)", _theta_ref_text(theta_ref)),
            *_arrhenius_refs(a, ea1, ea2), _k0_ref()]
    return _factor("pi_T", "Temperature", subtitle, refs, _iec_formula(ea2))


def _iec_ratio_u(u_ref: float, c2: float, c3: float, floor: float) -> dict:
    return _factor(
        "pi_U", "Voltage", f"operating voltage against U_ref / U_rat = {_fmt(u_ref)}",
        [_ref("U_ref / U_rat", _fmt(u_ref)), _ref("C₂ · C₃", f"{_fmt(c2)} · {_fmt(c3)}"),
         _ref(f"Below {_fmt(floor)}", _WARNED)],
        "π_U = exp[C₃·((U_op/U_rat)^C₂ − (U_ref/U_rat)^C₂)]")


def _iec_model(key: Triple) -> Optional[dict]:
    row = iec_lookup(*key)
    if row is None:
        return None
    fam = row["family"]
    if fam in _NO_MODEL_NOTE:
        return _model(key, [], _NO_MODEL_NOTE[fam])
    cs = row.get("constant_set")
    theta_ref = row.get("theta_ref")
    vkind = (row.get("voltage_spec") or {}).get("kind")
    ikind = (row.get("current_spec") or {}).get("kind")
    factors: list[dict] = []

    if fam == "ic":
        factors.append(_iec_pi_t(*ic.IC_CONSTANTS[cs], theta_ref))
        if vkind == "absolute":
            factors.append(_factor(
                "pi_U", "Supply voltage",
                f"absolute supply voltage against U_ref = {_fmt(sf._CMOS_U_REF)} V",
                [_ref("U_ref", f"{_fmt(sf._CMOS_U_REF)} V"),
                 _ref("C₁ · C₂", f"{_fmt(sf._CMOS_C1)} · {_fmt(sf._CMOS_C2)}"),
                 _ref(f"Below {_fmt(ic._CMOS_U_OP_FLOOR)} V", _WARNED)],
                "π_U = exp[C₁·(U_op^C₂ − U_ref^C₂)]"))
        elif vkind == "ratio":
            factors.append(_iec_ratio_u(sf._ANALOG_U_REF_RATIO, sf._ANALOG_C2,
                                        sf._ANALOG_C3, ic._ANALOG_RATIO_FLOOR))
    elif fam == "discrete_semi":
        factors.append(_iec_pi_t(*discrete_semi.DISCRETE_CONSTANTS[cs], theta_ref))
        if vkind == "ratio_transistor":
            factors.append(_iec_ratio_u(sf._TRANSISTOR_U_REF_RATIO, sf._TRANSISTOR_C2,
                                        sf._TRANSISTOR_C3, discrete_semi._TRANSISTOR_RATIO_FLOOR))
    elif fam == "capacitor":
        factors.append(_iec_pi_t(*capacitor.CAP_PI_T[cs], theta_ref))
        if vkind == "ratio_cap" and cs in capacitor.CAP_PI_U:
            c2, c3, u_ref = capacitor.CAP_PI_U[cs]
            factors.append(_iec_ratio_u(u_ref, c2, c3, capacitor._PI_U_FLOOR))
    elif fam == "resistor":
        factors.append(_iec_pi_t(resistor._RESISTOR_A, resistor._RESISTOR_EA1,
                                 resistor._RESISTOR_EA2, theta_ref))
    elif fam == "inductor":
        factors.append(_iec_pi_t(inductor._INDUCTOR_A, inductor._INDUCTOR_EA1,
                                 inductor._INDUCTOR_EA2, theta_ref))
    elif fam == "optoelectronic":
        if cs is None:
            return _model(key, [], "IEC 61709 Eq (20): a passive optical component has no "
                                   "temperature or stress dependence: λ_op = λ_ref.")
        factors.append(_iec_pi_t(1.0, optoelectronic.OPTO_EA1[cs], None, theta_ref))
        if vkind == "ratio_transistor":
            factors.append(_iec_ratio_u(sf._TRANSISTOR_U_REF_RATIO, sf._TRANSISTOR_C2,
                                        sf._TRANSISTOR_C3, optoelectronic._RATIO_FLOOR))
        if ikind == "ratio_led":
            factors.append(_factor(
                "pi_I", "Current",
                f"operating current against I_ref / I_rat = {_fmt(sf._LED_I_REF_RATIO)}",
                [_ref("I_ref / I_rat", _fmt(sf._LED_I_REF_RATIO)),
                 _ref("C₄ · C₅", f"{_fmt(sf._LED_C4)} · {_fmt(sf._LED_C5)}"),
                 _ref(f"Below {_fmt(optoelectronic._RATIO_FLOOR)}", _WARNED)],
                "π_I = exp[C₄·((I_op/I_rat)^C₅ − (I_ref/I_rat)^C₅)]"))
    elif fam == "lamp":
        lamp_type = row["lamp_type"]
        points = lamp._LAMP_PI_U[lamp_type]
        refs = [_ref("Table 61", " · ".join(f"{_fmt(r)}→{_fmt(p)}" for r, p in points))]
        floor = lamp._LAMP_FLOOR.get(lamp_type)
        if floor is not None:
            refs.append(_ref(f"At or below {_fmt(floor[0])}", f"π_U = {_fmt(floor[1])}"))
        factors.append(_factor("pi_U", "Voltage", "U_op / U_rat, interpolated in Table 61",
                               refs, "π_U = Table 61 at U_op / U_rat (linear between points)"))
    elif fam == "relay":
        cls = row["relay_class"]
        a_p, ea_p, _ = relay.RELAY_PI_T["plastic"]
        a_m, ea1_m, ea2_m = relay.RELAY_PI_T["metal_glass_ceramic"]
        factors.append(_factor(
            "pi_T", "Temperature", "ambient temperature θ_amb (entered as θ_op), Table 56",
            [_ref("θ_ref (table)", _theta_ref_text(theta_ref)),
             _ref("Plastic construction", f"A {_fmt(a_p)} · Ea {_fmt(ea_p)} eV"),
             _ref("Metal / glass / ceramic",
                  f"A {_fmt(a_m)} · Ea₁ {_fmt(ea1_m)} eV · Ea₂ {_fmt(ea2_m)} eV"),
             _k0_ref()],
            _TWO_EA + ", constants by supporting construction"))
        factors.append(_factor(
            "pi_ES", "Electrical stress",
            "stress region from the rated U / I (Figure 2) and the load type",
            [_ref("Relay class", _label(cls)),
             _ref("Stress region", "1–4, from U_rat and I_rat (Figure 2)"),
             _ref("Lookup", _RELAY_TABLE[cls])],
            "π_ES = table value for the region and load type"))
        factors.append(_factor(
            "pi_S", "Switching rate", "operating cycles per hour against S_ref",
            [_ref("S ≤ S_ref", "π_S = 1 (Eq 7)"), _ref("S > S_ref", "π_S = S / S_ref (Eq 8)")],
            "π_S = 1 for S ≤ S_ref, otherwise S / S_ref"))
    elif fam == "switch":
        cat = row["switch_category"]
        if cat == "dip_fix_coding_foil":
            factors.append(_factor(
                "pi_ES", "Electrical stress",
                "π_ES = 1 for dip-fix / coding switches / foil push-buttons (§17.2.2 a)",
                [_ref("Value", "π_ES = 1")], "π_ES = 1", auto=True))
        else:
            factors.append(_factor(
                "pi_ES", "Electrical stress",
                "stress region from the rated U / I (Figure 3) and the load type",
                [_ref("Category", _label(cat)),
                 _ref("Stress region", "1–4, from U_rat and I_rat (Figure 3)"),
                 _ref("Lookup", _SWITCH_TABLE[cat])],
                "π_ES = table value for the region and load type"))
    else:
        return _model(key, [], f"No factor model is described for the {fam!r} family.")
    return _model(key, factors)


def describe(operating_norm: str, triple) -> Optional[dict]:
    """The factor model of one part type under an operating norm, or None."""
    key = tuple(triple)
    if operating_norm == "SN29500":
        return _sn_model(key)
    if operating_norm == "IEC61709":
        return _iec_model(key)
    return None
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `PYTHONUTF8=1 ../backend-reliability-standards/venv/Scripts/python -m pytest tests/test_factor_models.py -q -p no:cacheprovider`
Expected: 18 passed. If `test_every_iec_leaf_is_described` fails on a `KeyError`, a row names a `constant_set` its family table lacks. **Report it, and do not patch around it:** that means the engine table and the taxonomy disagree.

- [ ] **Step 5: Commit**

```bash
git add app/standards/factor_models.py tests/test_factor_models.py
git commit -q -F - <<'EOF'
Describe each IEC 61709 type's acceleration-factor model

Every family, including relay, switch and lamp, is described from its own
constant tables; families with no stress model say so.

Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>
EOF
```

---

### Task 4: `POST /failure-rate/factor-models`, plus the backend docs

**Files:**
- Modify: `app/api/v1/failure_rate.py` (imports and a new route after `get_operating_taxonomy`)
- Create: `tests/test_factor_models_endpoint.py`
- Modify: `docs/planning/README.md` (the Feature 7 row and implementation note), and `docs/planning/feature-07-acceleration-factors-redesign.md` (the status line)

**Interfaces:**
- Consumes: `describe` and `SUPPORTED` (Tasks 2 and 3), and the Pydantic models (Task 2).
- Produces: `POST /api/v1/failure-rate/factor-models`, taking `{operating_norm, components: [{component_class, technology, subtype}]}` and returning `{operating_norm, models: FactorModelOut[]}`. There is one model per requested triple, in request order. An unknown triple comes back with `found: false`; a norm outside `SUPPORTED` returns 404. No auth, the same as the taxonomy routes.

- [ ] **Step 1: Write the failing tests** — `tests/test_factor_models_endpoint.py`

```python
"""Feature 7 (D2): POST /failure-rate/factor-models."""

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)
URL = "/api/v1/failure-rate/factor-models"


def T(cc, tech, st):
    return {"component_class": cc, "technology": tech, "subtype": st}


def test_one_model_per_triple_in_request_order():
    r = client.post(URL, json={"operating_norm": "SN29500", "components": [
        T("other_passive", "fuse", "standard"), T("capacitor", "metallized_film", "pet")]})
    assert r.status_code == 200, r.text
    models = r.json()["models"]
    assert [m["technology"] for m in models] == ["fuse", "metallized_film"]
    assert models[1]["factors"][0]["symbol"] == "π_T"
    assert models[1]["factors"][0]["reference"][0] == {"label": "Reference θ₁", "value": "40 °C"}


def test_unknown_triple_comes_back_not_found():
    r = client.post(URL, json={"operating_norm": "IEC61709",
                               "components": [T("capacitor", "nope", "nope")]})
    assert r.status_code == 200, r.text
    (m,) = r.json()["models"]
    assert m["found"] is False and m["factors"] == []


def test_norm_without_a_factor_model_is_404():
    r = client.post(URL, json={"operating_norm": "Custom", "components": []})
    assert r.status_code == 404
```

- [ ] **Step 2: Run them to verify they fail**

Run: `PYTHONUTF8=1 ../backend-reliability-standards/venv/Scripts/python -m pytest tests/test_factor_models_endpoint.py -q -p no:cacheprovider`
Expected: the first two FAIL with 404 or 405 (the route does not exist).

- [ ] **Step 3: Implement.** In `app/api/v1/failure_rate.py`, add to the imports:

```python
from app.models.factor_model import FactorModelOut, FactorModelsRequest, FactorModelsResponse
from app.standards import factor_models
```

Then add the route after `get_operating_taxonomy`:

```python
@router.post("/failure-rate/factor-models", response_model=FactorModelsResponse)
def get_factor_models(req: FactorModelsRequest) -> FactorModelsResponse:
    """Read-only descriptions of each requested part type's acceleration-factor
    model -- the acceleration step's "From the standard" column (feature 7, D2).

    One entry per requested triple, in request order; an unknown type comes back
    with found=false instead of failing the whole batch. Only operating norms
    with a factor model answer (factor_models.SUPPORTED); Custom has none -> 404.
    Static reference data built from the engine's own constant tables: no auth,
    like the taxonomy routes."""
    if req.operating_norm not in factor_models.SUPPORTED:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No factor model for operating norm {req.operating_norm!r}.",
        )
    models: list[FactorModelOut] = []
    for c in req.components:
        m = factor_models.describe(req.operating_norm,
                                   (c.component_class, c.technology, c.subtype))
        models.append(FactorModelOut(**m) if m else FactorModelOut(
            component_class=c.component_class, technology=c.technology, subtype=c.subtype,
            found=False, equation="λ_op = λ_ref", note="Unknown part type for this standard."))
    return FactorModelsResponse(operating_norm=req.operating_norm, models=models)
```

- [ ] **Step 4: Run the endpoint tests, then the full suite**

Run: `PYTHONUTF8=1 ../backend-reliability-standards/venv/Scripts/python -m pytest tests/test_factor_models_endpoint.py -q -p no:cacheprovider`
Expected: 3 passed.
Run: `PYTHONUTF8=1 ../backend-reliability-standards/venv/Scripts/python -m pytest -q -p no:cacheprovider -p no:warnings 2>&1 | tail -1`
Expected: `14 failed, 3869 passed, 41 skipped`. That is 3846, plus 2 (Task 1), plus 18 (Tasks 2 and 3), plus 3 (this task). The failed count is still 14.

- [ ] **Step 5: Docs.** In `docs/planning/README.md`, add this row after Feature 6:

```markdown
| 7 | Acceleration factors step: one accordion per factor | 🟡 In progress (backend done) | [feature-07-acceleration-factors-redesign.md](feature-07-acceleration-factors-redesign.md) |
```
and add this bullet after the Feature 6 notes:
```markdown
- **Feature 7 (acceleration step, backend):** `POST /failure-rate/factor-models`, built by `app/standards/factor_models.py` from the engine's own constant tables (SN `sn.STRESS`; the IEC 61709 family tables) with models in `app/models/factor_model.py`; the BOM import keeps each row's Description as the draft hint `request.bom_description`. Tests: `tests/test_factor_models.py`, `tests/test_factor_models_endpoint.py`, `tests/test_bom_parser.py`.
```
In the feature 7 doc, set the status line to `**Status:** 🟡 In progress — backend done (Tasks 1–4).`

- [ ] **Step 6: Commit**

```bash
git add app/api/v1/failure_rate.py tests/test_factor_models_endpoint.py docs/planning/README.md docs/planning/feature-07-acceleration-factors-redesign.md
git commit -q -F - <<'EOF'
Serve factor-model descriptions for the acceleration step

POST /failure-rate/factor-models returns one description per requested
part type; an unknown type is found=false, a norm without a model is 404.

Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>
EOF
```

---

## PART B — Frontend (`slikworks-frontend`, worktree `_wt-accel-frontend`)

### Task 5: Unit-test runner, types, API client, and the small pure modules

**Files:**
- Modify: `package.json` (scripts)
- Modify: `types/reliabilityStandards.ts` (new `FactorModel` types)
- Modify: `lib/api/reliabilityStandards.ts` (`getFactorModels`, and add it to the exported API object)
- Create: `lib/acceleration/num.ts`, `lib/acceleration/types.ts`, `lib/acceleration/suggestions.ts`, `lib/acceleration/fixtures.ts`
- Test: `lib/acceleration/num.test.ts`, `lib/acceleration/suggestions.test.ts`

**Interfaces:**
- Consumes: `POST /failure-rate/factor-models` (Task 4).
- Produces:
  - `Num`, `numOrNull`;
  - `SectionKey`, `SECTION_ORDER`, `Gap`, `AdapterContext`, `CellKey`, `Cell`, `BulkField`, `Adapter<F>`;
  - `bomDescription`, `parseRatedVoltage`, `suggestQualityGrade`;
  - `FactorReference`, `FactorDescription`, `FactorModel`, `FactorModelsResponse`;
  - `reliabilityStandardsApi.getFactorModels(operatingNorm, components)`;
  - the test fixtures `CATALOGUE`, `doc()`, `comp()`, `OP_TAX`, `TAX`, `BASE_TAX`, `triples`.

- [ ] **Step 1: Add the test script** to `package.json` `"scripts"` (after `"lint"`):

```json
        "test:unit": "tsx --test \"lib/acceleration/*.test.ts\"",
```

- [ ] **Step 2: Write the failing tests**

`lib/acceleration/num.test.ts`:
```ts
import { test } from "node:test";
import assert from "node:assert/strict";
import { numOrNull } from "./num";

test("a blank field is not supplied; an explicit 0 is a value", () => {
    assert.equal(numOrNull(""), null);
    assert.equal(numOrNull("   "), null);
    assert.equal(numOrNull(undefined), null);
    assert.equal(numOrNull(null), null);
    assert.equal(numOrNull("abc"), null);
    assert.equal(numOrNull(0), 0);
    assert.equal(numOrNull("0"), 0);
    assert.equal(numOrNull("2.5"), 2.5);
});
```

`lib/acceleration/suggestions.test.ts`:
```ts
import { test } from "node:test";
import assert from "node:assert/strict";
import { bomDescription, parseRatedVoltage, suggestQualityGrade } from "./suggestions";
import { comp } from "./fixtures";

test("a rated voltage is read from BOM text", () => {
    assert.equal(parseRatedVoltage("Film capacitor MKT 63V"), 63);
    assert.equal(parseRatedVoltage("Aluminium electrolytic non-solid 25V long life"), 25);
    assert.equal(parseRatedVoltage("Ceramic X7R 50 V"), 50);
    assert.equal(parseRatedVoltage("Y2 safety capacitor 1kV"), 1000);
    assert.equal(parseRatedVoltage("Tantalum 16VDC"), 16);
});

test("text without a voltage gives nothing", () => {
    assert.equal(parseRatedVoltage("Metal film resistor 0.6W"), null);
    assert.equal(parseRatedVoltage("EMC suppression choke 2A"), null);
    assert.equal(parseRatedVoltage("NPN bipolar small signal SOT23"), null);
    assert.equal(parseRatedVoltage(null), null);
});

test("long life only suggests LL", () => {
    assert.equal(suggestQualityGrade("470uF 25V long life"), "LL");
    assert.equal(suggestQualityGrade("Long-life electrolytic"), "LL");
    assert.equal(suggestQualityGrade("general purpose"), null);
    assert.equal(suggestQualityGrade(null), null);
});

test("the BOM description is read from the draft-request hint", () => {
    assert.equal(bomDescription(comp({ bom_description: "Film capacitor MKT 63V" })), "Film capacitor MKT 63V");
    assert.equal(bomDescription(comp({ bom_description: "  " })), null);
    assert.equal(bomDescription(comp({})), null);
});
```

- [ ] **Step 3: Run them to verify they fail**

Run: `npm run test:unit`
Expected: FAIL, `Cannot find module './num'` (and `./suggestions`).

- [ ] **Step 4: Create the modules**

`lib/acceleration/num.ts`:
```ts
// lib/acceleration/num.ts
/** A form field's value: "" while empty, a number (or numeric string) once typed. */
export type Num = number | string;

/**
 * Parse a form value to a number, or null when it is absent or unusable.
 *
 * Number("") === 0, and a blank temperature once went out as 0 °C and came back
 * as a small, optimistic π_T that looked like a real result. Nothing in the
 * acceleration step may call Number() on a form value: blank means "not
 * supplied", while an explicitly typed 0 is a real value.
 */
export function numOrNull(v: Num | null | undefined): number | null {
    if (v === "" || v === null || v === undefined) return null;
    if (typeof v === "string" && v.trim() === "") return null;
    const n = Number(v);
    return Number.isFinite(n) ? n : null;
}
```

`lib/acceleration/types.ts`:
```ts
// lib/acceleration/types.ts
/** Shared vocabulary of the acceleration step's pure logic (feature 7). */
import type {
    BaseTaxonomyResponse, ComponentType, FailureRateRequest, OperatingTaxonomyResponse,
    ReliabilityComponent, ReliabilityDocument, StandardsCatalogue, TaxonomyResponse,
} from "@/types/reliabilityStandards";
import type { Num } from "./num";

/** One accordion. Factor keys match breakdown.factors; the other three are
 *  λ_op entered directly (Custom), the source factor k, and a mode-only input. */
export type SectionKey =
    | "k" | "lambda_op" | "pi_T" | "pi_U" | "pi_I" | "pi_Q" | "pi_D"
    | "pi_ES" | "pi_S" | "pi_W" | "modes";

/** Canonical accordion order (D1). */
export const SECTION_ORDER: readonly SectionKey[] = [
    "k", "lambda_op", "pi_T", "pi_U", "pi_I", "pi_Q", "pi_D", "pi_ES", "pi_S", "pi_W", "modes",
];

/** One missing input. `section` is the accordion it belongs to; null means it
 *  is set outside this step (the Base step) or above the accordions (part pick). */
export interface Gap {
    field: string;
    label: string;
    step: "base" | "operating";
    section: SectionKey | null;
}

export interface AdapterContext {
    document: ReliabilityDocument;
    catalogue: StandardsCatalogue;
    /** IEC 61709 taxonomy (the pivot vocabulary). */
    taxonomy: TaxonomyResponse | null;
    /** The base norm's taxonomy when it has one (IEC 62380, SN 29500). */
    baseTaxonomy: BaseTaxonomyResponse | null;
    /** A spec-driven operating norm's taxonomy (SN 29500); null for IEC 61709. */
    opTax: OperatingTaxonomyResponse | null;
}

/** A single-field input the Table view can edit inline. */
export type CellKey = "theta" | "ratio" | "u" | "grade" | "drift";
export interface Cell {
    key: CellKey;
    value: Num | null;
    options?: string[];
}

/** Inputs the Table view's bulk bar can set on many rows at once (D7). */
export type BulkField = "theta" | "grade" | "drift";

/** Everything the step needs to know about one operating-input kind. Pure. */
export interface Adapter<F> {
    kind: "spec" | "iec";
    init(ctx: AdapterContext, c: ReliabilityComponent): F;
    /** Reconcile a form with what the part's model allows. */
    sync(ctx: AdapterContext, c: ReliabilityComponent, f: F): F;
    /** The accordions this component shows, in no particular order. */
    sections(ctx: AdapterContext, c: ReliabilityComponent, f: F): SectionKey[];
    /** Everything still missing; empty = ready. The single readiness check. */
    gaps(ctx: AdapterContext, c: ReliabilityComponent, f: F): Gap[];
    /** The complete request, or null while gaps remain. */
    build(ctx: AdapterContext, c: ReliabilityComponent, f: F): FailureRateRequest | null;
    /** λ_ref to display before any breakdown exists; null when unknown. */
    lambdaRef(ctx: AdapterContext, c: ReliabilityComponent, f: F): number | null;
    partType(ctx: AdapterContext, c: ReliabilityComponent, f: F): string | null;
    /** The triple to ask the factor-model endpoint about; null for none. */
    modelTriple(ctx: AdapterContext, c: ReliabilityComponent, f: F): ComponentType | null;
    /** Inline-editable single fields, present only where they apply. */
    cells(ctx: AdapterContext, c: ReliabilityComponent, f: F): Partial<Record<CellKey, Cell>>;
    setCell(ctx: AdapterContext, c: ReliabilityComponent, f: F, key: CellKey, value: Num | null): F;
    /** Read-only text for inputs the Table cannot edit inline. */
    summary(ctx: AdapterContext, c: ReliabilityComponent, f: F): { theta: string | null; voltage: string | null };
}
```

`lib/acceleration/suggestions.ts`:
```ts
// lib/acceleration/suggestions.ts
/**
 * Hints read from a BOM row's Description (feature 7, D10). The BOM import keeps
 * the text as `request.bom_description` until the row is first computed.
 *
 * A rated voltage PRE-FILLS U_max / U_rat (tagged "from BOM"; the user can
 * overwrite it). "Long life" only SUGGESTS quality grade LL -- a grade is never
 * defaulted.
 */
import type { ReliabilityComponent } from "@/types/reliabilityStandards";

export function bomDescription(c: ReliabilityComponent): string | null {
    const d = c.request?.bom_description;
    return typeof d === "string" && d.trim() !== "" ? d : null;
}

/** "63V" -> 63, "25 V" -> 25, "1kV" -> 1000, "16VDC" -> 16. First match wins;
 *  null when the text states no voltage ("0.6W", "2A" never match). */
export function parseRatedVoltage(text: string | null): number | null {
    if (!text) return null;
    const m = /(?<![\w.])(\d+(?:[.,]\d+)?)\s*(k?)V(?:DC|AC)?(?![a-z])/i.exec(text);
    if (!m) return null;
    const n = Number(m[1].replace(",", "."));
    if (!Number.isFinite(n) || n <= 0) return null;
    return m[2] ? n * 1000 : n;
}

export function suggestQualityGrade(text: string | null): "LL" | null {
    return text && /long[\s-]?life/i.test(text) ? "LL" : null;
}
```

`lib/acceleration/fixtures.ts` (test-only data; never imported by app code):
```ts
// lib/acceleration/fixtures.ts
/** Fixtures for lib/acceleration/*.test.ts. Never imported by app code. */
import type {
    BaseNorm, BaseTaxonomyResponse, ModesNorm, OperatingNorm, OperatingTaxonomyResponse,
    OperatingTaxonomySubtype, ReliabilityComponent, ReliabilityDocument, StandardsCatalogue,
    TaxonomyResponse,
} from "@/types/reliabilityStandards";

export const CATALOGUE: StandardsCatalogue = {
    pivot_vocabulary: "IEC61709",
    standards: [
        { id: "Custom", label: "Custom", edition: null, axes: ["base", "operating", "modes"], vocabulary: null,
          fused: [], modes_requires_environment: false, operating_inputs: null, capabilities: [], axis_summaries: {} },
        { id: "IEC62380", label: "IEC TR 62380", edition: null, axes: ["base"], vocabulary: "IEC62380",
          fused: [], modes_requires_environment: false, operating_inputs: null, capabilities: [], axis_summaries: {} },
        { id: "IEC61709", label: "IEC 61709", edition: "IEC 61709:2017", axes: ["operating", "modes"],
          vocabulary: "IEC61709", fused: [], modes_requires_environment: true, operating_inputs: "iec61709",
          capabilities: [], axis_summaries: {} },
        { id: "SN29500", label: "SN 29500", edition: "SN 29500-2:2010-09 / -3:2009-06 / -4:2004-03",
          axes: ["base", "operating"], vocabulary: "SN29500", fused: [], modes_requires_environment: false,
          operating_inputs: "spec", capabilities: ["drift_sensitive", "duty_cycle", "element_count", "quality_grade"],
          axis_summaries: {} },
    ],
};

export function doc(baseNorm: BaseNorm, operatingNorm: OperatingNorm, modesNorm: ModesNorm): ReliabilityDocument {
    return { id: "d1", projectId: "p1", name: "test", status: "draft", version: 1,
             baseNorm, operatingNorm, modesNorm, environment: "E2", createdAt: "", updatedAt: "" };
}

let seq = 0;
export function comp(request: Record<string, unknown>, extra: Partial<ReliabilityComponent> = {}): ReliabilityComponent {
    seq += 1;
    return { id: `c${seq}`, documentId: "d1", projectId: "p1", name: `X${seq}`, valueModel: null,
             mappingConfirmed: true, order: seq, status: "draft", request, breakdown: null,
             createdAt: "", updatedAt: "", ...extra };
}

const T = (component_class: string, technology: string, subtype: string) =>
    ({ component_class, technology, subtype });

export const triples = {
    MKT: T("capacitor", "metallized_film", "pet"),
    CMOS_B: T("logic", "cmos_b_logic", "ssi_msi"),
    FUSE: T("other_passive", "fuse", "standard"),
    DIODE: T("diode", "universal", "standard"),
    MKT_PIVOT: T("capacitor", "film", "paper_metallized"),
    RES: T("resistor", "metal_oxide", "standard"),
    CAP: T("capacitor", "film", "paper_metallized"),
    CMOS: T("logic", "cmos", "logic_analog_switch_bus"),
    RELAY: T("relay", "general_purpose", "standard"),
    LAMP: T("lamp", "halogen", "standard"),
    B62380: T("resistor", "film", "standard"),
};

function opLeaf(subtype: string, label: string, factors: string[], inputs: OperatingTaxonomySubtype["inputs"],
                theta_ref: number | null, basis: string | null, r: number): OperatingTaxonomySubtype {
    return { subtype, label, codes: [], factors, theta_ref, theta_basis: basis, u_ref_over_u_max: null, inputs,
             duty_cycle_r: r, band: null, per_element: false,
             pivot: { ...triples.MKT_PIVOT, label: "Capacitor / Film / Paper Metallized" } };
}

export const OP_TAX: OperatingTaxonomyResponse = {
    operating_norm: "SN29500", edition: "SN 29500-2:2010-09 / -3:2009-06 / -4:2004-03",
    classes: [
        { component_class: "capacitor", label: "Capacitor", technologies: [{ technology: "metallized_film", label: "Metallized Film", subtypes: [
            opLeaf("pet", "Metallized film, polyethylene terephthalate (MKT)", ["pi_T", "pi_U", "pi_Q"], [
                { key: "theta_op", label: "Capacitor temperature θ₂ (°C)", required: true, options: [] },
                { key: "u_op_over_u_max", label: "U / U_max", required: true, options: [] },
                { key: "quality_grade", label: "Quality grade", required: true, options: ["LL", "GP"] },
            ], 40, "capacitor_temperature", 0.1)] }] },
        { component_class: "logic", label: "Logic", technologies: [{ technology: "cmos_b_logic", label: "CMOS B Logic", subtypes: [
            opLeaf("ssi_msi", "CMOS B, logic, SSI/MSI", ["pi_T", "pi_U"], [
                { key: "theta_op", label: "Virtual junction temperature θ_vj,2 (°C)", required: true, options: [] },
                { key: "u_op", label: "Operating supply voltage U (V)", required: true, options: [] },
            ], 45, "virtual_junction_temperature", 0.08)] }] },
        { component_class: "other_passive", label: "Other Passive", technologies: [{ technology: "fuse", label: "Fuse", subtypes: [
            opLeaf("standard", "Fuse", [], [], null, null, 0.08)] }] },
        { component_class: "diode", label: "Diode", technologies: [{ technology: "universal", label: "Universal", subtypes: [
            opLeaf("standard", "Universal diode", ["pi_T", "pi_D"], [
                { key: "theta_op", label: "Junction temperature θ_j,2 (°C)", required: true, options: [] },
                { key: "drift_sensitive", label: "Drift-sensitive circuit", required: true, options: ["no", "yes"] },
            ], 55, "junction_temperature", 0.08)] }] },
    ],
};

const sub = (subtype: string, voltage: "none" | "absolute" | "ratio" | "ratio_transistor" | "ratio_cap", theta_ref: number | null) =>
    ({ subtype, label: subtype.replace(/_/g, " "), voltage, current: "none" as const, theta_ref,
       modes_tabulated: true, mode_input: null });

export const TAX: TaxonomyResponse = {
    classes: [
        { component_class: "resistor", label: "Resistor", family: "resistor", technologies: [
            { technology: "metal_oxide", label: "Metal Oxide", subtypes: [sub("standard", "none", 85)] }] },
        { component_class: "capacitor", label: "Capacitor", family: "capacitor", technologies: [
            { technology: "film", label: "Film", subtypes: [sub("paper_metallized", "ratio_cap", 40)] }] },
        { component_class: "logic", label: "Logic", family: "ic", technologies: [
            { technology: "cmos", label: "CMOS", subtypes: [sub("logic_analog_switch_bus", "absolute", 70)] }] },
        { component_class: "relay", label: "Relay", family: "relay", technologies: [
            { technology: "general_purpose", label: "General Purpose", subtypes: [sub("standard", "none", 40)] }] },
        { component_class: "lamp", label: "Lamp", family: "lamp", technologies: [
            { technology: "halogen", label: "Halogen", subtypes: [sub("standard", "ratio", null)] }] },
    ],
};

export const BASE_TAX: BaseTaxonomyResponse = {
    base_norm: "IEC62380",
    override_candidates: {},
    classes: [{ component_class: "resistor", label: "Resistor", technologies: [{ technology: "film", label: "Film", subtypes: [{
        subtype: "standard", label: "Film resistor", section: "10.7", lambda_base: 0.4, base_rate_source: null,
        default_mapping: { ...triples.RES, label: "Resistor / Metal Oxide / Standard" }, mapped_family: "resistor",
        ambiguous: false, alternatives: [], derives: {}, notes: [],
    }] }] }],
};
```

Types: in `types/reliabilityStandards.ts`, add after `OperatingTaxonomyResponse`:
```ts
/** Feature 7 (D2): read-only description of one part type's acceleration-factor
 *  model, from POST /failure-rate/factor-models. The numbers come from the
 *  engine's own constant tables; nothing here is computed. */
export interface FactorReference {
    label: string;
    value: string;
}

export interface FactorDescription {
    key: string;          // "pi_T", "pi_U", … as in breakdown.factors
    symbol: string;       // "π_T"
    title: string;
    subtitle: string;
    reference: FactorReference[];
    formula: string;
    auto: boolean;        // nothing for the user to enter
    optional: boolean;    // applies only when switched on (π_W)
}

export interface FactorModel {
    component_class: string;
    technology: string;
    subtype: string;
    found: boolean;
    equation: string;
    note: string | null;
    factors: FactorDescription[];
}

export interface FactorModelsResponse {
    operating_norm: string;
    models: FactorModel[];
}
```

API client: in `lib/api/reliabilityStandards.ts`, add `ComponentType, FactorModelsResponse` to the type import from `@/types/reliabilityStandards` (whichever of them is not already imported). Then add after `calculateFailureRate`:
```ts
/**
 * Feature 7 (D2): the acceleration step's "From the standard" column -- one
 * read-only factor-model description per requested part type, in order (an
 * unknown type comes back with found=false). Static reference data: fetch once
 * per document. 404 for an operating norm without a factor model (Custom).
 */
export async function getFactorModels(
    operatingNorm: string,
    components: ComponentType[],
): Promise<FactorModelsResponse> {
    const response = await fetch(`${BASE_URL}/failure-rate/factor-models`, {
        method: "POST",
        headers: await getAuthHeaders(),
        body: JSON.stringify({ operating_norm: operatingNorm, components }),
    });
    if (!response.ok) await handleApiError(response);
    return await response.json();
}
```
and add `getFactorModels,` under `calculateFailureRate,` in the `reliabilityStandardsApi` object.

- [ ] **Step 5: Run the tests, the type check and lint**

Run: `npm run test:unit`
Expected: 5 tests pass. If the glob is not expanded (0 tests or "Could not find"), change the script to `"tsx --test lib/acceleration/num.test.ts lib/acceleration/suggestions.test.ts"`, and append each later test file to that list.
Run: `npx tsc --noEmit; echo $?`. Expected: `0`.
Run: `npx eslint lib/acceleration types/reliabilityStandards.ts lib/api/reliabilityStandards.ts`. Expected: no errors in `lib/acceleration`, and no more errors than the base in the two modified files.

- [ ] **Step 6: Commit**

```bash
git add package.json types/reliabilityStandards.ts lib/api/reliabilityStandards.ts lib/acceleration
git commit -q -F - <<'EOF'
Add the acceleration step's pure foundations and a unit-test runner

numOrNull, the shared types, BOM hints (rated voltage, "long life"),
factor-model types and client; npm run test:unit runs node:test via tsx.

Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>
EOF
```

---

### Task 6: The spec adapter (SN 29500) — lifted from `Phase2SpecOperating.tsx`

**Files:**
- Create: `lib/acceleration/specAdapter.ts`
- Test: `lib/acceleration/specAdapter.test.ts`

**Interfaces:**
- Consumes (Task 5): `Adapter`, `AdapterContext`, `Gap`, `SectionKey`, `Cell`, `CellKey`, `numOrNull`, `Num`, `bomDescription`, `parseRatedVoltage`. Also the catalogue helpers `hasCapability`, `hasVocabulary`, `modesSplits`, `needsOperatingComponentPick`, and `findBaseSubtype`.
- Produces:
  - `SpecForm`;
  - `specAdapter: Adapter<SpecForm>`;
  - `specLeaf(ctx, c, f)`, `specOperatingComponent(ctx, c, f)`, `specModeInput(ctx, c)`.
  - Tasks 10 and 11 use these.

- [ ] **Step 1: Write the failing tests** — `lib/acceleration/specAdapter.test.ts`

```ts
import { test } from "node:test";
import assert from "node:assert/strict";
import { specAdapter } from "./specAdapter";
import { CATALOGUE, OP_TAX, comp, doc, triples } from "./fixtures";
import type { AdapterContext } from "./types";

const ctx: AdapterContext = {
    document: doc("SN29500", "SN29500", "Custom"), catalogue: CATALOGUE,
    taxonomy: null, baseTaxonomy: null, opTax: OP_TAX,
};
const mkt = (extra: Record<string, unknown> = {}) => comp({ base_component: triples.MKT, ...extra });
const sectionsOf = (gaps: { section: string | null }[]) => [...new Set(gaps.map((g) => g.section))];

test("a BOM voltage pre-fills U_max and picks split entry", () => {
    const f = specAdapter.init(ctx, mkt({ bom_description: "Film capacitor MKT 63V" }));
    assert.equal(f.uMode, "split");
    assert.equal(f.uMax, 63);
    assert.equal(f.uMaxFromBom, true);
});

test("a new capacitor needs temperature, U_op and grade, each in its own accordion", () => {
    const c = mkt({ bom_description: "Film capacitor MKT 63V" });
    const f = specAdapter.init(ctx, c);
    assert.deepEqual(specAdapter.sections(ctx, c, f), ["pi_T", "pi_U", "pi_Q", "pi_W"]);
    const gaps = specAdapter.gaps(ctx, c, f);
    assert.deepEqual(sectionsOf(gaps), ["pi_T", "pi_U", "pi_Q"]);
    assert.ok(gaps.some((g) => g.label === "U_op (V)"));
});

test("U_max of 0 is a gap, never a division", () => {
    const c = mkt();
    const f = { ...specAdapter.init(ctx, c), theta: 70, uMode: "split" as const, uOp: 37.8, uMax: 0, quality: "GP" as const };
    assert.deepEqual(specAdapter.gaps(ctx, c, f).map((g) => g.label), ["U_max (V) > 0"]);
    assert.equal(specAdapter.build(ctx, c, f), null);
});

test("split entry sends U_op and U_max; the backend derives the ratio", () => {
    const c = mkt({ component: triples.MKT_PIVOT, element_count: 3, failure_mode: { ceramic_class: "class1" } });
    const f = { ...specAdapter.init(ctx, c), theta: 70, uMode: "split" as const, uOp: 37.8, uMax: 63, quality: "GP" as const };
    const req = specAdapter.build(ctx, c, f)!;
    assert.deepEqual(req.voltage, { u_op: 37.8, u_rat: 63 });
    assert.deepEqual(req.theta_op, { method: "direct", theta_op: 70 });
    assert.equal(req.quality_grade, "GP");
    // full replace: Base/Mapping fields are carried forward
    assert.deepEqual(req.base_component, triples.MKT);
    assert.deepEqual(req.component, triples.MKT_PIVOT);
    assert.equal(req.element_count, 3);
    assert.deepEqual(req.failure_mode, { ceramic_class: "class1" });
});

test("ratio entry sends U/U_max", () => {
    const c = mkt();
    const f = { ...specAdapter.init(ctx, c), theta: 70, uMode: "ratio" as const, ratio: 0.6, quality: "GP" as const };
    assert.deepEqual(specAdapter.build(ctx, c, f)!.voltage, { u_op_over_u_rat: 0.6 });
});

test("a blank temperature is a gap; 0 °C is a value", () => {
    const c = mkt();
    const base = { ...specAdapter.init(ctx, c), uMode: "ratio" as const, ratio: 0.6, quality: "GP" as const };
    assert.ok(specAdapter.gaps(ctx, c, { ...base, theta: "" }).some((g) => g.field === "theta"));
    assert.deepEqual(specAdapter.build(ctx, c, { ...base, theta: 0 })!.theta_op, { method: "direct", theta_op: 0 });
});

test("CMOS B sends the absolute supply voltage only", () => {
    const c = comp({ base_component: triples.CMOS_B });
    const f = { ...specAdapter.init(ctx, c), theta: 60, u: 3.3 };
    assert.deepEqual(specAdapter.build(ctx, c, f)!.voltage, { u_op: 3.3 });
});

test("W outside 0..1 is a gap", () => {
    const c = mkt();
    const f = { ...specAdapter.init(ctx, c), theta: 70, uMode: "ratio" as const, ratio: 0.6, quality: "GP" as const,
                intermittent: true, w: 25, theta0: 30 };
    const gaps = specAdapter.gaps(ctx, c, f);
    assert.deepEqual(gaps.map((g) => [g.label, g.section]), [["W between 0 and 1", "pi_W"]]);
});

test("the fuse needs nothing and builds straight away", () => {
    const c = comp({ base_component: triples.FUSE });
    const f = specAdapter.init(ctx, c);
    assert.deepEqual(specAdapter.sections(ctx, c, f), ["pi_W"]);
    assert.deepEqual(specAdapter.gaps(ctx, c, f), []);
    const req = specAdapter.build(ctx, c, f)!;
    assert.equal(req.theta_op, undefined);
    assert.equal(req.voltage, undefined);
});

test("a source needs only k", () => {
    const c = comp({ source_kind: "voltage", lambda_ref: 14.59 });
    const f = specAdapter.init(ctx, c);
    assert.deepEqual(specAdapter.sections(ctx, c, f), ["k"]);
    assert.deepEqual(specAdapter.gaps(ctx, c, f).map((g) => g.field), ["k"]);
    const req = specAdapter.build(ctx, c, { ...f, k: 9.5 })!;
    assert.deepEqual(req.manual_source, { k: 9.5 });
    assert.equal(req.source_kind, "voltage");
});

test("a stored split voltage reopens in split mode", () => {
    const f = specAdapter.init(ctx, mkt({ voltage: { u_op: 12.5, u_rat: 25 } }));
    assert.equal(f.uMode, "split");
    assert.equal(f.uOp, 12.5);
    assert.equal(f.uMax, 25);
    assert.equal(f.uMaxFromBom, false);
});

test("the drift choice sits in its own accordion", () => {
    const c = comp({ base_component: triples.DIODE });
    const f = { ...specAdapter.init(ctx, c), theta: 90 };
    assert.deepEqual(specAdapter.gaps(ctx, c, f).map((g) => g.section), ["pi_D"]);
});

test("cells expose only inline-editable single fields", () => {
    const c = mkt();
    const split = { ...specAdapter.init(ctx, c), uMode: "split" as const };
    assert.deepEqual(Object.keys(specAdapter.cells(ctx, c, split)).sort(), ["grade", "theta"]);
    const ratio = { ...split, uMode: "ratio" as const };
    assert.deepEqual(Object.keys(specAdapter.cells(ctx, c, ratio)).sort(), ["grade", "ratio", "theta"]);
    assert.deepEqual(specAdapter.cells(ctx, comp({ base_component: triples.FUSE }), specAdapter.init(ctx, c)), {});
    assert.equal(specAdapter.setCell(ctx, c, ratio, "theta", 65).theta, 65);
});
```

- [ ] **Step 2: Run them to verify they fail**

Add `lib/acceleration/specAdapter.test.ts` to the script's file list if you used the explicit list. Then:
Run: `npm run test:unit`. Expected: FAIL, `Cannot find module './specAdapter'`.

- [ ] **Step 3: Create `lib/acceleration/specAdapter.ts`**

```ts
// lib/acceleration/specAdapter.ts
/**
 * Acceleration-step logic for SPEC-DRIVEN operating standards (SN 29500),
 * lifted from Phase2SpecOperating.tsx (feature 7, D9) and made pure so it can be
 * unit-tested. Every input comes from the backend's operating taxonomy: a type's
 * factor specs declare what it needs. Nothing here names a standard or family.
 *
 * FINALIZES VIA `request`, WHICH REPLACES -- so build() carries forward every
 * field the Base and Mapping steps persisted (base_component, component,
 * element_count, the IC λ terms, source_kind, failure_mode).
 */
import type {
    BaseComponentType, ComponentType, FailureModeInput, FailureRateRequest,
    OperatingTaxonomySubtype, ReliabilityComponent,
} from "@/types/reliabilityStandards";
import { findBaseSubtype } from "@/types/reliabilityStandards";
import {
    hasCapability, hasVocabulary, modesSplits, needsOperatingComponentPick,
} from "@/lib/standards/catalogue";
import { type Num, numOrNull } from "./num";
import { bomDescription, parseRatedVoltage } from "./suggestions";
import type { Adapter, AdapterContext, Cell, CellKey, Gap, SectionKey } from "./types";

export interface SpecForm {
    opClass: string | null; opTech: string | null; opSubtype: string | null;
    theta: Num; rated: Num;
    /** Per-component voltage entry for ratio groups (D3). */
    uMode: "ratio" | "split";
    ratio: Num; uOp: Num; uMax: Num;
    /** U_max was pre-filled from the BOM description and not edited since. */
    uMaxFromBom: boolean;
    /** Absolute supply voltage (CMOS B). */
    u: Num;
    quality: "LL" | "GP" | null;
    drift: "no" | "yes" | null;
    intermittent: boolean; w: Num; theta0: Num;
    k: Num;
    modeInput: FailureModeInput;
}

const FACTOR_SECTIONS = new Set<string>(["pi_T", "pi_U", "pi_Q", "pi_D"]);
const pickOperating = (ctx: AdapterContext) => needsOperatingComponentPick(ctx.catalogue, ctx.document);
type StoredVoltage = { u_op_over_u_rat?: number | null; u_op?: number | null; u_rat?: number | null };

function init(ctx: AdapterContext, c: ReliabilityComponent): SpecForm {
    const q = c.request ?? {};
    // When base and operating share a vocabulary, base_component is the single
    // source of truth for the operating triple: a stored operating_component
    // can only be stale (feature 6, C1), so it is never read.
    const oc = (pickOperating(ctx)
        ? (q.operating_component as ComponentType | null | undefined)
        : (q.base_component as ComponentType | null | undefined)) ?? null;
    const top = q.theta_op as { method?: string; theta_op?: number } | undefined;
    const dc = q.duty_cycle as { w?: number; theta_0?: number | null } | null | undefined;
    const ms = q.manual_source as { k?: number } | undefined;
    const v = q.voltage as StoredVoltage | undefined;
    const drift = q.drift_sensitive as boolean | null | undefined;
    const split = typeof v?.u_op === "number" && typeof v?.u_rat === "number";
    const bomUMax = v ? null : parseRatedVoltage(bomDescription(c));
    return {
        opClass: oc?.component_class ?? null, opTech: oc?.technology ?? null, opSubtype: oc?.subtype ?? null,
        theta: top?.method === "direct" && top.theta_op !== undefined ? top.theta_op : "",
        rated: (q.rated_junction_temp as number | null | undefined) ?? "",
        uMode: split || (typeof v?.u_op_over_u_rat !== "number" && bomUMax !== null) ? "split" : "ratio",
        ratio: v?.u_op_over_u_rat ?? "",
        uOp: split ? (v?.u_op as number) : "",
        uMax: split ? (v?.u_rat as number) : bomUMax ?? "",
        uMaxFromBom: !split && bomUMax !== null,
        u: !split && typeof v?.u_op === "number" ? v.u_op : "",
        quality: (q.quality_grade as "LL" | "GP" | null | undefined) ?? null,
        drift: drift === undefined || drift === null ? null : drift ? "yes" : "no",
        intermittent: !!dc && dc.w !== undefined && dc.w < 1,
        w: dc?.w ?? "", theta0: dc?.theta_0 ?? "",
        k: ms?.k ?? "",
        modeInput: (q.failure_mode as FailureModeInput | undefined) ?? {},
    };
}

/** The operating triple in effect: the user's pick when one is needed,
 *  otherwise ALWAYS derived fresh from base_component (feature 6, C1). */
export function specOperatingComponent(ctx: AdapterContext, c: ReliabilityComponent, f: SpecForm): ComponentType | null {
    if (pickOperating(ctx)) {
        return f.opClass && f.opTech && f.opSubtype
            ? { component_class: f.opClass, technology: f.opTech, subtype: f.opSubtype }
            : null;
    }
    const bc = c.request?.base_component as BaseComponentType | undefined;
    return bc ? { component_class: bc.component_class, technology: bc.technology, subtype: bc.subtype } : null;
}

export function specLeaf(ctx: AdapterContext, c: ReliabilityComponent, f: SpecForm): OperatingTaxonomySubtype | null {
    const t = specOperatingComponent(ctx, c, f);
    if (!t || !ctx.opTax) return null;
    return ctx.opTax.classes.find((x) => x.component_class === t.component_class)
        ?.technologies.find((x) => x.technology === t.technology)
        ?.subtypes.find((x) => x.subtype === t.subtype) ?? null;
}

/** The Annex A mode-only input the pivot IEC 61709 leaf needs, or null. */
export function specModeInput(ctx: AdapterContext, c: ReliabilityComponent): keyof FailureModeInput | null {
    const p = c.request?.component as ComponentType | undefined;
    if (!modesSplits(ctx.catalogue, ctx.document.modesNorm) || !p || !ctx.taxonomy) return null;
    return ctx.taxonomy.classes.find((x) => x.component_class === p.component_class)
        ?.technologies.find((t) => t.technology === p.technology)
        ?.subtypes.find((s) => s.subtype === p.subtype)?.mode_input ?? null;
}

const needsInput = (leaf: OperatingTaxonomySubtype, key: string) => leaf.inputs.some((i) => i.key === key);

function sections(ctx: AdapterContext, c: ReliabilityComponent, f: SpecForm): SectionKey[] {
    if (c.request?.source_kind) return ["k"];
    const leaf = specLeaf(ctx, c, f);
    if (!leaf) return [];
    const out = leaf.factors.filter((k) => FACTOR_SECTIONS.has(k)) as SectionKey[];
    if (hasCapability(ctx.catalogue, ctx.document.operatingNorm, "duty_cycle")) out.push("pi_W");
    if (specModeInput(ctx, c)) out.push("modes");
    return out;
}

function gaps(ctx: AdapterContext, c: ReliabilityComponent, f: SpecForm): Gap[] {
    const out: Gap[] = [];
    const add = (field: string, label: string, section: SectionKey | null, step: Gap["step"] = "operating") =>
        out.push({ field, label, step, section });
    const q = c.request ?? {};
    if (q.source_kind) {
        if (numOrNull(f.k) === null) add("k", "k — acceleration factor", "k");
        if (numOrNull(q.lambda_ref as Num | undefined) === null) add("lambda_ref", "λ_ref (FIT)", null, "base");
        return out;
    }
    const leaf = specLeaf(ctx, c, f);
    if (!leaf) {
        add("component", pickOperating(ctx) ? `${ctx.document.operatingNorm} part type` : "Component type",
            null, pickOperating(ctx) ? "operating" : "base");
        return out;
    }
    // Under a Custom base, λ_ref is typed in the Base step: a blank must never
    // silently become 0 FIT (feature 6, I2).
    if (!hasVocabulary(ctx.catalogue, ctx.document.baseNorm) && numOrNull(q.lambda_ref as Num | undefined) === null) {
        add("lambda_ref", "λ_ref (FIT)", null, "base");
    }
    for (const spec of leaf.inputs) {
        if (spec.key === "theta_op" && numOrNull(f.theta) === null) add("theta", spec.label, "pi_T");
        if (spec.key === "u_op_over_u_max") {
            if (f.uMode === "ratio") {
                if (numOrNull(f.ratio) === null) add("ratio", "U / U_max", "pi_U");
            } else {
                if (numOrNull(f.uOp) === null) add("uOp", "U_op (V)", "pi_U");
                const uMax = numOrNull(f.uMax);
                if (uMax === null || uMax <= 0) add("uMax", "U_max (V) > 0", "pi_U");
            }
        }
        if (spec.key === "u_op" && numOrNull(f.u) === null) add("u", spec.label, "pi_U");
        if (spec.key === "quality_grade" && !f.quality) add("quality", spec.label, "pi_Q");
        if (spec.key === "drift_sensitive" && !f.drift) add("drift", spec.label, "pi_D");
    }
    if (f.intermittent) {
        const w = numOrNull(f.w);
        if (w === null || w < 0 || w > 1) add("w", "W between 0 and 1", "pi_W");
        if (leaf.factors.includes("pi_T") && numOrNull(f.theta0) === null) add("theta0", "θ₀ (°C)", "pi_W");
    }
    const mi = specModeInput(ctx, c);
    if (mi && (f.modeInput[mi] === undefined || f.modeInput[mi] === null)) {
        add(`modeInput.${mi}`, mi.replace(/_/g, " "), "modes");
    }
    return out;
}

function build(ctx: AdapterContext, c: ReliabilityComponent, f: SpecForm): FailureRateRequest | null {
    if (gaps(ctx, c, f).length > 0) return null;
    const q = c.request ?? {};
    const common = {
        base_norm: ctx.document.baseNorm,
        operating_norm: ctx.document.operatingNorm,
        modes_norm: ctx.document.modesNorm,
        // A data-book base looks λ_ref up from base_component and ignores this;
        // under a Custom base gaps() has already required it.
        lambda_ref: numOrNull(q.lambda_ref as Num | undefined) ?? 0,
        base_component: (q.base_component as BaseComponentType | undefined) ?? undefined,
        component: (q.component as ComponentType | undefined) ?? undefined,
        element_count: (q.element_count as number | null | undefined) ?? null,
        lambda_die: (q.lambda_die as number | null | undefined) ?? null,
        lambda_package: (q.lambda_package as number | null | undefined) ?? null,
        source_kind: (q.source_kind as "voltage" | "current" | null | undefined) ?? null,
    };
    if (q.source_kind) return { ...common, manual_source: { k: numOrNull(f.k) as number } };
    const leaf = specLeaf(ctx, c, f) as OperatingTaxonomySubtype;
    const theta = numOrNull(f.theta);
    let voltage: FailureRateRequest["voltage"];
    if (needsInput(leaf, "u_op")) {
        voltage = { u_op: numOrNull(f.u) };
    } else if (needsInput(leaf, "u_op_over_u_max")) {
        voltage = f.uMode === "split"
            ? { u_op: numOrNull(f.uOp), u_rat: numOrNull(f.uMax) }
            : { u_op_over_u_rat: numOrNull(f.ratio) };
    }
    const mi = specModeInput(ctx, c);
    return {
        ...common,
        operating_component: specOperatingComponent(ctx, c, f),
        theta_op: theta !== null ? { method: "direct", theta_op: theta } : undefined,
        theta_ref: { method: "table" },
        ...(voltage ? { voltage } : {}),
        quality_grade: f.quality,
        drift_sensitive: f.drift === null ? null : f.drift === "yes",
        duty_cycle: f.intermittent ? { w: numOrNull(f.w) as number, theta_0: numOrNull(f.theta0) } : null,
        rated_junction_temp: numOrNull(f.rated),
        failure_mode: mi ? f.modeInput : (q.failure_mode as FailureModeInput | undefined),
    };
}

function lambdaRef(ctx: AdapterContext, c: ReliabilityComponent): number | null {
    const q = c.request ?? {};
    if (q.source_kind || !hasVocabulary(ctx.catalogue, ctx.document.baseNorm)) {
        return numOrNull(q.lambda_ref as Num | undefined);
    }
    const leaf = findBaseSubtype(ctx.baseTaxonomy, (q.base_component as BaseComponentType | undefined) ?? null);
    if (!leaf || leaf.lambda_base === null) return null;
    const n = leaf.per_element ? numOrNull(q.element_count as Num | undefined) : 1;
    return n === null ? null : leaf.lambda_base * n;
}

function partType(ctx: AdapterContext, c: ReliabilityComponent, f: SpecForm): string | null {
    if (c.request?.source_kind) return c.request.source_kind === "current" ? "Current source" : "Voltage source";
    return specLeaf(ctx, c, f)?.label ?? null;
}

function modelTriple(ctx: AdapterContext, c: ReliabilityComponent, f: SpecForm): ComponentType | null {
    return c.request?.source_kind ? null : specOperatingComponent(ctx, c, f);
}

function cells(ctx: AdapterContext, c: ReliabilityComponent, f: SpecForm): Partial<Record<CellKey, Cell>> {
    const out: Partial<Record<CellKey, Cell>> = {};
    if (c.request?.source_kind) return out;
    const leaf = specLeaf(ctx, c, f);
    if (!leaf) return out;
    for (const i of leaf.inputs) {
        if (i.key === "theta_op") out.theta = { key: "theta", value: f.theta };
        if (i.key === "u_op") out.u = { key: "u", value: f.u };
        if (i.key === "u_op_over_u_max" && f.uMode === "ratio") out.ratio = { key: "ratio", value: f.ratio };
        if (i.key === "quality_grade") out.grade = { key: "grade", value: f.quality, options: ["LL", "GP"] };
        if (i.key === "drift_sensitive") out.drift = { key: "drift", value: f.drift, options: ["no", "yes"] };
    }
    return out;
}

function setCell(_ctx: AdapterContext, _c: ReliabilityComponent, f: SpecForm, key: CellKey, value: Num | null): SpecForm {
    switch (key) {
        case "theta": return { ...f, theta: value ?? "" };
        case "u": return { ...f, u: value ?? "" };
        case "ratio": return { ...f, ratio: value ?? "" };
        case "grade": return { ...f, quality: value === "LL" || value === "GP" ? value : null };
        case "drift": return { ...f, drift: value === "no" || value === "yes" ? value : null };
    }
}

function summary(ctx: AdapterContext, c: ReliabilityComponent, f: SpecForm) {
    const leaf = specLeaf(ctx, c, f);
    if (leaf && needsInput(leaf, "u_op_over_u_max") && f.uMode === "split") {
        return { theta: null, voltage: `${numOrNull(f.uOp) ?? "?"} V / ${numOrNull(f.uMax) ?? "?"} V` };
    }
    return { theta: null, voltage: null };
}

export const specAdapter: Adapter<SpecForm> = {
    kind: "spec",
    init,
    sync: (_ctx, _c, f) => f,
    sections, gaps, build,
    lambdaRef: (ctx, c) => lambdaRef(ctx, c),
    partType, modelTriple, cells, setCell, summary,
};
```

- [ ] **Step 4: Run the tests, the type check and lint**

Run: `npm run test:unit`. Expected: all pass (5 + 13).
Run: `npx tsc --noEmit; echo $?`. Expected: `0`.
Run: `npx eslint lib/acceleration`. Expected: no errors.

- [ ] **Step 5: Commit**

```bash
git add lib/acceleration package.json
git commit -q -F - <<'EOF'
Lift the SN 29500 acceleration logic into a pure, tested adapter

Gaps are tagged with the accordion they belong to; voltage entry is per
component (U/U_max, or U_op + U_max with the ratio derived by the server).

Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>
EOF
```

---

### Task 7: The IEC 61709 adapter (and Custom operating and sources), lifted from `Phase2Operating.tsx`

**Files:**
- Create: `lib/acceleration/iecAdapter.ts`
- Test: `lib/acceleration/iecAdapter.test.ts`

**Interfaces:**
- Consumes: the Task 5 types and helpers; `hasVocabulary`, `modesSplits`; `findBaseSubtype`, `needsUserBaseRate`.
- Produces:
  - `IecForm`;
  - `iecAdapter: Adapter<IecForm>`;
  - `iecFamily(ctx, c)`, `iecTableThetaRef(ctx, c)`, `iecModeInput(ctx, c)`, `iecThetaOpMethods(ctx, c)`, `iecThetaRefMethods(ctx, c)`, `iecLambdaRef(ctx, c)`;
  - `NO_MODEL_CLAUSE`, `THETA_OP_METHOD_LABEL`.
  - Task 10 uses these.

- [ ] **Step 1: Write the failing tests** — `lib/acceleration/iecAdapter.test.ts`

```ts
import { test } from "node:test";
import assert from "node:assert/strict";
import { iecAdapter } from "./iecAdapter";
import { BASE_TAX, CATALOGUE, TAX, comp, doc, triples } from "./fixtures";
import type { AdapterContext } from "./types";

const ctx: AdapterContext = {
    document: doc("Custom", "IEC61709", "Custom"), catalogue: CATALOGUE,
    taxonomy: TAX, baseTaxonomy: null, opTax: null,
};

test("a resistor needs θ_op in the temperature accordion", () => {
    const c = comp({ component: triples.RES, lambda_ref: 0.4 });
    const f = iecAdapter.init(ctx, c);
    assert.deepEqual(iecAdapter.sections(ctx, c, f), ["pi_T"]);
    assert.deepEqual(iecAdapter.gaps(ctx, c, f).map((g) => [g.field, g.section]), [["thetaOpDirect", "pi_T"]]);
    const req = iecAdapter.build(ctx, c, { ...f, thetaOpDirect: 37.6 })!;
    assert.deepEqual(req.theta_op, { method: "direct", theta_op: 37.6 });
    assert.deepEqual(req.theta_ref, { method: "table" });
    assert.equal(req.lambda_ref, 0.4);
    assert.deepEqual(req.component, triples.RES);
});

test("a capacitor's BOM voltage pre-fills U_rat; split sends both voltages", () => {
    const c = comp({ component: triples.CAP, lambda_ref: 2, bom_description: "Film capacitor MKT 63V" });
    const f = iecAdapter.init(ctx, c);
    assert.equal(f.uMode, "split");
    assert.equal(f.uRat, 63);
    assert.equal(f.uRatFromBom, true);
    assert.ok(iecAdapter.gaps(ctx, c, f).some((g) => g.field === "uOp" && g.section === "pi_U"));
    const req = iecAdapter.build(ctx, c, { ...f, thetaOpDirect: 70, uOp: 37.8 })!;
    assert.deepEqual(req.voltage, { u_op: 37.8, u_rat: 63 });
});

test("U_rat of 0 in split mode is a gap", () => {
    const c = comp({ component: triples.CAP, lambda_ref: 2 });
    const f = { ...iecAdapter.init(ctx, c), uMode: "split" as const, thetaOpDirect: 70, uOp: 10, uRat: 0 };
    assert.deepEqual(iecAdapter.gaps(ctx, c, f).map((g) => g.label), ["U_rat (V) > 0"]);
});

test("CMOS logic sends the absolute supply voltage", () => {
    const c = comp({ component: triples.CMOS, lambda_ref: 5 });
    const f = { ...iecAdapter.init(ctx, c), thetaOpDirect: 60, uOp: 3.3 };
    assert.deepEqual(iecAdapter.build(ctx, c, f)!.voltage, { u_op: 3.3 });
});

test("a relay's inputs split across π_T, π_ES and π_S", () => {
    const c = comp({ component: triples.RELAY, lambda_ref: 10 });
    const f = iecAdapter.init(ctx, c);
    assert.deepEqual(iecAdapter.sections(ctx, c, f), ["pi_T", "pi_ES", "pi_S"]);
    const bySection = Object.fromEntries(
        ["pi_T", "pi_ES", "pi_S"].map((s) => [s, iecAdapter.gaps(ctx, c, f).filter((g) => g.section === s).map((g) => g.field)]));
    assert.deepEqual(bySection, { pi_T: ["thetaOpDirect"], pi_ES: ["relayURat", "relayIRat"], pi_S: ["relayS", "relaySRef"] });
});

test("a lamp needs both voltages", () => {
    const c = comp({ component: triples.LAMP, lambda_ref: 1 });
    const f = { ...iecAdapter.init(ctx, c), thetaOpDirect: 40 };
    assert.deepEqual(iecAdapter.sections(ctx, c, f), ["pi_T", "pi_U"]);
    assert.deepEqual(iecAdapter.gaps(ctx, c, f).map((g) => g.field), ["uOp", "uRat"]);
});

test("Custom operating asks only for λ_op", () => {
    const cctx = { ...ctx, document: doc("Custom", "Custom", "Custom") };
    const c = comp({ lambda_ref: 1 });
    const f = iecAdapter.init(cctx, c);
    assert.deepEqual(iecAdapter.sections(cctx, c, f), ["lambda_op"]);
    const req = iecAdapter.build(cctx, c, { ...f, customLambdaOp: 3 })!;
    assert.deepEqual(req.custom_operating, { lambda_op: 3, factors: {}, note: null });
});

test("a source needs only k", () => {
    const c = comp({ source_kind: "current", lambda_ref: 2 });
    const f = iecAdapter.init(ctx, c);
    assert.deepEqual(iecAdapter.sections(ctx, c, f), ["k"]);
    assert.deepEqual(iecAdapter.build(ctx, c, { ...f, k: 3 })!.manual_source, { k: 3 });
});

test("a recompute carries forward the stored Base/SN fields (full replace)", () => {
    const bctx: AdapterContext = { ...ctx, document: doc("IEC62380", "IEC61709", "Custom"), baseTaxonomy: BASE_TAX };
    const c = comp({ base_component: triples.B62380, component: triples.RES, element_count: 4,
                     quality_grade: "GP", drift_sensitive: true,
                     theta_op: { method: "direct", theta_op: 50 } });
    const req = iecAdapter.build(bctx, c, iecAdapter.init(bctx, c))!;
    assert.deepEqual(req.base_component, triples.B62380);
    assert.equal(req.element_count, 4);
    assert.equal(req.quality_grade, "GP");
    assert.equal(req.drift_sensitive, true);
    assert.equal(req.lambda_ref, 0.4);
});

test("cells: a direct θ_op and a ratio voltage are inline-editable", () => {
    const c = comp({ component: triples.CAP, lambda_ref: 2 });
    const f = { ...iecAdapter.init(ctx, c), uMode: "ratio" as const };
    assert.deepEqual(Object.keys(iecAdapter.cells(ctx, c, f)).sort(), ["ratio", "theta"]);
    // A capacitor offers Direct and θ_amb + ΔT; a non-direct method is not inline.
    const deltaT = { ...f, thetaOpMethod: "delta_t" as const };
    assert.deepEqual(Object.keys(iecAdapter.cells(ctx, c, deltaT)), ["ratio"]);
    assert.equal(iecAdapter.summary(ctx, c, deltaT).theta, "θ_amb + ΔT");
});
```

- [ ] **Step 2: Run them to verify they fail**

Run: `npm run test:unit`. Expected: FAIL, `Cannot find module './iecAdapter'`.

- [ ] **Step 3: Create `lib/acceleration/iecAdapter.ts`**

```ts
// lib/acceleration/iecAdapter.ts
/**
 * Acceleration-step logic for IEC 61709 operating documents -- and for Custom
 * operating (λ_op entered directly) and independent sources (λ_ref × k) --
 * lifted from Phase2Operating.tsx (feature 7, D9) and made pure.
 *
 * FINALIZES VIA `request`, WHICH REPLACES the stored request, so build() carries
 * forward every field the Base and Mapping steps persisted: base_component, the
 * IC λ terms, element_count, quality_grade, drift_sensitive, source_kind and the
 * mapped component. Each was, at some point, silently dropped by this step and
 * only noticed as a 422 or as a row that changed type after being computed.
 */
import type {
    BaseComponentType, ComponentType, CustomOperatingInput, FailureRateRequest,
    ReliabilityComponent, TaxonomySubtype, ThetaOpInput, ThetaRefInput,
} from "@/types/reliabilityStandards";
import { findBaseSubtype, needsUserBaseRate } from "@/types/reliabilityStandards";
import { hasVocabulary, modesSplits } from "@/lib/standards/catalogue";
import { type Num, numOrNull } from "./num";
import { bomDescription, parseRatedVoltage } from "./suggestions";
import type { Adapter, AdapterContext, Cell, CellKey, Gap, SectionKey } from "./types";

type VoltageKind = TaxonomySubtype["voltage"];
export type ThetaOpMethod = "direct" | "computed" | "delta_t" | "resistor_computed";
export type ThetaRefMethod = "table" | "custom" | "inductor_ref";
type Load = "resistive" | "capacitive" | "inductive";

export interface IecForm {
    thetaOpMethod: ThetaOpMethod;
    thetaOpDirect: Num; thetaAmb: Num; pOp: Num; rThAmb: Num; deltaT: Num; thetaMax: Num; pRat: Num;
    thetaRefMethod: ThetaRefMethod;
    refAmbient: Num; pRef: Num; refRThAmb: Num; indPRat: Num; indRTh: Num;
    voltageMode: VoltageKind;
    currentMode: "none" | "ratio_led";
    /** Per-component voltage entry for the ratio kinds (D3). */
    uMode: "ratio" | "split";
    uOp: Num; uRatio: Num; uRat: Num;
    /** U_rat was pre-filled from the BOM description and not edited since. */
    uRatFromBom: boolean;
    iRatio: Num; ratedTemp: Num;
    relayURat: Num; relayIRat: Num; relayLoad: Load; relayCurrentType: "dc" | "ac";
    relayAuCoating: boolean; relayTungsten: boolean; relayS: Num; relaySRef: Num;
    relayConstruction: "plastic" | "metal_glass_ceramic";
    switchURat: Num; switchIRat: Num; switchLoad: Load; switchCurrentType: "dc" | "ac"; switchAuCoating: boolean;
    customLambdaOp: Num; customNote: string; customFactors: { key: string; value: Num }[];
    k: Num;
    packageType: "window" | "fibre" | ""; ceramicClass: "class1" | "class2_3" | "";
    nominalVoltage: Num; material: "si" | "gaas" | "";
}

/** Families with no stress model (IEC 61709 §12.2–15.2): λ_op = λ_ref. */
export const NO_MODEL_CLAUSE: Record<string, string> = {
    microwave: "12.2", other_passive: "13.2", electrical_connection: "14.2", connector: "15.2",
};

export const THETA_OP_METHOD_LABEL: Record<ThetaOpMethod, string> = {
    direct: "Direct (I know θ_op)",
    computed: "Computed (θ_amb, P, R_th)",
    delta_t: "θ_amb + ΔT",
    resistor_computed: "Computed (θ_amb, P, θ_max)",
};

const RATIO_KINDS: VoltageKind[] = ["ratio", "ratio_transistor", "ratio_cap"];
const isCustom = (ctx: AdapterContext) => ctx.document.operatingNorm === "Custom";
const isDataBookBase = (ctx: AdapterContext) => hasVocabulary(ctx.catalogue, ctx.document.baseNorm);

type Rec = Record<string, unknown>;
const obj = (v: unknown): Rec => (v && typeof v === "object" ? (v as Rec) : {});
const numField = (r: Rec, k: string): Num => (typeof r[k] === "number" ? (r[k] as number) : "");

function subtypeOf(ctx: AdapterContext, c: ReliabilityComponent): TaxonomySubtype | null {
    const p = c.request?.component as ComponentType | undefined;
    if (!ctx.taxonomy || !p) return null;
    return ctx.taxonomy.classes.find((x) => x.component_class === p.component_class)
        ?.technologies.find((x) => x.technology === p.technology)
        ?.subtypes.find((x) => x.subtype === p.subtype) ?? null;
}

export function iecFamily(ctx: AdapterContext, c: ReliabilityComponent): string | null {
    const p = c.request?.component as ComponentType | undefined;
    if (!ctx.taxonomy || !p) return null;
    return ctx.taxonomy.classes.find((x) => x.component_class === p.component_class)?.family ?? null;
}

const voltageReq = (ctx: AdapterContext, c: ReliabilityComponent): VoltageKind => subtypeOf(ctx, c)?.voltage ?? "none";
const currentReq = (ctx: AdapterContext, c: ReliabilityComponent) => subtypeOf(ctx, c)?.current ?? "none";
const modesTabulated = (ctx: AdapterContext, c: ReliabilityComponent) => subtypeOf(ctx, c)?.modes_tabulated ?? false;

/** Table-default θ_ref (°C): undefined = type not found, null = no default. */
export function iecTableThetaRef(ctx: AdapterContext, c: ReliabilityComponent): number | null | undefined {
    const s = subtypeOf(ctx, c);
    return s === null ? undefined : s.theta_ref ?? null;
}

export function iecModeInput(ctx: AdapterContext, c: ReliabilityComponent) {
    return subtypeOf(ctx, c)?.mode_input ?? null;
}

export function iecThetaOpMethods(ctx: AdapterContext, c: ReliabilityComponent): ThetaOpMethod[] {
    const fam = iecFamily(ctx, c);
    if (fam === "capacitor" || fam === "inductor") return ["direct", "delta_t"];
    if (fam === "resistor") return ["direct", "resistor_computed"];
    if (fam && fam in NO_MODEL_CLAUSE) return ["direct"];
    return ["direct", "computed"];
}

export function iecThetaRefMethods(ctx: AdapterContext, c: ReliabilityComponent): ThetaRefMethod[] {
    const fam = iecFamily(ctx, c);
    if (fam === "inductor") return ["table", "inductor_ref"];
    if (fam && fam in NO_MODEL_CLAUSE) return ["table"];
    return ["table", "custom"];
}

/** λ_ref the row is computed with. Under a data-book base it is read from the
 *  base taxonomy (the table is the single source of truth); otherwise stored. */
export function iecLambdaRef(ctx: AdapterContext, c: ReliabilityComponent): number | null {
    const q = c.request ?? {};
    if (isDataBookBase(ctx) && !q.source_kind) {
        const leaf = findBaseSubtype(ctx.baseTaxonomy, (q.base_component as BaseComponentType | undefined) ?? null);
        if (!leaf) return null;
        if (needsUserBaseRate(leaf)) {
            return typeof q.lambda_die === "number" && typeof q.lambda_package === "number"
                ? q.lambda_die + q.lambda_package : null;
        }
        if (leaf.lambda_base === null) return null;
        const per = leaf.per_element && typeof q.element_count === "number" ? q.element_count : 1;
        return leaf.lambda_base * per;
    }
    return typeof q.lambda_ref === "number" ? q.lambda_ref : null;
}

function init(_ctx: AdapterContext, c: ReliabilityComponent): IecForm {
    const r = c.request ?? {};
    const top = obj(r.theta_op), tref = obj(r.theta_ref), volt = obj(r.voltage);
    const custom = obj(r.custom_operating), relay = obj(r.relay), sw = obj(r.switch);
    const cur = obj(r.current), fm = obj(r.failure_mode), ms = obj(r.manual_source);
    const m = top.method;
    const derived = m === "computed" || m === "delta_t" || m === "resistor_computed";
    const hasVoltage = r.voltage !== undefined && r.voltage !== null;
    const split = typeof volt.u_op === "number" && typeof volt.u_rat === "number";
    const bomURat = hasVoltage ? null : parseRatedVoltage(bomDescription(c));
    return {
        thetaOpMethod: derived ? (m as ThetaOpMethod) : "direct",
        thetaOpDirect: m === "direct" ? numField(top, "theta_op") : "",
        thetaAmb: derived ? numField(top, "theta_amb") : "",
        pOp: m === "computed" || m === "resistor_computed" ? numField(top, "p_op") : "",
        rThAmb: m === "computed" ? numField(top, "r_th_amb") : "",
        deltaT: m === "delta_t" ? numField(top, "delta_t") : "",
        thetaMax: m === "resistor_computed" ? numField(top, "theta_max") : "",
        pRat: m === "resistor_computed" ? numField(top, "p_rat") : "",
        thetaRefMethod: tref.method === "custom" ? "custom" : tref.method === "inductor_ref" ? "inductor_ref" : "table",
        refAmbient: tref.method === "custom" ? numField(tref, "ref_ambient") : 40,
        pRef: tref.method === "custom" ? numField(tref, "p_ref") : "",
        refRThAmb: tref.method === "custom" ? numField(tref, "r_th_amb") : "",
        indPRat: tref.method === "inductor_ref" ? numField(tref, "p_rat") : "",
        indRTh: tref.method === "inductor_ref" ? numField(tref, "r_th_amb") : "",
        voltageMode: typeof volt.u_op === "number" && !split ? "absolute"
            : typeof volt.u_op_over_u_rat === "number" || split ? "ratio" : "none",
        currentMode: typeof cur.i_op_over_i_rat === "number" ? "ratio_led" : "none",
        uMode: split || (typeof volt.u_op_over_u_rat !== "number" && bomURat !== null) ? "split" : "ratio",
        uOp: numField(volt, "u_op"),
        uRatio: numField(volt, "u_op_over_u_rat"),
        uRat: typeof volt.u_rat === "number" ? volt.u_rat : bomURat ?? "",
        uRatFromBom: !hasVoltage && bomURat !== null,
        iRatio: numField(cur, "i_op_over_i_rat"),
        ratedTemp: typeof r.rated_junction_temp === "number" ? r.rated_junction_temp : "",
        relayURat: numField(relay, "u_rat"), relayIRat: numField(relay, "i_rat"),
        relayLoad: (relay.load_type as Load | undefined) ?? "resistive",
        relayCurrentType: (relay.current_type as "dc" | "ac" | undefined) ?? "dc",
        relayAuCoating: relay.au_coating === true, relayTungsten: relay.tungsten_pre_contact === true,
        relayS: numField(relay, "s"), relaySRef: numField(relay, "s_ref"),
        relayConstruction: (relay.supporting_construction as IecForm["relayConstruction"] | undefined) ?? "plastic",
        switchURat: numField(sw, "u_rat"), switchIRat: numField(sw, "i_rat"),
        switchLoad: (sw.load_type as Load | undefined) ?? "resistive",
        switchCurrentType: (sw.current_type as "dc" | "ac" | undefined) ?? "dc",
        switchAuCoating: sw.au_coating === true,
        customLambdaOp: numField(custom, "lambda_op"),
        customNote: typeof custom.note === "string" ? custom.note : "",
        customFactors: Object.entries(obj(custom.factors)).map(([key, value]) =>
            ({ key, value: typeof value === "number" ? value : "" })),
        k: numField(ms, "k"),
        packageType: (fm.package_type as IecForm["packageType"] | undefined) ?? "",
        ceramicClass: (fm.ceramic_class as IecForm["ceramicClass"] | undefined) ?? "",
        nominalVoltage: numField(fm, "nominal_voltage_v"),
        material: (fm.material as IecForm["material"] | undefined) ?? "",
    };
}

/** Reconcile the form with the part's taxonomy: voltage/current kinds, and an
 *  out-of-family θ method (a stored "computed" on a capacitor) back to default. */
function sync(ctx: AdapterContext, c: ReliabilityComponent, f: IecForm): IecForm {
    if (c.request?.source_kind || isCustom(ctx)) return f;
    const voltageMode = voltageReq(ctx, c), currentMode = currentReq(ctx, c);
    const thetaOpMethod = iecThetaOpMethods(ctx, c).includes(f.thetaOpMethod) ? f.thetaOpMethod : "direct";
    const thetaRefMethod = iecThetaRefMethods(ctx, c).includes(f.thetaRefMethod) ? f.thetaRefMethod : "table";
    if (f.voltageMode === voltageMode && f.currentMode === currentMode
        && f.thetaOpMethod === thetaOpMethod && f.thetaRefMethod === thetaRefMethod) return f;
    return { ...f, voltageMode, currentMode, thetaOpMethod, thetaRefMethod };
}

function sections(ctx: AdapterContext, c: ReliabilityComponent): SectionKey[] {
    if (c.request?.source_kind) return ["k"];
    if (isCustom(ctx)) return ["lambda_op"];
    const fam = iecFamily(ctx, c);
    if (!fam) return [];
    const out: SectionKey[] = ["pi_T"];
    if (fam === "lamp" || voltageReq(ctx, c) !== "none") out.push("pi_U");
    if (currentReq(ctx, c) === "ratio_led") out.push("pi_I");
    if (fam === "relay") out.push("pi_ES", "pi_S");
    if (fam === "switch") out.push("pi_ES");
    if (modesSplits(ctx.catalogue, ctx.document.modesNorm) && modesTabulated(ctx, c) && iecModeInput(ctx, c)) {
        out.push("modes");
    }
    return out;
}

function gaps(ctx: AdapterContext, c: ReliabilityComponent, f0: IecForm): Gap[] {
    const f = sync(ctx, c, f0);
    const out: Gap[] = [];
    const need = (field: string, label: string, section: SectionKey | null, step: Gap["step"] = "operating") =>
        out.push({ field, label, step, section });
    const needNum = (v: Num, field: string, label: string, section: SectionKey) => {
        if (numOrNull(v) === null) need(field, label, section);
    };
    const needPositive = (v: Num, field: string, label: string, section: SectionKey) => {
        const n = numOrNull(v);
        if (n === null || n <= 0) need(field, label, section);
    };
    const q = c.request ?? {};
    const sourceKind = q.source_kind as string | undefined;

    // BASE axis. A source is exempt: IEC 62380 has no source row.
    if (isDataBookBase(ctx) && !sourceKind) {
        const leaf = findBaseSubtype(ctx.baseTaxonomy, (q.base_component as BaseComponentType | undefined) ?? null);
        if (ctx.baseTaxonomy === null) {
            need("base", `The ${ctx.document.baseNorm} taxonomy has not loaded — reload the page`, null, "base");
        } else if (!leaf) {
            need("base", `${ctx.document.baseNorm} component type`, null, "base");
        } else if (needsUserBaseRate(leaf)) {
            if (typeof q.lambda_die !== "number") need("base", "λ_die (FIT)", null, "base");
            if (typeof q.lambda_package !== "number") need("base", "λ_package (FIT)", null, "base");
        }
    }
    if (sourceKind) {
        needNum(f.k, "k", "k — acceleration factor", "k");
        if (typeof q.lambda_ref !== "number") need("base", "λ_ref (FIT)", null, "base");
        return out;
    }
    if (isCustom(ctx)) {
        needNum(f.customLambdaOp, "customLambdaOp", "λ_op (FIT)", "lambda_op");
        return out;
    }
    const p = q.component as ComponentType | undefined;
    if (!p?.component_class || !p?.technology || !p?.subtype) {
        need("base", "Component type (class / technology / subtype)", null, "base");
    }
    if (!isDataBookBase(ctx) && typeof q.lambda_ref !== "number") need("base", "λ_ref (FIT)", null, "base");

    const fam = iecFamily(ctx, c);
    if (f.thetaOpMethod === "direct") {
        needNum(f.thetaOpDirect, "thetaOpDirect", fam === "relay" ? "θ_amb (°C)" : "θ_op (°C)", "pi_T");
    } else if (f.thetaOpMethod === "computed") {
        needNum(f.thetaAmb, "thetaAmb", "θ_amb (°C)", "pi_T");
        needNum(f.pOp, "pOp", "P_op (W)", "pi_T");
        needNum(f.rThAmb, "rThAmb", "R_th,amb (K/W)", "pi_T");
    } else if (f.thetaOpMethod === "delta_t") {
        needNum(f.thetaAmb, "thetaAmb", "θ_amb (°C)", "pi_T");
        needNum(f.deltaT, "deltaT", "ΔT (°C)", "pi_T");
    } else {
        needNum(f.thetaAmb, "thetaAmb", "θ_amb (°C)", "pi_T");
        needNum(f.thetaMax, "thetaMax", "θ_max (°C)", "pi_T");
        needNum(f.pOp, "pOp", "P_op (W)", "pi_T");
        needPositive(f.pRat, "pRat", "P_rat (W) > 0", "pi_T");
    }
    if (f.thetaRefMethod === "custom") {
        needNum(f.pRef, "pRef", "P_ref (W)", "pi_T");
        needNum(f.refRThAmb, "refRThAmb", "R_th,amb (K/W) — reference", "pi_T");
    } else if (f.thetaRefMethod === "inductor_ref") {
        needNum(f.indPRat, "indPRat", "P_rat (W)", "pi_T");
        needNum(f.indRTh, "indRTh", "R_th,amb (K/W)", "pi_T");
    }

    if (fam === "lamp") {
        needNum(f.uOp, "uOp", "U_op (V)", "pi_U");
        needPositive(f.uRat, "uRat", "U_rat (V) > 0", "pi_U");
    } else if (f.voltageMode === "absolute") {
        needNum(f.uOp, "uOp", "U_op (V)", "pi_U");
    } else if (RATIO_KINDS.includes(f.voltageMode)) {
        if (f.uMode === "split") {
            needNum(f.uOp, "uOp", "U_op (V)", "pi_U");
            needPositive(f.uRat, "uRat", "U_rat (V) > 0", "pi_U");
        } else {
            needNum(f.uRatio, "uRatio", "U_op / U_rat", "pi_U");
        }
    }
    if (f.currentMode === "ratio_led") needNum(f.iRatio, "iRatio", "I_op / I_rat", "pi_I");
    if (fam === "relay") {
        needNum(f.relayURat, "relayURat", "U_rat (V)", "pi_ES");
        needNum(f.relayIRat, "relayIRat", "I_rat (A)", "pi_ES");
        needNum(f.relayS, "relayS", "S (cycles/h)", "pi_S");
        needPositive(f.relaySRef, "relaySRef", "S_ref (cycles/h) > 0", "pi_S");
    }
    if (fam === "switch" && (p?.technology === "light_current" || p?.technology === "higher_load")) {
        needNum(f.switchURat, "switchURat", "U_rat (V)", "pi_ES");
        needNum(f.switchIRat, "switchIRat", "I_rat (A)", "pi_ES");
    }
    if (modesSplits(ctx.catalogue, ctx.document.modesNorm) && modesTabulated(ctx, c)) {
        const mi = iecModeInput(ctx, c);
        if (mi === "package_type" && !f.packageType) need("packageType", "Package type (window / fibre)", "modes");
        else if (mi === "ceramic_class" && !f.ceramicClass) need("ceramicClass", "Ceramic dielectric class", "modes");
        else if (mi === "nominal_voltage_v" && numOrNull(f.nominalVoltage) === null) need("nominalVoltage", "Nominal voltage (V)", "modes");
        else if (mi === "material" && !f.material) need("material", "Semiconductor material (Si / GaAs)", "modes");
    }
    return out;
}

function build(ctx: AdapterContext, c: ReliabilityComponent, f0: IecForm): FailureRateRequest | null {
    const f = sync(ctx, c, f0);
    if (gaps(ctx, c, f).length > 0) return null;
    // Safe only because gaps() passed: every value read through n() is present.
    const n = (v: Num): number => numOrNull(v) as number;
    const q = c.request ?? {};
    const norms = {
        base_norm: ctx.document.baseNorm,
        operating_norm: ctx.document.operatingNorm,
        modes_norm: ctx.document.modesNorm,
        ...(q.base_component ? { base_component: q.base_component as BaseComponentType } : {}),
        ...(typeof q.lambda_die === "number" ? { lambda_die: q.lambda_die } : {}),
        ...(typeof q.lambda_package === "number" ? { lambda_package: q.lambda_package } : {}),
        ...(typeof q.element_count === "number" ? { element_count: q.element_count } : {}),
        ...(typeof q.drift_sensitive === "boolean" ? { drift_sensitive: q.drift_sensitive } : {}),
        ...(q.quality_grade === "LL" || q.quality_grade === "GP" ? { quality_grade: q.quality_grade } : {}),
        ...(q.source_kind === "voltage" || q.source_kind === "current" ? { source_kind: q.source_kind } : {}),
    };
    const lambdaRef = iecLambdaRef(ctx, c);
    if (q.source_kind) {
        return { ...norms, lambda_ref: lambdaRef as number, manual_source: { k: n(f.k) } };
    }
    if (isCustom(ctx)) {
        const factors: Record<string, number> = {};
        for (const row of f.customFactors) {
            const v = numOrNull(row.value);
            if (row.key.trim() && v !== null) factors[row.key.trim()] = v;
        }
        const custom_operating: CustomOperatingInput = {
            lambda_op: n(f.customLambdaOp), factors, note: f.customNote.trim() || null,
        };
        const mapped = q.component as ComponentType | undefined;
        // λ_ref is only RECORDED under Custom operating (λ_op is given), so 0 is
        // safe here -- the one place it is.
        return { ...norms, ...(mapped?.component_class ? { component: mapped } : {}),
                 lambda_ref: lambdaRef ?? 0, custom_operating };
    }
    const p = q.component as ComponentType;
    const theta_op: ThetaOpInput =
        f.thetaOpMethod === "direct" ? { method: "direct", theta_op: n(f.thetaOpDirect) }
        : f.thetaOpMethod === "delta_t" ? { method: "delta_t", theta_amb: n(f.thetaAmb), delta_t: n(f.deltaT) }
        : f.thetaOpMethod === "resistor_computed"
            ? { method: "resistor_computed", theta_amb: n(f.thetaAmb), theta_max: n(f.thetaMax), p_op: n(f.pOp), p_rat: n(f.pRat) }
        : { method: "computed", theta_amb: n(f.thetaAmb), p_op: n(f.pOp), r_th_amb: n(f.rThAmb) };
    const theta_ref: ThetaRefInput =
        f.thetaRefMethod === "table" ? { method: "table" }
        : f.thetaRefMethod === "inductor_ref" ? { method: "inductor_ref", p_rat: n(f.indPRat), r_th_amb: n(f.indRTh) }
        // ref_ambient is pre-filled 40 and the backend's documented default is 40.
        : { method: "custom", ref_ambient: numOrNull(f.refAmbient) ?? 40, p_ref: n(f.pRef), r_th_amb: n(f.refRThAmb) };
    const req: FailureRateRequest = {
        ...norms,
        component: { component_class: p.component_class, technology: p.technology, subtype: p.subtype },
        lambda_ref: lambdaRef as number,
        theta_op, theta_ref,
    };
    const fam = iecFamily(ctx, c);
    if (fam === "lamp") req.voltage = { u_op: n(f.uOp), u_rat: n(f.uRat) };
    else if (f.voltageMode === "absolute") req.voltage = { u_op: n(f.uOp) };
    else if (RATIO_KINDS.includes(f.voltageMode)) {
        req.voltage = f.uMode === "split" ? { u_op: n(f.uOp), u_rat: n(f.uRat) } : { u_op_over_u_rat: n(f.uRatio) };
    }
    if (f.currentMode === "ratio_led") req.current = { i_op_over_i_rat: n(f.iRatio) };
    if (fam === "relay") {
        req.relay = {
            u_rat: n(f.relayURat), i_rat: n(f.relayIRat), load_type: f.relayLoad,
            s: n(f.relayS), s_ref: n(f.relaySRef), supporting_construction: f.relayConstruction,
            ...(p.technology === "general_purpose" ? { current_type: f.relayCurrentType, au_coating: f.relayAuCoating } : {}),
            ...(p.technology === "automotive" ? { tungsten_pre_contact: f.relayTungsten } : {}),
        };
    }
    if (fam === "switch" && (p.technology === "light_current" || p.technology === "higher_load")) {
        req.switch = {
            u_rat: n(f.switchURat), i_rat: n(f.switchIRat), load_type: f.switchLoad,
            ...(p.technology === "higher_load" ? { current_type: f.switchCurrentType, au_coating: f.switchAuCoating } : {}),
        };
    }
    const rated = numOrNull(f.ratedTemp);
    if (rated !== null) req.rated_junction_temp = rated;
    // MODE-ONLY input, never defaulted (an LED with a window is 70/10/20, the
    // same LED with fibre 40/10/50).
    const mi = iecModeInput(ctx, c);
    if (mi === "package_type" && f.packageType) req.failure_mode = { package_type: f.packageType };
    else if (mi === "ceramic_class" && f.ceramicClass) req.failure_mode = { ceramic_class: f.ceramicClass };
    else if (mi === "nominal_voltage_v" && numOrNull(f.nominalVoltage) !== null) req.failure_mode = { nominal_voltage_v: n(f.nominalVoltage) };
    else if (mi === "material" && f.material) req.failure_mode = { material: f.material };
    return req;
}

function partType(ctx: AdapterContext, c: ReliabilityComponent): string | null {
    const q = c.request ?? {};
    if (q.source_kind) return q.source_kind === "current" ? "Current source" : "Voltage source";
    const p = q.component as ComponentType | undefined;
    if (!p || !ctx.taxonomy) return isCustom(ctx) ? "λ_op entered directly" : null;
    const cls = ctx.taxonomy.classes.find((x) => x.component_class === p.component_class);
    const tech = cls?.technologies.find((x) => x.technology === p.technology);
    const st = tech?.subtypes.find((x) => x.subtype === p.subtype);
    return [cls?.label, tech?.label, st?.label].filter(Boolean).join(" › ") || null;
}

function modelTriple(ctx: AdapterContext, c: ReliabilityComponent): ComponentType | null {
    if (c.request?.source_kind || isCustom(ctx)) return null;
    return (c.request?.component as ComponentType | undefined) ?? null;
}

function cells(ctx: AdapterContext, c: ReliabilityComponent, f0: IecForm): Partial<Record<CellKey, Cell>> {
    const f = sync(ctx, c, f0);
    const out: Partial<Record<CellKey, Cell>> = {};
    if (sections(ctx, c).includes("pi_T") && f.thetaOpMethod === "direct") {
        out.theta = { key: "theta", value: f.thetaOpDirect };
    }
    if (iecFamily(ctx, c) !== "lamp") {
        if (f.voltageMode === "absolute") out.u = { key: "u", value: f.uOp };
        else if (RATIO_KINDS.includes(f.voltageMode) && f.uMode === "ratio") out.ratio = { key: "ratio", value: f.uRatio };
    }
    return out;
}

function setCell(_ctx: AdapterContext, _c: ReliabilityComponent, f: IecForm, key: CellKey, value: Num | null): IecForm {
    const v = value ?? "";
    if (key === "theta") return { ...f, thetaOpDirect: v };
    if (key === "u") return { ...f, uOp: v };
    if (key === "ratio") return { ...f, uRatio: v };
    return f;
}

function summary(ctx: AdapterContext, c: ReliabilityComponent, f0: IecForm) {
    const f = sync(ctx, c, f0);
    const theta = sections(ctx, c).includes("pi_T") && f.thetaOpMethod !== "direct"
        ? THETA_OP_METHOD_LABEL[f.thetaOpMethod] : null;
    const split = iecFamily(ctx, c) === "lamp" || (RATIO_KINDS.includes(f.voltageMode) && f.uMode === "split");
    return { theta, voltage: split ? `${numOrNull(f.uOp) ?? "?"} V / ${numOrNull(f.uRat) ?? "?"} V` : null };
}

export const iecAdapter: Adapter<IecForm> = {
    kind: "iec",
    init, sync,
    sections: (ctx, c) => sections(ctx, c),
    gaps, build,
    lambdaRef: (ctx, c) => iecLambdaRef(ctx, c),
    partType: (ctx, c) => partType(ctx, c),
    modelTriple: (ctx, c) => modelTriple(ctx, c),
    cells, setCell, summary,
};
```

- [ ] **Step 4: Run the tests, the type check and lint**

Run: `npm run test:unit`. Expected: all pass (5 + 13 + 10).
Run: `npx tsc --noEmit; echo $?`. Expected: `0`.
Run: `npx eslint lib/acceleration`. Expected: no errors.

- [ ] **Step 5: Commit**

```bash
git add lib/acceleration package.json
git commit -q -F - <<'EOF'
Lift the IEC 61709 acceleration logic into a pure, tested adapter

Covers IEC 61709 families, Custom operating and sources; gaps are tagged
with their accordion, and a recompute still carries every Base-step field.

Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>
EOF
```

---

### Task 8: Section logic, bulk apply and the stale-response guard

**Files:**
- Create: `lib/acceleration/sections.ts`, `lib/acceleration/bulk.ts`, `lib/acceleration/latest.ts`
- Test: `lib/acceleration/sections.test.ts`, `lib/acceleration/bulk.test.ts`, `lib/acceleration/latest.test.ts`

**Interfaces:**
- Consumes: `SectionKey`, `SECTION_ORDER`, `Gap`, `Adapter`, `AdapterContext`, `BulkField` (Task 5), and `specAdapter` (Task 6, in tests).
- Produces:
  - `SectionMeta` and `SectionStatus`;
  - `sortSections`, `sectionMeta(key, model)`, `sectionStatus(meta, gaps, breakdown, optionalOn)`, `defaultOpenSections(keys, gaps)`, `formulaLines(key, breakdown, meta)`, `splitWarnings(warnings, present)`;
  - `RowState`, `rowState(c, gapCount, dirty)`, `shownBreakdown(c, dirty, preview)`;
  - `applyBulk(adapter, ctx, comps, forms, ids, field, value)`;
  - the `LatestGuard` class.

- [ ] **Step 1: Write the failing tests**

`lib/acceleration/sections.test.ts`:
```ts
import { test } from "node:test";
import assert from "node:assert/strict";
import type { FactorModel, FailureRateBreakdown } from "@/types/reliabilityStandards";
import {
    defaultOpenSections, formulaLines, rowState, sectionMeta, sectionStatus, shownBreakdown,
    sortSections, splitWarnings,
} from "./sections";
import { comp } from "./fixtures";

const MODEL: FactorModel = {
    component_class: "capacitor", technology: "metallized_film", subtype: "pet", found: true,
    equation: "λ_op = λ_ref · π_T · π_U · π_Q", note: null,
    factors: [
        { key: "pi_T", symbol: "π_T", title: "Temperature", subtitle: "vs θ₁ = 40 °C",
          reference: [{ label: "Reference θ₁", value: "40 °C" }], formula: "π_T = …", auto: false, optional: false },
        { key: "pi_W", symbol: "π_W", title: "Intermittent operation", subtitle: "optional",
          reference: [], formula: "π_W = …", auto: false, optional: true },
    ],
};
const NO_T: FactorModel = { ...MODEL, factors: [], note: "IEC 61709 §13.2 gives this type no stress model: λ_op = λ_ref." };
const bd = (factors: Record<string, number>, detail: Record<string, unknown> = {}) =>
    ({ lambda_op: 1, lambda_ref: 1, factors, detail, flags: [], warnings: [] } as unknown as FailureRateBreakdown);

test("sections are deduplicated and put in the canonical order", () => {
    assert.deepEqual(sortSections(["modes", "pi_Q", "pi_T", "pi_W", "pi_T"]), ["pi_T", "pi_Q", "pi_W", "modes"]);
});

test("meta comes from the factor model, with a fallback before it loads", () => {
    assert.equal(sectionMeta("pi_T", MODEL).subtitle, "vs θ₁ = 40 °C");
    assert.deepEqual(sectionMeta("pi_T", MODEL).reference, [{ label: "Reference θ₁", value: "40 °C" }]);
    assert.equal(sectionMeta("pi_U", null).title, "Voltage");
    assert.equal(sectionMeta("pi_W", null).optional, true);
});

test("a temperature the model does not use is 'recorded only'", () => {
    const m = sectionMeta("pi_T", NO_T);
    assert.equal(m.recordedOnly, true);
    assert.equal(m.title, "Temperature (recorded only)");
    assert.match(m.subtitle, /no stress model/);
});

test("status: needs, value, off, recorded, waiting", () => {
    const t = sectionMeta("pi_T", MODEL), w = sectionMeta("pi_W", MODEL);
    const gap = [{ field: "theta", label: "θ₂ (°C)", step: "operating" as const, section: "pi_T" as const }];
    assert.deepEqual(sectionStatus(t, gap, null, false), { kind: "needs", labels: ["θ₂ (°C)"] });
    assert.deepEqual(sectionStatus(t, [], bd({ pi_T: 5.229 }), false), { kind: "value", value: 5.229 });
    assert.deepEqual(sectionStatus(w, [], null, false), { kind: "off" });
    assert.deepEqual(sectionStatus(sectionMeta("pi_T", NO_T), [], null, false), { kind: "recorded" });
    assert.deepEqual(sectionStatus(t, [], null, false), { kind: "waiting" });
});

test("only the accordions that still need input start open (D1)", () => {
    const gaps = [{ field: "uOp", label: "U_op (V)", step: "operating" as const, section: "pi_U" as const },
                  { field: "base", label: "λ_ref", step: "base" as const, section: null }];
    assert.deepEqual(defaultOpenSections(["pi_T", "pi_U", "pi_Q"], gaps), ["pi_U"]);
    assert.deepEqual(defaultOpenSections(["pi_T", "pi_U"], []), []);
});

test("formula lines come from the breakdown's steps, else the model's formula", () => {
    const meta = sectionMeta("pi_T", MODEL);
    const b = bd({ pi_T: 5.229 }, {
        pi_T_steps: [{ label: "z", expr: "11605*(1/313 - 1/343.00)", value: 3.2429 }],
        pi_T_formula: "pi_T = [A*exp(Ea1*z)...]",
    });
    assert.deepEqual(formulaLines("pi_T", b, meta), ["z = 11605*(1/313 - 1/343.00) = 3.2429", "pi_T = [A*exp(Ea1*z)...]"]);
    assert.deepEqual(formulaLines("pi_T", null, meta), ["π_T = …"]);
});

test("each warning lands in the accordion of the quantity it names", () => {
    const present = ["pi_T", "pi_U", "pi_W"] as const;
    const { bySection, general } = splitWarnings([
        "U = 2.5 V is below the lowest tabulated voltage; pi_U held at U = 3.0 V, as SN 29500-2 tabulates '<= 3.0' V.",
        "theta_2 = 10 C is below the lowest tabulated temperature; pi_T held at 25 C.",
        "theta_0 = 5 C is below the lowest tabulated temperature; pi_T held at 25 C.",
        "U_op/U_rat (0.2) is below the pi_U table floor (0.3, Table 12); pi_U computed by extrapolation.",
        "quality_grade ignored: SN 29500-4 applies pi_Q to capacitors only.",
        "element_count (4) ignored: Metal film is not rated per element.",
    ], [...present]);
    assert.equal(bySection.pi_U?.length, 2);
    assert.equal(bySection.pi_T?.length, 1);
    assert.equal(bySection.pi_W?.length, 1);
    assert.equal(general.length, 2);   // π_Q is not in this model; element_count names no factor
});

test("row state: an edited computed row with no gaps is 'unsaved' (Review Focus 4)", () => {
    const computed = comp({}, { status: "computed" });
    assert.equal(rowState(computed, 0, true), "unsaved");
    assert.equal(rowState(computed, 0, false), "computed");
    assert.equal(rowState(computed, 2, true), "needs");
    assert.equal(rowState(comp({}), 0, false), "ready");
});

test("an edited row shows its preview, never the stale stored result", () => {
    const stored = bd({ pi_T: 1 }), preview = bd({ pi_T: 2 });
    const c = comp({}, { status: "computed", breakdown: stored });
    assert.equal(shownBreakdown(c, true, preview), preview);
    assert.equal(shownBreakdown(c, true, null), null);
    assert.equal(shownBreakdown(c, false, preview), stored);
    assert.equal(shownBreakdown(comp({}), false, preview), preview);
});
```

`lib/acceleration/bulk.test.ts`:
```ts
import { test } from "node:test";
import assert from "node:assert/strict";
import { applyBulk } from "./bulk";
import { specAdapter } from "./specAdapter";
import { CATALOGUE, OP_TAX, comp, doc, triples } from "./fixtures";
import type { AdapterContext } from "./types";

const ctx: AdapterContext = { document: doc("SN29500", "SN29500", "Custom"), catalogue: CATALOGUE,
                              taxonomy: null, baseTaxonomy: null, opTax: OP_TAX };
const mkt = comp({ base_component: triples.MKT });
const fuse = comp({ base_component: triples.FUSE });
const cmos = comp({ base_component: triples.CMOS_B });
const all = [mkt, fuse, cmos];

test("θ goes only to parts whose model uses a temperature", () => {
    const r = applyBulk(specAdapter, ctx, all, {}, all.map((c) => c.id), "theta", 65);
    assert.deepEqual(r.applied, [mkt.id, cmos.id]);
    assert.deepEqual(r.skipped, [fuse.id]);
    assert.equal(r.forms[mkt.id].theta, 65);
    assert.equal(r.forms[fuse.id], undefined);
});

test("a grade goes only to parts with a quality factor, and only to ticked rows", () => {
    const r = applyBulk(specAdapter, ctx, all, {}, [mkt.id, cmos.id], "grade", "GP");
    assert.deepEqual(r.applied, [mkt.id]);
    assert.deepEqual(r.skipped, [cmos.id]);
    assert.equal(r.forms[mkt.id].quality, "GP");
});
```

`lib/acceleration/latest.test.ts`:
```ts
import { test } from "node:test";
import assert from "node:assert/strict";
import { LatestGuard } from "./latest";

test("a response for an older request is not the latest (Review Focus 3)", () => {
    const g = new LatestGuard();
    const first = g.begin("a");
    const second = g.begin("a");
    assert.equal(g.isLatest("a", first), false);
    assert.equal(g.isLatest("a", second), true);
});

test("ids are independent", () => {
    const g = new LatestGuard();
    const a = g.begin("a");
    g.begin("b");
    assert.equal(g.isLatest("a", a), true);
});
```

- [ ] **Step 2: Run them to verify they fail**

Run: `npm run test:unit`. Expected: FAIL, the modules are not found.

- [ ] **Step 3: Create the modules**

`lib/acceleration/latest.ts`:
```ts
// lib/acceleration/latest.ts
/** Latest-wins guard for async results keyed by id: a response for an older
 *  request must never overwrite a newer one (feature 7, Review Focus 3). */
export class LatestGuard {
    private seq = new Map<string, number>();

    /** Start a request for `id`; returns its ticket. */
    begin(id: string): number {
        const n = (this.seq.get(id) ?? 0) + 1;
        this.seq.set(id, n);
        return n;
    }

    isLatest(id: string, ticket: number): boolean {
        return this.seq.get(id) === ticket;
    }
}
```

`lib/acceleration/bulk.ts`:
```ts
// lib/acceleration/bulk.ts
/** Table (all) bulk edit (feature 7, D7): set one input on every ticked row
 *  whose model uses it; the rest are reported as skipped, never forced. */
import type { ReliabilityComponent } from "@/types/reliabilityStandards";
import type { Num } from "./num";
import type { Adapter, AdapterContext, BulkField } from "./types";

export function applyBulk<F>(
    adapter: Adapter<F>, ctx: AdapterContext, comps: ReliabilityComponent[],
    forms: Record<string, F>, ids: string[], field: BulkField, value: Num,
): { forms: Record<string, F>; applied: string[]; skipped: string[] } {
    const next = { ...forms };
    const applied: string[] = [];
    const skipped: string[] = [];
    for (const c of comps) {
        if (!ids.includes(c.id)) continue;
        const f = adapter.sync(ctx, c, forms[c.id] ?? adapter.init(ctx, c));
        if (adapter.cells(ctx, c, f)[field]) {
            next[c.id] = adapter.setCell(ctx, c, f, field, value);
            applied.push(c.id);
        } else {
            skipped.push(c.id);
        }
    }
    return { forms: next, applied, skipped };
}
```

`lib/acceleration/sections.ts`:
```ts
// lib/acceleration/sections.ts
/**
 * What each accordion shows (feature 7): its title and "From the standard"
 * content (from the factor model, with a fallback until it loads), its status,
 * which ones start open (D1), its formula lines, and which warnings it carries
 * (D11). Plus the list's row state (D14). Pure.
 */
import type { FactorModel, FailureRateBreakdown, FactorReference, ReliabilityComponent } from "@/types/reliabilityStandards";
import { type Gap, type SectionKey, SECTION_ORDER } from "./types";

const FALLBACK: Record<SectionKey, { symbol: string; title: string; subtitle: string }> = {
    k: { symbol: "k", title: "Source factor", subtitle: "λ_op = λ_ref × k · no derating applied" },
    lambda_op: { symbol: "λ_op", title: "Operating failure rate", subtitle: "entered directly · no derating applied" },
    pi_T: { symbol: "π_T", title: "Temperature", subtitle: "" },
    pi_U: { symbol: "π_U", title: "Voltage", subtitle: "" },
    pi_I: { symbol: "π_I", title: "Current", subtitle: "" },
    pi_Q: { symbol: "π_Q", title: "Quality grade", subtitle: "" },
    pi_D: { symbol: "π_D", title: "Drift sensitivity", subtitle: "" },
    pi_ES: { symbol: "π_ES", title: "Electrical stress", subtitle: "" },
    pi_S: { symbol: "π_S", title: "Switching rate", subtitle: "" },
    pi_W: { symbol: "π_W", title: "Intermittent operation", subtitle: "optional · continuous operation unless set" },
    modes: { symbol: "Modes", title: "Failure-mode input", subtitle: "needed before IEC 61709 Annex A can split λ_op" },
};

export interface SectionMeta {
    key: SectionKey;
    symbol: string;
    title: string;
    subtitle: string;
    reference: FactorReference[];
    formula: string | null;
    auto: boolean;
    optional: boolean;
    /** π_T whose θ the request requires but which has no effect on λ_op. */
    recordedOnly: boolean;
}

export type SectionStatus =
    | { kind: "needs"; labels: string[] }
    | { kind: "value"; value: number }
    | { kind: "auto" }
    | { kind: "off" }
    | { kind: "recorded" }
    | { kind: "set" }
    | { kind: "waiting" };

export function sortSections(keys: SectionKey[]): SectionKey[] {
    return [...new Set(keys)].sort((a, b) => SECTION_ORDER.indexOf(a) - SECTION_ORDER.indexOf(b));
}

export function sectionMeta(key: SectionKey, model: FactorModel | null): SectionMeta {
    const f = model?.factors.find((x) => x.key === key);
    const recordedOnly = key === "pi_T" && !!model?.found && !f;
    const fb = FALLBACK[key];
    return {
        key,
        symbol: f?.symbol ?? fb.symbol,
        title: recordedOnly ? "Temperature (recorded only)" : f?.title ?? fb.title,
        subtitle: recordedOnly ? model?.note ?? "has no effect on λ_op for this type" : f?.subtitle ?? fb.subtitle,
        reference: f?.reference ?? [],
        formula: f?.formula ?? null,
        auto: f?.auto ?? false,
        optional: f?.optional ?? key === "pi_W",
        recordedOnly,
    };
}

export function sectionStatus(meta: SectionMeta, gaps: Gap[], breakdown: FailureRateBreakdown | null,
                              optionalOn: boolean): SectionStatus {
    const mine = gaps.filter((g) => g.section === meta.key);
    if (mine.length) return { kind: "needs", labels: mine.map((g) => g.label) };
    if (meta.optional && !optionalOn) return { kind: "off" };
    if (meta.recordedOnly) return { kind: "recorded" };
    if (meta.key === "lambda_op" && breakdown) return { kind: "value", value: breakdown.lambda_op };
    if (meta.key === "modes") return { kind: "set" };
    const v = breakdown?.factors?.[meta.key];
    if (typeof v === "number") return { kind: "value", value: v };
    if (meta.auto) return { kind: "auto" };
    return { kind: "waiting" };
}

/** D1: only the accordions that still need input start open. */
export function defaultOpenSections(keys: SectionKey[], gaps: Gap[]): SectionKey[] {
    return keys.filter((k) => gaps.some((g) => g.section === k));
}

const fmtStep = (v: number) => (Number.isFinite(v) ? String(Number(v.toPrecision(5))) : String(v));

/** The worked formula for a section: the engine's own steps and formula from
 *  the breakdown when there is one, else the model's symbolic formula. */
export function formulaLines(key: SectionKey, breakdown: FailureRateBreakdown | null, meta: SectionMeta): string[] {
    const d = (breakdown?.detail ?? {}) as Record<string, unknown>;
    const steps = (d[`${key}_steps`] as { label: string; expr: string; value: number }[] | undefined) ?? [];
    const lines = steps.map((s) => `${s.label} = ${s.expr} = ${fmtStep(s.value)}`);
    if (key === "pi_W") {
        const dc = d.duty_cycle as { lambda_0_over_lambda?: number; pi_W?: number } | undefined;
        if (dc?.lambda_0_over_lambda !== undefined && dc.pi_W !== undefined) {
            lines.push(`λ₀/λ = ${fmtStep(dc.lambda_0_over_lambda)} · π_W = ${fmtStep(dc.pi_W)}`);
        }
    }
    const f = d[`${key}_formula`];
    if (typeof f === "string") lines.push(f);
    else if (meta.formula) lines.push(meta.formula);
    return lines;
}

// Which quantity a warning names. First match wins, so the more specific
// patterns (θ₀ before θ, I before U) come first. Messages are the engine's ASCII.
const RULES: [RegExp, SectionKey][] = [
    [/theta_0|θ₀|duty_cycle|intermittent/i, "pi_W"],
    [/quality_grade|pi_Q/i, "pi_Q"],
    [/drift/i, "pi_D"],
    [/pi_I|I_op/i, "pi_I"],
    [/pi_U|U\/U_max|U_op|\bU = |voltage/i, "pi_U"],
    [/theta|θ|temperature|pi_T/i, "pi_T"],
];

/** D11: warnings go to the accordion of the quantity they name; the rest (or
 *  those naming a factor this part does not have) are shown above them. */
export function splitWarnings(warnings: string[], present: SectionKey[]):
    { bySection: Partial<Record<SectionKey, string[]>>; general: string[] } {
    const bySection: Partial<Record<SectionKey, string[]>> = {};
    const general: string[] = [];
    for (const w of warnings) {
        const rule = RULES.find(([re]) => re.test(w));
        const key = rule && present.includes(rule[1]) ? rule[1] : null;
        if (key) (bySection[key] ??= []).push(w);
        else general.push(w);
    }
    return { bySection, general };
}

export type RowState = "needs" | "ready" | "unsaved" | "computed";

/** D14. `dirty` = edited in this session since the last successful save. */
export function rowState(c: ReliabilityComponent, gapCount: number, dirty: boolean): RowState {
    if (gapCount > 0) return "needs";
    if (dirty) return "unsaved";
    return c.status === "computed" ? "computed" : "ready";
}

/** What the panel shows: the live preview while a row is edited or not yet
 *  computed (never the stale stored result), otherwise the stored breakdown. */
export function shownBreakdown(c: ReliabilityComponent, dirty: boolean,
                               preview: FailureRateBreakdown | null): FailureRateBreakdown | null {
    if (dirty || c.status !== "computed") return preview;
    return c.breakdown ?? preview;
}
```

- [ ] **Step 4: Run the tests, the type check and lint**

Run: `npm run test:unit`. Expected: all pass (5 + 13 + 10 + 13).
Run: `npx tsc --noEmit; echo $?`. Expected: `0`.
Run: `npx eslint lib/acceleration`. Expected: no errors.

- [ ] **Step 5: Commit**

```bash
git add lib/acceleration package.json
git commit -q -F - <<'EOF'
Add the accordion logic, bulk apply and a stale-response guard

Section titles and reference values from the factor model, status and
default-open rules, warning attribution, row states, and latest-wins.

Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>
EOF
```

---

### Task 9: UI building blocks — preview hook, accordion, equation strip, list, mode field

**Files:**
- Modify: `components/reliability-standards/BreakdownDetails.tsx` (export `prettyMessage`)
- Create, all in `components/reliability-standards/acceleration/`: `usePreviewMap.ts`, `FactorAccordion.tsx`, `EquationStrip.tsx`, `ComponentList.tsx`, `ModeInputField.tsx`

**Interfaces:**
- Consumes: `LatestGuard` (Task 8), `SectionMeta` / `SectionStatus` / `RowState` (Task 8), `SectionKey` (Task 5), `formatFIT`, `reliabilityStandardsApi.calculateFailureRate`.
- Produces:
  - `usePreviewMap(requests: Record<string, FailureRateRequest | null>, delayMs?: number): Record<string, PreviewEntry>`, where `PreviewEntry = { key; breakdown; error }`.
  - `previewFor(entries, id, request): PreviewEntry | null`. It returns null unless the entry answers exactly this request.
  - `FactorAccordion({ meta, status, warnings, formula, children })`, which must sit inside a Mantine `<Accordion multiple>`.
  - `fmtPi(v)`.
  - `EquationStrip({ lambdaRef, lambdaRefSource, terms: EquationTerm[], lambdaOp, entered, onJump })`, where `EquationTerm = { key; symbol; value: number | null; needs: boolean }`.
  - `ComponentList({ rows: ListRow[], selectedId, onSelect, filter, onFilter, query, onQuery })`, plus the types `ListFilter` and `ListRow`.
  - `ModeInputField({ modeKey, value, onChange, disabled })`.

- [ ] **Step 1: Export `prettyMessage`.** In `BreakdownDetails.tsx`, change `function prettyMessage(m: string): string {` to `export function prettyMessage(m: string): string {`.

- [ ] **Step 2: Create `usePreviewMap.ts`**

```ts
// components/reliability-standards/acceleration/usePreviewMap.ts
"use client";
/**
 * Live values (feature 7, D6). For every id with a complete request, POST the
 * stateless /failure-rate about `delayMs` after that request last changed.
 * Nothing is stored. An unchanged request is never re-sent (keyed by its JSON),
 * and a LatestGuard drops any response that arrives after a newer request for
 * the same id, so a slow answer for old inputs never overwrites a newer one.
 */
import { useEffect, useRef, useState } from "react";
import type { FailureRateBreakdown, FailureRateRequest } from "@/types/reliabilityStandards";
import { reliabilityStandardsApi } from "@/lib/api/reliabilityStandards";
import { LatestGuard } from "@/lib/acceleration/latest";

export interface PreviewEntry {
    /** JSON of the request this result answers. */
    key: string;
    breakdown: FailureRateBreakdown | null;
    error: string | null;
}

/** The entry for `request`, or null when there is none for these exact inputs
 *  (not sent yet, in flight, or answering older inputs). Never shows a stale
 *  number: the key must match the current request. */
export function previewFor(entries: Record<string, PreviewEntry>, id: string,
                           request: FailureRateRequest | null): PreviewEntry | null {
    const e = entries[id];
    return e && request && e.key === JSON.stringify(request) ? e : null;
}

export function usePreviewMap(
    requests: Record<string, FailureRateRequest | null>, delayMs = 350,
): Record<string, PreviewEntry> {
    const [entries, setEntries] = useState<Record<string, PreviewEntry>>({});
    const guard = useRef(new LatestGuard());
    const timers = useRef(new Map<string, ReturnType<typeof setTimeout>>());
    const sent = useRef(new Map<string, string>());
    const signature = JSON.stringify(
        Object.fromEntries(Object.entries(requests).map(([id, r]) => [id, r ? JSON.stringify(r) : null])));

    useEffect(() => {
        // State is set only from the async callback (React Compiler rule
        // react-hooks/set-state-in-effect); previewFor() hides mismatches.
        const keys = JSON.parse(signature) as Record<string, string | null>;
        let queued = 0;
        for (const [id, key] of Object.entries(keys)) {
            if (key === null || sent.current.get(id) === key) continue;
            sent.current.set(id, key);
            clearTimeout(timers.current.get(id));
            const ticket = guard.current.begin(id);
            // Stagger a burst (a bulk edit) so it does not hit the server at once.
            const wait = delayMs + 60 * queued++;
            timers.current.set(id, setTimeout(async () => {
                try {
                    const res = await reliabilityStandardsApi.calculateFailureRate(JSON.parse(key) as FailureRateRequest);
                    if (guard.current.isLatest(id, ticket)) {
                        setEntries((e) => ({ ...e, [id]: { key, breakdown: res.breakdown, error: null } }));
                    }
                } catch (err) {
                    if (guard.current.isLatest(id, ticket)) {
                        setEntries((e) => ({ ...e, [id]: { key, breakdown: null,
                            error: err instanceof Error ? err.message : String(err) } }));
                    }
                }
            }, wait));
        }
    }, [signature, delayMs]);

    useEffect(() => {
        const t = timers.current;
        return () => { for (const h of t.values()) clearTimeout(h); };
    }, []);

    return entries;
}
```

- [ ] **Step 3: Create `FactorAccordion.tsx`**

```tsx
// components/reliability-standards/acceleration/FactorAccordion.tsx
"use client";
/** One factor's accordion (feature 7, D1/D2/D11): the header carries its value
 *  or what it still needs; the body splits "You enter" from "From the standard",
 *  then the worked formula and any warning about this factor. Neutral styling;
 *  colour only for status (D8). */
import React from "react";
import { Accordion, Alert, Badge, Code, Group, Paper, SimpleGrid, Stack, Table, Text } from "@mantine/core";
import { IconAlertTriangle } from "@tabler/icons-react";
import type { SectionMeta, SectionStatus } from "@/lib/acceleration/sections";
import { prettyMessage } from "@/components/reliability-standards/BreakdownDetails";

export function fmtPi(v: number): string {
    return v >= 100 ? v.toFixed(1) : v >= 10 ? v.toFixed(2) : v.toFixed(3);
}

const NO_CONSTANTS = new Set(["k", "lambda_op", "modes"]);

function StatusBadge({ status, symbol }: { status: SectionStatus; symbol: string }) {
    switch (status.kind) {
        case "needs":
            return (
                <Badge color="orange" variant="light" size="sm">
                    {status.labels.length === 1 ? `needs ${status.labels[0]}` : `needs ${status.labels.length} inputs`}
                </Badge>
            );
        case "value":
            return <Text size="sm" fw={600} ff="monospace">{symbol} = {fmtPi(status.value)}</Text>;
        case "auto": return <Badge color="gray" variant="light" size="sm">auto · nothing to enter</Badge>;
        case "off": return <Badge color="gray" variant="light" size="sm">not used</Badge>;
        case "recorded": return <Badge color="gray" variant="light" size="sm">recorded only</Badge>;
        case "set": return <Badge color="gray" variant="light" size="sm">set</Badge>;
        default: return <Text size="xs" c="dimmed">waiting on other inputs</Text>;
    }
}

export function FactorAccordion({ meta, status, warnings, formula, children }: {
    meta: SectionMeta;
    status: SectionStatus;
    warnings: string[];
    formula: string[];
    children: React.ReactNode;
}) {
    return (
        <Accordion.Item
            value={meta.key}
            id={`acc-${meta.key}`}
            style={status.kind === "needs" ? { borderColor: "var(--mantine-color-orange-outline)" } : undefined}
        >
            <Accordion.Control>
                <Group wrap="nowrap" gap="sm">
                    <Badge variant="default" radius="sm" size="lg"
                        style={{ fontFamily: "var(--mantine-font-family-monospace)", minWidth: 52, textTransform: "none" }}>
                        {meta.symbol}
                    </Badge>
                    <div style={{ flex: 1, minWidth: 0 }}>
                        <Text fw={600} size="sm">{meta.title}</Text>
                        {meta.subtitle && <Text size="xs" c="dimmed" truncate>{meta.subtitle}</Text>}
                    </div>
                    <Group gap={6} wrap="nowrap" style={{ flexShrink: 0 }}>
                        {warnings.length > 0 && <IconAlertTriangle size={14} color="var(--mantine-color-yellow-6)" />}
                        <StatusBadge status={status} symbol={meta.symbol} />
                    </Group>
                </Group>
            </Accordion.Control>
            <Accordion.Panel>
                <SimpleGrid cols={{ base: 1, md: 2 }} spacing="md">
                    <Stack gap="xs">
                        <Text size="xs" c="dimmed" tt="uppercase" fw={600}>You enter</Text>
                        {children}
                    </Stack>
                    <Paper withBorder radius="sm" p="sm">
                        <Text size="xs" c="dimmed" tt="uppercase" fw={600} mb={6}>From the standard</Text>
                        {meta.reference.length === 0 ? (
                            <Text size="xs" c="dimmed">
                                {meta.recordedOnly ? meta.subtitle
                                    : NO_CONSTANTS.has(meta.key) ? "No standard constants apply to this input."
                                    : "The model's constants appear here once loaded."}
                            </Text>
                        ) : (
                            <Table withRowBorders={false} verticalSpacing={2}>
                                <Table.Tbody>
                                    {meta.reference.map((r) => (
                                        <Table.Tr key={r.label}>
                                            <Table.Td c="dimmed" fz="xs">{r.label}</Table.Td>
                                            <Table.Td ta="right" fz="xs" ff="monospace">{r.value}</Table.Td>
                                        </Table.Tr>
                                    ))}
                                </Table.Tbody>
                            </Table>
                        )}
                    </Paper>
                </SimpleGrid>
                {formula.length > 0 && (
                    <Code block mt="sm" style={{ whiteSpace: "pre-wrap" }}>{formula.join("\n")}</Code>
                )}
                {warnings.map((w, i) => (
                    <Alert key={i} mt="sm" color="yellow" variant="light" icon={<IconAlertTriangle size={16} />}>
                        <Text size="sm">{prettyMessage(w)}</Text>
                    </Alert>
                ))}
            </Accordion.Panel>
        </Accordion.Item>
    );
}
```

- [ ] **Step 4: Create `EquationStrip.tsx`**

```tsx
// components/reliability-standards/acceleration/EquationStrip.tsx
"use client";
/** λ_op = λ_ref × the part's factors = result. A map of the accordions: a term
 *  is "?" (orange) while its inputs are missing, and clicking it opens it. */
import React from "react";
import { Group, Paper, Text, UnstyledButton } from "@mantine/core";
import { formatFIT } from "@/types/reliabilityStandards";
import type { SectionKey } from "@/lib/acceleration/types";
import { fmtPi } from "./FactorAccordion";

export interface EquationTerm {
    key: SectionKey;
    symbol: string;
    value: number | null;
    needs: boolean;
}

function Box({ label, value, needs = false }: { label: string; value: string; needs?: boolean }) {
    return (
        <Paper withBorder radius="sm" px="sm" py={4}
            style={{ textAlign: "center", minWidth: 64, borderColor: needs ? "var(--mantine-color-orange-outline)" : undefined }}>
            <Text size="sm" fw={600}>{label}</Text>
            <Text size="xs" ff="monospace" c={needs ? "orange" : undefined}>{value}</Text>
        </Paper>
    );
}

export function EquationStrip({ lambdaRef, lambdaRefSource, terms, lambdaOp, entered, onJump }: {
    lambdaRef: number | null;
    lambdaRefSource: string;
    terms: EquationTerm[];
    lambdaOp: number | null;
    entered: boolean;
    onJump: (key: SectionKey) => void;
}) {
    return (
        <Paper withBorder radius="md" p="sm">
            <Group gap={8} wrap="wrap" align="center">
                <Text size="sm" c="dimmed">λ_op =</Text>
                {entered ? (
                    <Text size="sm">entered directly</Text>
                ) : (
                    <>
                        <div title={`λ_ref ${lambdaRefSource}`}>
                            <Box label="λ_ref" value={lambdaRef === null ? "—" : formatFIT(lambdaRef)} />
                        </div>
                        {terms.map((t) => (
                            <React.Fragment key={t.key}>
                                <Text c="dimmed">×</Text>
                                <UnstyledButton onClick={() => onJump(t.key)} aria-label={`Open ${t.symbol}`}>
                                    <Box label={t.symbol} needs={t.needs}
                                        value={t.value !== null ? fmtPi(t.value) : t.needs ? "?" : "—"} />
                                </UnstyledButton>
                            </React.Fragment>
                        ))}
                        {terms.length === 0 && <Text size="xs" c="dimmed">no stress factors for this type</Text>}
                    </>
                )}
                <Text c="dimmed">=</Text>
                <Text fw={700}>{lambdaOp === null ? "—" : formatFIT(lambdaOp)}</Text>
                <Text size="sm" c="dimmed">FIT</Text>
            </Group>
        </Paper>
    );
}
```

- [ ] **Step 5: Create `ComponentList.tsx`**

```tsx
// components/reliability-standards/acceleration/ComponentList.tsx
"use client";
/** Left column (D14): search, filters, and one row per component with its state. */
import React from "react";
import { Badge, Chip, Group, Paper, ScrollArea, Stack, Text, TextInput, UnstyledButton } from "@mantine/core";
import { IconAlertTriangle, IconSearch } from "@tabler/icons-react";
import { formatFIT } from "@/types/reliabilityStandards";
import type { RowState } from "@/lib/acceleration/sections";

export type ListFilter = "all" | "needs" | "computed" | "warnings";

export interface ListRow {
    id: string;
    name: string;
    partType: string | null;
    state: RowState;
    gapCount: number;
    lambdaOp: number | null;
    warningCount: number;
}

const DOT: Record<RowState, string> = {
    needs: "var(--mantine-color-orange-6)",
    ready: "var(--mantine-color-gray-6)",
    unsaved: "var(--mantine-color-gray-6)",
    computed: "var(--mantine-color-green-6)",
};

function StateBadge({ row }: { row: ListRow }) {
    if (row.state === "needs") return <Badge size="xs" color="orange" variant="light">{row.gapCount} to enter</Badge>;
    if (row.state === "unsaved") return <Badge size="xs" color="gray" variant="light">unsaved</Badge>;
    if (row.state === "ready") return <Badge size="xs" color="gray" variant="light">ready</Badge>;
    return (
        <Badge size="xs" color="green" variant="light">
            {row.lambdaOp === null ? "computed" : `${formatFIT(row.lambdaOp)} FIT`}
        </Badge>
    );
}

export function ComponentList({ rows, selectedId, onSelect, filter, onFilter, query, onQuery }: {
    rows: ListRow[];
    selectedId: string | null;
    onSelect: (id: string) => void;
    filter: ListFilter;
    onFilter: (f: ListFilter) => void;
    query: string;
    onQuery: (q: string) => void;
}) {
    const counts: Record<ListFilter, number> = {
        all: rows.length,
        needs: rows.filter((r) => r.state === "needs").length,
        computed: rows.filter((r) => r.state === "computed").length,
        warnings: rows.filter((r) => r.warningCount > 0).length,
    };
    const q = query.trim().toLowerCase();
    const shown = rows.filter((r) =>
        (filter === "all" || (filter === "warnings" ? r.warningCount > 0 : r.state === filter))
        && (!q || r.name.toLowerCase().includes(q) || (r.partType ?? "").toLowerCase().includes(q)));
    return (
        <Paper withBorder radius="md" style={{ width: 270, flexShrink: 0 }}>
            <TextInput m="xs" size="xs" placeholder="Search components…" leftSection={<IconSearch size={14} />}
                value={query} onChange={(e) => onQuery(e.currentTarget.value)} />
            <Chip.Group value={filter} onChange={(v) => onFilter(v as ListFilter)}>
                <Group gap={4} px="xs" pb="xs">
                    <Chip size="xs" value="all">All {counts.all}</Chip>
                    <Chip size="xs" value="needs">Needs input {counts.needs}</Chip>
                    <Chip size="xs" value="computed">Computed {counts.computed}</Chip>
                    <Chip size="xs" value="warnings">Warnings {counts.warnings}</Chip>
                </Group>
            </Chip.Group>
            <ScrollArea.Autosize mah={560}>
                <Stack gap={0}>
                    {shown.map((r) => (
                        <UnstyledButton key={r.id} onClick={() => onSelect(r.id)} p="sm"
                            style={{
                                borderTop: "0.5px solid var(--mantine-color-default-border)",
                                background: r.id === selectedId ? "var(--mantine-color-blue-light)" : undefined,
                            }}>
                            <Group wrap="nowrap" gap={8}>
                                <span style={{ width: 8, height: 8, borderRadius: 4, background: DOT[r.state], flexShrink: 0 }} />
                                <div style={{ flex: 1, minWidth: 0 }}>
                                    <Text size="sm" fw={600} truncate>{r.name}</Text>
                                    {r.partType && <Text size="xs" c="dimmed" truncate>{r.partType}</Text>}
                                </div>
                                {r.warningCount > 0 && <IconAlertTriangle size={14} color="var(--mantine-color-yellow-6)" />}
                                <StateBadge row={r} />
                            </Group>
                        </UnstyledButton>
                    ))}
                    {shown.length === 0 && <Text size="sm" c="dimmed" p="sm">No components match.</Text>}
                </Stack>
            </ScrollArea.Autosize>
        </Paper>
    );
}
```

- [ ] **Step 6: Create `ModeInputField.tsx`**

```tsx
// components/reliability-standards/acceleration/ModeInputField.tsx
"use client";
/** The one Annex A mode-only input a part may need before its λ_op can be split.
 *  Never defaulted: e.g. an LED with a window is 70/10/20, with fibre 40/10/50. */
import React from "react";
import { NumberInput, Select } from "@mantine/core";
import type { FailureModeInput } from "@/types/reliabilityStandards";

export function ModeInputField({ modeKey, value, onChange, disabled }: {
    modeKey: keyof FailureModeInput;
    value: FailureModeInput;
    onChange: (next: FailureModeInput) => void;
    disabled: boolean;
}) {
    if (modeKey === "package_type") {
        return (
            <Select label="Package type" placeholder="Select package" disabled={disabled}
                description="Annex A splits this part's modes by package; never assumed."
                data={[{ value: "window", label: "With window" }, { value: "fibre", label: "With fibre" }]}
                value={value.package_type ?? null} comboboxProps={{ withinPortal: true }}
                onChange={(v) => onChange({ ...value, package_type: (v as "window" | "fibre" | null) ?? null })} />
        );
    }
    if (modeKey === "ceramic_class") {
        return (
            <Select label="Ceramic dielectric class" placeholder="Select class" disabled={disabled}
                data={[{ value: "class1", label: "Class I — NPO-COG" },
                       { value: "class2_3", label: "Class II / III — X7R-X5R, Z5U-Y5V-Y4T" }]}
                value={value.ceramic_class ?? null} comboboxProps={{ withinPortal: true }}
                onChange={(v) => onChange({ ...value, ceramic_class: (v as "class1" | "class2_3" | null) ?? null })} />
        );
    }
    if (modeKey === "nominal_voltage_v") {
        return (
            <NumberInput label="Nominal voltage (V)" min={0} disabled={disabled}
                description="Annex A.6 splits non-solid aluminium electrolytics at 350 V."
                value={value.nominal_voltage_v ?? ""}
                onChange={(v) => onChange({ ...value, nominal_voltage_v: typeof v === "number" ? v : null })} />
        );
    }
    return (
        <Select label="Semiconductor material" placeholder="Select material" disabled={disabled}
            data={[{ value: "si", label: "Silicon (Si) — 80 / 20" }, { value: "gaas", label: "Gallium arsenide (GaAs) — 95 / 5" }]}
            value={value.material ?? null} comboboxProps={{ withinPortal: true }}
            onChange={(v) => onChange({ ...value, material: (v as "si" | "gaas" | null) ?? null })} />
    );
}
```

- [ ] **Step 7: Type-check and lint**

Run: `npx tsc --noEmit; echo $?`. Expected: `0`.
Run: `npx eslint components/reliability-standards/acceleration components/reliability-standards/BreakdownDetails.tsx`. Expected: no errors.

- [ ] **Step 8: Commit**

```bash
git add components/reliability-standards/acceleration components/reliability-standards/BreakdownDetails.tsx
git commit -q -F - <<'EOF'
Add the acceleration step's building blocks

A debounced, latest-wins preview hook over the stateless calculator; the
factor accordion; the equation strip; the component list; the mode field.

Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>
EOF
```

---

### Task 10: The per-standard input columns ("You enter")

**Files:**
- Create: `components/reliability-standards/acceleration/SpecSectionInputs.tsx`, `components/reliability-standards/acceleration/IecSectionInputs.tsx`

**Interfaces:**
- Consumes:
  - `SpecForm`, `specLeaf`, `specModeInput` (Task 6);
  - `IecForm`, `iecFamily`, `iecTableThetaRef`, `iecModeInput`, `iecThetaOpMethods`, `iecThetaRefMethods`, `THETA_OP_METHOD_LABEL`, `ThetaOpMethod`, `ThetaRefMethod` (Task 7);
  - `bomDescription`, `suggestQualityGrade`, `numOrNull`, `Gap`, `SectionKey`, `AdapterContext` (Task 5);
  - `ModeInputField` (Task 9).
- Produces:
  - `SpecSectionInputs({ section, ctx, c, f, set, gaps, disabled })`;
  - `SpecOperatingPick({ ctx, c, f, set, disabled })`, the SN part pick shown when the base standard's vocabulary differs;
  - `IecSectionInputs({ section, ctx, c, f, set, gaps, disabled })`;
  - `GoldenTag`, the inert "golden run · planned" tag (D13).
  - Here `f` is the synced form, and `set(patch)` merges a partial form.

- [ ] **Step 1: Create `SpecSectionInputs.tsx`**

```tsx
// components/reliability-standards/acceleration/SpecSectionInputs.tsx
"use client";
/** "You enter" column for a spec-driven standard (SN 29500), one section at a
 *  time. Labels come from the operating taxonomy; nothing names a family. */
import React from "react";
import { Badge, Button, Checkbox, Group, NumberInput, SegmentedControl, Select, Stack, Text } from "@mantine/core";
import type { ReliabilityComponent } from "@/types/reliabilityStandards";
import { type SpecForm, specLeaf, specModeInput } from "@/lib/acceleration/specAdapter";
import { bomDescription, suggestQualityGrade } from "@/lib/acceleration/suggestions";
import { numOrNull } from "@/lib/acceleration/num";
import type { AdapterContext, Gap, SectionKey } from "@/lib/acceleration/types";
import { ModeInputField } from "./ModeInputField";

export function GoldenTag() {
    return (
        <Badge size="xs" variant="outline" color="gray" style={{ borderStyle: "dashed", textTransform: "none" }}>
            golden run · planned
        </Badge>
    );
}

/** Orange outline on a field whose value is still missing (D8). */
export const needStyle = (gaps: Gap[], field: string) =>
    gaps.some((g) => g.field === field) ? { input: { borderColor: "var(--mantine-color-orange-outline)" } } : undefined;

interface Props {
    section: SectionKey;
    ctx: AdapterContext;
    c: ReliabilityComponent;
    f: SpecForm;
    set: (p: Partial<SpecForm>) => void;
    gaps: Gap[];
    disabled: boolean;
}

export function SpecSectionInputs({ section, ctx, c, f, set, gaps, disabled }: Props) {
    const leaf = specLeaf(ctx, c, f);
    const spec = (key: string) => leaf?.inputs.find((i) => i.key === key);
    switch (section) {
        case "pi_T":
            return (
                <Stack gap="xs">
                    <NumberInput label={spec("theta_op")?.label ?? "Temperature θ₂ (°C)"}
                        description="Bulk-set this for many parts in Table (all)."
                        value={f.theta} onChange={(v) => set({ theta: v })} disabled={disabled}
                        styles={needStyle(gaps, "theta")} />
                    <NumberInput label="Rated component temperature (°C, optional)"
                        description="Warns if θ₂ exceeds it; still computed."
                        value={f.rated} onChange={(v) => set({ rated: v })} disabled={disabled} />
                </Stack>
            );
        case "pi_U": {
            if (spec("u_op")) {
                return (
                    <NumberInput label={<Group gap={6}>{spec("u_op")?.label}<GoldenTag /></Group>}
                        description="CMOS B uses the absolute supply voltage, so no U_max is needed."
                        value={f.u} onChange={(v) => set({ u: v })} min={0} step={0.1} disabled={disabled}
                        styles={needStyle(gaps, "u")} />
                );
            }
            const uOp = numOrNull(f.uOp), uMax = numOrNull(f.uMax);
            return (
                <Stack gap="xs">
                    <SegmentedControl size="xs" value={f.uMode} disabled={disabled}
                        onChange={(v) => set({ uMode: v as SpecForm["uMode"] })}
                        data={[{ label: "U_op and U_max", value: "split" }, { label: "U / U_max directly", value: "ratio" }]} />
                    {f.uMode === "split" ? (
                        <>
                            <Group grow align="flex-start">
                                <NumberInput label={<Group gap={6}>U_op (V)<GoldenTag /></Group>} value={f.uOp}
                                    onChange={(v) => set({ uOp: v })} min={0} disabled={disabled} styles={needStyle(gaps, "uOp")} />
                                <NumberInput
                                    label={<Group gap={6}>U_max (V){f.uMaxFromBom && (
                                        <Badge size="xs" variant="outline" color="gray" style={{ textTransform: "none" }}>from BOM</Badge>)}</Group>}
                                    value={f.uMax} onChange={(v) => set({ uMax: v, uMaxFromBom: false })} min={0}
                                    disabled={disabled} styles={needStyle(gaps, "uMax")} />
                            </Group>
                            <Text size="xs" c="dimmed">
                                U / U_max = <b>{uOp !== null && uMax !== null && uMax > 0 ? (uOp / uMax).toFixed(3) : "?"}</b>
                            </Text>
                        </>
                    ) : (
                        <NumberInput label="U / U_max" description="Operating voltage over the part's maximum permissible voltage."
                            value={f.ratio} onChange={(v) => set({ ratio: v })} min={0} step={0.05} decimalScale={3}
                            disabled={disabled} styles={needStyle(gaps, "ratio")} />
                    )}
                </Stack>
            );
        }
        case "pi_Q": {
            const suggestion = f.quality === null ? suggestQualityGrade(bomDescription(c)) : null;
            return (
                <Stack gap="xs">
                    <SegmentedControl value={f.quality ?? ""} disabled={disabled}
                        onChange={(v) => set({ quality: v as "LL" | "GP" })}
                        data={[{ label: "LL · long life", value: "LL" }, { label: "GP · general purpose", value: "GP" }]} />
                    {suggestion && (
                        <Button size="compact-xs" variant="default" disabled={disabled}
                            onClick={() => set({ quality: suggestion })}>
                            Apply suggestion: {suggestion} (BOM says “long life”)
                        </Button>
                    )}
                    <Text size="xs" c="dimmed">Never defaulted: the grade is a property of the part you bought.</Text>
                </Stack>
            );
        }
        case "pi_D":
            return (
                <Stack gap="xs">
                    <SegmentedControl value={f.drift ?? ""} disabled={disabled}
                        onChange={(v) => set({ drift: v as "no" | "yes" })}
                        data={[{ label: "No", value: "no" }, { label: "Yes, drift-sensitive", value: "yes" }]} />
                    <Text size="xs" c="dimmed">A judgement about the circuit, never defaulted.</Text>
                </Stack>
            );
        case "pi_W":
            return (
                <Stack gap="xs">
                    <Checkbox label="This part is switched off for part of the time (intermittent operation)"
                        checked={f.intermittent} disabled={disabled}
                        onChange={(e) => set({ intermittent: e.currentTarget.checked })} />
                    {f.intermittent && (
                        <Group grow align="flex-start">
                            <NumberInput label="W — share of time operating (0–1)" value={f.w} min={0} max={1} step={0.05}
                                decimalScale={3} onChange={(v) => set({ w: v })} disabled={disabled} styles={needStyle(gaps, "w")} />
                            {leaf?.factors.includes("pi_T") && (
                                <NumberInput label="θ₀ — temperature while off (°C)" value={f.theta0}
                                    onChange={(v) => set({ theta0: v })} disabled={disabled} styles={needStyle(gaps, "theta0")} />
                            )}
                        </Group>
                    )}
                </Stack>
            );
        case "k":
            return (
                <NumberInput label="k — acceleration factor" description="λ_op = λ_ref × k." value={f.k} min={0} step={0.1}
                    onChange={(v) => set({ k: v })} disabled={disabled} styles={needStyle(gaps, "k")} />
            );
        case "modes": {
            const mi = specModeInput(ctx, c);
            return mi ? (
                <ModeInputField modeKey={mi} value={f.modeInput} disabled={disabled}
                    onChange={(m) => set({ modeInput: m })} />
            ) : null;
        }
        default:
            return null;
    }
}

/** The SN part pick, shown when the base standard's part list differs from the
 *  operating standard's (a data-book base + SN operating). Lifted verbatim in
 *  behaviour from Phase2SpecOperating: candidates are filtered to the pivot. */
export function SpecOperatingPick({ ctx, c, f, set, disabled }: Omit<Props, "section" | "gaps">) {
    const classes = ctx.opTax?.classes ?? [];
    const pivot = c.request?.component as { component_class: string; technology: string; subtype: string } | undefined;
    const fits = <T extends { pivot: { component_class: string; technology: string; subtype: string } }>(subs: T[]) =>
        pivot ? subs.filter((s) => s.pivot.component_class === pivot.component_class
            && s.pivot.technology === pivot.technology && s.pivot.subtype === pivot.subtype) : subs;
    const techs = classes.find((x) => x.component_class === f.opClass)?.technologies ?? [];
    const subs = techs.find((t) => t.technology === f.opTech)?.subtypes ?? [];
    return (
        <Group grow>
            <Select label={`${ctx.document.operatingNorm} class`} disabled={disabled} value={f.opClass}
                data={classes.map((x) => ({ value: x.component_class, label: x.label }))}
                onChange={(v) => set({ opClass: v, opTech: null, opSubtype: null })} />
            <Select label="Technology" disabled={disabled || !f.opClass} value={f.opTech}
                data={techs.filter((t) => fits(t.subtypes).length > 0).map((t) => ({ value: t.technology, label: t.label }))}
                onChange={(v) => set({ opTech: v, opSubtype: null })} />
            <Select label="Subtype" disabled={disabled || !f.opTech} value={f.opSubtype}
                data={fits(subs).map((s) => ({ value: s.subtype, label: s.label }))}
                onChange={(v) => set({ opSubtype: v })} />
        </Group>
    );
}
```

- [ ] **Step 2: Create `IecSectionInputs.tsx`**

```tsx
// components/reliability-standards/acceleration/IecSectionInputs.tsx
"use client";
/** "You enter" column for IEC 61709 (and Custom operating / sources), one
 *  section at a time. The family forms (relay, switch, lamp, θ methods) are
 *  Phase2Operating's, regrouped under the factor they feed. */
import React from "react";
import { Badge, Button, Checkbox, Group, NumberInput, SegmentedControl, Select, Stack, Text, TextInput, Textarea } from "@mantine/core";
import { IconPlus, IconX } from "@tabler/icons-react";
import type { ComponentType, FailureModeInput, ReliabilityComponent } from "@/types/reliabilityStandards";
import {
    type IecForm, type ThetaOpMethod, type ThetaRefMethod, THETA_OP_METHOD_LABEL,
    iecFamily, iecModeInput, iecTableThetaRef, iecThetaOpMethods, iecThetaRefMethods,
} from "@/lib/acceleration/iecAdapter";
import { numOrNull } from "@/lib/acceleration/num";
import type { AdapterContext, Gap, SectionKey } from "@/lib/acceleration/types";
import { ModeInputField } from "./ModeInputField";
import { GoldenTag, needStyle } from "./SpecSectionInputs";

const LOADS = [{ value: "resistive", label: "Resistive" }, { value: "capacitive", label: "Capacitive / incandescent lamp" },
               { value: "inductive", label: "Inductive" }];
const CURRENT = [{ value: "dc", label: "DC" }, { value: "ac", label: "AC" }];

interface Props {
    section: SectionKey;
    ctx: AdapterContext;
    c: ReliabilityComponent;
    f: IecForm;
    set: (p: Partial<IecForm>) => void;
    gaps: Gap[];
    disabled: boolean;
}

export function IecSectionInputs({ section, ctx, c, f, set, gaps, disabled }: Props) {
    const fam = iecFamily(ctx, c);
    const tech = (c.request?.component as ComponentType | undefined)?.technology;
    const num = (label: React.ReactNode, field: keyof IecForm, extra: Partial<React.ComponentProps<typeof NumberInput>> = {}) => (
        <NumberInput label={label} value={f[field] as number | string} disabled={disabled}
            onChange={(v) => set({ [field]: v } as Partial<IecForm>)} styles={needStyle(gaps, field)} {...extra} />
    );
    switch (section) {
        case "pi_T": {
            const methods = iecThetaOpMethods(ctx, c), refs = iecThetaRefMethods(ctx, c);
            const tableRef = iecTableThetaRef(ctx, c);
            return (
                <Stack gap="xs">
                    {methods.length > 1 && (
                        <SegmentedControl size="xs" value={f.thetaOpMethod} disabled={disabled}
                            onChange={(v) => set({ thetaOpMethod: v as ThetaOpMethod })}
                            data={methods.map((m) => ({ value: m, label: THETA_OP_METHOD_LABEL[m] }))} />
                    )}
                    {f.thetaOpMethod === "direct" && num(fam === "relay" ? "θ_amb — ambient temperature (°C)" : "θ_op (°C)", "thetaOpDirect",
                        { description: "Bulk-set this for many parts in Table (all)." })}
                    {f.thetaOpMethod === "computed" && (
                        <Group grow align="flex-start">
                            {num("θ_amb (°C)", "thetaAmb")}{num(<Group gap={6}>P_op (W)<GoldenTag /></Group>, "pOp")}{num("R_th,amb (K/W)", "rThAmb")}
                        </Group>
                    )}
                    {f.thetaOpMethod === "delta_t" && (
                        <Group grow align="flex-start">{num("θ_amb (°C)", "thetaAmb")}{num("ΔT — rise above ambient (°C)", "deltaT")}</Group>
                    )}
                    {f.thetaOpMethod === "resistor_computed" && (
                        <Group grow align="flex-start">
                            {num("θ_amb (°C)", "thetaAmb")}{num("θ_max (°C)", "thetaMax")}
                            {num(<Group gap={6}>P_op (W)<GoldenTag /></Group>, "pOp")}{num("P_rat (W)", "pRat")}
                        </Group>
                    )}
                    <Text size="sm" fw={600} mt={4}>Reference temperature θ_ref</Text>
                    <SegmentedControl size="xs" value={f.thetaRefMethod} disabled={disabled || refs.length < 2}
                        onChange={(v) => set({ thetaRefMethod: v as ThetaRefMethod })}
                        data={refs.map((m) => ({
                            value: m,
                            label: m === "table" ? (typeof tableRef === "number" ? `Table default (${tableRef} °C)` : "Table default")
                                : m === "inductor_ref" ? "Computed (Eq 31: P_rat, R_th)" : "Custom",
                        }))} />
                    {f.thetaRefMethod === "table" && tableRef === null && (
                        <Text size="xs" c="dimmed">No table default for this part — consult the manufacturer, or use Custom.</Text>
                    )}
                    {f.thetaRefMethod === "custom" && (
                        <Group grow align="flex-start">{num("Ref. ambient (°C)", "refAmbient")}{num("P_ref (W)", "pRef")}{num("R_th,amb (K/W)", "refRThAmb")}</Group>
                    )}
                    {f.thetaRefMethod === "inductor_ref" && (
                        <Group grow align="flex-start">{num("P_rat (W)", "indPRat")}{num("R_th,amb (K/W)", "indRTh")}</Group>
                    )}
                    {fam === "relay" && (
                        <Select label="Supporting construction" value={f.relayConstruction} disabled={disabled}
                            data={[{ value: "plastic", label: "Plastic" }, { value: "metal_glass_ceramic", label: "Metal / glass / ceramic" }]}
                            onChange={(v) => set({ relayConstruction: (v as IecForm["relayConstruction"]) || "plastic" })} />
                    )}
                    {num("Rated θ_j,max (°C, optional)", "ratedTemp", { description: "Warns if θ_op exceeds it; still computed." })}
                </Stack>
            );
        }
        case "pi_U": {
            const uOp = numOrNull(f.uOp), uRat = numOrNull(f.uRat);
            const ratioText = <Text size="xs" c="dimmed">U_op / U_rat = <b>{uOp !== null && uRat !== null && uRat > 0 ? (uOp / uRat).toFixed(3) : "?"}</b></Text>;
            const uRatLabel = <Group gap={6}>U_rat (V){f.uRatFromBom && (
                <Badge size="xs" variant="outline" color="gray" style={{ textTransform: "none" }}>from BOM</Badge>)}</Group>;
            const setURat = (v: number | string) => set({ uRat: v, uRatFromBom: false });
            if (fam === "lamp") {
                return (
                    <Stack gap="xs">
                        <Group grow align="flex-start">
                            {num(<Group gap={6}>U_op (V)<GoldenTag /></Group>, "uOp")}
                            <NumberInput label={uRatLabel} value={f.uRat} onChange={setURat} disabled={disabled} styles={needStyle(gaps, "uRat")} />
                        </Group>
                        {ratioText}
                    </Stack>
                );
            }
            if (f.voltageMode === "absolute") {
                return num(<Group gap={6}>U_op — supply voltage (V)<GoldenTag /></Group>, "uOp");
            }
            return (
                <Stack gap="xs">
                    <SegmentedControl size="xs" value={f.uMode} disabled={disabled}
                        onChange={(v) => set({ uMode: v as IecForm["uMode"] })}
                        data={[{ label: "U_op and U_rat", value: "split" }, { label: "U_op / U_rat directly", value: "ratio" }]} />
                    {f.uMode === "split" ? (
                        <>
                            <Group grow align="flex-start">
                                {num(<Group gap={6}>U_op (V)<GoldenTag /></Group>, "uOp")}
                                <NumberInput label={uRatLabel} value={f.uRat} onChange={setURat} disabled={disabled} styles={needStyle(gaps, "uRat")} />
                            </Group>
                            {ratioText}
                        </>
                    ) : num("U_op / U_rat", "uRatio", { step: 0.01, decimalScale: 3 })}
                </Stack>
            );
        }
        case "pi_I":
            return num("I_op / I_rat — current ratio", "iRatio", { step: 0.01, decimalScale: 3 });
        case "pi_ES":
            if (fam === "switch" && tech === "dip_fix_coding_foil") {
                return <Text size="sm" c="dimmed">Nothing to enter: π_ES = 1 for dip-fix / coding switches.</Text>;
            }
            return (
                <Stack gap="xs">
                    <Group grow align="flex-start">
                        {num("U_rat — rated switching voltage (V)", fam === "relay" ? "relayURat" : "switchURat")}
                        {num("I_rat — rated current (A)", fam === "relay" ? "relayIRat" : "switchIRat", { step: 0.01 })}
                    </Group>
                    <Select label="Load type" data={LOADS} disabled={disabled}
                        value={fam === "relay" ? f.relayLoad : f.switchLoad}
                        onChange={(v) => set(fam === "relay"
                            ? { relayLoad: (v as IecForm["relayLoad"]) || "resistive" }
                            : { switchLoad: (v as IecForm["switchLoad"]) || "resistive" })} />
                    {((fam === "relay" && tech === "general_purpose") || (fam === "switch" && tech === "higher_load")) && (
                        <Group grow align="flex-end">
                            <Select label="Current type" data={CURRENT} disabled={disabled}
                                value={fam === "relay" ? f.relayCurrentType : f.switchCurrentType}
                                onChange={(v) => set(fam === "relay"
                                    ? { relayCurrentType: (v as "dc" | "ac") || "dc" }
                                    : { switchCurrentType: (v as "dc" | "ac") || "dc" })} />
                            <Checkbox label="Gold (Au) coating" disabled={disabled}
                                checked={fam === "relay" ? f.relayAuCoating : f.switchAuCoating}
                                onChange={(e) => set(fam === "relay"
                                    ? { relayAuCoating: e.currentTarget.checked }
                                    : { switchAuCoating: e.currentTarget.checked })} />
                        </Group>
                    )}
                    {fam === "relay" && tech === "automotive" && (
                        <Checkbox label="Tungsten pre-contact" checked={f.relayTungsten} disabled={disabled}
                            onChange={(e) => set({ relayTungsten: e.currentTarget.checked })} />
                    )}
                </Stack>
            );
        case "pi_S":
            return (
                <Group grow align="flex-start">
                    {num("S — switching rate (cycles/hour)", "relayS")}
                    {num("S_ref — reference rate (cycles/hour)", "relaySRef")}
                </Group>
            );
        case "k":
            return num("k — acceleration factor", "k", { description: "λ_op = λ_ref × k.", min: 0, step: 0.1 });
        case "lambda_op":
            return (
                <Stack gap="xs">
                    {num("λ_op (FIT)", "customLambdaOp", { description: "Entered directly; no derating is applied.", min: 0 })}
                    <Text size="xs" c="dimmed">Asserted π factors — optional (audit only)</Text>
                    {f.customFactors.map((row, i) => (
                        <Group key={i} gap="xs" align="flex-end">
                            <TextInput placeholder="pi_T" value={row.key} style={{ flex: 1 }} disabled={disabled}
                                onChange={(e) => set({ customFactors: f.customFactors.map((x, j) => (j === i ? { ...x, key: e.target.value } : x)) })} />
                            <NumberInput placeholder="2.0" value={row.value} step={0.1} style={{ flex: 1 }} disabled={disabled}
                                onChange={(v) => set({ customFactors: f.customFactors.map((x, j) => (j === i ? { ...x, value: v } : x)) })} />
                            <Button variant="subtle" color="gray" px="xs" disabled={disabled} aria-label="Remove factor"
                                onClick={() => set({ customFactors: f.customFactors.filter((_, j) => j !== i) })}>
                                <IconX size={16} />
                            </Button>
                        </Group>
                    ))}
                    <Group>
                        <Button variant="default" size="xs" leftSection={<IconPlus size={14} />} disabled={disabled}
                            onClick={() => set({ customFactors: [...f.customFactors, { key: "", value: "" }] })}>
                            Add factor
                        </Button>
                    </Group>
                    <Textarea label="Note — optional" value={f.customNote} autosize minRows={2} disabled={disabled}
                        onChange={(e) => set({ customNote: e.target.value })} />
                </Stack>
            );
        case "modes": {
            const mi = iecModeInput(ctx, c);
            if (!mi) return null;
            const value: FailureModeInput = {
                package_type: f.packageType || null, ceramic_class: f.ceramicClass || null,
                nominal_voltage_v: numOrNull(f.nominalVoltage), material: f.material || null,
            };
            return (
                <ModeInputField modeKey={mi} value={value} disabled={disabled}
                    onChange={(m) => set({
                        packageType: m.package_type ?? "", ceramicClass: m.ceramic_class ?? "",
                        nominalVoltage: m.nominal_voltage_v ?? "", material: m.material ?? "",
                    })} />
            );
        }
        default:
            return null;
    }
}
```

- [ ] **Step 3: Type-check and lint**

Run: `npx tsc --noEmit; echo $?`. Expected: `0`. If `set({ [field]: v } as Partial<IecForm>)` is rejected, keep the cast. Do not widen `IecForm`.
Run: `npx eslint components/reliability-standards/acceleration`. Expected: no errors.

- [ ] **Step 4: Commit**

```bash
git add components/reliability-standards/acceleration
git commit -q -F - <<'EOF'
Add the per-standard input columns for the factor accordions

SN 29500 and IEC 61709 inputs regrouped under the factor they feed, with
the per-component voltage entry, BOM hints and the inert golden-run tag.

Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>
EOF
```

---

### Task 11: Edit panel, Table (all), the step shell, and wiring the page

**Files:**
- Create, in `components/reliability-standards/acceleration/`: `EditPanel.tsx`, `AccelerationTable.tsx`, `AccelerationStep.tsx`
- Modify: `app/(main)/projects/[projectId]/reliability-standards/[documentId]/page.tsx` (the imports at L91–L92, and the Acceleration `Stepper.Step` body at ~L485–L504)
- Delete: `components/reliability-standards/Phase2Operating.tsx`, `components/reliability-standards/Phase2SpecOperating.tsx`
- Modify: `lib/dev/reliabilityRandomFill.ts` (header comment only)

**Interfaces:**
- Consumes: everything from Tasks 5 to 10, plus `BreakdownDetails`, `needsOperatingComponentPick`, `operatingInputsKind`, and `reliabilityStandardsApi` (`getOperatingTaxonomy`, `getFactorModels`, `updateComponent`).
- Produces: `AccelerationStep({ document, components, catalogue, taxonomy, baseTaxonomy, isReadOnly, onChanged })`. These are the same props the page passed before.

- [ ] **Step 1: Create `EditPanel.tsx`**

```tsx
// components/reliability-standards/acceleration/EditPanel.tsx
"use client";
/** The selected component (D1–D6, D11): header (name, value, part type), the
 *  equation strip, one accordion per factor, and Compute & save. */
import React from "react";
import { Accordion, Alert, Anchor, Badge, Button, Group, Stack, Text } from "@mantine/core";
import { IconAlertCircle, IconAlertTriangle, IconCalculator } from "@tabler/icons-react";
import type { FailureRateBreakdown, ReliabilityComponent } from "@/types/reliabilityStandards";
import { formatFIT } from "@/types/reliabilityStandards";
import { formulaLines, type RowState, type SectionMeta, sectionStatus, splitWarnings } from "@/lib/acceleration/sections";
import type { Gap, SectionKey } from "@/lib/acceleration/types";
import { prettyMessage } from "@/components/reliability-standards/BreakdownDetails";
import { EquationStrip, type EquationTerm } from "./EquationStrip";
import { FactorAccordion } from "./FactorAccordion";

const FACTOR_TERMS = new Set<SectionKey>(["k", "pi_T", "pi_U", "pi_I", "pi_Q", "pi_D", "pi_ES", "pi_S", "pi_W"]);

export function EditPanel(props: {
    component: ReliabilityComponent;
    partType: string | null;
    bracketed: boolean;
    sections: SectionKey[];
    metas: Partial<Record<SectionKey, SectionMeta>>;
    modelNote: string | null;
    gaps: Gap[];
    breakdown: FailureRateBreakdown | null;
    lambdaRef: number | null;
    optionalOn: boolean;
    openKeys: SectionKey[];
    onOpenKeys: (keys: SectionKey[]) => void;
    renderInputs: (key: SectionKey) => React.ReactNode;
    above?: React.ReactNode;
    state: RowState;
    storedLambda: number | null;
    saving: boolean;
    error: string | null;
    previewError: string | null;
    isReadOnly: boolean;
    onSave: () => void;
    onOpenDrawer: () => void;
}) {
    const { component: c, sections, metas, gaps, breakdown } = props;
    const { bySection, general } = splitWarnings(breakdown?.warnings ?? [], sections);
    const baseGaps = gaps.filter((g) => g.step === "base");
    const opGaps = gaps.filter((g) => g.step === "operating");
    const terms: EquationTerm[] = sections
        .filter((k) => FACTOR_TERMS.has(k) && !metas[k]?.recordedOnly && (k !== "pi_W" || props.optionalOn))
        .map((k) => ({
            key: k, symbol: metas[k]?.symbol ?? k,
            value: typeof breakdown?.factors?.[k] === "number" ? (breakdown.factors[k] as number) : null,
            needs: gaps.some((g) => g.section === k),
        }));
    const jump = (k: SectionKey) => {
        if (!props.openKeys.includes(k)) props.onOpenKeys([...props.openKeys, k]);
        requestAnimationFrame(() => document.getElementById(`acc-${k}`)?.scrollIntoView({ behavior: "smooth", block: "nearest" }));
    };
    const stateBadge = props.state === "needs" ? <Badge color="orange" variant="light">{gaps.length} to enter</Badge>
        : props.state === "unsaved" ? <Badge color="gray" variant="light">changed · not saved</Badge>
        : props.state === "ready" ? <Badge color="gray" variant="light">ready · not computed</Badge>
        : <Badge color="green" variant="light">computed</Badge>;

    return (
        <Stack gap="md">
            <Group justify="space-between" align="flex-start" wrap="nowrap">
                <div style={{ minWidth: 0 }}>
                    <Group gap={8}>
                        <Text fw={700} size="lg">{c.name}</Text>
                        {c.valueModel && <Badge variant="outline" color="gray" style={{ textTransform: "none" }}>{c.valueModel}</Badge>}
                    </Group>
                    <Group gap={8} mt={4}>
                        <Text size="sm">Part type: <b>{props.partType ?? "— choose it in the Base step —"}</b></Text>
                        {props.bracketed && <Badge size="xs" color="yellow" variant="light">little operating experience</Badge>}
                    </Group>
                </div>
                <Stack gap={4} align="flex-end" style={{ flexShrink: 0 }}>
                    <Group gap={6} align="baseline">
                        <Text fz={26} fw={700} lh={1}>{breakdown ? formatFIT(breakdown.lambda_op) : "—"}</Text>
                        <Text size="sm" c="dimmed">FIT</Text>
                    </Group>
                    {stateBadge}
                </Stack>
            </Group>

            {baseGaps.length > 0 && (
                <Alert color="yellow" variant="light" icon={<IconAlertCircle size={16} />}>
                    Set in the Base failure rate step: {baseGaps.map((g) => g.label).join(", ")}
                </Alert>
            )}
            {props.above}

            <EquationStrip lambdaRef={breakdown?.lambda_ref ?? props.lambdaRef} lambdaRefSource="from the Base step"
                terms={terms} lambdaOp={breakdown?.lambda_op ?? null} entered={sections.includes("lambda_op")} onJump={jump} />

            {terms.length === 0 && props.modelNote && !sections.includes("lambda_op") && (
                <Alert color="gray" variant="light">{props.modelNote}</Alert>
            )}
            {general.map((w, i) => (
                <Alert key={i} color="yellow" variant="light" icon={<IconAlertTriangle size={16} />}>
                    <Text size="sm">{prettyMessage(w)}</Text>
                </Alert>
            ))}

            <Accordion multiple variant="separated" radius="md" value={props.openKeys}
                onChange={(v) => props.onOpenKeys(v as SectionKey[])}>
                {sections.map((k) => {
                    const meta = metas[k];
                    if (!meta) return null;
                    return (
                        <FactorAccordion key={k} meta={meta}
                            status={sectionStatus(meta, gaps, breakdown, props.optionalOn)}
                            warnings={bySection[k] ?? []} formula={formulaLines(k, breakdown, meta)}>
                            {props.renderInputs(k)}
                        </FactorAccordion>
                    );
                })}
            </Accordion>

            <Group justify="space-between" wrap="wrap">
                <Group gap="sm">
                    <Button leftSection={<IconCalculator size={16} />} onClick={props.onSave} loading={props.saving}
                        disabled={props.isReadOnly || gaps.length > 0}>
                        Compute &amp; save
                    </Button>
                    {opGaps.length > 0 ? (
                        <Text size="sm" c="orange">Missing: {opGaps.map((g) => g.label).join(", ")}</Text>
                    ) : props.state === "unsaved" && props.storedLambda !== null ? (
                        <Text size="sm" c="dimmed">Changed since last save (was {formatFIT(props.storedLambda)} FIT)</Text>
                    ) : null}
                    {props.previewError && <Text size="sm" c="red">Preview: {props.previewError}</Text>}
                </Group>
                <Group gap="xs">
                    <Anchor size="sm" onClick={() => props.onOpenKeys(sections)}>Expand all</Anchor>
                    <Text c="dimmed">·</Text>
                    <Anchor size="sm" onClick={() => props.onOpenKeys([])}>Collapse all</Anchor>
                    <Text c="dimmed">·</Text>
                    <Anchor size="sm" onClick={props.onOpenDrawer} c={breakdown ? undefined : "dimmed"}>Full calculation</Anchor>
                </Group>
            </Group>
            {props.error && <Alert color="red" icon={<IconAlertCircle size={16} />} title="Cannot compute">{props.error}</Alert>}
        </Stack>
    );
}
```

- [ ] **Step 2: Create `AccelerationTable.tsx`**

```tsx
// components/reliability-standards/acceleration/AccelerationTable.tsx
"use client";
/** Table (all) — the bulk editor (D7). Single-field inputs edit inline; the
 *  rest show a summary and an "edit →" link. Ticked rows take a bulk value
 *  only where their model uses that input. */
import React, { useState } from "react";
import { Anchor, Badge, Button, Checkbox, Group, NumberInput, Paper, SegmentedControl, Table, Text } from "@mantine/core";
import { IconAlertTriangle } from "@tabler/icons-react";
import { formatFIT } from "@/types/reliabilityStandards";
import type { Num } from "@/lib/acceleration/num";
import type { RowState } from "@/lib/acceleration/sections";
import type { BulkField, Cell, CellKey, SectionKey } from "@/lib/acceleration/types";
import { fmtPi } from "./FactorAccordion";

export interface TableRow {
    id: string;
    name: string;
    value: string | null;
    partType: string | null;
    cells: Partial<Record<CellKey, Cell>>;
    summary: { theta: string | null; voltage: string | null };
    factors: Record<string, number> | null;
    needs: SectionKey[];
    lambdaOp: number | null;
    state: RowState;
    gapCount: number;
    warningCount: number;
}

const PI_LABEL: Partial<Record<SectionKey, string>> = {
    pi_T: "π_T", pi_U: "π_U", pi_I: "π_I", pi_Q: "π_Q", pi_D: "π_D", pi_ES: "π_ES", pi_S: "π_S", pi_W: "π_W", k: "k",
};

export function AccelerationTable({ rows, piKeys, showGradeDrift, checked, onChecked, onCell, onBulk, onEdit, isReadOnly }: {
    rows: TableRow[];
    piKeys: SectionKey[];
    showGradeDrift: boolean;
    checked: Set<string>;
    onChecked: (next: Set<string>) => void;
    onCell: (id: string, key: CellKey, value: Num | null) => void;
    onBulk: (field: BulkField, value: Num) => void;
    onEdit: (id: string) => void;
    isReadOnly: boolean;
}) {
    const [bulkTheta, setBulkTheta] = useState<Num>("");
    const toggle = (id: string) => {
        const next = new Set(checked);
        if (next.has(id)) next.delete(id); else next.add(id);
        onChecked(next);
    };
    const numCell = (r: TableRow, key: CellKey, step?: number) => {
        const cell = r.cells[key];
        return cell ? (
            <NumberInput size="xs" w={84} value={cell.value ?? ""} step={step} disabled={isReadOnly}
                onChange={(v) => onCell(r.id, key, v)} />
        ) : null;
    };
    const optCell = (r: TableRow, key: CellKey) => {
        const cell = r.cells[key];
        return cell ? (
            <SegmentedControl size="xs" value={(cell.value as string | null) ?? ""} disabled={isReadOnly}
                data={(cell.options ?? []).map((o) => ({ value: o, label: o }))} onChange={(v) => onCell(r.id, key, v)} />
        ) : <Text c="dimmed">—</Text>;
    };

    return (
        <Paper withBorder radius="md" p="md">
            <Group gap="sm" mb="sm" wrap="wrap">
                {checked.size > 0 ? (
                    <>
                        <Text size="sm" fw={600}>{checked.size} selected</Text>
                        <NumberInput size="xs" w={90} placeholder="θ (°C)" value={bulkTheta} onChange={setBulkTheta} disabled={isReadOnly} />
                        <Button size="xs" variant="default" disabled={isReadOnly || bulkTheta === ""}
                            onClick={() => onBulk("theta", bulkTheta)}>Set θ</Button>
                        {showGradeDrift && (
                            <>
                                <Text size="sm" c="dimmed">Grade</Text>
                                {["LL", "GP"].map((g) => (
                                    <Button key={g} size="xs" variant="default" disabled={isReadOnly} onClick={() => onBulk("grade", g)}>{g}</Button>
                                ))}
                                <Text size="sm" c="dimmed">Drift</Text>
                                {["no", "yes"].map((d) => (
                                    <Button key={d} size="xs" variant="default" disabled={isReadOnly} onClick={() => onBulk("drift", d)}>{d}</Button>
                                ))}
                            </>
                        )}
                        <Text size="xs" c="dimmed">applies only where the part&apos;s model uses the input</Text>
                        <Anchor size="sm" onClick={() => onChecked(new Set())}>Clear</Anchor>
                    </>
                ) : (
                    <>
                        <Text size="sm" c="dimmed">Tick rows to set θ{showGradeDrift ? ", quality grade or drift" : ""} on all of them at once.</Text>
                        <Anchor size="sm" onClick={() => onChecked(new Set(rows.filter((r) => r.state === "needs").map((r) => r.id)))}>
                            Select all needing input
                        </Anchor>
                    </>
                )}
            </Group>
            <div style={{ overflowX: "auto" }}>
                <Table striped highlightOnHover verticalSpacing="xs">
                    <Table.Thead>
                        <Table.Tr>
                            <Table.Th w={32}>
                                <Checkbox aria-label="Select all" checked={rows.length > 0 && checked.size === rows.length}
                                    onChange={(e) => onChecked(e.currentTarget.checked ? new Set(rows.map((r) => r.id)) : new Set())} />
                            </Table.Th>
                            <Table.Th>Component</Table.Th><Table.Th>Part type</Table.Th>
                            <Table.Th>θ (°C)</Table.Th><Table.Th>Voltage</Table.Th>
                            {showGradeDrift && (<><Table.Th>Grade</Table.Th><Table.Th>Drift</Table.Th></>)}
                            {piKeys.map((k) => <Table.Th key={k}>{PI_LABEL[k] ?? k}</Table.Th>)}
                            <Table.Th>λ_op (FIT)</Table.Th><Table.Th>Status</Table.Th><Table.Th />
                        </Table.Tr>
                    </Table.Thead>
                    <Table.Tbody>
                        {rows.map((r) => (
                            <Table.Tr key={r.id}>
                                <Table.Td><Checkbox aria-label={`Select ${r.name}`} checked={checked.has(r.id)} onChange={() => toggle(r.id)} /></Table.Td>
                                <Table.Td><Text size="sm" fw={600}>{r.name}</Text>{r.value && <Text size="xs" c="dimmed">{r.value}</Text>}</Table.Td>
                                <Table.Td><Text size="xs" c="dimmed" maw={220} truncate>{r.partType ?? "—"}</Text></Table.Td>
                                <Table.Td>{numCell(r, "theta") ?? <Text size="xs" c="dimmed">{r.summary.theta ?? "—"}</Text>}</Table.Td>
                                <Table.Td>{numCell(r, "ratio", 0.05) ?? numCell(r, "u", 0.1)
                                    ?? <Text size="xs" c="dimmed">{r.summary.voltage ?? "—"}</Text>}</Table.Td>
                                {showGradeDrift && (<><Table.Td>{optCell(r, "grade")}</Table.Td><Table.Td>{optCell(r, "drift")}</Table.Td></>)}
                                {piKeys.map((k) => (
                                    <Table.Td key={k} ff="monospace">
                                        {typeof r.factors?.[k] === "number" ? fmtPi(r.factors[k])
                                            : r.needs.includes(k) ? <Text span c="orange">?</Text> : <Text span c="dimmed">—</Text>}
                                    </Table.Td>
                                ))}
                                <Table.Td>
                                    <Group gap={4} wrap="nowrap">
                                        <Text fw={600}>{r.lambdaOp === null ? "—" : formatFIT(r.lambdaOp)}</Text>
                                        {r.warningCount > 0 && <IconAlertTriangle size={14} color="var(--mantine-color-yellow-6)" />}
                                    </Group>
                                </Table.Td>
                                <Table.Td>
                                    {r.state === "needs" ? <Badge size="sm" color="orange" variant="light">{r.gapCount} to enter</Badge>
                                        : r.state === "unsaved" ? <Badge size="sm" color="gray" variant="light">unsaved</Badge>
                                        : r.state === "ready" ? <Badge size="sm" color="gray" variant="light">ready</Badge>
                                        : <Badge size="sm" color="green" variant="light">computed</Badge>}
                                </Table.Td>
                                <Table.Td><Anchor size="sm" onClick={() => onEdit(r.id)}>edit →</Anchor></Table.Td>
                            </Table.Tr>
                        ))}
                    </Table.Tbody>
                </Table>
            </div>
        </Paper>
    );
}
```

- [ ] **Step 3: Create `AccelerationStep.tsx`**

```tsx
// components/reliability-standards/acceleration/AccelerationStep.tsx
"use client";
/**
 * Step 3 — Acceleration factors (feature 7). One step for every operating-input
 * kind: the adapter (spec for SN 29500, iec for IEC 61709 / Custom / sources)
 * holds all per-standard logic; this shell holds state.
 *
 *   forms  per component id, so edits survive switching rows and list refreshes
 *   dirty  edited since the last successful save (D14) -- only a save clears it
 *   previews  live values from the stateless calculator for complete rows that
 *             are edited or never computed (D6); nothing is stored until
 *             Compute & save, whose server result is authoritative
 *   models  factor-model descriptions for the "From the standard" column (D2)
 */
import React, { useEffect, useMemo, useRef, useState } from "react";
import { Alert, Anchor, Button, Drawer, Group, Paper, ScrollArea, SegmentedControl, Stack, Text, ThemeIcon } from "@mantine/core";
import { IconAlertCircle, IconCalculator, IconCircleDashed, IconInfoCircle } from "@tabler/icons-react";
import { notifications } from "@mantine/notifications";
import type {
    BaseComponentType, BaseTaxonomyResponse, ComponentType, FactorModel, FailureRateRequest,
    OperatingTaxonomyResponse, ReliabilityComponent, ReliabilityDocument, StandardsCatalogue, TaxonomyResponse,
} from "@/types/reliabilityStandards";
import { findBaseSubtype } from "@/types/reliabilityStandards";
import { reliabilityStandardsApi } from "@/lib/api/reliabilityStandards";
import { needsOperatingComponentPick, operatingInputsKind } from "@/lib/standards/catalogue";
import { type SpecForm, specAdapter } from "@/lib/acceleration/specAdapter";
import { type IecForm, iecAdapter } from "@/lib/acceleration/iecAdapter";
import { applyBulk } from "@/lib/acceleration/bulk";
import {
    defaultOpenSections, rowState, sectionMeta, type SectionMeta, shownBreakdown, sortSections,
} from "@/lib/acceleration/sections";
import type { Num } from "@/lib/acceleration/num";
import type { Adapter, AdapterContext, BulkField, CellKey, Gap, SectionKey } from "@/lib/acceleration/types";
import { BreakdownDetails } from "@/components/reliability-standards/BreakdownDetails";
import { AccelerationTable, type TableRow } from "./AccelerationTable";
import { ComponentList, type ListFilter, type ListRow } from "./ComponentList";
import { EditPanel } from "./EditPanel";
import { IecSectionInputs } from "./IecSectionInputs";
import { SpecOperatingPick, SpecSectionInputs } from "./SpecSectionInputs";
import { previewFor, usePreviewMap } from "./usePreviewMap";

type AnyForm = SpecForm | IecForm;
const tripleKey = (t: ComponentType) => `${t.component_class}|${t.technology}|${t.subtype}`;
const PI_KEYS: SectionKey[] = ["k", "pi_T", "pi_U", "pi_I", "pi_Q", "pi_D", "pi_ES", "pi_S", "pi_W"];

interface BulkReport {
    computed: { id: string; name: string; lambdaOp: number | null }[];
    blocked: { id: string; name: string; gaps: Gap[] }[];
    failed: { id: string; name: string; error: string }[];
    cancelled: boolean;
}

interface Props {
    document: ReliabilityDocument;
    components: ReliabilityComponent[];
    catalogue: StandardsCatalogue;
    taxonomy: TaxonomyResponse | null;
    baseTaxonomy: BaseTaxonomyResponse | null;
    isReadOnly: boolean;
    onChanged: () => void;
}

export function AccelerationStep({ document, components, catalogue, taxonomy, baseTaxonomy, isReadOnly, onChanged }: Props) {
    const kind = operatingInputsKind(catalogue, document.operatingNorm) === "spec" ? "spec" : "iec";
    const adapter = (kind === "spec" ? specAdapter : iecAdapter) as unknown as Adapter<AnyForm>;
    const [opTax, setOpTax] = useState<OperatingTaxonomyResponse | null>(null);
    const [opTaxError, setOpTaxError] = useState<string | null>(null);
    const [models, setModels] = useState<Record<string, FactorModel>>({});
    const [forms, setForms] = useState<Record<string, AnyForm>>({});
    const [dirty, setDirty] = useState<Record<string, boolean>>({});
    const [open, setOpen] = useState<Record<string, SectionKey[]>>({});
    const [selectedId, setSelectedId] = useState<string | null>(null);
    const [view, setView] = useState<"edit" | "table">("edit");
    const [filter, setFilter] = useState<ListFilter>("all");
    const [query, setQuery] = useState("");
    const [checked, setChecked] = useState<Set<string>>(new Set());
    const [saving, setSaving] = useState<string | null>(null);
    const [errors, setErrors] = useState<Record<string, string | null>>({});
    const [drawerFor, setDrawerFor] = useState<string | null>(null);
    const [bulkProgress, setBulkProgress] = useState<{ done: number; total: number } | null>(null);
    const [bulkReport, setBulkReport] = useState<BulkReport | null>(null);
    const cancelBulk = useRef(false);

    useEffect(() => {
        if (kind !== "spec") return;
        let cancelled = false;
        reliabilityStandardsApi.getOperatingTaxonomy(document.operatingNorm)
            .then((t) => { if (!cancelled) setOpTax(t); })
            .catch((e: unknown) => { if (!cancelled) setOpTaxError(e instanceof Error ? e.message : String(e)); });
        return () => { cancelled = true; };
    }, [kind, document.operatingNorm]);

    const ctx: AdapterContext = useMemo(
        () => ({ document, catalogue, taxonomy, baseTaxonomy, opTax }),
        [document, catalogue, taxonomy, baseTaxonomy, opTax]);

    const rows = components.map((c) => {
        const f = adapter.sync(ctx, c, forms[c.id] ?? adapter.init(ctx, c));
        const gaps = adapter.gaps(ctx, c, f);
        return {
            c, f, gaps,
            sections: sortSections(adapter.sections(ctx, c, f)),
            request: gaps.length === 0 ? adapter.build(ctx, c, f) : null,
            triple: adapter.modelTriple(ctx, c, f),
        };
    });

    const previews = usePreviewMap(Object.fromEntries(rows.map((r) =>
        [r.c.id, r.request && (dirty[r.c.id] || r.c.status !== "computed") ? r.request : null])));

    // Factor models for the "From the standard" column, fetched for the triples
    // not yet loaded. A failure only leaves that column showing its fallback.
    const missingModels = [...new Set(rows.map((r) => r.triple).filter((t): t is ComponentType => !!t)
        .map(tripleKey).filter((k) => !models[k]))].sort().join(",");
    useEffect(() => {
        if (!missingModels) return;
        const need = missingModels.split(",").map((k) => {
            const [component_class, technology, subtype] = k.split("|");
            return { component_class, technology, subtype };
        });
        let cancelled = false;
        reliabilityStandardsApi.getFactorModels(document.operatingNorm, need)
            .then((res) => {
                if (!cancelled) setModels((m) => ({ ...m, ...Object.fromEntries(res.models.map((x) => [tripleKey(x), x])) }));
            })
            .catch(() => { /* fallback text stays; the step still computes */ });
        return () => { cancelled = true; };
    }, [missingModels, document.operatingNorm]);

    const markDirty = (ids: string[]) =>
        setDirty((d) => ({ ...d, ...Object.fromEntries(ids.map((id) => [id, true])) }));
    const patchForm = (c: ReliabilityComponent, p: Partial<AnyForm>) => {
        setForms((fs) => ({ ...fs, [c.id]: { ...adapter.sync(ctx, c, fs[c.id] ?? adapter.init(ctx, c)), ...p } as AnyForm }));
        markDirty([c.id]);
        setErrors((e) => ({ ...e, [c.id]: null }));
    };
    const setCell = (id: string, key: CellKey, value: Num | null) => {
        const c = components.find((x) => x.id === id);
        if (!c) return;
        setForms((fs) => ({ ...fs, [id]: adapter.setCell(ctx, c, adapter.sync(ctx, c, fs[id] ?? adapter.init(ctx, c)), key, value) }));
        markDirty([id]);
    };

    const save = async (id: string): Promise<boolean> => {
        const r = rows.find((x) => x.c.id === id);
        if (!r?.request) return false;
        setSaving(id);
        try {
            await reliabilityStandardsApi.updateComponent(id, { request: r.request });
            setDirty((d) => ({ ...d, [id]: false }));
            return true;
        } catch (e) {
            setErrors((x) => ({ ...x, [id]: e instanceof Error ? e.message : "Compute failed" }));
            return false;
        } finally {
            setSaving(null);
        }
    };
    const saveOne = async (c: ReliabilityComponent) => {
        if (await save(c.id)) {
            notifications.show({ title: "Computed", message: `"${c.name}" saved.`, color: "green" });
            onChanged();
        }
    };

    // Bulk compute, sequential (one engine-on-write PATCH at a time), lifted from
    // Phase2Operating: blocked rows are reported, never sent; a failure does not
    // stop the batch; onChanged() fires once at the end.
    const runBulk = async (scope: "ready" | "all") => {
        const targets = rows.filter((r) => scope === "all" || r.c.status !== "computed" || dirty[r.c.id]);
        const report: BulkReport = { computed: [], blocked: [], failed: [], cancelled: false };
        const runnable = targets.filter((r) => {
            if (r.gaps.length) report.blocked.push({ id: r.c.id, name: r.c.name, gaps: r.gaps });
            return r.gaps.length === 0 && r.request !== null;
        });
        cancelBulk.current = false;
        setBulkReport(null);
        setBulkProgress({ done: 0, total: runnable.length });
        let wrote = false;
        for (let i = 0; i < runnable.length; i++) {
            if (cancelBulk.current) { report.cancelled = true; break; }
            const r = runnable[i];
            try {
                const updated = await reliabilityStandardsApi.updateComponent(r.c.id, { request: r.request as FailureRateRequest });
                report.computed.push({ id: r.c.id, name: r.c.name, lambdaOp: updated?.breakdown?.lambda_op ?? null });
                setDirty((d) => ({ ...d, [r.c.id]: false }));
                wrote = true;
            } catch (e) {
                const msg = e instanceof Error ? e.message : "Compute failed";
                report.failed.push({ id: r.c.id, name: r.c.name, error: msg });
                setErrors((x) => ({ ...x, [r.c.id]: msg }));
            }
            setBulkProgress({ done: i + 1, total: runnable.length });
        }
        setBulkProgress(null);
        setBulkReport(report);
        if (wrote) onChanged();
    };

    const bulkSet = (field: BulkField, value: Num) => {
        const ids = [...checked];
        const res = applyBulk(adapter, ctx, components, forms, ids, field, value);
        setForms(res.forms);
        markDirty(res.applied);
        const names = res.skipped.map((id) => components.find((c) => c.id === id)?.name ?? id).join(", ");
        const label = field === "theta" ? `θ = ${value} °C` : field === "grade" ? `Grade ${value}` : `Drift ${value}`;
        notifications.show({
            title: "Bulk edit",
            message: `${label} set on ${res.applied.length} of ${ids.length}${names ? ` · skipped ${names} (not in their model)` : ""}.`,
            color: res.applied.length ? "green" : "yellow",
        });
    };

    if (components.length === 0) {
        return (
            <Alert icon={<IconInfoCircle size={16} />} color="yellow" variant="light">
                No components yet. Add them in the Base failure rate step first.
            </Alert>
        );
    }
    if (opTaxError) return <Alert color="red" icon={<IconAlertCircle size={16} />}>{opTaxError}</Alert>;

    const view_ = (r: (typeof rows)[number]) => {
        const preview = previewFor(previews, r.c.id, r.request)?.breakdown ?? null;
        const shown = shownBreakdown(r.c, !!dirty[r.c.id], preview);
        const state = rowState(r.c, r.gaps.length, !!dirty[r.c.id]);
        return { shown, state };
    };
    const listRows: ListRow[] = rows.map((r) => {
        const { shown, state } = view_(r);
        return { id: r.c.id, name: r.c.name, partType: adapter.partType(ctx, r.c, r.f), state,
                 gapCount: r.gaps.length, lambdaOp: shown?.lambda_op ?? null, warningCount: shown?.warnings?.length ?? 0 };
    });
    const sel = rows.find((r) => r.c.id === selectedId) ?? rows[0];
    const readyCount = rows.filter((r) => r.gaps.length === 0 && (r.c.status !== "computed" || dirty[r.c.id])).length;
    const computedCount = rows.filter((r) => r.c.status === "computed" && !dirty[r.c.id]).length;
    const needCount = rows.filter((r) => r.gaps.length > 0).length;

    const renderPanel = () => {
        const { shown, state } = view_(sel);
        const model = sel.triple ? models[tripleKey(sel.triple)] ?? null : null;
        const metas: Partial<Record<SectionKey, SectionMeta>> = Object.fromEntries(
            sel.sections.map((k) => [k, sectionMeta(k, model)]));
        // D1 default: the sections with gaps in the component's STORED state (its
        // initial form), so an accordion does not snap shut while being filled.
        // Pure -- no ref read or written during render (react-hooks/refs).
        const initialGaps = adapter.gaps(ctx, sel.c, adapter.init(ctx, sel.c));
        const openKeys = open[sel.c.id] ?? defaultOpenSections(sel.sections, initialGaps);
        const base = sel.c.request?.base_component as BaseComponentType | undefined;
        const renderInputs = (k: SectionKey) => kind === "spec" ? (
            <SpecSectionInputs section={k} ctx={ctx} c={sel.c} f={sel.f as SpecForm} gaps={sel.gaps}
                set={(p) => patchForm(sel.c, p)} disabled={isReadOnly} />
        ) : (
            <IecSectionInputs section={k} ctx={ctx} c={sel.c} f={sel.f as IecForm} gaps={sel.gaps}
                set={(p) => patchForm(sel.c, p)} disabled={isReadOnly} />
        );
        return (
            <EditPanel
                component={sel.c}
                partType={adapter.partType(ctx, sel.c, sel.f)}
                bracketed={kind === "spec" && !!findBaseSubtype(baseTaxonomy, base ?? null)?.bracketed}
                sections={sel.sections}
                metas={metas}
                modelNote={model?.note ?? null}
                gaps={sel.gaps}
                breakdown={shown}
                lambdaRef={adapter.lambdaRef(ctx, sel.c, sel.f)}
                optionalOn={kind === "spec" && (sel.f as SpecForm).intermittent}
                openKeys={openKeys}
                onOpenKeys={(keys) => setOpen((o) => ({ ...o, [sel.c.id]: keys }))}
                renderInputs={renderInputs}
                above={kind === "spec" && needsOperatingComponentPick(catalogue, document)
                    ? <SpecOperatingPick ctx={ctx} c={sel.c} f={sel.f as SpecForm}
                        set={(p) => patchForm(sel.c, p)} disabled={isReadOnly} />
                    : undefined}
                state={state}
                storedLambda={sel.c.breakdown?.lambda_op ?? null}
                saving={saving === sel.c.id}
                error={errors[sel.c.id] ?? null}
                previewError={previewFor(previews, sel.c.id, sel.request)?.error ?? null}
                isReadOnly={isReadOnly || bulkProgress !== null}
                onSave={() => saveOne(sel.c)}
                onOpenDrawer={() => shown && setDrawerFor(sel.c.id)}
            />
        );
    };

    const tableRows: TableRow[] = rows.map((r) => {
        const { shown, state } = view_(r);
        return {
            id: r.c.id, name: r.c.name, value: r.c.valueModel, partType: adapter.partType(ctx, r.c, r.f),
            cells: adapter.cells(ctx, r.c, r.f), summary: adapter.summary(ctx, r.c, r.f),
            factors: shown?.factors ?? null, needs: [...new Set(r.gaps.map((g) => g.section).filter((s): s is SectionKey => !!s))],
            lambdaOp: shown?.lambda_op ?? null, state, gapCount: r.gaps.length, warningCount: shown?.warnings?.length ?? 0,
        };
    });
    const piKeys = PI_KEYS.filter((k) => rows.some((r) => r.sections.includes(k)));
    const drawerRow = rows.find((r) => r.c.id === drawerFor);
    const drawerBreakdown = drawerRow ? view_(drawerRow).shown : null;

    return (
        <Stack gap="md">
            <Group justify="space-between" wrap="nowrap">
                <Group gap="sm" wrap="nowrap">
                    <SegmentedControl value={view} onChange={(v) => setView(v as "edit" | "table")}
                        data={[{ label: "Edit", value: "edit" }, { label: "Table (all)", value: "table" }]} />
                    <Text size="sm" c="dimmed">
                        {bulkProgress ? `Computing ${bulkProgress.done} of ${bulkProgress.total}…`
                            : `${computedCount} of ${rows.length} computed${readyCount ? ` · ${readyCount} ready` : ""}${needCount ? ` · ${needCount} need input` : ""}`}
                    </Text>
                </Group>
                <Group gap="sm" wrap="nowrap">
                    {bulkProgress ? (
                        <Button size="xs" variant="default" onClick={() => { cancelBulk.current = true; }}>Stop</Button>
                    ) : (
                        <>
                            <Button size="xs" leftSection={<IconCalculator size={14} />} onClick={() => runBulk("ready")}
                                disabled={isReadOnly || readyCount === 0}>
                                Compute all ready ({readyCount})
                            </Button>
                            {computedCount > 0 && (
                                <Button size="xs" variant="subtle" onClick={() => runBulk("all")} disabled={isReadOnly}>Recompute all</Button>
                            )}
                        </>
                    )}
                </Group>
            </Group>

            {bulkReport && (
                <Paper withBorder radius="md" p="sm">
                    <Group justify="space-between" wrap="nowrap">
                        <Text size="sm" fw={600}>
                            {bulkReport.cancelled ? "Stopped" : "Done"} — {bulkReport.computed.length} computed
                            {bulkReport.blocked.length > 0 && ` · ${bulkReport.blocked.length} need input`}
                            {bulkReport.failed.length > 0 && ` · ${bulkReport.failed.length} failed`}
                        </Text>
                        <Button variant="subtle" size="compact-xs" onClick={() => setBulkReport(null)}>Dismiss</Button>
                    </Group>
                    {(bulkReport.blocked.length > 0 || bulkReport.failed.length > 0) && (
                        <ScrollArea.Autosize mah={220} mt="xs">
                            <Stack gap={6}>
                                {bulkReport.blocked.map((b) => (
                                    <Group key={b.id} gap={8} wrap="nowrap">
                                        <ThemeIcon variant="light" color="orange" size="sm" radius="xl"><IconCircleDashed size={13} /></ThemeIcon>
                                        <Text size="xs" style={{ flex: 1 }}><b>{b.name}</b> — {b.gaps.map((g) => g.label).join(", ")}</Text>
                                        <Anchor size="xs" onClick={() => { setSelectedId(b.id); setView("edit"); }}>fix →</Anchor>
                                    </Group>
                                ))}
                                {bulkReport.failed.map((f) => (
                                    <Group key={f.id} gap={8} wrap="nowrap">
                                        <ThemeIcon variant="light" color="red" size="sm" radius="xl"><IconAlertCircle size={13} /></ThemeIcon>
                                        <Text size="xs" style={{ flex: 1 }}><b>{f.name}</b> — {f.error}</Text>
                                        <Anchor size="xs" onClick={() => { setSelectedId(f.id); setView("edit"); }}>open →</Anchor>
                                    </Group>
                                ))}
                            </Stack>
                        </ScrollArea.Autosize>
                    )}
                </Paper>
            )}

            {view === "edit" ? (
                <Group align="flex-start" gap="md" wrap="nowrap">
                    <ComponentList rows={listRows} selectedId={sel.c.id} onSelect={setSelectedId}
                        filter={filter} onFilter={setFilter} query={query} onQuery={setQuery} />
                    <Paper withBorder radius="md" p="lg" style={{ flex: 1, minWidth: 0 }}>{renderPanel()}</Paper>
                </Group>
            ) : (
                <AccelerationTable rows={tableRows} piKeys={piKeys} showGradeDrift={kind === "spec"}
                    checked={checked} onChecked={setChecked} onCell={setCell} onBulk={bulkSet}
                    onEdit={(id) => { setSelectedId(id); setView("edit"); }} isReadOnly={isReadOnly || bulkProgress !== null} />
            )}

            <Drawer opened={drawerFor !== null && !!drawerBreakdown} onClose={() => setDrawerFor(null)} position="right" size="md"
                title={drawerRow ? `Calculation details — ${drawerRow.c.name}` : "Calculation details"}>
                {drawerBreakdown && <BreakdownDetails breakdown={drawerBreakdown} valueModel={drawerRow?.c.valueModel} />}
            </Drawer>
        </Stack>
    );
}
```

- [ ] **Step 4: Wire the page, and delete the two old steps**

In `app/(main)/projects/[projectId]/reliability-standards/[documentId]/page.tsx`:
- Replace the two imports
  ```tsx
  import { Phase2Operating } from "@/components/reliability-standards/Phase2Operating";
  import { Phase2SpecOperating } from "@/components/reliability-standards/Phase2SpecOperating";
  ```
  with
  ```tsx
  import { AccelerationStep } from "@/components/reliability-standards/acceleration/AccelerationStep";
  ```
- Replace the whole `{operatingInputsKind(catalogue, document.operatingNorm) === "spec" ? ( <Phase2SpecOperating … /> ) : ( <Phase2Operating … /> )}` expression inside the "Acceleration factors" `Stepper.Step` with:
  ```tsx
                                <AccelerationStep
                                    document={document}
                                    components={components}
                                    catalogue={catalogue}
                                    taxonomy={taxonomy}
                                    baseTaxonomy={baseTaxonomy}
                                    isReadOnly={isReadOnly}
                                    onChanged={refreshComponents}
                                />
  ```
- If `operatingInputsKind` no longer has any use in `page.tsx`, remove it from the `@/lib/standards/catalogue` import.

Then run:
```bash
git rm -q components/reliability-standards/Phase2Operating.tsx components/reliability-standards/Phase2SpecOperating.tsx
```
In `lib/dev/reliabilityRandomFill.ts`, the header comment names `Phase2Operating`. Replace each `Phase2Operating.tsx` / `Phase2Operating's` reference in that comment with `lib/acceleration/iecAdapter.ts` / `the IEC adapter's`. Change nothing else.

- [ ] **Step 5: Type-check, lint and run the unit tests**

Run: `npx tsc --noEmit; echo $?`. Expected: `0`.
Run: `npx eslint components/reliability-standards/acceleration "app/(main)/projects/[projectId]/reliability-standards/[documentId]/page.tsx" lib/dev/reliabilityRandomFill.ts`
Expected: no errors in the new files, and no more errors in `page.tsx` than at the base.
Run: `npm run test:unit`. Expected: all pass.
Run: `grep -rn "Phase2Operating\|Phase2SpecOperating" app components lib --include=*.ts --include=*.tsx`. Expected: no import sites remain.

- [ ] **Step 6: Commit**

```bash
git add -A components/reliability-standards "app/(main)/projects/[projectId]/reliability-standards/[documentId]/page.tsx" lib/dev/reliabilityRandomFill.ts
git commit -q -F - <<'EOF'
Replace both acceleration steps with one accordion-per-factor step

Edit and Table (all) views over pure adapters for SN 29500 and IEC 61709;
live values from the stateless calculator, stored only on Compute & save.

Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>
EOF
```

---

### Task 12: End-to-end check in the running app, then docs

**Files:**
- Modify (backend worktree): `docs/planning/feature-07-acceleration-factors-redesign.md` (status), `docs/planning/README.md` (the row)

- [ ] **Step 1: Run the branch code.**
  - Stop anything already on ports 5011 and 3000.
  - Copy the git-ignored env files into the worktrees: `cp ../backend-reliability-standards/.env ../_wt-accel-backend/.env`, and `cp ../slikworks-frontend/.env.local ../_wt-accel-frontend/.env.local` if that file exists.
  - Start the backend from `_wt-accel-backend`: `PYTHONUTF8=1 PYTHONIOENCODING=utf-8 ../backend-reliability-standards/venv/Scripts/python -m uvicorn app.main:app --port 5011` (in the background).
  - Start the frontend from `_wt-accel-frontend`: `npm run dev` (in the background).
  - The project-level backend on port 5002 runs from its own repo, unchanged.
  - If Next refuses the `node_modules` junction, stop and report it. Do not run `npm install` in the main checkout.

- [ ] **Step 2: Browser checks (Claude in Chrome, in a new tab).** The SN document is `http://localhost:3000/projects/6aad89545a0938f8cc1007c6/reliability-standards/6ab444484a734dc32210e327`; go to Acceleration factors.
  1. C1 (computed): all accordions start closed. The strip reads `0.700 × 5.229 × 1.425 × 2.000 = 10.43`. Opening π_T shows "Reference θ₁ 40 °C" and "A · Ea₁ · Ea₂ 0.999 · 0.5 eV · 1.59 eV".
  2. U1: type U = 2.5. Within about a second π_U reads 0.819, λ_op reads 4.48, the state is "changed · not saved", and the π_U accordion shows the held-at-3-V warning. Nothing is saved: reload, and U1 is still 4.62. Put it back if you saved by mistake.
  3. A component with gaps (for example C2 before its inputs): only the accordions with gaps are open. The "from BOM" U_max tag appears where the row came from the BOM with a voltage.
  4. Table (all): tick three rows including F1, set θ = 65, and confirm the notice names F1 as skipped. Then reload without saving.
  5. The IEC document `http://localhost:3000/projects/6aad89545a0938f8cc1007c6/reliability-standards/6aad8d06aa8bf807e46b132b`: R1 shows π_T 0.335 and λ_op 0.134, and θ_ref reads "Table default (85 °C)".
  6. The console shows no errors.
  - Record any defect with its steps. Fix it on the branch with a new commit, then re-check.

- [ ] **Step 3: Docs and commit (backend worktree).** Set the feature doc's status to `**Status:** 🟢 Implemented (backend + frontend); verified in the browser (<date>).` and the README row to `🟢 Implemented (backend + frontend)`. Then:

```bash
git add docs/planning/README.md docs/planning/feature-07-acceleration-factors-redesign.md
git commit -q -F - <<'EOF'
Record the acceleration-step redesign as implemented

Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>
EOF
```

- [ ] **Step 4: Stop the servers and leave the worktrees in place.** Integrating the work (pushing both branches on top of `feature/collaboration` and `develop`, per the memory "push-targets-and-stacking") needs the user's go-ahead. When a worktree is finally removed, remove the frontend junction first: `cmd //c "rmdir C:\\...\\_wt-accel-frontend\\node_modules"`.

---

## Out of scope (tracked elsewhere)
- The golden-run backfill of U_op / P (feature 6 §5G, Q28–Q33). The fields already carry the inert tag.
- Bulk edit beyond θ / grade / drift. The user will discuss it later (D7).
