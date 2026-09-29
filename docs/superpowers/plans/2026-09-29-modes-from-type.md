# Failure Modes From the Part Type — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every row's failure modes and shares are available from its IEC 61709 type before any acceleration factor is filled. The step order becomes Base → Mapping → Failure modes → Fault simulation → Acceleration → Effects & measures → FMEDA → Metrics, and the fault simulation runs before λ exists.

**Architecture:**
- **Server-side view.** One function (`FailureModesService.view`) derives a row's modes from its type, its effective mode input and the document environment on every read, and returns the stored split for computed rows. It feeds a new read endpoint, the fault planner and the Failure-modes step.
- **A missing mode input no longer blocks λ.** It sets `needs_input`.
- **Added modes survive recomputes.** They live on a new envelope field `addedModes`.
- **Coverage is re-weighted when a run is read,** so it appears once λ is computed.

**Tech Stack:**
- Backend: FastAPI, Pydantic v2, Motor, pytest (FastAPI `TestClient` with a local mongod or testcontainers).
- Frontend: Next.js 16, React 19 (React Compiler lint rules), Mantine v8, `tsx --test` unit tests.

**Spec:** `docs/planning/feature-09-modes-from-type.md` (decisions D1–D12, including D6a).

**Repos and worktrees:**
- Backend: `SLIKWORKS/_wt-accel-backend`, branch `feature/modes-from-type` (from `e88c33e`).
- Frontend: `SLIKWORKS/_wt-accel-frontend`, branch `feature/modes-from-type` (from `9bb7c76`).
- Backend tests: `cd _wt-accel-backend && PYTHONPATH=. ../backend-reliability-standards/venv/Scripts/python -m pytest <path> -q`.
- Frontend: `cd _wt-accel-frontend && npm run test:unit`, `npx tsc --noEmit`, `npx eslint <files>`.

## Global Constraints

- Commit author email `koushik@safelinkinnovations.com`, already configured in both worktrees. Never pass `--no-verify`.
- Never add `fcu.gbr` or `live_fmeda_result.json`. Never touch the main checkouts (`backend-reliability-standards`, `slikworks-frontend`): they hold the user's uncommitted work.
- No push or merge. Integration is the user's call.
- The SN 29500 PDFs are licensed: never copy them into a repo.
- The numbers of every standard stay unchanged. `tests/test_legacy_paths_unchanged.py` and every golden suite must stay green.
- Existing backend failures: 14 pre-existing taxonomy failures (4004 pass / 41 skip on `e88c33e`). A task must not add failures.
- Frontend gates: `npm run test:unit` is green, `npx tsc --noEmit` is clean, and eslint is clean on touched files. React Compiler rules apply: no ref read or write during render, and no synchronous setState in an effect body.
- `Phase4Simulation.tsx` has uncommitted edits in the user's main checkout. Keep this plan's changes to it to the minimum in Task 8, with no refactors.
- User-facing text is plain and neutral (F7 D8). Colour marks only something that needs action.
- Mode keys (`package_type`, `ceramic_class`, `nominal_voltage_v`, `material`) and statuses (`split`, `needs_input`, `not_tabulated`, `no_type`, `no_split`) are exactly as written here.

## Review Focus

1. **A computed row stored before this feature** (its `modes_detail` has no `status`, or `modes` is empty) must still show a sensible status: `split` when it has tabulated modes, otherwise `not_tabulated`. Task 1 test `test_legacy_computed_row_without_status`.
2. **An invalid part-data mode value** (for example `ceramicClass: "X7R"`, a raw string feature 8 would never write, or `packageType: 3`) is ignored, so the row reads `needs_input`, never a crash. Task 1 test `test_invalid_part_data_mode_value_is_ignored`.
3. **A PUT of a key the row's type does not need** (for example `ceramic_class` on a resistor) returns 422 and writes nothing. Task 2 test `test_mode_input_for_a_key_the_type_does_not_need_is_422`.
4. **A run whose component was deleted since** re-weights with λ 0 for that component's modes, with no KeyError. Task 5 test `test_reweight_tolerates_a_deleted_component`.
5. **A re-split on a computed row with added modes** keeps the added modes, rescaled to the stored λ_op. Task 3 test `test_resplit_keeps_added_modes`.

---

### Task 1: The modes view, the effective mode input, and a non-blocking missing input (backend)

**Files:**
- Create: `app/models/failure_modes_view.py`
- Modify: `app/services/failure_modes_service.py` (add `DISCRIMINATORS`, `component_triple`, `effective_failure_mode`, `FailureModesService.view`; change `attach`)
- Test: `tests/test_modes_view.py` (new), `tests/test_modes_non_blocking.py` (new)

**Interfaces:**
- Produces:
  - `DISCRIMINATORS: tuple[str, ...] = ("package_type", "ceramic_class", "nominal_voltage_v", "material")`
  - `component_triple(request: dict) -> Optional[tuple[str, str, str]]`
  - `effective_failure_mode(request: dict, part_data: Optional[dict]) -> tuple[dict, dict]`: the mode input and `{key: source}`, where source is `"request"` or the part-data source (`"rule"`, `"ai"`, `"user"`). It fills only the key the triple requires.
  - `FailureModesService().view(comp: dict, *, environment: Optional[str], modes_norm: str) -> ModesView`. `comp` is a repo API dict with `id`, `name`, `valueModel`, `order`, `status`, `mappingConfirmed`, `request`, `breakdown`, `partData`, `addedModes`.
  - Models `ModeRow`, `ModeInputState`, `ModesView` (camelCase aliases, `populate_by_name=True`).

- [ ] **Step 1: Write the model file**

```python
# app/models/failure_modes_view.py
"""What the Failure-modes step shows for one row (feature 9, D2).

Derived on every read, never stored: a draft's modes come from its IEC 61709
type, its effective mode-only input and the document environment, and a
computed row's come from its stored breakdown. `lambda_mode` is None until the
row has a lambda_op.
"""
from __future__ import annotations

from typing import Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field

ModesStatus = Literal["split", "needs_input", "not_tabulated", "no_type", "no_split"]
ModeKey = Literal["package_type", "ceramic_class", "nominal_voltage_v", "material"]


class ModeRow(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    mode: str
    label: str
    percent: float
    lambda_mode: Optional[float] = Field(None, alias="lambdaMode")
    #: Added by the user (Add failure mode), not tabulated by the standard.
    added: bool = False


class ModeInputState(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    key: ModeKey
    value: Optional[Union[str, float]] = None
    #: "request" (stored on the row) or the part-data source: "rule" | "ai" | "user".
    source: Optional[str] = None


class ModesView(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    component_id: str = Field(..., alias="componentId")
    name: str
    value_model: Optional[str] = Field(None, alias="valueModel")
    order: int = 0
    computed: bool
    mapping_confirmed: bool = Field(False, alias="mappingConfirmed")
    status: ModesStatus
    lambda_op: Optional[float] = Field(None, alias="lambdaOp")
    modes: list[ModeRow] = Field(default_factory=list)
    mode_group: Optional[str] = Field(None, alias="modeGroup")
    mode_input: Optional[ModeInputState] = Field(None, alias="modeInput")
    reason: Optional[str] = None


class ModeInputBody(BaseModel):
    """PUT /components/{id}/mode-input (D5). value None clears the key."""
    model_config = ConfigDict(populate_by_name=True)

    key: ModeKey
    value: Optional[Union[str, float]] = None
```

- [ ] **Step 2: Write the failing view tests**

