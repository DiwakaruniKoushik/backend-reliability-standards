# SN 29500 on a Pluggable Standards Architecture — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add SN 29500-4:2004-03 (all passive components) as a base-rate and acceleration-factor provider. Keep IEC 61709 Annex A as the failure-mode provider. Rebuild norm dispatch around a standards catalogue, so that a user can pick base, operating and modes providers independently and later standards (FIDES, MIL-HDBK) plug in additively.

**Architecture:**
- A pure-metadata **catalogue** (`app/standards/catalogue.py`) declares, for each standard, the axes it provides, its part vocabulary, and its capabilities. Models, service, API and frontend read the catalogue instead of comparing norm names.
- SN 29500 data lives in **schema-validated YAML** (`app/engine/data/sn29500/`). A spec-driven engine stage computes it from reusable **forms** (`app/engine/forms.py`).
- The existing IEC 62380 / IEC 61709 code is **wrapped by adapters, not rewritten** (`app/standards/providers.py`).
- The frontend fetches `GET /standards` and renders a new spec-driven operating step for SN.

**Tech Stack:** FastAPI, Pydantic v2, PyYAML, pytest (backend `backend-reliability-standards`). Next.js 16, Mantine v8, TypeScript (frontend `slikworks-frontend`).

**Spec:** `docs/planning/feature-06-sn29500-and-pluggable-standards.md`. Read **§5–§5E, decisions D1–D24, and Appendices A–C** before starting any task. The appendices are the data source of truth.

## Global Constraints

- The IEC 61709 / IEC 62380 numeric paths must not change. The existing golden suites must pass unchanged (D20, D18).
- **Baseline:** `python -m pytest -q` shows **14 failed / 1806 passed / 41 skipped** *before* any change. The 14 are pre-existing and unrelated (`tests/test_taxonomy.py::test_row_shape[key225..239]`, `test_taxonomy_nonempty`, `tests/test_taxonomy_endpoint.py::test_taxonomy_covers_every_triple`: stale `energy_device` / row-count expectations). **Do not fix them in this plan. Do not add new failures.**
- Do **not** touch `app/engine/families/capacitor.py:85` (the tantalum non-solid Ea₂). It is a separate change (D18).
- SN constants are exactly: `boltzmann_inv_ev: 11605`, `kelvin_offset: 273`, `theta_u_ref: 40` (D13).
- SN edition string, verbatim: `SN 29500-4:2004-03` (D10). No per-row table references.
- SN is **never** a modes provider (D4). The pivot vocabulary is `IEC61709` (D22).
- π_Q quality grade: `LL` = 1, `GP` = 2, **required, never defaulted** (D15).
- Below-table floors for SN: hold U/U_max at 0.1, and hold θ₂ at 25 °C for resistors and inductors; flag both (D16). Capacitor θ₂ below 20 °C: compute and flag (no hold).
- π_W is optional. W defaults to continuous (no-op). λ₀ = λ_ref · π_T(θ₀) literally (D17).
- SAW filter default mapping: `other_passive / filter / standard`, ambiguous, alternative `other_passive / saw_vco / standard` (D24).
- Ceramic `derives`: LDC → `{"ceramic_class": "class1"}`; MDC and HDC → `{"ceramic_class": "class2_3"}` (the `FailureModeInput` literal is `class2_3`).
- `app/models/*` must not import `app.engine` at module level. The catalogue is engine-free for exactly this reason.
- Backend commands run from `backend-reliability-standards/` with the venv active (`.\venv\Scripts\Activate.ps1`). Frontend commands run from `slikworks-frontend/`.
- Commits: the author email is already `koushik@safelinkinnovations.com` in both repos (required for Vercel). Verify with `git config user.email` before the first commit. End every commit message with `Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>`.

## Review Focus

1. **A stored 62380 / 61709 component must recompute to the identical number and flags after the refactor.** Pinned in Task 9 (`test_legacy_paths_unchanged`).
2. **A request that omits `operating_component` under SN base + SN operating must auto-fill it from `base_component`.** An old client or a BOM import will not know the new field. Pinned in Task 8.
3. **`lambda_ref = 0` (Custom base) with intermittent operation must not divide by zero.** π_W's λ₀/λ ratio is computed from factors, not rates. Pinned in Task 7 (`test_pi_w_with_zero_lambda_ref`).
4. **Supplying an input the chosen standard does not use** (duty cycle or quality grade under IEC 61709, `element_count` on a non-network part, θ_op on a Table 4 part) must produce a visible flag, never silence. Pinned in Tasks 6, 7 and 9.
5. **A custom θ_ref choice under SN operating must fail loudly (422), not be silently ignored.** SN defines θ₁ per type. Pinned in Task 9.

---

## File Structure

**Backend (`backend-reliability-standards/`)**

| File | Responsibility |
|---|---|
| `app/standards/__init__.py` (new) | Package marker (engine-free). |
| `app/standards/catalogue.py` (new) | Pure metadata: `StandardInfo`, the catalogue, `providers_for`, `validate_combination`, `PIVOT_VOCABULARY`. |
| `app/standards/inputs.py` (new) | Request → primitive helpers shared by adapters (`collapse_theta_op`, `resolve_voltage`). |
| `app/standards/providers.py` (new) | Base and operating adapters (Custom, IEC62380, SN29500 / IEC61709, SN29500) and D19 reconciliation for IEC 61709. |
| `app/standards/sn29500_taxonomy.py` (new) | SN rows shaped for the base-taxonomy endpoint, plus the operating-taxonomy builder. |
| `app/engine/standard_data.py` (new) | Generic YAML loader and validators (base rates, stress models, pivot mapping). |
| `app/engine/data/__init__.py`, `app/engine/data/sn29500/__init__.py` (new) | Loads and cross-validates the SN data at import. |
| `app/engine/data/sn29500/base_rates.yaml`, `stress_models.yaml`, `pivot_mapping.yaml` (new) | SN 29500-4 data (spec Appendices A, B, C). |
| `app/engine/forms.py` (new) | `arrhenius_2ea_steps`, `voltage_ratio`, `categorical`. |
| `app/engine/stages/base/sn29500.py` (new) | SN base norm → `BaseRate`. |
| `app/engine/stages/operating/sn29500.py` (new) | SN operating norm → `Breakdown` (π_T, π_U, π_Q, π_W, reconciliation). |
| `app/engine/types.py` (modify) | Add `ReferenceConditions`, `BaseRate`. |
| `app/engine/exceptions.py` (modify) | `UnsupportedNorm` takes an optional supported list (removes the stale message). |
| `app/services/failure_rate_service.py` (modify) | Dispatch via providers; unused-input flags. |
| `app/models/failure_rate.py` (modify) | New request fields; catalogue-driven validators; `BaseTaxonomySubtype` extras; operating-taxonomy models. |
| `app/models/reliability_document.py` (modify) | Catalogue-driven environment and combination checks. |
| `app/models/standards.py` (new) | `GET /standards` response models. |
| `app/api/v1/standards.py` (new) | `GET /standards`. |
| `app/api/v1/failure_rate.py` (modify) | SN in the base taxonomy; `GET /failure-rate/operating-taxonomy/{norm}`. |
| `app/main.py` (modify) | Mount the standards router. |
| `requirements.txt` (modify) | `PyYAML>=6.0`. |

**Frontend (`slikworks-frontend/`)**

| File | Responsibility |
|---|---|
| `types/reliabilityStandards.ts` (modify) | Catalogue and operating-taxonomy types; new request fields; SN extras on `BaseTaxonomySubtype`; remove the `ACTIVE_*` constants; `baseNormHasTaxonomy` takes the catalogue. |
| `lib/api/reliabilityStandards.ts` (modify) | `getStandards`, `getOperatingTaxonomy`. |
| `lib/standards/catalogue.ts` (new) | Pure helpers over the catalogue, plus `useStandardsCatalogue()`. |
| `lib/standards/valueBands.ts` (new) | Parse `valueModel` ("220K") → Ω, and pick a band subtype. |
| `app/(main)/projects/[projectId]/reliability-standards/page.tsx` (modify) | Create dialog driven by the catalogue. |
| `app/(main)/projects/[projectId]/reliability-standards/[documentId]/page.tsx` (modify) | Catalogue fetch, mapping-step gating, spec-operating branch. |
| `components/reliability-standards/Phase1Base.tsx` (modify) | Catalogue-driven base path; element count; band pre-selection. |
| `components/reliability-standards/Phase2SpecOperating.tsx` (new) | Spec-driven operating step (SN). |
| `components/reliability-standards/Phase2Operating.tsx`, `Phase3Review.tsx`, `lib/dev/reliabilityRandomFill.ts` (modify) | Replace literal norm checks. |

---

## PART A — Backend

### Task 0: Branch

- [ ] **Step 1: Create the feature branch from the integration branch**

```powershell
git checkout fc-integrate
git checkout -b feature/sn29500-standards
git config user.email   # must print koushik@safelinkinnovations.com
```

- [ ] **Step 2: Record the baseline**

Run: `python -m pytest -q -p no:cacheprovider`
Expected: `14 failed, 1806 passed, 41 skipped`. Note the exact counts in your task report.

---

### Task 1: Standards catalogue

**Files:**
- Create: `app/standards/__init__.py`, `app/standards/catalogue.py`
- Test: `tests/test_standards_catalogue.py`

**Interfaces:**
- Produces:
  - `catalogue.PIVOT_VOCABULARY: str = "IEC61709"`
  - `catalogue.AXES: tuple[str, ...] = ("base", "operating", "modes")`
  - `StandardInfo`, a frozen dataclass: `id, label, edition, axes: frozenset[str], vocabulary: str|None, fused: frozenset[str], modes_requires_environment: bool, operating_inputs: "iec61709"|"spec"|None, theta_op_always_required: bool, capabilities: frozenset[str], axis_summaries: dict[str, str]`
  - Functions:
    - `get(id) -> StandardInfo | None`
    - `implements(id, axis) -> bool`
    - `providers_for(axis) -> list[StandardInfo]`
    - `all_standards() -> list[StandardInfo]`
    - `vocabulary_of(id) -> str | None`
    - `modes_requires_environment(id) -> bool`
    - `validate_combination(base, operating, modes) -> None` (raises `ValueError`)

- [ ] **Step 1: Write the failing test**

```python
# tests/test_standards_catalogue.py
"""The standards catalogue is the single source of truth for which standard
provides which axis. These tests pin the v1 catalogue (spec D4, D22, D23)."""

import subprocess
import sys

import pytest

from app.standards import catalogue
from app.standards.catalogue import StandardInfo


def _ids(axis):
    return [s.id for s in catalogue.providers_for(axis)]


def test_axis_providers():
    assert _ids("base") == ["Custom", "IEC62380", "SN29500"]
    assert _ids("operating") == ["Custom", "IEC61709", "SN29500"]
    assert _ids("modes") == ["Custom", "IEC61709"]


def test_sn29500_is_never_a_modes_provider():
    assert not catalogue.implements("SN29500", "modes")
    assert catalogue.implements("SN29500", "base")
    assert catalogue.implements("SN29500", "operating")


def test_vocabularies_and_pivot():
    assert catalogue.PIVOT_VOCABULARY == "IEC61709"
    assert catalogue.vocabulary_of("SN29500") == "SN29500"
    assert catalogue.vocabulary_of("IEC62380") == "IEC62380"
    assert catalogue.vocabulary_of("IEC61709") == "IEC61709"
    assert catalogue.vocabulary_of("Custom") is None
    assert catalogue.vocabulary_of("MILHDBK") is None


def test_environment_requirement():
    assert catalogue.modes_requires_environment("IEC61709") is True
    assert catalogue.modes_requires_environment("Custom") is False
    assert catalogue.modes_requires_environment("MILHDBK") is False


def test_sn_metadata():
    sn = catalogue.get("SN29500")
    assert sn.edition == "SN 29500-4:2004-03"
    assert sn.operating_inputs == "spec"
    assert sn.capabilities == frozenset({"element_count", "quality_grade", "duty_cycle"})
    assert catalogue.get("IEC61709").operating_inputs == "iec61709"
    assert catalogue.get("IEC61709").theta_op_always_required is True
    assert catalogue.get("SN29500").theta_op_always_required is False


def test_unknown_standard():
    assert catalogue.get("NOPE") is None
    assert catalogue.implements("NOPE", "base") is False


def test_fused_standard_must_fill_all_its_axes(monkeypatch):
    fake = StandardInfo(
        id="FAKE", label="Fake", edition=None,
        axes=frozenset({"base", "operating"}), vocabulary="FAKE",
        fused=frozenset({"base", "operating"}),
    )
    monkeypatch.setitem(catalogue._CATALOGUE, "FAKE", fake)
    catalogue.validate_combination("FAKE", "FAKE", "Custom")  # ok
    with pytest.raises(ValueError, match="FAKE.*together"):
        catalogue.validate_combination("FAKE", "IEC61709", "Custom")
    with pytest.raises(ValueError, match="FAKE.*together"):
        catalogue.validate_combination("SN29500", "FAKE", "Custom")


def test_real_combinations_are_free():
    for base in _ids("base"):
        for op in _ids("operating"):
            for modes in _ids("modes"):
                catalogue.validate_combination(base, op, modes)


def test_catalogue_imports_no_engine_code():
    code = (
        "import sys, app.standards.catalogue; "
        "print(any(m.startswith('app.engine') for m in sys.modules))"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "False"
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `python -m pytest tests/test_standards_catalogue.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'app.standards'`

- [ ] **Step 3: Write the implementation**

```python
# app/standards/__init__.py
"""Standards layer: which reliability standards exist, which axes each one
provides, and the adapters that let the failure-rate service dispatch to them.

This package's __init__ must stay free of engine imports: app/models imports
app.standards.catalogue, and the models layer is kept decoupled from physics."""
```

```python
# app/standards/catalogue.py
"""
The standards CATALOGUE -- pure metadata, no engine imports.

Answers, in ONE place, every question the models, service, API and frontend
used to answer by comparing norm names (spec section 3, P1-P14):
  - which axes (base / operating / modes) a standard implements in this build
  - which part vocabulary its providers key on (None = no part selection)
  - whether its modes axis needs the document environment
  - which operating-input form the UI renders ("iec61709" = the existing
    family-specific form; "spec" = inputs derived from factor specs)
  - which axes must be chosen together (fused, FIDES-style; spec D23)

Enum values that are real future norms but absent here (MILHDBK, or SN29500 on
the modes axis) stay valid API values; the service answers them with 501.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Optional

AXES: tuple[str, ...] = ("base", "operating", "modes")

#: Every vocabulary maps to this one (spec D22). It is also the vocabulary the
#: IEC 61709 operating and modes providers key on (the request's `component`).
PIVOT_VOCABULARY = "IEC61709"


@dataclass(frozen=True)
class StandardInfo:
    id: str
    label: str
    edition: Optional[str]
    axes: frozenset[str]
    vocabulary: Optional[str]
    fused: frozenset[str] = frozenset()
    modes_requires_environment: bool = False
    operating_inputs: Optional[Literal["iec61709", "spec"]] = None
    theta_op_always_required: bool = False
    capabilities: frozenset[str] = frozenset()
    axis_summaries: dict[str, str] = field(default_factory=dict)


_CATALOGUE: dict[str, StandardInfo] = {
    "Custom": StandardInfo(
        id="Custom", label="Custom", edition=None,
        axes=frozenset({"base", "operating", "modes"}), vocabulary=None,
        axis_summaries={
            "base": "enter λ_ref directly",
            "operating": "enter λ_op directly",
            "modes": "no failure-mode split",
        },
    ),
    "IEC62380": StandardInfo(
        id="IEC62380", label="IEC TR 62380", edition=None,
        axes=frozenset({"base"}), vocabulary="IEC62380",
        axis_summaries={"base": "tabulated base rates"},
    ),
    "IEC61709": StandardInfo(
        id="IEC61709", label="IEC 61709", edition="IEC 61709:2017",
        axes=frozenset({"operating", "modes"}), vocabulary="IEC61709",
        modes_requires_environment=True, operating_inputs="iec61709",
        theta_op_always_required=True,
        axis_summaries={
            "operating": "compute π factors",
            "modes": "Annex A failure modes",
        },
    ),
    "SN29500": StandardInfo(
        id="SN29500", label="SN 29500", edition="SN 29500-4:2004-03",
        axes=frozenset({"base", "operating"}), vocabulary="SN29500",
        operating_inputs="spec",
        capabilities=frozenset({"element_count", "quality_grade", "duty_cycle"}),
        axis_summaries={
            "base": "tabulated base rates (passive components)",
            "operating": "compute π factors (passive components)",
        },
    ),
}


def get(standard_id: str) -> Optional[StandardInfo]:
    return _CATALOGUE.get(standard_id)


def implements(standard_id: str, axis: str) -> bool:
    info = _CATALOGUE.get(standard_id)
    return info is not None and axis in info.axes


def providers_for(axis: str) -> list[StandardInfo]:
    """Standards implementing `axis`, in catalogue order (stable for UIs)."""
    return [s for s in _CATALOGUE.values() if axis in s.axes]


def all_standards() -> list[StandardInfo]:
    return list(_CATALOGUE.values())


def vocabulary_of(standard_id: str) -> Optional[str]:
    info = _CATALOGUE.get(standard_id)
    return info.vocabulary if info else None


def modes_requires_environment(standard_id: str) -> bool:
    info = _CATALOGUE.get(standard_id)
    return bool(info and "modes" in info.axes and info.modes_requires_environment)


def validate_combination(base: str, operating: str, modes: str) -> None:
    """Raise ValueError if a fused standard is chosen on only some of its fused
    axes. Every other combination is legal (spec D2: free mixing)."""
    chosen = {"base": base, "operating": operating, "modes": modes}
    for info in _CATALOGUE.values():
        if not info.fused:
            continue
        on = {axis for axis in info.fused if chosen[axis] == info.id}
        if on and on != set(info.fused):
            missing = sorted(set(info.fused) - on)
            raise ValueError(
                f"{info.id} provides {sorted(info.fused)} only together; it is "
                f"selected on {sorted(on)} but not on {missing}."
            )
```

- [ ] **Step 4: Run the test to verify it passes**

Run: `python -m pytest tests/test_standards_catalogue.py -q`
Expected: PASS (9 tests)

- [ ] **Step 5: Commit**

```powershell
git add app/standards tests/test_standards_catalogue.py
git commit -m "Declare which standard provides which axis in one catalogue" -m "Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>"
```

---

### Task 2: Generic standard-data loader

**Files:**
- Create: `app/engine/standard_data.py`
- Modify: `requirements.txt` (add `PyYAML>=6.0` under the openpyxl block, with a one-line comment: `# Standard data files (SN 29500 tables) are YAML: app/engine/standard_data.py.`)
- Test: `tests/test_standard_data.py`

**Interfaces:**
- Produces:
  - `Triple = tuple[str, str, str]`
  - `StandardDataError(ValueError)`
  - `load_yaml(path: Path) -> dict`
  - `Band(parameter, op, threshold, unit)`, with `.contains(value) -> bool`
  - `BaseRateRow(key, label, lambda_ref, theta_1, theta_basis, u_ref_over_u_max, per_element, band, codes)`
  - `parse_base_rates(doc) -> tuple[str, dict[Triple, BaseRateRow]]`, returning `(edition, rows)`
  - `ArrheniusGroup(name, A, ea1, ea2, min_tabulated_theta, max_tabulated_theta, hold_below)`
  - `VoltageRatioGroup(name, c2, c3, u_ref_over_u_max, hold_below)`
  - `CategoricalGroup(name, input, values: dict[str, float])`
  - `TypeModel(key, pi_T, pi_U, pi_Q, r)`
  - `StressModels(inv_k, kelvin_offset, theta_u_ref, pi_T, pi_U, pi_Q, types)`
  - `parse_stress_models(doc) -> StressModels`
  - `PivotMapping(key, maps_to, alternatives, ambiguous, derives)`
  - `parse_pivot_mapping(doc) -> dict[Triple, PivotMapping]`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_standard_data.py
"""Schema validation for standard data files. Every invariant here stops the
app at IMPORT time, so a transcription slip can never become a wrong number."""

import pytest

from app.engine.standard_data import (
    StandardDataError,
    parse_base_rates,
    parse_pivot_mapping,
    parse_stress_models,
)


def _base(rows, edition="ED"):
    return {"edition": edition, "rows": rows}


CAP = {
    "key": ["capacitor", "ceramic", "ldc"], "label": "Ceramic LDC", "lambda_ref": 1,
    "theta_1": 40, "theta_basis": "capacitor_temperature", "u_ref_over_u_max": 0.5,
    "codes": ["C0G"],
}


def test_base_rates_happy_path():
    edition, rows = parse_base_rates(_base([CAP]))
    assert edition == "ED"
    row = rows[("capacitor", "ceramic", "ldc")]
    assert row.lambda_ref == 1.0 and row.theta_1 == 40.0
    assert row.theta_basis == "capacitor_temperature"
    assert row.u_ref_over_u_max == 0.5 and row.codes == ("C0G",)
    assert row.per_element is False and row.band is None


@pytest.mark.parametrize("patch, match", [
    ({"lambda_ref": 0}, "lambda_ref"),
    ({"lambda_ref": -1}, "lambda_ref"),
    ({"theta_basis": None}, "together"),
    ({"theta_basis": "ambient"}, "theta_basis"),
    ({"u_ref_over_u_max": 1.5}, "u_ref_over_u_max"),
    ({"key": ["capacitor", "ceramic"]}, "three"),
    ({"per_element": "yes"}, "per_element"),
])
def test_base_rate_row_invariants(patch, match):
    with pytest.raises(StandardDataError, match=match):
        parse_base_rates(_base([{**CAP, **patch}]))


def test_duplicate_key_rejected():
    with pytest.raises(StandardDataError, match="duplicate"):
        parse_base_rates(_base([CAP, CAP]))


def _banded(sub, op):
    return {
        "key": ["resistor", "carbon_film", sub], "label": sub, "lambda_ref": 1,
        "theta_1": 55, "theta_basis": "resistor_element_temperature",
        "band": {"parameter": "resistance", "op": op, "threshold": 100000, "unit": "Ω"},
    }


def test_band_family_ok_and_contains():
    _, rows = parse_base_rates(_base([_banded("le_100k", "le"), _banded("gt_100k", "gt")]))
    le = rows[("resistor", "carbon_film", "le_100k")].band
    assert le.contains(100000) is True       # boundary belongs to the <= band
    gt = rows[("resistor", "carbon_film", "gt_100k")].band
    assert gt.contains(100000) is False and gt.contains(100001) is True


def test_band_family_needs_le_and_gt():
    with pytest.raises(StandardDataError, match="band family"):
        parse_base_rates(_base([_banded("le_100k", "le")]))


def test_band_family_cannot_mix_unbanded():
    plain = {**_banded("standard", "le")}
    plain.pop("band")
    with pytest.raises(StandardDataError, match="mixes"):
        parse_base_rates(_base([_banded("le_100k", "le"), _banded("gt_100k", "gt"), plain]))


def _stress(**over):
    doc = {
        "constants": {"boltzmann_inv_ev": 11605, "kelvin_offset": 273, "theta_u_ref": 40},
        "pi_T": {"g": {"A": 0.9, "Ea1": 0.3, "Ea2": 0.7,
                       "min_tabulated_theta": 20, "max_tabulated_theta": 125}},
        "pi_U": {"u": {"C2": 1, "C3": 4, "u_ref_over_u_max": 0.5, "hold_below": 0.1}},
        "pi_Q": {"q": {"input": "quality_grade", "values": {"LL": 1, "GP": 2}}},
        "types": [{"key": ["capacitor", "ceramic", "ldc"], "pi_T": "g", "pi_U": "u",
                   "pi_Q": "q", "R": 0.1}],
    }
    doc.update(over)
    return doc


def test_stress_models_happy_path():
    s = parse_stress_models(_stress())
    assert s.inv_k == 11605 and s.kelvin_offset == 273 and s.theta_u_ref == 40
    t = s.types[("capacitor", "ceramic", "ldc")]
    assert (t.pi_T, t.pi_U, t.pi_Q, t.r) == ("g", "u", "q", 0.1)
    assert s.pi_T["g"].ea2 == 0.7 and s.pi_U["u"].hold_below == 0.1
    assert s.pi_Q["q"].values == {"LL": 1.0, "GP": 2.0}


def test_single_energy_needs_a_equal_one():
    bad = _stress(pi_T={"g": {"A": 0.35, "Ea1": 0.54, "Ea2": None,
                              "min_tabulated_theta": 20, "max_tabulated_theta": 85}})
    with pytest.raises(StandardDataError, match="A cancels"):
        parse_stress_models(bad)


def test_ea2_zero_is_allowed_and_kept():
    ok = _stress(pi_T={"g": {"A": 0.35, "Ea1": 0.54, "Ea2": 0,
                             "min_tabulated_theta": 20, "max_tabulated_theta": 85}})
    assert parse_stress_models(ok).pi_T["g"].ea2 == 0.0


def test_type_references_unknown_group():
    bad = _stress(types=[{"key": ["a", "b", "c"], "pi_T": "missing", "R": 0.1}])
    with pytest.raises(StandardDataError, match="unknown pi_T group"):
        parse_stress_models(bad)


def test_type_needs_r():
    bad = _stress(types=[{"key": ["a", "b", "c"], "pi_T": "g"}])
    with pytest.raises(StandardDataError, match="R"):
        parse_stress_models(bad)


def test_pivot_mapping():
    doc = {"rows": [
        {"key": ["x", "y", "z"], "maps_to": ["capacitor", "ceramic", "standard"],
         "derives": {"ceramic_class": "class1"}},
        {"key": ["x", "y", "w"], "maps_to": ["other_passive", "filter", "standard"],
         "alternatives": [["other_passive", "saw_vco", "standard"]], "ambiguous": True},
    ]}
    m = parse_pivot_mapping(doc)
    assert m[("x", "y", "z")].derives == {"ceramic_class": "class1"}
    assert m[("x", "y", "w")].ambiguous is True
    assert m[("x", "y", "w")].alternatives == (("other_passive", "saw_vco", "standard"),)


def test_pivot_ambiguous_iff_alternatives():
    doc = {"rows": [{"key": ["x", "y", "z"], "maps_to": ["a", "b", "c"], "ambiguous": True}]}
    with pytest.raises(StandardDataError, match="ambiguous"):
        parse_pivot_mapping(doc)
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `python -m pytest tests/test_standard_data.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'app.engine.standard_data'`

- [ ] **Step 3: Write the implementation**

```python
# app/engine/standard_data.py
"""
Generic loader + validators for a standard's declarative data files (spec D7,
D8). One loader for every standard: SN 29500 now, FIDES / MIL-HDBK later.

WHY DATA FILES
    The tables are transcriptions a reliability engineer must be able to review
    without reading Python, diff cleanly, and version with the code so a result
    is reproducible from a commit. Every invariant below is checked at IMPORT
    time: a transcription slip stops the app from starting rather than
    producing a wrong number at request time (same policy as
    engine/stages/base/iec62380._validate).

WHAT THIS MODULE DOES NOT KNOW
    Any standard's numbers, or any cross-file rule (e.g. "a type has pi_T iff it
    has theta_1"). Those live in the standard's own data package
    (engine/data/<standard>/__init__.py), which calls these parsers.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Mapping, Optional

import yaml

Triple = tuple[str, str, str]


class StandardDataError(ValueError):
    """A standard's data file violates its schema."""


def load_yaml(path: Path) -> dict:
    with path.open(encoding="utf-8") as fh:
        doc = yaml.safe_load(fh)
    if not isinstance(doc, dict):
        raise StandardDataError(f"{path.name}: the top level must be a mapping")
    return doc


# --- primitives --------------------------------------------------------------

def _triple(value: Any, where: str) -> Triple:
    if (
        not isinstance(value, list)
        or len(value) != 3
        or not all(isinstance(p, str) and p for p in value)
    ):
        raise StandardDataError(
            f"{where}: a key must be a list of three non-empty strings, got {value!r}"
        )
    return (value[0], value[1], value[2])