```python
# tests/test_modes_view.py
"""Feature 9, D2 / D6a: a row's modes from its type, before any lambda."""
from app.services.failure_modes_service import FailureModesService, effective_failure_mode

SVC = FailureModesService()
RES = {"component_class": "resistor", "technology": "metal_film", "subtype": "standard"}
CER = {"component_class": "capacitor", "technology": "ceramic", "subtype": "standard"}
ALU = {"component_class": "capacitor", "technology": "aluminium_electrolytic", "subtype": "non_solid"}
BAT = {"component_class": "energy_device", "technology": "battery", "subtype": "liion"}


def row(**kw):
    base = {"id": "c1", "name": "R1", "valueModel": "10k", "order": 0, "status": "draft",
            "mappingConfirmed": True, "request": {}, "breakdown": None, "partData": {},
            "addedModes": []}
    base.update(kw)
    return base


def view(comp, norm="IEC61709", env="E2"):
    return SVC.view(comp, environment=env, modes_norm=norm)


def test_draft_gets_its_shares_from_the_type_with_no_lambda():
    v = view(row(request={"component": RES}))
    assert v.status == "split" and not v.computed and v.lambda_op is None
    assert [(m.mode, m.percent, m.lambda_mode) for m in v.modes] == [
        ("open_circuit", 40.0, None), ("drift", 60.0, None)]
    assert v.mode_group


def test_a_missing_mode_input_is_needs_input_not_an_error():
    v = view(row(request={"component": CER}))
    assert v.status == "needs_input" and v.modes == []
    assert v.mode_input.key == "ceramic_class" and v.mode_input.value is None


def test_the_stored_mode_input_wins_over_part_data():
    v = view(row(request={"component": CER, "failure_mode": {"ceramic_class": "class1"}},
                 partData={"ceramicClass": {"value": "class2_3", "source": "rule"}}))
    assert v.status == "split" and v.mode_input.value == "class1"
    assert v.mode_input.source == "request"
    assert [m.percent for m in v.modes] == [70.0, 10.0, 20.0]


def test_part_data_fills_a_missing_mode_input_with_its_source():
    v = view(row(request={"component": CER},
                 partData={"ceramicClass": {"value": "class2_3", "source": "ai"}}))
    assert v.status == "split"
    assert (v.mode_input.value, v.mode_input.source) == ("class2_3", "ai")


def test_al_elco_nominal_voltage_comes_from_the_rated_voltage():
    fm, src = effective_failure_mode({"component": ALU},
                                     {"ratedVoltage": {"value": 25.0, "source": "rule"}})
    assert fm == {"nominal_voltage_v": 25.0} and src == {"nominal_voltage_v": "rule"}


def test_only_the_required_key_is_filled_from_part_data():
    fm, _ = effective_failure_mode({"component": CER},
                                   {"ratedVoltage": {"value": 50.0, "source": "rule"},
                                    "ceramicClass": {"value": "class1", "source": "rule"}})
    assert fm == {"ceramic_class": "class1"}


def test_invalid_part_data_mode_value_is_ignored():
    v = view(row(request={"component": CER},
                 partData={"ceramicClass": {"value": "X7R", "source": "ai"}}))
    assert v.status == "needs_input" and v.mode_input.value is None


def test_untabulated_type_and_no_type():
    assert view(row(request={"component": BAT})).status == "not_tabulated"
    assert view(row(request={"source_kind": "voltage"})).status == "no_type"


def test_custom_modes_norm_is_no_split():
    assert view(row(request={"component": RES}), norm="Custom").status == "no_split"


def test_computed_row_returns_its_stored_split_with_lambda():
    bd = {"lambda_op": 10.0, "modes": [
        {"mode": "open_circuit", "label": "Open circuit", "percent": 40.0, "lambda_mode": 4.0},
        {"mode": "drift", "label": "Drift", "percent": 60.0, "lambda_mode": 6.0}],
        "modes_detail": {"status": "computed", "mode_group": "a7_film"}}
    v = view(row(status="computed", request={"component": RES}, breakdown=bd))
    assert v.computed and v.status == "split" and v.lambda_op == 10.0
    assert [m.lambda_mode for m in v.modes] == [4.0, 6.0]


def test_legacy_computed_row_without_status():
    bd = {"lambda_op": 5.0, "modes": [
        {"mode": "open_circuit", "label": "Open circuit", "percent": 100.0, "lambda_mode": 5.0}],
        "modes_detail": {}}
    assert view(row(status="computed", request={"component": RES}, breakdown=bd)).status == "split"
    bd2 = {"lambda_op": 5.0, "modes": [], "modes_detail": {}}
    assert view(row(status="computed", request={"component": BAT}, breakdown=bd2)).status == "not_tabulated"


def test_added_modes_are_listed_on_a_draft_and_marked():
    added = [{"mode": "no_output", "label": "No output", "percent": 5.0}]
    v = view(row(request={"component": RES}, addedModes=added))
    assert [m.mode for m in v.modes] == ["open_circuit", "drift", "no_output"]
    assert v.modes[-1].added and v.modes[-1].lambda_mode is None


def test_computed_row_marks_its_added_modes():
    bd = {"lambda_op": 10.0, "modes": [
        {"mode": "open_circuit", "label": "Open circuit", "percent": 40.0, "lambda_mode": 4.0},
        {"mode": "no_output", "label": "No output", "percent": 5.0, "lambda_mode": 0.5}],
        "modes_detail": {"status": "computed"}}
    v = view(row(status="computed", request={"component": RES}, breakdown=bd,
                 addedModes=[{"mode": "no_output", "label": "No output", "percent": 5.0}]))
    assert [m.added for m in v.modes] == [False, True]
```

- [ ] **Step 3: Write the failing non-blocking test**

```python
# tests/test_modes_non_blocking.py
"""Feature 9, D4: a missing mode-only input never blocks lambda_op."""
import pytest

from app.engine.exceptions import MissingRequiredInput
from app.models.failure_rate import FailureRateRequest
from app.deps import get_failure_rate_service


def _req(**extra):
    body = {
        "base_norm": "Custom", "operating_norm": "IEC61709", "modes_norm": "IEC61709",
        "environment": "E2", "lambda_ref": 1.0,
        "component": {"component_class": "capacitor", "technology": "ceramic", "subtype": "standard"},
        "theta_op": {"method": "direct", "theta_op": 40.0},
        "voltage": {"u_op_over_u_rat": 0.5},
    }
    body.update(extra)
    return FailureRateRequest.model_validate(body)


def test_lambda_is_computed_and_the_split_waits_for_the_input():
    bd = get_failure_rate_service().calculate(_req()).breakdown
    assert bd.lambda_op > 0
    assert bd.modes == []
    assert bd.modes_detail["status"] == "needs_input"
    assert bd.modes_detail["input"] == "ceramic_class"
    assert any("Failure-modes step" in w for w in bd.warnings)


def test_with_the_input_the_split_is_unchanged():
    bd = get_failure_rate_service().calculate(_req(failure_mode={"ceramic_class": "class1"})).breakdown
    assert [m.percent for m in bd.modes] == [70.0, 10.0, 20.0]


def test_a_missing_environment_is_still_a_hard_error():
    with pytest.raises(MissingRequiredInput):
        get_failure_rate_service().calculate(_req(environment=None))
```

(If `_req()` fails validation because the Custom-base request needs another key, copy the missing key from `tests/test_legacy_paths_unchanged.py:42`, which computes a ceramic capacitor with `voltage.u_op_over_u_rat` and `failure_mode.ceramic_class`.)

- [ ] **Step 4: Run both test files; expect failures**

Run: `PYTHONPATH=. ../backend-reliability-standards/venv/Scripts/python -m pytest tests/test_modes_view.py tests/test_modes_non_blocking.py -q`
Expected: FAIL with `ImportError: cannot import name 'effective_failure_mode'`, and the non-blocking tests fail with `MissingRequiredInput`.

- [ ] **Step 5: Implement in `app/services/failure_modes_service.py`**

Add the imports and module-level helpers below the existing imports:

```python
from typing import Any, Optional

from app.engine.stages.modes.iec61709_failuremode import (
    compute_failure_modes, required_mode_input,
)
from app.models.failure_modes_view import ModeInputState, ModeRow, ModesView

#: The mode-only inputs (FailureModeInput). A missing one never blocks lambda_op (D4).
DISCRIMINATORS: tuple[str, ...] = ("package_type", "ceramic_class", "nominal_voltage_v", "material")

#: Where feature 8 keeps each one in partData (D6a). Nominal voltage is the rated voltage.
_PART_KEY = {"ceramic_class": "ceramicClass", "package_type": "packageType",
             "material": "material", "nominal_voltage_v": "ratedVoltage"}
_ALLOWED = {"ceramic_class": {"class1", "class2_3"}, "package_type": {"window", "fibre"},
            "material": {"si", "gaas"}}

_STATUS_FROM_DETAIL = {"computed": "split", "no_table": "not_tabulated",
                       "no_component": "no_type", "needs_input": "needs_input",
                       "no_modes_norm": "no_split"}


def component_triple(request: dict) -> Optional[tuple[str, str, str]]:
    """The IEC 61709 triple on a stored request, or None (a source, a direct lambda_op)."""
    c = (request or {}).get("component") or {}
    cc, tech, sub = c.get("component_class"), c.get("technology"), c.get("subtype")
    return (str(cc), str(tech), str(sub)) if cc and tech and sub else None


def effective_failure_mode(request: dict, part_data: Optional[dict]) -> tuple[dict, dict]:
    """The mode-only input in effect, and where each key came from (D6a).

    A value stored on the request wins. Only the ONE key the row's type requires
    is filled from part data, and only with a value the modes table accepts.
    """
    fm = {k: v for k, v in ((request or {}).get("failure_mode") or {}).items() if v is not None}
    sources = {k: "request" for k in fm}
    triple = component_triple(request)
    key = required_mode_input(*triple) if triple else None
    if key is None or key in fm:
        return fm, sources
    f = (part_data or {}).get(_PART_KEY[key])
    if not isinstance(f, dict):
        return fm, sources
    v = f.get("value")
    if key == "nominal_voltage_v":
        ok = isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0
    else:
        ok = isinstance(v, str) and v in _ALLOWED[key]
    if ok:
        fm[key] = float(v) if key == "nominal_voltage_v" else v
        sources[key] = str(f.get("source") or "rule")
    return fm, sources
```

Change the `norm(...)` call inside `attach` so a missing discriminator is non-fatal:

```python
        norm = self._NORMS[modes_norm]
        fm_in = req.failure_mode
        try:
            result = norm(
                component_class=comp.component_class,
                technology=comp.technology,
                subtype=comp.subtype,
                lambda_op=breakdown.lambda_op,
                environment=req.environment,
                package_type=fm_in.package_type if fm_in else None,
                ceramic_class=fm_in.ceramic_class if fm_in else None,
                nominal_voltage_v=fm_in.nominal_voltage_v if fm_in else None,
                material=fm_in.material if fm_in else None,
            )
        except MissingRequiredInput as exc:
            # Feature 9, D4: lambda_op does not use a mode-only input, so its
            # absence leaves the row visibly unsplit instead of blocking lambda.
            if exc.field_name not in DISCRIMINATORS:
                raise
            breakdown.modes = []
            breakdown.modes_detail = {
                "status": "needs_input", "input": exc.field_name,
                "modes_norm": modes_norm,
                "component": [comp.component_class, comp.technology, comp.subtype],
                "environment": req.environment, "reason": exc.reason,
            }
            breakdown.warnings.append(
                f"No failure-mode split yet: {exc.reason} λ_op is unaffected; "
                "set it on the Failure-modes step.")
            return
```

Update the module docstring's FAILURE POLICY: move the "required mode-only discriminator is missing" bullet under the non-fatal outcomes as `needs_input`.

Add the method to `FailureModesService`:

```python
    def view(self, comp: dict[str, Any], *, environment: Optional[str],
             modes_norm: str) -> ModesView:
        """One row's modes for the Failure-modes step (feature 9, D2)."""
        request = comp.get("request") or {}
        computed = comp.get("status") == "computed" and bool(comp.get("breakdown"))
        added_rows = [m for m in (comp.get("addedModes") or []) if m.get("mode")]
        added_keys = {str(m["mode"]) for m in added_rows}
        head = dict(component_id=str(comp.get("id", "")), name=comp.get("name") or "",
                    value_model=comp.get("valueModel"), order=int(comp.get("order") or 0),
                    computed=computed, mapping_confirmed=bool(comp.get("mappingConfirmed")))
        triple = component_triple(request)
        fm, sources = effective_failure_mode(request, comp.get("partData"))
        key = required_mode_input(*triple) if triple else None
        mode_input = (ModeInputState(key=key, value=fm.get(key), source=sources.get(key))
                      if key else None)

        if modes_norm in self._NO_SPLIT_NORMS or not self.supports(modes_norm):
            bd = comp.get("breakdown") or {}
            return ModesView(**head, status="no_split",
                             lambda_op=float(bd["lambda_op"]) if computed else None,
                             reason="this document's modes standard performs no split")

        if computed:
            bd = comp["breakdown"]
            detail = bd.get("modes_detail") or {}
            rows = [ModeRow(mode=str(m["mode"]), label=str(m.get("label") or m["mode"]),
                            percent=float(m.get("percent") or 0.0),
                            lambda_mode=float(m.get("lambda_mode") or 0.0),
                            added=str(m["mode"]) in added_keys)
                    for m in (bd.get("modes") or [])]
            tabulated = [r for r in rows if not r.added]
            status = _STATUS_FROM_DETAIL.get(detail.get("status"),
                                             "split" if tabulated else "not_tabulated")
            return ModesView(**head, status=status, lambda_op=float(bd.get("lambda_op") or 0.0),
                             modes=rows, mode_group=detail.get("mode_group"),
                             mode_input=mode_input, reason=detail.get("reason"))

        extra = [ModeRow(mode=str(m["mode"]), label=str(m.get("label") or m["mode"]),
                         percent=float(m.get("percent") or 0.0), lambda_mode=None, added=True)
                 for m in added_rows]
        if triple is None:
            return ModesView(**head, status="no_type", modes=extra,
                             reason="a split is selected by the component type; this row has none")
        if environment is None:
            return ModesView(**head, status="no_split", modes=extra,
                             reason="the document has no environment (IEC 61709 Table 1)")
        try:
            res = compute_failure_modes(
                component_class=triple[0], technology=triple[1], subtype=triple[2],
                lambda_op=0.0, environment=environment,
                **{k: fm.get(k) for k in DISCRIMINATORS})
        except MissingRequiredInput as exc:
            if exc.field_name not in DISCRIMINATORS:
                raise
            return ModesView(**head, status="needs_input", modes=extra,
                             mode_input=mode_input, reason=exc.reason)
        rows = [ModeRow(mode=m.mode, label=m.label, percent=m.percent, lambda_mode=None)
                for m in res.modes]
        have = {r.mode for r in rows}
        return ModesView(**head, status="split" if res.modes else "not_tabulated",
                         modes=rows + [a for a in extra if a.mode not in have],
                         mode_group=res.detail.get("mode_group"), mode_input=mode_input,
                         reason=res.detail.get("reason"))
```

- [ ] **Step 6: Run the two new files; expect a pass**

Run: `PYTHONPATH=. ../backend-reliability-standards/venv/Scripts/python -m pytest tests/test_modes_view.py tests/test_modes_non_blocking.py -q`
Expected: all pass.

- [ ] **Step 7: Run the whole suite; expect only the 14 pre-existing failures**

Run: `PYTHONPATH=. ../backend-reliability-standards/venv/Scripts/python -m pytest -q -x --deselect nothing 2>&1 | tail -5` (then without `-x`)
Expected: the same 14 pre-existing taxonomy failures and nothing new. If a test asserted the old 422 for a missing mode input, update it to the D4 behaviour and name it in the report.

- [ ] **Step 8: Commit**

```bash
git add app/models/failure_modes_view.py app/services/failure_modes_service.py tests/test_modes_view.py tests/test_modes_non_blocking.py
git commit -m "Derive each row's failure modes from its type; a missing mode input no longer blocks λ"
```

---

### Task 2: The failure-modes endpoints (backend)

**Files:**
- Create: `app/api/v1/failure_modes.py`
- Modify: `app/main.py` (`include_router` next to `fmeda_sheet`)
- Test: `tests/test_failure_modes_api.py` (new)

**Interfaces:**
- Consumes (from Task 1): `FailureModesService.view`, `effective_failure_mode`, `component_triple`, `DISCRIMINATORS`, `ModeInputBody`, `ModesView`; `required_mode_input` from the modes module.
- Produces (Step 4 of this task): `FailureModesService.resplit(breakdown, failure_mode, *, environment, modes_norm, component, added) -> dict` and the module-level `merge_added(modes, added, lambda_op) -> list[dict]`, which Task 3 reuses.
- Produces:
  - `GET /api/v1/reliability-standards/{document_id}/failure-modes` → `list[ModesView]` (by alias), in `order`.
  - `PUT /api/v1/components/{component_id}/mode-input`, body `ModeInputBody` → the updated `ModesView`.

- [ ] **Step 1: Write the failing API tests**

Model the fixtures on `tests/test_fmeda_sheet_api.py:110-194`: `_local_mongo`, `mongo_url`, `client` with `verify_supabase_token` and `get_db` overridden. Use `TEST_DB = "slikworks_failure_modes_test"`. Seed one document (`modesNorm: "IEC61709"`, `environment: "E2"`, `baseNorm: "Custom"`, `operatingNorm: "IEC61709"`, `projectId`) and four components:
- `R1`: draft metal-film resistor;
- `C1`: draft ceramic capacitor with no mode input;
- `C2`: computed ceramic capacitor, `failure_mode.ceramic_class: "class1"`, breakdown λ_op 10 with the 70/10/20 split, `modes_detail.status "computed"`;
- `C3`: computed ceramic capacitor, λ_op 10, `modes: []`, `modes_detail.status "needs_input"`, with `addedModes: [{"mode": "no_output", "label": "No output", "percent": 5.0}]` and the same mode in `breakdown.modes` with `lambda_mode: 0.5`.