def _number(value: Any, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise StandardDataError(f"{where}: expected a finite number, got {value!r}")
    return float(value)


def _positive(value: Any, where: str, *, allow_zero: bool = False) -> float:
    n = _number(value, where)
    if n < 0 or (n == 0 and not allow_zero):
        raise StandardDataError(f"{where}: must be {'>= 0' if allow_zero else '> 0'}, got {value!r}")
    return n


def _string(value: Any, where: str) -> str:
    if not isinstance(value, str) or not value:
        raise StandardDataError(f"{where}: expected a non-empty string, got {value!r}")
    return value


def _mapping(value: Any, where: str) -> Mapping:
    if not isinstance(value, dict):
        raise StandardDataError(f"{where}: expected a mapping, got {value!r}")
    return value


def _rows(doc: Mapping, where: str) -> list:
    rows = doc.get("rows")
    if not isinstance(rows, list) or not rows:
        raise StandardDataError(f"{where}: 'rows' must be a non-empty list")
    return rows


# --- base rates --------------------------------------------------------------

THETA_BASES = frozenset({
    "capacitor_temperature",
    "resistor_element_temperature",
    "winding_temperature",
})
BAND_PARAMETERS = frozenset({"resistance", "current", "frequency"})


@dataclass(frozen=True)
class Band:
    parameter: Literal["resistance", "current", "frequency"]
    op: Literal["le", "gt"]
    threshold: float
    unit: str

    def contains(self, value: float) -> bool:
        """A value exactly on the threshold belongs to the 'le' band."""
        return value <= self.threshold if self.op == "le" else value > self.threshold


@dataclass(frozen=True)
class BaseRateRow:
    key: Triple
    label: str
    lambda_ref: float
    theta_1: Optional[float] = None
    theta_basis: Optional[str] = None
    u_ref_over_u_max: Optional[float] = None
    per_element: bool = False
    band: Optional[Band] = None
    codes: tuple[str, ...] = ()


def _band(raw: Any, where: str) -> Band:
    b = _mapping(raw, where)
    parameter = b.get("parameter")
    if parameter not in BAND_PARAMETERS:
        raise StandardDataError(f"{where}.parameter: expected one of {sorted(BAND_PARAMETERS)}, got {parameter!r}")
    op = b.get("op")
    if op not in ("le", "gt"):
        raise StandardDataError(f"{where}.op: expected 'le' or 'gt', got {op!r}")
    return Band(
        parameter=parameter,
        op=op,
        threshold=_positive(b.get("threshold"), f"{where}.threshold"),
        unit=_string(b.get("unit"), f"{where}.unit"),
    )


def parse_base_rates(doc: Mapping) -> tuple[str, dict[Triple, BaseRateRow]]:
    edition = _string(doc.get("edition"), "base_rates.edition")
    out: dict[Triple, BaseRateRow] = {}
    for i, raw in enumerate(_rows(doc, "base_rates")):
        where = f"base_rates.rows[{i}]"
        r = _mapping(raw, where)
        key = _triple(r.get("key"), f"{where}.key")
        if key in out:
            raise StandardDataError(f"{where}: duplicate key {key}")

        theta_1 = r.get("theta_1")
        theta_basis = r.get("theta_basis")
        if (theta_1 is None) != (theta_basis is None):
            raise StandardDataError(f"{where}: theta_1 and theta_basis must be given together")
        if theta_1 is not None:
            theta_1 = _number(theta_1, f"{where}.theta_1")
            if theta_basis not in THETA_BASES:
                raise StandardDataError(
                    f"{where}.theta_basis: expected one of {sorted(THETA_BASES)}, got {theta_basis!r}"
                )

        u = r.get("u_ref_over_u_max")
        if u is not None:
            u = _positive(u, f"{where}.u_ref_over_u_max")
            if u > 1:
                raise StandardDataError(f"{where}.u_ref_over_u_max: must be <= 1, got {u}")

        per_element = r.get("per_element", False)
        if not isinstance(per_element, bool):
            raise StandardDataError(f"{where}.per_element: expected true/false, got {per_element!r}")

        codes = r.get("codes", [])
        if not isinstance(codes, list) or not all(isinstance(c, str) and c for c in codes):
            raise StandardDataError(f"{where}.codes: expected a list of strings")

        out[key] = BaseRateRow(
            key=key,
            label=_string(r.get("label"), f"{where}.label"),
            lambda_ref=_positive(r.get("lambda_ref"), f"{where}.lambda_ref"),
            theta_1=theta_1,
            theta_basis=theta_basis,
            u_ref_over_u_max=u,
            per_element=per_element,
            band=_band(r["band"], f"{where}.band") if "band" in r else None,
            codes=tuple(codes),
        )
    _check_band_families(out)
    return edition, out


def _check_band_families(rows: dict[Triple, BaseRateRow]) -> None:
    """Rows sharing (class, technology) whose subtypes are value bands must be
    exactly one 'le' and one 'gt' band on the same parameter and threshold, and
    must not be mixed with un-banded siblings. Otherwise a value could fall in
    no band, or in two."""
    families: dict[tuple[str, str], list[BaseRateRow]] = {}
    for row in rows.values():
        if row.band is not None:
            families.setdefault(row.key[:2], []).append(row)
    for fam, members in families.items():
        if any(r.key[:2] == fam and r.band is None for r in rows.values()):
            raise StandardDataError(f"{fam}: mixes banded and un-banded subtypes")
        params = {(m.band.parameter, m.band.threshold) for m in members}
        ops = sorted(m.band.op for m in members)
        if len(params) != 1 or ops != ["gt", "le"]:
            raise StandardDataError(
                f"{fam}: a band family needs exactly one 'le' and one 'gt' subtype on "
                f"the same parameter and threshold, got {sorted(params)} with ops {ops}"
            )


# --- stress models -----------------------------------------------------------

@dataclass(frozen=True)
class ArrheniusGroup:
    name: str
    A: float
    ea1: float
    ea2: Optional[float]           # None = single-energy model; 0 keeps (1-A) term
    min_tabulated_theta: float
    max_tabulated_theta: float
    hold_below: Optional[float] = None


@dataclass(frozen=True)
class VoltageRatioGroup:
    name: str
    c2: float
    c3: float
    u_ref_over_u_max: float
    hold_below: Optional[float] = None


@dataclass(frozen=True)
class CategoricalGroup:
    name: str
    input: str
    values: dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class TypeModel:
    key: Triple
    pi_T: Optional[str]
    pi_U: Optional[str]
    pi_Q: Optional[str]
    r: float                       # intermittent-operation constant (Table 10)


@dataclass(frozen=True)
class StressModels:
    inv_k: float
    kelvin_offset: float
    theta_u_ref: float
    pi_T: dict[str, ArrheniusGroup]
    pi_U: dict[str, VoltageRatioGroup]
    pi_Q: dict[str, CategoricalGroup]
    types: dict[Triple, TypeModel]


def _arrhenius(name: str, raw: Any) -> ArrheniusGroup:
    where = f"stress_models.pi_T.{name}"
    g = _mapping(raw, where)
    A = _positive(g.get("A"), f"{where}.A")
    if A > 1:
        raise StandardDataError(f"{where}.A: must be <= 1, got {A}")
    ea2_raw = g.get("Ea2")
    ea2 = None if ea2_raw is None else _positive(ea2_raw, f"{where}.Ea2", allow_zero=True)
    if ea2 is None and A != 1:
        raise StandardDataError(
            f"{where}: Ea2 is null (single-energy model) but A = {A} != 1. With the "
            f"second term dropped, A cancels in the pi_T ratio, so this row is almost "
            f"certainly a transcription slip. Use Ea2: 0 to keep the (1-A) term."
        )
    lo = _number(g.get("min_tabulated_theta"), f"{where}.min_tabulated_theta")
    hi = _number(g.get("max_tabulated_theta"), f"{where}.max_tabulated_theta")
    if lo >= hi:
        raise StandardDataError(f"{where}: min_tabulated_theta must be < max_tabulated_theta")
    hold = g.get("hold_below")
    return ArrheniusGroup(
        name=name, A=A, ea1=_positive(g.get("Ea1"), f"{where}.Ea1"), ea2=ea2,
        min_tabulated_theta=lo, max_tabulated_theta=hi,
        hold_below=None if hold is None else _number(hold, f"{where}.hold_below"),
    )


def _voltage_ratio(name: str, raw: Any) -> VoltageRatioGroup:
    where = f"stress_models.pi_U.{name}"
    g = _mapping(raw, where)
    u = _positive(g.get("u_ref_over_u_max"), f"{where}.u_ref_over_u_max")
    if u > 1:
        raise StandardDataError(f"{where}.u_ref_over_u_max: must be <= 1")
    hold = g.get("hold_below")
    return VoltageRatioGroup(
        name=name, c2=_positive(g.get("C2"), f"{where}.C2"),
        c3=_positive(g.get("C3"), f"{where}.C3"), u_ref_over_u_max=u,
        hold_below=None if hold is None else _positive(hold, f"{where}.hold_below"),
    )


def _categorical(name: str, raw: Any) -> CategoricalGroup:
    where = f"stress_models.pi_Q.{name}"
    g = _mapping(raw, where)
    values = _mapping(g.get("values"), f"{where}.values")
    if not values:
        raise StandardDataError(f"{where}.values: must not be empty")
    return CategoricalGroup(
        name=name, input=_string(g.get("input"), f"{where}.input"),
        values={str(k): _positive(v, f"{where}.values.{k}") for k, v in values.items()},
    )


def parse_stress_models(doc: Mapping) -> StressModels:
    c = _mapping(doc.get("constants"), "stress_models.constants")
    pi_T = {n: _arrhenius(n, g) for n, g in _mapping(doc.get("pi_T", {}), "stress_models.pi_T").items()}
    pi_U = {n: _voltage_ratio(n, g) for n, g in _mapping(doc.get("pi_U", {}), "stress_models.pi_U").items()}
    pi_Q = {n: _categorical(n, g) for n, g in _mapping(doc.get("pi_Q", {}), "stress_models.pi_Q").items()}
    groups = {"pi_T": pi_T, "pi_U": pi_U, "pi_Q": pi_Q}

    raw_types = doc.get("types")
    if not isinstance(raw_types, list) or not raw_types:
        raise StandardDataError("stress_models.types: must be a non-empty list")
    types: dict[Triple, TypeModel] = {}
    for i, raw in enumerate(raw_types):
        where = f"stress_models.types[{i}]"
        t = _mapping(raw, where)
        key = _triple(t.get("key"), f"{where}.key")
        if key in types:
            raise StandardDataError(f"{where}: duplicate key {key}")
        refs: dict[str, Optional[str]] = {}
        for factor, table in groups.items():
            name = t.get(factor)
            if name is not None and name not in table:
                raise StandardDataError(f"{where}: unknown {factor} group {name!r}")
            refs[factor] = name
        if "R" not in t:
            raise StandardDataError(f"{where}: R (intermittent-operation constant) is required")
        types[key] = TypeModel(
            key=key, pi_T=refs["pi_T"], pi_U=refs["pi_U"], pi_Q=refs["pi_Q"],
            r=_positive(t["R"], f"{where}.R", allow_zero=True),
        )

    return StressModels(
        inv_k=_positive(c.get("boltzmann_inv_ev"), "stress_models.constants.boltzmann_inv_ev"),
        kelvin_offset=_positive(c.get("kelvin_offset"), "stress_models.constants.kelvin_offset"),
        theta_u_ref=_number(c.get("theta_u_ref"), "stress_models.constants.theta_u_ref"),
        pi_T=pi_T, pi_U=pi_U, pi_Q=pi_Q, types=types,
    )


# --- pivot mapping -----------------------------------------------------------

@dataclass(frozen=True)
class PivotMapping:
    key: Triple
    maps_to: Triple
    alternatives: tuple[Triple, ...] = ()
    ambiguous: bool = False
    derives: dict = field(default_factory=dict)


def parse_pivot_mapping(doc: Mapping) -> dict[Triple, PivotMapping]:
    out: dict[Triple, PivotMapping] = {}
    for i, raw in enumerate(_rows(doc, "pivot_mapping")):
        where = f"pivot_mapping.rows[{i}]"
        r = _mapping(raw, where)
        key = _triple(r.get("key"), f"{where}.key")
        if key in out:
            raise StandardDataError(f"{where}: duplicate key {key}")
        maps_to = _triple(r.get("maps_to"), f"{where}.maps_to")
        alts = tuple(_triple(a, f"{where}.alternatives") for a in r.get("alternatives", []))
        ambiguous = r.get("ambiguous", False)
        if not isinstance(ambiguous, bool) or ambiguous != bool(alts):
            raise StandardDataError(f"{where}: ambiguous must be true exactly when alternatives are given")
        if maps_to in alts:
            raise StandardDataError(f"{where}: maps_to must not repeat among alternatives")
        out[key] = PivotMapping(
            key=key, maps_to=maps_to, alternatives=alts, ambiguous=ambiguous,
            derives=dict(_mapping(r.get("derives", {}), f"{where}.derives")),
        )
    return out
```

- [ ] **Step 4: Run the test to verify it passes**

Run: `python -m pytest tests/test_standard_data.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```powershell
git add app/engine/standard_data.py requirements.txt tests/test_standard_data.py
git commit -m "Load standard tables from YAML and reject bad rows at import" -m "Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>"
```

---

### Task 3: SN 29500-4 base-rate data

**Files:**
- Create: `app/engine/data/__init__.py`, `app/engine/data/sn29500/__init__.py`, `app/engine/data/sn29500/base_rates.yaml`
- Test: `tests/test_sn29500_base_rates.py`

**Interfaces:**
- Consumes: `load_yaml`, `parse_base_rates` (Task 2)
- Produces (module `app.engine.data.sn29500`):
  - `EDITION: str`
  - `BASE_RATES: dict[Triple, BaseRateRow]`
  - `base_row(key: Triple) -> BaseRateRow | None`
  - `all_keys() -> list[Triple]` (in file order)

- [ ] **Step 1: Write the failing test** (the expected values are spec Appendix A, verbatim)

```python
# tests/test_sn29500_base_rates.py
"""Every SN 29500-4 base rate against spec Appendix A (confirmed transcription)."""

import pytest

from app.engine.data import sn29500 as sn

# key: (lambda_ref FIT, theta_1 C or None, U_ref/U_max or None)
EXPECTED = {
    ("capacitor", "metal_foil", "polystyrene"): (1, 40, 0.5),
    ("capacitor", "metal_foil", "polypropylene"): (1, 40, 0.5),
    ("capacitor", "metal_foil", "polycarbonate"): (2, 40, 0.5),
    ("capacitor", "metal_foil", "pet"): (1, 40, 0.5),
    ("capacitor", "metallized_film", "pet"): (0.7, 40, 0.5),
    ("capacitor", "metallized_film", "polycarbonate"): (0.7, 40, 0.5),
    ("capacitor", "metallized_film", "polypropylene"): (0.7, 40, 0.5),
    ("capacitor", "metallized_film", "acetyl_cellulose"): (0.7, 40, 0.5),
    ("capacitor", "metallized_paper", "standard"): (2, 40, 0.5),
    ("capacitor", "mica", "standard"): (1, 40, 0.5),
    ("capacitor", "glass", "standard"): (2, 40, 0.5),
    ("capacitor", "ceramic", "ldc"): (1, 40, 0.5),
    ("capacitor", "ceramic", "mdc"): (2, 40, 0.5),
    ("capacitor", "ceramic", "hdc"): (5, 40, 0.5),
    ("capacitor", "aluminium_electrolytic", "non_solid"): (5, 40, 0.8),
    ("capacitor", "aluminium_electrolytic", "solid"): (3, 40, 0.8),
    ("capacitor", "tantalum_electrolytic", "non_solid"): (10, 40, 0.5),
    ("capacitor", "tantalum_electrolytic", "solid"): (1, 40, 0.5),
    ("capacitor", "variable", "standard"): (10, 40, None),
    ("resistor", "carbon_film", "le_100k"): (0.3, 55, None),
    ("resistor", "carbon_film", "gt_100k"): (1, 55, None),
    ("resistor", "metal_film", "standard"): (0.2, 55, None),
    ("resistor", "network", "standard"): (0.1, 55, None),
    ("resistor", "network", "custom"): (0.5, 55, None),
    ("resistor", "metal_oxide", "standard"): (5, 85, None),
    ("resistor", "wire_wound", "standard"): (5, 85, None),
    ("resistor", "variable", "standard"): (30, 55, None),
    ("inductor", "emc", "le_3a"): (1.5, 60, None),
    ("inductor", "emc", "gt_3a"): (3, 85, None),
    ("inductor", "signal", "low_frequency"): (3, 55, None),
    ("inductor", "signal", "high_frequency"): (5, 55, None),
    ("inductor", "power_transformer", "standard"): (10, 85, None),
    ("other_passive", "varistor", "standard"): (1, None, None),
    ("other_passive", "ptc_thermistor", "measuring"): (5, None, None),
    ("other_passive", "ptc_thermistor", "heating_starting"): (5, None, None),
    ("other_passive", "ntc_thermistor", "standard"): (3, None, None),
    ("other_passive", "surge_arrester", "standard"): (1, None, None),
    ("other_passive", "ceramic_resonator", "standard"): (5, None, None),
    ("other_passive", "filter", "standard"): (10, None, None),
    ("other_passive", "saw", "filter"): (20, None, None),
    ("other_passive", "saw", "oscillator"): (30, None, None),
    ("other_passive", "oscillator", "vco"): (40, None, None),
    ("other_passive", "piezoelectric", "transducer_sensor"): (30, None, None),
    ("other_passive", "crystal", "standard"): (15, None, None),
    ("other_passive", "crystal_oscillator", "xo"): (30, None, None),
    ("other_passive", "crystal_oscillator", "vcxo"): (60, None, None),
    ("other_passive", "crystal_oscillator", "tcxo"): (100, None, None),
    ("other_passive", "crystal_oscillator", "ocxo"): (200, None, None),
    ("other_passive", "feed_through", "capacitor"): (5, None, None),
    ("other_passive", "feed_through", "filter"): (5, None, None),
    ("other_passive", "fuse", "standard"): (25, None, None),
}

BASIS = {"capacitor": "capacitor_temperature", "resistor": "resistor_element_temperature",
         "inductor": "winding_temperature"}


def test_edition():
    assert sn.EDITION == "SN 29500-4:2004-03"


def test_exactly_the_51_appendix_rows():
    assert len(EXPECTED) == 51
    assert set(sn.all_keys()) == set(EXPECTED)


@pytest.mark.parametrize("key", sorted(EXPECTED))
def test_row_values(key):
    lam, theta_1, u_ref = EXPECTED[key]
    row = sn.base_row(key)
    assert row.lambda_ref == pytest.approx(lam)
    assert row.theta_1 == theta_1
    assert row.u_ref_over_u_max == u_ref
    assert row.theta_basis == (BASIS.get(key[0]) if theta_1 is not None else None)


def test_only_networks_are_per_element():
    per = {k for k in sn.all_keys() if sn.base_row(k).per_element}
    assert per == {("resistor", "network", "standard"), ("resistor", "network", "custom")}


def test_value_bands():
    le = sn.base_row(("resistor", "carbon_film", "le_100k")).band
    assert (le.parameter, le.op, le.threshold) == ("resistance", "le", 100000)
    gt3 = sn.base_row(("inductor", "emc", "gt_3a")).band
    assert (gt3.parameter, gt3.op, gt3.threshold) == ("current", "gt", 3)
    lf = sn.base_row(("inductor", "signal", "low_frequency")).band
    assert (lf.parameter, lf.op, lf.threshold) == ("frequency", "le", 25000)


def test_codes_for_bom_classification():
    assert sn.base_row(("capacitor", "metallized_film", "pet")).codes == ("MKT",)
    assert sn.base_row(("capacitor", "ceramic", "mdc")).codes == ("MDK", "MDC", "X7R", "X5R")


def test_unknown_key():
    assert sn.base_row(("capacitor", "nope", "nope")) is None
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `python -m pytest tests/test_sn29500_base_rates.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'app.engine.data'`

- [ ] **Step 3: Write the data file and the module**

```python
# app/engine/data/__init__.py
"""Declarative standard data packages (one sub-package per standard)."""
```

```yaml
# app/engine/data/sn29500/base_rates.yaml
# SN 29500-4:2004-03 Tables 1-4: base failure rates at reference conditions.
# Transcription confirmed against the standard 2026-09-22 (spec Appendix A).
# lambda_ref in FIT (1 FIT = 1 failure per 1e9 component hours).
# theta_1: reference temperature (C) of the kind named by theta_basis.
edition: "SN 29500-4:2004-03"
rows:
  # --- Table 1: capacitors (theta_1 = capacitor temperature) ---
  - {key: [capacitor, metal_foil, polystyrene], label: "Metal foil, polystyrene (KS)", codes: [KS], lambda_ref: 1, theta_1: 40, theta_basis: capacitor_temperature, u_ref_over_u_max: 0.5}
  - {key: [capacitor, metal_foil, polypropylene], label: "Metal foil, polypropylene (KP)", codes: [KP], lambda_ref: 1, theta_1: 40, theta_basis: capacitor_temperature, u_ref_over_u_max: 0.5}
  - {key: [capacitor, metal_foil, polycarbonate], label: "Metal foil, polycarbonate (KC)", codes: [KC], lambda_ref: 2, theta_1: 40, theta_basis: capacitor_temperature, u_ref_over_u_max: 0.5}
  - {key: [capacitor, metal_foil, pet], label: "Metal foil, polyethylene terephthalate (KT)", codes: [KT], lambda_ref: 1, theta_1: 40, theta_basis: capacitor_temperature, u_ref_over_u_max: 0.5}
  - {key: [capacitor, metallized_film, pet], label: "Metallized film, polyethylene terephthalate (MKT)", codes: [MKT], lambda_ref: 0.7, theta_1: 40, theta_basis: capacitor_temperature, u_ref_over_u_max: 0.5}
  - {key: [capacitor, metallized_film, polycarbonate], label: "Metallized film, polycarbonate (MKC)", codes: [MKC], lambda_ref: 0.7, theta_1: 40, theta_basis: capacitor_temperature, u_ref_over_u_max: 0.5}
  - {key: [capacitor, metallized_film, polypropylene], label: "Metallized film, polypropylene (MKP)", codes: [MKP], lambda_ref: 0.7, theta_1: 40, theta_basis: capacitor_temperature, u_ref_over_u_max: 0.5}
  - {key: [capacitor, metallized_film, acetyl_cellulose], label: "Metallized film, acetyl cellulose (MKU)", codes: [MKU], lambda_ref: 0.7, theta_1: 40, theta_basis: capacitor_temperature, u_ref_over_u_max: 0.5}
  - {key: [capacitor, metallized_paper, standard], label: "Metallized paper (film) (MP, MKV)", codes: [MP, MKV], lambda_ref: 2, theta_1: 40, theta_basis: capacitor_temperature, u_ref_over_u_max: 0.5}
  - {key: [capacitor, mica, standard], label: "Mica", lambda_ref: 1, theta_1: 40, theta_basis: capacitor_temperature, u_ref_over_u_max: 0.5}
  - {key: [capacitor, glass, standard], label: "Glass", lambda_ref: 2, theta_1: 40, theta_basis: capacitor_temperature, u_ref_over_u_max: 0.5}
  - {key: [capacitor, ceramic, ldc], label: "Ceramic, low dielectric constant (NDK: C0G, NP0)", codes: [NDK, LDC, C0G, NP0], lambda_ref: 1, theta_1: 40, theta_basis: capacitor_temperature, u_ref_over_u_max: 0.5}
  - {key: [capacitor, ceramic, mdc], label: "Ceramic, medium dielectric constant (MDK: X7R, X5R)", codes: [MDK, MDC, X7R, X5R], lambda_ref: 2, theta_1: 40, theta_basis: capacitor_temperature, u_ref_over_u_max: 0.5}
  - {key: [capacitor, ceramic, hdc], label: "Ceramic, high dielectric constant (HDK: Z5U, Y5V, Y4T)", codes: [HDK, HDC, Z5U, Y5V, Y4T], lambda_ref: 5, theta_1: 40, theta_basis: capacitor_temperature, u_ref_over_u_max: 0.5}
  - {key: [capacitor, aluminium_electrolytic, non_solid], label: "Aluminium electrolytic, non-solid electrolyte", lambda_ref: 5, theta_1: 40, theta_basis: capacitor_temperature, u_ref_over_u_max: 0.8}
  - {key: [capacitor, aluminium_electrolytic, solid], label: "Aluminium electrolytic, solid electrolyte", lambda_ref: 3, theta_1: 40, theta_basis: capacitor_temperature, u_ref_over_u_max: 0.8}
  - {key: [capacitor, tantalum_electrolytic, non_solid], label: "Tantalum electrolytic, non-solid electrolyte", lambda_ref: 10, theta_1: 40, theta_basis: capacitor_temperature, u_ref_over_u_max: 0.5}
  - {key: [capacitor, tantalum_electrolytic, solid], label: "Tantalum electrolytic, solid electrolyte", lambda_ref: 1, theta_1: 40, theta_basis: capacitor_temperature, u_ref_over_u_max: 0.5}
  - {key: [capacitor, variable, standard], label: "Variable capacitor", lambda_ref: 10, theta_1: 40, theta_basis: capacitor_temperature}
  # --- Table 2: resistors (theta_1 = resistor element temperature) ---
  - {key: [resistor, carbon_film, le_100k], label: "Carbon film, <= 100 kOhm", lambda_ref: 0.3, theta_1: 55, theta_basis: resistor_element_temperature, band: {parameter: resistance, op: le, threshold: 100000, unit: "Ω"}}
  - {key: [resistor, carbon_film, gt_100k], label: "Carbon film, > 100 kOhm", lambda_ref: 1, theta_1: 55, theta_basis: resistor_element_temperature, band: {parameter: resistance, op: gt, threshold: 100000, unit: "Ω"}}
  - {key: [resistor, metal_film, standard], label: "Metal film", lambda_ref: 0.2, theta_1: 55, theta_basis: resistor_element_temperature}
  - {key: [resistor, network, standard], label: "Network (film circuit), standard, per resistor element", lambda_ref: 0.1, theta_1: 55, theta_basis: resistor_element_temperature, per_element: true}
  - {key: [resistor, network, custom], label: "Network (film circuit), custom design, per resistor element", lambda_ref: 0.5, theta_1: 55, theta_basis: resistor_element_temperature, per_element: true}
  - {key: [resistor, metal_oxide, standard], label: "Metal oxide", lambda_ref: 5, theta_1: 85, theta_basis: resistor_element_temperature}
  - {key: [resistor, wire_wound, standard], label: "Wire-wound", lambda_ref: 5, theta_1: 85, theta_basis: resistor_element_temperature}
  - {key: [resistor, variable, standard], label: "Variable resistor", lambda_ref: 30, theta_1: 55, theta_basis: resistor_element_temperature}
  # --- Table 3: inductors and transformers (theta_1 = average winding temperature) ---
  - {key: [inductor, emc, le_3a], label: "Inductor for EMC applications, <= 3 A", lambda_ref: 1.5, theta_1: 60, theta_basis: winding_temperature, band: {parameter: current, op: le, threshold: 3, unit: "A"}}
  - {key: [inductor, emc, gt_3a], label: "Inductor for EMC applications, > 3 A", lambda_ref: 3, theta_1: 85, theta_basis: winding_temperature, band: {parameter: current, op: gt, threshold: 3, unit: "A"}}
  - {key: [inductor, signal, low_frequency], label: "Low-frequency inductors and transformers, <= 25 kHz", lambda_ref: 3, theta_1: 55, theta_basis: winding_temperature, band: {parameter: frequency, op: le, threshold: 25000, unit: "Hz"}}
  - {key: [inductor, signal, high_frequency], label: "High-frequency inductors and transformers, > 25 kHz", lambda_ref: 5, theta_1: 55, theta_basis: winding_temperature, band: {parameter: frequency, op: gt, threshold: 25000, unit: "Hz"}}
  - {key: [inductor, power_transformer, standard], label: "Mains transformers and SMPS transformers", lambda_ref: 10, theta_1: 85, theta_basis: winding_temperature}
  # --- Table 4: other passive components (no reference temperature) ---
  - {key: [other_passive, varistor, standard], label: "Varistor", lambda_ref: 1}
  - {key: [other_passive, ptc_thermistor, measuring], label: "PTC thermistor, measuring applications", lambda_ref: 5}
  - {key: [other_passive, ptc_thermistor, heating_starting], label: "PTC thermistor, heating and starting applications", lambda_ref: 5}
  - {key: [other_passive, ntc_thermistor, standard], label: "NTC thermistor", lambda_ref: 3}
  - {key: [other_passive, surge_arrester, standard], label: "Surge arrester", lambda_ref: 1}
  - {key: [other_passive, ceramic_resonator, standard], label: "Ceramic resonator", lambda_ref: 5}
  - {key: [other_passive, filter, standard], label: "Filter", lambda_ref: 10}
  - {key: [other_passive, saw, filter], label: "Surface wave filter (SAW)", codes: [OFW, SAW], lambda_ref: 20}
  - {key: [other_passive, saw, oscillator], label: "Surface wave oscillator (SAW oscillator)", codes: [SAW], lambda_ref: 30}
  - {key: [other_passive, oscillator, vco], label: "Voltage-controlled oscillator (VCO)", codes: [VCO], lambda_ref: 40}
  - {key: [other_passive, piezoelectric, transducer_sensor], label: "Piezoelectric transducers and sensors", lambda_ref: 30}
  - {key: [other_passive, crystal, standard], label: "Crystal", lambda_ref: 15}
  - {key: [other_passive, crystal_oscillator, xo], label: "Crystal oscillator, clock (XO)", codes: [XO], lambda_ref: 30}
  - {key: [other_passive, crystal_oscillator, vcxo], label: "Crystal oscillator, voltage controlled (VCXO)", codes: [VCXO], lambda_ref: 60}
  - {key: [other_passive, crystal_oscillator, tcxo], label: "Crystal oscillator, temperature compensated (TCXO)", codes: [TCXO], lambda_ref: 100}
  - {key: [other_passive, crystal_oscillator, ocxo], label: "Crystal oscillator, oven controlled (OCXO)", codes: [OCXO], lambda_ref: 200}
  - {key: [other_passive, feed_through, capacitor], label: "Feed-through capacitor (DUKO)", codes: [DUKO], lambda_ref: 5}
  - {key: [other_passive, feed_through, filter], label: "Feed-through filter (DUFI)", codes: [DUFI], lambda_ref: 5}
  - {key: [other_passive, fuse, standard], label: "Fuse", lambda_ref: 25}
```

```python
# app/engine/data/sn29500/__init__.py
"""
SN 29500-4:2004-03 (passive components) as loaded, validated data.

The tables live in the YAML files beside this module and are transcribed from
the standard (spec Appendices A-C). This module only loads them, runs the
cross-file checks, and exposes lookups. Import fails loudly on any defect.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from app.engine.standard_data import BaseRateRow, Triple, load_yaml, parse_base_rates

_DIR = Path(__file__).parent

EDITION, BASE_RATES = parse_base_rates(load_yaml(_DIR / "base_rates.yaml"))


def base_row(key: Triple) -> Optional[BaseRateRow]:
    return BASE_RATES.get(tuple(key))


def all_keys() -> list[Triple]:
    return list(BASE_RATES)
```

- [ ] **Step 4: Run the test to verify it passes**

Run: `python -m pytest tests/test_sn29500_base_rates.py -q`
Expected: PASS (57 tests)

- [ ] **Step 5: Commit**

```powershell
git add app/engine/data tests/test_sn29500_base_rates.py
git commit -m "Transcribe the SN 29500-4 base failure rates" -m "Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>"
```

---

### Task 4: SN 29500-4 stress-model data and the pivot mapping

**Files:**
- Create: `app/engine/data/sn29500/stress_models.yaml`, `app/engine/data/sn29500/pivot_mapping.yaml`
- Modify: `app/engine/data/sn29500/__init__.py` (replace it with the final version below)
- Test: `tests/test_sn29500_stress_data.py`

**Interfaces:**
- Consumes: `parse_stress_models`, `parse_pivot_mapping`, `StandardDataError` (Task 2); `app.engine.taxonomy._TAXONOMY`
- Produces (module `app.engine.data.sn29500`), in addition to Task 3's:
  - `STRESS: StressModels`
  - `PIVOT: dict[Triple, PivotMapping]`
  - `type_model(key) -> TypeModel | None`
  - `pivot(key) -> PivotMapping | None`
  - `cross_validate(base_rates, stress, pivot, taxonomy) -> None` (pure; raises `StandardDataError`)

- [ ] **Step 1: Write the failing test**

```python
# tests/test_sn29500_stress_data.py
"""SN 29500-4 stress constants, type->group assignment, R, pi_Q and the pivot
mapping, against spec Appendix B / C. Plus the cross-file invariants."""

import dataclasses

import pytest

from app.engine.data import sn29500 as sn
from app.engine.standard_data import StandardDataError
from app.engine.taxonomy import _TAXONOMY

PI_U = {  # Table 5: (C2, C3, U_ref/U_max)
    "film_paper_metallized": (1.07, 3.45, 0.5), "film_polycarbonate": (1.5, 4.56, 0.5),
    "film_ks_kp_kt": (1.29, 4, 0.5), "glass": (1.11, 4.33, 0.5), "mica": (1.12, 2.98, 0.5),
    "ceramic": (1, 4, 0.5), "al_non_solid": (1, 1.36, 0.8), "al_solid": (1.9, 3, 0.8),
    "ta_non_solid": (1, 1.05, 0.5), "ta_solid": (1.04, 9.80, 0.5),
}
PI_T = {  # Tables 6/7: (A, Ea1, Ea2, max tabulated theta)
    "cap_paper_group": (0.999, 0.5, 1.59, 125), "cap_polycarbonate": (0.998, 0.57, 1.63, 125),
    "cap_glass_mica": (0.86, 0.27, 0.84, 85), "cap_ceramic": (1, 0.35, None, 125),
    "cap_al_non_solid": (0.87, 0.5, 0.95, 125), "cap_al_solid": (0.4, 0.14, 0, 125),
    "cap_ta_non_solid": (0.35, 0.54, 0, 85), "cap_ta_solid": (0.961, 0.27, 1.1, 125),
    "cap_variable": (1, 0.15, None, 125),
    "resistor": (0.873, 0.16, 0.44, 125), "inductor": (0.996, 0.06, 1.13, 125),
}
# Appendix B.5: key -> (pi_U group, pi_T group, has pi_Q, R)
C = "capacitor"
ASSIGN = {
    (C, "metal_foil", "polystyrene"): ("film_ks_kp_kt", "cap_paper_group", True, 0.10),
    (C, "metal_foil", "polypropylene"): ("film_ks_kp_kt", "cap_paper_group", True, 0.10),
    (C, "metal_foil", "polycarbonate"): ("film_polycarbonate", "cap_polycarbonate", True, 0.10),
    (C, "metal_foil", "pet"): ("film_ks_kp_kt", "cap_paper_group", True, 0.10),
    (C, "metallized_film", "pet"): ("film_paper_metallized", "cap_paper_group", True, 0.10),
    (C, "metallized_film", "polycarbonate"): ("film_polycarbonate", "cap_polycarbonate", True, 0.10),
    (C, "metallized_film", "polypropylene"): ("film_paper_metallized", "cap_paper_group", True, 0.10),
    (C, "metallized_film", "acetyl_cellulose"): ("film_paper_metallized", "cap_paper_group", True, 0.10),
    (C, "metallized_paper", "standard"): ("film_paper_metallized", "cap_paper_group", True, 0.10),
    (C, "mica", "standard"): ("mica", "cap_glass_mica", True, 0.10),
    (C, "glass", "standard"): ("glass", "cap_glass_mica", True, 0.10),
    (C, "ceramic", "ldc"): ("ceramic", "cap_ceramic", True, 0.10),
    (C, "ceramic", "mdc"): ("ceramic", "cap_ceramic", True, 0.10),
    (C, "ceramic", "hdc"): ("ceramic", "cap_ceramic", True, 0.10),
    (C, "aluminium_electrolytic", "non_solid"): ("al_non_solid", "cap_al_non_solid", True, 0.50),
    (C, "aluminium_electrolytic", "solid"): ("al_solid", "cap_al_solid", True, 0.50),
    (C, "tantalum_electrolytic", "non_solid"): ("ta_non_solid", "cap_ta_non_solid", True, 0.50),
    (C, "tantalum_electrolytic", "solid"): ("ta_solid", "cap_ta_solid", True, 0.50),
    (C, "variable", "standard"): (None, "cap_variable", True, 0.10),
}


def test_constants():
    assert (sn.STRESS.inv_k, sn.STRESS.kelvin_offset, sn.STRESS.theta_u_ref) == (11605, 273, 40)


@pytest.mark.parametrize("name", sorted(PI_U))
def test_pi_u_groups(name):
    g = sn.STRESS.pi_U[name]
    assert (g.c2, g.c3, g.u_ref_over_u_max) == pytest.approx(PI_U[name])
    assert g.hold_below == 0.1


@pytest.mark.parametrize("name", sorted(PI_T))
def test_pi_t_groups(name):
    A, e1, e2, hi = PI_T[name]
    g = sn.STRESS.pi_T[name]
    assert (g.A, g.ea1, g.max_tabulated_theta) == pytest.approx((A, e1, hi))
    assert g.ea2 == e2
    assert g.hold_below == (25 if name in ("resistor", "inductor") else None)
    assert g.min_tabulated_theta == (25 if name in ("resistor", "inductor") else 20)


def test_ta_non_solid_keeps_the_constant_term():
    # spec 5E: Ea2 = 0, NOT None
    assert sn.STRESS.pi_T["cap_ta_non_solid"].ea2 == 0.0


@pytest.mark.parametrize("key", sorted(ASSIGN))
def test_capacitor_assignment(key):
    pu, pt, has_q, r = ASSIGN[key]
    t = sn.type_model(key)
    assert (t.pi_U, t.pi_T, t.pi_Q is not None, t.r) == (pu, pt, has_q, r)


def test_resistor_inductor_other_assignment():
    for key in sn.all_keys():
        t = sn.type_model(key)
        if key[0] == "resistor":
            assert (t.pi_U, t.pi_T, t.pi_Q, t.r) == (None, "resistor", None, 0.05)
        elif key[0] == "inductor":
            assert (t.pi_U, t.pi_T, t.pi_Q, t.r) == (None, "inductor", None, 0.05)
        elif key[0] == "other_passive":
            r = 1.00 if key == ("other_passive", "surge_arrester", "standard") else 0.08
            assert (t.pi_U, t.pi_T, t.pi_Q, t.r) == (None, None, None, r)


def test_pi_q():
    g = sn.STRESS.pi_Q["capacitor"]
    assert g.input == "quality_grade" and g.values == {"LL": 1.0, "GP": 2.0}


PIVOT = {  # Appendix C (non-trivial rows)
    (C, "metal_foil", "polystyrene"): (C, "film", "polystyrene_pp_pet"),
    (C, "metal_foil", "polycarbonate"): (C, "film", "polycarbonate"),
    (C, "metallized_film", "polycarbonate"): (C, "film", "polycarbonate"),
    (C, "metallized_film", "pet"): (C, "film", "paper_metallized"),
    (C, "metallized_paper", "standard"): (C, "film", "paper_metallized"),
    (C, "ceramic", "hdc"): (C, "ceramic", "standard"),
    ("resistor", "carbon_film", "gt_100k"): ("resistor", "carbon_film", "standard"),
    ("resistor", "network", "custom"): ("resistor", "network_film", "standard"),
    ("inductor", "signal", "low_frequency"): ("inductor", "low_frequency", "standard"),
    ("inductor", "power_transformer", "standard"): ("inductor", "mains_smps_transformer", "standard"),
    ("other_passive", "ptc_thermistor", "heating_starting"): ("other_passive", "thermistor", "ptc"),
    ("other_passive", "ntc_thermistor", "standard"): ("other_passive", "thermistor", "ntc"),
    ("other_passive", "oscillator", "vco"): ("other_passive", "saw_vco", "standard"),
    ("other_passive", "crystal_oscillator", "ocxo"): ("other_passive", "crystal_oscillator", "standard"),
    ("other_passive", "feed_through", "capacitor"): ("other_passive", "feedthrough", "capacitor"),
    ("other_passive", "saw", "filter"): ("other_passive", "filter", "standard"),
}


@pytest.mark.parametrize("key", sorted(PIVOT))
def test_pivot_targets(key):
    assert sn.pivot(key).maps_to == PIVOT[key]


def test_every_type_has_a_pivot_that_resolves():
    for key in sn.all_keys():
        target = sn.pivot(key).maps_to
        assert target in _TAXONOMY and not _TAXONOMY[target].get("deprecated")


def test_ceramic_derives_class():
    assert sn.pivot((C, "ceramic", "ldc")).derives == {"ceramic_class": "class1"}
    assert sn.pivot((C, "ceramic", "mdc")).derives == {"ceramic_class": "class2_3"}
    assert sn.pivot((C, "ceramic", "hdc")).derives == {"ceramic_class": "class2_3"}


def test_saw_filter_is_the_only_ambiguous_row():
    amb = [k for k in sn.all_keys() if sn.pivot(k).ambiguous]
    assert amb == [("other_passive", "saw", "filter")]
    assert sn.pivot(amb[0]).alternatives == (("other_passive", "saw_vco", "standard"),)


def test_cross_validate_rejects_table1_table5_disagreement():
    key = (C, "ceramic", "ldc")
    bad_row = dataclasses.replace(sn.BASE_RATES[key], u_ref_over_u_max=0.8)
    with pytest.raises(StandardDataError, match="Table 1"):
        sn.cross_validate({**sn.BASE_RATES, key: bad_row}, sn.STRESS, sn.PIVOT, _TAXONOMY)


def test_cross_validate_rejects_pi_t_without_theta_1():
    key = ("resistor", "metal_film", "standard")
    bad_row = dataclasses.replace(sn.BASE_RATES[key], theta_1=None, theta_basis=None)
    with pytest.raises(StandardDataError, match="theta_1"):
        sn.cross_validate({**sn.BASE_RATES, key: bad_row}, sn.STRESS, sn.PIVOT, _TAXONOMY)


def test_cross_validate_rejects_missing_type():
    base = dict(sn.BASE_RATES)
    base.pop(("other_passive", "fuse", "standard"))
    with pytest.raises(StandardDataError, match="keys"):
        sn.cross_validate(base, sn.STRESS, sn.PIVOT, _TAXONOMY)


def test_cross_validate_rejects_unknown_pivot_target():
    key = ("other_passive", "fuse", "standard")
    bad = dataclasses.replace(sn.PIVOT[key], maps_to=("other_passive", "nope", "nope"))
    with pytest.raises(StandardDataError, match="IEC 61709"):
        sn.cross_validate(sn.BASE_RATES, sn.STRESS, {**sn.PIVOT, key: bad}, _TAXONOMY)
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `python -m pytest tests/test_sn29500_stress_data.py -q`
Expected: FAIL with `AttributeError: module 'app.engine.data.sn29500' has no attribute 'STRESS'`

- [ ] **Step 3: Write the data files and the final module**

```yaml
# app/engine/data/sn29500/stress_models.yaml
# SN 29500-4:2004-03 stress models (eqs. 4.1-4.6, Tables 5-10).
# Transcription confirmed 2026-09-22 (spec Appendix B). Tables 5, 6 and 8 are
# NOT stored: they are rounded samples of eqs. 4.4/4.5 and live in
# tests/test_sn29500_golden.py as fixtures (spec D12).
standard: SN29500
constants:
  boltzmann_inv_ev: 11605     # eq. 4.5 writes z = 11605 * (...)  (spec D13)
  kelvin_offset: 273          # T = theta + 273
  theta_u_ref: 40             # theta_U,ref, reference ambient (Tables 6, 7)

# Table 5 -- eq. 4.4. hold_below: Table 5 tabulates "<= 0.1" (spec D16).
pi_U:
  film_paper_metallized: {C2: 1.07, C3: 3.45, u_ref_over_u_max: 0.5, hold_below: 0.1}
  film_polycarbonate:    {C2: 1.5,  C3: 4.56, u_ref_over_u_max: 0.5, hold_below: 0.1}
  film_ks_kp_kt:         {C2: 1.29, C3: 4,    u_ref_over_u_max: 0.5, hold_below: 0.1}
  glass:                 {C2: 1.11, C3: 4.33, u_ref_over_u_max: 0.5, hold_below: 0.1}
  mica:                  {C2: 1.12, C3: 2.98, u_ref_over_u_max: 0.5, hold_below: 0.1}
  ceramic:               {C2: 1,    C3: 4,    u_ref_over_u_max: 0.5, hold_below: 0.1}
  al_non_solid:          {C2: 1,    C3: 1.36, u_ref_over_u_max: 0.8, hold_below: 0.1}
  al_solid:              {C2: 1.9,  C3: 3,    u_ref_over_u_max: 0.8, hold_below: 0.1}
  ta_non_solid:          {C2: 1,    C3: 1.05, u_ref_over_u_max: 0.5, hold_below: 0.1}
  ta_solid:              {C2: 1.04, C3: 9.80, u_ref_over_u_max: 0.5, hold_below: 0.1}

# Tables 6 and 7 -- eq. 4.5. Ea2: null = single-energy; Ea2: 0 keeps the (1-A)
# term (spec 5E). Capacitor Table 6 starts at 20 C (no "<="): compute and flag
# below it. Table 8 starts at "<= 25" C: hold (spec D16).
pi_T:
  cap_paper_group:   {A: 0.999, Ea1: 0.5,  Ea2: 1.59, min_tabulated_theta: 20, max_tabulated_theta: 125}
  cap_polycarbonate: {A: 0.998, Ea1: 0.57, Ea2: 1.63, min_tabulated_theta: 20, max_tabulated_theta: 125}
  cap_glass_mica:    {A: 0.86,  Ea1: 0.27, Ea2: 0.84, min_tabulated_theta: 20, max_tabulated_theta: 85}
  cap_ceramic:       {A: 1,     Ea1: 0.35, Ea2: null, min_tabulated_theta: 20, max_tabulated_theta: 125}
  cap_al_non_solid:  {A: 0.87,  Ea1: 0.5,  Ea2: 0.95, min_tabulated_theta: 20, max_tabulated_theta: 125}
  cap_al_solid:      {A: 0.4,   Ea1: 0.14, Ea2: 0,    min_tabulated_theta: 20, max_tabulated_theta: 125}
  cap_ta_non_solid:  {A: 0.35,  Ea1: 0.54, Ea2: 0,    min_tabulated_theta: 20, max_tabulated_theta: 85}
  cap_ta_solid:      {A: 0.961, Ea1: 0.27, Ea2: 1.1,  min_tabulated_theta: 20, max_tabulated_theta: 125}
  cap_variable:      {A: 1,     Ea1: 0.15, Ea2: null, min_tabulated_theta: 20, max_tabulated_theta: 125}
  resistor:          {A: 0.873, Ea1: 0.16, Ea2: 0.44, min_tabulated_theta: 25, max_tabulated_theta: 125, hold_below: 25}
  inductor:          {A: 0.996, Ea1: 0.06, Ea2: 1.13, min_tabulated_theta: 25, max_tabulated_theta: 125, hold_below: 25}

# Table 9 -- identical for every capacitor type.
pi_Q:
  capacitor: {input: quality_grade, values: {LL: 1, GP: 2}}

# Type -> factor groups (spec Appendix B.5). R is Table 10.
types:
  - {key: [capacitor, metal_foil, polystyrene],            pi_U: film_ks_kp_kt,         pi_T: cap_paper_group,   pi_Q: capacitor, R: 0.10}
  - {key: [capacitor, metal_foil, polypropylene],          pi_U: film_ks_kp_kt,         pi_T: cap_paper_group,   pi_Q: capacitor, R: 0.10}
  - {key: [capacitor, metal_foil, polycarbonate],          pi_U: film_polycarbonate,    pi_T: cap_polycarbonate, pi_Q: capacitor, R: 0.10}
  - {key: [capacitor, metal_foil, pet],                    pi_U: film_ks_kp_kt,         pi_T: cap_paper_group,   pi_Q: capacitor, R: 0.10}
  - {key: [capacitor, metallized_film, pet],               pi_U: film_paper_metallized, pi_T: cap_paper_group,   pi_Q: capacitor, R: 0.10}
  - {key: [capacitor, metallized_film, polycarbonate],     pi_U: film_polycarbonate,    pi_T: cap_polycarbonate, pi_Q: capacitor, R: 0.10}
  - {key: [capacitor, metallized_film, polypropylene],     pi_U: film_paper_metallized, pi_T: cap_paper_group,   pi_Q: capacitor, R: 0.10}
  - {key: [capacitor, metallized_film, acetyl_cellulose],  pi_U: film_paper_metallized, pi_T: cap_paper_group,   pi_Q: capacitor, R: 0.10}
  - {key: [capacitor, metallized_paper, standard],         pi_U: film_paper_metallized, pi_T: cap_paper_group,   pi_Q: capacitor, R: 0.10}
  - {key: [capacitor, mica, standard],                     pi_U: mica,                  pi_T: cap_glass_mica,    pi_Q: capacitor, R: 0.10}
  - {key: [capacitor, glass, standard],                    pi_U: glass,                 pi_T: cap_glass_mica,    pi_Q: capacitor, R: 0.10}
  - {key: [capacitor, ceramic, ldc],                       pi_U: ceramic,               pi_T: cap_ceramic,       pi_Q: capacitor, R: 0.10}
  - {key: [capacitor, ceramic, mdc],                       pi_U: ceramic,               pi_T: cap_ceramic,       pi_Q: capacitor, R: 0.10}
  - {key: [capacitor, ceramic, hdc],                       pi_U: ceramic,               pi_T: cap_ceramic,       pi_Q: capacitor, R: 0.10}
  - {key: [capacitor, aluminium_electrolytic, non_solid],  pi_U: al_non_solid,          pi_T: cap_al_non_solid,  pi_Q: capacitor, R: 0.50}
  - {key: [capacitor, aluminium_electrolytic, solid],      pi_U: al_solid,              pi_T: cap_al_solid,      pi_Q: capacitor, R: 0.50}
  - {key: [capacitor, tantalum_electrolytic, non_solid],   pi_U: ta_non_solid,          pi_T: cap_ta_non_solid,  pi_Q: capacitor, R: 0.50}
  - {key: [capacitor, tantalum_electrolytic, solid],       pi_U: ta_solid,              pi_T: cap_ta_solid,      pi_Q: capacitor, R: 0.50}
  - {key: [capacitor, variable, standard],                                              pi_T: cap_variable,      pi_Q: capacitor, R: 0.10}
  - {key: [resistor, carbon_film, le_100k],     pi_T: resistor, R: 0.05}
  - {key: [resistor, carbon_film, gt_100k],     pi_T: resistor, R: 0.05}
  - {key: [resistor, metal_film, standard],     pi_T: resistor, R: 0.05}
  - {key: [resistor, network, standard],        pi_T: resistor, R: 0.05}
  - {key: [resistor, network, custom],          pi_T: resistor, R: 0.05}
  - {key: [resistor, metal_oxide, standard],    pi_T: resistor, R: 0.05}
  - {key: [resistor, wire_wound, standard],     pi_T: resistor, R: 0.05}
  - {key: [resistor, variable, standard],       pi_T: resistor, R: 0.05}
  - {key: [inductor, emc, le_3a],               pi_T: inductor, R: 0.05}
  - {key: [inductor, emc, gt_3a],               pi_T: inductor, R: 0.05}
  - {key: [inductor, signal, low_frequency],    pi_T: inductor, R: 0.05}
  - {key: [inductor, signal, high_frequency],   pi_T: inductor, R: 0.05}
  - {key: [inductor, power_transformer, standard], pi_T: inductor, R: 0.05}
  - {key: [other_passive, varistor, standard],             R: 0.08}
  - {key: [other_passive, ptc_thermistor, measuring],      R: 0.08}
  - {key: [other_passive, ptc_thermistor, heating_starting], R: 0.08}
  - {key: [other_passive, ntc_thermistor, standard],       R: 0.08}
  - {key: [other_passive, surge_arrester, standard],       R: 1.00}
  - {key: [other_passive, ceramic_resonator, standard],    R: 0.08}
  - {key: [other_passive, filter, standard],               R: 0.08}
  - {key: [other_passive, saw, filter],                    R: 0.08}
  - {key: [other_passive, saw, oscillator],                R: 0.08}
  - {key: [other_passive, oscillator, vco],                R: 0.08}
  - {key: [other_passive, piezoelectric, transducer_sensor], R: 0.08}
  - {key: [other_passive, crystal, standard],              R: 0.08}
  - {key: [other_passive, crystal_oscillator, xo],         R: 0.08}
  - {key: [other_passive, crystal_oscillator, vcxo],       R: 0.08}
  - {key: [other_passive, crystal_oscillator, tcxo],       R: 0.08}
  - {key: [other_passive, crystal_oscillator, ocxo],       R: 0.08}
  - {key: [other_passive, feed_through, capacitor],        R: 0.08}
  - {key: [other_passive, feed_through, filter],           R: 0.08}
  - {key: [other_passive, fuse, standard],                 R: 0.08}
```

```yaml
# app/engine/data/sn29500/pivot_mapping.yaml
# SN 29500-4 type -> IEC 61709 leaf (the pivot vocabulary, spec D22).
# Used ONLY to select the IEC 61709 Annex A failure-mode table (spec D1).
# Reviewed and approved 2026-09-22 (spec Appendix C, D24).
rows:
  - {key: [capacitor, metal_foil, polystyrene],           maps_to: [capacitor, film, polystyrene_pp_pet]}
  - {key: [capacitor, metal_foil, polypropylene],         maps_to: [capacitor, film, polystyrene_pp_pet]}
  - {key: [capacitor, metal_foil, polycarbonate],         maps_to: [capacitor, film, polycarbonate]}
  - {key: [capacitor, metal_foil, pet],                   maps_to: [capacitor, film, polystyrene_pp_pet]}
  - {key: [capacitor, metallized_film, pet],              maps_to: [capacitor, film, paper_metallized]}
  - {key: [capacitor, metallized_film, polycarbonate],    maps_to: [capacitor, film, polycarbonate]}
  - {key: [capacitor, metallized_film, polypropylene],    maps_to: [capacitor, film, paper_metallized]}
  - {key: [capacitor, metallized_film, acetyl_cellulose], maps_to: [capacitor, film, paper_metallized]}
  - {key: [capacitor, metallized_paper, standard],        maps_to: [capacitor, film, paper_metallized]}
  - {key: [capacitor, mica, standard],                    maps_to: [capacitor, mica, standard]}
  - {key: [capacitor, glass, standard],                   maps_to: [capacitor, glass, standard]}
  - {key: [capacitor, ceramic, ldc],                      maps_to: [capacitor, ceramic, standard], derives: {ceramic_class: class1}}
  - {key: [capacitor, ceramic, mdc],                      maps_to: [capacitor, ceramic, standard], derives: {ceramic_class: class2_3}}
  - {key: [capacitor, ceramic, hdc],                      maps_to: [capacitor, ceramic, standard], derives: {ceramic_class: class2_3}}
  - {key: [capacitor, aluminium_electrolytic, non_solid], maps_to: [capacitor, aluminium_electrolytic, non_solid]}
  - {key: [capacitor, aluminium_electrolytic, solid],     maps_to: [capacitor, aluminium_electrolytic, solid]}
  - {key: [capacitor, tantalum_electrolytic, non_solid],  maps_to: [capacitor, tantalum_electrolytic, non_solid]}
  - {key: [capacitor, tantalum_electrolytic, solid],      maps_to: [capacitor, tantalum_electrolytic, solid]}
  - {key: [capacitor, variable, standard],                maps_to: [capacitor, variable, standard]}
  - {key: [resistor, carbon_film, le_100k],               maps_to: [resistor, carbon_film, standard]}
  - {key: [resistor, carbon_film, gt_100k],               maps_to: [resistor, carbon_film, standard]}
  - {key: [resistor, metal_film, standard],               maps_to: [resistor, metal_film, standard]}
  - {key: [resistor, network, standard],                  maps_to: [resistor, network_film, standard]}
  - {key: [resistor, network, custom],                    maps_to: [resistor, network_film, standard]}
  - {key: [resistor, metal_oxide, standard],              maps_to: [resistor, metal_oxide, standard]}
  - {key: [resistor, wire_wound, standard],               maps_to: [resistor, wire_wound, standard]}
  - {key: [resistor, variable, standard],                 maps_to: [resistor, variable, standard]}
  - {key: [inductor, emc, le_3a],                         maps_to: [inductor, emc, le_3a]}
  - {key: [inductor, emc, gt_3a],                         maps_to: [inductor, emc, gt_3a]}
  - {key: [inductor, signal, low_frequency],              maps_to: [inductor, low_frequency, standard]}
  - {key: [inductor, signal, high_frequency],             maps_to: [inductor, high_frequency, standard]}
  - {key: [inductor, power_transformer, standard],        maps_to: [inductor, mains_smps_transformer, standard]}
  - {key: [other_passive, varistor, standard],            maps_to: [other_passive, varistor, standard]}
  - {key: [other_passive, ptc_thermistor, measuring],     maps_to: [other_passive, thermistor, ptc]}
  - {key: [other_passive, ptc_thermistor, heating_starting], maps_to: [other_passive, thermistor, ptc]}
  - {key: [other_passive, ntc_thermistor, standard],      maps_to: [other_passive, thermistor, ntc]}
  - {key: [other_passive, surge_arrester, standard],      maps_to: [other_passive, surge_arrester, standard]}
  - {key: [other_passive, ceramic_resonator, standard],   maps_to: [other_passive, ceramic_resonator, standard]}
  - {key: [other_passive, filter, standard],              maps_to: [other_passive, filter, standard]}
  - {key: [other_passive, saw, filter],                   maps_to: [other_passive, filter, standard], alternatives: [[other_passive, saw_vco, standard]], ambiguous: true}
  - {key: [other_passive, saw, oscillator],               maps_to: [other_passive, saw_vco, standard]}
  - {key: [other_passive, oscillator, vco],               maps_to: [other_passive, saw_vco, standard]}
  - {key: [other_passive, piezoelectric, transducer_sensor], maps_to: [other_passive, piezoelectric, standard]}
  - {key: [other_passive, crystal, standard],             maps_to: [other_passive, crystal, standard]}
  - {key: [other_passive, crystal_oscillator, xo],        maps_to: [other_passive, crystal_oscillator, standard]}
  - {key: [other_passive, crystal_oscillator, vcxo],      maps_to: [other_passive, crystal_oscillator, standard]}
  - {key: [other_passive, crystal_oscillator, tcxo],      maps_to: [other_passive, crystal_oscillator, standard]}
  - {key: [other_passive, crystal_oscillator, ocxo],      maps_to: [other_passive, crystal_oscillator, standard]}
  - {key: [other_passive, feed_through, capacitor],       maps_to: [other_passive, feedthrough, capacitor]}
  - {key: [other_passive, feed_through, filter],          maps_to: [other_passive, feedthrough, filter]}
  - {key: [other_passive, fuse, standard],                maps_to: [other_passive, fuse, standard]}
```

```python
# app/engine/data/sn29500/__init__.py
"""
SN 29500-4:2004-03 (passive components) as loaded, validated data.

The tables live in the YAML files beside this module, transcribed from the
standard (spec Appendices A-C). This module loads them, runs the CROSS-FILE
checks no single parser can make, and exposes lookups. Import fails loudly on
any defect, so a transcription slip can never become a wrong number.
"""

from __future__ import annotations

from pathlib import Path
from typing import Mapping, Optional

from app.engine.standard_data import (
    BaseRateRow,
    PivotMapping,
    StandardDataError,
    StressModels,
    Triple,
    TypeModel,
    load_yaml,
    parse_base_rates,
    parse_pivot_mapping,
    parse_stress_models,
)

_DIR = Path(__file__).parent

EDITION, BASE_RATES = parse_base_rates(load_yaml(_DIR / "base_rates.yaml"))
STRESS: StressModels = parse_stress_models(load_yaml(_DIR / "stress_models.yaml"))
PIVOT: dict[Triple, PivotMapping] = parse_pivot_mapping(load_yaml(_DIR / "pivot_mapping.yaml"))


def base_row(key: Triple) -> Optional[BaseRateRow]:
    return BASE_RATES.get(tuple(key))


def type_model(key: Triple) -> Optional[TypeModel]:
    return STRESS.types.get(tuple(key))


def pivot(key: Triple) -> Optional[PivotMapping]:
    return PIVOT.get(tuple(key))


def all_keys() -> list[Triple]:
    return list(BASE_RATES)


def cross_validate(
    base_rates: Mapping[Triple, BaseRateRow],
    stress: StressModels,
    pivot_map: Mapping[Triple, PivotMapping],
    taxonomy: Mapping,
) -> None:
    """Invariants that span files. Pure, so tests can feed it broken copies."""
    keys = set(base_rates)
    if set(stress.types) != keys or set(pivot_map) != keys:
        raise StandardDataError(
            "SN 29500 keys differ between files: "
            f"base-only {sorted(keys - set(stress.types))}, "
            f"stress-only {sorted(set(stress.types) - keys)}, "
            f"pivot mismatch {sorted(keys ^ set(pivot_map))}"
        )
    for key, row in base_rates.items():
        model = stress.types[key]
        if (model.pi_T is None) != (row.theta_1 is None):
            raise StandardDataError(
                f"{key}: a type has a pi_T model exactly when it has a theta_1 "
                f"(pi_T={model.pi_T!r}, theta_1={row.theta_1!r})"
            )
        if model.pi_U is not None:
            group_u = stress.pi_U[model.pi_U].u_ref_over_u_max
            if row.u_ref_over_u_max != group_u:
                raise StandardDataError(
                    f"{key}: U_ref/U_max in Table 1 ({row.u_ref_over_u_max}) differs "
                    f"from its Table 5 group {model.pi_U!r} ({group_u})"
                )
        elif row.u_ref_over_u_max is not None:
            raise StandardDataError(f"{key}: has U_ref/U_max in Table 1 but no pi_U model")
    for key, m in pivot_map.items():
        for target in (m.maps_to, *m.alternatives):
            trow = taxonomy.get(target)
            if trow is None or trow.get("deprecated"):
                raise StandardDataError(
                    f"{key}: pivot target {target} is not a selectable IEC 61709 leaf"
                )


def _check() -> None:
    from app.engine.taxonomy import _TAXONOMY
    cross_validate(BASE_RATES, STRESS, PIVOT, _TAXONOMY)


_check()
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `python -m pytest tests/test_sn29500_stress_data.py tests/test_sn29500_base_rates.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```powershell
git add app/engine/data/sn29500 tests/test_sn29500_stress_data.py
git commit -m "Transcribe the SN 29500-4 stress models and IEC 61709 mapping" -m "Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>"
```

---

### Task 5: Stress-factor forms and the SN golden tables

**Files:**
- Create: `app/engine/forms.py`
- Test: `tests/test_engine_forms.py`, `tests/test_sn29500_golden.py`

**Interfaces:**
- Consumes: `stress_factors._arrhenius_numerator(z, A, ea1, ea2)`, `stress_factors._exp_or_raise(arg, *, factor, inputs)`, `app.engine.data.sn29500.STRESS` (Task 4)
- Produces:
  - `arrhenius_2ea_steps(theta_2, theta_1, *, A, ea1, ea2, inv_k, theta_u_ref, kelvin_offset) -> dict`, with keys `t_2_K, t_1_K, z, z_ref, numerator, denominator, pi_T`
  - `voltage_ratio(ratio, *, c2, c3, u_ref_ratio, label) -> float`
  - `categorical(value, *, values, input_name, label) -> float`

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_engine_forms.py
"""The standard-agnostic forms. arrhenius_2ea_steps with IEC 61709's constants
must reproduce stress_factors.pi_t exactly -- proof it is the same equation."""

import pytest

from app.engine.constants import BOLTZMANN_EV, KELVIN_OFFSET
from app.engine.exceptions import MissingRequiredInput, StressFactorDomainError
from app.engine.forms import arrhenius_2ea_steps, categorical, voltage_ratio
from app.engine.stress_factors import pi_t, pi_u_ratio


@pytest.mark.parametrize("t2, t1, A, e1, e2", [
    (80, 55, 0.873, 0.16, 0.44), (125, 40, 0.998, 0.57, 1.63),
    (60, 40, 1.0, 0.35, None), (80, 40, 0.4, 0.14, 0.0),
])
def test_same_equation_as_iec61709(t2, t1, A, e1, e2):
    got = arrhenius_2ea_steps(t2, t1, A=A, ea1=e1, ea2=e2, inv_k=1 / BOLTZMANN_EV,
                              theta_u_ref=40, kelvin_offset=KELVIN_OFFSET)["pi_T"]
    assert got == pytest.approx(pi_t(t2, t1, A, e1, e2), rel=1e-12)


def test_pi_t_is_one_on_the_diagonal():
    s = arrhenius_2ea_steps(55, 55, A=0.873, ea1=0.16, ea2=0.44, inv_k=11605,
                            theta_u_ref=40, kelvin_offset=273)
    assert s["pi_T"] == pytest.approx(1.0) and s["z"] == pytest.approx(s["z_ref"])


def test_absolute_zero_is_a_domain_error():
    with pytest.raises(StressFactorDomainError):
        arrhenius_2ea_steps(-273, 40, A=1, ea1=0.3, ea2=None, inv_k=11605,
                            theta_u_ref=40, kelvin_offset=273)


def test_voltage_ratio_matches_pi_u_ratio():
    assert voltage_ratio(0.6, c2=1.07, c3=3.45, u_ref_ratio=0.5, label="t") == pytest.approx(
        pi_u_ratio(0.6, 1.07, 3.45, 0.5), rel=1e-12)


def test_voltage_ratio_rejects_negative():
    with pytest.raises(StressFactorDomainError):
        voltage_ratio(-0.1, c2=1, c3=4, u_ref_ratio=0.5, label="t")


def test_categorical():
    assert categorical("GP", values={"LL": 1.0, "GP": 2.0}, input_name="quality_grade", label="t") == 2.0
    with pytest.raises(MissingRequiredInput) as e:
        categorical(None, values={"LL": 1.0}, input_name="quality_grade", label="t")
    assert e.value.field_name == "quality_grade"
    with pytest.raises(MissingRequiredInput):
        categorical("XX", values={"LL": 1.0}, input_name="quality_grade", label="t")
```

```python
# tests/test_sn29500_golden.py
"""Golden fixtures: every tabulated pi value of SN 29500-4 Tables 5, 6 and 8
(spec Appendix B.6), reproduced from eqs. 4.4 / 4.5 with the SN constants.
Tolerance: 6 % relative -- the tables print two significant figures (spec B.6).
A '-' cell (None here) is outside the tabulated range and is not asserted as a
value; the operating stage flags it (tests/test_sn29500_operating.py)."""

import pytest

from app.engine.data import sn29500 as sn
from app.engine.forms import arrhenius_2ea_steps, voltage_ratio

S = sn.STRESS
N = None

RATIOS = [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0]
TABLE5 = {
    "film_paper_metallized": [0.26, 0.36, 0.5, 0.71, 1, 1.4, 2, 2.9, 4.2, 6.1],
    "film_polycarbonate": [0.23, 0.3, 0.42, 0.63, 1, 1.7, 2.9, 5.2, 9.8, 19],
    "film_ks_kp_kt": [0.24, 0.32, 0.45, 0.66, 1, 1.5, 2.4, 3.9, 6.4, 11],
    "glass": [0.19, 0.28, 0.42, 0.64, 1, 1.6, 2.5, 4, 6.3, 10],
    "mica": [0.32, 0.42, 0.55, 0.74, 1, 1.4, 1.9, 2.6, 3.6, 5],
    "ceramic": [0.2, 0.3, 0.45, 0.67, 1, 1.5, 2.2, 3.3, 5, 7.4],
    "al_non_solid": [0.39, 0.44, 0.51, 0.58, 0.66, 0.76, 0.87, 1, 1.1, 1.3],
    "al_solid": [0.15, 0.16, 0.19, 0.24, 0.31, 0.44, 0.64, 1, 1.6, 2.8],
    "ta_non_solid": [0.66, 0.73, 0.81, 0.9, 1, 1.1, 1.2, 1.4, 1.5, 1.7],
    "ta_solid": [0.021, 0.053, 0.14, 0.37, 1, 2.7, 7.4, 20, 56, 154],
}

T6 = [20, 30, 40, 50, 60, 70, 80, 85, 90, 100, 105, 110, 120, 125]
TABLE6 = {
    "cap_paper_group": [0.28, 0.54, 1, 1.8, 3.1, 5.2, 9, 12, 16, 33, 49, 77, 206, 346],
    "cap_polycarbonate": [0.24, 0.5, 1, 1.9, 3.6, 6.7, 13, 18, 27, 63, 103, 173, 514, 900],
    "cap_glass_mica": [0.45, 0.67, 1, 1.54, 2.48, 4.2, 7.45, 10, N, N, N, N, N, N],
    "cap_ceramic": [0.41, 0.65, 1, 1.5, 2.2, 3.1, 4.4, 5.1, 6, 8.1, 9.3, 10.7, 14, 16],
    "cap_al_non_solid": [0.26, 0.51, 1, 1.9, 3.7, 7.2, 14, 20, 28, 55, 77, 107, 206, 286],
    "cap_al_solid": [0.88, 0.94, 1, 1.07, 1.15, 1.23, 1.32, 1.37, 1.42, 1.52, 1.6, 1.63, 1.75, 1.81],
    "cap_ta_non_solid": [0.74, 0.83, 1, 1.3, 1.8, 2.7, 4, 5, N, N, N, N, N, N],
    "cap_ta_solid": [0.49, 0.7, 1, 1.45, 2.2, 3.7, 7, 10, 15, 32, 49, 73, 165, 245],
    "cap_variable": [0.68, 0.83, 1, 1.2, 1.4, 1.6, 1.9, 2, 2.2, 2.5, 2.6, 2.8, 3.1, 3.3],
}

T8 = [25, 30, 40, 50, 60, 70, 80, 90, 100, 110, 120, 125]
TABLE8 = {
    ("resistor", 55): [0.49, 0.56, 0.71, 0.89, 1.1, 1.4, 1.8, 2.2, 2.8, 3.6, 4.6, 5.1],
    ("resistor", 85): [0.25, 0.28, 0.35, 0.45, 0.56, 0.71, 0.89, 1.1, 1.4, 1.8, 2.3, 2.6],
    ("inductor", 55): [0.79, 0.82, 0.89, 0.96, 1.1, 1.2, 1.5, 2.3, 4.3, 8.8, 19, 29],
    ("inductor", 60): [0.75, 0.78, 0.84, 0.91, 1, 1.1, 1.5, 2.2, 4, 8.4, 18, 27],
    ("inductor", 85): [0.43, 0.44, 0.48, 0.52, 0.57, 0.66, 0.83, 1.3, 2.3, 4.8, 10, 15],
}


def _pi_t(group, theta_2, theta_1):
    g = S.pi_T[group]
    return arrhenius_2ea_steps(theta_2, theta_1, A=g.A, ea1=g.ea1, ea2=g.ea2, inv_k=S.inv_k,
                               theta_u_ref=S.theta_u_ref, kelvin_offset=S.kelvin_offset)["pi_T"]


def _cells(table, columns):
    return [(name, col, val) for name, vals in table.items()
            for col, val in zip(columns, vals) if val is not None]


@pytest.mark.parametrize("group, ratio, tabulated", _cells(TABLE5, RATIOS))
def test_table5_pi_u(group, ratio, tabulated):
    g = S.pi_U[group]
    got = voltage_ratio(ratio, c2=g.c2, c3=g.c3, u_ref_ratio=g.u_ref_over_u_max, label="golden")
    assert got == pytest.approx(tabulated, rel=0.06)


@pytest.mark.parametrize("group, theta_2, tabulated", _cells(TABLE6, T6))
def test_table6_capacitor_pi_t(group, theta_2, tabulated):
    assert _pi_t(group, theta_2, 40) == pytest.approx(tabulated, rel=0.06)


@pytest.mark.parametrize("key, theta_2, tabulated", _cells(TABLE8, T8))
def test_table8_resistor_inductor_pi_t(key, theta_2, tabulated):
    group, theta_1 = key
    assert _pi_t(group, theta_2, theta_1) == pytest.approx(tabulated, rel=0.06)


def test_fixture_size():
    assert len(_cells(TABLE5, RATIOS)) + len(_cells(TABLE6, T6)) + len(_cells(TABLE8, T8)) == 274
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `python -m pytest tests/test_engine_forms.py tests/test_sn29500_golden.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'app.engine.forms'`

- [ ] **Step 3: Write the implementation**

```python
# app/engine/forms.py
"""
Standard-agnostic stress-factor FORMS (spec D8, D14).

A form is an equation shape with its constants passed IN. A standard's data
file names the form and supplies the constants; the engine never hard-codes a
standard's numbers here. SN 29500-4 and IEC 61709 share eqs. 4.4/4.5 == Eq 3/6
(spec 5C.2); these wrappers exist so the SN path can pass SN's own constants
(11605, 273, theta_U,ref) without touching the IEC 61709 functions in
stress_factors.py, which stay exactly as they are (spec D20).
"""

from __future__ import annotations

from typing import Mapping, Optional

from app.engine.exceptions import MissingRequiredInput, StressFactorDomainError
from app.engine.stress_factors import _arrhenius_numerator, _exp_or_raise


def arrhenius_2ea_steps(
    theta_2: float,
    theta_1: float,
    *,
    A: float,
    ea1: float,
    ea2: Optional[float],
    inv_k: float,
    theta_u_ref: float,
    kelvin_offset: float,
) -> dict:
    """Two-activation-energy Arrhenius ratio (SN 29500-4 eq. 4.5):

        z     = inv_k * (1/T_U,ref - 1/T_2)
        z_ref = inv_k * (1/T_U,ref - 1/T_1)
        pi_T  = [A e^(Ea1 z) + (1-A) e^(Ea2 z)] / [A e^(Ea1 z_ref) + (1-A) e^(Ea2 z_ref)]

    ea2 None drops the second term (single-energy); ea2 0 keeps it as (1-A).
    Returns the intermediates for the audit trail plus 'pi_T'.
    """
    t_2 = theta_2 + kelvin_offset
    t_1 = theta_1 + kelvin_offset
    t_u = theta_u_ref + kelvin_offset
    if t_2 <= 0 or t_1 <= 0:
        raise StressFactorDomainError(
            "pi_T",
            f"temperature at or below absolute zero (theta_2={theta_2}, "
            f"theta_1={theta_1} degC); no value is defined.",
        )
    z = inv_k * (1.0 / t_u - 1.0 / t_2)
    z_ref = inv_k * (1.0 / t_u - 1.0 / t_1)
    numerator = _arrhenius_numerator(z, A, ea1, ea2)
    denominator = _arrhenius_numerator(z_ref, A, ea1, ea2)
    return {
        "t_2_K": t_2,
        "t_1_K": t_1,
        "z": z,
        "z_ref": z_ref,
        "numerator": numerator,
        "denominator": denominator,
        "pi_T": numerator / denominator,
    }


def voltage_ratio(ratio: float, *, c2: float, c3: float, u_ref_ratio: float, label: str) -> float:
    """pi_U = exp(C3 * (ratio^C2 - u_ref_ratio^C2)) (SN 29500-4 eq. 4.4).
    No clamp here: floors are the caller's per-standard policy."""
    if ratio < 0:
        raise StressFactorDomainError("pi_U", f"negative voltage ratio {ratio}")
    return _exp_or_raise(
        c3 * (ratio ** c2 - u_ref_ratio ** c2),
        factor=f"pi_U ({label})",
        inputs=f"U/U_max={ratio}, C2={c2}, C3={c3}",
    )


def categorical(
    value: Optional[str], *, values: Mapping[str, float], input_name: str, label: str
) -> float:
    """A factor looked up by a categorical input (e.g. pi_Q by quality grade).
    Never defaulted: a missing value raises (spec D15)."""
    if value is None:
        raise MissingRequiredInput(
            input_name,
            f"{label} requires {input_name} (one of {sorted(values)}); it is never "
            f"defaulted, because the choice changes the failure rate.",
        )
    if value not in values:
        raise MissingRequiredInput(
            input_name, f"{value!r} is not a valid {input_name}; expected one of {sorted(values)}."
        )
    return float(values[value])
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `python -m pytest tests/test_engine_forms.py tests/test_sn29500_golden.py -q`
Expected: PASS (all 274 golden cells + the form tests)

- [ ] **Step 5: Commit**

```powershell
git add app/engine/forms.py tests/test_engine_forms.py tests/test_sn29500_golden.py
git commit -m "Reproduce every tabulated SN 29500-4 pi value from its equation" -m "Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>"
```

---

### Task 6: Reference conditions and the SN base norm

**Files:**
- Modify: `app/engine/types.py` (append the two dataclasses below after `OperatingInputs`)
- Create: `app/engine/stages/base/sn29500.py`
- Test: `tests/test_sn29500_base_norm.py`

**Interfaces:**
- Consumes: `app.engine.data.sn29500.base_row`, `EDITION` (Task 3)
- Produces:
  - `types.ReferenceConditions(theta_ref: float|None, theta_basis: str|None, u_ref_ratio: float|None)` (frozen)
  - `types.BaseRate(lambda_ref: float, reference: ReferenceConditions, flags: list[str], detail: dict)`
  - `SN29500BaseNorm().reference_rate(*, component_class, technology, subtype, element_count=None) -> BaseRate`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_sn29500_base_norm.py
import pytest

from app.engine.exceptions import MissingRequiredInput
from app.engine.stages.base.sn29500 import SN29500BaseNorm
from app.engine.types import ReferenceConditions

NORM = SN29500BaseNorm()


def _rate(key, **kw):
    cc, tech, st = key
    return NORM.reference_rate(component_class=cc, technology=tech, subtype=st, **kw)


def test_plain_lookup_and_reference():
    r = _rate(("capacitor", "aluminium_electrolytic", "non_solid"))
    assert r.lambda_ref == 5.0
    assert r.reference == ReferenceConditions(theta_ref=40.0, theta_basis="capacitor_temperature",
                                              u_ref_ratio=0.8)
    assert r.detail["edition"] == "SN 29500-4:2004-03"
    assert any("SN 29500-4:2004-03" in f for f in r.flags)


def test_per_element_network():
    r = _rate(("resistor", "network", "standard"), element_count=8)
    assert r.lambda_ref == pytest.approx(0.8)
    assert r.detail["element_count"] == 8 and r.detail["lambda_tabulated"] == 0.1
    assert any("per element" in f for f in r.flags)


def test_per_element_requires_count():
    with pytest.raises(MissingRequiredInput) as e:
        _rate(("resistor", "network", "custom"))
    assert e.value.field_name == "element_count"


def test_element_count_on_non_network_is_flagged_not_used():
    r = _rate(("resistor", "metal_film", "standard"), element_count=4)
    assert r.lambda_ref == pytest.approx(0.2)
    assert any("element_count (4) ignored" in f for f in r.flags)


def test_table4_has_no_reference_temperature():
    r = _rate(("other_passive", "fuse", "standard"))
    assert r.lambda_ref == 25.0 and r.reference == ReferenceConditions()
    assert any("no reference temperature" in f for f in r.flags)


def test_unknown_type_raises():
    with pytest.raises(MissingRequiredInput) as e:
        _rate(("capacitor", "nope", "nope"))
    assert e.value.field_name == "base_component"
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `python -m pytest tests/test_sn29500_base_norm.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'app.engine.stages.base.sn29500'`

- [ ] **Step 3: Write the implementation**

Append to `app/engine/types.py` (after the `OperatingInputs` class):

```python
@dataclass(frozen=True)
class ReferenceConditions:
    """Where a base rate is defined (spec D19). All None means "not stated":
    the rate is taken to be defined at whatever reference the operating
    standard resolves (Custom; IEC 62380 by its recorded assumption)."""
    theta_ref: Optional[float] = None
    theta_basis: Optional[str] = None      # which temperature theta_ref is
    u_ref_ratio: Optional[float] = None    # U_ref / U_max (or U_rat)


@dataclass
class BaseRate:
    """The BASE axis output, standard-agnostic: the rate, where it is defined,
    audit flags, and a base-specific detail copied into Breakdown.detail['base']."""
    lambda_ref: float
    reference: ReferenceConditions = field(default_factory=ReferenceConditions)
    flags: list[str] = field(default_factory=list)
    detail: dict = field(default_factory=dict)
```

```python
# app/engine/stages/base/sn29500.py
"""
SN 29500-4:2004-03 base-failure-rate norm (Stage 1), spec section 5B.

lambda_ref is a pure lookup by the SN triple, with one rule: resistor networks
are rated PER ELEMENT, so lambda_ref = tabulated x element_count. The reference
conditions (theta_1, its basis, U_ref/U_max) are returned with the rate, so a
different operating standard can reconcile against them (spec D19).
"""

from __future__ import annotations

from typing import Optional

from app.engine.data import sn29500 as sn
from app.engine.exceptions import MissingRequiredInput
from app.engine.types import BaseRate, ReferenceConditions


class SN29500BaseNorm:
    def reference_rate(
        self,
        *,
        component_class: str,
        technology: str,
        subtype: str,
        element_count: Optional[int] = None,
    ) -> BaseRate:
        key = (component_class, technology, subtype)
        row = sn.base_row(key)
        if row is None:
            raise MissingRequiredInput(
                "base_component",
                f"no SN 29500-4 base failure rate for (class={component_class!r}, "
                f"technology={technology!r}, subtype={subtype!r}). Base rates are "
                f"never inferred.",
            )

        flags: list[str] = []
        detail: dict = {
            "standard": "SN29500",
            "edition": sn.EDITION,
            "type": list(key),
            "label": row.label,
            "lambda_tabulated": row.lambda_ref,
        }
        lam = row.lambda_ref
        if row.per_element:
            if element_count is None or element_count < 1:
                raise MissingRequiredInput(
                    "element_count",
                    f"{row.label} is rated PER RESISTOR ELEMENT (SN 29500-4 Table 2); "
                    f"the number of elements (>= 1) is required and is not defaulted.",
                )
            lam = row.lambda_ref * element_count
            detail["element_count"] = element_count
            flags.append(
                f"Base failure rate {row.lambda_ref} FIT per element x {element_count} "
                f"elements = {lam} FIT ({row.label}, {sn.EDITION})."
            )
        else:
            if element_count is not None:
                flags.append(
                    f"element_count ({element_count}) ignored: {row.label} is not "
                    f"rated per element."
                )
            flags.append(f"Base failure rate {lam} FIT from {sn.EDITION} ({row.label}).")

        if row.theta_1 is None:
            flags.append(
                "SN 29500-4 states no reference temperature for this type (Table 4); "
                "its failure rate has no temperature dependence."
            )

        return BaseRate(
            lambda_ref=lam,
            reference=ReferenceConditions(
                theta_ref=row.theta_1,
                theta_basis=row.theta_basis,
                u_ref_ratio=row.u_ref_over_u_max,
            ),
            flags=flags,
            detail=detail,
        )
```

- [ ] **Step 4: Run the test to verify it passes**

Run: `python -m pytest tests/test_sn29500_base_norm.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```powershell
git add app/engine/types.py app/engine/stages/base/sn29500.py tests/test_sn29500_base_norm.py
git commit -m "Look SN 29500 base rates up with their reference conditions" -m "Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>"
```

---

### Task 7: SN operating norm

**Files:**
- Create: `app/engine/stages/operating/sn29500.py`
- Test: `tests/test_sn29500_operating.py`

**Interfaces:**
- Consumes: `arrhenius_2ea_steps`, `voltage_ratio`, `categorical` (Task 5); `sn.type_model`, `sn.base_row`, `sn.STRESS`, `sn.EDITION` (Tasks 3–4); `ReferenceConditions` (Task 6); `core.assemble`; `types.FamilyResult`, `types.Breakdown`
- Produces: `SN29500OperatingNorm().compute(*, component_class, technology, subtype, lambda_ref, theta_op, theta_op_method="direct", u_op_over_u_max=None, quality_grade=None, duty_cycle_w=None, theta_0=None, rated_temp=None, base_reference=ReferenceConditions(), base_is_same_standard=True, base_norm="SN29500", operating_norm="SN29500", modes_norm="Custom") -> Breakdown`
  - Its `detail` keys include:
    - `standard`, `edition`, `model` (`"4.1"`/`"4.2"`/`"4.3"`), `theta_basis`;
    - `pi_T_formula`, `pi_T_steps`, `pi_U_formula`, `pi_U_steps` (the same audit keys the IEC 61709 capacitor plugin emits, so `BreakdownDetails.tsx` renders them);
    - `quality_grade`, `reference_conversion`, `duty_cycle`.

- [ ] **Step 1: Write the failing test** (expected numbers were computed from eqs. 4.4–4.6 on 2026-09-22)

```python
# tests/test_sn29500_operating.py
import pytest

from app.engine.exceptions import MissingRequiredInput
from app.engine.stages.operating.sn29500 import SN29500OperatingNorm
from app.engine.types import ReferenceConditions

NORM = SN29500OperatingNorm()


def _compute(key, **kw):
    cc, tech, st = key
    return NORM.compute(component_class=cc, technology=tech, subtype=st, **kw)


MKT = ("capacitor", "metallized_film", "pet")
AL_NS = ("capacitor", "aluminium_electrolytic", "non_solid")
MF = ("resistor", "metal_film", "standard")
FUSE = ("other_passive", "fuse", "standard")


def test_capacitor_eq_4_1():
    b = _compute(MKT, lambda_ref=0.7, theta_op=70, u_op_over_u_max=0.6, quality_grade="GP")
    assert b.factors["pi_T"] == pytest.approx(5.22875044515297, rel=1e-12)
    assert b.factors["pi_U"] == pytest.approx(1.4247388850677398, rel=1e-12)
    assert b.factors["pi_Q"] == 2.0
    assert b.lambda_op == pytest.approx(10.429445711334568, rel=1e-12)
    assert b.theta_ref == 40.0 and b.theta_ref_method == "table"
    assert b.detail["model"] == "4.1" and b.detail["edition"] == "SN 29500-4:2004-03"
    assert b.detail["pi_T_steps"] and b.detail["pi_U_steps"]


def test_resistor_eq_4_2():
    b = _compute(MF, lambda_ref=0.2, theta_op=80)
    assert set(b.factors) == {"pi_T"}
    assert b.lambda_op == pytest.approx(0.35620598392531255, rel=1e-12)
    assert b.detail["model"] == "4.2" and b.theta_ref == 55.0


def test_resistor_below_25_is_held_and_flagged():
    b = _compute(MF, lambda_ref=0.2, theta_op=10)
    assert b.lambda_op == pytest.approx(0.09958499072600652, rel=1e-12)
    assert b.detail["theta_2_used"] == 25
    assert any("held at 25" in f for f in b.flags)


def test_network_rate_from_base_times_pi_t():
    b = _compute(("resistor", "network", "standard"), lambda_ref=0.8, theta_op=70)
    assert b.lambda_op == pytest.approx(1.1300405285887536, rel=1e-12)


def test_emc_inductor():
    b = _compute(("inductor", "emc", "le_3a"), lambda_ref=1.5, theta_op=100)
    assert b.lambda_op == pytest.approx(6.067093863946945, rel=1e-12)


def test_table4_eq_4_3_no_factors():
    b = _compute(FUSE, lambda_ref=25, theta_op=None)
    assert b.factors == {} and b.lambda_op == 25.0 and b.detail["model"] == "4.3"


def test_theta_on_table4_is_flagged_unused():
    b = _compute(FUSE, lambda_ref=25, theta_op=70)
    assert any("not used" in f for f in b.flags)


def test_ratio_floor_held_at_0_1():
    b = _compute(("capacitor", "ceramic", "mdc"), lambda_ref=2, theta_op=40,
                 u_op_over_u_max=0.05, quality_grade="GP")
    assert b.lambda_op == pytest.approx(0.8075860719786215, rel=1e-12)
    assert b.detail["ratio_used"] == 0.1
    assert any("held at U/U_max = 0.1" in f for f in b.flags)


def test_ratio_above_one_flagged():
    b = _compute(MKT, lambda_ref=0.7, theta_op=40, u_op_over_u_max=1.2, quality_grade="LL")
    assert any("exceeds 1" in f for f in b.flags)


def test_capacitor_below_20_computes_and_flags():
    b = _compute(MKT, lambda_ref=0.7, theta_op=10, u_op_over_u_max=0.5, quality_grade="LL")
    assert b.detail["theta_2_used"] == 10
    assert any("below the tabulated range" in f for f in b.flags)


def test_glass_above_85_flagged():
    b = _compute(("capacitor", "glass", "standard"), lambda_ref=2, theta_op=90,
                 u_op_over_u_max=0.5, quality_grade="LL")
    assert any("above the highest tabulated temperature" in f for f in b.flags)


def test_rated_temperature_exceeded_flagged():
    b = _compute(MF, lambda_ref=0.2, theta_op=130, rated_temp=125)
    assert any("exceeds the rated component temperature" in f for f in b.flags)


def test_variable_capacitor_needs_no_voltage():
    b = _compute(("capacitor", "variable", "standard"), lambda_ref=10, theta_op=40, quality_grade="LL")
    assert set(b.factors) == {"pi_T", "pi_Q"} and b.lambda_op == pytest.approx(10.0)


@pytest.mark.parametrize("key, kw, field", [
    (MKT, dict(theta_op=40, u_op_over_u_max=0.5), "quality_grade"),
    (MKT, dict(theta_op=40, quality_grade="LL"), "voltage.u_op_over_u_rat"),
    (MF, dict(theta_op=None), "theta_op"),
    (("capacitor", "nope", "nope"), dict(theta_op=40), "operating_component"),
])
def test_missing_inputs(key, kw, field):
    with pytest.raises(MissingRequiredInput) as e:
        _compute(key, lambda_ref=1, **kw)
    assert e.value.field_name == field


def test_quality_grade_on_resistor_is_flagged():
    b = _compute(MF, lambda_ref=0.2, theta_op=55, quality_grade="GP")
    assert any("quality_grade ignored" in f for f in b.flags)


def test_intermittent_operation_capacitor():
    b = _compute(AL_NS, lambda_ref=5, theta_op=60, u_op_over_u_max=0.5, quality_grade="LL",
                 duty_cycle_w=0.25, theta_0=30)
    assert b.factors["pi_W"] == pytest.approx(0.32754468596466557, rel=1e-12)
    assert b.lambda_op == pytest.approx(4.05899204995947, rel=1e-12)
    dc = b.detail["duty_cycle"]
    assert dc["R"] == 0.5 and dc["W"] == 0.25 and dc["theta_0"] == 30


def test_intermittent_operation_table4():
    b = _compute(FUSE, lambda_ref=25, theta_op=None, duty_cycle_w=0.5)
    assert b.factors["pi_W"] == pytest.approx(0.54) and b.lambda_op == pytest.approx(13.5)


def test_intermittent_needs_theta_0_when_pi_t_applies():
    with pytest.raises(MissingRequiredInput) as e:
        _compute(MF, lambda_ref=0.2, theta_op=55, duty_cycle_w=0.5)
    assert e.value.field_name == "duty_cycle.theta_0"


def test_continuous_operation_is_a_no_op():
    b = _compute(MF, lambda_ref=0.2, theta_op=80, duty_cycle_w=1.0)
    assert "pi_W" not in b.factors
    assert b.lambda_op == pytest.approx(0.35620598392531255, rel=1e-12)


def test_pi_w_with_zero_lambda_ref():
    b = _compute(MF, lambda_ref=0.0, theta_op=80, duty_cycle_w=0.5, theta_0=30)
    assert b.lambda_op == 0.0 and b.factors["pi_W"] > 0   # no ZeroDivisionError


def test_reconciliation_from_another_base_standard():
    b = _compute(MF, lambda_ref=5, theta_op=55, base_is_same_standard=False,
                 base_reference=ReferenceConditions(theta_ref=85))
    assert b.lambda_ref == pytest.approx(2.4986430325884617, rel=1e-12)
    assert b.lambda_op == pytest.approx(2.4986430325884617, rel=1e-12)
    assert b.detail["reference_conversion"]["pi_T"] == pytest.approx(2.0010861634846115, rel=1e-12)


def test_reconciliation_same_theta_is_noted_not_converted():
    b = _compute(MF, lambda_ref=5, theta_op=55, base_is_same_standard=False,
                 base_reference=ReferenceConditions(theta_ref=55))
    assert b.lambda_ref == 5 and any("agree" in f for f in b.flags)


def test_reconciliation_temperature_independent_type():
    b = _compute(FUSE, lambda_ref=25, theta_op=None, base_is_same_standard=False,
                 base_reference=ReferenceConditions(theta_ref=40))
    assert b.lambda_ref == 25 and any("no temperature dependence" in f for f in b.flags)
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `python -m pytest tests/test_sn29500_operating.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'app.engine.stages.operating.sn29500'`

- [ ] **Step 3: Write the implementation**

```python
# app/engine/stages/operating/sn29500.py
"""
SN 29500-4:2004-03 operating norm (Stage 2), spec sections 5C and 5D.

Spec-driven: which factors a type gets, and their constants, come from
engine/data/sn29500 (stress_models.yaml). This module applies the SN policies
around the shared forms:
  eq. 4.1  capacitors             lambda = lambda_ref * pi_U * pi_T * pi_Q
  eq. 4.2  resistors / inductors  lambda = lambda_ref * pi_T
  eq. 4.3  other passives         lambda = lambda_ref
  eq. 4.6  intermittent operation lambda_W = lambda * pi_W   (optional, D17)
Out-of-range policy (spec 5C.4, D16): hold at SN's "<=" floors and flag;
otherwise compute and flag. Reference reconciliation against a DIFFERENT base
standard (D19): lambda_ref' = lambda_ref / pi_T(theta_ref,base ; theta_1).

pi_W is placed IN `factors`, so core.assemble's invariant
lambda_op == lambda_ref * prod(factors) still holds.
"""

from __future__ import annotations

import math
from typing import Optional

from app.engine.core import assemble
from app.engine.data import sn29500 as sn
from app.engine.exceptions import MissingRequiredInput
from app.engine.forms import arrhenius_2ea_steps, categorical, voltage_ratio
from app.engine.standard_data import ArrheniusGroup
from app.engine.types import Breakdown, FamilyResult, ReferenceConditions, ThetaOpMethod

_BASIS_TEXT = {
    "capacitor_temperature": "capacitor temperature",
    "resistor_element_temperature": "average resistor element (surface) temperature",
    "winding_temperature": "average winding temperature",
}


def _theta_policy(
    theta: float, g: ArrheniusGroup, rated_temp: Optional[float], label: str
) -> tuple[float, list[str]]:
    flags: list[str] = []
    used = theta
    if g.hold_below is not None and theta < g.hold_below:
        used = g.hold_below
        flags.append(
            f"{label} = {theta} C is below the lowest tabulated temperature; pi_T "
            f"held at {g.hold_below} C, as SN 29500-4 Table 8 tabulates '<= {g.hold_below}'."
        )
    elif theta < g.min_tabulated_theta:
        flags.append(
            f"{label} = {theta} C is below the tabulated range (from "
            f"{g.min_tabulated_theta} C); pi_T computed from eq. 4.5."
        )
    if theta > g.max_tabulated_theta:
        flags.append(
            f"{label} = {theta} C is above the highest tabulated temperature for this "
            f"type ({g.max_tabulated_theta} C); pi_T computed from eq. 4.5, which is "
            f"valid only up to the rated component temperature."
        )
    if rated_temp is not None and theta > rated_temp:
        flags.append(
            f"{label} = {theta} C exceeds the rated component temperature "
            f"({rated_temp} C): beyond the validity of SN 29500-4 eq. 4.5; pi_T may "
            f"be optimistic."
        )
    return used, flags


class SN29500OperatingNorm:
    def _pi_t(self, g: ArrheniusGroup, theta_2: float, theta_1: float) -> dict:
        s = sn.STRESS
        return arrhenius_2ea_steps(
            theta_2, theta_1, A=g.A, ea1=g.ea1, ea2=g.ea2,
            inv_k=s.inv_k, theta_u_ref=s.theta_u_ref, kelvin_offset=s.kelvin_offset,
        )

    def compute(
        self,
        *,
        component_class: str,
        technology: str,
        subtype: str,
        lambda_ref: float,
        theta_op: Optional[float],
        theta_op_method: ThetaOpMethod = "direct",
        u_op_over_u_max: Optional[float] = None,
        quality_grade: Optional[str] = None,
        duty_cycle_w: Optional[float] = None,
        theta_0: Optional[float] = None,
        rated_temp: Optional[float] = None,
        base_reference: ReferenceConditions = ReferenceConditions(),
        base_is_same_standard: bool = True,
        base_norm: str = "SN29500",
        operating_norm: str = "SN29500",
        modes_norm: str = "Custom",
    ) -> Breakdown:
        key = (component_class, technology, subtype)
        model = sn.type_model(key)
        row = sn.base_row(key)
        if model is None or row is None:
            raise MissingRequiredInput(
                "operating_component",
                f"no SN 29500-4 stress model for (class={component_class!r}, "
                f"technology={technology!r}, subtype={subtype!r}). Stress models are "
                f"never inferred.",
            )
        s = sn.STRESS
        factors: dict[str, float] = {}
        flags: list[str] = []
        detail: dict = {
            "standard": "SN29500",
            "edition": sn.EDITION,
            "type": list(key),
            "theta_basis": row.theta_basis,
        }

        # --- pi_T (eq. 4.5) -------------------------------------------------
        g_t: Optional[ArrheniusGroup] = s.pi_T[model.pi_T] if model.pi_T else None
        if g_t is not None:
            basis = _BASIS_TEXT.get(row.theta_basis, "component temperature")
            if theta_op is None:
                raise MissingRequiredInput(
                    "theta_op",
                    f"SN 29500-4 eq. 4.5 needs the actual {basis} (theta_2).",
                )
            used, t_flags = _theta_policy(theta_op, g_t, rated_temp, "theta_2")
            flags.extend(t_flags)
            steps = self._pi_t(g_t, used, row.theta_1)
            factors["pi_T"] = steps["pi_T"]
            ea2_txt = "single energy" if g_t.ea2 is None else f"Ea2={g_t.ea2} eV"
            detail.update(
                pi_T_group=model.pi_T, A=g_t.A, ea1=g_t.ea1, ea2=g_t.ea2,
                theta_2_used=used,
                pi_T_formula=(
                    f"pi_T = [A*exp(Ea1*z)+(1-A)*exp(Ea2*z)] / [A*exp(Ea1*z_ref)+"
                    f"(1-A)*exp(Ea2*z_ref)]  (SN 29500-4 eq. 4.5; A={g_t.A}, "
                    f"Ea1={g_t.ea1} eV, {ea2_txt}; T_U,ref=313 K, 11605 1/eV)"
                ),
                pi_T_steps=[
                    {"label": "z", "expr": f"11605*(1/313 - 1/{steps['t_2_K']:.2f})", "value": steps["z"]},
                    {"label": "z_ref", "expr": f"11605*(1/313 - 1/{steps['t_1_K']:.2f})", "value": steps["z_ref"]},
                    {"label": "pi_T", "expr": "numerator / denominator", "value": steps["pi_T"]},
                ],
            )
        elif theta_op is not None:
            flags.append(
                "theta_op was supplied but is not used: SN 29500-4 eq. 4.3 gives this "
                "type no temperature dependence."
            )

        # --- pi_U (eq. 4.4) -------------------------------------------------
        if model.pi_U is not None:
            g_u = s.pi_U[model.pi_U]
            if u_op_over_u_max is None:
                raise MissingRequiredInput(
                    "voltage.u_op_over_u_rat",
                    "SN 29500-4 eq. 4.4 needs the voltage ratio U/U_max (operating "
                    "voltage over maximum permissible operating voltage).",
                )
            ratio = u_op_over_u_max
            if g_u.hold_below is not None and ratio < g_u.hold_below:
                flags.append(
                    f"U/U_max = {ratio} is below the lowest tabulated ratio; pi_U held "
                    f"at U/U_max = {g_u.hold_below}, as SN 29500-4 Table 5 tabulates "
                    f"'<= {g_u.hold_below}'."
                )
                ratio = g_u.hold_below
            if ratio > 1.0:
                flags.append(
                    f"U/U_max = {ratio} exceeds 1: the capacitor is operated above its "
                    f"maximum permissible voltage; pi_U is extrapolated beyond Table 5."
                )
            pi_u = voltage_ratio(ratio, c2=g_u.c2, c3=g_u.c3,
                                 u_ref_ratio=g_u.u_ref_over_u_max, label="SN 29500-4 eq. 4.4")
            factors["pi_U"] = pi_u
            detail.update(
                pi_U_group=model.pi_U, pi_u_form="voltage_ratio", C2=g_u.c2, C3=g_u.c3,
                u_ref_over_u_max=g_u.u_ref_over_u_max, ratio_used=ratio,
                pi_U_formula=(
                    f"pi_U = exp[{g_u.c3} * ((U/U_max)^{g_u.c2} - {g_u.u_ref_over_u_max}^{g_u.c2})]  "
                    f"(SN 29500-4 eq. 4.4, group '{model.pi_U}')"
                ),
                pi_U_steps=[{
                    "label": "pi_U",
                    "expr": f"exp[{g_u.c3} * ({ratio}^{g_u.c2} - {g_u.u_ref_over_u_max}^{g_u.c2})]",
                    "value": pi_u,
                }],
            )
        else:
            detail.setdefault("pi_u_form", "none")

        # --- pi_Q (Table 9) -------------------------------------------------
        if model.pi_Q is not None:
            g_q = s.pi_Q[model.pi_Q]
            factors["pi_Q"] = categorical(quality_grade, values=g_q.values,
                                          input_name="quality_grade",
                                          label="SN 29500-4 Table 9 (pi_Q)")
            detail["quality_grade"] = quality_grade
        elif quality_grade is not None:
            flags.append("quality_grade ignored: SN 29500-4 applies pi_Q to capacitors only.")

        detail["model"] = "4.1" if model.pi_Q else ("4.2" if model.pi_T else "4.3")
        if detail["model"] == "4.3":
            flags.append("SN 29500-4 eq. 4.3: lambda = lambda_ref (no stress factors).")

        # --- reference reconciliation (D19) ---------------------------------
        lam_ref = lambda_ref
        if not base_is_same_standard and base_reference.theta_ref is not None:
            if g_t is None:
                flags.append(
                    "The base standard states a reference temperature, but SN 29500-4 "
                    "gives this type no temperature dependence; no conversion needed."
                )
            elif base_reference.theta_ref == row.theta_1:
                flags.append(
                    f"Reference temperatures agree (base theta_ref = SN theta_1 = "
                    f"{row.theta_1} C); lambda_ref used as given."
                )
            else:
                conv = self._pi_t(g_t, base_reference.theta_ref, row.theta_1)["pi_T"]
                lam_ref = lambda_ref / conv
                detail["reference_conversion"] = {
                    "from_theta_ref": base_reference.theta_ref,
                    "to_theta_ref": row.theta_1,
                    "pi_T": conv,
                    "lambda_ref_in": lambda_ref,
                    "lambda_ref_out": lam_ref,
                }
                flags.append(
                    f"lambda_ref re-expressed from the base standard's theta_ref "
                    f"{base_reference.theta_ref} C to SN theta_1 {row.theta_1} C: "
                    f"{lambda_ref} / pi_T({base_reference.theta_ref}) = {lam_ref} FIT."
                )

        # --- pi_W intermittent operation (eq. 4.6, D17) ---------------------
        if duty_cycle_w is not None and duty_cycle_w < 1.0:
            if g_t is not None:
                if theta_0 is None:
                    raise MissingRequiredInput(
                        "duty_cycle.theta_0",
                        "intermittent operation (SN 29500-4 eq. 4.6) needs the "
                        "wait-state component temperature theta_0.",
                    )
                used0, t0_flags = _theta_policy(theta_0, g_t, None, "theta_0")
                flags.extend(t0_flags)
                pi_t_0 = self._pi_t(g_t, used0, row.theta_1)["pi_T"]
            else:
                pi_t_0 = 1.0
            # lambda_0 / lambda == pi_T(theta_0) / prod(factors): lambda_ref cancels,
            # so a zero lambda_ref cannot divide by zero.
            ratio_0 = pi_t_0 / math.prod(factors.values())
            pi_w = duty_cycle_w + model.r * ratio_0 * (1.0 - duty_cycle_w)
            factors["pi_W"] = pi_w
            detail["duty_cycle"] = {
                "W": duty_cycle_w, "theta_0": theta_0, "R": model.r,
                "lambda_0_over_lambda": ratio_0, "pi_W": pi_w,
            }
            flags.append(
                f"Intermittent operation (SN 29500-4 eq. 4.6): pi_W = {duty_cycle_w} + "
                f"{model.r} * {ratio_0:.6g} * (1 - {duty_cycle_w}) = {pi_w:.6g}."
            )

        return assemble(
            lambda_ref=lam_ref,
            family_result=FamilyResult(factors=factors, detail=detail, flags=flags),
            theta_op=theta_op if theta_op is not None else 0.0,
            theta_op_method=theta_op_method,
            theta_ref=row.theta_1 if row.theta_1 is not None else 0.0,
            theta_ref_method="table",
            base_norm=base_norm,
            operating_norm=operating_norm,
            modes_norm=modes_norm,
        )
```

- [ ] **Step 4: Run the test to verify it passes**

Run: `python -m pytest tests/test_sn29500_operating.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```powershell
git add app/engine/stages/operating/sn29500.py tests/test_sn29500_operating.py
git commit -m "Compute SN 29500 operating failure rates from the type's factor specs" -m "Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>"
```

---

### Task 8: Request and document models driven by the catalogue

**Files:**
- Modify: `app/models/failure_rate.py`
- Modify: `app/models/reliability_document.py:127-142` (`_require_environment_for_modes`)
- Test: `tests/test_models_standards.py`

**Interfaces:**
- Consumes: `app.standards.catalogue` (Task 1)
- Produces: new `FailureRateRequest` fields:
  - `operating_component: Optional[ComponentType]`
  - `element_count: Optional[int]` (≥ 1)
  - `quality_grade: Optional[Literal["LL","GP"]]`
  - `duty_cycle: Optional[DutyCycleInput]`, where `DutyCycleInput(w: float in [0,1], theta_0: Optional[float])`
- Under SN base + SN operating, `operating_component` is **auto-filled** from `base_component` when omitted (Review Focus #2).

- [ ] **Step 1: Write the failing test**

```python
# tests/test_models_standards.py
import pytest
from pydantic import ValidationError

from app.models.failure_rate import FailureRateRequest
from app.models.reliability_document import DocumentCreate

MKT = {"component_class": "capacitor", "technology": "metallized_film", "subtype": "pet"}
PIVOT_MKT = {"component_class": "capacitor", "technology": "film", "subtype": "paper_metallized"}


def _req(**kw):
    body = {"base_norm": "SN29500", "operating_norm": "SN29500", "modes_norm": "Custom",
            "base_component": MKT}
    body.update(kw)
    return FailureRateRequest.model_validate(body)


def test_operating_component_autofilled_from_same_vocabulary_base():
    r = _req()
    assert r.operating_component is not None
    assert r.operating_component.model_dump() == MKT


def test_sn_operating_under_other_base_requires_operating_component():
    with pytest.raises(ValidationError, match="operating_component"):
        FailureRateRequest.model_validate({
            "base_norm": "Custom", "operating_norm": "SN29500", "lambda_ref": 1,
        })


def test_sn_operating_does_not_require_theta_op_at_validation():
    # a Table 4 part needs no temperature; the engine enforces need per type
    assert _req().theta_op is None


def test_sn_base_requires_base_component():
    with pytest.raises(ValidationError, match="base_component"):
        FailureRateRequest.model_validate({"base_norm": "SN29500", "operating_norm": "SN29500"})


def test_iec61709_operating_messages_unchanged():
    with pytest.raises(ValidationError, match="operating_norm 'IEC61709' requires a 'component'"):
        FailureRateRequest.model_validate({"base_norm": "Custom", "operating_norm": "IEC61709"})
    with pytest.raises(ValidationError, match="operating_norm 'IEC61709' requires 'theta_op'"):
        FailureRateRequest.model_validate({
            "base_norm": "Custom", "operating_norm": "IEC61709", "component": PIVOT_MKT})


def test_new_fields_validate():
    r = _req(element_count=8, quality_grade="GP", duty_cycle={"w": 0.25, "theta_0": 30})
    assert (r.element_count, r.quality_grade, r.duty_cycle.w, r.duty_cycle.theta_0) == (8, "GP", 0.25, 30)
    for bad in ({"element_count": 0}, {"quality_grade": "XX"}, {"duty_cycle": {"w": 1.5}},
                {"duty_cycle": {"w": -0.1}}):
        with pytest.raises(ValidationError):
            _req(**bad)


def test_unwired_operating_norm_still_validates_for_501():
    FailureRateRequest.model_validate({"base_norm": "Custom", "operating_norm": "MILHDBK"})


def _doc(**kw):
    body = {"name": "d", "baseNorm": "SN29500", "operatingNorm": "SN29500", "modesNorm": "Custom"}
    body.update(kw)
    return DocumentCreate.model_validate(body)


def test_document_sn_combinations():
    _doc()
    _doc(modesNorm="IEC61709", environment="E2")
    with pytest.raises(ValidationError, match="environment"):
        _doc(modesNorm="IEC61709")
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `python -m pytest tests/test_models_standards.py -q`
Expected: FAIL (e.g. `test_operating_component_autofilled_from_same_vocabulary_base`: `AttributeError` or a missing field)

- [ ] **Step 3: Edit `app/models/failure_rate.py`**

3a. Add these imports below the existing imports:

```python
from app.standards import catalogue
```

3b. Add this helper directly above `class BaseNorm(str, Enum):`:

```python
def _norm_value(norm) -> str:
    """Norm selectors arrive as str-Enums; accept plain strings too."""
    return norm.value if isinstance(norm, Enum) else str(norm)
```

3c. Add this model directly above `# --- Request ---`:

```python
class DutyCycleInput(BaseModel):
    """Intermittent operation (SN 29500-4 eq. 4.6). W = duration of component
    stress / operating time of the equipment. W = 1 (continuous) is a no-op, so
    omitting this block changes nothing (spec D17)."""
    w: float = Field(..., ge=0.0, le=1.0, description="stress duration / equipment operating time")
    theta_0: Optional[float] = Field(
        None,
        description="wait-state component temperature (deg C); required when the "
                    "component's model has pi_T and W < 1",
    )
```

3d. In `FailureRateRequest`, add these fields directly after `base_component: Optional[BaseComponentType] = None`:

```python
    # The OPERATING norm's own triple, when that norm has its own vocabulary that
    # is not the pivot (IEC 61709). SN 29500 operating reads its stress model from
    # it. Auto-filled from base_component when base and operating share a
    # vocabulary (SN base + SN operating), so older clients need not send it.
    # `component` stays the pivot (IEC 61709) triple for 61709 operating and for
    # the Annex A modes axis (spec D22).
    operating_component: Optional[ComponentType] = None

    # SN 29500-4 inputs (spec 5B-5D). Optional here; the standard's norm raises
    # MissingRequiredInput where the resolved type needs one.
    element_count: Optional[int] = Field(
        None, ge=1, description="resistor networks: number of resistor elements (SN 29500-4 Table 2)")
    quality_grade: Optional[Literal["LL", "GP"]] = Field(
        None, description="capacitor quality grade (SN 29500-4 Table 9): LL = long life / "
                          "encapsulated, GP = general purpose / non-encapsulated. Never defaulted.")
    duty_cycle: Optional[DutyCycleInput] = None
```

3e. Replace the body of `_check_base_shape` (from `base = ...` to `return self`) with:

```python
        base = _norm_value(self.base_norm)

        if self.manual_source is not None:
            return self

        info = catalogue.get(base)
        if (
            info is not None
            and "base" in info.axes
            and info.vocabulary is not None
            and self.base_component is None
        ):
            raise ValueError(
                f"base_norm {base!r} requires a 'base_component' (the {info.label} "
                f"triple that selects the tabulated base failure rate). Base rates "
                f"are never inferred."
            )
        return self
```

3f. Replace the body of `_check_operating_shape` (from `op = ...` to `return self`) with:

```python
        op = _norm_value(self.operating_norm)
        base = _norm_value(self.base_norm)

        # Per-component manual source path takes precedence over the norm-based
        # shape: lambda_op = lambda_ref * k, no taxonomy/engine, any norm.
        if self.manual_source is not None:
            if self.custom_operating is not None:
                raise ValueError(
                    "'manual_source' and 'custom_operating' are mutually exclusive"
                )
            return self

        if op == "Custom":
            if self.custom_operating is None:
                raise ValueError("operating_norm 'Custom' requires 'custom_operating' (a direct lambda_op)")
            return self

        info = catalogue.get(op)
        if info is None or "operating" not in info.axes:
            return self  # a valid enum value this build does not wire: 501 in the service

        if info.vocabulary == catalogue.PIVOT_VOCABULARY:
            if self.component is None:
                raise ValueError(f"operating_norm {op!r} requires a 'component'")
        elif self.operating_component is None:
            base_info = catalogue.get(base)
            if (
                base_info is not None
                and base_info.vocabulary == info.vocabulary
                and self.base_component is not None
            ):
                self.operating_component = ComponentType(**self.base_component.model_dump())
            else:
                raise ValueError(
                    f"operating_norm {op!r} requires an 'operating_component' (the "
                    f"{info.label} triple that selects its stress model)."
                )
        if info.theta_op_always_required and self.theta_op is None:
            raise ValueError(f"operating_norm {op!r} requires 'theta_op'")
        if self.custom_operating is not None:
            raise ValueError(f"operating_norm {op!r} must not include 'custom_operating'")
        return self

    @model_validator(mode="after")
    def _check_combination(self) -> "FailureRateRequest":
        """Fused standards must fill all their fused axes (spec D23)."""
        catalogue.validate_combination(
            _norm_value(self.base_norm), _norm_value(self.operating_norm),
            _norm_value(self.modes_norm),
        )
        return self
```

Also update the two docstrings of these validators. Replace the lines naming only IEC62380 / IEC61709 with this sentence: "Which norms need which inputs is read from app.standards.catalogue, never from norm names."

3g. In `VoltageInput.u_op_over_u_rat`, append to the description: `" Under SN 29500 this is U/U_max (operating over maximum permissible voltage)."` In `FailureRateRequest.rated_junction_temp`, change the description to: `"rated junction / component temperature (deg C); enables the pi_T validity flag"`.

- [ ] **Step 4: Edit `app/models/reliability_document.py`**

Add `from app.standards import catalogue` to the imports. Replace the `if _modes_value(...) == "IEC61709" and self.environment is None:` block inside `_require_environment_for_modes` with:

```python
        modes = _modes_value(self.modes_norm)
        if catalogue.modes_requires_environment(modes) and self.environment is None:
            raise ValueError(
                f"modes_norm {modes!r} requires an 'environment' (IEC 61709 "
                "Table 1: E1, E2 or E3). It selects the Annex A failure-mode "
                "column -- Table A.1 gives 50/50 stuck-at in E1 but 5/5/90 in "
                "E2/E3 -- so it is not defaulted."
            )
        return self

    @model_validator(mode="after")
    def _check_combination(self) -> "DocumentCreate":
        """Fused standards must fill all their fused axes (spec D23)."""
        catalogue.validate_combination(
            _modes_value(self.base_norm), _modes_value(self.operating_norm),
            _modes_value(self.modes_norm),
        )
        return self
```

(`_modes_value` just unwraps a str-Enum, so it works for every axis.)

- [ ] **Step 5: Run the new test and the model regressions**

Run: `python -m pytest tests/test_models_standards.py tests/test_models_validation.py tests/test_reliability_documents.py -q`
Expected: PASS (the documents test may skip if it needs Docker; that is fine)

- [ ] **Step 6: Commit**

```powershell
git add app/models tests/test_models_standards.py
git commit -m "Validate norm inputs from the catalogue instead of norm names" -m "Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>"
```

---

### Task 9: Providers and the service refactor

**Files:**
- Create: `app/standards/inputs.py`, `app/standards/providers.py`
- Modify: `app/services/failure_rate_service.py` (replace it with the full file below)
- Modify: `app/engine/exceptions.py:57-72` (`UnsupportedNorm`)
- Test: `tests/test_legacy_paths_unchanged.py`, `tests/fixtures/legacy_breakdowns.json` (generated), `tests/test_standards_providers.py`

**Interfaces:**
- Consumes: Tasks 1, 6, 7, 8; `IEC61709OperatingNorm`, `IEC62380BaseNorm`, `iec62380.lookup`, `CustomBaseNorm`
- Produces:
  - `inputs.collapse_theta_op(req) -> tuple[float|None, ThetaOpMethod]`
  - `inputs.resolve_voltage(req) -> tuple[float|None, float|None]`
  - `providers.base_providers() -> dict[str, BaseProvider]`
  - `providers.operating_providers(taxonomy) -> dict[str, OperatingProvider]`
  - `BaseProvider.resolve(req) -> BaseRate`
  - `OperatingProvider.compute(req, *, lambda_ref, base_reference, base_norm, operating_norm, modes_norm) -> Breakdown`
  - `UnsupportedNorm(axis, norm, supported=None)`

- [ ] **Step 1: Write the legacy snapshot test FIRST, then generate the snapshot on the UNCHANGED code**

```python
# tests/test_legacy_paths_unchanged.py
"""Review Focus #1: every pre-existing path (Custom / IEC62380 base, IEC61709 /
Custom operating, IEC61709 modes, manual source) must produce a byte-identical
breakdown after the providers refactor. The snapshot was generated on the
pre-refactor code with:  $env:SNAPSHOT_WRITE="1"; python -m pytest tests/test_legacy_paths_unchanged.py
"""

import json
import os
from pathlib import Path

from fastapi.testclient import TestClient

from app.engine.stages.base import iec62380
from app.engine.taxonomy import _TAXONOMY
from app.main import app

client = TestClient(app)
SNAPSHOT = Path(__file__).parent / "fixtures" / "legacy_breakdowns.json"


def _first_62380_capacitor():
    for key in iec62380.all_keys():
        row = iec62380.lookup(*key)
        if "lambda_base" in row and _TAXONOMY[row["maps_to"]]["family"] == "capacitor":
            return key, row["maps_to"]
    raise AssertionError("no tabulated 62380 capacitor")


def _cases():
    base62380, mapped = _first_62380_capacitor()
    triple = lambda t: dict(zip(("component_class", "technology", "subtype"), t))  # noqa: E731
    return {
        "custom_61709_resistor": {
            "base_norm": "Custom", "operating_norm": "IEC61709", "modes_norm": "Custom",
            "lambda_ref": 1.0, "component": triple(("resistor", "metal_film", "standard")),
            "theta_op": {"method": "direct", "theta_op": 80}},
        "custom_61709_ceramic_modes": {
            "base_norm": "Custom", "operating_norm": "IEC61709", "modes_norm": "IEC61709",
            "environment": "E2", "lambda_ref": 2.0,
            "component": triple(("capacitor", "ceramic", "standard")),
            "theta_op": {"method": "direct", "theta_op": 60},
            "voltage": {"u_op_over_u_rat": 0.5}, "failure_mode": {"ceramic_class": "class1"}},
        "iec62380_61709": {
            "base_norm": "IEC62380", "operating_norm": "IEC61709", "modes_norm": "Custom",
            "base_component": triple(base62380), "component": triple(mapped),
            "theta_op": {"method": "direct", "theta_op": 60}, "voltage": {"u_op_over_u_rat": 0.5}},
        "custom_operating": {
            "base_norm": "Custom", "operating_norm": "Custom", "modes_norm": "Custom",
            "lambda_ref": 1.0, "custom_operating": {"lambda_op": 3.0}},
        "manual_source": {
            "base_norm": "Custom", "operating_norm": "IEC61709", "modes_norm": "Custom",
            "lambda_ref": 1.5, "manual_source": {"k": 2.0}, "source_kind": "voltage"},
    }


def _compute_all():
    out = {}
    for name, body in _cases().items():
        r = client.post("/api/v1/failure-rate", json=body)
        assert r.status_code == 200, (name, r.text)
        out[name] = r.json()["breakdown"]
    return out


def test_legacy_paths_unchanged():
    got = _compute_all()
    if os.environ.get("SNAPSHOT_WRITE") == "1":
        SNAPSHOT.parent.mkdir(exist_ok=True)
        SNAPSHOT.write_text(json.dumps(got, indent=2, sort_keys=True), encoding="utf-8")
    expected = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    assert got == expected
```

Run, on the unchanged service:
```powershell
$env:SNAPSHOT_WRITE="1"; python -m pytest tests/test_legacy_paths_unchanged.py -q; Remove-Item Env:SNAPSHOT_WRITE
python -m pytest tests/test_legacy_paths_unchanged.py -q
```
Expected: PASS both times. `tests/fixtures/legacy_breakdowns.json` now exists. Commit it on its own:

```powershell
git add tests/test_legacy_paths_unchanged.py tests/fixtures/legacy_breakdowns.json
git commit -m "Snapshot every legacy failure-rate path before the refactor" -m "Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>"
```

- [ ] **Step 2: Write the failing provider tests**

```python
# tests/test_standards_providers.py
import pytest
from fastapi.testclient import TestClient

from app.engine.ports import ModuleTaxonomyAdapter
from app.engine.stress_factors import pi_t
from app.engine.types import ReferenceConditions
from app.main import app
from app.models.failure_rate import FailureRateRequest
from app.services.failure_modes_service import FailureModesService
from app.standards import catalogue
from app.standards.providers import IEC61709Operating, base_providers, operating_providers

client = TestClient(app)


def _ids(axis):
    return {s.id for s in catalogue.providers_for(axis)}


def test_providers_match_the_catalogue():
    assert set(base_providers()) == _ids("base")
    # operating "Custom" is a service bypass (a direct lambda_op), not a provider
    assert set(operating_providers(ModuleTaxonomyAdapter())) | {"Custom"} == _ids("operating")
    modes = FailureModesService()
    assert {m for m in modes.known_norms()} == _ids("modes")


def test_iec61709_reconciles_a_base_rate_defined_elsewhere():
    req = FailureRateRequest.model_validate({
        "base_norm": "SN29500", "operating_norm": "IEC61709", "modes_norm": "Custom",
        "base_component": {"component_class": "resistor", "technology": "metal_film", "subtype": "standard"},
        "component": {"component_class": "resistor", "technology": "metal_film", "subtype": "standard"},
        "theta_op": {"method": "direct", "theta_op": 55},
    })
    b = IEC61709Operating(ModuleTaxonomyAdapter()).compute(
        req, lambda_ref=5.0, base_reference=ReferenceConditions(theta_ref=85),
        base_norm="SN29500", operating_norm="IEC61709", modes_norm="Custom")
    expected = 5.0 / pi_t(85, 55, 0.873, 0.16, 0.44)
    assert b.lambda_ref == pytest.approx(expected, rel=1e-12)
    assert b.detail["reference_conversion"]["from_theta_ref"] == 85


def test_iec61709_agreeing_reference_is_noted():
    body = {
        "base_norm": "SN29500", "operating_norm": "IEC61709", "modes_norm": "Custom",
        "base_component": {"component_class": "resistor", "technology": "metal_film", "subtype": "standard"},
        "component": {"component_class": "resistor", "technology": "metal_film", "subtype": "standard"},
        "theta_op": {"method": "direct", "theta_op": 80},
    }
    r = client.post("/api/v1/failure-rate", json=body)
    assert r.status_code == 200, r.text
    b = r.json()["breakdown"]
    assert b["lambda_ref"] == pytest.approx(0.2)
    assert b["lambda_op"] == pytest.approx(0.2 * pi_t(80, 55, 0.873, 0.16, 0.44), rel=1e-12)
    assert any("agree" in f for f in b["flags"])
    assert b["detail"]["base"]["edition"] == "SN 29500-4:2004-03"


def test_custom_theta_ref_under_sn_operating_is_422():
    body = {
        "base_norm": "SN29500", "operating_norm": "SN29500", "modes_norm": "Custom",
        "base_component": {"component_class": "resistor", "technology": "metal_film", "subtype": "standard"},
        "theta_op": {"method": "direct", "theta_op": 80},
        "theta_ref": {"method": "custom", "ref_ambient": 40, "p_ref": 0.1, "r_th_amb": 100},
    }
    r = client.post("/api/v1/failure-rate", json=body)
    assert r.status_code == 422 and "theta_ref" in r.text


@pytest.mark.parametrize("extra, needle", [
    ({"duty_cycle": {"w": 0.5, "theta_0": 30}}, "duty_cycle ignored"),
    ({"quality_grade": "GP"}, "quality_grade ignored"),
    ({"element_count": 3}, "element_count ignored"),
])
def test_unused_inputs_under_iec61709_are_flagged(extra, needle):
    body = {
        "base_norm": "Custom", "operating_norm": "IEC61709", "modes_norm": "Custom",
        "lambda_ref": 1.0,
        "component": {"component_class": "resistor", "technology": "metal_film", "subtype": "standard"},
        "theta_op": {"method": "direct", "theta_op": 80}, **extra,
    }
    r = client.post("/api/v1/failure-rate", json=body)
    assert r.status_code == 200, r.text
    assert any(needle in f for f in r.json()["breakdown"]["flags"])


def test_unwired_norm_names_supported_ones():
    r = client.post("/api/v1/failure-rate", json={
        "base_norm": "Custom", "operating_norm": "MILHDBK", "lambda_ref": 1})
    assert r.status_code == 501
    assert "IEC61709" in r.json()["detail"] and "SN29500" in r.json()["detail"]
```

Run: `python -m pytest tests/test_standards_providers.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'app.standards.providers'`

- [ ] **Step 3: Fix `UnsupportedNorm` in `app/engine/exceptions.py`**

Replace its `__init__` with the following, and add `from typing import Optional` to the file's imports if it is not already there:

```python
    def __init__(self, axis: str, norm: str, supported: Optional[list[str]] = None):
        self.axis = axis
        self.norm = norm
        tail = f" Supported on this axis: {', '.join(supported)}." if supported else ""
        super().__init__(
            f"Norm {norm!r} on the {axis!r} axis is not supported in this build.{tail}"
        )
```

Then run `Select-String -Path tests\*.py -Pattern "Supported now"`. If any test asserts the old wording, update that assertion to `"is not supported in this build"`.

- [ ] **Step 4: Create `app/standards/inputs.py`**

```python
# app/standards/inputs.py
"""Request -> primitive helpers shared by operating adapters. Moved verbatim
from FailureRateService so every operating standard collapses inputs the same
way (the only arithmetic here is Eq 11 / Eq 24 / Eq 27, family-agnostic)."""

from __future__ import annotations

from typing import Optional

from app.engine.stress_factors import theta_op_from
from app.engine.types import ThetaOpMethod


def collapse_theta_op(req) -> tuple[Optional[float], ThetaOpMethod]:
    top = req.theta_op
    if top is None:
        return None, "direct"
    if top.method == "direct":
        return top.theta_op, "direct"
    if top.method == "computed":
        return theta_op_from(top.theta_amb, top.p_op, top.r_th_amb), "computed"
    if top.method == "delta_t":   # theta_op = theta_amb + delta_T (Eq 24, capacitors)
        return top.theta_amb + top.delta_t, "delta_t"
    # "resistor_computed" -- Eq 27: delta_T = (theta_max - 40)*(P_op/P_rat)
    delta_t = (top.theta_max - 40.0) * (top.p_op / top.p_rat)
    return top.theta_amb + delta_t, "resistor_computed"


def resolve_voltage(req) -> tuple[Optional[float], Optional[float]]:
    """(u_op, U_op/U_rat). The ratio is derived from u_op / u_rat when only the
    two voltages are given (lamps) -- family-blind, unchanged from before."""
    voltage = req.voltage
    u_op = getattr(voltage, "u_op", None) if voltage else None
    ratio = getattr(voltage, "u_op_over_u_rat", None) if voltage else None
    u_rat = getattr(voltage, "u_rat", None) if voltage else None
    if ratio is None and u_op is not None and u_rat is not None and u_rat > 0:
        ratio = u_op / u_rat
    return u_op, ratio
```

- [ ] **Step 5: Create `app/standards/providers.py`**

```python
# app/standards/providers.py
"""
Axis providers: one adapter per (standard, axis) this build implements, keyed
by the catalogue ids (spec D20). Adapters translate the Pydantic request into
the engine call each standard needs. The IEC 62380 and IEC 61709 engine code is
WRAPPED, not rewritten -- tests/test_legacy_paths_unchanged.py pins that.

RECONCILIATION (spec D19)
    When the base rate comes from a DIFFERENT standard that states its reference
    temperature, the operating provider re-expresses lambda_ref at its own
    theta_ref using its own pi_T: lambda_ref' = lambda_ref / pi_T(theta_base).
"""

from __future__ import annotations

from typing import Optional, Protocol

from app.engine.exceptions import MissingRequiredInput
from app.engine.ports import TaxonomyPort
from app.engine.stages.base.custom import CustomBaseNorm
from app.engine.stages.base.iec62380 import IEC62380BaseNorm
from app.engine.stages.base.iec62380 import lookup as iec62380_lookup
from app.engine.stages.base.sn29500 import SN29500BaseNorm
from app.engine.stages.operating.iec61709 import IEC61709OperatingNorm
from app.engine.stages.operating.sn29500 import SN29500OperatingNorm
from app.engine.types import BaseRate, Breakdown, ReferenceConditions
from app.standards.inputs import collapse_theta_op, resolve_voltage

# Advisory notes attached to every IEC 62380 base rate (moved verbatim from
# FailureRateService). They record what the hybrid (62380 base + 61709
# acceleration) does NOT carry, so the omissions live in the audit trail.
_IEC62380_OMISSIONS = (
    "IEC 62380's thermal-cycling term (and, for non-solid aluminium capacitors, "
    "its pi_A self-heating factor) are NOT included: they are separate mechanisms "
    "for which IEC 61709 provides no equivalent stress factor. lambda_ref carries "
    "the base term only."
)
_IEC62380_THETA_REF_ASSUMPTION = (
    "IEC 62380's base rate is TAKEN to be defined at the IEC 61709 reference "
    "temperature for the mapped component type. IEC 62380's own pi_t "
    "normalisation temperature is not encoded in this build, so the two reference "
    "conditions are assumed to coincide rather than verified."
)


class BaseProvider(Protocol):
    def resolve(self, req) -> BaseRate: ...


class OperatingProvider(Protocol):
    def compute(self, req, *, lambda_ref: float, base_reference: ReferenceConditions,
                base_norm: str, operating_norm: str, modes_norm: str) -> Breakdown: ...


# --- base ---------------------------------------------------------------------

class CustomBase:
    def resolve(self, req) -> BaseRate:
        lam, _ = CustomBaseNorm().reference_rate(lambda_ref=req.lambda_ref)
        return BaseRate(lambda_ref=lam)


class IEC62380Base:
    """Moved from FailureRateService._resolve_base; behaviour unchanged."""

    def resolve(self, req) -> BaseRate:
        bc = req.base_component
        if bc is None:
            raise MissingRequiredInput("base_component", "base_norm 'IEC62380' requires a base_component triple.")
        lambda_ref, _ = IEC62380BaseNorm().reference_rate(
            component_class=bc.component_class, technology=bc.technology, subtype=bc.subtype,
            lambda_die=req.lambda_die, lambda_package=req.lambda_package,
        )
        row = iec62380_lookup(bc.component_class, bc.technology, bc.subtype)
        flags: list[str] = []
        if row is not None:
            if row.get("base_rate_source") == "user_die_package":
                flags.append(
                    f"Base failure rate {lambda_ref} FIT for IEC 62380 section "
                    f"{row['section']} ({row['label']}) is USER-SUPPLIED as "
                    f"lambda_die {req.lambda_die} + lambda_package "
                    f"{req.lambda_package} FIT; IEC 62380 does not tabulate a base "
                    f"rate for integrated circuits."
                )
            else:
                flags.append(
                    f"Base failure rate {lambda_ref} FIT from IEC 62380 section "
                    f"{row['section']} ({row['label']})."
                )
            flags.extend(row.get("notes", []))
        flags.append(_IEC62380_OMISSIONS)
        flags.append(_IEC62380_THETA_REF_ASSUMPTION)
        # ReferenceConditions() == not stated: the documented assumption above.
        return BaseRate(lambda_ref=lambda_ref, flags=flags)


class SN29500Base:
    def resolve(self, req) -> BaseRate:
        bc = req.base_component
        if bc is None:
            raise MissingRequiredInput("base_component", "base_norm 'SN29500' requires a base_component triple.")
        return SN29500BaseNorm().reference_rate(
            component_class=bc.component_class, technology=bc.technology,
            subtype=bc.subtype, element_count=req.element_count,
        )


# --- operating ------------------------------------------------------------------

def _iec61709_kwargs(req) -> dict:
    """The input threading FailureRateService used to do inline, unchanged."""
    theta_op, theta_op_method = collapse_theta_op(req)
    tref = req.theta_ref
    ref_ambient = p_ref = r_th_amb_ref = None
    ind_p_rat = ind_r_th = None
    if tref.method == "custom":
        ref_ambient, p_ref, r_th_amb_ref = tref.ref_ambient, tref.p_ref, tref.r_th_amb
    elif tref.method == "inductor_ref":
        ind_p_rat, ind_r_th = tref.p_rat, tref.r_th_amb
    u_op, u_op_over_u_rat = resolve_voltage(req)
    current = req.current
    return dict(
        component_class=req.component.component_class,
        technology=req.component.technology,
        subtype=req.component.subtype,
        theta_op=theta_op,
        theta_op_method=theta_op_method,
        theta_ref_method=tref.method,
        ref_ambient=ref_ambient,
        p_ref=p_ref,
        r_th_amb_ref=r_th_amb_ref,
        ind_p_rat=ind_p_rat,
        ind_r_th=ind_r_th,
        u_op=u_op,
        u_op_over_u_rat=u_op_over_u_rat,
        i_op_over_i_rat=getattr(current, "i_op_over_i_rat", None) if current else None,
        relay=req.relay.model_dump() if req.relay is not None else None,
        switch=req.switch.model_dump() if req.switch is not None else None,
        rated_junction_temp=req.rated_junction_temp,
    )


class IEC61709Operating:
    def __init__(self, taxonomy: TaxonomyPort):
        self._norm = IEC61709OperatingNorm(taxonomy)

    def compute(self, req, *, lambda_ref, base_reference, base_norm, operating_norm, modes_norm) -> Breakdown:
        kwargs = _iec61709_kwargs(req)
        norms = dict(base_norm=base_norm, operating_norm=operating_norm, modes_norm=modes_norm)
        lam, flags, conversion = lambda_ref, [], None
        if base_reference.theta_ref is not None and base_norm != operating_norm:
            lam, flags, conversion = self._reconcile(kwargs, norms, lambda_ref, base_reference.theta_ref)
        breakdown = self._norm.compute(lambda_ref=lam, **norms, **kwargs)
        breakdown.flags.extend(flags)
        if conversion is not None:
            breakdown.detail["reference_conversion"] = conversion
        return breakdown

    def _reconcile(self, kwargs, norms, lambda_ref, theta_base):
        probe = self._norm.compute(
            lambda_ref=1.0, **norms, **{**kwargs, "theta_op": theta_base, "theta_op_method": "direct"},
        )
        pi_t_base = probe.factors.get("pi_T")
        if pi_t_base is None:
            return lambda_ref, [
                "The base standard states a reference temperature, but IEC 61709 gives "
                "this type no temperature dependence; lambda_ref used as given."
            ], None
        if abs(theta_base - probe.theta_ref) < 1e-9:
            return lambda_ref, [
                f"Reference temperatures agree (base theta_ref = IEC 61709 theta_ref = "
                f"{probe.theta_ref} C); lambda_ref used as given."
            ], None
        lam = lambda_ref / pi_t_base
        return lam, [
            f"lambda_ref re-expressed from the base standard's theta_ref {theta_base} C to "
            f"IEC 61709 theta_ref {probe.theta_ref} C: {lambda_ref} / pi_T({theta_base}) = {lam} FIT."
        ], {
            "from_theta_ref": theta_base, "to_theta_ref": probe.theta_ref, "pi_T": pi_t_base,
            "lambda_ref_in": lambda_ref, "lambda_ref_out": lam,
        }


class SN29500Operating:
    def compute(self, req, *, lambda_ref, base_reference, base_norm, operating_norm, modes_norm) -> Breakdown:
        if req.theta_ref.method != "table":
            raise MissingRequiredInput(
                "theta_ref",
                "SN 29500-4 defines the reference temperature theta_1 per type; custom "
                "reference conditions are not supported under this operating norm. "
                "Use theta_ref method 'table'.",
            )
        oc = req.operating_component
        theta_op, method = collapse_theta_op(req)
        _, ratio = resolve_voltage(req)
        dc = req.duty_cycle
        return SN29500OperatingNorm().compute(
            component_class=oc.component_class, technology=oc.technology, subtype=oc.subtype,
            lambda_ref=lambda_ref, theta_op=theta_op, theta_op_method=method,
            u_op_over_u_max=ratio, quality_grade=req.quality_grade,
            duty_cycle_w=dc.w if dc else None, theta_0=dc.theta_0 if dc else None,
            rated_temp=req.rated_junction_temp, base_reference=base_reference,
            base_is_same_standard=(base_norm == operating_norm),
            base_norm=base_norm, operating_norm=operating_norm, modes_norm=modes_norm,
        )


def base_providers() -> dict[str, BaseProvider]:
    return {"Custom": CustomBase(), "IEC62380": IEC62380Base(), "SN29500": SN29500Base()}


def operating_providers(taxonomy: TaxonomyPort) -> dict[str, OperatingProvider]:
    return {"IEC61709": IEC61709Operating(taxonomy), "SN29500": SN29500Operating()}
```

- [ ] **Step 6: Replace `app/services/failure_rate_service.py` with**

```python
# app/services/failure_rate_service.py
"""
Failure-rate service -- the ONE boundary where the Pydantic API contract
(models.py) and the pure engine domain (engine/*) meet.

RESPONSIBILITIES
    1. Norm dispatch across the three axes, through the providers registered in
       app/standards/providers.py and described by app/standards/catalogue.py.
       A valid-but-unwired norm -> UnsupportedNorm naming the supported ones.
    2. Decide WHEN each axis runs: base first (lambda_ref + its reference
       conditions), then operating (lambda_op), then modes (apportions lambda_op).
    3. Map the domain Breakdown onto the Pydantic response (field-for-field).

WHAT IT DOES NOT DO
    No taxonomy access, no physics, no per-standard branching: every standard's
    input threading lives in its adapter (app/standards/providers.py).

MANUAL SOURCES BYPASS THE BASE AXIS: an independent V/I source has no row in any
data book, so it keeps its hand-entered lambda_ref x k under every norm.
CUSTOM OPERATING is a bypass too: the user supplies lambda_op directly.
"""

from __future__ import annotations

from enum import Enum

from app.engine.exceptions import UnsupportedNorm
from app.engine.ports import TaxonomyPort
from app.engine.types import BaseRate, Breakdown
from app.models.failure_rate import (
    FailureModeOut,
    FailureRateBreakdown,
    FailureRateRequest,
    FailureRateResponse,
)
from app.services.failure_modes_service import FailureModesService
from app.standards import catalogue
from app.standards.providers import base_providers, operating_providers


def _val(norm) -> str:
    """Norm selectors arrive as str-Enums; accept plain strings too."""
    return norm.value if isinstance(norm, Enum) else str(norm)


def _supported(axis: str) -> list[str]:
    return [s.id for s in catalogue.providers_for(axis)]


def _unused_input_flags(req: FailureRateRequest, base: str, operating: str) -> list[str]:
    """Review Focus #4: an input the chosen standards do not use is flagged,
    never silently dropped."""
    op_info = catalogue.get(operating)
    base_info = catalogue.get(base)
    op_caps = op_info.capabilities if op_info else frozenset()
    base_caps = base_info.capabilities if base_info else frozenset()
    flags: list[str] = []
    if req.duty_cycle is not None and "duty_cycle" not in op_caps:
        flags.append(f"duty_cycle ignored: operating norm {operating!r} does not model intermittent operation.")
    if req.quality_grade is not None and "quality_grade" not in op_caps:
        flags.append(f"quality_grade ignored: operating norm {operating!r} has no quality factor.")
    if req.element_count is not None and "element_count" not in base_caps:
        flags.append(f"element_count ignored: base norm {base!r} does not rate parts per element.")
    return flags


class FailureRateService:
    def __init__(self, taxonomy: TaxonomyPort):
        self._base = base_providers()
        self._operating = operating_providers(taxonomy)
        self._modes = FailureModesService()

    def _resolve_base(self, req: FailureRateRequest, base: str) -> BaseRate:
        provider = self._base.get(base)
        if provider is None:
            raise UnsupportedNorm("base", base, _supported("base"))
        return provider.resolve(req)

    def calculate(self, req: FailureRateRequest) -> FailureRateResponse:
        base = _val(req.base_norm)
        operating = _val(req.operating_norm)
        modes = _val(req.modes_norm)

        # 0. Manual source: lambda_op = lambda_ref * k, norm-independent.
        if req.manual_source is not None:
            k = req.manual_source.k
            breakdown = Breakdown(
                lambda_op=req.lambda_ref * k,
                lambda_ref=req.lambda_ref,
                factors={"k": k},
                theta_op=0.0,
                theta_op_method="direct",
                theta_ref=0.0,
                theta_ref_method="table",
                base_norm=base,
                operating_norm=operating,
                modes_norm=modes,
                detail={"operating": "manual_source", "source": "lambda_op = lambda_ref * k"},
                flags=["Manual source: lambda_op = lambda_ref x k; no derating applied."],
            )
            self._modes.attach(breakdown, req, modes_norm=modes)
            return FailureRateResponse(breakdown=_to_response(breakdown))

        if not self._modes.supports(modes):
            raise UnsupportedNorm("modes", modes, _supported("modes"))

        # 1. BASE axis, once, shared by every branch below.
        base_rate = self._resolve_base(req, base)

        # 2a. Custom operating: lambda_op supplied directly.
        if operating == "Custom":
            co = req.custom_operating
            breakdown = Breakdown(
                lambda_op=co.lambda_op,
                lambda_ref=base_rate.lambda_ref,
                factors=dict(co.factors),
                theta_op=0.0,
                theta_op_method="direct",
                theta_ref=0.0,
                theta_ref_method="table",
                base_norm=base,
                operating_norm=operating,
                modes_norm=modes,
                detail={
                    "operating": "custom",
                    "source": "user-supplied lambda_op",
                    **({"note": co.note} if co.note else {}),
                },
                flags=[
                    "Operating failure rate supplied directly (custom); no derating applied.",
                    *base_rate.flags,
                    *_unused_input_flags(req, base, operating),
                ],
            )
            if base_rate.detail:
                breakdown.detail["base"] = base_rate.detail
            self._modes.attach(breakdown, req, modes_norm=modes)
            return FailureRateResponse(breakdown=_to_response(breakdown))

        # 2b. A standard's operating provider.
        provider = self._operating.get(operating)
        if provider is None:
            raise UnsupportedNorm("operating", operating, _supported("operating"))
        breakdown = provider.compute(
            req,
            lambda_ref=base_rate.lambda_ref,
            base_reference=base_rate.reference,
            base_norm=base,
            operating_norm=operating,
            modes_norm=modes,
        )
        breakdown.flags.extend(base_rate.flags)
        breakdown.flags.extend(_unused_input_flags(req, base, operating))
        if base_rate.detail:
            breakdown.detail["base"] = base_rate.detail

        # 3. MODES axis last: it apportions the lambda_op just computed.
        self._modes.attach(breakdown, req, modes_norm=modes)
        return FailureRateResponse(breakdown=_to_response(breakdown))


def _to_response(b: Breakdown) -> FailureRateBreakdown:
    """Domain Breakdown -> Pydantic response. Both are family-blind."""
    return FailureRateBreakdown(
        lambda_op=b.lambda_op,
        lambda_ref=b.lambda_ref,
        factors=b.factors,
        theta_op=b.theta_op,
        theta_op_method=b.theta_op_method,
        theta_ref=b.theta_ref,
        theta_ref_method=b.theta_ref_method,
        base_norm=b.base_norm,
        operating_norm=b.operating_norm,
        modes_norm=b.modes_norm,
        detail=b.detail,
        flags=b.flags,
        modes=[
            FailureModeOut(mode=m.mode, label=m.label, percent=m.percent, lambda_mode=m.lambda_mode)
            for m in b.modes
        ],
        modes_detail=dict(b.modes_detail),
    )
```

- [ ] **Step 7: Run the new tests, the snapshot, then the whole suite**

Run: `python -m pytest tests/test_standards_providers.py tests/test_legacy_paths_unchanged.py -q`
Expected: PASS

Run: `python -m pytest -q -p no:cacheprovider`
Expected: exactly the Task 0 baseline failures (14), and every other test passing. If any other test fails, the refactor changed behaviour: fix the adapter, never the test.

- [ ] **Step 8: Commit**

```powershell
git add app/standards app/services/failure_rate_service.py app/engine/exceptions.py tests/test_standards_providers.py
git commit -m "Dispatch every norm through registered providers" -m "Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>"
```

---

### Task 10: API — standards catalogue, SN base taxonomy, operating taxonomy

**Files:**
- Create: `app/models/standards.py`, `app/api/v1/standards.py`, `app/standards/sn29500_taxonomy.py`
- Modify: `app/models/failure_rate.py` (add `BandOut`; extend `BaseTaxonomySubtype`; add the operating-taxonomy models)
- Modify: `app/api/v1/failure_rate.py` (`_BASE_TAXONOMIES`, `_subtype_out`, `"emc"` acronym, new endpoint)
- Modify: `app/main.py` (mount the router)
- Test: `tests/test_standards_endpoints.py`

**Interfaces:**
- Produces:
  - `GET /api/v1/standards` → `{pivot_vocabulary, standards: [StandardOut]}`
  - `GET /api/v1/failure-rate/base-taxonomy/SN29500` → `BaseTaxonomyResponse` (the existing shape plus `per_element, band, codes, theta_ref, theta_basis, u_ref_over_u_max`)
  - `GET /api/v1/failure-rate/operating-taxonomy/{operating_norm}` → `OperatingTaxonomyResponse`. Only standards with `operating_inputs == "spec"` have one; the rest return 404.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_standards_endpoints.py
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def _leaves(body):
    for c in body["classes"]:
        for t in c["technologies"]:
            for s in t["subtypes"]:
                yield (c["component_class"], t["technology"], s["subtype"]), s


def test_standards_catalogue():
    r = client.get("/api/v1/standards")
    assert r.status_code == 200
    body = r.json()
    assert body["pivot_vocabulary"] == "IEC61709"
    by_id = {s["id"]: s for s in body["standards"]}
    assert by_id["SN29500"]["axes"] == ["base", "operating"]
    assert by_id["SN29500"]["operating_inputs"] == "spec"
    assert by_id["SN29500"]["edition"] == "SN 29500-4:2004-03"
    assert by_id["IEC61709"]["modes_requires_environment"] is True
    assert by_id["Custom"]["axes"] == ["base", "operating", "modes"]


def test_sn_base_taxonomy():
    r = client.get("/api/v1/failure-rate/base-taxonomy/SN29500")
    assert r.status_code == 200, r.text
    body = r.json()
    leaves = dict(_leaves(body))
    assert len(leaves) == 51
    mkt = leaves[("capacitor", "metallized_film", "pet")]
    assert mkt["lambda_base"] == 0.7 and mkt["section"] == "SN 29500-4:2004-03"
    assert mkt["default_mapping"]["subtype"] == "paper_metallized"
    assert mkt["theta_ref"] == 40 and mkt["theta_basis"] == "capacitor_temperature"
    assert mkt["codes"] == ["MKT"]
    net = leaves[("resistor", "network", "standard")]
    assert net["per_element"] is True
    band = leaves[("resistor", "carbon_film", "le_100k")]["band"]
    assert band == {"parameter": "resistance", "op": "le", "threshold": 100000.0, "unit": "Ω"}
    assert leaves[("capacitor", "ceramic", "ldc")]["derives"] == {"ceramic_class": "class1"}
    saw = leaves[("other_passive", "saw", "filter")]
    assert saw["ambiguous"] is True and saw["alternatives"][0]["subtype"] == "standard"
    assert "capacitor" in body["override_candidates"]


def test_62380_base_taxonomy_still_served_with_defaults():
    r = client.get("/api/v1/failure-rate/base-taxonomy/IEC62380")
    assert r.status_code == 200
    _, leaf = next(_leaves(r.json()))
    assert leaf["per_element"] is False and leaf["codes"] == [] and leaf["band"] is None


def test_sn_operating_taxonomy_inputs():
    r = client.get("/api/v1/failure-rate/operating-taxonomy/SN29500")
    assert r.status_code == 200, r.text
    leaves = dict(_leaves(r.json()))
    assert len(leaves) == 51
    mkt = leaves[("capacitor", "metallized_film", "pet")]
    assert [i["key"] for i in mkt["inputs"]] == ["theta_op", "u_op_over_u_max", "quality_grade"]
    assert mkt["inputs"][0]["label"] == "Capacitor temperature θ₂ (°C)"
    assert mkt["inputs"][2]["options"] == ["LL", "GP"]
    assert mkt["factors"] == ["pi_T", "pi_U", "pi_Q"] and mkt["duty_cycle_r"] == 0.1
    assert mkt["pivot"]["subtype"] == "paper_metallized"
    res = leaves[("resistor", "metal_film", "standard")]
    assert [i["key"] for i in res["inputs"]] == ["theta_op"]
    assert res["inputs"][0]["label"] == "Resistor element temperature θ₂ (°C)"
    fuse = leaves[("other_passive", "fuse", "standard")]
    assert fuse["inputs"] == [] and fuse["factors"] == []


def test_operating_taxonomy_404_for_non_spec_norms():
    for norm in ("IEC61709", "Custom", "NOPE"):
        assert client.get(f"/api/v1/failure-rate/operating-taxonomy/{norm}").status_code == 404
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `python -m pytest tests/test_standards_endpoints.py -q`
Expected: FAIL (404 on `/api/v1/standards`)

- [ ] **Step 3: Add the models to `app/models/failure_rate.py`**

Add `BandOut` directly above `class BaseTaxonomySubtype`:

```python
class BandOut(BaseModel):
    """A value band a subtype covers (e.g. carbon film <= 100 kOhm). A value
    exactly on the threshold belongs to the 'le' band."""
    parameter: Literal["resistance", "current", "frequency"]
    op: Literal["le", "gt"]
    threshold: float
    unit: str
```

Add these fields to the end of `BaseTaxonomySubtype` (after `notes`):

```python
    per_element: bool = Field(False, description="rate is per element; the user supplies element_count")
    band: Optional[BandOut] = Field(None, description="value band this subtype covers, if any")
    codes: list[str] = Field(default_factory=list, description="standard codes (MKT, X7R, ...) for BOM matching")
    theta_ref: Optional[float] = Field(None, description="reference temperature the rate is defined at, if stated")
    theta_basis: Optional[str] = Field(None, description="which temperature theta_ref is")
    u_ref_over_u_max: Optional[float] = Field(None, description="reference voltage-stress ratio, if stated")
```

Append the operating-taxonomy models at the end of the file:

```python
# --- Operating taxonomy (spec-driven operating norms, e.g. SN 29500) ---------

class OperatingInputSpec(BaseModel):
    key: Literal["theta_op", "u_op_over_u_max", "quality_grade"]
    label: str
    required: bool = True
    options: list[str] = Field(default_factory=list)


class OperatingTaxonomySubtype(BaseModel):
    subtype: str
    label: str
    codes: list[str] = Field(default_factory=list)
    factors: list[str] = Field(..., description="factors this type's model applies, in eq. order")
    theta_ref: Optional[float] = None
    theta_basis: Optional[str] = None
    u_ref_over_u_max: Optional[float] = None
    inputs: list[OperatingInputSpec] = Field(default_factory=list)
    duty_cycle_r: float = Field(..., description="intermittent-operation constant R")
    band: Optional[BandOut] = None
    per_element: bool = False
    pivot: MappedComponentOut


class OperatingTaxonomyTechnology(BaseModel):
    technology: str
    label: str
    subtypes: list[OperatingTaxonomySubtype]


class OperatingTaxonomyClass(BaseModel):
    component_class: str
    label: str
    technologies: list[OperatingTaxonomyTechnology]


class OperatingTaxonomyResponse(BaseModel):
    operating_norm: str
    edition: Optional[str] = None
    classes: list[OperatingTaxonomyClass]
```

- [ ] **Step 4: Create `app/standards/sn29500_taxonomy.py`**

```python
# app/standards/sn29500_taxonomy.py
"""SN 29500 rows shaped for the taxonomy endpoints. Exposes the same
all_keys / lookup / override_candidates trio the base-taxonomy endpoint already
calls on engine/stages/base/iec62380, so the endpoint stays one code path."""

from __future__ import annotations

from typing import Optional

from app.engine.data import sn29500 as sn

_BASIS_LABEL = {
    "capacitor_temperature": "Capacitor temperature",
    "resistor_element_temperature": "Resistor element temperature",
    "winding_temperature": "Average winding temperature",
}


def all_keys() -> list[tuple[str, str, str]]:
    return sn.all_keys()


def _band(row) -> Optional[dict]:
    b = row.band
    return None if b is None else {"parameter": b.parameter, "op": b.op, "threshold": b.threshold, "unit": b.unit}


def lookup(component_class: str, technology: str, subtype: str) -> Optional[dict]:
    key = (component_class, technology, subtype)
    row, m = sn.base_row(key), sn.pivot(key)
    if row is None or m is None:
        return None
    return {
        "section": sn.EDITION,
        "label": row.label,
        "lambda_base": row.lambda_ref,
        "maps_to": m.maps_to,
        "ambiguous": m.ambiguous,
        "alternatives": list(m.alternatives),
        "derives": dict(m.derives),
        "notes": [],
        "per_element": row.per_element,
        "band": _band(row),
        "codes": list(row.codes),
        "theta_ref": row.theta_1,
        "theta_basis": row.theta_basis,
        "u_ref_over_u_max": row.u_ref_over_u_max,
    }


def override_candidates(component_class: str, technology: str, subtype: str) -> list[tuple[str, str, str]]:
    """Same rule as IEC 62380: any non-deprecated 61709 leaf of the default
    mapping's family."""
    from app.engine.taxonomy import _TAXONOMY

    m = sn.pivot((component_class, technology, subtype))
    if m is None:
        return []
    family = _TAXONOMY[m.maps_to]["family"]
    return [k for k, r in _TAXONOMY.items() if r.get("family") == family and not r.get("deprecated")]


def operating_subtype(key: tuple[str, str, str]) -> dict:
    """One leaf of the operating taxonomy: which inputs its model needs."""
    row, model, m = sn.base_row(key), sn.type_model(key), sn.pivot(key)
    factors: list[str] = []
    inputs: list[dict] = []
    if model.pi_T:
        factors.append("pi_T")
        inputs.append({"key": "theta_op",
                       "label": f"{_BASIS_LABEL[row.theta_basis]} θ₂ (°C)", "required": True})
    if model.pi_U:
        factors.append("pi_U")
        inputs.append({"key": "u_op_over_u_max", "label": "U / U_max", "required": True})
    if model.pi_Q:
        factors.append("pi_Q")
        inputs.append({"key": "quality_grade", "label": "Quality grade", "required": True,
                       "options": list(sn.STRESS.pi_Q[model.pi_Q].values)})
    return {
        "subtype": key[2],
        "label": row.label,
        "codes": list(row.codes),
        "factors": factors,
        "theta_ref": row.theta_1,
        "theta_basis": row.theta_basis,
        "u_ref_over_u_max": row.u_ref_over_u_max,
        "inputs": inputs,
        "duty_cycle_r": model.r,
        "band": _band(row),
        "per_element": row.per_element,
        "pivot_triple": m.maps_to,
    }
```

- [ ] **Step 5: Edit `app/api/v1/failure_rate.py`**

5a. Imports: add `from app.standards import catalogue, sn29500_taxonomy`. Add `OperatingInputSpec, OperatingTaxonomyClass, OperatingTaxonomyResponse, OperatingTaxonomySubtype, OperatingTaxonomyTechnology, BandOut` to the `app.models.failure_rate` import list.

5b. In `_label`'s `acronyms` set, add `"emc"` (so the SN and 61709 EMC-inductor technology reads "EMC", not "Emc").

5c. Change the registry to:

```python
_BASE_TAXONOMIES = {
    "IEC62380": iec62380,
    "SN29500": sn29500_taxonomy,
}
```

5d. In `_subtype_out`, add these keyword arguments to the `BaseTaxonomySubtype(...)` call, after `notes=...`:

```python
            per_element=bool(row.get("per_element", False)),
            band=BandOut(**row["band"]) if row.get("band") else None,
            codes=list(row.get("codes", [])),
            theta_ref=row.get("theta_ref"),
            theta_basis=row.get("theta_basis"),
            u_ref_over_u_max=row.get("u_ref_over_u_max"),
```

5e. Append the operating-taxonomy endpoint at the end of the file:

```python
# ============================================================================
# OPERATING TAXONOMY (spec-driven operating norms: which inputs each type needs)
# ============================================================================

_OPERATING_TAXONOMIES = {"SN29500": sn29500_taxonomy}


@router.get("/failure-rate/operating-taxonomy/{operating_norm}",
            response_model=OperatingTaxonomyResponse)
def get_operating_taxonomy(operating_norm: str) -> OperatingTaxonomyResponse:
    """The part cascade for a SPEC-DRIVEN operating norm, with the inputs each
    type's model needs (derived from its factor specs, never hard-coded per
    family). Norms using the legacy IEC 61709 form (or Custom) have none -> 404."""
    info = catalogue.get(operating_norm)
    module = _OPERATING_TAXONOMIES.get(operating_norm)
    if info is None or info.operating_inputs != "spec" or module is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No spec-driven operating taxonomy for {operating_norm!r}.",
        )
    grouped: dict[str, dict[str, list[OperatingTaxonomySubtype]]] = {}
    for key in module.all_keys():
        leaf = module.operating_subtype(key)
        pivot = _mapped_out(leaf.pop("pivot_triple"))
        grouped.setdefault(key[0], {}).setdefault(key[1], []).append(
            OperatingTaxonomySubtype(
                **{**leaf, "band": BandOut(**leaf["band"]) if leaf["band"] else None,
                   "inputs": [OperatingInputSpec(**i) for i in leaf["inputs"]]},
                pivot=pivot,
            )
        )
    return OperatingTaxonomyResponse(
        operating_norm=operating_norm,
        edition=info.edition,
        classes=[
            OperatingTaxonomyClass(
                component_class=cc, label=_label(cc),
                technologies=[
                    OperatingTaxonomyTechnology(technology=t, label=_label(t), subtypes=subs)
                    for t, subs in techs.items()
                ],
            )
            for cc, techs in grouped.items()
        ],
    )
```

- [ ] **Step 6: Create the catalogue endpoint**

```python
# app/models/standards.py
from __future__ import annotations

from typing import Optional

from pydantic import BaseModel


class StandardOut(BaseModel):
    id: str
    label: str
    edition: Optional[str]
    axes: list[str]
    vocabulary: Optional[str]
    fused: list[str]
    modes_requires_environment: bool
    operating_inputs: Optional[str]
    capabilities: list[str]
    axis_summaries: dict[str, str]


class StandardsCatalogueResponse(BaseModel):
    pivot_vocabulary: str
    standards: list[StandardOut]
```

```python
# app/api/v1/standards.py
"""GET /standards -- the catalogue the frontend builds every norm choice from
(spec D21). Static reference data; no auth, like the taxonomy endpoints."""

from __future__ import annotations

from fastapi import APIRouter

from app.models.standards import StandardOut, StandardsCatalogueResponse
from app.standards import catalogue

router = APIRouter(tags=["standards"])


def _ordered(axes) -> list[str]:
    return [a for a in catalogue.AXES if a in axes]


@router.get("/standards", response_model=StandardsCatalogueResponse)
def list_standards() -> StandardsCatalogueResponse:
    return StandardsCatalogueResponse(
        pivot_vocabulary=catalogue.PIVOT_VOCABULARY,
        standards=[
            StandardOut(
                id=s.id, label=s.label, edition=s.edition, axes=_ordered(s.axes),
                vocabulary=s.vocabulary, fused=_ordered(s.fused),
                modes_requires_environment=s.modes_requires_environment,
                operating_inputs=s.operating_inputs,
                capabilities=sorted(s.capabilities), axis_summaries=dict(s.axis_summaries),
            )
            for s in catalogue.all_standards()
        ],
    )
```

In `app/main.py`, add `standards,` to the `from app.api.v1 import (...)` list, and below the failure-rate router line add:

```python
app.include_router(standards.router, prefix="/api/v1", tags=["standards"])
```

- [ ] **Step 7: Run the tests**

Run: `python -m pytest tests/test_standards_endpoints.py tests/test_taxonomy_endpoint.py -q`
Expected: `test_standards_endpoints.py` PASSES. `test_taxonomy_endpoint.py` shows only its baseline failure (`test_taxonomy_covers_every_triple`).

- [ ] **Step 8: Commit**

```powershell
git add app/models app/api/v1 app/standards/sn29500_taxonomy.py app/main.py tests/test_standards_endpoints.py
git commit -m "Serve the standards catalogue and the SN 29500 part cascades" -m "Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>"
```

---

### Task 11: End-to-end combinations through `POST /failure-rate`

**Files:**
- Test: `tests/test_sn29500_e2e.py`

**Interfaces:** Consumes everything above. It produces no new code, only tests. If one fails, fix the owning task's code.

- [ ] **Step 1: Write the test**

```python
# tests/test_sn29500_e2e.py
"""Free mixing (spec D2) end to end: every axis combination SN takes part in."""

import pytest
from fastapi.testclient import TestClient

from app.engine.stages.base import iec62380
from app.engine.taxonomy import _TAXONOMY
from app.main import app

client = TestClient(app)
T = lambda c, t, s: {"component_class": c, "technology": t, "subtype": s}  # noqa: E731
MKT, MKT_PIVOT = T("capacitor", "metallized_film", "pet"), T("capacitor", "film", "paper_metallized")
MKT_PI = 5.22875044515297 * 1.4247388850677398 * 2   # pi_T(70) * pi_U(0.6) * pi_Q(GP)
MKT_OP = {"theta_op": {"method": "direct", "theta_op": 70},
          "voltage": {"u_op_over_u_rat": 0.6}, "quality_grade": "GP"}


def _post(body):
    r = client.post("/api/v1/failure-rate", json=body)
    assert r.status_code == 200, r.text
    return r.json()["breakdown"]


def test_sn_sn_with_iec61709_modes():
    b = _post({"base_norm": "SN29500", "operating_norm": "SN29500", "modes_norm": "IEC61709",
               "environment": "E2", "base_component": MKT, "component": MKT_PIVOT, **MKT_OP})
    assert b["lambda_op"] == pytest.approx(0.7 * MKT_PI, rel=1e-12)
    assert b["modes"] and sum(m["percent"] for m in b["modes"]) == pytest.approx(100)
    assert b["detail"]["base"]["edition"] == "SN 29500-4:2004-03"


def test_sn_sn_custom_modes_network():
    b = _post({"base_norm": "SN29500", "operating_norm": "SN29500", "modes_norm": "Custom",
               "base_component": T("resistor", "network", "standard"), "element_count": 8,
               "theta_op": {"method": "direct", "theta_op": 70}})
    assert b["lambda_op"] == pytest.approx(1.1300405285887536, rel=1e-12)
    assert b["modes"] == []


def test_sn_intermittent_operation():
    b = _post({"base_norm": "SN29500", "operating_norm": "SN29500", "modes_norm": "Custom",
               "base_component": T("capacitor", "aluminium_electrolytic", "non_solid"),
               "theta_op": {"method": "direct", "theta_op": 60}, "voltage": {"u_op_over_u_rat": 0.5},
               "quality_grade": "LL", "duty_cycle": {"w": 0.25, "theta_0": 30}})
    assert b["lambda_op"] == pytest.approx(4.05899204995947, rel=1e-12)


def test_iec62380_base_with_sn_operating():
    key = next(k for k in iec62380.all_keys()
               if "lambda_base" in iec62380.lookup(*k)
               and _TAXONOMY[iec62380.lookup(*k)["maps_to"]]["family"] == "capacitor")
    lam = iec62380.lookup(*key)["lambda_base"]
    b = _post({"base_norm": "IEC62380", "operating_norm": "SN29500", "modes_norm": "Custom",
               "base_component": T(*key), "operating_component": MKT, **MKT_OP})
    assert b["lambda_ref"] == pytest.approx(lam)              # 62380 states no theta_ref
    assert b["lambda_op"] == pytest.approx(lam * MKT_PI, rel=1e-12)
    assert any("IEC 62380" in f for f in b["flags"])


def test_custom_base_with_sn_operating_table4():
    b = _post({"base_norm": "Custom", "operating_norm": "SN29500", "modes_norm": "Custom",
               "lambda_ref": 3, "operating_component": T("other_passive", "fuse", "standard")})
    assert b["lambda_op"] == 3.0 and b["factors"] == {}


def test_sn_base_with_iec61709_operating_and_modes():
    b = _post({"base_norm": "SN29500", "operating_norm": "IEC61709", "modes_norm": "IEC61709",
               "environment": "E2", "base_component": MKT, "component": MKT_PIVOT,
               "theta_op": {"method": "direct", "theta_op": 70}, "voltage": {"u_op_over_u_rat": 0.6}})
    assert b["lambda_ref"] == pytest.approx(0.7)              # 40 C == 40 C: no conversion
    assert any("agree" in f for f in b["flags"]) and b["modes"]


def test_missing_quality_grade_is_422():
    r = client.post("/api/v1/failure-rate", json={
        "base_norm": "SN29500", "operating_norm": "SN29500", "base_component": MKT,
        "theta_op": {"method": "direct", "theta_op": 70}, "voltage": {"u_op_over_u_rat": 0.6}})
    assert r.status_code == 422 and "quality_grade" in r.text


def test_sn_modes_is_501():
    r = client.post("/api/v1/failure-rate", json={
        "base_norm": "SN29500", "operating_norm": "SN29500", "modes_norm": "SN29500",
        "base_component": MKT, **MKT_OP})
    assert r.status_code == 501
```

- [ ] **Step 2: Run the test**

Run: `python -m pytest tests/test_sn29500_e2e.py -q`
Expected: PASS. A failure means a defect in Tasks 6–10: fix it there, and re-run that task's tests.

- [ ] **Step 3: Run the full suite**

Run: `python -m pytest -q -p no:cacheprovider`
Expected: baseline (14) failures only.

- [ ] **Step 4: Commit**

```powershell
git add tests/test_sn29500_e2e.py
git commit -m "Exercise every SN 29500 axis combination end to end" -m "Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>"
```

---

### Task 12: Backend docs

**Files:**
- Modify: `docs/planning/feature-06-sn29500-and-pluggable-standards.md` (Status line)
- Modify: `docs/planning/README.md` (Feature 6 row + an "Implementation notes" bullet)

- [ ] **Step 1: Update the status line**

Set the spec's Status line to: `**Status:** 🟢 Backend implemented (Tasks 1–11 of docs/superpowers/plans/2026-09-22-sn29500-pluggable-standards.md); frontend in progress.` Set the README row status to `🟡 Backend implemented; frontend in progress`.

- [ ] **Step 2: Add the README implementation note**

Add this bullet under "Implementation notes":

```markdown
- **Feature 6 (SN 29500 + pluggable standards, backend):** catalogue `app/standards/catalogue.py` (`GET /standards`); providers `app/standards/providers.py`; SN data `app/engine/data/sn29500/*.yaml` (loader `app/engine/standard_data.py`); forms `app/engine/forms.py`; stages `engine/stages/{base,operating}/sn29500.py`; endpoints `GET /failure-rate/base-taxonomy/SN29500`, `GET /failure-rate/operating-taxonomy/SN29500`. Tests: `tests/test_sn29500_*.py`, `tests/test_standard*.py`, `tests/test_legacy_paths_unchanged.py`.
```

- [ ] **Step 3: Commit**

```powershell
git add docs/planning
git commit -m "Record where the SN 29500 backend landed" -m "Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>"
```

---

## PART B — Frontend (`slikworks-frontend`)

There is no test runner in this repo. The quality gates per task are `npx tsc --noEmit` and `npm run lint`, both of which must stay clean for the files you touched. Task 19 adds a manual end-to-end check. Record the **baseline** first: `npx tsc --noEmit 2>&1 | Measure-Object -Line` and `npm run lint`. Pre-existing errors in untouched files are not yours to fix, but you must not add new ones.

### Task 13: Types and API client

**Files:**
- Modify: `types/reliabilityStandards.ts`, `lib/api/reliabilityStandards.ts`

**Interfaces:**
- Produces (types):
  - `Axis`
  - `StandardInfo`, `StandardsCatalogue`
  - `BandOut`
  - `OperatingInputSpec`, `OperatingTaxonomySubtype`, `OperatingTaxonomyTechnology`, `OperatingTaxonomyClass`, `OperatingTaxonomyResponse`
  - `DutyCycleInput`
  - new optional `FailureRateRequest` fields `operating_component`, `element_count`, `quality_grade`, `duty_cycle`
  - new optional `BaseTaxonomySubtype` fields
- Produces (API): `getStandards(): Promise<StandardsCatalogue>`, `getOperatingTaxonomy(norm): Promise<OperatingTaxonomyResponse>`, both on `reliabilityStandardsApi`.

- [ ] **Step 0: Branch**

```powershell
cd ..\slikworks-frontend
git checkout develop-integrate
git checkout -b feature/sn29500-standards
```

- [ ] **Step 1: Add the types** (append after `TaxonomyResponse` in `types/reliabilityStandards.ts`)

```ts
// ============================================================================
// STANDARDS CATALOGUE (GET /standards) -- the single source of truth for which
// standard provides which axis. Never compare norm names in UI logic; ask the
// helpers in lib/standards/catalogue.ts instead.
// ============================================================================

export type Axis = "base" | "operating" | "modes";

export interface StandardInfo {
    id: string;
    label: string;
    edition: string | null;
    axes: Axis[];
    vocabulary: string | null;
    fused: Axis[];
    modes_requires_environment: boolean;
    operating_inputs: "iec61709" | "spec" | null;
    capabilities: string[];
    axis_summaries: Partial<Record<Axis, string>>;
}

export interface StandardsCatalogue {
    pivot_vocabulary: string;
    standards: StandardInfo[];
}

export interface BandOut {
    parameter: "resistance" | "current" | "frequency";
    op: "le" | "gt";
    threshold: number;
    unit: string;
}

export interface OperatingInputSpec {
    key: "theta_op" | "u_op_over_u_max" | "quality_grade";
    label: string;
    required: boolean;
    options: string[];
}

export interface OperatingTaxonomySubtype {
    subtype: string;
    label: string;
    codes: string[];
    factors: string[];
    theta_ref: number | null;
    theta_basis: string | null;
    u_ref_over_u_max: number | null;
    inputs: OperatingInputSpec[];
    duty_cycle_r: number;
    band: BandOut | null;
    per_element: boolean;
    pivot: MappedComponentOut;
}

export interface OperatingTaxonomyTechnology {
    technology: string;
    label: string;
    subtypes: OperatingTaxonomySubtype[];
}

export interface OperatingTaxonomyClass {
    component_class: string;
    label: string;
    technologies: OperatingTaxonomyTechnology[];
}

export interface OperatingTaxonomyResponse {
    operating_norm: string;
    edition: string | null;
    classes: OperatingTaxonomyClass[];
}

/** Intermittent operation (SN 29500-4 eq. 4.6). W = 1 is continuous (no-op). */
export interface DutyCycleInput {
    w: number;
    theta_0?: number | null;
}
```

Add these optional fields at the end of `BaseTaxonomySubtype`:

```ts
    /** Rate is per element (resistor networks): the user supplies element_count. */
    per_element?: boolean;
    /** Value band this subtype covers, e.g. carbon film ≤ 100 kΩ. */
    band?: BandOut | null;
    /** Standard codes (MKT, X7R …) for BOM matching. */
    codes?: string[];
    theta_ref?: number | null;
    theta_basis?: string | null;
    u_ref_over_u_max?: number | null;
```

Add these optional fields at the end of `FailureRateRequest`:

```ts
    /** The OPERATING norm's own triple when it has a non-pivot vocabulary
     *  (SN 29500). The backend auto-fills it from base_component when base and
     *  operating share a vocabulary. */
    operating_component?: ComponentType | null;
    /** Resistor networks: number of elements (SN 29500-4 Table 2). */
    element_count?: number | null;
    /** Capacitor quality grade (SN 29500-4 Table 9). Never defaulted. */
    quality_grade?: "LL" | "GP" | null;
    duty_cycle?: DutyCycleInput | null;
```

Import `StandardsCatalogue` and `OperatingTaxonomyResponse` in `lib/api/reliabilityStandards.ts`.

- [ ] **Step 2: Add the API calls** (in `lib/api/reliabilityStandards.ts`, after `getTaxonomy`)

```ts
/** The standards catalogue: which standard provides which axis. */
export async function getStandards(): Promise<StandardsCatalogue> {
    const response = await fetch(`${BASE_URL}/standards`, {
        method: "GET",
        headers: await getAuthHeaders(),
    });
    if (!response.ok) await handleApiError(response);
    return await response.json();
}

/** Part cascade + required inputs for a SPEC-driven operating norm (SN 29500).
 *  Norms with the legacy IEC 61709 form have none (404). */
export async function getOperatingTaxonomy(
    operatingNorm: string,
): Promise<OperatingTaxonomyResponse> {
    const response = await fetch(
        `${BASE_URL}/failure-rate/operating-taxonomy/${operatingNorm}`,
        { method: "GET", headers: await getAuthHeaders() },
    );
    if (!response.ok) await handleApiError(response);
    return await response.json();
}
```

Add `getStandards` and `getOperatingTaxonomy` to the `reliabilityStandardsApi` object under "Taxonomy + calculate".

- [ ] **Step 3: Verify**

Run: `npx tsc --noEmit` and `npm run lint`
Expected: no new errors compared with the baseline.

- [ ] **Step 4: Commit**

```powershell
git add types/reliabilityStandards.ts lib/api/reliabilityStandards.ts
git commit -m "Type the standards catalogue and the SN operating taxonomy" -m "Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>"
```

---

### Task 14: Catalogue helpers, and replacing `baseNormHasTaxonomy`

**Files:**
- Create: `lib/standards/catalogue.ts`
- Modify:
  - `types/reliabilityStandards.ts` (remove `baseNormHasTaxonomy`)
  - `components/reliability-standards/Phase1Base.tsx:87,575`
  - `components/reliability-standards/Phase2Operating.tsx:57,224`
  - `app/(main)/projects/[projectId]/reliability-standards/[documentId]/page.tsx:76,205,252-254`

**Interfaces:**
- Produces (from `lib/standards/catalogue.ts`), each taking `cat: StandardsCatalogue` first:
  - `standardOf(cat, id)`
  - `implementsAxis(cat, id, axis)`
  - `optionsForAxis(cat, axis) → {value,label}[]`
  - `vocabularyOf(cat, id)`
  - `hasVocabulary(cat, id)`
  - `isPivot(cat, id)`
  - `modesRequiresEnvironment(cat, id)`
  - `modesSplits(cat, id)`
  - `operatingInputsKind(cat, id)`
  - `hasCapability(cat, id, cap)`
  - `needsPivotMapping(cat, doc)`
  - `needsOperatingComponentPick(cat, doc)`
  - Hook: `useStandardsCatalogue(): { catalogue: StandardsCatalogue | null; error: string | null }`
- `Phase1Base` and `Phase2Operating` gain a required prop `catalogue: StandardsCatalogue`.

- [ ] **Step 1: Create `lib/standards/catalogue.ts`**

```ts
// lib/standards/catalogue.ts
/**
 * Pure questions over the standards catalogue (GET /standards).
 *
 * The UI must never compare norm NAMES to decide behaviour ("IEC62380" means a
 * mapping step, "IEC61709" means a mode split, …). Every such decision is a
 * property the backend catalogue declares, asked through these helpers, so a new
 * standard (FIDES, MIL-HDBK) needs no frontend edits (spec D21).
 */
"use client";

import { useEffect, useState } from "react";
import type {
    Axis,
    ReliabilityDocument,
    StandardInfo,
    StandardsCatalogue,
} from "@/types/reliabilityStandards";
import { reliabilityStandardsApi } from "@/lib/api/reliabilityStandards";

export function standardOf(cat: StandardsCatalogue, id: string): StandardInfo | undefined {
    return cat.standards.find((s) => s.id === id);
}

export function implementsAxis(cat: StandardsCatalogue, id: string, axis: Axis): boolean {
    return standardOf(cat, id)?.axes.includes(axis) ?? false;
}

export function optionsForAxis(
    cat: StandardsCatalogue,
    axis: Axis,
): { value: string; label: string }[] {
    return cat.standards
        .filter((s) => s.axes.includes(axis))
        .map((s) => {
            const summary = s.axis_summaries[axis];
            return { value: s.id, label: summary ? `${s.label} (${summary})` : s.label };
        });
}

export function vocabularyOf(cat: StandardsCatalogue, id: string): string | null {
    return standardOf(cat, id)?.vocabulary ?? null;
}

/** The standard selects parts from its own list (a data book), rather than the
 *  user typing a number. */
export function hasVocabulary(cat: StandardsCatalogue, id: string): boolean {
    return vocabularyOf(cat, id) !== null;
}

export function isPivot(cat: StandardsCatalogue, id: string): boolean {
    return vocabularyOf(cat, id) === cat.pivot_vocabulary;
}

export function modesRequiresEnvironment(cat: StandardsCatalogue, id: string): boolean {
    const s = standardOf(cat, id);
    return !!s && s.axes.includes("modes") && s.modes_requires_environment;
}

/** Whether the modes provider actually splits λ_op (i.e. it has a part list to
 *  select a mode table from). */
export function modesSplits(cat: StandardsCatalogue, id: string): boolean {
    return implementsAxis(cat, id, "modes") && hasVocabulary(cat, id);
}

export function operatingInputsKind(
    cat: StandardsCatalogue,
    id: string,
): "iec61709" | "spec" | null {
    return standardOf(cat, id)?.operating_inputs ?? null;
}

export function hasCapability(cat: StandardsCatalogue, id: string, cap: string): boolean {
    return standardOf(cat, id)?.capabilities.includes(cap) ?? false;
}

type DocNorms = Pick<ReliabilityDocument, "baseNorm" | "operatingNorm" | "modesNorm">;

/** A mapping step is needed when the base part list is not the pivot list
 *  (IEC 61709) and some later axis selects by the pivot list. */
export function needsPivotMapping(cat: StandardsCatalogue, doc: DocNorms): boolean {
    if (!hasVocabulary(cat, doc.baseNorm) || isPivot(cat, doc.baseNorm)) return false;
    const opUsesPivot = isPivot(cat, doc.operatingNorm);
    const modesUsePivot = modesSplits(cat, doc.modesNorm) && isPivot(cat, doc.modesNorm);
    return opUsesPivot || modesUsePivot;
}

/** The operating standard has its own non-pivot part list that differs from the
 *  base standard's, so the user must pick the operating part type too. */
export function needsOperatingComponentPick(cat: StandardsCatalogue, doc: DocNorms): boolean {
    const opVocab = vocabularyOf(cat, doc.operatingNorm);
    return opVocab !== null && !isPivot(cat, doc.operatingNorm)
        && opVocab !== vocabularyOf(cat, doc.baseNorm);
}

// --- hook: fetch once per page load, share across components ----------------

let cached: StandardsCatalogue | null = null;
let inflight: Promise<StandardsCatalogue> | null = null;

export function useStandardsCatalogue(): {
    catalogue: StandardsCatalogue | null;
    error: string | null;
} {
    const [catalogue, setCatalogue] = useState<StandardsCatalogue | null>(cached);
    const [error, setError] = useState<string | null>(null);
    useEffect(() => {
        if (cached) return;
        let cancelled = false;
        inflight ??= reliabilityStandardsApi.getStandards();
        inflight
            .then((c) => {
                cached = c;
                if (!cancelled) setCatalogue(c);
            })
            .catch((e: unknown) => {
                inflight = null;
                if (!cancelled) setError(e instanceof Error ? e.message : String(e));
            });
        return () => {
            cancelled = true;
        };
    }, []);
    return { catalogue, error };
}
```

- [ ] **Step 2: Remove `baseNormHasTaxonomy` and update its callers**

In `types/reliabilityStandards.ts`, delete the `baseNormHasTaxonomy` function (L780–784). In `lib/api/reliabilityStandards.ts:758`, change the comment reference to `hasVocabulary()` from `lib/standards/catalogue.ts`.

In `Phase1Base.tsx` and `Phase2Operating.tsx`:
- Remove `baseNormHasTaxonomy` from the `@/types/reliabilityStandards` import.
- Add `import { hasVocabulary } from "@/lib/standards/catalogue";` and `StandardsCatalogue` to the types import.
- Add `catalogue: StandardsCatalogue;` to `interface Props`, and destructure `catalogue` in the component.
- Replace `baseNormHasTaxonomy(document.baseNorm)` with `hasVocabulary(catalogue, document.baseNorm)`.
- Rename the local `isBase62380` to `isDataBookBase` throughout both files. The behaviour is unchanged; the name no longer lies for SN.

In `[documentId]/page.tsx`:
- Import `useStandardsCatalogue, hasVocabulary, needsPivotMapping` from `@/lib/standards/catalogue`.
- Call `const { catalogue } = useStandardsCatalogue();` next to the other hooks, **above the early returns**, for the reason explained in the existing NOTE ON PLACEMENT comment.
- In the taxonomy-loading effect, replace `baseNormHasTaxonomy(document.baseNorm)` with `catalogue && hasVocabulary(catalogue, document.baseNorm)`. Add `catalogue` to the effect's dependency array, keeping the existing eslint-disable comment.
- Replace the `hasMappingStep` definition with:

```tsx
    const hasMappingStep = document && catalogue
        ? needsPivotMapping(catalogue, document)
        : false;
```

- In the existing `if (isLoading)` early return, also treat `!catalogue` as loading: `if (isLoading || !catalogue) {`.
- Pass `catalogue={catalogue}` to `<Phase1Base …>` and `<Phase2Operating …>`.

- [ ] **Step 3: Verify**

Run: `npx tsc --noEmit` and `npm run lint`
Expected: no new errors. `Select-String -Path components,app,lib,types -Pattern "baseNormHasTaxonomy" -Recurse` finds nothing.

- [ ] **Step 4: Commit**

```powershell
git add lib/standards types components/reliability-standards "app/(main)/projects/[projectId]/reliability-standards/[documentId]/page.tsx" lib/api/reliabilityStandards.ts
git commit -m "Ask the standards catalogue whether a base norm is a data book" -m "Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>"
```

---

### Task 15: Create-document dialog driven by the catalogue

**Files:**
- Modify: `app/(main)/projects/[projectId]/reliability-standards/page.tsx` (imports L79–81; L246; L555–640)
- Modify: `types/reliabilityStandards.ts` (delete the `ACTIVE_*_NORMS` constants, L56–59)

**Interfaces:** Consumes `useStandardsCatalogue`, `optionsForAxis`, `modesRequiresEnvironment` (Task 14).

- [ ] **Step 1: Edit the page**

1. Drop `ACTIVE_BASE_NORMS, ACTIVE_OPERATING_NORMS, ACTIVE_MODES_NORMS` and `BASE_NORM_OPTIONS, OPERATING_NORM_OPTIONS, MODES_NORM_OPTIONS` from the imports. Import `useStandardsCatalogue, optionsForAxis, modesRequiresEnvironment` from `@/lib/standards/catalogue`.
2. Inside the component, add `const { catalogue } = useStandardsCatalogue();`.
3. Replace the `if (modesNorm === "IEC61709" && !environment) {` condition (L246) with `if (catalogue && modesRequiresEnvironment(catalogue, modesNorm) && !environment) {`.
4. Replace the three `data={…_NORM_OPTIONS.map(…)}` props with:

```tsx
                        data={catalogue ? optionsForAxis(catalogue, "base") : []}
```

Use `"operating"` and `"modes"` for the other two Selects. Add `disabled={!catalogue}` to each of the three Selects.

5. In the modes `onChange`, replace `if (v !== "IEC61709") setEnvironment(null);` with:

```tsx
                            if (!catalogue || !modesRequiresEnvironment(catalogue, v)) setEnvironment(null);
```

6. Replace `{modesNorm === "IEC61709" && (` (L630) with `{catalogue && modesRequiresEnvironment(catalogue, modesNorm) && (`.
7. Update the operating-norm help text to: `"How the baseline is adjusted for real operating conditions. A standard (IEC 61709, SN 29500) computes the π stress factors; Custom lets you enter λ_op directly."`

- [ ] **Step 2: Delete the `ACTIVE_*` constants** from `types/reliabilityStandards.ts`. Then check `*_NORM_OPTIONS` usages with `Select-String -Path components,app,lib -Pattern "_NORM_OPTIONS" -Recurse`:
- If other files still use `*_NORM_OPTIONS` (e.g. for label display), keep the constants and change their SN labels to `"SN 29500 (passive components)"`.
- If nothing uses them, delete them too.

- [ ] **Step 3: Verify**

Run: `npx tsc --noEmit` and `npm run lint`
Expected: no new errors. `Select-String … -Pattern 'ACTIVE_(BASE|OPERATING|MODES)_NORMS'` finds nothing.

- [ ] **Step 4: Commit**

```powershell
git add "app/(main)/projects/[projectId]/reliability-standards/page.tsx" types/reliabilityStandards.ts
git commit -m "Offer each axis the standards that provide it" -m "Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>"
```

---

### Task 16: Base step — element count and value-band pre-selection

**Files:**
- Create: `lib/standards/valueBands.ts`
- Modify: `components/reliability-standards/Phase1Base.tsx`:
  - row type ~L149
  - `toRow` ~L840
  - new-row init ~L1016
  - λ cell L498–504
  - `buildRequest` data-book branch ~L1103–1122
  - the base-technology `onChange`

**Interfaces:**
- Produces:
  - `parseResistanceOhms(value: string | null | undefined): number | null`
  - `pickBandSubtype(subtypes: {subtype: string; band?: BandOut | null}[], value: number): string | null`
- Consumes the `BaseTaxonomySubtype.per_element` / `band` fields (Task 13).

- [ ] **Step 1: Create `lib/standards/valueBands.ts`**

```ts
// lib/standards/valueBands.ts
/**
 * Value-band subtypes (SN 29500: carbon film ≤/> 100 kΩ, EMC inductors ≤/> 3 A,
 * LF/HF ≤/> 25 kHz). A value exactly on the threshold belongs to the ≤ band.
 *
 * Only RESISTANCE can be pre-selected, because it is the only band parameter
 * the component already carries (valueModel, e.g. "220K"). A bare "M" is
 * AMBIGUOUS (SPICE milli vs BOM mega), so it yields no suggestion rather than a
 * guess that could flip the band. The user can always change the pick.
 */
import type { BandOut } from "@/types/reliabilityStandards";

const MULTIPLIER: Record<string, number> = { "": 1, R: 1, K: 1e3, MEG: 1e6, G: 1e9 };

export function parseResistanceOhms(value: string | null | undefined): number | null {
    if (!value) return null;
    const s = value.trim().replace(/\s+/g, "").replace(/(ohms?|Ω)$/i, "");
    // 220K · 4K7 · 1MEG · 100 · 0R5 · 1.5k
    const m = s.match(/^(\d+(?:\.\d+)?)(MEG|[RKG])?(\d+)?$/i);
    if (!m) return null;
    const [, whole, suffixRaw = "", frac = ""] = m;
    const suffix = suffixRaw.toUpperCase();
    if (!(suffix in MULTIPLIER)) return null;
    if (frac && (whole.includes(".") || !suffix)) return null; // "1.5K7" / "47" + digits
    const n = Number(frac ? `${whole}.${frac}` : whole);
    return Number.isFinite(n) ? n * MULTIPLIER[suffix] : null;
}

export function bandContains(band: BandOut, value: number): boolean {
    return band.op === "le" ? value <= band.threshold : value > band.threshold;
}

/** The subtype whose band contains `value`, or null if the subtypes are not a
 *  band family or none matches. */
export function pickBandSubtype(
    subtypes: { subtype: string; band?: BandOut | null }[],
    value: number,
): string | null {
    if (subtypes.length === 0 || !subtypes.every((s) => s.band)) return null;
    const hit = subtypes.find((s) => bandContains(s.band as BandOut, value));
    return hit ? hit.subtype : null;
}
```

- [ ] **Step 2: Check the parser**

Run:
```powershell
npx tsx -e "import {parseResistanceOhms as p, pickBandSubtype as b} from './lib/standards/valueBands'; console.log([p('220K'), p('4K7'), p('1MEG'), p('100'), p('0R5'), p('1.5k'), p('1M'), p('abc'), p('100k')]); const s=[{subtype:'le_100k',band:{parameter:'resistance',op:'le',threshold:100000,unit:'Ω'}},{subtype:'gt_100k',band:{parameter:'resistance',op:'gt',threshold:100000,unit:'Ω'}}]; console.log(b(s,100000), b(s,220000))"
```
Expected output: `[ 220000, 4700, 1000000, 100, 0.5, 1500, null, null, 100000 ]` then `le_100k gt_100k`

- [ ] **Step 3: Wire element count into `Phase1Base.tsx`**

1. Row type (next to `lambdaDie: Num;` at ~L149): add `elementCount: Num;`.
2. `toRow` (next to `lambdaDie:` at ~L840): add `elementCount: (c.request?.element_count as number | undefined) ?? "",`.
3. New-row initialiser (next to `lambdaDie: "",` at ~L1016): add `elementCount: "",`.
4. In `buildRequest`, inside `if (leaf !== null) {` in the data-book branch, **after** the `needsUserBaseRate` if/else block, add:

```tsx
                // Per-element types (SN 29500 resistor networks) carry the element
                // count on the request; every other type must not keep a stale one.
                if (leaf.per_element) {
                    const n = numOrNull(r.elementCount);
                    req.element_count = n !== null && n >= 1 ? Math.round(n) : null;
                } else {
                    req.element_count = null;
                }
```

If `Phase1Base.tsx` has no `numOrNull` helper, inline the check as `r.elementCount !== "" && !Number.isNaN(Number(r.elementCount)) ? Number(r.elementCount) : null`.

5. In the λ cell, replace the tabulated-rate `return ( <div> … formatFIT(leaf.lambda_base ?? 0) … </div> );` (L498–504) with:

```tsx
                            if (leaf.per_element) {
                                const n = Number(r.elementCount);
                                const ok = r.elementCount !== "" && Number.isFinite(n) && n >= 1;
                                return (
                                    <Stack gap={2}>
                                        <NumberInput
                                            placeholder="elements"
                                            aria-label="number of resistor elements"
                                            value={r.elementCount}
                                            onChange={(v) => onPatch({ elementCount: v })}
                                            min={1}
                                            step={1}
                                            size="xs"
                                            w={104}
                                            disabled={isReadOnly}
                                        />
                                        <Text size="10px" c={ok ? undefined : "dimmed"}>
                                            {ok
                                                ? `${formatFIT(leaf.lambda_base ?? 0)} × ${n} = ${formatFIT((leaf.lambda_base ?? 0) * n)}`
                                                : `${formatFIT(leaf.lambda_base ?? 0)} per element — count required`}
                                        </Text>
                                    </Stack>
                                );
                            }
                            return (
                                <div>
                                    <Text size="sm" fw={600}>
                                        {formatFIT(leaf.lambda_base ?? 0)}
                                    </Text>
                                </div>
                            );
```

- [ ] **Step 4: Pre-select the resistance band**

Find the base-norm **technology** Select in the data-book cascade (the `onChange` that patches `baseTechnology`; `Select-String Phase1Base.tsx -Pattern "baseTechnology:"`). Replace its `onChange` handler body with a version that also suggests the subtype. Keep the existing patch keys, and add the suggestion:

```tsx
onChange={(v) => {
    const subs = baseTaxonomy?.classes
        .find((c) => c.component_class === r.baseClass)
        ?.technologies.find((t) => t.technology === v)?.subtypes ?? [];
    const ohms = subs.every((s) => s.band?.parameter === "resistance")
        ? parseResistanceOhms(r.valueModel)
        : null;
    const suggested = ohms !== null ? pickBandSubtype(subs, ohms) : null;
    onPatch({ baseTechnology: v, baseSubtype: suggested });
}}
```

Import `parseResistanceOhms, pickBandSubtype` from `@/lib/standards/valueBands`.
- If the existing handler patched further keys (for example a mapping reset), keep them in the same `onPatch` call.
- If the row field for the display value is not named `valueModel` in this file, use the row's value field. Confirm the name with `Select-String Phase1Base.tsx -Pattern "valueModel"`.

- [ ] **Step 5: Verify**

Run: `npx tsc --noEmit` and `npm run lint`
Expected: no new errors.

- [ ] **Step 6: Commit**

```powershell
git add lib/standards/valueBands.ts components/reliability-standards/Phase1Base.tsx
git commit -m "Ask for the element count on per-element parts and preselect resistance bands" -m "Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>"
```

---

### Task 17: Spec-driven operating step (SN 29500)

**Files:**
- Create: `components/reliability-standards/Phase2SpecOperating.tsx`
- Modify: `app/(main)/projects/[projectId]/reliability-standards/[documentId]/page.tsx` (the `<Phase2Operating` render at ~L469)

**Interfaces:**
- Consumes:
  - `getOperatingTaxonomy`, `updateComponent` (Task 13)
  - catalogue helpers (Task 14)
  - `BreakdownDetails` (existing: `breakdown`, `valueModel` props)
  - the 61709 `TaxonomyResponse` (for `mode_input` of the pivot `component`)
- Produces: `export function Phase2SpecOperating(props: { document; components; catalogue; taxonomy: TaxonomyResponse | null; baseTaxonomy: BaseTaxonomyResponse | null; isReadOnly: boolean; onChanged: () => void })`

- [ ] **Step 1: Create the component**

```tsx
// components/reliability-standards/Phase2SpecOperating.tsx
/**
 * Step 2 — Acceleration factors, for SPEC-DRIVEN operating standards (SN 29500).
 *
 * Unlike Phase2Operating (IEC 61709, family-specific forms), every input shown
 * here comes from the backend's operating taxonomy: a type's factor specs
 * declare what it needs (θ₂ labelled by what the standard means by it, U/U_max,
 * quality grade). Nothing here names a component family or a standard.
 *
 * FINALIZES VIA `request`, WHICH REPLACES — so buildRequest carries forward every
 * field Phase 1 persisted (base_component, component, element_count, IC terms,
 * source_kind, failure_mode). See the Phase2Operating header for why.
 */
"use client";

import React, { useEffect, useMemo, useState } from "react";
import {
    Alert, Badge, Button, Checkbox, Group, NumberInput, Paper, ScrollArea,
    SegmentedControl, Select, Stack, Text, UnstyledButton,
} from "@mantine/core";
import { IconAlertCircle, IconCalculator } from "@tabler/icons-react";
import { notifications } from "@mantine/notifications";
import {
    BaseComponentType, BaseTaxonomyResponse, ComponentType, FailureModeInput,
    FailureRateRequest, OperatingTaxonomyResponse, OperatingTaxonomySubtype,
    ReliabilityComponent, ReliabilityDocument, StandardsCatalogue, TaxonomyResponse,
    formatFIT,
} from "@/types/reliabilityStandards";
import { reliabilityStandardsApi } from "@/lib/api/reliabilityStandards";
import {
    hasCapability, modesSplits, needsOperatingComponentPick,
} from "@/lib/standards/catalogue";
import { BreakdownDetails } from "@/components/reliability-standards/BreakdownDetails";

type Num = number | string;

function numOrNull(v: Num | null | undefined): number | null {
    if (v === "" || v === null || v === undefined) return null;
    const n = Number(v);
    return Number.isFinite(n) ? n : null;
}

interface FormState {
    opClass: string | null; opTech: string | null; opSubtype: string | null;
    theta: Num; ratio: Num; quality: "LL" | "GP" | null;
    intermittent: boolean; w: Num; theta0: Num; rated: Num; k: Num;
    modeInput: FailureModeInput;
}

function initialState(c: ReliabilityComponent): FormState {
    const q = c.request ?? {};
    const oc = (q.operating_component ?? q.base_component ?? null) as ComponentType | null;
    const top = q.theta_op as { method?: string; theta_op?: number } | undefined;
    const dc = q.duty_cycle as { w?: number; theta_0?: number | null } | null | undefined;
    const ms = q.manual_source as { k?: number } | undefined;
    return {
        opClass: oc?.component_class ?? null, opTech: oc?.technology ?? null, opSubtype: oc?.subtype ?? null,
        theta: top?.method === "direct" && top.theta_op !== undefined ? top.theta_op : "",
        ratio: ((q.voltage as { u_op_over_u_rat?: number } | undefined)?.u_op_over_u_rat) ?? "",
        quality: (q.quality_grade as "LL" | "GP" | null | undefined) ?? null,
        intermittent: !!dc && dc.w !== undefined && dc.w < 1,
        w: dc?.w ?? "", theta0: dc?.theta_0 ?? "",
        rated: (q.rated_junction_temp as number | null | undefined) ?? "",
        k: ms?.k ?? "",
        modeInput: (q.failure_mode as FailureModeInput | undefined) ?? {},
    };
}

function findLeaf(
    tax: OperatingTaxonomyResponse | null, cc: string | null, tech: string | null, st: string | null,
): OperatingTaxonomySubtype | null {
    if (!tax || !cc || !tech || !st) return null;
    return tax.classes.find((c) => c.component_class === cc)
        ?.technologies.find((t) => t.technology === tech)
        ?.subtypes.find((s) => s.subtype === st) ?? null;
}

interface Props {
    document: ReliabilityDocument;
    components: ReliabilityComponent[];
    catalogue: StandardsCatalogue;
    /** IEC 61709 taxonomy — only to know which mode-only input the pivot leaf needs. */
    taxonomy: TaxonomyResponse | null;
    baseTaxonomy: BaseTaxonomyResponse | null;
    isReadOnly: boolean;
    onChanged: () => void;
}

export function Phase2SpecOperating({
    document, components, catalogue, taxonomy, isReadOnly, onChanged,
}: Props) {
    const [opTax, setOpTax] = useState<OperatingTaxonomyResponse | null>(null);
    const [loadError, setLoadError] = useState<string | null>(null);
    const [selectedId, setSelectedId] = useState<string | null>(components[0]?.id ?? null);
    const [forms, setForms] = useState<Record<string, FormState>>({});
    const [busy, setBusy] = useState(false);

    useEffect(() => {
        let cancelled = false;
        reliabilityStandardsApi.getOperatingTaxonomy(document.operatingNorm)
            .then((t) => { if (!cancelled) setOpTax(t); })
            .catch((e: unknown) => { if (!cancelled) setLoadError(e instanceof Error ? e.message : String(e)); });
        return () => { cancelled = true; };
    }, [document.operatingNorm]);

    const pickOperating = needsOperatingComponentPick(catalogue, document);
    const splits = modesSplits(catalogue, document.modesNorm);
    const dutyCycleSupported = hasCapability(catalogue, document.operatingNorm, "duty_cycle");

    const formFor = (c: ReliabilityComponent): FormState => forms[c.id] ?? initialState(c);
    const patch = (c: ReliabilityComponent, p: Partial<FormState>) =>
        setForms((f) => ({ ...f, [c.id]: { ...formFor(c), ...p } }));

    const modeInputFor = (c: ReliabilityComponent): string | null => {
        const comp = c.request?.component as ComponentType | undefined;
        if (!splits || !comp || !taxonomy) return null;
        return taxonomy.classes.find((x) => x.component_class === comp.component_class)
            ?.technologies.find((t) => t.technology === comp.technology)
            ?.subtypes.find((s) => s.subtype === comp.subtype)?.mode_input ?? null;
    };

    /** Missing inputs, as human labels. Empty = ready to compute. */
    const gapsFor = (c: ReliabilityComponent, f: FormState): string[] => {
        if (c.request?.source_kind) return numOrNull(f.k) === null ? ["k"] : [];
        const leaf = findLeaf(opTax, f.opClass, f.opTech, f.opSubtype);
        if (!leaf) return ["component type"];
        const gaps: string[] = [];
        for (const spec of leaf.inputs) {
            if (spec.key === "theta_op" && numOrNull(f.theta) === null) gaps.push(spec.label);
            if (spec.key === "u_op_over_u_max" && numOrNull(f.ratio) === null) gaps.push(spec.label);
            if (spec.key === "quality_grade" && !f.quality) gaps.push(spec.label);
        }
        if (f.intermittent) {
            if (numOrNull(f.w) === null) gaps.push("W");
            if (leaf.factors.includes("pi_T") && numOrNull(f.theta0) === null) gaps.push("θ₀");
        }
        const mi = modeInputFor(c) as keyof FailureModeInput | null;
        if (mi && (f.modeInput[mi] === undefined || f.modeInput[mi] === null || f.modeInput[mi] === "")) {
            gaps.push(mi.replace(/_/g, " "));
        }
        return gaps;
    };

    const buildRequest = (c: ReliabilityComponent, f: FormState): FailureRateRequest => {
        const q = c.request ?? {};
        const common = {
            base_norm: document.baseNorm,
            operating_norm: document.operatingNorm,
            modes_norm: document.modesNorm,
            lambda_ref: numOrNull(q.lambda_ref as Num | undefined) ?? 0,
            base_component: (q.base_component as BaseComponentType | undefined) ?? undefined,
            component: (q.component as ComponentType | undefined) ?? undefined,
            element_count: (q.element_count as number | null | undefined) ?? null,
            lambda_die: (q.lambda_die as number | null | undefined) ?? null,
            lambda_package: (q.lambda_package as number | null | undefined) ?? null,
            source_kind: (q.source_kind as "voltage" | "current" | null | undefined) ?? null,
        };
        if (c.request?.source_kind) {
            return { ...common, manual_source: { k: numOrNull(f.k) ?? 0 } };
        }
        const theta = numOrNull(f.theta);
        const ratio = numOrNull(f.ratio);
        const mi = modeInputFor(c);
        return {
            ...common,
            operating_component: f.opClass && f.opTech && f.opSubtype
                ? { component_class: f.opClass, technology: f.opTech, subtype: f.opSubtype }
                : null,
            theta_op: theta !== null ? { method: "direct", theta_op: theta } : undefined,
            theta_ref: { method: "table" },
            voltage: ratio !== null ? { u_op_over_u_rat: ratio } : {},
            quality_grade: f.quality,
            duty_cycle: f.intermittent
                ? { w: numOrNull(f.w) ?? 1, theta_0: numOrNull(f.theta0) }
                : null,
            rated_junction_temp: numOrNull(f.rated),
            failure_mode: mi ? f.modeInput : (q.failure_mode as FailureModeInput | undefined),
        };
    };

    const compute = async (c: ReliabilityComponent): Promise<boolean> => {
        const f = formFor(c);
        if (gapsFor(c, f).length > 0) return false;
        try {
            await reliabilityStandardsApi.updateComponent(c.id, { request: buildRequest(c, f) });
            return true;
        } catch (e: unknown) {
            notifications.show({
                title: `Could not compute ${c.name}`,
                message: e instanceof Error ? e.message : String(e),
                color: "red",
            });
            return false;
        }
    };

    const computeOne = async (c: ReliabilityComponent) => {
        setBusy(true);
        const ok = await compute(c);
        setBusy(false);
        if (ok) onChanged();
    };

    const computeAllReady = async () => {
        setBusy(true);
        let n = 0;
        for (const c of components) {
            if (gapsFor(c, formFor(c)).length === 0 && (await compute(c))) n += 1;
        }
        setBusy(false);
        notifications.show({ title: "Computed", message: `${n} component(s) computed.`, color: "green" });
        onChanged();
    };

    const selected = useMemo(() => components.find((c) => c.id === selectedId) ?? null,
        [components, selectedId]);

    if (loadError) {
        return <Alert color="red" icon={<IconAlertCircle size={16} />}>{loadError}</Alert>;
    }

    const f = selected ? formFor(selected) : null;
    const leaf = f ? findLeaf(opTax, f.opClass, f.opTech, f.opSubtype) : null;
    const pivot = selected?.request?.component as ComponentType | undefined;
    const candidates = (subs: OperatingTaxonomySubtype[]) => pivot
        ? subs.filter((s) => s.pivot.component_class === pivot.component_class
            && s.pivot.technology === pivot.technology && s.pivot.subtype === pivot.subtype)
        : subs;
    const modeInput = selected ? modeInputFor(selected) : null;

    return (
        <Stack>
            <Group justify="space-between">
                <Text size="sm" c="dimmed">
                    {opTax?.edition ?? document.operatingNorm}: inputs are derived from each part type's model.
                </Text>
                <Button leftSection={<IconCalculator size={16} />} onClick={computeAllReady}
                    loading={busy} disabled={isReadOnly || !opTax}>
                    Compute all ready
                </Button>
            </Group>
            <Group align="flex-start" wrap="nowrap">
                <Paper withBorder w={300}>
                    <ScrollArea h={560}>
                        {components.map((c) => (
                            <UnstyledButton key={c.id} onClick={() => setSelectedId(c.id)}
                                w="100%" p="xs"
                                bg={c.id === selectedId ? "var(--mantine-color-blue-light)" : undefined}>
                                <Group justify="space-between">
                                    <Text size="sm" fw={500}>{c.name}</Text>
                                    <Badge size="xs" color={c.status === "computed" ? "green" : "gray"}>
                                        {c.breakdown ? `${formatFIT(c.breakdown.lambda_op)} FIT` : c.status}
                                    </Badge>
                                </Group>
                            </UnstyledButton>
                        ))}
                    </ScrollArea>
                </Paper>

                {selected && f && (
                    <Paper withBorder p="md" style={{ flex: 1 }}>
                        <Stack>
                            <Text fw={600}>{selected.name}</Text>

                            {selected.request?.source_kind ? (
                                <NumberInput label="Acceleration factor k (λ_op = λ_ref × k)"
                                    value={f.k} onChange={(v) => patch(selected, { k: v })}
                                    min={0} disabled={isReadOnly} />
                            ) : (
                                <>
                                    {pickOperating ? (
                                        <Group grow>
                                            <Select label="Class" data={(opTax?.classes ?? []).map((c) => ({ value: c.component_class, label: c.label }))}
                                                value={f.opClass} disabled={isReadOnly}
                                                onChange={(v) => patch(selected, { opClass: v, opTech: null, opSubtype: null })} />
                                            <Select label="Technology"
                                                data={(opTax?.classes.find((c) => c.component_class === f.opClass)?.technologies ?? [])
                                                    .filter((t) => candidates(t.subtypes).length > 0)
                                                    .map((t) => ({ value: t.technology, label: t.label }))}
                                                value={f.opTech} disabled={isReadOnly || !f.opClass}
                                                onChange={(v) => patch(selected, { opTech: v, opSubtype: null })} />
                                            <Select label="Subtype"
                                                data={candidates(opTax?.classes.find((c) => c.component_class === f.opClass)
                                                    ?.technologies.find((t) => t.technology === f.opTech)?.subtypes ?? [])
                                                    .map((s) => ({ value: s.subtype, label: s.label }))}
                                                value={f.opSubtype} disabled={isReadOnly || !f.opTech}
                                                onChange={(v) => patch(selected, { opSubtype: v })} />
                                        </Group>
                                    ) : (
                                        <Text size="sm">Part type: {leaf?.label ?? "— choose it in the Base step —"}</Text>
                                    )}

                                    {leaf?.inputs.map((spec) => {
                                        if (spec.key === "theta_op") {
                                            return <NumberInput key={spec.key} label={spec.label}
                                                description={leaf.theta_ref !== null ? `Reference θ₁ = ${leaf.theta_ref} °C` : undefined}
                                                value={f.theta} onChange={(v) => patch(selected, { theta: v })} disabled={isReadOnly} />;
                                        }
                                        if (spec.key === "u_op_over_u_max") {
                                            return <NumberInput key={spec.key} label={spec.label}
                                                description={leaf.u_ref_over_u_max !== null ? `Reference U_ref/U_max = ${leaf.u_ref_over_u_max}` : undefined}
                                                value={f.ratio} onChange={(v) => patch(selected, { ratio: v })}
                                                min={0} step={0.05} decimalScale={3} disabled={isReadOnly} />;
                                        }
                                        return (
                                            <Stack key={spec.key} gap={4}>
                                                <Text size="sm" fw={500}>{spec.label}</Text>
                                                <SegmentedControl data={spec.options} value={f.quality ?? ""}
                                                    onChange={(v) => patch(selected, { quality: v as "LL" | "GP" })}
                                                    disabled={isReadOnly} />
                                                <Text size="xs" c="dimmed">LL: long life / encapsulated · GP: general purpose / non-encapsulated. Never defaulted.</Text>
                                            </Stack>
                                        );
                                    })}

                                    {leaf && leaf.factors.includes("pi_T") && (
                                        <NumberInput label="Rated component temperature (°C, optional)"
                                            value={f.rated} onChange={(v) => patch(selected, { rated: v })} disabled={isReadOnly} />
                                    )}

                                    {leaf && dutyCycleSupported && (
                                        <Stack gap={4}>
                                            <Checkbox label="Intermittent operation (π_W)" checked={f.intermittent}
                                                onChange={(e) => patch(selected, { intermittent: e.currentTarget.checked })}
                                                disabled={isReadOnly} />
                                            {f.intermittent && (
                                                <Group grow>
                                                    <NumberInput label="W (stress time / operating time)" value={f.w}
                                                        onChange={(v) => patch(selected, { w: v })} min={0} max={1} step={0.05}
                                                        decimalScale={3} disabled={isReadOnly} />
                                                    {leaf.factors.includes("pi_T") && (
                                                        <NumberInput label="Wait-state temperature θ₀ (°C)" value={f.theta0}
                                                            onChange={(v) => patch(selected, { theta0: v })} disabled={isReadOnly} />
                                                    )}
                                                </Group>
                                            )}
                                            <Text size="xs" c="dimmed">R = {leaf.duty_cycle_r} for this type.</Text>
                                        </Stack>
                                    )}

                                    {modeInput === "ceramic_class" && (
                                        <Select label="Ceramic class (failure modes)"
                                            data={[{ value: "class1", label: "Class 1 (C0G / NP0)" }, { value: "class2_3", label: "Class 2/3 (X7R, X5R, Z5U, Y5V)" }]}
                                            value={f.modeInput.ceramic_class ?? null} disabled={isReadOnly}
                                            onChange={(v) => patch(selected, { modeInput: { ...f.modeInput, ceramic_class: v as "class1" | "class2_3" } })} />
                                    )}
                                    {modeInput === "nominal_voltage_v" && (
                                        <NumberInput label="Nominal voltage (V, failure modes)" value={f.modeInput.nominal_voltage_v ?? ""}
                                            onChange={(v) => patch(selected, { modeInput: { ...f.modeInput, nominal_voltage_v: numOrNull(v) } })}
                                            min={0} disabled={isReadOnly} />
                                    )}
                                </>
                            )}

                            {(() => {
                                const gaps = gapsFor(selected, f);
                                return gaps.length > 0
                                    ? <Text size="xs" c="orange">Missing: {gaps.join(", ")}</Text>
                                    : null;
                            })()}
                            <Group>
                                <Button onClick={() => computeOne(selected)} loading={busy}
                                    disabled={isReadOnly || gapsFor(selected, f).length > 0}>
                                    Compute
                                </Button>
                            </Group>
                            {selected.breakdown && (
                                <BreakdownDetails breakdown={selected.breakdown} valueModel={selected.valueModel} />
                            )}
                        </Stack>
                    </Paper>
                )}
            </Group>
        </Stack>
    );
}
```

- [ ] **Step 2: Branch the page**

In `[documentId]/page.tsx`:
- Import `Phase2SpecOperating` and `operatingInputsKind`.
- Wrap the existing `<Phase2Operating … />` element as below, keeping all of its existing props:

```tsx
{operatingInputsKind(catalogue, document.operatingNorm) === "spec" ? (
    <Phase2SpecOperating
        document={document}
        components={components}
        catalogue={catalogue}
        taxonomy={taxonomy}
        baseTaxonomy={baseTaxonomy}
        isReadOnly={isReadOnly}
        onChanged={refreshComponents}
    />
) : (
    /* the existing <Phase2Operating …/> element, unchanged */
)}
```

Use the same identifiers the existing `<Phase2Operating>` receives for `isReadOnly` and `onChanged` (if they are named differently in the page, e.g. `readOnly` or `onComponentsChanged`, pass those). `catalogue` is non-null here, because Task 14 made the page wait for it.

- [ ] **Step 3: Verify**

Run: `npx tsc --noEmit` and `npm run lint`
Expected: no new errors.

- [ ] **Step 4: Commit**

```powershell
git add components/reliability-standards/Phase2SpecOperating.tsx "app/(main)/projects/[projectId]/reliability-standards/[documentId]/page.tsx"
git commit -m "Render SN 29500 acceleration inputs from each part type's model" -m "Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>"
```

---

### Task 18: Remove the remaining norm-name checks

**Files:**
- Modify:
  - `components/reliability-standards/Phase2Operating.tsx:514,1286`
  - `components/reliability-standards/Phase3Review.tsx:196`
  - `types/reliabilityStandards.ts` (`describeModesStatus`)
  - `lib/dev/reliabilityRandomFill.ts:345,474`
  - `[documentId]/page.tsx` (pass `catalogue` to `Phase3Review`)

- [ ] **Step 1: Replace each check**

- `Phase2Operating.tsx`: replace both `document.modesNorm === "IEC61709"` with `modesSplits(catalogue, document.modesNorm)` (the `catalogue` prop exists since Task 14), and import `modesSplits`.
- `Phase3Review.tsx`:
  - Add `catalogue: StandardsCatalogue` to its Props.
  - Replace `const modesSplit = document.modesNorm === "IEC61709";` with `const modesSplit = modesSplits(catalogue, document.modesNorm);`.
  - Pass `catalogue={catalogue}` where the page renders `<Phase3Review`.
- `describeModesStatus` in `types/reliabilityStandards.ts`: change the `"no_table"` message to use the norm the breakdown actually used:

```ts
        case "no_table":
            return `${breakdown.modes_norm} does not tabulate failure modes for this component type.`;
```

- `lib/dev/reliabilityRandomFill.ts`:
  - Add a `catalogue: StandardsCatalogue` parameter to the exported function that contains lines 345 and 474, and update its caller(s) (`Select-String -Path components,app -Pattern "reliabilityRandomFill" -Recurse`).
  - Replace `document.baseNorm === "IEC62380"` with `hasVocabulary(catalogue, document.baseNorm)`.
  - Replace `document.modesNorm === "IEC61709"` with `modesSplits(catalogue, document.modesNorm)`.

- [ ] **Step 2: Verify that no norm-name branching is left**

Run: `Select-String -Path components\reliability-standards\*.tsx,lib\dev\*.ts,"app\(main)\projects\[projectId]\reliability-standards\*" -Pattern '=== "(IEC62380|IEC61709|SN29500)"' -Recurse`
Expected: no matches. (`operating_norm === "Custom"` in `BreakdownDetails.tsx` stays: "Custom" is a mode of entry, not a standard.)

Run: `npx tsc --noEmit` and `npm run lint`
Expected: no new errors.

- [ ] **Step 3: Commit**

```powershell
git add components lib types "app/(main)/projects/[projectId]/reliability-standards"
git commit -m "Decide mode splits and data-book bases from the catalogue" -m "Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>"
```

---

### Task 19: End-to-end check in the running app

**Files:** none (verification only). Report the results with screenshots, or with the numbers you observed.

- [ ] **Step 1: Start the backend on port 5011** (not 5010: that port collides with the RAG backend, and the frontend expects 5011)

```powershell
cd ..\backend-reliability-standards; .\venv\Scripts\Activate.ps1
python -m uvicorn app.main:app --reload --port 5011
```

Check: `curl http://localhost:5011/api/v1/standards` returns SN29500 with `"axes":["base","operating"]`.

- [ ] **Step 2: Start the frontend** (`npm run dev` in `slikworks-frontend`) and open the project's Simulation-Based FMEDA list.

- [ ] **Step 3: Create an SN document.** Choose Base = SN 29500, Operating = SN 29500, Modes = IEC 61709, Environment = E2. Check that:
  - SN 29500 is **not** offered under failure modes;
  - MIL-HDBK is not offered at all;
  - the environment field appears only for the IEC 61709 modes option.

- [ ] **Step 4: Base step.** Add three components and check the λ_ref each one shows:
  - C1, SN capacitor / Metallized film / PET (MKT): λ_ref shows **0.7** read-only.
  - R1, with value `220K`, SN resistor / Carbon film: the subtype auto-selects **> 100 kOhm** (λ_ref 1).
  - RN1, SN resistor / Network / standard: the element-count input appears. Enter 8 and the cell shows **0.1 × 8 = 0.8**.

- [ ] **Step 5: Mapping step.** It appears (IEC 61709 modes need the pivot). C1 shows the default "Capacitor / Film / Paper Metallized". Confirm all three.

- [ ] **Step 6: Acceleration step (spec form).** Check the inputs and results for each component:
  - C1 shows exactly three inputs: "Capacitor temperature θ₂ (°C)", "U / U_max" and "Quality grade". Enter 70, 0.6, GP and compute. λ_op must be **10.43 FIT**. The drawer must show π_T 5.229, π_U 1.425, π_Q 2, with Annex A modes present.
  - RN1 at 70 °C: **1.13 FIT**.
  - C1 with intermittent operation W = 0.25, θ₀ = 30: λ_op drops, and π_W is listed.
  - A missing quality grade blocks Compute with "Missing: Quality grade".

- [ ] **Step 7: Regression.** Open an existing IEC 62380 or IEC 61709 document. Check that its phases, mapping step and recomputed λ_op are unchanged.

- [ ] **Step 8: Update the docs and commit** (in the backend repo)

In `docs/planning/README.md`, set the Feature 6 row to `✅ Implemented (backend + frontend)` and add the frontend files to its implementation note. Update the spec Status line to match.

```powershell
git add docs/planning
git commit -m "Mark SN 29500 implemented end to end" -m "Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>"
```

---

## PART C — SN 29500 Parts 2 (ICs) and 3 (discrete semiconductors)

**Execution order of the whole plan:** 0–11 → **20–23** → 12 → 13–18 → **24** → 19. Part C extends the Part A code *after* it exists. It never rewrites Part A's behaviour for Part 4; the Part 4 goldens must stay green.

**Binding sources:** spec **Appendix D** (Part 3) and **Appendix E** (Part 2), plus decisions **D28–D36**. Where the appendix and the PDF disagree, the appendix wins, except for the three source errors in Q20, which are recorded as errata. Original PDFs (licensed, **never copy them into the repo**): `C:\Users\SundaraSasiKoushikDi\Downloads\REQID_40384945 (1)\SN-29500-{2,3}.DE_EN.pdf`. Use them only to extract golden fixtures that the appendix does not print (Part 2 Tables 10/11), with pdfplumber from the *system* `python`.

### Task 20: Generalise the SN data layer for several parts

**Files:**
- Modify: `app/engine/standard_data.py`
- Modify: `app/engine/data/sn29500/__init__.py`
- Rename (`git mv`): `app/engine/data/sn29500/base_rates.yaml` → `base_rates_part4.yaml`
- Modify: `app/engine/stages/base/sn29500.py`, `app/engine/stages/operating/sn29500.py`, `app/standards/sn29500_taxonomy.py`, `app/standards/catalogue.py`
- Modify tests: `tests/test_sn29500_base_rates.py`, `tests/test_standards_catalogue.py`, `tests/test_standards_endpoints.py`, `tests/test_standard_data.py`

**Interfaces produced:**
- `THETA_BASES` gains `"junction_temperature"` and `"virtual_junction_temperature"`.
- `BaseRateRow` gains `edition: str = ""`, `bracketed: bool = False` and `notes: tuple[str, ...] = ()`. `parse_base_rates` stamps each row with its file's `edition` and parses the optional `bracketed: bool` and `notes: [str]`.
- `VoltageAbsoluteGroup(name, c1, c2, u_ref, hold_below)` is a new pi_U group kind.
  - A pi_U group with `form: voltage_absolute` needs `C1 > 0`, `C2 > 0` and `U_ref > 0` (volts), with an optional `hold_below` in volts.
  - A group without `form` (or with `form: voltage_ratio`) parses as today.
  - `StressModels.pi_U` becomes `dict[str, VoltageRatioGroup | VoltageAbsoluteGroup]`.
- New factor table `pi_D` (categorical, same shape as `pi_Q`). `StressModels.pi_D: dict[str, CategoricalGroup]` and `TypeModel.pi_D: Optional[str] = None`. The `types` rows may reference `pi_D`.
- `app.engine.data.sn29500` exposes:
  - `EDITIONS = {"2": "SN 29500-2:2010-09", "3": "SN 29500-3:2009-06", "4": "SN 29500-4:2004-03"}`
  - `BASE_RATES`, merged from `base_rates_part{2,3,4}.yaml`. **Load only the files that exist in this task's commit**: part 4 now; Tasks 21 and 22 add the others to a `_PART_FILES` tuple. A key duplicated across files raises `StandardDataError`.
  - `EDITION` is **removed**. Every use switches to `row.edition`: the base-norm flag and detail, the operating detail `edition`, and the base-taxonomy `section`.
- `cross_validate` distinguishes the two π_U kinds:
  - For a `voltage_ratio` group, `row.u_ref_over_u_max` must equal the group's value (as today).
  - For a `voltage_absolute` group, `row.u_ref_over_u_max` must be `None`.
  - A `pi_D` reference must name an existing `pi_D` group.
- Catalogue: the SN `edition` becomes `"SN 29500-2:2010-09 / -3:2009-06 / -4:2004-03"`, and `capabilities` gains `"drift_sensitive"`.

- [ ] **Step 1: Update the tests first** (these are the only allowed test changes to Part A tests):
  - `test_edition` asserts `sn.EDITIONS["4"] == "SN 29500-4:2004-03"` and that every Part 4 row has `row.edition == "SN 29500-4:2004-03"`.
  - The catalogue tests expect the new SN edition and the capability set `{"element_count","quality_grade","duty_cycle","drift_sensitive"}`.
  - The endpoint test still expects `section == "SN 29500-4:2004-03"` for MKT; it now comes from `row.edition`.
  - New `test_standard_data.py` cases:
    - `voltage_absolute` group happy path;
    - `voltage_absolute` with `C1: 0` rejected;
    - a `pi_D` group, plus a type referencing an unknown `pi_D` group, rejected;
    - `bracketed` must be bool;
    - two base-rate docs sharing a key raise when merged. Test the merge helper `merge_base_rates(parts: list[tuple[str, dict]])`, which you add to `standard_data.py`.

  Run them and see them fail.
- [ ] **Step 2: Implement.** Keep every existing validation. Then run `python -m pytest tests/test_standard_data.py tests/test_sn29500_*.py tests/test_standards_*.py tests/test_engine_forms.py -q`. Expected: PASS.
- [ ] **Step 3: Run the full suite.** Expected: the baseline 14 failures only.
- [ ] **Step 4: Commit** with the message `Load SN 29500 data from one file per part`.

### Task 21: SN 29500-3 discrete semiconductors (data + golden tests)

**Files:**
- Create: `app/engine/data/sn29500/base_rates_part3.yaml`
- Modify: `stress_models.yaml`, `pivot_mapping.yaml`, `app/engine/data/sn29500/__init__.py` (`_PART_FILES`)
- Create tests: `tests/test_sn29500_part3.py`

**Data (all from Appendix D):**
- **39 types:** every row of D.2, D.3 and D.4 except `power_semiconductor / specialized / standard` (D32). Keys are exactly as in the appendix, with one fix: D.2 lists the GaAs FET subtype `low_noise`, which is kept.
- Each row carries:
  - `theta_1` = θ_j,1 from the appendix;
  - `theta_basis: junction_temperature`;
  - `bracketed: true` for IMPATT (500) and the HV rectifier (200);
  - transistors (every `transistor/*` row): `u_ref_over_u_max: 0.5`;
  - `label`, and `notes` for footnotes that change the user's calculation. At least these: Z-diode voltage protection "may be calculated without self-heating (θ_j = 40 °C)"; Z-diode stabilization "self-heating must be included".
- **stress_models.yaml additions:**
  - `pi_U.transistor: {C2: 8, C3: 1.4, u_ref_over_u_max: 0.5, hold_below: 0.3}`
  - `pi_T.transistor_ref_microwave: {A: 0.9, Ea1: 0.3, Ea2: 0.7, min_tabulated_theta: 25, max_tabulated_theta: 200, hold_below: 25}`
  - `pi_T.diode_power: {A: 1, Ea1: 0.4, Ea2: null, min_tabulated_theta: 25, max_tabulated_theta: 200, hold_below: 25}`
  - `pi_D.drift: {input: drift_sensitive, values: {"no": 1, "yes": 2}}`
- **Type assignment** (Appendix D model column):
  - eq. 4.1: bipolar universal and arrays → pi_U transistor, pi_T transistor_ref_microwave, pi_D drift.
  - eq. 4.2: other transistors → pi_U transistor, pi_T transistor_ref_microwave.
  - eq. 4.3: universal and Schottky diodes (Table 2) → pi_T diode_power, pi_D drift.
  - Reference and microwave diodes → pi_T transistor_ref_microwave.
  - All other diodes and power semiconductors → pi_T diode_power.
  - **R = 0.08 for all.**
- **Pivot mapping** to the IEC 61709 `discrete_semi` leaves (list them with `python -c "from app.engine.taxonomy import _TAXONOMY; ..."`).
  - Map each SN type to the leaf with the same meaning. The 61709 keys are close to 1:1: `diode/zener_signal/voltage_protection`, `diode/zener_power/stabilization`, `diode/microwave_power/gun` (sic), `transistor/gaas_fet/low_power` for SN low_noise, and so on.
  - SN types with **no 61709 counterpart**: `transistor/igbt_power` → `transistor/mos_power/standard`; the four IGBT modules → `power_semiconductor/specialized/standard`. Mark each `ambiguous: true` with a sensible alternative, plus a pivot `derives: {}`. Record the reasoning in a YAML comment.
- **Tests (`tests/test_sn29500_part3.py`):**
  - An EXPECTED dict of all 39 (λ_ref, θ_1, bracketed) copied from Appendix D; assert equality and count.
  - The π_U Table 5 golden (8 cells; floor 0.3).
  - The π_T Table 7 golden (12 rows × 27 cells) and Table 8 golden (5 × 27), copied from Appendix D.6, at 6 % relative tolerance. **The two Q20a cells** (θ_j,1 = 160, θ_j,2 = 30 and 35) are asserted as *known source errata*: assert the formula value is within 6 % of the *other* cell's printed value, and leave a comment citing spec Q20a.
  - Every type's pivot resolves (cross_validate does this at import; add an explicit test).
- [ ] Steps: tests first → fail → data → pass → full suite (baseline only) → commit `Transcribe SN 29500-3 discrete semiconductors`.

### Task 22: SN 29500-2 integrated circuits (data + golden tests)

**Files:**
- Create: `app/engine/data/sn29500/base_rates_part2.yaml`
- Modify: `stress_models.yaml`, `pivot_mapping.yaml`, `__init__.py` (`_PART_FILES`)
- Create tests: `tests/test_sn29500_part2.py`, `tests/fixtures/sn29500_part2_pi_t.json`

**Data (all from Appendix E; D30, D31, D33, D34):**
- **One triple per selectable (type × complexity column) cell** of Tables 1–5 (D33). "—" cells do not exist.
- Key scheme:
  - `class` ∈ {`memory`, `microprocessor`, `logic`, `analog`, `asic`, `pld`}.
  - `technology` = the row's technology/type slug, for example `bipolar_ram_static`, `mos_dram`, `mos_sram_slow`, `cmos`, `cmos_b_logic`, `hcmos_acmos_logic`, `opamp_bipolar_bifet`, `pld_erasable_eprom_basis`, `pld_erasable_eeprom_flash_basis`.
  - `subtype` = the complexity column slug, for example `c5_2m_4m` (memories), `g3_10k_100k` (gates), `ssi_msi` / `lsi`, `t2_30_300` (transistors).
  - The `label` states the full row **and** the complexity range in words, e.g. "MOS/CMOS/BiCMOS DRAM, 2M–4M bit".
- `theta_1` = the θ_vj,1 of that cell. Where Appendix E gives θ per range, use the range's value. `theta_basis: virtual_junction_temperature`. `bracketed: true` for bracketed cells.
- Table 3's CMOS row is split per **D34**:
  - `cmos_b_*` types carry π_U CMOS B;
  - `hcmos_acmos_*` types carry π_T only;
  - analog switches get π_D;
  - the λ_ref / θ values are the same for both families.
- Op-amp rows carry `u_ref_over_u_max: 0.7`.
- **stress_models.yaml additions:**
  - `pi_U.cmos_b: {form: voltage_absolute, C1: 0.1, C2: 1, U_ref: 5, hold_below: 3}`
  - `pi_U.analog: {C2: 4.4, C3: 1.4, u_ref_over_u_max: 0.7, hold_below: 0.3}`
  - `pi_T.ic_general: {A: 0.9, Ea1: 0.3, Ea2: 0.7, min_tabulated_theta: 25, max_tabulated_theta: 175, hold_below: 25}`
  - `pi_T.ic_special: {A: 0.3, Ea1: 0.3, Ea2: 0.6, min_tabulated_theta: 25, max_tabulated_theta: 175, hold_below: 25}`
- **Type assignment:**
  - `ic_special` for EPROM/OTPROM, FLASH and EEPROM/EAROM memories, and for the EPROM-basis and EEPROM/FLASH-basis PLDs (D31). `ic_general` for everything else.
  - `pi_U.analog` + `pi_D.drift` for op-amps, comparators and voltage monitors (D29).
  - `pi_D.drift` alone for every other Table 4 row (D29).
  - `pi_D.drift` for the Table 5 rows with footnote 3): bipolar HV, CMOS/BiCMOS digital/analog/mixed, CMOS/BiCMOS HV.
  - `pi_U.cmos_b` for the CMOS B types (D34).
  - R = 0.08 for all.
- Notes on rows: memories (soft errors up to 1000 FIT/Mbit, not included; < 512 bit → treat as MSI logic); Table 5 footnote 2 (full load for 10 % of the time); PLD footnote 5 (count only logic-function gates).
- **Pivot mapping** to IEC 61709 `ic` leaves (58; list them from `_TAXONOMY`). Map by kind + technology, and for 61709 leaves split by complexity (microprocessor transistor ranges, ASIC ranges, PLD EPROM basis ≤ 5000), pick the leaf whose range contains the SN column. Where no single leaf fits, choose the nearest, set `ambiguous: true` with alternatives, and explain in a YAML comment.
- **Tests (`tests/test_sn29500_part2.py`):**
  - An EXPECTED dict of every cell (λ_ref, θ_1, bracketed), built from Appendix E Tables E.2–E.6; assert equality and count. The count must equal the number of non-"—" cells: **149**.
  - The π_U Table 7 golden (CMOS B; 13 cells). **The 11 V cell (Q20b) is asserted as a known erratum:** the formula gives 1.82 and the printed value is 1.7; assert the formula is within 6 % of 1.8 and cite Q20b.
  - The π_U Table 8 golden (analog, 8 cells).
  - The π_T Tables 10 and 11 goldens (308 cells) from `tests/fixtures/sn29500_part2_pi_t.json`, a JSON you generate **once** with pdfplumber from page 13 of the Part 2 PDF. Include the extraction snippet as a comment at the top of the test; never commit the PDF. Tolerance 6 %.
- [ ] Steps: tests first → fail → data → pass → full suite (baseline only) → commit `Transcribe SN 29500-2 integrated circuits`.

### Task 23: Operating norm: absolute-voltage π_U, π_D, bracketed rates

**Files:**
- Modify: `app/engine/forms.py` (add `voltage_absolute`), `app/engine/stages/operating/sn29500.py`, `app/engine/stages/base/sn29500.py`
- Modify: `app/models/failure_rate.py` (add `drift_sensitive: Optional[bool] = None` to `FailureRateRequest`, next to `quality_grade`; extend `OperatingInputSpec.key` with `"u_op"` and `"drift_sensitive"`)
- Modify: `app/standards/providers.py` (thread `u_op`, `drift_sensitive`), `app/services/failure_rate_service.py` (`_unused_input_flags`: flag `drift_sensitive` when the operating norm lacks the `"drift_sensitive"` capability), `app/standards/sn29500_taxonomy.py` (operating inputs and labels)
- Create tests: `tests/test_sn29500_active_operating.py`

**Behaviour:**
- `forms.voltage_absolute(u, *, c1, c2, u_ref, label) -> float` = `exp(c1 * (u**c2 - u_ref**c2))` through `_exp_or_raise`. A negative `u` raises `StressFactorDomainError`.
- `SN29500OperatingNorm.compute(...)` gains `u_op: Optional[float] = None` and `drift_sensitive: Optional[bool] = None`.
  - **π_U absolute** (group is a `VoltageAbsoluteGroup`) needs `u_op`, otherwise `MissingRequiredInput("voltage.u_op", ...)`. Below `hold_below` (3 V): hold and flag. Detail: `pi_u_form: "voltage_absolute"`, `C1`, `C2`, `U_ref`, `u_used`, plus `pi_U_formula` / `pi_U_steps`.
  - **π_D:** if the type has `pi_D`, then `drift_sensitive is None` → `MissingRequiredInput("drift_sensitive", ...)` (D35, never defaulted); otherwise `factors["pi_D"] = 2.0 if drift_sensitive else 1.0`, with `detail["drift_sensitive"]`. If the type has no π_D and `drift_sensitive` is given, flag it `"drift_sensitive ignored: ..."`.
  - The `model` detail becomes the list of applied factors, e.g. `"pi_U*pi_T*pi_D"`. This replaces the `4.1/4.2/4.3` equation numbers, because those numbers differ per part. The Part 4 tests asserting `detail["model"] == "4.1"` etc. are updated to `"pi_U*pi_T*pi_Q"`, `"pi_T"` and `""`. This is an allowed test change; record it in your report.
  - **π_W** is unchanged (it uses the type's R).
- **Base norm:** a `bracketed` row appends the flag `"SN 29500 marks this rate as based on little operating experience (bracketed value)."`, and its notes are appended to the flags.
- **Operating taxonomy inputs:**
  - `u_op`, label `"Operating supply voltage U (V)"`, for absolute π_U groups;
  - `drift_sensitive`, label `"Drift-sensitive circuit"`, options `["no","yes"]`, for types with π_D;
  - junction basis labels: `junction_temperature` → `"Junction temperature θ_j,2 (°C)"`; `virtual_junction_temperature` → `"Virtual junction temperature θ_vj,2 (°C)"`.
- **Tests (the expected values were computed from the equations on 2026-09-23; rel 1e-12).** Each case is written as λ_ref / reference θ / inputs → expected π values and λ_op, called with the SN triples that Tasks 21 and 22 created:
  1. CMOS B logic SSI/MSI: 3 FIT / 45 °C / U = 3.3 V, θ = 60 → π_U 0.8436648165963836, π_T 1.824847168262132, λ_op 4.618678054584904.
  2. The same type at U = 2.5 V, θ = 45 → π_U held at 3 V = 0.8187307530779818 (with a flag), λ_op 2.4561922592339456.
  3. Op-amp bipolar/BIFET ≤ 30 transistors: 3 FIT / 55 °C / U/U_max 0.5, θ = 70, drift yes → π_U 0.7984090003457802, π_T 1.835539669671812, λ_op 8.79306835654617.
  4. Bipolar universal transistor: 3 / 55 / U/U_max 0.8, θ = 80, drift no → π_U 1.2578605153114355, π_T 2.7775083617994016, λ_op 10.48115429776445.
  5. Universal diode: 1 / 55 / θ = 90, drift yes → λ_op 7.82800287708464.
  6. MOS DRAM 2M–4M: 10 / 55 / θ = 70 → λ_op 18.35539669671812.
  7. FLASH 128K–256K: 30 / 55 / θ = 70 (special) → λ_op 70.13524663789534.
  8. Thyristor: 50 / 85 / θ = 100, W = 0.5, θ₀ = 40 → π_W 0.5036812366505447, λ_op 42.421340950320406.
  9. A missing `drift_sensitive` on the op-amp → `MissingRequiredInput` with field `drift_sensitive`.
  10. A missing `u_op` on CMOS B → field `voltage.u_op`.
  11. An end-to-end `POST /api/v1/failure-rate` for cases 3 and 6 (SN/SN/Custom), and for case 6 with `modes_norm: IEC61709`, `environment: E2` and the pivot `component` → the modes are non-empty.
  12. The bracketed flag appears for the IMPATT diode.
  13. `drift_sensitive` under IEC 61709 operating is flagged as ignored.
- [ ] Steps: tests first → fail → implement → pass → full suite (baseline only) → commit `Compute SN 29500 ICs and discretes: absolute pi_U and drift factor`.

### Task 24: Frontend: the new operating inputs

**Files:** modify `types/reliabilityStandards.ts` (`OperatingInputSpec.key` adds `"u_op" | "drift_sensitive"`; `FailureRateRequest` adds `drift_sensitive?: boolean | null`) and `components/reliability-standards/Phase2SpecOperating.tsx`.

**Behaviour:**
- `FormState` gains `u: Num` and `drift: "no" | "yes" | null`. `initialState` reads `voltage.u_op` and `drift_sensitive`.
- Rendering:
  - `u_op` → a `NumberInput` with the spec's label and description `Reference U_ref = 5 V`, min 0, step 0.1.
  - `drift_sensitive` → a `SegmentedControl` over `spec.options`, with help text "π_D = 2 for drift-sensitive circuits. Never defaulted."
- `gapsFor` treats both as required.
- `buildRequest` adds `voltage: { u_op, u_op_over_u_rat }` (only the keys that are set) and `drift_sensitive: f.drift === null ? null : f.drift === "yes"`.
- The part-type line shows a **"little operating experience"** badge when the base-taxonomy leaf has a bracketed flag. Add `bracketed?: boolean` to `BaseTaxonomySubtype`, and have the backend's base taxonomy expose it in `sn29500_taxonomy.lookup` (`"bracketed": row.bracketed`), with the `BaseTaxonomySubtype.bracketed: bool = False` field. This is a **backend change**: put it in a separate backend commit on the backend branch, with a one-line assertion added to `tests/test_standards_endpoints.py` (IMPATT → true).
- [ ] Steps: implement → `npx tsc --noEmit` + `npm run lint` (no new errors) → commit the frontend change `Ask for supply voltage and drift sensitivity where the SN model needs them`, and the backend change `Expose bracketed SN rates in the base taxonomy`.

## Out of scope (tracked elsewhere)

- The IEC 61709 tantalum non-solid Ea₂ fix (`capacitor.py:85`, spec §5E / D18). This is a separate change with its own golden test.
- BOM auto-classification from SN codes (the codes are stored and served now).
- Migrating the IEC 61709 family modules to factor specs (spec Q6, D20).
- Legacy `components/fmeda/*` (the old FMEDA module).