```python
def test_list_returns_every_row_in_order_with_its_status(client):
    r = client.get(f"/api/v1/reliability-standards/{DOC_ID}/failure-modes")
    assert r.status_code == 200, r.text
    got = {v["name"]: v for v in r.json()}
    assert [v["name"] for v in r.json()] == ["R1", "C1", "C2", "C3"]
    assert got["R1"]["status"] == "split" and got["R1"]["modes"][0]["lambdaMode"] is None
    assert got["C1"]["status"] == "needs_input" and got["C1"]["modeInput"]["key"] == "ceramic_class"
    assert got["C2"]["lambdaOp"] == 10.0


def test_list_404s_on_an_unknown_document(client):
    assert client.get("/api/v1/reliability-standards/6a1f0d50deffe78f6ae2adff/failure-modes").status_code == 404


def test_setting_a_drafts_mode_input_keeps_it_a_draft(client):
    r = client.put(f"/api/v1/components/{C1_ID}/mode-input", json={"key": "ceramic_class", "value": "class2_3"})
    assert r.status_code == 200, r.text
    v = r.json()
    assert v["status"] == "split" and not v["computed"]
    assert v["modeInput"] == {"key": "ceramic_class", "value": "class2_3", "source": "request"}
    stored = _get(C1_ID)                      # read straight from Mongo
    assert stored["status"] == "draft" and stored["request"]["failure_mode"]["ceramic_class"] == "class2_3"
    assert stored["partData"]["ceramicClass"]["source"] == "user"


def test_setting_a_computed_rows_mode_input_resplits_its_lambda_in_place(client):
    r = client.put(f"/api/v1/components/{C3_ID}/mode-input", json={"key": "ceramic_class", "value": "class1"})
    assert r.status_code == 200, r.text
    v = r.json()
    assert v["computed"] and v["status"] == "split" and v["lambdaOp"] == 10.0
    assert [(m["mode"], m["lambdaMode"]) for m in v["modes"]] == [
        ("short_circuit", 7.0), ("open_circuit", 1.0), ("drift", 2.0), ("no_output", 0.5)]
    stored = _get(C3_ID)
    assert stored["status"] == "computed" and stored["breakdown"]["lambda_op"] == 10.0
    assert stored["breakdown"]["modes_detail"]["status"] == "computed"
    assert not any("Failure-modes step" in w for w in stored["breakdown"].get("warnings", []))


def test_clearing_a_mode_input_with_null(client):
    r = client.put(f"/api/v1/components/{C1_ID}/mode-input", json={"key": "ceramic_class", "value": None})
    assert r.status_code == 200 and r.json()["status"] == "needs_input"


def test_mode_input_for_a_key_the_type_does_not_need_is_422(client):
    before = _get(R1_ID)
    r = client.put(f"/api/v1/components/{R1_ID}/mode-input", json={"key": "ceramic_class", "value": "class1"})
    assert r.status_code == 422
    assert _get(R1_ID)["request"] == before["request"]


def test_mode_input_value_outside_the_table_is_422(client):
    assert client.put(f"/api/v1/components/{C1_ID}/mode-input",
                      json={"key": "ceramic_class", "value": "X7R"}).status_code == 422
```

- [ ] **Step 2: Run the tests; expect a 404 or an import failure**

Run: `PYTHONPATH=. ../backend-reliability-standards/venv/Scripts/python -m pytest tests/test_failure_modes_api.py -q`

- [ ] **Step 3: Implement `app/api/v1/failure_modes.py`**

```python
# app/api/v1/failure_modes.py
"""Feature 9: each row's failure modes, before and after lambda (D3, D5)."""
from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException

from app.deps import get_db, verify_supabase_token
from app.engine.stages.modes.iec61709_failuremode import required_mode_input
from app.models.failure_modes_view import ModeInputBody, ModesView
from app.models.part_data import apply_user_patch
from app.repositories.reliability_component_repo import ReliabilityComponentRepo
from app.repositories.reliability_document_repo import ReliabilityDocumentRepo
from app.services.failure_modes_service import FailureModesService, component_triple

router = APIRouter()
_SVC = FailureModesService()
_PART_KEY = {"ceramic_class": "ceramicClass", "package_type": "packageType", "material": "material"}
_ALLOWED = {"ceramic_class": {"class1", "class2_3"}, "package_type": {"window", "fibre"},
            "material": {"si", "gaas"}}


async def _doc(db, document_id: str) -> dict[str, Any]:
    doc = await ReliabilityDocumentRepo(db).get(document_id)
    if doc is None:
        raise HTTPException(404, f"reliability standards document {document_id} not found")
    return doc


@router.get("/reliability-standards/{document_id}/failure-modes")
async def list_failure_modes(document_id: str,
                             user: Annotated[dict, Depends(verify_supabase_token)],
                             db=Depends(get_db)) -> list[dict[str, Any]]:
    doc = await _doc(db, document_id)
    rows = await ReliabilityComponentRepo(db).list_by_document(document_id)
    return [_SVC.view(c, environment=doc.get("environment"),
                      modes_norm=doc.get("modesNorm", "Custom")).model_dump(by_alias=True)
            for c in rows]


@router.put("/components/{component_id}/mode-input")
async def set_mode_input(component_id: str, body: ModeInputBody,
                         user: Annotated[dict, Depends(verify_supabase_token)],
                         db=Depends(get_db)) -> dict[str, Any]:
    repo = ReliabilityComponentRepo(db)
    comp = await repo.get(component_id)
    if comp is None:
        raise HTTPException(404, "Component not found")
    doc = await _doc(db, str(comp["documentId"]))
    request = dict(comp.get("request") or {})
    triple = component_triple(request)
    needed = required_mode_input(*triple) if triple else None
    if needed != body.key:
        raise HTTPException(422, f"this component's type does not use {body.key!r}"
                                 + (f"; it needs {needed!r}" if needed else ""))
    v = body.value
    if v is not None:
        ok = (isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0
              if body.key == "nominal_voltage_v" else v in _ALLOWED[body.key])
        if not ok:
            raise HTTPException(422, f"{v!r} is not a valid {body.key}")
    fm = {k: x for k, x in (request.get("failure_mode") or {}).items() if x is not None}
    if v is None:
        fm.pop(body.key, None)
    else:
        fm[body.key] = float(v) if body.key == "nominal_voltage_v" else v
    request["failure_mode"] = fm or None

    part_data = None
    pk = _PART_KEY.get(body.key)
    if pk is not None:
        part_data = apply_user_patch(comp.get("partData"), {pk: None if v is None else {"value": v}})

    if comp.get("status") == "computed" and comp.get("breakdown"):
        breakdown = _SVC.resplit(comp["breakdown"], fm, environment=doc.get("environment"),
                                 modes_norm=doc.get("modesNorm", "Custom"),
                                 component=triple, added=comp.get("addedModes") or [])
        updated = await repo.update(component_id, request=request, breakdown=breakdown,
                                    part_data=part_data)
    else:
        updated = await repo.update(component_id, request=request, part_data=part_data)
    return _SVC.view(updated, environment=doc.get("environment"),
                     modes_norm=doc.get("modesNorm", "Custom")).model_dump(by_alias=True)
```

Check `apply_user_patch`'s real signature in `app/models/part_data.py` before using it; feature 8's PATCH passes `{key: {...} | None}`. Match that exact shape. If passing `request=` to `repo.update` without `breakdown` leaves the breakdown untouched (repo docstring: "omit it to leave it untouched"), the draft path is correct as written.

The repo must return the envelope's added modes for the view and the re-split. In `app/repositories/reliability_component_repo.py` `_to_api`, add `"addedModes": doc.get("addedModes") or [],` next to `"partData"`. Task 3 adds the write side.

Mount it in `app/main.py`, next to `fmeda_sheet`:

```python
from app.api.v1 import failure_modes
app.include_router(failure_modes.router, prefix="/api/v1", tags=["reliability-standards"])
```

- [ ] **Step 4: Implement `FailureModesService.resplit` (spec D5)** in `app/services/failure_modes_service.py`

```python
    def resplit(self, breakdown: dict[str, Any], failure_mode: dict[str, Any], *,
                environment: Optional[str], modes_norm: str,
                component: Optional[tuple[str, str, str]],
                added: list[dict[str, Any]]) -> dict[str, Any]:
        """Re-split a computed row's STORED lambda_op after its mode input changed
        (D5). No operating recompute. Added modes are kept, rescaled."""
        out = dict(breakdown)
        lam = float(out.get("lambda_op") or 0.0)
        warnings = [w for w in (out.get("warnings") or []) if "Failure-modes step" not in w]
        modes: list[dict[str, Any]] = []
        detail: dict[str, Any] = dict(out.get("modes_detail") or {})
        if component is not None and self.supports(modes_norm) and modes_norm not in self._NO_SPLIT_NORMS:
            try:
                res = compute_failure_modes(
                    component_class=component[0], technology=component[1], subtype=component[2],
                    lambda_op=lam, environment=environment,
                    **{k: failure_mode.get(k) for k in DISCRIMINATORS})
                modes = [{"mode": m.mode, "label": m.label, "percent": m.percent,
                          "lambda_mode": m.lambda_mode} for m in res.modes]
                detail = {**res.detail, "modes_norm": modes_norm}
            except MissingRequiredInput as exc:
                if exc.field_name not in DISCRIMINATORS:
                    raise
                detail = {"status": "needs_input", "input": exc.field_name,
                          "modes_norm": modes_norm, "reason": exc.reason}
                warnings.append(f"No failure-mode split yet: {exc.reason} λ_op is unaffected; "
                                "set it on the Failure-modes step.")
        out["modes"] = merge_added(modes, added, lam)
        out["modes_detail"] = detail
        out["warnings"] = warnings
        return out
```

Add the module-level helper that Task 3 also uses:

```python
def merge_added(modes: list[dict[str, Any]], added: list[dict[str, Any]],
                lambda_op: float) -> list[dict[str, Any]]:
    """Append the user's added modes, rescaled to lambda_op, skipping any mode
    key the split already has (D7)."""
    have = {str(m.get("mode")) for m in modes}
    out = list(modes)
    for a in added or []:
        key = str(a.get("mode") or "")
        if not key or key in have:
            continue
        pct = float(a.get("percent") or 0.0)
        out.append({**a, "lambda_mode": lambda_op * pct / 100.0})
        have.add(key)
    return out
```

- [ ] **Step 5: Run the API tests; expect a pass**

Run: `PYTHONPATH=. ../backend-reliability-standards/venv/Scripts/python -m pytest tests/test_failure_modes_api.py tests/test_modes_view.py -q`

- [ ] **Step 6: Commit**

```bash
git add app/api/v1/failure_modes.py app/main.py app/services/failure_modes_service.py app/repositories/reliability_component_repo.py tests/test_failure_modes_api.py
git commit -m "List every row's failure modes and set a mode input without recomputing λ"
```

---

### Task 3: Added modes survive a recompute (backend, D7)

**Files:**
- Modify: `app/models/reliability_component.py` (`Component.added_modes`)
- Modify: `app/repositories/reliability_component_repo.py` (`_to_api`, `create`, `create_many`, `update` gain `addedModes` / `added_modes`)
- Modify: `app/services/reliability_component_service.py` (the compute path in `update_component` merges `addedModes`, the compute paths fill the mode input from part data per D6a, and `create_computed_component_verbatim` copies `addedModes`)
- Modify: `app/api/v1/fmeda_sheet.py` (`add_failure_mode` also appends to `addedModes`)
- Test: `tests/test_added_modes.py` (new)

**Interfaces:**
- Consumes: `merge_added`, `effective_failure_mode` (Tasks 1 and 2).
- Produces: `Component.added_modes: list[dict]` (alias `addedModes`, default `[]`). `repo.update(..., added_modes: Optional[list] = None)`, where None leaves it untouched.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_added_modes.py
"""Feature 9, D7: a mode the user added survives every recompute."""
# Fixtures as in tests/test_failure_modes_api.py (own TEST_DB "slikworks_added_modes_test").
# Seed a Custom-base / IEC61709 document (E2) with ONE computed metal-film
# resistor R1 whose request is complete (copy the resistor request used in
# tests/test_legacy_paths_unchanged.py) and one system effect.

def test_add_failure_mode_records_it_on_the_envelope(client):
    r = client.post(f"/api/v1/reliability-standards/{DOC_ID}/components/{R1_ID}/failure-modes",
                    json={"name": "No output", "distributionPct": 5.0})
    assert r.status_code == 200, r.text
    assert [m["mode"] for m in _get(R1_ID)["addedModes"]] == ["No output"]


def test_a_recompute_keeps_the_added_mode_rescaled(client):
    comp = client.get(f"/api/v1/components/{R1_ID}").json()
    req = dict(comp["request"])
    req["theta_op"] = {"method": "direct", "theta_op": 85.0}       # a hotter part -> new lambda
    r = client.patch(f"/api/v1/components/{R1_ID}", json={"request": req})
    assert r.status_code == 200, r.text
    bd = _get(R1_ID)["breakdown"]
    added = [m for m in bd["modes"] if m["mode"] == "No output"]
    assert len(added) == 1
    assert added[0]["lambda_mode"] == pytest.approx(bd["lambda_op"] * 0.05)


def test_a_draft_edit_does_not_drop_added_modes(client):
    r = client.patch(f"/api/v1/components/{R1_ID}", json={"draftRequest": {"theta_op": None}})
    assert r.status_code == 200, r.text
    assert [m["mode"] for m in _get(R1_ID)["addedModes"]] == ["No output"]


def test_resplit_keeps_added_modes():
    from app.services.failure_modes_service import FailureModesService
    bd = {"lambda_op": 10.0, "modes": [], "modes_detail": {"status": "needs_input"}, "warnings": []}
    out = FailureModesService().resplit(
        bd, {"ceramic_class": "class1"}, environment="E2", modes_norm="IEC61709",
        component=("capacitor", "ceramic", "standard"),
        added=[{"mode": "no_output", "label": "No output", "percent": 5.0}])
    assert [(m["mode"], m["lambda_mode"]) for m in out["modes"]][-1] == ("no_output", 0.5)


def test_compute_fills_the_mode_input_from_part_data(client):
    """D6a: a BOM's ceramic class (partData only) is used when the Acceleration
    step computes, so the row gets its split without anyone re-entering it."""
    # seed a draft ceramic capacitor C9 with a complete operating request, no
    # failure_mode, and partData.ceramicClass {value: class2_3, source: rule}
    r = client.patch(f"/api/v1/components/{C9_ID}", json={"request": C9_REQUEST})
    assert r.status_code == 200, r.text
    assert [m["percent"] for m in _get(C9_ID)["breakdown"]["modes"]] == [90.0, 10.0]
```

(Check the IEC 61709 A.6 `class2_3` percentages with `tabulated_modes(..., ceramic_class="class2_3")` before fixing the expected list, and adjust it if it differs.)

- [ ] **Step 2: Run the tests; expect failures**

- [ ] **Step 3: Implement**

1. **`Component` model:**
   ```python
   #: Modes the user added (Add failure mode), kept off the breakdown so a
   #: recompute or a draft edit never drops them (feature 9, D7).
   added_modes: list[dict[str, Any]] = Field(default_factory=list, alias="addedModes")
   ```
2. **Repo** (`_to_api` already returns `addedModes`, from Task 2):
   - `create()` gains `added_modes: Optional[list] = None`, stored as `"addedModes": added_modes or []`; `create_many` reads `d.get("added_modes") or []`.
   - `update()` gains `added_modes: Optional[list[dict[str, Any]]] = None` with `if added_modes is not None: set_fields["addedModes"] = added_modes`.
3. **Service `update_component`, request path** (`reliability_component_service.py` near line 1143):
   - Before `self._calculator.calculate(request)`, fill a missing mode input from part data:
     ```python
     fm, _src = effective_failure_mode(request.model_dump(mode="json"), existing.get("partData") if existing else None)
     if fm:
         request = FailureRateRequest.model_validate({**request.model_dump(), "failure_mode": fm})
     ```
   - After computing:
     ```python
     bd = response.breakdown.model_dump(mode="json")
     bd["modes"] = merge_added(bd["modes"], (existing or {}).get("addedModes") or [], bd["lambda_op"])
     ```
     Pass `breakdown=bd`.
   - Apply the same part-data fill in `create_component` (line ~251). A new row has no `addedModes`, so no merge is needed there.
4. **`create_computed_component_verbatim`:** pass `added_modes=source.get("addedModes") or []`.
5. **`add_failure_mode`** (`fmeda_sheet.py` ~line 607): after building `new_mode`, persist it on both fields:
   ```python
   added = list(comp.get("addedModes") or []) + [{k: new_mode[k] for k in ("mode", "label", "percent", "description", "custom")}]
   await ReliabilityComponentRepo(db).update(component_id, breakdown=breakdown, added_modes=added)
   ```

- [ ] **Step 4: Run the new tests, `tests/test_fmeda_sheet_api.py` and `tests/test_import_from_analysis.py`; expect a pass**

- [ ] **Step 5: Run the full suite; expect only the 14 pre-existing failures**

- [ ] **Step 6: Commit**

```bash
git add app/models/reliability_component.py app/repositories/reliability_component_repo.py app/services/reliability_component_service.py app/api/v1/fmeda_sheet.py tests/test_added_modes.py
git commit -m "Keep added failure modes across recomputes and fill the mode input from part data"
```

---

### Task 4: The fault plan runs on drafts' modes (backend, D9)

**Files:**
- Modify: `app/models/fault_simulation.py` (`FaultPlan.pending_modes`)
- Modify: `app/api/v1/fault_simulation.py` (`build_plan`, `start_simulation` hand the planner "effective" components)
- Create: `app/services/effective_components.py`
- Test: `tests/test_fault_plan_drafts.py` (new)

**Interfaces:**
- Consumes: `FailureModesService.view` (Task 1).
- Produces:
  - `effective_components(components: list[dict], *, environment, modes_norm) -> tuple[list[dict], int]`: a computed row passes through unchanged; a draft with a `split` view gets `breakdown = {"lambda_op": 0.0, "modes": [{mode, label, percent, lambda_mode: 0.0}], "modes_detail": {"mode_group": ..., "status": "computed"}}`. The int is the count of distinct (component, mode) pairs taken from drafts.
  - `FaultPlan.pending_modes: int` (alias `pendingModes`, default 0).

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_fault_plan_drafts.py
from app.services.effective_components import effective_components
from app.services.fault_plan_service import FaultPlanService

RES = {"component_class": "resistor", "technology": "metal_film", "subtype": "standard"}
NET = "* t\nV1 in 0 5\nR1 in out 1k\nR2 out 0 1k\n.tran 0 1m 0 1u\n.end\n"


def test_a_confirmed_draft_is_planned_from_its_type_with_zero_lambda():
    comps = [{"id": "c1", "name": "R1", "status": "draft", "mappingConfirmed": True,
              "request": {"component": RES}, "breakdown": None, "partData": {}, "addedModes": []}]
    eff, pending = effective_components(comps, environment="E2", modes_norm="IEC61709")
    assert pending == 2
    plan = FaultPlanService().build(document_id="d", components=eff, netlist_text=NET,
                                    netlist_import_id="n", supply_net=None, require_confirmed=True)
    assert {f.mode for f in plan.faults} >= {"open_circuit"}
    assert all(f.lambda_mode == 0.0 for f in plan.faults)


def test_a_draft_needing_input_stays_unplanned():
    CER = {"component_class": "capacitor", "technology": "ceramic", "subtype": "standard"}
    comps = [{"id": "c1", "name": "C1", "status": "draft", "mappingConfirmed": True,
              "request": {"component": CER}, "breakdown": None, "partData": {}, "addedModes": []}]
    eff, pending = effective_components(comps, environment="E2", modes_norm="IEC61709")
    assert pending == 0 and not eff[0].get("breakdown")


def test_computed_rows_pass_through_untouched():
    c = {"id": "c1", "name": "R1", "status": "computed", "breakdown": {"lambda_op": 3.0, "modes": []}}
    eff, pending = effective_components([c], environment="E2", modes_norm="IEC61709")
    assert eff[0] is c and pending == 0
```

Check `FaultPlanService.build`'s exact keyword names in `fault_plan_service.py:100` and match them.

- [ ] **Step 2: Run; expect an ImportError**

- [ ] **Step 3: Implement `app/services/effective_components.py`**

```python
"""Feature 9, D9: components as the fault planner should see them.

A draft has no breakdown, so its modes come from its type (FailureModesService
.view) with lambda 0 -- detection does not use lambda, and coverage is
re-weighted when a run is read (D10). The planner itself stays pure and unchanged.
"""
from __future__ import annotations

from typing import Any, Optional

from app.services.failure_modes_service import FailureModesService

_SVC = FailureModesService()


def effective_components(components: list[dict[str, Any]], *, environment: Optional[str],
                         modes_norm: str) -> tuple[list[dict[str, Any]], int]:
    out: list[dict[str, Any]] = []
    pending = 0
    for c in components:
        if c.get("status") == "computed" and c.get("breakdown"):
            out.append(c)
            continue
        v = _SVC.view(c, environment=environment, modes_norm=modes_norm)
        if not v.modes or v.status not in ("split", "not_tabulated"):
            out.append(c)
            continue
        pending += len({m.mode for m in v.modes})
        out.append({**c, "breakdown": {
            "lambda_op": 0.0,
            "modes": [{"mode": m.mode, "label": m.label, "percent": m.percent,
                       "lambda_mode": 0.0} for m in v.modes],
            "modes_detail": {"status": "computed", "mode_group": v.mode_group or "",
                             "lambda_pending": True},
        }})
    return out, pending
```

In `app/api/v1/fault_simulation.py`, in both `build_plan` and `start_simulation`, replace the planner's `components=` argument:

```python
    components, pending = effective_components(
        await ReliabilityComponentRepo(db).list_by_document(document_id),
        environment=_doc.get("environment"), modes_norm=_doc.get("modesNorm", "Custom"))
    plan = _PLANNER.build(..., components=components, ...)
    plan.pending_modes = pending
```

Add to `FaultPlan`:

```python
    #: Distinct (component, mode) pairs planned from a draft's type, whose lambda
    #: is not known yet (feature 9, D9). Their faults carry lambda 0 until then.
    pending_modes: int = Field(0, alias="pendingModes")
```

- [ ] **Step 4: Run the new tests plus `tests/test_fault_plan.py`, `tests/test_fault_simulation_api.py` and `tests/test_fault_simulation.py`; expect a pass**

- [ ] **Step 5: Commit**

```bash
git add app/services/effective_components.py app/api/v1/fault_simulation.py app/models/fault_simulation.py tests/test_fault_plan_drafts.py
git commit -m "Plan fault injection from a draft's type so simulation can run before λ"
```

---

### Task 5: Coverage re-weighted when a run is read (backend, D10)

**Files:**
- Create: `app/services/coverage_service.py`
- Modify: `app/api/v1/fault_simulation.py` (`get_simulation`, `list_simulations`)
- Modify: `app/repositories/fault_run_repo.py` (a list variant that keeps `runs` and `excluded` for re-weighting, or re-weight per run with `get`)
- Test: `tests/test_coverage_reweight.py` (new)

**Interfaces:**
- Produces: `reweight(run: dict, components: list[dict]) -> dict`. It returns a copy of the run with `totalLambda`, `detectedLambda`, `excludedLambda`, `coverage` and `pendingModes` recomputed from the components' current λ. Matching is by (designator lower-cased, mode), as `fmeda_sheet_service` does (`fmeda_sheet_service.py:257-275`), and each pair is counted once, as `_tally` does. The stored numbers stay as they are in the database.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_coverage_reweight.py
import pytest
from app.services.coverage_service import reweight

COMPS = [{"name": "R1", "status": "computed", "breakdown": {"lambda_op": 10.0, "modes": [
            {"mode": "open_circuit", "percent": 40.0, "lambda_mode": 4.0},
            {"mode": "drift", "percent": 60.0, "lambda_mode": 6.0}]}},
         {"name": "D1", "status": "computed", "breakdown": {"lambda_op": 2.0, "modes": [
            {"mode": "no_display", "percent": 100.0, "lambda_mode": 2.0}]}}]
RUN = {"runs": [
          {"designator": "R1", "mode": "open_circuit", "pin": 1, "detected": True, "status": "ok", "lambdaMode": 0.0},
          {"designator": "R1", "mode": "open_circuit", "pin": 2, "detected": False, "status": "ok", "lambdaMode": 0.0},
          {"designator": "R1", "mode": "drift", "detected": False, "status": "ok", "lambdaMode": 0.0}],
       "excluded": [{"componentId": "d", "designator": "D1", "mode": "no_display", "lambdaMode": 0.0}],
       "totalLambda": 0.0, "detectedLambda": 0.0, "excludedLambda": 0.0}


def test_a_run_made_before_lambda_gets_coverage_once_lambda_exists():
    out = reweight(RUN, COMPS)
    assert out["totalLambda"] == pytest.approx(12.0)
    assert out["detectedLambda"] == pytest.approx(4.0)       # open circuit credited once
    assert out["excludedLambda"] == pytest.approx(2.0)
    assert out["coverage"] == pytest.approx(4.0 / 12.0)
    assert out["pendingModes"] == 0


def test_a_draft_component_counts_as_pending():
    comps = [{"name": "R1", "status": "draft", "breakdown": None}] + COMPS[1:]
    out = reweight(RUN, comps)
    assert out["pendingModes"] == 2 and out["detectedLambda"] == 0.0


def test_reweight_tolerates_a_deleted_component():
    out = reweight(RUN, COMPS[1:])
    assert out["pendingModes"] == 2 and out["totalLambda"] == pytest.approx(2.0)


def test_a_failed_fault_run_is_never_credited():
    run = {**RUN, "runs": [{**RUN["runs"][0], "status": "failed"}]}
    assert reweight(run, COMPS)["detectedLambda"] == 0.0
```

- [ ] **Step 2: Run; expect an ImportError**

- [ ] **Step 3: Implement `app/services/coverage_service.py`**

```python
"""Feature 9, D10: a run's coverage weighed by the rows' CURRENT lambda.

Detection verdicts do not depend on lambda, so a campaign run before the
Acceleration step still has valid verdicts; only the weights were unknown.
Each (designator, mode) pair counts once, as FaultSimulationService._tally does.
"""
from __future__ import annotations

from typing import Any


def _lambda_index(components: list[dict[str, Any]]) -> dict[tuple[str, str], float]:
    idx: dict[tuple[str, str], float] = {}
    for c in components:
        bd = c.get("breakdown") or {}
        if c.get("status") != "computed" or not bd:
            continue
        for m in bd.get("modes") or []:
            idx[((c.get("name") or "").strip().lower(), str(m.get("mode")))] = float(m.get("lambda_mode") or 0.0)
    return idx


def reweight(run: dict[str, Any], components: list[dict[str, Any]]) -> dict[str, Any]:
    idx = _lambda_index(components)
    detected: dict[tuple[str, str], bool] = {}
    for r in run.get("runs") or []:
        key = (str(r.get("designator", "")).strip().lower(), str(r.get("mode", "")))
        ok = r.get("status", "ok") == "ok"
        detected[key] = detected.get(key, False) or (ok and bool(r.get("detected")))
    excluded = {(str(e.get("designator", "")).strip().lower(), str(e.get("mode", "")))
                for e in run.get("excluded") or []}
    pairs = set(detected) | excluded
    pending = sum(1 for k in pairs if k not in idx)
    det = sum(idx.get(k, 0.0) for k, d in detected.items() if d)
    exc = sum(idx.get(k, 0.0) for k in excluded - set(detected))
    total = sum(idx.get(k, 0.0) for k in pairs)
    out = dict(run)
    out.update(totalLambda=round(total, 12), detectedLambda=round(det, 12),
               excludedLambda=round(exc, 12), coverage=(det / total) if total else 0.0,
               pendingModes=pending)
    return out
```

In `get_simulation`, load the run's document components and return `reweight(run, components)`. In `list_simulations`, re-weight each summary: fetch each run with `FaultRunRepo(db).get(id)` (few runs per document), re-weight it, and return only the summary fields the list returned before plus `coverage`, `totalLambda`, `detectedLambda` and `pendingModes`. Never return `runs` / `excluded` / `goldenMeasures` in the list.

- [ ] **Step 4: Run the new tests plus `tests/test_fault_simulation_api.py`; expect a pass** (update an assertion there only if it compared the list's stored coverage, and name it in the report)

- [ ] **Step 5: Commit**

```bash
git add app/services/coverage_service.py app/api/v1/fault_simulation.py app/repositories/fault_run_repo.py tests/test_coverage_reweight.py
git commit -m "Weigh a run's coverage by the current λ when it is read"
```

---

### Task 6: Frontend types, API and the pure modes helpers

**Files:**
- Modify: `types/reliabilityStandards.ts` (`ModesStatus`, `ModeRow`, `ModeInputState`, `ModesView`; `ReliabilityComponent.addedModes?`)
- Modify: `types/faultSimulation.ts` (`FaultPlan.pendingModes?: number`, `SimulationRun.pendingModes?: number`)
- Modify: `lib/api/reliabilityStandards.ts` (`getFailureModes`, `setModeInput`, added to the exported object)
- Create: `lib/modes/view.ts`, `lib/modes/phases.ts`
- Test: `lib/modes/view.test.ts`, `lib/modes/phases.test.ts`
- Modify: `package.json` so the `test:unit` glob also covers `lib/modes/*.test.ts`

**Interfaces:**
- Produces:
  - `getFailureModes(documentId): Promise<ModesView[]>` and `setModeInput(componentId, key, value): Promise<ModesView>`.
  - `summarise(views): {split, needsInput, notTabulated, noType, noSplit}`.
  - `filterViews(views, filter: "all" | "needs_input"): ModesView[]`.
  - `fitText(m: ModeRow): string`, which gives "—" when `lambdaMode` is null and `formatFIT` otherwise.
  - `phaseIndices(hasMapping, hasSimulation): {base, mapping, modes, effects, simulation, acceleration, fmeda, metrics, last}`, where an absent step is -1.

- [ ] **Step 1: Types**

```ts
// types/reliabilityStandards.ts (append near FailureMode)
export type ModesStatus = "split" | "needs_input" | "not_tabulated" | "no_type" | "no_split";
export interface ModeRow { mode: string; label: string; percent: number; lambdaMode: number | null; added: boolean; }
export interface ModeInputState { key: keyof FailureModeInput; value: string | number | null; source: string | null; }
export interface ModesView {
    componentId: string; name: string; valueModel: string | null; order: number;
    computed: boolean; mappingConfirmed: boolean; status: ModesStatus;
    lambdaOp: number | null; modes: ModeRow[]; modeGroup: string | null;
    modeInput: ModeInputState | null; reason: string | null;
}
```

- [ ] **Step 2: Write the failing helper tests**

```ts
// lib/modes/phases.test.ts
import { test } from "node:test";
import assert from "node:assert/strict";
import { phaseIndices } from "./phases";

test("simulation document with mapping: modes, simulation, acceleration, then effects", () => {
    assert.deepEqual(phaseIndices(true, true),
        { base: 0, mapping: 1, modes: 2, simulation: 3, acceleration: 4, effects: 5, fmeda: 6, metrics: 7, last: 7 });
});
test("standards document without mapping: no simulation step", () => {
    assert.deepEqual(phaseIndices(false, false),
        { base: 0, mapping: -1, modes: 1, simulation: -1, acceleration: 2, effects: 3, fmeda: 4, metrics: 5, last: 5 });
});
```

```ts
// lib/modes/view.test.ts
import { test } from "node:test";
import assert from "node:assert/strict";
import type { ModesView } from "@/types/reliabilityStandards";
import { filterViews, fitText, summarise } from "./view";

const v = (status: ModesView["status"], extra: Partial<ModesView> = {}): ModesView => ({
    componentId: status, name: status, valueModel: null, order: 0, computed: false,
    mappingConfirmed: true, status, lambdaOp: null, modes: [], modeGroup: null, modeInput: null, reason: null, ...extra,
});

test("summary counts each status", () => {
    assert.deepEqual(summarise([v("split"), v("split"), v("needs_input"), v("not_tabulated"), v("no_type")]),
        { split: 2, needsInput: 1, notTabulated: 1, noType: 1, noSplit: 0 });
});
test("needs-input filter keeps only rows that need an input", () => {
    assert.deepEqual(filterViews([v("split"), v("needs_input")], "needs_input").map((x) => x.status), ["needs_input"]);
});
test("FIT shows a dash until lambda exists", () => {
    assert.equal(fitText({ mode: "m", label: "M", percent: 40, lambdaMode: null, added: false }), "—");
    assert.notEqual(fitText({ mode: "m", label: "M", percent: 40, lambdaMode: 4, added: false }), "—");
});
```

- [ ] **Step 3: Run `npm run test:unit`; expect a failure** (modules missing)

- [ ] **Step 4: Implement**

```ts
// lib/modes/phases.ts
/** Stepper indices for feature 9's order (spec D1): Base → [Mapping] →
 *  Failure modes → [Fault simulation] → Acceleration → Effects & measures →
 *  FMEDA → Metrics. Derived, never hardcoded: an absent step is -1. */
export function phaseIndices(hasMapping: boolean, hasSimulation: boolean) {
    const base = 0;
    const mapping = hasMapping ? 1 : -1;
    const modes = hasMapping ? 2 : 1;
    const simulation = hasSimulation ? modes + 1 : -1;
    const acceleration = (hasSimulation ? simulation : modes) + 1;
    const effects = acceleration + 1;
    const fmeda = effects + 1;
    const metrics = fmeda + 1;
    return { base, mapping, modes, simulation, acceleration, effects, fmeda, metrics, last: metrics };
}
```

```ts
// lib/modes/view.ts
import { formatFIT, type ModeRow, type ModesView } from "@/types/reliabilityStandards";

export function summarise(views: ModesView[]) {
    const acc = { split: 0, needsInput: 0, notTabulated: 0, noType: 0, noSplit: 0 };
    for (const x of views) {
        if (x.status === "split") acc.split += 1;
        else if (x.status === "needs_input") acc.needsInput += 1;
        else if (x.status === "not_tabulated") acc.notTabulated += 1;
        else if (x.status === "no_type") acc.noType += 1;
        else acc.noSplit += 1;
    }
    return acc;
}

export function filterViews(views: ModesView[], filter: "all" | "needs_input"): ModesView[] {
    return filter === "needs_input" ? views.filter((x) => x.status === "needs_input") : views;
}

export function fitText(m: ModeRow): string {
    return m.lambdaMode === null ? "—" : formatFIT(m.lambdaMode);
}
```

Add the API functions to `lib/api/reliabilityStandards.ts`, using the same pattern as `listComponents` (`BASE_URL`, `getAuthHeaders()`, `handleApiError`):

```ts
export async function getFailureModes(documentId: string): Promise<ModesView[]> {
    const response = await fetch(`${BASE_URL}/reliability-standards/${documentId}/failure-modes`,
        { method: "GET", headers: await getAuthHeaders() });
    if (!response.ok) await handleApiError(response);
    return await response.json();
}

export async function setModeInput(componentId: string, key: keyof FailureModeInput,
                                   value: string | number | null): Promise<ModesView> {
    const response = await fetch(`${BASE_URL}/components/${componentId}/mode-input`, {
        method: "PUT", headers: { ...(await getAuthHeaders()), "Content-Type": "application/json" },
        body: JSON.stringify({ key, value }),
    });
    if (!response.ok) await handleApiError(response);
    return await response.json();
}
```

(If `getAuthHeaders()` already sets `Content-Type`, do not add it again. Check how `updateComponent` sends a JSON body and copy that.)

In `package.json`: `"test:unit": "tsx --test \"lib/acceleration/*.test.ts\" \"lib/modes/*.test.ts\""`.

- [ ] **Step 5: Run `npm run test:unit` and `npx tsc --noEmit`; expect a pass**

- [ ] **Step 6: Commit**

```bash
git add types/reliabilityStandards.ts types/faultSimulation.ts lib/api/reliabilityStandards.ts lib/modes package.json
git commit -m "Add the failure-modes API, types and the step-order helper"
```

---

### Task 7: The Failure-modes step and the new step order (frontend, D1, D8)

**Files:**
- Create: `components/reliability-standards/FailureModesStep.tsx`
- Modify: `app/(main)/projects/[projectId]/reliability-standards/[documentId]/page.tsx` (the order, with indices from `phaseIndices`)
- Delete: `components/reliability-standards/Phase3Review.tsx` (after checking with `grep -rn Phase3Review` that nothing else imports it)

**Interfaces:**
- Consumes: `getFailureModes`, `setModeInput`, `summarise`, `filterViews`, `fitText`, `phaseIndices` (Task 6); `ModeInputField` (`acceleration/ModeInputField.tsx`), `PrefillTag` (`acceleration/Prefill.tsx`).
- Produces: `<FailureModesStep document components catalogue isReadOnly onChanged />`. It refetches the views whenever `components` changes (the page refreshes `components` over the WebSocket) and after each mode-input save, then calls `onChanged()`.

- [ ] **Step 1: Implement `FailureModesStep.tsx`**

Requirements, all from spec D8:
- Load `getFailureModes(document.id)` in an effect keyed on `document.id` and a `components` fingerprint (`components.map((c) => c.id + c.updatedAt).join()`). Set state only inside the async callback, never synchronously in the effect body (React Compiler rule), and cancel on unmount.
- A summary `Paper` shows "N split · N need an input · N not tabulated · N no type". Only "need an input" is coloured orange, and only when it is above 0. When `modesSplits(catalogue, document.modesNorm)` is false, show the existing "no split" note instead: reuse the tooltip text from `Phase3Review.tsx:280-283`.
- A `SegmentedControl` filter: All / Needs input (count).
- A table with columns Component · Value · Status · Modes · (details →). Status wording:
  - `split` → "N modes"; `needs_input` → "needs ceramic class" and so on, from `modeInput.key` with `_` replaced by a space; `not_tabulated` → "not tabulated"; `no_type` → "n/a"; `no_split` → "no split".
  - Add a grey "mapping not confirmed" badge when `!mappingConfirmed`.
- A row needing an input renders `ModeInputField` inline, below the name, with `value={{ [key]: modeInput.value }}`. On change it calls `setModeInput(componentId, key, value)`, replaces that row's view with the response, and calls `onChanged()`. When `modeInput.source` is `rule` or `ai`, it shows `<PrefillTag from={source} />`. Disabled when `isReadOnly` or while saving.
- The Drawer (`details →`) shows the row's `ModeTable`: Failure mode · Share · λ_mode (FIT), using `fitText`. Added modes are labelled "added". The `λ_op` header reads "after Acceleration" when `lambdaOp` is null.
- Errors show in a red `Alert` that clears on the next successful load. Error text comes from the API error message.

- [ ] **Step 2: Reorder the stepper in `page.tsx`**

Replace the hand-derived `PHASE_*` constants with `const P = phaseIndices(!!hasMappingStep, hasSimulationStep);`. Keep the header comments' reasoning and update them to the new order.
- Children order: Base, [Mapping], **Failure modes** (`FailureModesStep`), [Fault simulation], **Acceleration factors** (`AccelerationStep`), Effects & measures, FMEDA, Metrics.
- Rewrite the old comment "Effects come BEFORE simulation on purpose…". The simulation step reads no effects or measures; Effects now sits after Acceleration and before FMEDA, which needs the system effects.
- `blockedByMapping` uses `P.mapping`, `fullBleed` uses `P.fmeda` / `P.metrics`, and `onGoToEffects` uses `P.effects`. Previous/Next use `P.base` / `P.last`.
- Update the file's top docstring to list the new order and the reason ("modes come from the type; the simulation needs no λ; Acceleration reads the golden run; FMEDA needs the effects").

- [ ] **Step 3: Run `npx tsc --noEmit`, eslint on the two files and `npm run test:unit`; expect a pass**

- [ ] **Step 4: Commit**

```bash
git add components/reliability-standards/FailureModesStep.tsx "app/(main)/projects/[projectId]/reliability-standards/[documentId]/page.tsx"
git rm components/reliability-standards/Phase3Review.tsx
git commit -m "Show failure modes from the type right after Base; simulation, then Acceleration, then Effects"
```

---

### Task 8: Acceleration drops the mode input; Simulation shows pending λ (frontend, D6, D8, D9, D10)

**Files:**
- Modify: `lib/acceleration/specAdapter.ts`, `lib/acceleration/iecAdapter.ts`: remove the `"modes"` section push (`specAdapter.ts:164`, `iecAdapter.ts:315-317`), the mode-input gaps (`specAdapter.ts:209-212`, `iecAdapter.ts:420-423`) and the `modeInput` form plumbing (form field, `init` resolve/record, `partInputs` mode key, the `"modeInput"` member of `SpecPartField` / `IecPartField`). `build()` sends the stored `request.failure_mode` unchanged (`specAdapter.ts:259`, `iecAdapter.ts:518-521`).
- Modify: `components/reliability-standards/acceleration/SpecSectionInputs.tsx` and `IecSectionInputs.tsx`: delete the `case "modes"` blocks and their now-unused imports.
- Modify: `lib/acceleration/sections.ts` (drop the `modes` meta) and `lib/acceleration/types.ts` (drop `"modes"` from `SectionKey` and the order list) once nothing references them. Update `sections.test.ts:25`.
- Modify: `lib/acceleration/specAdapter.test.ts` and `iecAdapter.test.ts`: remove or replace the assertions about the modes section or gap, with a new assertion that `sections(...)` never contains `"modes"` for a ceramic capacitor.
- Modify: `components/reliability-standards/acceleration/AccelerationStep.tsx`: add the "Sum of computed λ_op" figure to the step header. Move its markup and tooltip text from the deleted `Phase3Review.tsx` block (lines 243-265 of the old file).
- Modify: `components/reliability-standards/Phase4Simulation.tsx`: minimal changes only:
  - When `plan.pendingModes > 0`, add one dimmed line under the plan text: "`N` mode(s) come from parts whose λ is not computed yet; their share is weighted after the Acceleration step."
  - Where a finished run's coverage shows, when `run.pendingModes > 0`, show "`k` of `n` modes detected · λ-weighted coverage after Acceleration" in place of the percentage.

- [ ] **Step 1: Update the adapter tests first** (the assertion that `"modes"` is never a section); run `npm run test:unit` and expect a failure

- [ ] **Step 2: Make the adapter and section-input changes; run `npm run test:unit`; expect a pass**

- [ ] **Step 3: Add the λ total and the simulation wording; run `npx tsc --noEmit` and eslint on the touched files**

- [ ] **Step 4: Commit**

```bash
git add lib/acceleration components/reliability-standards/acceleration components/reliability-standards/Phase4Simulation.tsx
git commit -m "Move the mode input out of Acceleration and show pending λ in the simulation step"
```

---

### Task 9: Docs, live check and Chrome check

**Files:**
- Modify: `docs/planning/feature-09-modes-from-type.md` (status 🟢 plus a verification note), `docs/planning/README.md` (row 9, and the "Phase flow" line in "Architecture facts" updated to the new order)

- [ ] **Step 1: Full backend suite.** Expect only the 14 pre-existing failures.
- [ ] **Step 2: Full frontend gates.** `npm run test:unit`, `npx tsc --noEmit`, and eslint on every touched file.
- [ ] **Step 3: Live API check with a scratch document.** Use a TestClient script in the scratchpad (as in feature 8's `f8_doc.py`, with `verify_supabase_token` overridden and `PYTHONPATH=.`). Create "F9 modes e2e" (Custom base / IEC61709 / E2) and import `SLIKWORKS/_sample_uploads/f8_prefill_demo_bom.csv`. With no compute done, check that `GET /failure-modes` returns:
  - C1 film split;
  - C3 / C4 split from the BOM's X7R / C0G (source `rule`);
  - C2 split from its 25 V (Al non-solid < 350 V);
  - LED1 `needs_input` (package type), unless the BOM filled it;
  - K1 relay's status, whatever the table says;
  - no row a 500.

  Then PUT LED1's package, compute one row via PATCH `request`, and check that its modes carry λ. Delete the scratch document afterwards.
- [ ] **Step 4: Chrome check.** Only if the user's servers are running, or the user asks to start them: don't restart anything killed for memory. Use `next dev --webpack --port 3001` and the backend on 5011. Check the step order, the Failure-modes step right after Mapping with modes before any compute, an inline mode input, and that the Acceleration step no longer shows "Failure-mode input".
- [ ] **Step 5: Commit the docs.**

```bash
git add docs/planning/feature-09-modes-from-type.md docs/planning/README.md
git commit -m "Record failure modes from the type as implemented and verified"
```
