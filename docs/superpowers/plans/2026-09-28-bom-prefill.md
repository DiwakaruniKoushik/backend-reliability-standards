# BOM Prefill Implementation Plan (feature 8)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A BOM import arrives with each row's base-standard type, its IEC 61709 mapping, and every part rating the Acceleration and failure-mode steps use. The user then fills only operating-point inputs, drift sensitivity and the rows flagged for review.

**Architecture:**
- **The prefill.** A new pure package `app/services/bom_enrichment/` does the work.
  - `rules.py` extracts values from the row text.
  - `candidates.py` lists the leaves of the document's base norm.
  - `ai.py` makes one batched Claude call per 30 distinct rows and validates the answer.
  - `merge.py` applies the precedence rules per row and builds the draft patch and the review reasons.
  - `pipeline.py` runs these for the import route.
- **Storage.** Results persist on a new envelope field `partData` (`app/models/part_data.py`), which a compute never drops. The type triple, element count, value band and λ_ref (Custom) are written into the draft request as real selections.
- **Frontend.** `lib/acceleration/partData.ts` reads `partData`.
  - The Base step, Mapping step and acceleration adapters use it for defaults, `BOM` / `AI` tags, review reasons and the `BOM says …` chip.
  - A save sends the values the user typed over as a `partData` patch.

**Tech Stack:**
- Backend: FastAPI, Pydantic v2, Motor, pytest. Claude is called through `app/services/llm_client.complete_json`.
- Frontend: Next.js 16, React, Mantine v8, TypeScript; unit tests run on `node:test` via `tsx`.

**Spec:** `docs/planning/feature-08-bom-prefill.md` (backend repo), binding: D1–D14 and the §5 field table.

## Global Constraints
- **Repos.** The worktrees exist. Backend: `SLIKWORKS/_wt-accel-backend`. Frontend: `SLIKWORKS/_wt-accel-frontend` (its `node_modules` is a junction). Both are on branch `feature/bom-prefill`.
  - Never switch branches, stash or commit in the main checkouts.
- **Commits.** The author email `koushik@safelinkinnovations.com` is configured.
  - Never pass `--no-verify`. Never add `fcu.gbr` or `live_fmeda_result.json`. Never push or merge.
  - Every message ends with a blank line, then `Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>`.
- **Backend tests.** Run from `_wt-accel-backend`:

  ```bash
  PYTHONUTF8=1 ../backend-reliability-standards/venv/Scripts/python -m pytest -q -p no:cacheprovider -p no:warnings
  ```

  - Baseline: `14 failed, 3869 passed, 41 skipped`. After Task 6: `14 failed, 3997 passed, 41 skipped`. **The 14 pre-existing taxonomy failures must stay 14.**
  - DB tests use the local-mongod / testcontainers / skip harness of `tests/test_import_from_analysis.py`. A local `mongod` is up.
  - No test touches the network. Tests replace `complete_json` in the `app.services.bom_enrichment.ai` namespace.
- **Frontend gates.**
  - `npx tsc --noEmit` exits 0.
  - `npx eslint <touched files>` reports no errors (every touched file has none at the base).
  - `npm run test:unit` counts 48 tests at the base, 56 after Task 7 and 67 after Task 11.
- **React lint** (`eslint-plugin-react-hooks` 7): never read or write a ref during render, and never call `setState` synchronously in an effect body. This plan adds no `useEffect`.
- **Diffs.** Integration edits are unified diffs (`-U2`) against the branch base. Apply each hunk as an exact-text edit.
  - Keep each file's line endings. `Phase1Base.tsx`, `MappingReview.tsx`, `ImportBomModal.tsx` and every backend `.py` file are CRLF; `lib/acceleration/*` and `acceleration/*.tsx` are LF.
- **Spec rules every task obeys:**
  - **D2 precedence:** the user's value > rule > AI. When rule and AI disagree, keep the rule's value, record the AI's in `conflict`, and add a `note`.
  - **D3 untrusted AI:** the leaf must be in the document's taxonomy. Numbers must be finite and inside `PART_RANGES`. Enums must be allowed values. LL must cite evidence. Anything else is dropped and counted.
  - **D8 voltage scope:** a voltage is a rating only on a capacitor. It is never a relay coil, a regulator's output, or a Zener/TVS working voltage. Transistor and analog-IC maxima come from the AI only.
  - **D13 never filled:** θ / U_op / P_op / I_op, the relay switching rate and load, W / θ₀, drift sensitivity, and IEC 62380 λ_die / λ_package.
  - **D11 degrade:** no key or a failed call means rules only plus a warning, never a 500.
  - **F7 D8 look:** tags are neutral gray (`BOM`, `AI`, `auto`); colour is for status only.

## Review Focus
1. **The prefill trips over a row** (a bug, an odd value). The import still returns 201 and creates the rows without part data, with a warning (D11). Pinned: `test_a_prefill_failure_never_fails_the_import` (Task 6).
2. **A re-upload after the user corrected a value.** The value survives (D10); unchanged rows are not all "Updated"; the auto-confirmation stays. Pinned: `test_reimport_keeps_the_users_part_data` (Task 6).
3. **A range line `R1-R400` with one description** costs one AI row, not 400 (cost, and the 90 s client timeout). Pinned: `test_the_pipeline_asks_once_per_distinct_row` (Task 6).
4. **A netlist imported before the BOM.** The untyped draft takes the BOM's type and keeps its netlist data; a typed row is never overwritten. Pinned: `test_a_netlist_row_without_a_type_is_filled_not_overwritten` (Task 6).
5. **The user types over a pre-filled value and saves.** It becomes `source: "user"` and a re-import keeps it; an untouched saved value is not re-sent as the user's. Pinned: `override patch` (Task 7) and the `a save … away from the BOM` tests (Task 11).

## Decisions made while planning (spec gaps, resolved)
- **P1. `partData` shape.** `partData` is flat: `{key: {value, source, evidence, confidence, note?, conflict?}}`.
  - A review reason is the `note` on its field.
  - "No type found" derives from `request.needs_review` plus a missing triple.
- **P2. D10 on a changed value.** The row is replaced wholesale, part data included: it is a different part. User fields are kept on the same-value path.
- **P3. Netlist first, BOM second.** A same-value, untyped, non-source draft takes the BOM's selections: fill, never overwrite.
- **P4. Auto-confirm also writes the leaf's `derives`** into `failure_mode`, as `MappingReview`'s Confirm does.
- **P5. A value band that contradicts the AI's subtype** (220K picked as "≤ 100 kΩ") is rule vs AI: the band wins and the row is flagged.
- **P6. One AI call kind (D1).** The import parses with `classify_with_llm=False`.
  - Distinct rows are asked once, 30 per call, 4 calls in flight, because `llm_client` times out at 90 s.
- **P7. Temperature and power.** Rated temperature applies to all families and also fills a resistor's θ_max.
  - A resistor with P_rat starts on the `resistor_computed` θ method.
- **P8. LED I_rat.** The IEC form gains split current entry; the engine takes only `i_op_over_i_rat`.
- **P9. Clearing doubt.**
  - **Mark reviewed** (Base step) re-sends the flagged values as the user's.
  - **Undo** on `auto` un-confirms and deletes `partData.mapping`.
- **P10. The F7 description fallback** is kept for pre-feature-8 rows, capacitors only, and now fills LL (D7).
- **P11. Import route.**
  - It checks the document before parsing.
  - `statistics.needs_review` is the prefill's count.
  - A part-data refresh alone does not make a row "updated".
- **P12. Chip and display details.**
  - An AI-sourced mismatch chip reads "AI says …".
  - The package shows in the Base step's Mfr/MPN tooltip.
  - Relay construction comes from the AI only.
- **P13. Task split.** The given Task 11 is split into Task 11 (pure adapters) and Task 12 (inputs and the save), so a reviewer can reject the UI while approving the logic. Verification becomes Task 13.

## File Structure
**Backend (`_wt-accel-backend`)**
- **Create `app/models/part_data.py`:** keys, ranges, enums, `apply_user_patch`, `preserve_user_fields`.
- **Create `app/services/bom_enrichment/`:**
  - `__init__.py`;
  - `rules.py`: text extractors;
  - `candidates.py`: leaves per base norm;
  - `ai.py`: the prompt, batching and validation;
  - `merge.py`: the per-row merge;
  - `pipeline.py`: `enrich` and `skipped`.
- **Modify:**
  - `app/models/reliability_component.py` (`part_data` fields);
  - `app/repositories/reliability_component_repo.py` (persistence);
  - `app/services/reliability_component_service.py` (`update_component`, `get_document_norms`, `merge_components`);
  - `app/api/v1/reliability_components.py` (the PATCH route and `import_bom`);
  - `app/services/bom_parser.py` (the six columns, `classify_with_llm`).
- **Tests:**
  - create `tests/test_part_data.py`, `test_bom_rules.py`, `test_bom_candidates.py`, `test_bom_ai.py`, `test_bom_merge.py` and `test_bom_prefill_import.py`;
  - extend `tests/test_bom_parser.py`.
- **Docs:** `docs/planning/README.md` and `feature-08-bom-prefill.md` (status).

**Frontend (`_wt-accel-frontend`)**
- **Modify the types and API client:** `types/reliabilityStandards.ts`, `lib/api/reliabilityStandards.ts`.
- **Create:** `lib/acceleration/partData.ts` and `partData.test.ts`, and `components/reliability-standards/acceleration/Prefill.tsx`.
- **Modify in `lib/acceleration/`:** `specAdapter.ts`, `iecAdapter.ts`, `types.ts`, `suggestions.ts`, `fixtures.ts` and three test files.
- **Modify in `components/reliability-standards/`:** `ImportBomModal.tsx`, `Phase1Base.tsx`, `MappingReview.tsx`, and in `acceleration/`: `SpecSectionInputs.tsx`, `IecSectionInputs.tsx`, `AccelerationStep.tsx`.

---

## PART A — Backend (`_wt-accel-backend`)

### Task 1: The `partData` envelope field (D4, D10)

**Files:**
- Create: `app/models/part_data.py`
- Modify: `app/models/reliability_component.py` (`ComponentUpdate` ~L190-268, `Component` ~L272-304)
- Modify: `app/repositories/reliability_component_repo.py` (`_to_api`, `create`, `create_many`, `update`)
- Modify: `app/services/reliability_component_service.py` (`update_component` ~L1025-1138)
- Modify: `app/api/v1/reliability_components.py` (the PATCH route ~L993-1021)
- Test: `tests/test_part_data.py`

**Interfaces:**
- Produces from `app.models.part_data`:
  - `PART_FIELD_KEYS`, `PART_RANGES: dict[str, (lo, hi)]`, `PART_ENUMS` and `in_range(key, value)`;
  - `PartFieldPatch(value, evidence?)`;
  - `apply_user_patch(stored, patch) -> dict`;
  - `preserve_user_fields(old, new) -> dict`.
- Produces on the component models:
  - `Component.part_data` (alias `partData`, default `{}`);
  - `ComponentUpdate.part_data: Optional[dict[str, Optional[PartFieldPatch]]]` (an unknown key is a 422).
- Produces in the repo: `create/create_many(... part_data)` and `update(..., part_data=None)`. None leaves the field alone. `_to_api` returns `"partData"`.
- Produces in the service: `update_component(..., part_data=None)`, which merges in all three modes and returns None for a missing row.
- Produces on the route: PATCH `{"partData": {key: {value, evidence?} | null}}`.

- [ ] **Step 1: Write the failing tests** — `tests/test_part_data.py`

```python
# tests/test_part_data.py
"""Feature 8 (D4, D10): partData -- the pure merge rules, the PATCH body, and
persistence through the service (local mongod, else testcontainers, else
skipped -- the test_import_from_analysis.py pattern)."""
from __future__ import annotations

import asyncio
import os
from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from app.models.part_data import apply_user_patch, in_range, preserve_user_fields
from app.models.reliability_component import ComponentUpdate

RULE_V = {"value": 63, "source": "rule", "evidence": "Description: 63V", "confidence": "high"}
AI_T = {"value": 105, "source": "ai", "evidence": "UHE series", "confidence": "medium",
        "note": "AI picked ...", "conflict": {"value": 85, "source": "ai", "evidence": ""}}
USER = {"source": "user", "evidence": "Entered by the user", "confidence": "high"}


def test_a_user_patch_sets_source_user_clears_doubt_and_deletes_on_null():
    stored = {"ratedVoltage": RULE_V, "ratedTemperature": AI_T}
    out = apply_user_patch(stored, {"ratedTemperature": {"value": 125, "evidence": None}, "package": None})
    assert out == {"ratedVoltage": RULE_V, "ratedTemperature": {"value": 125, **USER}}
    assert apply_user_patch(stored, {"ratedVoltage": None}) == {"ratedTemperature": AI_T}
    assert stored["ratedTemperature"] is AI_T                      # never mutated


def test_reimport_keeps_only_the_users_fields():
    old = {"ratedVoltage": {"value": 50, **USER}, "package": {"value": "0805", "source": "rule"}}
    new = {"ratedVoltage": RULE_V, "ceramicClass": {"value": "class1", "source": "rule"}}
    assert preserve_user_fields(old, new) == {"ratedVoltage": {"value": 50, **USER},
                                              "ceramicClass": {"value": "class1", "source": "rule"}}
    assert preserve_user_fields(None, new) == new


def test_ranges():
    assert in_range("ratedVoltage", 0.5) and in_range("ratedVoltage", 20_000)
    assert not in_range("ratedVoltage", 0.4) and not in_range("ratedVoltage", True)
    assert not in_range("ratedTemperature", float("nan"))


def test_patch_body():
    body = ComponentUpdate.model_validate({"partData": {"ratedVoltage": {"value": 50}, "package": None}})
    assert body.part_data["ratedVoltage"].value == 50 and body.part_data["package"] is None
    for bad in ({"colour": {"value": "red"}}, {"ratedVoltage": {"value": None}}, {"ratedVoltage": {}}):
        with pytest.raises(ValidationError):
            ComponentUpdate.model_validate({"partData": bad})


def _local_mongo():
    import pymongo
    url = os.getenv("TEST_MONGO_URL", "mongodb://localhost:27017")
    try:
        pymongo.MongoClient(url, serverSelectionTimeoutMS=1500).admin.command("ping")
        return url
    except Exception:                                           # noqa: BLE001
        return None


@pytest.fixture(scope="module")
def mongo_url():
    url = _local_mongo()
    if url:
        yield url
        return
    try:
        from testcontainers.mongodb import MongoDbContainer
    except ImportError:
        pytest.skip("no local mongod and testcontainers is not installed")
    try:
        with MongoDbContainer("mongo:7.0") as container:
            yield container.get_connection_url()
    except Exception as exc:                                    # noqa: BLE001
        pytest.skip(f"no local mongod, and no container: {exc}")


@pytest.fixture
def run(mongo_url):
    from motor.motor_asyncio import AsyncIOMotorClient
    from app.engine.ports import ModuleTaxonomyAdapter
    from app.repositories.reliability_document_repo import ReliabilityDocumentRepo
    from app.services.failure_rate_service import FailureRateService
    from app.services.reliability_component_service import ReliabilityComponentService

    def go(body):
        async def main():
            db = AsyncIOMotorClient(mongo_url)["slikworks_part_data_test"]
            for col in ("reliability_documents", "reliability_components"):
                await db[col].delete_many({})
            svc = ReliabilityComponentService(db, FailureRateService(taxonomy=ModuleTaxonomyAdapter()))
            doc = await ReliabilityDocumentRepo(db).create("proj-1", "Doc")
            return await body(db, svc, doc["id"])
        return asyncio.run(main())
    return go


def test_part_data_is_stored_on_create_and_merged_on_patch(run):
    async def body(db, svc, doc_id):
        [row] = await svc._components.create_many([{
            "document_id": doc_id, "project_id": "proj-1", "name": "C1", "order": 0,
            "request": {"needs_review": False}, "part_data": {"ratedVoltage": RULE_V}}])
        assert row["partData"] == {"ratedVoltage": RULE_V}
        # metadata-only PATCH: request and status untouched
        out = await svc.update_component(row["id"], part_data={"ratedVoltage": {"value": 50, "evidence": None}})
        assert out.part_data == {"ratedVoltage": {"value": 50, **USER}}
        assert out.request == {"needs_review": False} and out.status.value == "draft"
        # alongside a draft edit
        out = await svc.update_component(row["id"], draft_request={"lambda_ref": 2.0}, part_data={"ratedVoltage": None})
        assert out.part_data == {} and out.request["lambda_ref"] == 2.0
        # a missing row, and a row written before the field existed
        assert await svc.update_component("507f1f77bcf86cd799439011", part_data={"package": {"value": "0603"}}) is None
        now = datetime.now(timezone.utc)
        legacy = await db.reliability_components.insert_one(
            {"documentId": doc_id, "name": "R9", "order": 9, "createdAt": now, "updatedAt": now})
        assert (await svc.get_component(str(legacy.inserted_id))).part_data == {}
    run(body)
```

- [ ] **Step 2: Run them to verify they fail**

Run: `PYTHONUTF8=1 ../backend-reliability-standards/venv/Scripts/python -m pytest tests/test_part_data.py -q -p no:cacheprovider -p no:warnings`
Expected: collection error, `ModuleNotFoundError: No module named 'app.models.part_data'`.

- [ ] **Step 3: Create `app/models/part_data.py`**

```python
# app/models/part_data.py
"""Per-part data a BOM import found for one component (feature 8, D4).

Stored on the component ENVELOPE as `partData`, outside `request`, because a
compute replaces `request` and drops every key the engine does not know:

    partData = {<key>: {value, source, evidence, confidence, note?, conflict?}}
      source      "rule" (the row's text states it) | "ai" | "user"
      note        why this field needs review; absent when there is no doubt
      conflict    the losing value when rule and AI disagreed (D2)

Pure: the keys, the ranges rules and AI are checked against (D3), and the two
merge rules -- a user patch (D4) and a same-value re-import (D10).
"""
from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, field_validator

PartSource = Literal["rule", "ai", "user"]

PART_FIELD_KEYS: tuple[str, ...] = (
    "leaf",               # the base norm's own triple (Custom: the IEC 61709 triple)
    "mapping",            # the IEC 61709 mapping, only when auto-confirmed (D6)
    "elementCount", "lambdaRef",
    "ratedVoltage", "ratedPower", "ratedTemperature",
    "ceramicClass", "qualityGrade", "package",
    "ledCurrent", "contactVoltage", "contactCurrent", "relayConstruction",
    "packageType", "material",
)

#: Inclusive bounds (spec section 5); a value outside is dropped, rule or AI.
PART_RANGES: dict[str, tuple[float, float]] = {
    "elementCount": (1, 64),
    "lambdaRef": (1e-9, 999_999.0),       # > 0 and < 1e6 FIT
    "ratedVoltage": (0.5, 20_000.0),
    "ratedPower": (0.001, 1_000.0),
    "ratedTemperature": (40.0, 400.0),
    "ledCurrent": (0.0001, 10.0),
    "contactVoltage": (1.0, 1_000.0),
    "contactCurrent": (0.001, 100.0),
}

PART_ENUMS: dict[str, tuple[str, ...]] = {
    "ceramicClass": ("class1", "class2_3"),
    "qualityGrade": ("LL",),
    "relayConstruction": ("plastic", "metal_glass_ceramic"),
    "packageType": ("window", "fibre"),
    "material": ("si", "gaas"),
}

USER_EVIDENCE = "Entered by the user"


def in_range(key: str, value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    lo, hi = PART_RANGES[key]
    return value == value and lo <= value <= hi   # value == value rejects NaN


class PartFieldPatch(BaseModel):
    """One field of a partData PATCH; the server sets source and confidence."""
    value: Any
    evidence: Optional[str] = Field(None, max_length=200)

    @field_validator("value")
    @classmethod
    def _value_present(cls, v: Any) -> Any:
        if v is None:
            raise ValueError("value is required; send the field as null to delete it")
        return v


def apply_user_patch(stored: Optional[dict[str, Any]],
                     patch: dict[str, Optional[dict[str, Any]]]) -> dict[str, Any]:
    """key -> None deletes; key -> {...} sets it as the user's own value (no
    note, no conflict: the user has decided); an absent key is left alone."""
    out = {k: dict(v) for k, v in (stored or {}).items() if isinstance(v, dict)}
    for key, p in patch.items():
        if p is None:
            out.pop(key, None)
        else:
            out[key] = {"value": p["value"], "source": "user",
                        "evidence": p.get("evidence") or USER_EVIDENCE, "confidence": "high"}
    return out


def preserve_user_fields(old: Optional[dict[str, Any]], new: dict[str, Any]) -> dict[str, Any]:
    """D10: the new BOM's fields, except every field the user entered is kept."""
    kept = {k: v for k, v in (old or {}).items() if isinstance(v, dict) and v.get("source") == "user"}
    return {**new, **kept}
```

- [ ] **Step 4: Model, repo, service and route**

```diff
--- a/app/models/reliability_component.py
+++ b/app/models/reliability_component.py
@@ -75,4 +75,5 @@
 
 from app.models.failure_rate import FailureRateBreakdown, FailureRateRequest
+from app.models.part_data import PART_FIELD_KEYS, PartFieldPatch
 
 
@@ -230,4 +231,22 @@
     request: Optional[FailureRateRequest] = None
     draft_request: Optional[dict[str, Any]] = None
+    part_data: Optional[dict[str, Optional[PartFieldPatch]]] = Field(
+        None,
+        alias="partData",
+        description="field-level patch of the part data a BOM import found "
+                    "(feature 8, D4): {field: {value, evidence?}} sets the field as "
+                    "the user's own (source 'user'); {field: null} deletes it; an "
+                    "absent field is left alone. Orthogonal to request/draft_request.",
+    )
+
+    @field_validator("part_data")
+    @classmethod
+    def _known_part_fields(cls, v):
+        if v is None:
+            return None
+        unknown = sorted(set(v) - set(PART_FIELD_KEYS))
+        if unknown:
+            raise ValueError(f"unknown partData field(s): {unknown}")
+        return v
 
     @field_validator("name")
@@ -301,4 +320,8 @@
     request: dict[str, Any] = Field(default_factory=dict)
     breakdown: Optional[FailureRateBreakdown] = None
+    # What a BOM import found for this part (feature 8, D4): {field: {value,
+    # source, evidence, confidence, note?, conflict?}}. On the envelope, not in
+    # `request`, so a compute never drops it. {} for rows with no BOM prefill.
+    part_data: dict[str, Any] = Field(default_factory=dict, alias="partData")
     created_at: str = Field(..., alias="createdAt")
     updated_at: str = Field(..., alias="updatedAt")
```

```diff
--- a/app/repositories/reliability_component_repo.py
+++ b/app/repositories/reliability_component_repo.py
@@ -131,4 +131,6 @@
             "request": doc.get("request", {}),
             "breakdown": breakdown,  # may be None (draft)
+            # BOM prefill part data (feature 8); {} for rows that never had any.
+            "partData": doc.get("partData") or {},
             "createdAt": _iso(doc.get("createdAt")),
             "updatedAt": _iso(doc.get("updatedAt")),
@@ -163,4 +165,5 @@
         manufacturer: Optional[str] = None,
         mpn: Optional[str] = None,
+        part_data: Optional[dict[str, Any]] = None,
     ) -> dict[str, Any]:
         """Insert a component row. request/breakdown are stored verbatim.
@@ -192,4 +195,5 @@
             "request": request,
             "breakdown": breakdown,
+            "partData": part_data or {},
             "createdAt": now,
             "updatedAt": now,
@@ -234,4 +238,5 @@
                 "request": d.get("request") or {},
                 "breakdown": d.get("breakdown"),
+                "partData": d.get("part_data") or {},
                 "createdAt": now,
                 "updatedAt": now,
@@ -292,4 +297,5 @@
         manufacturer: Optional[str] = None,
         mpn: Optional[str] = None,
+        part_data: Optional[dict[str, Any]] = None,
     ) -> Optional[dict[str, Any]]:
         """Partial update. When the service recomputes (request changed), it
@@ -343,4 +349,7 @@
         if breakdown is not self._UNSET:
             set_fields["breakdown"] = breakdown  # may be None (draft)
+        # The service has already merged the patch; this writes the result.
+        if part_data is not None:
+            set_fields["partData"] = part_data
 
         result = await self._col.update_one({"_id": oid}, {"$set": set_fields})
```

```diff
--- a/app/services/reliability_component_service.py
+++ b/app/services/reliability_component_service.py
@@ -103,4 +103,5 @@
 from app.models.gerber_import import GerberImport
 from app.models.netlist_import import NetlistImport, NetlistImportListItem
+from app.models.part_data import apply_user_patch
 from app.models.reliability_component import Component
 from app.repositories.bom_import_repo import BomImportRepo
@@ -1033,4 +1034,5 @@
         value_model: Optional[str] = None,
         mapping_confirmed: Optional[bool] = None,
+        part_data: Optional[dict[str, Optional[dict[str, Any]]]] = None,
     ) -> Optional[Component]:
         """Partial update with three input modes (at most one of request /
@@ -1061,8 +1063,17 @@
         existing = None
         parent = None
-        if request is not None or draft_request is not None:
+        if request is not None or draft_request is not None or part_data is not None:
             existing = await self._components.get(component_id)
-            if existing is not None:
+            if existing is not None and (request is not None or draft_request is not None):
                 parent = await self._docs.get(existing["documentId"])
+
+        # partData (feature 8, D4) is orthogonal to the three modes below, like
+        # value_model: a field-level merge in which the user's value becomes
+        # source "user". Merged here; the repo writes the result verbatim.
+        merged_part_data = None
+        if part_data is not None:
+            if existing is None:
+                return None
+            merged_part_data = apply_user_patch(existing.get("partData"), part_data)
 
         if request is not None:
@@ -1083,4 +1094,5 @@
                 value_model=value_model,
                 mapping_confirmed=mapping_confirmed,
+                part_data=merged_part_data,
             )
         elif draft_request is not None:
@@ -1125,4 +1137,5 @@
                 value_model=value_model,
                 mapping_confirmed=mapping_confirmed,
+                part_data=merged_part_data,
             )
         else:
@@ -1134,4 +1147,5 @@
                 value_model=value_model,
                 mapping_confirmed=mapping_confirmed,
+                part_data=merged_part_data,
             )
 
```

```diff
--- a/app/api/v1/reliability_components.py
+++ b/app/api/v1/reliability_components.py
@@ -1012,4 +1012,9 @@
             # False actively UN-confirms (which is what an override must do).
             mapping_confirmed=body.mapping_confirmed,
+            # Feature 8 (D4): a field-level patch of the BOM part data.
+            part_data=(
+                {k: (p.model_dump() if p is not None else None) for k, p in body.part_data.items()}
+                if body.part_data is not None else None
+            ),
         )
     except (TaxonomyMiss, MissingRequiredInput, ReferenceConditionMismatch, UnsupportedNorm) as exc:
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `PYTHONUTF8=1 ../backend-reliability-standards/venv/Scripts/python -m pytest tests/test_part_data.py tests/test_import_from_analysis.py tests/test_bom_parser.py -q -p no:cacheprovider -p no:warnings`
Expected: `38 passed`.

- [ ] **Step 6: Commit**

```bash
git add app/models/part_data.py app/models/reliability_component.py app/repositories/reliability_component_repo.py app/services/reliability_component_service.py app/api/v1/reliability_components.py tests/test_part_data.py
git commit -q -F - <<'EOF'
Store BOM part data on the component envelope

partData survives computes; a PATCH sets fields as the user's own.

Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>
EOF
```

---

### Task 2: Deterministic extractors — `rules.py` (D1, D8, D9)

**Files:**
- Create: `app/services/bom_enrichment/__init__.py`, `app/services/bom_enrichment/rules.py`
- Test: `tests/test_bom_rules.py`

**Interfaces:**
- Produces:
  - `Found(value, evidence)` and `Source(label, text)`.
  - `RowText(value, description, voltage_col, power_col, temperature_col, dielectric_col, package_col, lambda_ref_col)`, with `.texts()`.
  - `RuleFacts`.
  - `extract(row) -> RuleFacts`.
  - `match_codes(tokens, codes) -> Optional[evidence]`.
  - `resistance_ohms(value) -> Optional[float]`.
- A rule only reports what the text says; merge.py (Task 5) scopes it to the part.

- [ ] **Step 1: Write the failing tests** — `tests/test_bom_rules.py` (rows from the three sample BOMs)

```python
# tests/test_bom_rules.py
"""Feature 8 (D1, D8, D9): the deterministic BOM extractors. Rows are copied
from the user's sample BOMs (slikworks_sample_bom.xlsx, sn29500_test_bom.csv,
example_bom_upload.xlsx), so each case is a real line."""
import pytest

from app.services.bom_enrichment import rules as r
from app.services.bom_enrichment.rules import RowText


def f(value=None, desc=None, **cols):
    return r.extract(RowText(value=value, description=desc, **cols))


# --- rated voltage -------------------------------------------------------------

@pytest.mark.parametrize("value, desc, volts, evidence", [
    ("10pF", "MLCC, 0603, X7R, 50V", 50, "Description: 50V"),
    ("100nF 50V", "Ceramic capacitor X7R", 50, "Value: 50V"),         # D9: Value column
    ("100nF", "Film capacitor MKT 63V", 63, "Description: 63V"),
    ("470uF", "Aluminium electrolytic non-solid 25V long life", 25, "Description: 25V"),
    ("1nF", "Y2 safety capacitor 1kV", 1000, "Description: 1kV"),
    ("10uF", "Tantalum 16VDC", 16, "Description: 16VDC"),
    ("3V3", None, 3.3, "Value: 3V3"),
])
def test_voltage_is_read_where_the_text_states_it(value, desc, volts, evidence):
    got = f(value, desc).rated_voltage
    assert got.value == pytest.approx(volts) and got.evidence == evidence


def test_the_voltage_column_wins_and_may_be_a_bare_number():
    assert f("100nF 50V", None, voltage_col="63").rated_voltage.value == 63
    assert f("100nF", None, voltage_col="100 VDC").rated_voltage.value == 100


@pytest.mark.parametrize("value, desc", [
    ("BZX84C3V3", "Zener diode, 350mW"),               # a part number, not "3V3"
    ("0R", "Chip Resistor, 0603, 1%, 1/10W"),
    ("10uH", "EMC suppression choke 2A"),
    ("LM358", "Analog / logic / power IC"),
])
def test_no_voltage_where_none_is_written(value, desc):
    assert f(value, desc).rated_voltage is None


def test_relay_coil_and_regulator_voltages_are_only_raw_facts():
    # The rule reports them; merge.py refuses them as ratings (D8).
    assert f("5V SPDT", "PCB signal relay").rated_voltage.value == 5
    assert f("LM7805", "5V LDO regulator").voltages == (5.0,)


# --- power ------------------------------------------------------------------------

@pytest.mark.parametrize("desc, watts", [
    ("Chip Resistor, 0603, 1%, 1/10W", 0.1),
    ("Carbon film resistor 0.25W", 0.25),
    ("Metal film resistor 0.6W", 0.6),
    ("Zener diode, 350mW", 0.35),                       # read; merge scopes it out
    ("Power resistor 1/4 W", 0.25),
])
def test_power_is_read(desc, watts):
    assert f(None, desc).rated_power.value == pytest.approx(watts)


def test_power_column_bare_number():
    assert f("10K", None, power_col="0.125").rated_power.value == 0.125


def test_frequencies_are_not_power():
    assert f("600R@100MHz", "Ferrite Bead, 0603").rated_power is None


# --- temperature ------------------------------------------------------------------

@pytest.mark.parametrize("desc, deg", [
    ("Aluminium electrolytic 105°C 25V", 105),
    ("Chip resistor 10k 0603 -55~155°C", 155),
    ("Crystal -40 to +85 °C", 85),
    ("Capacitor 125 degC", 125),
])
def test_the_upper_temperature_is_the_rating(desc, deg):
    assert f(None, desc).rated_temperature.value == deg


def test_a_minimum_alone_is_not_a_rating():
    assert f(None, "storage down to -55°C").rated_temperature is None


def test_temperature_column_range_or_number():
    assert f(None, None, temperature_col="-55~125").rated_temperature.value == 125
    assert f(None, None, temperature_col="150").rated_temperature.value == 150


# --- dielectric, long life, element count ------------------------------------------

@pytest.mark.parametrize("text, cls", [
    ("MLCC, 0603, X7R, 50V", "class2_3"), ("Ceramic X5R", "class2_3"), ("Y5V disc", "class2_3"),
    ("MLCC C0G 1nF", "class1"), ("NP0 ceramic", "class1"), ("COG 100pF", "class1"),
])
def test_dielectric_gives_the_ceramic_class(text, cls):
    assert f(None, text).ceramic_class.value == cls


def test_dielectric_column_first():
    assert f(None, "MLCC X7R", dielectric_col="C0G").ceramic_class.value == "class1"


def test_long_life():
    assert f(None, "Aluminium electrolytic non-solid 25V long life").long_life.evidence \
        == "Description: long life"
    assert f(None, "Long-life electrolytic").long_life.value == "LL"
    assert f(None, "470uF LL series").long_life.value == "LL"
    assert f(None, "Pull-up array (range designator)").long_life is None   # "Pull" is no LL


@pytest.mark.parametrize("desc, n", [
    ("Thick-film resistor network 8 elements", 8),
    ("Resistor array of 4, 10k", 4),
    ("4x 10k isolated network", 4),
])
def test_element_count(desc, n):
    assert f(None, desc).element_count.value == n


def test_a_pin_grid_is_not_an_element_count():
    assert f("1x4 2.54mm", "Board connector / header").element_count is None
    assert f("74HC00", "CMOS B quad NAND gate logic").element_count is None


# --- package, resistance, current, contact, lambda_ref -------------------------------

@pytest.mark.parametrize("value, desc, pkg", [
    ("10pF", "MLCC, 0603, X7R, 50V", "0603"),
    ("BC847B", "NPN/PNP BJT, SOT-23", "SOT-23"),
    ("BC847", "NPN bipolar small signal SOT23", "SOT23"),
    ("BT151", "Thyristor 12A TO220", "TO220"),
    ("500mA", "Fast-blow fuse, 1206", "1206"),
])
def test_package(value, desc, pkg):
    assert f(value, desc).package.value == pkg


def test_package_column_is_taken_as_written():
    assert f("10K", None, package_col=" 0805 ").package.value == "0805"


@pytest.mark.parametrize("value, ohms", [
    ("220K", 220e3), ("4K7", 4.7e3), ("1MEG", 1e6), ("100", 100.0), ("0R5", 0.5),
    ("10k Ohm", 10e3), ("1.5k", 1.5e3), ("0R", 0.0),
])
def test_resistance(value, ohms):
    assert r.resistance_ohms(value) == pytest.approx(ohms)


@pytest.mark.parametrize("value", ["1M", "600R@100MHz", "10k NTC", "Red", None])
def test_not_a_resistance(value):
    assert r.resistance_ohms(value) is None


def test_current():
    assert f("10uH", "EMC suppression choke 2A").rated_current.value == 2
    assert f("500mA", "Fast-blow fuse, 1206").rated_current.value == 0.5
    assert f("Red", "SMD LED, 0603, 20 mA").rated_current.value == pytest.approx(0.02)


def test_contact_rating_needs_current_and_voltage_together():
    assert f(None, "Power relay, contacts 5A 250VAC").contact.value == (250.0, 5.0)
    assert f(None, "Signal relay 30VDC/2A").contact.value == (30.0, 2.0)
    assert f("5V SPDT", "PCB signal relay").contact is None             # coil voltage only
    assert f("12V DPDT", "Relay, coil 12V").contact is None


def test_lambda_ref_column():
    assert f(None, None, lambda_ref_col="12.5").lambda_ref.value == 12.5
    assert f(None, None, lambda_ref_col="3,2 FIT").lambda_ref.value == 3.2
    assert f(None, None, lambda_ref_col="n/a").lambda_ref is None


# --- SN codes ----------------------------------------------------------------------

def test_codes_match_on_whole_tokens():
    toks = f("100nF", "Film capacitor MKT 63V").code_tokens
    assert r.match_codes(toks, ["MKT"]) == "Description: MKT"
    assert r.match_codes(toks, ["MKP"]) is None
    assert r.match_codes(f(None, "MLCC COG").code_tokens, ["C0G"]) == "Description: COG"


def test_two_letter_codes_are_case_sensitive():
    assert r.match_codes(f(None, "MP capacitor").code_tokens, ["MP"]) == "Description: MP"
    assert r.match_codes(f(None, "amp mp").code_tokens, ["MP"]) is None
```

- [ ] **Step 2: Run them to verify they fail**

Run: `PYTHONUTF8=1 ../backend-reliability-standards/venv/Scripts/python -m pytest tests/test_bom_rules.py -q -p no:cacheprovider -p no:warnings`
Expected: `ModuleNotFoundError: No module named 'app.services.bom_enrichment'`.

- [ ] **Step 3: Create the package**

`app/services/bom_enrichment/__init__.py`:

```python
# app/services/bom_enrichment/__init__.py
"""BOM prefill (feature 8): rules, candidates, AI and the per-row merge."""
```

`app/services/bom_enrichment/rules.py`:

```python
# app/services/bom_enrichment/rules.py
"""Deterministic BOM-text extractors (feature 8, D1, D8, D9).

Each reads the row's Value and Description plus its optional rating column,
column first, and returns the value with the text it came from. A rule only
reports what the text says; merge.py decides whether it applies to the part
("5V" on a relay is its coil). Pure.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, Optional


@dataclass(frozen=True)
class Found:
    value: object
    evidence: str


@dataclass(frozen=True)
class Source:
    label: str      # "Value", "Description", "Voltage", ...
    text: str


@dataclass(frozen=True)
class RowText:
    value: Optional[str] = None
    description: Optional[str] = None
    voltage_col: Optional[str] = None
    power_col: Optional[str] = None
    temperature_col: Optional[str] = None
    dielectric_col: Optional[str] = None
    package_col: Optional[str] = None
    lambda_ref_col: Optional[str] = None

    def texts(self) -> list[Source]:
        out = []
        if self.value and self.value.strip():
            out.append(Source("Value", self.value.strip()))
        if self.description and self.description.strip():
            out.append(Source("Description", self.description.strip()))
        return out


@dataclass(frozen=True)
class RuleFacts:
    rated_voltage: Optional[Found]
    voltages: tuple[float, ...]          # every voltage printed in Value/Description
    rated_power: Optional[Found]
    rated_temperature: Optional[Found]
    ceramic_class: Optional[Found]
    long_life: Optional[Found]
    element_count: Optional[Found]
    package: Optional[Found]
    resistance_ohms: Optional[float]
    rated_current: Optional[Found]
    contact: Optional[Found]             # value = (U_rat volts, I_rat amps)
    lambda_ref: Optional[Found]
    code_tokens: dict[str, str]          # token -> evidence, for SN code matching


def _num(s: str) -> float:
    return float(s.replace(",", "."))


def _tidy(x: float) -> float:
    return float(f"{x:.6g}")             # 0.35000000000000003 -> 0.35


def _col(label: str, text: Optional[str]) -> Optional[Source]:
    return Source(label, text.strip()) if text and text.strip() else None


_BARE = re.compile(r"^\s*(\d+(?:[.,]\d+)?)\s*$")

# "3V3" is 3.3 V; the lookbehind keeps part numbers ("BZX84C3V3") out.
_VOLT_RKM = re.compile(r"(?<![\w.])(\d+)V(\d+)(?![\w.])")
_VOLT = re.compile(r"(?<![\w.])(\d+(?:[.,]\d+)?)\s*([km]?)V(?:DC|AC|RMS)?(?![A-Za-z])", re.I)


def _volts_in(text: str) -> list[tuple[float, str]]:
    out: list[tuple[int, float, str]] = []
    for m in _VOLT_RKM.finditer(text):
        out.append((m.start(), float(f"{m.group(1)}.{m.group(2)}"), m.group(0)))
    for m in _VOLT.finditer(text):
        if any(s <= m.start() < s + len(t) for s, _, t in out):
            continue
        prefix = m.group(2).lower()
        scale = 1000.0 if prefix == "k" else 0.001 if prefix == "m" else 1.0
        out.append((m.start(), _tidy(_num(m.group(1)) * scale), m.group(0)))
    return [(v, t) for _, v, t in sorted(out)]


def rated_voltage(row: RowText) -> Optional[Found]:
    col = _col("Voltage", row.voltage_col)
    if col:
        hits = _volts_in(col.text)
        if hits:
            return Found(hits[0][0], f"Voltage: {hits[0][1]}")
        m = _BARE.match(col.text)
        if m:
            return Found(_num(m.group(1)), f"Voltage: {col.text}")
    for src in row.texts():
        hits = _volts_in(src.text)
        if hits:
            return Found(hits[0][0], f"{src.label}: {hits[0][1]}")
    return None


def voltages(row: RowText) -> tuple[float, ...]:
    return tuple(v for src in row.texts() for v, _ in _volts_in(src.text))


_POWER_FRAC = re.compile(r"(?<![\w./])(\d+)\s*/\s*(\d+)\s*W(?![A-Za-z])")
_POWER = re.compile(r"(?<![\w./])(\d+(?:[.,]\d+)?)\s*([mk]?)W(?![A-Za-z])")


def _watts_in(text: str) -> Optional[tuple[float, str]]:
    m = _POWER_FRAC.search(text)
    if m and int(m.group(2)) > 0:
        return _tidy(int(m.group(1)) / int(m.group(2))), m.group(0)
    m = _POWER.search(text)
    if m:
        scale = 0.001 if m.group(2) == "m" else 1000.0 if m.group(2) == "k" else 1.0
        return _tidy(_num(m.group(1)) * scale), m.group(0)
    return None


def rated_power(row: RowText) -> Optional[Found]:
    col = _col("Power", row.power_col)
    if col:
        hit = _watts_in(col.text)
        if hit:
            return Found(hit[0], f"Power: {hit[1]}")
        m = _BARE.match(col.text)
        if m:
            return Found(_num(m.group(1)), f"Power: {col.text}")
    for src in row.texts():
        hit = _watts_in(src.text)
        if hit:
            return Found(hit[0], f"{src.label}: {hit[1]}")
    return None


_DEG = r"(?:°\s?C|ºC|℃|deg\s?C)"
_TEMP_RANGE = re.compile(
    r"([-−–]\s?\d{1,3}|\d{1,3})\s*" + _DEG + r"?\s*(?:~|\.\.\.?|…|to|/|[-−–])\s*\+?(\d{2,3})\s*" + _DEG,
    re.I)
_TEMP_SINGLE = re.compile(r"(?<![\w.\-−–~/])\+?(\d{2,3})\s*" + _DEG + r"(?![A-Za-z])", re.I)
_COL_RANGE = re.compile(r"([-−–]?\s?\d{1,3})\s*(?:°\s?C)?\s*(?:~|\.\.\.?|…|to|/|[-−–])\s*\+?(\d{2,3})", re.I)


def _max_temp_in(text: str) -> Optional[tuple[float, str]]:
    m = _TEMP_RANGE.search(text)
    if m:
        return float(m.group(2)), m.group(0)
    m = _TEMP_SINGLE.search(text)
    return (float(m.group(1)), m.group(0)) if m else None


def rated_temperature(row: RowText) -> Optional[Found]:
    """The upper end of a range ("-55~125°C" -> 125) or a single "105 °C". A
    lone negative ("-55°C") is a minimum and never matches."""
    col = _col("Temperature", row.temperature_col)
    if col:
        hit = _max_temp_in(col.text)
        if hit:
            return Found(hit[0], f"Temperature: {hit[1]}")
        m = _COL_RANGE.search(col.text) or _BARE.match(col.text)
        if m:
            return Found(_num(m.group(m.lastindex or 1)), f"Temperature: {col.text}")
    for src in row.texts():
        hit = _max_temp_in(src.text)
        if hit:
            return Found(hit[0], f"{src.label}: {hit[1]}")
    return None


_CLASS1 = {"C0G", "COG", "NP0", "NPO"}
_CLASS2_3 = {"X7R", "X5R", "X6S", "X7S", "X8R", "X7T", "Y5V", "Z5U", "Y5U", "Y4T"}
_TOKEN = re.compile(r"[A-Za-z0-9]+")


def ceramic_class(row: RowText) -> Optional[Found]:
    for src in [s for s in [_col("Dielectric", row.dielectric_col)] if s] + row.texts():
        for tok in _TOKEN.findall(src.text):
            if tok.upper() in _CLASS1:
                return Found("class1", f"{src.label}: {tok}")
            if tok.upper() in _CLASS2_3:
                return Found("class2_3", f"{src.label}: {tok}")
    return None


_LONG_LIFE = re.compile(r"\blong[\s-]?life\b", re.I)
_LL = re.compile(r"(?<![A-Za-z])LL(?![A-Za-z])")        # case-sensitive on purpose


def long_life(row: RowText) -> Optional[Found]:
    for src in row.texts():
        m = _LONG_LIFE.search(src.text) or _LL.search(src.text)
        if m:
            return Found("LL", f"{src.label}: {m.group(0)}")
    return None


_ELEMENTS = re.compile(r"(?<![\w.])(\d{1,2})\s*(?:elements?|resistors?)\b", re.I)
_ARRAY_OF = re.compile(r"\barray\s+of\s+(\d{1,2})\b", re.I)
_TIMES = re.compile(r"(?<![\w.])(\d{1,2})\s*[x×X](?=\s|,|$)")    # "4x", never "1x4"


def element_count(row: RowText) -> Optional[Found]:
    for src in row.texts():
        for rx in (_ELEMENTS, _ARRAY_OF, _TIMES):
            m = rx.search(src.text)
            if m:
                return Found(int(m.group(1)), f"{src.label}: {m.group(0).strip()}")
    return None


_PKG_CHIP = re.compile(r"(?<![\w.])(01005|0201|0402|0603|0805|1206|1210|1812|2010|2512)(?![\w.])")
_PKG_NAMED = re.compile(
    r"(?<![\w-])((?:SOT|SOD|TO|SOIC|SOP|SSOP|TSSOP|MSOP|QFN|DFN|LQFP|TQFP|QFP|BGA|PDIP|DIP|SC)"
    r"-?\d{1,3}(?:-\d{1,2})?|D2PAK|DPAK|SMA|SMB|SMC|MINIMELF|MELF)(?![\w])",
    re.I)


def package(row: RowText) -> Optional[Found]:
    col = _col("Package", row.package_col)
    if col:
        return Found(col.text[:24], f"Package: {col.text[:24]}")
    for src in row.texts():
        m = _PKG_CHIP.search(src.text) or _PKG_NAMED.search(src.text)
        if m:
            return Found(m.group(1), f"{src.label}: {m.group(1)}")
    return None


_MULT = {"": 1.0, "R": 1.0, "K": 1e3, "MEG": 1e6, "G": 1e9}
_RES = re.compile(r"^(\d+(?:\.\d+)?)(MEG|[RKG])?(\d+)?$", re.I)


def resistance_ohms(value: Optional[str]) -> Optional[float]:
    """ "220K", "4K7", "1MEG", "100", "0R5", "10k Ohm" -> ohms. A bare "M" is
    ambiguous (milli or mega) and, like "600R@100MHz", gives None."""
    if not value:
        return None
    s = re.sub(r"(ohms?|Ω)$", "", re.sub(r"\s+", "", value.strip()), flags=re.I)
    m = _RES.match(s)
    if not m:
        return None
    whole, suffix, frac = m.group(1), (m.group(2) or "").upper(), m.group(3) or ""
    if frac and ("." in whole or not suffix):
        return None
    return float(f"{whole}.{frac}" if frac else whole) * _MULT[suffix]


_AMPS = re.compile(r"(?<![\w.])(\d+(?:[.,]\d+)?)\s*(m|µ|u)?A(?![A-Za-z])")


def rated_current(row: RowText) -> Optional[Found]:
    for src in row.texts():
        m = _AMPS.search(src.text)
        if m:
            scale = 0.001 if m.group(2) == "m" else 1e-6 if m.group(2) in ("µ", "u") else 1.0
            return Found(_tidy(_num(m.group(1)) * scale), f"{src.label}: {m.group(0).strip()}")
    return None


_CONTACT_IV = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)\s*A\s*[,/@]?\s*(\d+(?:\.\d+)?)\s*V(?:AC|DC)?(?![A-Za-z])", re.I)
_CONTACT_VI = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)\s*V(?:AC|DC)?\s*[,/@]?\s*(\d+(?:\.\d+)?)\s*A(?![A-Za-z])", re.I)
_COIL = re.compile(r"coil", re.I)


def contact_rating(row: RowText) -> Optional[Found]:
    """A current and a voltage written together ("5A 250VAC", "30VDC/2A"). A
    lone voltage ("5V SPDT", a coil) is not one; a pair after "coil" is skipped."""
    for src in row.texts():
        for rx, amps_first in ((_CONTACT_IV, True), (_CONTACT_VI, False)):
            for m in rx.finditer(src.text):
                if _COIL.search(src.text[max(0, m.start() - 8):m.start()]):
                    continue
                a, b = float(m.group(1)), float(m.group(2))
                volts, amps = (b, a) if amps_first else (a, b)
                return Found((volts, amps), f"{src.label}: {m.group(0).strip()}")
    return None


_FIT = re.compile(r"^\s*(\d+(?:[.,]\d+)?(?:[eE][-+]?\d+)?)\s*(?:FIT)?\s*$", re.I)


def lambda_ref(row: RowText) -> Optional[Found]:
    col = _col("λ_ref", row.lambda_ref_col)
    m = _FIT.match(col.text) if col else None
    return Found(_num(m.group(1)), f"λ_ref: {col.text}") if m else None


_ALIASES = {"COG": "C0G", "NPO": "NP0"}


def code_tokens(row: RowText) -> dict[str, str]:
    out: dict[str, str] = {}
    for src in row.texts() + [s for s in [_col("Dielectric", row.dielectric_col)] if s]:
        for tok in _TOKEN.findall(src.text):
            out.setdefault(tok, f"{src.label}: {tok}")
    return out


def match_codes(tokens: dict[str, str], codes: Iterable[str]) -> Optional[str]:
    """Evidence for the first of `codes` among `tokens`. Two-letter codes (KS,
    MP, XO ...) must match exactly in upper case; longer ones in any case."""
    upper: dict[str, str] = {}
    for tok, ev in tokens.items():
        upper.setdefault(_ALIASES.get(tok.upper(), tok.upper()), ev)
    for code in codes:
        if len(code) <= 2:
            if code in tokens:
                return tokens[code]
        elif code.upper() in upper:
            return upper[code.upper()]
    return None


def extract(row: RowText) -> RuleFacts:
    return RuleFacts(
        rated_voltage=rated_voltage(row), voltages=voltages(row), rated_power=rated_power(row),
        rated_temperature=rated_temperature(row), ceramic_class=ceramic_class(row),
        long_life=long_life(row), element_count=element_count(row), package=package(row),
        resistance_ohms=resistance_ohms(row.value), rated_current=rated_current(row),
        contact=contact_rating(row), lambda_ref=lambda_ref(row), code_tokens=code_tokens(row),
    )
```

- [ ] **Step 4: Run the tests to verify they pass** — same command. Expected: `62 passed`.

- [ ] **Step 5: Commit**

```bash
git add app/services/bom_enrichment/__init__.py app/services/bom_enrichment/rules.py tests/test_bom_rules.py
git commit -q -F - <<'EOF'
Read ratings, dielectric, package and codes from BOM text

Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>
EOF
```

---

### Task 3: Candidate leaves per base norm — `candidates.py`

**Files:**
- Create: `app/services/bom_enrichment/candidates.py`
- Test: `tests/test_bom_candidates.py`

**Interfaces:**
- Consumes:
  - `sn29500_taxonomy`: `all_keys` and `lookup`, giving `label, maps_to, ambiguous, derives, per_element, band, codes`.
  - `iec62380`: `all_keys` and `lookup`, giving `label, maps_to, ambiguous, derives?, base_rate_source?`.
  - `app.engine.taxonomy`: `all_keys` and `lookup`, giving `family, deprecated?, current_spec?`.
  - `required_mode_input`.
- Produces:
  - `Candidate(key, label, mapping, family, codes, band, per_element, ambiguous, derives, mode_input, led_current, user_base_rate)` with `.key_str`.
  - `CandidateSet(norm, items)` with `.get(str | triple | None)` and `.siblings(c)`.
  - `candidates_for(base_norm)` (cached). Custom gives the non-deprecated IEC 61709 leaves; MILHDBK gives an empty set.

- [ ] **Step 1: Write the failing tests** — `tests/test_bom_candidates.py`

```python
# tests/test_bom_candidates.py
"""Feature 8: the leaves a BOM row may become, per document base norm."""
from app.services.bom_enrichment.candidates import candidates_for


def test_each_base_norm_offers_its_own_leaves():
    assert len(candidates_for("SN29500").items) == 247
    assert len(candidates_for("IEC62380").items) == 151
    # Custom picks IEC 61709 leaves; the two deprecated ones are not offered.
    assert len(candidates_for("Custom").items) == 238
    assert candidates_for("MILHDBK").items == ()


def test_an_sn_leaf_carries_its_codes_and_default_mapping():
    mkt = candidates_for("SN29500").get("capacitor/metallized_film/pet")
    assert mkt.codes == ("MKT",)
    assert mkt.mapping == ("capacitor", "film", "paper_metallized")
    assert mkt.family == "capacitor"
    assert mkt.label == "Metallized film, polyethylene terephthalate (MKT)"


def test_mode_input_and_derives_come_through_the_mapping():
    mdc = candidates_for("SN29500").get(("capacitor", "ceramic", "mdc"))
    assert mdc.mode_input == "ceramic_class"
    assert mdc.derives == {"ceramic_class": "class2_3"}
    elco = candidates_for("SN29500").get("capacitor/aluminium_electrolytic/non_solid")
    assert elco.mode_input == "nominal_voltage_v"


def test_bands_per_element_and_ambiguity():
    sn = candidates_for("SN29500")
    le = sn.get("resistor/carbon_film/le_100k")
    assert le.band == {"parameter": "resistance", "op": "le", "threshold": 100000.0, "unit": "Ω"}
    assert [c.key[2] for c in sn.siblings(le)] == ["le_100k", "gt_100k"]
    assert sn.get("resistor/network/standard").per_element is True
    assert sn.get("transistor/igbt_power/standard").ambiguous is True
    assert sn.get("capacitor/metallized_film/pet").ambiguous is False


def test_iec62380_integrated_circuits_need_die_and_package_rates():
    c = candidates_for("IEC62380").get("ic/mos_standard/linear")
    assert c.user_base_rate is True
    assert c.mapping == ("analog", "cmos", "opamp_comparator_voltage_monitor")
    assert candidates_for("IEC62380").get("capacitor/aluminium/non_solid").user_base_rate is False


def test_custom_leaves_are_their_own_mapping():
    led = candidates_for("Custom").get("opto_emitter/led/standard")
    assert led.mapping == led.key
    assert led.family == "optoelectronic"
    assert led.led_current is True
    assert led.mode_input == "package_type"
    assert candidates_for("Custom").get("other_passive/thermistor/standard") is None  # deprecated


def test_unknown_keys_are_none():
    sn = candidates_for("SN29500")
    assert sn.get("capacitor/nope/nope") is None
    assert sn.get("not-a-triple") is None
    assert sn.get(None) is None
```

- [ ] **Step 2: Run them to verify they fail**

Run: `PYTHONUTF8=1 ../backend-reliability-standards/venv/Scripts/python -m pytest tests/test_bom_candidates.py -q -p no:cacheprovider -p no:warnings`
Expected: `ModuleNotFoundError: No module named 'app.services.bom_enrichment.candidates'`.

- [ ] **Step 3: Create `app/services/bom_enrichment/candidates.py`**

```python
# app/services/bom_enrichment/candidates.py
"""The leaves a BOM row may become, for a document's BASE norm (feature 8).

SN 29500 / IEC 62380 pick from their own data book; Custom picks an IEC 61709
leaf. Built from the modules /failure-rate/base-taxonomy reads, so a candidate
never names a leaf the endpoint does not offer. Each carries what the prompt
and the merge need, plus (via its default IEC 61709 mapping) the family, the
Annex A mode input and whether it has an LED current ratio.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from typing import Optional, Union

from app.engine import taxonomy as iec61709
from app.engine.stages.base import iec62380
from app.engine.stages.modes.iec61709_failuremode import required_mode_input
from app.standards import sn29500_taxonomy

Triple = tuple[str, str, str]


@dataclass(frozen=True)
class Candidate:
    key: Triple                        # the base norm's own triple (Custom: IEC 61709)
    label: str
    mapping: Triple                    # default IEC 61709 leaf (Custom: == key)
    family: str                        # IEC 61709 family of `mapping`
    codes: tuple[str, ...] = ()
    band: Optional[dict] = None        # {"parameter", "op", "threshold", "unit"}
    per_element: bool = False
    ambiguous: bool = False
    derives: dict = field(default_factory=dict)
    mode_input: Optional[str] = None   # Annex A input of `mapping`, e.g. "ceramic_class"
    led_current: bool = False          # `mapping` has an LED/IRED current ratio
    user_base_rate: bool = False       # IEC 62380 IC: lambda_die + lambda_package entered

    @property
    def key_str(self) -> str:
        return "/".join(self.key)


@dataclass(frozen=True)
class CandidateSet:
    norm: str
    items: tuple[Candidate, ...]
    by_key: dict = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "by_key", {c.key: c for c in self.items})

    def get(self, key: Union[str, Triple, None]) -> Optional[Candidate]:
        """A candidate by triple or by its "class/technology/subtype" string."""
        if key is None:
            return None
        if isinstance(key, str):
            key = tuple(p.strip() for p in key.split("/"))  # type: ignore[assignment]
        return self.by_key.get(tuple(key))  # type: ignore[arg-type]

    def siblings(self, c: Candidate) -> list[Candidate]:
        """Candidates sharing c's class and technology (c included), in order."""
        return [x for x in self.items if x.key[:2] == c.key[:2]]


def _mapped_facts(mapping: Triple) -> tuple[str, Optional[str], bool]:
    row = iec61709.lookup(*mapping) or {}
    current = (row.get("current_spec") or {}).get("kind")
    return row.get("family", ""), required_mode_input(*mapping), current == "ratio_led"


def _from_base_module(module) -> tuple[Candidate, ...]:
    out = []
    for key in module.all_keys():
        row = module.lookup(*key)
        mapping = tuple(row["maps_to"])
        family, mode_input, led = _mapped_facts(mapping)
        out.append(Candidate(
            key=tuple(key), label=row["label"], mapping=mapping, family=family,
            codes=tuple(row.get("codes", ())),
            band=dict(row["band"]) if row.get("band") else None,
            per_element=bool(row.get("per_element", False)),
            ambiguous=bool(row.get("ambiguous", False)),
            derives=dict(row.get("derives", {})),
            mode_input=mode_input, led_current=led,
            user_base_rate=row.get("base_rate_source") == "user_die_package",
        ))
    return tuple(out)


def _from_iec61709() -> tuple[Candidate, ...]:
    out = []
    for key in iec61709.all_keys():
        row = iec61709.lookup(*key)
        if row is None or row.get("deprecated"):
            continue
        family, mode_input, led = _mapped_facts(key)
        label = " / ".join(k.replace("_", " ") for k in key)
        out.append(Candidate(key=tuple(key), label=label, mapping=tuple(key), family=family,
                             mode_input=mode_input, led_current=led))
    return tuple(out)


@lru_cache(maxsize=None)
def candidates_for(base_norm: str) -> CandidateSet:
    """The candidate leaves for a document's base norm; empty for a norm with
    no selectable taxonomy (MILHDBK)."""
    if base_norm == "SN29500":
        return CandidateSet(base_norm, _from_base_module(sn29500_taxonomy))
    if base_norm == "IEC62380":
        return CandidateSet(base_norm, _from_base_module(iec62380))
    if base_norm == "Custom":
        return CandidateSet(base_norm, _from_iec61709())
    return CandidateSet(base_norm, ())
```

- [ ] **Step 4: Run the tests to verify they pass** — same command. Expected: `7 passed`.

- [ ] **Step 5: Commit**

```bash
git add app/services/bom_enrichment/candidates.py tests/test_bom_candidates.py
git commit -q -F - <<'EOF'
List the leaves a BOM row may become, per base norm

Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>
EOF
```

---

### Task 4: The batched Claude call and its validation — `ai.py` (D1, D3, D11)

**Files:**
- Create: `app/services/bom_enrichment/ai.py`
- Test: `tests/test_bom_ai.py`

**Interfaces:**
- Consumes:
  - `complete_json` and `LLMNotConfiguredError`, imported into this module; tests replace `ai.complete_json`.
  - `PART_RANGES` and `PART_ENUMS`.
  - `CandidateSet`.
- Produces:
  - `AiField(value, evidence)`.
  - `AiProposal(leaf, confidence, evidence, fields)`.
  - `AiOutcome(proposals, used, error, dropped)`.
  - `AI_FIELDS`.
  - `build_system(cands)` and `build_prompt(rows)`, where the prompt is `"BOM rows:\n" + json`.
  - `validate_response(raw, cands, row_ids) -> (proposals, dropped)`.
  - `async propose(rows, cands) -> AiOutcome`, which never raises.
  - `BATCH_SIZE = 30`.

- [ ] **Step 1: Write the failing tests** — `tests/test_bom_ai.py`

```python
# tests/test_bom_ai.py
"""Feature 8 (D1, D3, D11): the batched Claude call and the validation of its
answer. complete_json is replaced in the ai module's namespace, so no test
touches the network or needs a key."""
import asyncio
import json

import pytest

import app.services.bom_enrichment.ai as ai
from app.services.bom_enrichment.candidates import candidates_for
from app.services.llm_client import LLMNotConfiguredError

SN = candidates_for("SN29500")


def _rows(n):
    return [{"id": f"r{i}", "value": "10K", "description": "Carbon film resistor"} for i in range(n)]


def _validate(item):
    props, dropped = ai.validate_response({"rows": [item]}, SN, {item["id"]})
    return props.get(item["id"]), dropped


def test_a_valid_answer_is_kept():
    p, dropped = _validate({"id": "r0", "leaf": "capacitor/ceramic/mdc", "confidence": "HIGH",
                            "evidence": "MLCC X7R",
                            "fields": {"ratedVoltage": {"value": 50, "evidence": "50V"},
                                       "ceramicClass": {"value": "Class2_3", "evidence": "X7R"},
                                       "package": {"value": "0603", "evidence": "0603"}}})
    assert dropped == 0
    assert p.leaf == "capacitor/ceramic/mdc" and p.confidence == "high"
    assert p.fields["ratedVoltage"].value == 50.0
    assert p.fields["ceramicClass"].value == "class2_3"
    assert p.fields["package"].value == "0603"


def test_a_leaf_outside_the_document_taxonomy_is_dropped():
    p, dropped = _validate({"id": "r0", "leaf": "capacitor/ceramic/standard", "confidence": "high"})
    assert p.leaf is None and dropped == 1        # a 61709 key, not an SN leaf


@pytest.mark.parametrize("key, value", [
    ("ratedVoltage", 0.1), ("ratedVoltage", 50_000), ("ratedVoltage", -5), ("ratedVoltage", True),
    ("ratedVoltage", "fifty"), ("ratedPower", 2000), ("ratedTemperature", 20),
    ("elementCount", 2.5), ("elementCount", 65), ("ledCurrent", 20), ("contactCurrent", 500),
    ("ceramicClass", "class4"), ("qualityGrade", "GP"), ("material", "ge"),
    ("package", "x" * 30), ("lambdaRef", 10), ("colour", "red"),
])
def test_invalid_values_are_dropped_and_counted(key, value):
    p, dropped = _validate({"id": "r0", "leaf": None, "confidence": "low",
                            "fields": {key: {"value": value, "evidence": "e"}}})
    assert p.fields == {} and dropped == 1


def test_numbers_may_arrive_as_strings_and_bare_values():
    p, _ = _validate({"id": "r0", "confidence": "low",
                      "fields": {"ratedVoltage": "63", "elementCount": {"value": 8.0}}})
    assert p.fields["ratedVoltage"].value == 63.0 and p.fields["ratedVoltage"].evidence == ""
    assert p.fields["elementCount"].value == 8


def test_long_life_needs_evidence():
    no_ev, dropped = _validate({"id": "r0", "confidence": "low",
                                "fields": {"qualityGrade": {"value": "LL", "evidence": ""}}})
    assert "qualityGrade" not in no_ev.fields and dropped == 1
    with_ev, _ = _validate({"id": "r0", "confidence": "low",
                            "fields": {"qualityGrade": {"value": "ll", "evidence": "Nichicon UHE long-life series"}}})
    assert with_ev.fields["qualityGrade"].value == "LL"


def test_unknown_confidence_is_low_and_foreign_ids_are_ignored():
    props, _ = ai.validate_response(
        [{"id": "r0", "confidence": "certain"}, {"id": "zzz", "leaf": None}], SN, {"r0"})
    assert props["r0"].confidence == "low"
    assert "zzz" not in props


def test_garbage_is_no_proposals():
    assert ai.validate_response("nope", SN, {"r0"}) == ({}, 0)
    assert ai.validate_response({"rows": "x"}, SN, {"r0"}) == ({}, 0)


def test_the_system_prompt_lists_the_leaves_and_the_voltage_rule():
    system = ai.build_system(SN)
    assert "capacitor/metallized_film/pet | Metallized film, polyethylene terephthalate (MKT) | codes MKT" in system
    assert "resistor/carbon_film/le_100k | Carbon film, <= 100 kOhm | resistance <= 100000 Ω" in system
    assert "NEVER a relay coil voltage, a regulator's output voltage, or a Zener/TVS working voltage" in system


def _stub(monkeypatch, answer):
    calls = []

    async def fake(prompt, *, system=None, max_tokens=1024):
        rows = json.loads(prompt.split("\n", 1)[1])
        calls.append([r["id"] for r in rows])
        return answer(rows)

    monkeypatch.setattr(ai, "complete_json", fake)
    return calls


def test_rows_go_in_batches_of_at_most_thirty(monkeypatch):
    calls = _stub(monkeypatch, lambda rows: {"rows": [
        {"id": r["id"], "leaf": "resistor/carbon_film/le_100k", "confidence": "high"} for r in rows]})
    out = asyncio.run(ai.propose(_rows(65), SN))
    assert [len(c) for c in sorted(calls, key=len, reverse=True)] == [30, 30, 5]
    assert out.used is True and out.error is None
    assert len(out.proposals) == 65


def test_no_api_key_means_rules_only(monkeypatch):
    async def fake(*a, **k):
        raise LLMNotConfiguredError("no key")

    monkeypatch.setattr(ai, "complete_json", fake)
    out = asyncio.run(ai.propose(_rows(3), SN))
    assert out.used is False and out.proposals == {}
    assert out.error == "ANTHROPIC_API_KEY is not configured"


def test_a_failed_call_is_reported_not_raised(monkeypatch):
    async def fake(*a, **k):
        raise RuntimeError("rate limited")

    monkeypatch.setattr(ai, "complete_json", fake)
    out = asyncio.run(ai.propose(_rows(3), SN))
    assert out.used is False and out.error == "AI call failed: rate limited"


def test_nothing_to_ask_makes_no_call(monkeypatch):
    calls = _stub(monkeypatch, lambda rows: {"rows": []})
    assert asyncio.run(ai.propose([], SN)).used is False
    assert calls == []
```

- [ ] **Step 2: Run them to verify they fail**

Run: `PYTHONUTF8=1 ../backend-reliability-standards/venv/Scripts/python -m pytest tests/test_bom_ai.py -q -p no:cacheprovider -p no:warnings`
Expected: `ModuleNotFoundError: No module named 'app.services.bom_enrichment.ai'`.

- [ ] **Step 3: Create `app/services/bom_enrichment/ai.py`**

```python
# app/services/bom_enrichment/ai.py
"""The Claude half of the hybrid BOM prefill (feature 8, D1, D3, D8, D11).

One call per BATCH_SIZE distinct rows: Claude picks a leaf from the document's
own candidates and reads ratings from the text and its MPN knowledge. The
answer is untrusted (D3) and validated field by field. propose() never raises:
no key or a failed call reports used=False and the error (D11).
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
from dataclasses import dataclass, field
from typing import Any, Optional

from app.models.part_data import PART_ENUMS, PART_RANGES
from app.services.bom_enrichment.candidates import CandidateSet
from app.services.llm_client import LLMNotConfiguredError, complete_json

logger = logging.getLogger(__name__)

BATCH_SIZE = 30          # rows per call (D1 caps it at 60; llm_client times out at 90 s)
MAX_CONCURRENCY = 4
MAX_TOKENS = 8000
MAX_EVIDENCE = 200

#: The fields Claude may propose, as the prompt describes them. No lambdaRef:
#: a base rate is typed, never inferred.
AI_FIELDS: dict[str, str] = {
    "ratedVoltage": "V. Capacitor rated voltage; transistor U_CE,max or V_DS,max; analog IC maximum "
                    "supply voltage from the MPN's datasheet. NEVER a relay coil voltage, a regulator's "
                    "output voltage, or a Zener/TVS working voltage.",
    "ratedPower": "W. Resistor rated power only.",
    "ratedTemperature": "°C. Maximum rated or operating temperature (the upper end of a range).",
    "ceramicClass": "\"class1\" (C0G/NP0) or \"class2_3\" (X7R, X5R, X6S, Y5V, Z5U). Ceramic capacitors only.",
    "qualityGrade": "\"LL\" only when the text says long life / LL, or the MPN is a known long-life "
                    "series; the evidence must name it. Never \"GP\".",
    "elementCount": "Integer. Number of resistor elements in a network or array.",
    "package": "Package or case code as written, e.g. \"0603\", \"SOT-23\", \"TO-220\".",
    "ledCurrent": "A. LED rated forward current.",
    "contactVoltage": "V. Relay or switch CONTACT rated voltage (not the coil).",
    "contactCurrent": "A. Relay or switch CONTACT rated current.",
    "relayConstruction": "\"plastic\" or \"metal_glass_ceramic\". Relay body.",
    "packageType": "\"window\" or \"fibre\". Optoelectronic package.",
    "material": "\"si\" or \"gaas\". Microwave diode semiconductor material.",
}
_INT_FIELDS = {"elementCount"}


@dataclass(frozen=True)
class AiField:
    value: Any
    evidence: str


@dataclass(frozen=True)
class AiProposal:
    leaf: Optional[str]                 # "class/technology/subtype", validated
    confidence: str                     # "high" | "medium" | "low"
    evidence: str
    fields: dict[str, AiField] = field(default_factory=dict)


@dataclass
class AiOutcome:
    proposals: dict[str, AiProposal]    # row id -> proposal
    used: bool                          # at least one call succeeded
    error: Optional[str] = None
    dropped: int = 0                    # values validation threw away


def build_system(cands: CandidateSet) -> str:
    lines = []
    for c in cands.items:
        extra = []
        if c.codes:
            extra.append("codes " + ",".join(c.codes))
        if c.band:
            b = c.band
            extra.append(f"{b['parameter']} {'<=' if b['op'] == 'le' else '>'} {b['threshold']:g} {b['unit']}")
        if c.per_element:
            extra.append("per element")
        lines.append(f"{c.key_str} | {c.label}" + (f" | {'; '.join(extra)}" if extra else ""))
    fields = "\n".join(f"- {k}: {hint}" for k, hint in AI_FIELDS.items())
    return (
        "You read rows of an electronics Bill of Materials and prepare them for a "
        f"reliability prediction under {cands.norm}.\n\n"
        "For EACH row:\n"
        "1. Pick the ONE best-matching component type from the list below, by its key "
        "(class/technology/subtype), or null when none fits. Use the value, part type, "
        "description, manufacturer and MPN. Give a confidence: \"high\" only when the row "
        "clearly identifies the type, else \"medium\" or \"low\".\n"
        "2. Fill only the fields you can support, each with a short evidence string "
        "(the words you read, or the MPN fact you know). Leave a field out rather than guess.\n\n"
        f"Fields:\n{fields}\n\n"
        "Component types (key | label | notes):\n" + "\n".join(lines) + "\n\n"
        "Answer with JSON only, no prose:\n"
        "{\"rows\": [{\"id\": \"r0\", \"leaf\": \"capacitor/ceramic/mdc\", \"confidence\": \"high\", "
        "\"evidence\": \"MLCC X7R\", \"fields\": {\"ratedVoltage\": {\"value\": 50, \"evidence\": \"50V\"}}}]}"
    )


def build_prompt(rows: list[dict[str, Any]]) -> str:
    return "BOM rows:\n" + json.dumps(rows, ensure_ascii=False)


def _evidence(v: Any) -> str:
    return v.strip()[:MAX_EVIDENCE] if isinstance(v, str) else ""


def _number(v: Any) -> Optional[float]:
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        return None
    try:
        n = float(v.strip().replace(",", ".")) if isinstance(v, str) else float(v)
    except ValueError:
        return None
    return n if math.isfinite(n) else None


def _validate_field(key: str, raw: Any) -> Optional[AiField]:
    value, evidence = (raw.get("value"), _evidence(raw.get("evidence"))) if isinstance(raw, dict) else (raw, "")
    if key in PART_RANGES:
        n = _number(value)
        if n is None or (key in _INT_FIELDS and n != int(n)):
            return None
        lo, hi = PART_RANGES[key]
        return AiField(int(n) if key in _INT_FIELDS else n, evidence) if lo <= n <= hi else None
    if key in PART_ENUMS:
        match = next((a for a in PART_ENUMS[key]
                      if isinstance(value, str) and a.lower() == value.strip().lower()), None)
        if match is None or (key == "qualityGrade" and not evidence):     # D3/D7: LL cites evidence
            return None
        return AiField(match, evidence)
    if key == "package" and isinstance(value, str) and 0 < len(value.strip()) <= 24:
        return AiField(value.strip(), evidence)
    return None


def validate_response(raw: Any, cands: CandidateSet, row_ids: set[str]) -> tuple[dict[str, AiProposal], int]:
    """Keep only what D3 allows: (proposals by row id, number of values dropped)."""
    items = raw.get("rows") if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        return {}, 0
    out: dict[str, AiProposal] = {}
    dropped = 0
    for item in items:
        if not isinstance(item, dict) or item.get("id") not in row_ids:
            continue
        leaf = item.get("leaf")
        if leaf is not None:
            cand = cands.get(leaf) if isinstance(leaf, str) else None
            dropped += cand is None
            leaf = cand.key_str if cand else None
        conf = str(item.get("confidence") or "").strip().lower()
        fields: dict[str, AiField] = {}
        raw_fields = item.get("fields") if isinstance(item.get("fields"), dict) else {}
        for key, val in raw_fields.items():
            ok = _validate_field(key, val) if key in AI_FIELDS else None
            if ok is None:
                dropped += 1
            else:
                fields[key] = ok
        out[item["id"]] = AiProposal(leaf=leaf, confidence=conf if conf in ("high", "medium", "low") else "low",
                                     evidence=_evidence(item.get("evidence")), fields=fields)
    return out, dropped


async def propose(rows: list[dict[str, Any]], cands: CandidateSet) -> AiOutcome:
    """Ask Claude about `rows` (dicts with a unique "id"), BATCH_SIZE at a time."""
    if not rows:
        return AiOutcome({}, used=False)
    system = build_system(cands)
    gate = asyncio.Semaphore(MAX_CONCURRENCY)

    async def one(batch: list[dict[str, Any]]):
        async with gate:
            try:
                raw = await complete_json(build_prompt(batch), system=system, max_tokens=MAX_TOKENS)
            except LLMNotConfiguredError:
                return None, "ANTHROPIC_API_KEY is not configured"
            except Exception as e:  # network, rate limit, truncation, bad JSON
                logger.error("BOM prefill AI batch failed: %s", e)
                return None, f"AI call failed: {e}"
            return validate_response(raw, cands, {r["id"] for r in batch}), None

    batches = [rows[i:i + BATCH_SIZE] for i in range(0, len(rows), BATCH_SIZE)]
    outcome = AiOutcome({}, used=False)
    for ok, err in await asyncio.gather(*(one(b) for b in batches)):
        if ok is None:
            outcome.error = outcome.error or err
            continue
        outcome.used = True
        outcome.proposals.update(ok[0])
        outcome.dropped += ok[1]
    return outcome
```

- [ ] **Step 4: Run the tests to verify they pass** — same command. Expected: `28 passed`.

- [ ] **Step 5: Commit**

```bash
git add app/services/bom_enrichment/ai.py tests/test_bom_ai.py
git commit -q -F - <<'EOF'
Ask Claude for each BOM row's leaf and ratings, and validate the answer

Batches of 30 distinct rows; invalid values are dropped (D3); no key or a
failed call degrades to rules only (D11).

Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>
EOF
```

---

### Task 5: Per-row merge — `merge.py` (D2, D5, D6, D7, D8)

**Files:**
- Create: `app/services/bom_enrichment/merge.py`
- Test: `tests/test_bom_merge.py`

**Interfaces:**
- Consumes: `RuleFacts`, `RowText`, `Found` and `match_codes`; `Candidate` and `CandidateSet`; `AiField` and `AiProposal`; `PART_RANGES` and `PART_ENUMS`.
- Produces:
  - `BomRow(name, text, part_type, part_type_family)`.
  - `RowPrefill`, with these fields:
    - `request_set`: the keys to set, from `base_component`, `component`, `element_count`, `failure_mode`, `lambda_ref` and `needs_review`.
    - `request_drop`: the hint keys to delete.
    - `part_data` and `mapping_confirmed`.
    - `review_reasons`, `leaf_found`, `ratings_filled` and `dropped`.
  - `merge_row(row, facts, ai, cands, *, base_norm) -> RowPrefill`.
  - `PART_LABEL` and `NORM_LABEL`.
- Rules:
  - **Leaf.** The leaf is a unique SN code match, else a unique leaf whose `derives.ceramic_class` equals the dielectric's class, else the AI's pick. A value band (resistance from Value; current for EMC inductors) then fixes the subtype.
  - **Part Type check.** A Part Type family that is neither the leaf's family nor in `COMPATIBLE_FAMILIES` is flagged.
  - **Auto-confirm** needs a data-book base, a non-ambiguous leaf, high confidence and no note (D6).

- [ ] **Step 1: Write the failing tests** — `tests/test_bom_merge.py`

```python
# tests/test_bom_merge.py
"""Feature 8 (D2, D5-D8): the per-row merge. Real candidate sets; the AI
proposal is hand-built as ai.validate_response would return it."""
from app.services.bom_enrichment.ai import AiField, AiProposal
from app.services.bom_enrichment.candidates import candidates_for
from app.services.bom_enrichment.merge import BomRow, merge_row
from app.services.bom_enrichment.rules import RowText, extract


def T(cc, t, s):
    return {"component_class": cc, "technology": t, "subtype": s}


def run(value, desc, *, norm="SN29500", ai=None, part_type=None, family=None, **cols):
    row = BomRow(name="X1", text=RowText(value=value, description=desc, **cols),
                 part_type=part_type, part_type_family=family)
    return merge_row(row, extract(row.text), ai, candidates_for(norm), base_norm=norm)


def prop(leaf, confidence="high", **fields):
    return AiProposal(leaf=leaf, confidence=confidence, evidence="AI reason",
                      fields={k: AiField(v, f"AI: {v}") for k, v in fields.items()})


# --- the leaf ------------------------------------------------------------------

def test_an_sn_code_picks_the_leaf_and_confirms_the_mapping():
    out = run("100nF", "Film capacitor MKT 63V", family="capacitor")
    assert out.part_data["leaf"] == {"value": T("capacitor", "metallized_film", "pet"),
                                     "source": "rule", "evidence": "Description: MKT", "confidence": "high"}
    assert out.request_set["base_component"] == T("capacitor", "metallized_film", "pet")
    assert out.request_set["component"] == T("capacitor", "film", "paper_metallized")
    assert out.request_drop == ("parsed_family", "parsed_base_class", "parsed_base_technology")
    assert out.mapping_confirmed is True
    assert out.part_data["mapping"]["value"] == T("capacitor", "film", "paper_metallized")
    assert out.part_data["ratedVoltage"]["value"] == 63
    assert out.review_reasons == [] and out.request_set["needs_review"] is False


def test_an_x7r_mlcc_gets_its_class_and_the_derived_mode_input():
    out = run("10pF", "MLCC, 0603, X7R, 50V", family="capacitor")
    assert out.request_set["base_component"] == T("capacitor", "ceramic", "mdc")
    assert out.part_data["ceramicClass"]["value"] == "class2_3"
    assert out.part_data["package"]["value"] == "0603"
    assert out.request_set["failure_mode"] == {"ceramic_class": "class2_3"}   # P4
    assert out.ratings_filled == 2                                            # not type/package


def test_iec62380_picks_the_ceramic_leaf_from_the_dielectric():
    out = run("100nF 50V", "Ceramic capacitor X7R", norm="IEC62380", family="capacitor")
    assert out.request_set["base_component"] == T("capacitor", "ceramic", "class2_non_defined_tc")


def test_the_rule_leaf_beats_the_ai_and_flags_the_row():
    out = run("100nF", "Film capacitor MKT 63V", family="capacitor",
              ai=prop("capacitor/metallized_film/polypropylene"))
    assert out.part_data["leaf"]["value"] == T("capacitor", "metallized_film", "pet")
    assert out.part_data["leaf"]["conflict"]["value"] == T("capacitor", "metallized_film", "polypropylene")
    assert out.mapping_confirmed is False
    assert out.review_reasons == ["Part type: BOM text says 'Metallized film, polyethylene terephthalate "
                                  "(MKT)'; AI suggested 'Metallized film, polypropylene (MKP)'"]


def test_a_high_confidence_ai_leaf_is_written_in_and_confirmed():
    out = run("470uF", "Aluminium electrolytic non-solid 25V long life", family="capacitor",
              ai=prop("capacitor/aluminium_electrolytic/non_solid"))
    assert out.part_data["leaf"]["source"] == "ai" and out.mapping_confirmed is True
    assert out.part_data["qualityGrade"] == {"value": "LL", "source": "rule",
                                             "evidence": "Description: long life", "confidence": "high"}


def test_low_confidence_and_ambiguous_leaves_wait_for_the_user():
    low = run("LM358", "Analog / logic / power IC", ai=prop("analog/opamp_bipolar_bifet/t2_30_300", "medium"))
    assert low.mapping_confirmed is False
    assert low.review_reasons == ["Part type: AI picked this type with medium confidence"]
    amb = run("IKW40N120", "IGBT 1200V", ai=prop("transistor/igbt_power/standard"))
    assert amb.mapping_confirmed is False and amb.review_reasons == []


def test_the_value_band_fixes_the_subtype():
    out = run("220K", "Carbon film resistor 0.25W", family="resistor", ai=prop("resistor/carbon_film/le_100k"))
    assert out.request_set["base_component"] == T("resistor", "carbon_film", "gt_100k")
    assert out.part_data["leaf"]["conflict"]["value"] == T("resistor", "carbon_film", "le_100k")
    assert "puts it in 'Carbon film, > 100 kOhm'" in out.review_reasons[0]


def test_a_contradicting_part_type_is_flagged_but_a_tvs_diode_is_not():
    bad = run("10K", "Resistor", part_type="Resistor", family="resistor", ai=prop("capacitor/ceramic/mdc"))
    assert bad.review_reasons == ["Part type: Part Type 'Resistor' does not match "
                                  "'Ceramic, medium dielectric constant (MDK: X7R, X5R)'"]
    tvs = run("5V ESD", "Transient-voltage-suppression diode", part_type="TVS", family="other_passive",
              ai=prop("diode/limiting_suppressor/standard"))
    assert tvs.review_reasons == []


def test_no_leaf_keeps_the_parser_hints_and_asks_for_review():
    out = run("TJA1051", "CAN transceiver module")
    assert out.leaf_found is False and out.request_drop == ()
    assert "base_component" not in out.request_set and out.request_set["needs_review"] is True
    assert out.review_reasons == ["No SN 29500 type found for this row"]


def test_element_count_lands_on_per_element_leaves_only():
    net = run("10K", "Thick-film resistor network 8 elements", family="resistor", ai=prop("resistor/network/standard"))
    assert net.request_set["element_count"] == 8
    one = run("10K", "Resistor 4x spare", family="resistor", ai=prop("resistor/metal_film/standard"))
    assert "element_count" not in one.request_set and "elementCount" not in one.part_data


# --- D8: a voltage is a rating only where it is one ----------------------------------

def test_a_relay_coil_voltage_is_never_a_rating():
    out = run("5V SPDT", "PCB signal relay", norm="Custom", family="relay", ai=prop("relay/general_purpose/standard"))
    assert "ratedVoltage" not in out.part_data and "contactVoltage" not in out.part_data


def test_a_regulator_output_is_refused_but_ai_maxima_are_kept():
    leaf = "analog/all_tech/power_amp_regulator_le_1w"
    out = run("LM7805", "5V LDO regulator", norm="Custom", ai=prop(leaf, ratedVoltage=5))
    assert "ratedVoltage" not in out.part_data and "printed on the row" in out.dropped[0]
    ok = run("LM7805", "5V LDO regulator", norm="Custom", ai=prop(leaf, ratedVoltage=35))
    assert ok.part_data["ratedVoltage"]["value"] == 35 and ok.part_data["ratedVoltage"]["source"] == "ai"
    bjt = run("BC847B", "NPN/PNP BJT, SOT-23 45V", family="discrete_semi",
              ai=prop("transistor/bipolar_universal/standard", ratedVoltage=45))
    assert bjt.part_data["ratedVoltage"]["source"] == "ai"        # a rule never reads it (D8)


def test_a_zener_power_and_a_fuse_current_go_nowhere():
    zener = run("BZX84C3V3", "Zener diode, 350mW", family="discrete_semi", ai=prop("diode/zener/voltage_protection"))
    assert "ratedPower" not in zener.part_data and "ratedVoltage" not in zener.part_data
    fuse = run("500mA", "Fast-blow fuse, 1206", family="other_passive", ai=prop("other_passive/fuse/standard"))
    assert set(fuse.part_data) == {"leaf", "mapping", "package"}


# --- D2 on a field; Custom; LEDs; relays ----------------------------------------------

def test_the_rule_value_wins_and_both_are_recorded():
    out = run("10pF", "MLCC, 0603, X7R, 50V", family="capacitor", ai=prop("capacitor/ceramic/mdc", ratedVoltage=63))
    assert out.part_data["ratedVoltage"]["value"] == 50
    assert out.part_data["ratedVoltage"]["conflict"] == {"value": 63, "source": "ai", "evidence": "AI: 63"}
    assert out.review_reasons == ["Rated voltage: BOM text says 50 V; AI says 63 V"]
    agree = run("10pF", "MLCC, 0603, X7R, 50V", family="capacitor", ai=prop("capacitor/ceramic/mdc", ratedVoltage=50.0))
    assert agree.review_reasons == []


def test_custom_writes_the_iec61709_leaf_and_the_lambda_ref_column():
    out = run("10K", "Metal film resistor", norm="Custom", family="resistor",
              ai=prop("resistor/metal_film/standard"), lambda_ref_col="0.2")
    assert out.request_set["component"] == T("resistor", "metal_film", "standard")
    assert out.request_set["lambda_ref"] == 0.2 and "base_component" not in out.request_set
    assert out.mapping_confirmed is False and "mapping" not in out.part_data


def test_led_current_and_package_type_apply_only_where_the_leaf_takes_them():
    led = run("Red", "SMD LED, 0603, 20 mA", norm="Custom", family="optoelectronic",
              ai=prop("opto_emitter/led/standard", packageType="window"))
    assert led.part_data["ledCurrent"]["value"] == 0.02 and led.part_data["packageType"]["value"] == "window"
    other = run("Red", "SMD LED", norm="Custom", ai=prop("resistor/metal_film/standard", packageType="window"))
    assert "packageType" not in other.part_data


def test_relay_contact_ratings_and_an_out_of_range_power():
    relay = run("G2R-1", "Power relay, contacts 5A 250VAC", norm="Custom", family="relay",
                ai=prop("relay/general_purpose/standard", relayConstruction="plastic"))
    assert (relay.part_data["contactVoltage"]["value"], relay.part_data["contactCurrent"]["value"]) == (250, 5)
    assert relay.part_data["relayConstruction"]["source"] == "ai"
    big = run("10K", "Resistor 5kW", family="resistor", ai=prop("resistor/metal_film/standard"))
    assert "ratedPower" not in big.part_data
```

- [ ] **Step 2: Run them to verify they fail**

Run: `PYTHONUTF8=1 ../backend-reliability-standards/venv/Scripts/python -m pytest tests/test_bom_merge.py -q -p no:cacheprovider -p no:warnings`
Expected: `ModuleNotFoundError: No module named 'app.services.bom_enrichment.merge'`.

- [ ] **Step 3: Create `app/services/bom_enrichment/merge.py`**

```python
# app/services/bom_enrichment/merge.py
"""Per-row merge of rule facts and the AI proposal (feature 8, D2, D5-D8).

Decides the leaf (a rule pick beats the AI's; a value band fixes the subtype),
every part-data field (each scoped to the parts it applies to, D8), the
draft-request patch, the mapping auto-confirm (D6) and the review reasons.
Pure: pipeline.py runs the rules and the AI first.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from app.models.part_data import PART_ENUMS, PART_RANGES
from app.services.bom_enrichment.ai import AiField, AiProposal
from app.services.bom_enrichment.candidates import Candidate, CandidateSet
from app.services.bom_enrichment.rules import Found, RuleFacts, RowText, match_codes

DATA_BOOK_NORMS = ("SN29500", "IEC62380")
NORM_LABEL = {"SN29500": "SN 29500", "IEC62380": "IEC 62380", "Custom": "IEC 61709"}
HINT_KEYS = ("parsed_family", "parsed_base_class", "parsed_base_technology")
AI_VOLTAGE_CLASSES = {"transistor", "analog", "analog_hf"}

#: Part-Type family -> leaf families that do not contradict it. The Part-Type
#: table speaks IEC 62380 (a TVS is a protection device, an NTC a resistor).
COMPATIBLE_FAMILIES: dict[str, set[str]] = {
    "other_passive": {"discrete_semi"},     # TVS / suppressor diodes
    "resistor": {"other_passive"},          # thermistors
    "inductor": {"other_passive"},          # ferrite beads as filters
    "energy_device": {"ic"},                # DC-DC converters as regulators
}

PART_LABEL: dict[str, str] = {
    "leaf": "Part type", "mapping": "IEC 61709 mapping", "elementCount": "Element count",
    "lambdaRef": "λ_ref", "ratedVoltage": "Rated voltage", "ratedPower": "Rated power",
    "ratedTemperature": "Rated temperature", "ceramicClass": "Ceramic class",
    "qualityGrade": "Quality grade", "package": "Package", "ledCurrent": "LED rated current",
    "contactVoltage": "Contact voltage", "contactCurrent": "Contact current",
    "relayConstruction": "Relay construction", "packageType": "Package type",
    "material": "Material",
}
_UNIT = {"ratedVoltage": "V", "contactVoltage": "V", "ratedPower": "W", "ratedTemperature": "°C",
         "ledCurrent": "A", "contactCurrent": "A", "lambdaRef": "FIT"}


@dataclass(frozen=True)
class BomRow:
    name: str
    text: RowText
    part_type: Optional[str] = None
    part_type_family: Optional[str] = None    # from bom_parser's deterministic table


@dataclass
class RowPrefill:
    request_set: dict[str, Any]
    request_drop: tuple[str, ...]
    part_data: dict[str, dict[str, Any]]
    mapping_confirmed: bool
    review_reasons: list[str]
    leaf_found: bool
    ratings_filled: int
    dropped: list[str] = field(default_factory=list)


def fmt(key: str, value: Any) -> str:
    unit = _UNIT.get(key)
    shown = f"{value:g}" if isinstance(value, float) else str(value)
    return f"{shown} {unit}" if unit else shown


def _triple(t: tuple[str, str, str]) -> dict[str, str]:
    return {"component_class": t[0], "technology": t[1], "subtype": t[2]}


def _same(a: Any, b: Any) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
        return abs(a - b) <= 0.01 * max(abs(a), abs(b))
    return a == b


def _valid(key: str, value: Any) -> bool:
    if key in PART_RANGES:
        lo, hi = PART_RANGES[key]
        return isinstance(value, (int, float)) and not isinstance(value, bool) and lo <= value <= hi
    if key in PART_ENUMS:
        return value in PART_ENUMS[key]
    return value is not None


def _field(value: Any, source: str, evidence: str, confidence: str) -> dict[str, Any]:
    return {"value": value, "source": source, "evidence": evidence, "confidence": confidence}


def _rule_leaf(facts: RuleFacts, cands: CandidateSet) -> Optional[tuple[Candidate, str]]:
    hits = [(c, ev) for c in cands.items if c.codes
            for ev in [match_codes(facts.code_tokens, c.codes)] if ev]
    if len(hits) == 1:
        return hits[0]
    if not hits and facts.ceramic_class:
        derived = [c for c in cands.items if c.derives.get("ceramic_class") == facts.ceramic_class.value]
        if len(derived) == 1:
            return derived[0], facts.ceramic_class.evidence
    return None


def _band_value(c: Candidate, facts: RuleFacts) -> Optional[float]:
    param = (c.band or {}).get("parameter")
    if param == "resistance":
        return facts.resistance_ohms
    if param == "current" and facts.rated_current is not None:
        return float(facts.rated_current.value)  # type: ignore[arg-type]
    return None


def _in_band(band: dict, v: float) -> bool:
    return v <= band["threshold"] if band["op"] == "le" else v > band["threshold"]


def _rule_values(facts: RuleFacts) -> dict[str, Optional[Found]]:
    u = i = None
    if facts.contact is not None:
        volts, amps = facts.contact.value  # type: ignore[misc]
        u, i = Found(volts, facts.contact.evidence), Found(amps, facts.contact.evidence)
    return {
        "ratedVoltage": facts.rated_voltage, "ratedPower": facts.rated_power,
        "ratedTemperature": facts.rated_temperature, "ceramicClass": facts.ceramic_class,
        "qualityGrade": facts.long_life, "elementCount": facts.element_count,
        "package": facts.package, "ledCurrent": facts.rated_current,
        "contactVoltage": u, "contactCurrent": i, "lambdaRef": facts.lambda_ref,
    }


def _scope(key: str, family: Optional[str], leaf: Optional[Candidate], base_norm: str, *, ai: bool) -> bool:
    """Does field `key` apply to this part? (D8, spec section 5.)"""
    if key == "ratedVoltage":
        return family == "capacitor" or (ai and leaf is not None and (
            leaf.mapping[0] in AI_VOLTAGE_CLASSES or leaf.key[0] in AI_VOLTAGE_CLASSES))
    rules = {
        "ratedPower": family == "resistor",
        "ratedTemperature": family is not None,
        "ceramicClass": family == "capacitor",
        "qualityGrade": family == "capacitor",
        "elementCount": leaf is not None and leaf.per_element,
        "package": True,
        "ledCurrent": leaf is not None and leaf.led_current,
        "contactVoltage": family in ("relay", "switch"),
        "contactCurrent": family in ("relay", "switch"),
        "relayConstruction": family == "relay",
        "packageType": leaf is not None and leaf.mode_input == "package_type",
        "material": leaf is not None and leaf.mode_input == "material",
        "lambdaRef": base_norm == "Custom" and not ai,
    }
    return rules.get(key, False)


def merge_row(row: BomRow, facts: RuleFacts, ai: Optional[AiProposal],
              cands: CandidateSet, *, base_norm: str) -> RowPrefill:
    part: dict[str, dict[str, Any]] = {}
    dropped: list[str] = []
    notes: list[str] = []
    leaf_field: dict[str, Any] = {}

    # -- leaf: rule beats AI (D2); the value band fixes the subtype (D5) ------
    rule_pick = _rule_leaf(facts, cands)
    ai_leaf = cands.get(ai.leaf) if ai and ai.leaf else None
    leaf: Optional[Candidate] = None
    if rule_pick:
        leaf, ev = rule_pick
        leaf_field = _field(_triple(leaf.key), "rule", ev, "high")
        if ai_leaf and ai_leaf.key != leaf.key:
            notes.append(f"BOM text says '{leaf.label}'; AI suggested '{ai_leaf.label}'")
            leaf_field["conflict"] = {"value": _triple(ai_leaf.key), "source": "ai", "evidence": ai.evidence}
    elif ai_leaf:
        leaf = ai_leaf
        leaf_field = _field(_triple(leaf.key), "ai", ai.evidence or "AI", ai.confidence)
        if ai.confidence != "high":
            notes.append(f"AI picked this type with {ai.confidence} confidence")
    if leaf is not None and leaf.band:
        v = _band_value(leaf, facts)
        hit = next((s for s in cands.siblings(leaf) if s.band and _in_band(s.band, v)), None) \
            if v is not None else None
        if hit is not None and hit.key != leaf.key:
            by = "AI" if leaf_field["source"] == "ai" else "the BOM text"
            notes.append(f"The value '{row.text.value}' puts it in '{hit.label}'; {by} picked '{leaf.label}'")
            leaf_field = {**_field(_triple(hit.key), "rule", f"Value: {row.text.value} (value band)", "high"),
                          "conflict": {"value": _triple(leaf.key), "source": leaf_field["source"],
                                       "evidence": leaf_field["evidence"]}}
            leaf = hit
    if leaf is not None and row.part_type_family and leaf.family != row.part_type_family \
            and leaf.family not in COMPATIBLE_FAMILIES.get(row.part_type_family, set()):
        notes.append(f"Part Type '{row.part_type}' does not match '{leaf.label}'")
    if leaf is not None:
        if notes:
            leaf_field["note"] = "; ".join(notes)
        part["leaf"] = leaf_field

    # -- fields: rule beats AI, each scoped to the parts it applies to --------
    family = leaf.family if leaf else row.part_type_family
    rules = _rule_values(facts)
    ai_fields: dict[str, AiField] = ai.fields if ai else {}
    for key in list(rules) + [k for k in ai_fields if k not in rules]:
        r = rules.get(key)
        if r is not None and not (_scope(key, family, leaf, base_norm, ai=False) and _valid(key, r.value)):
            r = None
        a = ai_fields.get(key)
        if a is not None and not (_scope(key, family, leaf, base_norm, ai=True) and _valid(key, a.value)):
            a = None
        if a is not None and key == "ratedVoltage" and r is None and leaf is not None \
                and leaf.family == "ic" and any(_same(a.value, v) for v in facts.voltages):
            dropped.append(f"{row.name}: AI voltage {fmt(key, a.value)} is printed on the row "
                           "(an output or nominal voltage, not a maximum)")
            a = None
        if r is not None:
            f = _field(r.value, "rule", r.evidence, "high")
            if a is not None and not _same(r.value, a.value):
                f["note"] = f"BOM text says {fmt(key, r.value)}; AI says {fmt(key, a.value)}"
                f["conflict"] = {"value": a.value, "source": "ai", "evidence": a.evidence}
            part[key] = f
        elif a is not None:
            part[key] = _field(a.value, "ai", a.evidence or "AI", ai.confidence if ai else "low")

    # -- mapping auto-confirm (D6) and the draft-request patch (D5) -----------
    data_book = base_norm in DATA_BOOK_NORMS
    auto = bool(data_book and leaf is not None and not leaf.ambiguous
                and part["leaf"]["confidence"] == "high" and "note" not in part["leaf"])
    if auto:
        part["mapping"] = _field(_triple(leaf.mapping), part["leaf"]["source"],
                                 "Auto-confirmed: unambiguous type, high-confidence pick", "high")
    req: dict[str, Any] = {}
    drop: tuple[str, ...] = ()
    if leaf is not None:
        if data_book:
            req["base_component"] = _triple(leaf.key)
            req["component"] = _triple(leaf.mapping)
        else:
            req["component"] = _triple(leaf.key)
        drop = HINT_KEYS
        if leaf.per_element and "elementCount" in part:
            req["element_count"] = int(part["elementCount"]["value"])
        if auto and leaf.derives:
            req["failure_mode"] = dict(leaf.derives)      # as MappingReview's Confirm does
    if base_norm == "Custom" and "lambdaRef" in part:
        req["lambda_ref"] = float(part["lambdaRef"]["value"])

    reasons = [f"{PART_LABEL[k]}: {f['note']}" for k, f in part.items() if f.get("note")]
    if leaf is None:
        reasons.insert(0, f"No {NORM_LABEL.get(base_norm, base_norm)} type found for this row")
    req["needs_review"] = bool(reasons)
    return RowPrefill(
        request_set=req, request_drop=drop, part_data=part, mapping_confirmed=auto,
        review_reasons=reasons, leaf_found=leaf is not None,
        ratings_filled=sum(1 for k in part if k not in ("leaf", "mapping", "package")),
        dropped=dropped,
    )
```

- [ ] **Step 4: Run the tests to verify they pass** — same command. Expected: `17 passed`.

- [ ] **Step 5: Commit**

```bash
git add app/services/bom_enrichment/merge.py tests/test_bom_merge.py
git commit -q -F - <<'EOF'
Merge BOM rules and the AI proposal per row

Rule beats AI and flags the row; ratings are scoped to the parts they
belong to; unambiguous high-confidence types auto-confirm their mapping.

Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>
EOF
```

---

### Task 6: Wire the prefill into the BOM import (D9, D10, D11, D12)

**Files:**
- Create: `app/services/bom_enrichment/pipeline.py`
- Modify: `app/services/bom_parser.py` (`MAPPABLE_FIELDS` ~L140, `ParsedBomComponent` ~L403-454, `BomParser.parse` ~L497-607, `_add_summary_warnings` ~L780-795)
- Modify: `app/services/reliability_component_service.py` (helpers after `_norm_value`, a new `get_document_norms`, `merge_components` ~L375-489)
- Modify: `app/api/v1/reliability_components.py` (the imports ~L82, `import_bom` ~L462-579)
- Test: create `tests/test_bom_prefill_import.py`; append to `tests/test_bom_parser.py`
- Docs: `docs/planning/README.md`

**Interfaces:**
- Consumes: Tasks 1–5.
- Produces in `bom_parser`:
  - `MAPPABLE_FIELDS += ratedVoltage, ratedPower, ratedTemperature, dielectric, package, lambdaRef`.
  - `ParsedBomComponent` gains the raw text fields `rated_voltage, rated_power, rated_temperature, dielectric, package, lambda_ref`. They are never put in `request`.
  - `BomParser.parse(..., *, classify_with_llm=True)`.
- Produces in `pipeline`: `EnrichmentResult(rows, summary, warnings, ok)`, `async enrich(components, *, base_norm)` and `skipped(n, error)`.
  - The summary keys are `rows, typesFound, ratingsFilled, needsReview, aiUsed, aiError, aiDropped`.
- Produces on the service:
  - `get_document_norms(document_id) -> Optional[dict]`.
  - `merge_components` incoming entries accept these extra keys:
    - `part_data`: stored on create and replaced on a value change. On the same-value path it is refreshed via `preserve_user_fields`, and a refresh alone does not count as updated. None leaves it untouched.
    - `fill_unclassified`: fills an untyped, same-value, non-source draft.
- Produces on the route: `import-bom` adds `prefill` and `reviewReasons: {componentId: [str]}`. `statistics.needs_review` becomes the prefill's count.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_bom_parser.py`:

```python
# --- rating columns + classify_with_llm (feature 8) ----------------------------

def test_rating_columns_are_read_when_mapped():
    buf = io.StringIO()
    writer = csv_module.writer(buf)
    writer.writerow(HEADERS + ["Voltage", "Dielectric"])
    writer.writerow(_row(name="C1", value="100nF", part_type="Capacitor") + ["50V", "X7R"])
    mapping = {**MAPPING, "ratedVoltage": "Voltage", "dielectric": "Dielectric"}
    [c] = _parse(buf.getvalue().encode("utf-8"), "bom.csv", mapping).components
    assert (c.rated_voltage, c.dielectric, c.rated_power) == ("50V", "X7R", None)
    assert "rated_voltage" not in c.to_draft_payload()["request"]   # never stored as such


def test_classify_with_llm_false_never_calls_the_classifier(monkeypatch):
    fake = stub_llm(monkeypatch, [])
    fake.prompt = None
    content = _csv_bytes([_row(name="U9", value="X", part_type="Widget")])
    result = asyncio.run(BomParser().parse(content, "bom.csv", MAPPING, classify_with_llm=False))
    assert fake.prompt is None
    assert result.components[0].needs_review is True
    assert not any("need a component type" in w for w in result.warnings)
```

Create `tests/test_bom_prefill_import.py`:

```python
# tests/test_bom_prefill_import.py
"""Feature 8 end to end at the API: POST .../components/import-bom runs the
prefill (rules + one mocked AI call + merge) and a re-import respects the
user's own part data (D10). Local mongod, else testcontainers, else skipped
(the test_effects_api.py harness). The AI is replaced in the ai module's
namespace; no test needs a key or the network."""
from __future__ import annotations

import asyncio
import csv
import io
import json
import os

import pytest
from fastapi.testclient import TestClient
from motor.motor_asyncio import AsyncIOMotorClient

import app.services.bom_enrichment.ai as ai_module
from app.deps import get_db, verify_supabase_token
from app.main import app
from app.services.bom_enrichment.pipeline import enrich
from app.services.bom_parser import BomParser
from app.services.llm_client import LLMNotConfiguredError

TEST_DB = "slikworks_bom_prefill_test"
PROJECT_ID = "proj-prefill-1"
BASE = "/api/v1"
HEADERS = ["RefDes", "Value", "Part Type", "Description", "Manufacturer", "MPN", "Qty", "λ_ref FIT"]
MAPPING = {"name": "RefDes", "valueModel": "Value", "partType": "Part Type",
           "description": "Description", "manufacturer": "Manufacturer", "mpn": "MPN",
           "quantity": "Qty", "lambdaRef": "λ_ref FIT"}
# Rows copied from sn29500-test/sn29500_test_bom.csv.
SN_ROWS = [
    ["C1", "100nF", "Capacitor", "Film capacitor MKT 63V", "WIMA", "MKS2C031001A00KSSD", "1", ""],
    ["C3", "10nF", "Capacitor", "Ceramic X7R 50V", "Murata", "GRM188R71H103KA01D", "1", ""],
    ["R1", "220K", "Resistor", "Carbon film resistor 0.25W", "Yageo", "CFR-25JB-52-220K", "1", ""],
    ["RN1", "10K", "Resistor", "Thick-film resistor network 8 elements", "Bourns", "4610X-101-103LF", "1", ""],
    ["U1", "74HC00", "IC", "CMOS B quad NAND gate logic", "Nexperia", "74HC00D", "1", ""],
]
AI_LEAVES = {
    "Carbon film resistor 0.25W": ("resistor/carbon_film/le_100k", "high"),       # band fixes it
    "Thick-film resistor network 8 elements": ("resistor/network/standard", "high"),
    "CMOS B quad NAND gate logic": ("logic/cmos_b_logic/ssi_msi", "high"),
    "Metal film resistor": ("resistor/metal_film/standard", "high"),              # Custom doc
}


def _csv(rows):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(HEADERS)
    w.writerows(rows)
    return buf.getvalue().encode("utf-8")


def _local_mongo():
    import pymongo
    url = os.getenv("TEST_MONGO_URL", "mongodb://localhost:27017")
    try:
        pymongo.MongoClient(url, serverSelectionTimeoutMS=1500).admin.command("ping")
        return url
    except Exception:                                           # noqa: BLE001
        return None


@pytest.fixture(scope="module")
def mongo_url():
    url = _local_mongo()
    if url:
        yield url
        return
    try:
        from testcontainers.mongodb import MongoDbContainer
    except ImportError:
        pytest.skip("no local mongod and testcontainers is not installed")
    try:
        with MongoDbContainer("mongo:7.0") as container:
            yield container.get_connection_url()
    except Exception as exc:                                    # noqa: BLE001
        pytest.skip(f"no local mongod, and no container: {exc}")


@pytest.fixture(scope="module")
def client(mongo_url):
    async def _fake_user():
        return {"id": "prefill-user", "email": "t@slikworks.app"}

    async def _override_db():
        yield AsyncIOMotorClient(mongo_url)[TEST_DB]

    async def wipe():
        db = AsyncIOMotorClient(mongo_url)[TEST_DB]
        for col in ("reliability_documents", "reliability_components", "bom_imports"):
            await db[col].delete_many({})

    asyncio.new_event_loop().run_until_complete(wipe())
    app.dependency_overrides[verify_supabase_token] = _fake_user
    app.dependency_overrides[get_db] = _override_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture
def fake_ai(monkeypatch):
    """Answer from AI_LEAVES by description; counts the calls."""
    calls = []

    async def fake(prompt, *, system=None, max_tokens=1024):
        rows = json.loads(prompt.split("\n", 1)[1])
        calls.append(len(rows))
        out = []
        for r in rows:
            leaf, conf = AI_LEAVES.get(r.get("description"), (None, "low"))
            out.append({"id": r["id"], "leaf": leaf, "confidence": conf, "evidence": "fake"})
        return {"rows": out}

    monkeypatch.setattr(ai_module, "complete_json", fake)
    return calls


def _doc(client, **norms):
    r = client.post(f"{BASE}/projects/{PROJECT_ID}/reliability-standards",
                    json={"name": "Prefill doc", **norms})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _import(client, doc_id, rows):
    r = client.post(f"{BASE}/reliability-standards/{doc_id}/components/import-bom",
                    files={"file": ("bom.csv", _csv(rows), "text/csv")},
                    data={"mapping": json.dumps(MAPPING)})
    assert r.status_code == 201, r.text
    return r.json()


def _by_name(rows):
    return {c["name"]: c for c in rows}


def test_an_sn_bom_arrives_with_types_ratings_and_mappings(client, fake_ai):
    doc = _doc(client, baseNorm="SN29500", operatingNorm="SN29500")
    body = _import(client, doc, SN_ROWS)
    rows = _by_name(body["created"])
    assert fake_ai == [5]                                        # one batched call

    c1 = rows["C1"]
    assert c1["request"]["base_component"] == {"component_class": "capacitor",
                                               "technology": "metallized_film", "subtype": "pet"}
    assert c1["request"]["component"]["technology"] == "film"
    assert "parsed_family" not in c1["request"]                  # D5: hint cleared
    assert c1["mappingConfirmed"] is True                        # D6
    assert c1["partData"]["ratedVoltage"]["value"] == 63
    assert c1["partData"]["ratedVoltage"]["source"] == "rule"

    assert rows["C3"]["request"]["failure_mode"] == {"ceramic_class": "class2_3"}
    assert rows["RN1"]["request"]["element_count"] == 8
    assert rows["R1"]["request"]["base_component"]["subtype"] == "gt_100k"
    assert body["reviewReasons"][rows["R1"]["id"]][0].startswith("Part type: The value '220K'")
    assert rows["R1"]["id"] in body["needsReview"]
    assert rows["U1"]["request"]["base_component"]["technology"] == "cmos_b_logic"

    assert body["prefill"] == {"rows": 5, "typesFound": 5, "ratingsFilled": 5, "needsReview": 1,
                               "aiUsed": True, "aiError": None, "aiDropped": 0}
    assert body["statistics"]["needs_review"] == 1              # the prefill's count


def test_without_a_key_the_rules_still_run(client, monkeypatch):
    async def no_key(*a, **k):
        raise LLMNotConfiguredError("no key")

    monkeypatch.setattr(ai_module, "complete_json", no_key)
    doc = _doc(client, baseNorm="SN29500", operatingNorm="SN29500")
    body = _import(client, doc, SN_ROWS)
    rows = _by_name(body["created"])
    assert rows["C1"]["request"]["base_component"]["subtype"] == "pet"   # SN code, no AI needed
    assert "base_component" not in rows["U1"]["request"]
    assert body["reviewReasons"][rows["U1"]["id"]] == ["No SN 29500 type found for this row"]
    assert body["prefill"]["aiUsed"] is False
    assert body["prefill"]["aiError"] == "ANTHROPIC_API_KEY is not configured"
    assert any("rules only" in w for w in body["warnings"])


def test_reimport_keeps_the_users_part_data(client, fake_ai):
    doc = _doc(client, baseNorm="SN29500", operatingNorm="SN29500")
    first = _by_name(_import(client, doc, SN_ROWS)["created"])
    c1 = first["C1"]["id"]
    r = client.patch(f"{BASE}/components/{c1}", json={"partData": {"ratedVoltage": {"value": 50}}})
    assert r.status_code == 200, r.text
    assert r.json()["partData"]["ratedVoltage"]["source"] == "user"

    changed = [list(row) for row in SN_ROWS]
    changed[0][3] = "Film capacitor MKT 100V 105°C"              # same value, new text
    changed[1][1] = "22nF"                                       # value change -> replaced
    body = _import(client, doc, changed)
    listed = _by_name(client.get(f"{BASE}/reliability-standards/{doc}/components").json())

    assert listed["C1"]["partData"]["ratedVoltage"] == {
        "value": 50, "source": "user", "evidence": "Entered by the user", "confidence": "high"}
    assert listed["C1"]["partData"]["ratedTemperature"]["value"] == 105    # refreshed
    assert listed["C1"]["mappingConfirmed"] is True                        # kept
    assert body["unchanged"] >= 1 and listed["C1"]["id"] not in {c["id"] for c in body["updated"]}
    assert listed["C3"]["id"] in {c["id"] for c in body["updated"]}
    assert listed["C3"]["partData"]["ceramicClass"]["value"] == "class2_3"


def test_a_netlist_row_without_a_type_is_filled_not_overwritten(client, fake_ai):
    doc = _doc(client, baseNorm="SN29500", operatingNorm="SN29500")
    r = client.post(f"{BASE}/reliability-standards/{doc}/components/draft",
                    json={"name": "C1", "valueModel": "100nF", "request": {"parsed_family": "capacitor",
                                                                            "netlist_card_name": "CC1"}})
    assert r.status_code == 201, r.text
    body = _import(client, doc, SN_ROWS[:1])
    [c1] = body["updated"]
    assert c1["request"]["base_component"]["subtype"] == "pet"
    assert c1["request"]["netlist_card_name"] == "CC1"          # netlist data kept
    assert "parsed_family" not in c1["request"]
    assert c1["mappingConfirmed"] is True


def test_a_custom_document_gets_an_iec61709_leaf_and_its_lambda_ref(client, fake_ai):
    doc = _doc(client)                                           # Custom / IEC61709 / Custom
    body = _import(client, doc, [["R2", "10K", "Resistor", "Metal film resistor", "Vishay", "MRS25", "1", "0.2"]])
    [r2] = body["created"]
    assert r2["request"]["component"] == {"component_class": "resistor", "technology": "metal_film",
                                          "subtype": "standard"}
    assert r2["request"]["lambda_ref"] == 0.2
    assert "base_component" not in r2["request"]
    assert r2["mappingConfirmed"] is False


def test_the_pipeline_asks_once_per_distinct_row(fake_ai):
    rows = [["R1-R40", "10K", "Resistor", "Metal film resistor", "Vishay", "MRS25", "1", ""]]
    parsed = asyncio.run(BomParser().parse(_csv(rows), "bom.csv", MAPPING, classify_with_llm=False))
    assert len(parsed.components) == 40
    out = asyncio.run(enrich(parsed.components, base_norm="Custom"))
    assert fake_ai == [1] and out.summary["typesFound"] == 40


def test_a_prefill_failure_never_fails_the_import(client, fake_ai, monkeypatch):
    import app.services.bom_enrichment.pipeline as pipeline

    def boom(*args, **kwargs):
        raise RuntimeError("odd row")

    monkeypatch.setattr(pipeline, "merge_row", boom)
    doc = _doc(client, baseNorm="SN29500", operatingNorm="SN29500")
    body = _import(client, doc, SN_ROWS[:2])
    assert len(body["created"]) == 2
    assert all(c["partData"] == {} for c in body["created"])
    assert body["prefill"]["aiError"] == "BOM prefill failed: odd row"
    assert any("imported without it" in w for w in body["warnings"])
```

- [ ] **Step 2: Run them to verify they fail**

Run: `PYTHONUTF8=1 ../backend-reliability-standards/venv/Scripts/python -m pytest tests/test_bom_parser.py tests/test_bom_prefill_import.py -q -p no:cacheprovider -p no:warnings`
Expected:
- The new file fails to collect: `No module named 'app.services.bom_enrichment.pipeline'`.
- The two new parser tests fail on the unknown attribute `rated_voltage` and the keyword `classify_with_llm`.

- [ ] **Step 3: Create `app/services/bom_enrichment/pipeline.py`**

```python
# app/services/bom_enrichment/pipeline.py
"""Run the BOM prefill over a parsed BOM (feature 8): rules on every row, one
AI proposal per DISTINCT row (a 100-line resistor range is asked about once),
then the per-row merge. Returns one RowPrefill per parsed component, in order,
plus the import summary (D12) and any warnings."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Sequence

from app.services.bom_enrichment import ai
from app.services.bom_enrichment.candidates import candidates_for
from app.services.bom_enrichment.merge import BomRow, RowPrefill, merge_row
from app.services.bom_enrichment.rules import RowText, extract
from app.services.bom_parser import ParsedBomComponent


@dataclass
class EnrichmentResult:
    rows: list[RowPrefill]
    summary: dict[str, Any]
    warnings: list[str] = field(default_factory=list)
    ok: bool = True          # False: the prefill itself failed; rows carry nothing


def skipped(n: int, error: str) -> EnrichmentResult:
    """The result when the prefill itself fails: the import goes on without it
    (D11 -- never a 500 over the prefill)."""
    empty = [RowPrefill(request_set={}, request_drop=(), part_data={}, mapping_confirmed=False,
                        review_reasons=[], leaf_found=False, ratings_filled=0) for _ in range(n)]
    summary = {"rows": n, "typesFound": 0, "ratingsFilled": 0, "needsReview": 0,
               "aiUsed": False, "aiError": f"BOM prefill failed: {error}", "aiDropped": 0}
    return EnrichmentResult(rows=empty, summary=summary, ok=False,
                            warnings=[f"BOM prefill failed ({error}); rows were imported without it."])


def to_bom_row(c: ParsedBomComponent) -> BomRow:
    return BomRow(
        name=c.name,
        text=RowText(value=c.value_model, description=c.description,
                     voltage_col=c.rated_voltage, power_col=c.rated_power,
                     temperature_col=c.rated_temperature, dielectric_col=c.dielectric,
                     package_col=c.package, lambda_ref_col=c.lambda_ref),
        part_type=c.part_type,
        part_type_family=c.family if c.family_source == "deterministic" else None,
    )


_PREFIX = re.compile(r"[A-Za-z_]+")


def _ai_payload(c: ParsedBomComponent) -> dict[str, str]:
    """What Claude sees for a row; blanks left out. Also the dedupe key, so it
    carries the designator's letters ("R", "Q") but not its number."""
    prefix = _PREFIX.match(c.name)
    pairs = {
        "designator": prefix.group(0) if prefix else None,
        "value": c.value_model, "part_type": c.part_type, "description": c.description,
        "manufacturer": c.manufacturer, "mpn": c.mpn, "voltage": c.rated_voltage,
        "power": c.rated_power, "temperature": c.rated_temperature,
        "dielectric": c.dielectric, "package": c.package,
    }
    return {k: v for k, v in pairs.items() if v}


async def enrich(components: Sequence[ParsedBomComponent], *, base_norm: str) -> EnrichmentResult:
    cands = candidates_for(base_norm)
    rows = [to_bom_row(c) for c in components]
    facts = [extract(r.text) for r in rows]

    ids: dict[tuple, str] = {}
    asks: list[dict[str, Any]] = []
    row_ids: list[str] = []
    for c in components:
        payload = _ai_payload(c)
        key = tuple(sorted(payload.items()))
        if key not in ids:
            ids[key] = f"r{len(ids)}"
            asks.append({"id": ids[key], **payload})
        row_ids.append(ids[key])
    outcome = await ai.propose(asks, cands) if cands.items else ai.AiOutcome({}, used=False)

    prefills = [
        merge_row(r, f, outcome.proposals.get(rid), cands, base_norm=base_norm)
        for r, f, rid in zip(rows, facts, row_ids)
    ]
    summary = {
        "rows": len(prefills),
        "typesFound": sum(1 for p in prefills if p.leaf_found),
        "ratingsFilled": sum(p.ratings_filled for p in prefills),
        "needsReview": sum(1 for p in prefills if p.review_reasons),
        "aiUsed": outcome.used,
        "aiError": outcome.error,
        "aiDropped": outcome.dropped + sum(len(p.dropped) for p in prefills),
    }
    warnings: list[str] = []
    if not outcome.used and asks and cands.items:
        warnings.append(f"BOM prefill ran on rules only ({outcome.error or 'AI unavailable'}); "
                        "rows without a type need review.")
    return EnrichmentResult(rows=prefills, summary=summary, warnings=warnings)
```

- [ ] **Step 4: The parser**

```diff
--- a/app/services/bom_parser.py
+++ b/app/services/bom_parser.py
@@ -146,5 +146,22 @@
     "mpn",
     "quantity",
+    # Optional rating columns read by the BOM prefill's rules (feature 8, D9).
+    "ratedVoltage",
+    "ratedPower",
+    "ratedTemperature",
+    "dielectric",
+    "package",
+    "lambdaRef",
 )
+
+#: MAPPABLE_FIELDS key -> ParsedBomComponent attribute, for the rating columns.
+_RATING_COLUMNS: Dict[str, str] = {
+    "ratedVoltage": "rated_voltage",
+    "ratedPower": "rated_power",
+    "ratedTemperature": "rated_temperature",
+    "dielectric": "dielectric",
+    "package": "package",
+    "lambdaRef": "lambda_ref",
+}
 
 
@@ -420,4 +437,12 @@
     needs_review: bool = True
     review_reason: Optional[str] = None
+    # Raw text of the optional rating columns (feature 8, D9). Read only by the
+    # BOM prefill's rules; never stored on the component as such.
+    rated_voltage: Optional[str] = None
+    rated_power: Optional[str] = None
+    rated_temperature: Optional[str] = None
+    dielectric: Optional[str] = None
+    package: Optional[str] = None
+    lambda_ref: Optional[str] = None
 
     def to_draft_payload(self) -> Dict[str, Any]:
@@ -500,5 +525,11 @@
         filename: str,
         mapping: Dict[str, str],
+        *,
+        classify_with_llm: bool = True,
     ) -> BomParseResult:
+        """classify_with_llm=False skips the class-level Claude classifier
+        (the BOM prefill's own AI call picks the full leaf instead, feature 8
+        D1), and with it the "N need a component type" summary warning, which
+        the prefill summary replaces."""
         logger.info("Parsing BOM: %s", filename)
 
@@ -544,4 +575,8 @@
             mpn = _clean(_cell(row, col_for.get("mpn")))
             qty = _parse_qty(_cell(row, col_for.get("quantity")))
+            ratings = {
+                attr: _clean(_cell(row, col_for.get(our_field)))
+                for our_field, attr in _RATING_COLUMNS.items()
+            }
 
             if len(designators) > 1:
@@ -560,4 +595,5 @@
                             part_type=part_type,
                             description=description,
+                            **ratings,
                         )
                     )
@@ -575,4 +611,5 @@
                         part_type=part_type,
                         description=description,
+                        **ratings,
                     )
                 )
@@ -600,8 +637,9 @@
                 pending.append(comp)
 
-        if pending:
+        if pending and classify_with_llm:
             await self._classify(pending, warnings)
 
-        self._add_summary_warnings(expanded, skipped, warnings)
+        self._add_summary_warnings(expanded, skipped, warnings,
+                                   include_review=classify_with_llm)
 
         return BomParseResult(components=expanded, skipped=skipped, warnings=warnings)
@@ -783,7 +821,9 @@
         skipped: List[Dict[str, Any]],
         warnings: List[str],
+        *,
+        include_review: bool = True,
     ) -> None:
         review_n = sum(1 for c in components if c.needs_review)
-        if review_n:
+        if review_n and include_review:
             warnings.append(
                 f"{review_n} component(s) need a component type set manually "
```

- [ ] **Step 5: The service** (on top of Task 1)

```diff
--- a/app/services/reliability_component_service.py
+++ b/app/services/reliability_component_service.py
@@ -103,5 +103,5 @@
 from app.models.gerber_import import GerberImport
 from app.models.netlist_import import NetlistImport, NetlistImportListItem
-from app.models.part_data import apply_user_patch
+from app.models.part_data import apply_user_patch, preserve_user_fields
 from app.models.reliability_component import Component
 from app.repositories.bom_import_repo import BomImportRepo
@@ -141,4 +141,12 @@
     ('10nF' == '0.01uF') is out of scope; only textual noise is folded away."""
     return str(value or "").strip().lower()
+
+
+#: Classification hints an import writes before a row has a full triple.
+_PARSED_HINTS = ("parsed_family", "parsed_base_class", "parsed_base_technology")
+
+
+def _has_triple(request: dict) -> bool:
+    return bool(request.get("base_component") or request.get("component"))
 
 
@@ -320,4 +328,12 @@
         )
         return Component.model_validate(created)
+
+    async def get_document_norms(self, document_id: str) -> Optional[dict[str, Any]]:
+        """The document's four immutable context fields, or None if it does not
+        exist. The BOM import reads baseNorm to pick the candidate leaves."""
+        parent = await self._docs.get(document_id)
+        if parent is None:
+            return None
+        return {k: parent.get(k) for k in _NORM_AXES}
 
     async def merge_components(
@@ -416,4 +432,5 @@
                     "request": req,
                     "breakdown": it.get("breakdown"),
+                    "part_data": it.get("part_data"),
                 })
                 order_cursor += 1
@@ -448,8 +465,34 @@
                 if inc_mpn not in (None, "") and inc_mpn != old.get("mpn"):
                     patch["mpn"] = inc_mpn
+                # FILL, NEVER OVERWRITE (feature 8). A draft that has no type
+                # yet -- a netlist imported before this BOM -- takes the BOM
+                # prefill's selections. A row that already has a triple keeps
+                # its classification, as the merge rule says. Sources are not
+                # parts and are never filled.
+                old_req = old.get("request") or {}
+                if (it.get("fill_unclassified") and _has_triple(req)
+                        and old.get("status") != "computed"
+                        and not _has_triple(old_req) and not old_req.get("source_kind")):
+                    filled = {k: v for k, v in old_req.items() if k not in _PARSED_HINTS}
+                    filled.update(req)
+                    patch["request"] = filled
+                    patch["mappingConfirmed"] = bool(it.get("mapping_confirmed", False))
+                # partData refresh (D10): the new BOM's fields, the user's kept.
+                # Derived data only -- on its own it does not make the row
+                # "updated" (a re-upload would otherwise light up every row).
+                pd_only = None
+                if it.get("part_data") is not None:
+                    new_pd = preserve_user_fields(old.get("partData"), it["part_data"])
+                    if new_pd != (old.get("partData") or {}):
+                        if patch:
+                            patch["partData"] = new_pd
+                        else:
+                            pd_only = {"partData": new_pd}
                 if patch:
                     to_update.append((old["id"], patch))
                     updated_ids.append(old["id"])
                 else:
+                    if pd_only:
+                        to_update.append((old["id"], pd_only))
                     unchanged += 1
                 continue
@@ -470,4 +513,7 @@
                 "breakdown": it.get("breakdown"),   # None clears (draft) for BOM/netlist
                 "status": it.get("status", "draft"),
+                # A changed value is a different part: its old part data goes
+                # with the old request (only a BOM import carries new data).
+                "partData": it.get("part_data") or {},
             }))
             updated_ids.append(old["id"])
```

- [ ] **Step 6: The route** (on top of Task 1). `skipped` is imported as `prefill_skipped`, because `import_bom` has a local list named `skipped`.

```diff
--- a/app/api/v1/reliability_components.py
+++ b/app/api/v1/reliability_components.py
@@ -80,5 +80,7 @@
     ComponentUpdate,
 )
-from app.services.bom_parser import BomParseError, parse_bom_content
+from app.services.bom_enrichment.pipeline import enrich
+from app.services.bom_enrichment.pipeline import skipped as prefill_skipped
+from app.services.bom_parser import BomParseError, BomParser
 from app.services.gerber_parser import GerberParseError, parse_gerber_content
 from app.services.netlist_parser import NetlistParseError, parse_netlist_content
@@ -460,10 +462,49 @@
         )
 
-    try:
-        parsed = await parse_bom_content(raw, filename, mapping_dict)
+    # The document's base norm decides which leaves a row may become (feature 8).
+    norms = await svc.get_document_norms(document_id)
+    if norms is None:
+        raise HTTPException(
+            status_code=status.HTTP_404_NOT_FOUND, detail="Document not found"
+        )
+
+    try:
+        # classify_with_llm=False: the prefill's own AI call picks the full
+        # leaf, so the class-level classifier would be a second call (D1).
+        result = await BomParser().parse(raw, filename, mapping_dict, classify_with_llm=False)
     except BomParseError as exc:
         raise HTTPException(
             status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=exc.message
         )
+
+    # BOM PREFILL (feature 8): rules, one batched AI call, the per-row merge.
+    # An AI problem degrades to rules only inside enrich(); anything else the
+    # prefill trips over costs the prefill, never the import (D11).
+    try:
+        enrichment = await enrich(result.components, base_norm=norms.get("baseNorm") or "Custom")
+    except Exception as e:  # noqa: BLE001
+        logger.exception("import-bom: BOM prefill failed: %s", e)
+        enrichment = prefill_skipped(len(result.components), str(e))
+    parsed = result.to_dict()
+
+    incoming = []
+    for payload, pre in zip(parsed["components"], enrichment.rows):
+        request = dict(payload["request"])
+        for key in pre.request_drop:
+            request.pop(key, None)
+        request.update(pre.request_set)
+        incoming.append({
+            "name": payload["name"],
+            "value": payload.get("valueModel"),
+            "request": request,
+            "quantity": payload.get("quantity", 1),
+            "manufacturer": payload.get("manufacturer"),
+            "mpn": payload.get("mpn"),
+            "mapping_confirmed": pre.mapping_confirmed,
+            # None when the prefill failed: an unchanged row keeps its part data.
+            "part_data": pre.part_data if enrichment.ok else None,
+            "fill_unclassified": enrichment.ok,
+            "status": "draft",
+        })
 
     # MERGE the parsed rows into the document by RefDes (one insert_many for new
@@ -471,20 +512,7 @@
     # longer silently skipped: if its value changed it is UPDATED (old data
     # replaced, computed rows revert to draft), and if it is unchanged it is left
-    # alone. See ReliabilityComponentService.merge_components.
-    merged = await svc.merge_components(
-        document_id=document_id,
-        incoming=[
-            {
-                "name": p["name"],
-                "value": p.get("valueModel"),
-                "request": p["request"],
-                "quantity": p.get("quantity", 1),
-                "manufacturer": p.get("manufacturer"),
-                "mpn": p.get("mpn"),
-                "status": "draft",
-            }
-            for p in parsed["components"]
-        ],
-    )
+    # alone (its part data refreshed, the user's fields kept -- D10). See
+    # ReliabilityComponentService.merge_components.
+    merged = await svc.merge_components(document_id=document_id, incoming=incoming)
     if merged is None:
         # Parent missing -> nothing was created.
@@ -523,4 +551,6 @@
         "create_errors": len(errors),
         "skipped": len(skipped),
+        # The prefill's count, not the parser's pre-prefill one (feature 8).
+        "needs_review": enrichment.summary["needsReview"],
     }
 
@@ -532,5 +562,10 @@
     bom_import_id = None
     duplicate_of = None
-    response_warnings = list(parsed["warnings"])
+    response_warnings = list(parsed["warnings"]) + enrichment.warnings
+    reasons_by_name = {c.name: pre.review_reasons for c, pre in zip(result.components, enrichment.rows)}
+    review_reasons = {
+        c["id"]: reasons_by_name[c["name"]]
+        for c in (created + updated) if reasons_by_name.get(c["name"])
+    }
     try:
         record = await svc.record_bom_import(
@@ -577,4 +612,7 @@
         "duplicateOf": duplicate_of,
         "statistics": statistics,
+        # Feature 8 (D12): what the prefill did, and why rows need review.
+        "prefill": enrichment.summary,
+        "reviewReasons": review_reasons,
     }
 
```

- [ ] **Step 7: Run the tests to verify they pass** — same command. Expected: `33 passed`.

- [ ] **Step 8: Run the full suite.** Expected: `14 failed, 3997 passed, 41 skipped`, with the same 14 as the baseline.

- [ ] **Step 9: Docs.** In `docs/planning/README.md`, add after row 7:

```markdown
| 8 | BOM upload pre-fills everything up to the failure modes | 🟡 Backend implemented (rules + batched Claude + merge; `partData` on the envelope) | [feature-08-bom-prefill.md](feature-08-bom-prefill.md) |
```

and add this line to "Implementation notes":

```markdown
- **Feature 8 (BOM prefill):** `app/services/bom_enrichment/` (`rules`, `candidates`, `ai`, `merge`, `pipeline`) runs inside `POST .../components/import-bom`; part data persists as the envelope's `partData` (`app/models/part_data.py`), patchable via `PATCH /components/{id}`. Tests: `tests/test_bom_*.py`, `tests/test_part_data.py`.
```

- [ ] **Step 10: Commit**

```bash
git add app/services/bom_enrichment/pipeline.py app/services/bom_parser.py app/services/reliability_component_service.py app/api/v1/reliability_components.py tests/test_bom_parser.py tests/test_bom_prefill_import.py docs/planning/README.md
git commit -q -F - <<'EOF'
Pre-fill each imported BOM row's type, mapping and part data

Rules plus one batched Claude call per distinct row; the type lands in the
draft request, the ratings in partData; a re-import keeps the user's own
part data; the prefill can never fail the import.

Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>
EOF
```

---

## PART B — Frontend (`_wt-accel-frontend`)

### Task 7: Types, API and the `partData.ts` read helpers

**Files:**
- Modify: `types/reliabilityStandards.ts` (`ReliabilityComponent` ~L436-467, and a new section after it)
- Modify: `lib/api/reliabilityStandards.ts` (the type import, `BomImportResult` ~L483-512, `updateComponent` ~L283-304)
- Create: `lib/acceleration/partData.ts`
- Test: `lib/acceleration/partData.test.ts`

**Interfaces:**
- Produces these types:
  - `PartSource`, `PartKey` (the 16 backend keys), `PartField`, `PartData` and `PartDataPatch`.
  - `BomPrefillSummary`.
  - The new fields `ReliabilityComponent.partData?`, `BomImportResult.prefill` / `.reviewReasons`, and `updateComponent(id, {..., partData?})`.
- Produces from `partData.ts`:
  - Interfaces: `Prefill<T> {value, from, evidence}`, `Resolved<T> {value, from, mismatch}` and `PartInput {value, stored}`.
  - Constants: `PART_LABEL` and `MODE_PART_KEY`.
  - Getters: `partField`, `partNumber`, `partChoice`, `partTriple`, `sameTriple` and `storedTriple`.
  - Review and mapping: `isAutoConfirmed`, `reviewReasons` and `reviewedPatch`.
  - Form helpers: `formatPart`, `resolve(stored, prefill)`, `overridePatch(c, inputs)`, `modeInputPrefill`, `omitKey` and `prefillSummaryText`.

- [ ] **Step 1: Write the failing tests** — `lib/acceleration/partData.test.ts`

```ts
import { test } from "node:test";
import assert from "node:assert/strict";
import {
    formatPart, isAutoConfirmed, overridePatch, partChoice, partNumber, partTriple,
    prefillSummaryText, resolve, reviewReasons, reviewedPatch,
} from "./partData";
import { comp, triples } from "./fixtures";
import type { PartData } from "@/types/reliabilityStandards";

const RULE = (value: unknown, extra: object = {}) =>
    ({ value, source: "rule" as const, evidence: "Description: 63V", confidence: "high" as const, ...extra });
const AI = (value: unknown, extra: object = {}) =>
    ({ value, source: "ai" as const, evidence: "MPN", confidence: "medium" as const, ...extra });
const withPart = (request: Record<string, unknown>, partData: PartData, extra = {}) =>
    comp(request, { partData, ...extra });

test("typed getters return the value and where it came from", () => {
    const c = withPart({}, { ratedVoltage: RULE(63), qualityGrade: AI("LL"), leaf: RULE(triples.MKT) });
    assert.deepEqual(partNumber(c, "ratedVoltage"), { value: 63, from: "rule", evidence: "Description: 63V" });
    assert.equal(partChoice(c, "qualityGrade", ["LL"] as const)?.from, "ai");
    assert.deepEqual(partTriple(c, "leaf")?.value, triples.MKT);
});

test("getters reject values of the wrong shape", () => {
    const c = withPart({}, { ratedVoltage: RULE("63"), qualityGrade: RULE("GP"), leaf: RULE({ component_class: "x" }) });
    assert.equal(partNumber(c, "ratedVoltage"), null);
    assert.equal(partChoice(c, "qualityGrade", ["LL"] as const), null);
    assert.equal(partTriple(c, "leaf"), null);
    assert.equal(partNumber(comp({}), "ratedVoltage"), null);       // no partData at all
});

test("auto shows only while the confirmed mapping is the imported one", () => {
    const pd = { mapping: RULE(triples.MKT_PIVOT) };
    assert.equal(isAutoConfirmed(withPart({ component: triples.MKT_PIVOT }, pd, { mappingConfirmed: true })), true);
    assert.equal(isAutoConfirmed(withPart({ component: triples.MKT_PIVOT }, pd, { mappingConfirmed: false })), false);
    assert.equal(isAutoConfirmed(withPart({ component: triples.CAP }, { mapping: RULE(triples.RES) },
                                          { mappingConfirmed: true })), false);
});

test("review reasons: notes until the user decides, the type's only while it stands", () => {
    const pd: PartData = {
        leaf: AI(triples.MKT, { note: "AI picked this type with medium confidence" }),
        ratedVoltage: RULE(50, { note: "BOM text says 50 V; AI says 63 V" }),
        ratedTemperature: { ...RULE(105, { note: "x" }), source: "user" },
    };
    assert.deepEqual(reviewReasons(withPart({ base_component: triples.MKT }, pd)), [
        "Part type: AI picked this type with medium confidence",
        "Rated voltage: BOM text says 50 V; AI says 63 V",
    ]);
    assert.deepEqual(reviewReasons(withPart({ base_component: triples.CMOS_B }, pd)),
                     ["Rated voltage: BOM text says 50 V; AI says 63 V"]);
    assert.deepEqual(reviewReasons(comp({ needs_review: true })), ["No part type found in the BOM — pick one"]);
    assert.deepEqual(reviewReasons(comp({ needs_review: true, source_kind: "voltage" })), []);
    assert.deepEqual(reviewReasons(comp({ component: triples.RES })), []);
});

test("mark reviewed re-sends each flagged value as the user's", () => {
    const c = withPart({}, { ratedVoltage: RULE(50, { note: "n" }), package: RULE("0603") });
    assert.deepEqual(reviewedPatch(c), { ratedVoltage: { value: 50 } });
    assert.equal(reviewedPatch(withPart({}, { package: RULE("0603") })), null);
});

test("resolve: saved value first, a differing BOM value is the mismatch", () => {
    const p = { value: 63, from: "rule" as const, evidence: null };
    assert.deepEqual(resolve(null, p), { value: 63, from: "rule", mismatch: null });
    assert.deepEqual(resolve(25, p), { value: 25, from: null, mismatch: p });
    assert.deepEqual(resolve(63, p), { value: 63, from: null, mismatch: null });
    assert.deepEqual(resolve(25, { ...p, from: "user" as const }), { value: 25, from: null, mismatch: null });
    assert.deepEqual(resolve<number>(undefined, null), { value: "", from: null, mismatch: null });
});

test("override patch: only values typed away from both the BOM and the saved request", () => {
    const c = withPart({}, { ratedVoltage: RULE(63), qualityGrade: RULE("LL"), ratedTemperature: { ...RULE(85), source: "user" } });
    assert.deepEqual(overridePatch(c, { ratedVoltage: { value: "40", stored: null } }), { ratedVoltage: { value: 40 } });
    assert.equal(overridePatch(c, { ratedVoltage: { value: 63, stored: null } }), null);        // still the BOM's
    assert.equal(overridePatch(c, { ratedVoltage: { value: 25, stored: 25 } }), null);          // saved, untouched
    assert.equal(overridePatch(c, { ratedVoltage: { value: "", stored: null } }), null);        // blank is no value
    assert.equal(overridePatch(c, { ratedTemperature: { value: 90, stored: null } }), null);    // already the user's
    assert.equal(overridePatch(c, { ratedPower: { value: 0.25, stored: null } }), null);        // no BOM value
    assert.deepEqual(overridePatch(c, { qualityGrade: { value: "GP", stored: null } }), { qualityGrade: { value: "GP" } });
});

test("formatting and the import summary", () => {
    assert.equal(formatPart("ratedVoltage", 63), "63 V");
    assert.equal(formatPart("ratedPower", 0.1), "0.1 W");
    assert.equal(formatPart("ceramicClass", "class2_3"), "Class II/III");
    assert.equal(prefillSummaryText({ rows: 267, typesFound: 250, ratingsFilled: 410, needsReview: 17,
                                      aiUsed: true, aiError: null, aiDropped: 0 }),
                 "250 of 267 types found · 410 ratings filled · 17 need review · AI used");
    assert.match(prefillSummaryText({ rows: 5, typesFound: 2, ratingsFilled: 3, needsReview: 3,
                                      aiUsed: false, aiError: "ANTHROPIC_API_KEY is not configured", aiDropped: 0 }),
                 /AI not used \(ANTHROPIC_API_KEY is not configured\)$/);
});
```

- [ ] **Step 2: Run them to verify they fail**

Run: `npx tsx --test lib/acceleration/partData.test.ts`
Expected: FAIL, `Cannot find module './partData'`.

- [ ] **Step 3: Types and API**

```diff
--- a/types/reliabilityStandards.ts
+++ b/types/reliabilityStandards.ts
@@ -465,4 +465,51 @@
     manufacturer?: string | null;
     mpn?: string | null;
+    /** What a BOM import found for this part (feature 8, D4). Lives on the
+     *  envelope, so a compute never drops it. {} or absent: no BOM prefill. */
+    partData?: PartData;
+}
+
+// ============================================================================
+// BOM PART DATA (feature 8)
+// ============================================================================
+
+/** Where a part-data value came from: the row's text, Claude, or the user. */
+export type PartSource = "rule" | "ai" | "user";
+export type PartConfidence = "high" | "medium" | "low";
+
+/** Every field partData may hold (backend app/models/part_data.py). */
+export type PartKey =
+    | "leaf" | "mapping" | "elementCount" | "lambdaRef"
+    | "ratedVoltage" | "ratedPower" | "ratedTemperature"
+    | "ceramicClass" | "qualityGrade" | "package"
+    | "ledCurrent" | "contactVoltage" | "contactCurrent" | "relayConstruction"
+    | "packageType" | "material";
+
+export interface PartField {
+    value: unknown;
+    source: PartSource;
+    evidence: string | null;
+    confidence: PartConfidence | null;
+    /** Why this field needs review (rule vs AI, a low-confidence type ...). */
+    note?: string | null;
+    /** The losing value when rule and AI disagreed (D2). */
+    conflict?: { value: unknown; source: PartSource; evidence: string | null } | null;
+}
+
+export type PartData = Partial<Record<PartKey, PartField>>;
+
+/** A partData PATCH: a field set as the user's own value, or null to delete it. */
+export type PartDataPatch = Partial<Record<PartKey, { value: unknown; evidence?: string | null } | null>>;
+
+/** POST .../import-bom `prefill`: what the BOM prefill did (D12). */
+export interface BomPrefillSummary {
+    rows: number;
+    typesFound: number;
+    ratingsFilled: number;
+    needsReview: number;
+    aiUsed: boolean;
+    aiError: string | null;
+    /** AI values thrown away by validation (D3). */
+    aiDropped: number;
 }
 
```

```diff
--- a/lib/api/reliabilityStandards.ts
+++ b/lib/api/reliabilityStandards.ts
@@ -41,4 +41,6 @@
     ComponentType,
     FactorModelsResponse,
+    BomPrefillSummary,
+    PartDataPatch,
 } from "@/types/reliabilityStandards";
 
@@ -293,4 +295,6 @@
         request?: FailureRateRequest;
         draft_request?: Record<string, unknown>;
+        /** Feature 8: set part-data fields as the user's own (or null to delete). */
+        partData?: PartDataPatch;
     },
 ): Promise<ReliabilityComponent> {
@@ -510,4 +514,9 @@
         create_errors: number;
     };
+    /** Feature 8: what the prefill did -- types found, ratings filled, rows
+     *  needing review, whether the AI ran. */
+    prefill: BomPrefillSummary;
+    /** Component id -> why it needs review (created and updated rows only). */
+    reviewReasons: Record<string, string[]>;
 }
 
```

- [ ] **Step 4: Create `lib/acceleration/partData.ts`**

```ts
// lib/acceleration/partData.ts
/**
 * Read helpers over a component's BOM part data (feature 8, D4, D12).
 *
 * `partData` is written by the BOM import: {field: {value, source, evidence,
 * confidence, note?, conflict?}}. These helpers give the Base step, the
 * mapping step and the acceleration adapters typed values with their source,
 * so each can show a `BOM` / `AI` tag, a needs-review reason, an `auto` tag, or
 * a `BOM says …` chip -- and build the PATCH that records the user's own value.
 * Pure: no React, no fetch.
 */
import type {
    BomPrefillSummary, ComponentType, FailureModeInput, PartDataPatch, PartField, PartKey, PartSource,
    ReliabilityComponent,
} from "@/types/reliabilityStandards";
import { type Num, numOrNull } from "./num";

/** A value from part data, with where it came from. */
export interface Prefill<T> {
    value: T;
    from: PartSource;
    evidence: string | null;
}

/** What a form field starts as (see resolve). `from` is set only while the
 *  value is the BOM's or the AI's; `mismatch` when a saved value differs. */
export interface Resolved<T> {
    value: T | "";
    from: PartSource | null;
    mismatch: Prefill<T> | null;
}

export const PART_LABEL: Record<PartKey, string> = {
    leaf: "Part type", mapping: "IEC 61709 mapping", elementCount: "Element count", lambdaRef: "λ_ref",
    ratedVoltage: "Rated voltage", ratedPower: "Rated power", ratedTemperature: "Rated temperature",
    ceramicClass: "Ceramic class", qualityGrade: "Quality grade", package: "Package",
    ledCurrent: "LED rated current", contactVoltage: "Contact voltage", contactCurrent: "Contact current",
    relayConstruction: "Relay construction", packageType: "Package type", material: "Material",
};

const UNIT: Partial<Record<PartKey, string>> = {
    ratedVoltage: "V", contactVoltage: "V", ratedPower: "W", ratedTemperature: "°C",
    ledCurrent: "A", contactCurrent: "A", lambdaRef: "FIT",
};

const NUMERIC: ReadonlySet<PartKey> = new Set<PartKey>([
    "elementCount", "lambdaRef", "ratedVoltage", "ratedPower", "ratedTemperature",
    "ledCurrent", "contactVoltage", "contactCurrent",
]);

export function partField(c: ReliabilityComponent, key: PartKey): PartField | null {
    const f = c.partData?.[key];
    return f && typeof f === "object" && typeof f.source === "string" ? f : null;
}

export function partNumber(c: ReliabilityComponent, key: PartKey): Prefill<number> | null {
    const f = partField(c, key);
    return f && typeof f.value === "number" && Number.isFinite(f.value)
        ? { value: f.value, from: f.source, evidence: f.evidence ?? null } : null;
}

export function partChoice<T extends string>(c: ReliabilityComponent, key: PartKey, allowed: readonly T[]): Prefill<T> | null {
    const f = partField(c, key);
    return f && typeof f.value === "string" && (allowed as readonly string[]).includes(f.value)
        ? { value: f.value as T, from: f.source, evidence: f.evidence ?? null } : null;
}

export function partTriple(c: ReliabilityComponent, key: "leaf" | "mapping"): Prefill<ComponentType> | null {
    const f = partField(c, key);
    const v = f?.value as Partial<ComponentType> | undefined;
    return f && v && typeof v.component_class === "string" && typeof v.technology === "string"
        && typeof v.subtype === "string"
        ? { value: { component_class: v.component_class, technology: v.technology, subtype: v.subtype },
            from: f.source, evidence: f.evidence ?? null }
        : null;
}

export function sameTriple(a: ComponentType | null | undefined, b: ComponentType | null | undefined): boolean {
    return !!a && !!b && a.component_class === b.component_class && a.technology === b.technology
        && a.subtype === b.subtype;
}

/** The type the row is stored under: the base norm's own triple, else the
 *  IEC 61709 one (a Custom document). */
export function storedTriple(c: ReliabilityComponent): ComponentType | null {
    const q = c.request ?? {};
    return (q.base_component as ComponentType | undefined) ?? (q.component as ComponentType | undefined) ?? null;
}

/** D6: the mapping step's `auto` tag, while the stored mapping is still the
 *  one the import confirmed. */
export function isAutoConfirmed(c: ReliabilityComponent): boolean {
    const m = partTriple(c, "mapping");
    return !!m && m.from !== "user" && c.mappingConfirmed
        && sameTriple(m.value, (c.request?.component as ComponentType | undefined) ?? null);
}

/** Why a row needs review (D12). A field's note counts until the user has
 *  confirmed or replaced that value; the type's note only while the stored
 *  type is still the one the BOM picked. A draft the importer flagged with no
 *  type at all asks for one. */
export function reviewReasons(c: ReliabilityComponent): string[] {
    const out: string[] = [];
    const stored = storedTriple(c);
    if (!stored && !c.request?.source_kind && c.request?.needs_review === true) {
        out.push("No part type found in the BOM — pick one");
    }
    for (const [key, f] of Object.entries(c.partData ?? {}) as [PartKey, PartField | undefined][]) {
        if (!f?.note || f.source === "user") continue;
        if (key === "leaf" && !sameTriple(partTriple(c, "leaf")?.value, stored)) continue;
        out.push(`${PART_LABEL[key] ?? key}: ${f.note}`);
    }
    return out;
}

/** The PATCH behind "Mark reviewed": every flagged field, same value, as the
 *  user's own. null when nothing is flagged. */
export function reviewedPatch(c: ReliabilityComponent): PartDataPatch | null {
    const patch: PartDataPatch = {};
    for (const [key, f] of Object.entries(c.partData ?? {}) as [PartKey, PartField | undefined][]) {
        if (f?.note && f.source !== "user") patch[key] = { value: f.value };
    }
    return Object.keys(patch).length ? patch : null;
}

export function formatPart(key: PartKey, value: unknown): string {
    if (typeof value === "number") {
        const n = String(Number(value.toPrecision(6)));
        return UNIT[key] ? `${n} ${UNIT[key]}` : n;
    }
    if (key === "ceramicClass") return value === "class1" ? "Class I" : value === "class2_3" ? "Class II/III" : String(value);
    if (key === "relayConstruction") return value === "metal_glass_ceramic" ? "metal / glass / ceramic" : String(value);
    return String(value);
}

function sameValue(a: unknown, b: unknown): boolean {
    if (typeof a === "number" && typeof b === "number") {
        return Math.abs(a - b) <= 1e-9 * Math.max(1, Math.abs(a), Math.abs(b));
    }
    return a === b;
}

/** A form field's starting value: the saved one when there is one (a differing
 *  BOM/AI value becomes the `mismatch`), else the part data (tagged), else "". */
export function resolve<T extends number | string>(stored: T | null | undefined, p: Prefill<T> | null): Resolved<T> {
    if (stored !== null && stored !== undefined && stored !== "") {
        const differs = !!p && p.from !== "user" && !sameValue(stored, p.value);
        return { value: stored, from: null, mismatch: differs ? p : null };
    }
    if (!p) return { value: "", from: null, mismatch: null };
    return { value: p.value, from: p.from === "user" ? null : p.from, mismatch: null };
}

/** One part-data input as the form holds it, next to the saved value. */
export interface PartInput {
    value: Num | string | null;
    stored: Num | string | null;
}

function norm(key: PartKey, v: Num | string | null): number | string | null {
    if (NUMERIC.has(key)) return numOrNull(v as Num | null);
    return typeof v === "string" && v.trim() !== "" ? v.trim() : null;
}

/** The partData PATCH for values the user typed away from the BOM's (D4): a
 *  field counts when its form value differs from part data AND from the saved
 *  request -- an untouched saved value is not a new decision. null: nothing. */
export function overridePatch(c: ReliabilityComponent, inputs: Partial<Record<PartKey, PartInput>>): PartDataPatch | null {
    const patch: PartDataPatch = {};
    for (const [key, io] of Object.entries(inputs) as [PartKey, PartInput | undefined][]) {
        if (!io) continue;
        const f = partField(c, key);
        const v = norm(key, io.value);
        if (v === null || !f || f.source === "user" || sameValue(v, f.value)) continue;
        const saved = io.stored === null ? null : norm(key, io.stored);
        if (saved !== null && sameValue(v, saved)) continue;
        patch[key] = { value: v };
    }
    return Object.keys(patch).length ? patch : null;
}

/** The one-line import summary (D12). */
export function prefillSummaryText(p: BomPrefillSummary): string {
    const ai = p.aiUsed ? "AI used" : `AI not used${p.aiError ? ` (${p.aiError})` : ""}`;
    return `${p.typesFound} of ${p.rows} types found · ${p.ratingsFilled} ratings filled · `
        + `${p.needsReview} need review · ${ai}`;
}

/** The part-data field a mode-only input is read from (nominal voltage is the
 *  rated voltage, which the U_max / U_rat field already records). */
export const MODE_PART_KEY: Record<keyof FailureModeInput, PartKey | null> = {
    ceramic_class: "ceramicClass", nominal_voltage_v: null, package_type: "packageType", material: "material",
};

/** A mode-only input's prefill from part data (spec section 5). */
export function modeInputPrefill(c: ReliabilityComponent, key: keyof FailureModeInput): Prefill<number | string> | null {
    if (key === "ceramic_class") return partChoice(c, "ceramicClass", ["class1", "class2_3"] as const);
    if (key === "nominal_voltage_v") return partNumber(c, "ratedVoltage");
    if (key === "package_type") return partChoice(c, "packageType", ["window", "fibre"] as const);
    return partChoice(c, "material", ["si", "gaas"] as const);
}

/** A copy of `o` without `key` -- a form's tags once a field is edited (it is
 *  no longer the BOM's value), or its mismatches once the chip is used. */
export function omitKey<K extends string, V>(o: Partial<Record<K, V>>, key: K): Partial<Record<K, V>> {
    const next = { ...o };
    delete next[key];
    return next;
}
```

- [ ] **Step 5: Run the gates**

Run:
- `npm run test:unit`: expect `# pass 56`.
- `npx tsc --noEmit`: exit 0.
- `npx eslint` on the four files: no errors.

- [ ] **Step 6: Commit**

```bash
git add types/reliabilityStandards.ts lib/api/reliabilityStandards.ts lib/acceleration/partData.ts lib/acceleration/partData.test.ts
git commit -q -F - <<'EOF'
Read BOM part data: types, API fields and typed helpers

Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>
EOF
```

---

### Task 8: The import modal — rating columns and the prefill summary (D9, D12)

**Files:**
- Modify: `components/reliability-standards/ImportBomModal.tsx` (the imports, `OurField`, `FIELD_ORDER`, `OUR_FIELDS`, `FIELD_SYNONYMS`, `handleImport` ~L523)

**Interfaces:**
- Consumes: `prefillSummaryText` and `BomImportResult.prefill`.
- Produces:
  - Six optional mappable columns, auto-detected. Their synonyms are normalized and at least three letters long, so the substring pass cannot steal a column.
  - A "BOM pre-filled" toast.

- [ ] **Step 1: Apply the diff**

```diff
--- a/components/reliability-standards/ImportBomModal.tsx
+++ b/components/reliability-standards/ImportBomModal.tsx
@@ -62,4 +62,5 @@
 import { reliabilityStandardsApi } from "@/lib/api/reliabilityStandards";
 import { MergeHighlight } from "@/types/reliabilityStandards";
+import { prefillSummaryText } from "@/lib/acceleration/partData";
 
 // ============================================================================
@@ -78,5 +79,12 @@
     | "manufacturer"
     | "mpn"
-    | "quantity";
+    | "quantity"
+    // Optional rating columns the BOM prefill reads (feature 8, D9).
+    | "ratedVoltage"
+    | "ratedPower"
+    | "ratedTemperature"
+    | "dielectric"
+    | "package"
+    | "lambdaRef";
 
 /** Display order everywhere a fixed field order matters: the mapping panel,
@@ -93,4 +101,10 @@
     "mpn",
     "quantity",
+    "ratedVoltage",
+    "ratedPower",
+    "ratedTemperature",
+    "dielectric",
+    "package",
+    "lambdaRef",
 ];
 
@@ -136,4 +150,34 @@
         label: "Quantity",
         hint: "Expands a designator list, or multiplies a single-designator row",
+    },
+    {
+        key: "ratedVoltage",
+        label: "Voltage",
+        hint: "Rated voltage (V) — pre-fills a capacitor's U_max / U_rat",
+    },
+    {
+        key: "ratedPower",
+        label: "Power",
+        hint: "Rated power (W) — pre-fills a resistor's P_rat",
+    },
+    {
+        key: "ratedTemperature",
+        label: "Temperature",
+        hint: "Rated / maximum temperature (°C), e.g. 125 or -55~125",
+    },
+    {
+        key: "dielectric",
+        label: "Dielectric",
+        hint: "Ceramic dielectric, e.g. X7R or C0G — sets the ceramic class",
+    },
+    {
+        key: "package",
+        label: "Package",
+        hint: "Package / case, e.g. 0603, SOT-23 — display only",
+    },
+    {
+        key: "lambdaRef",
+        label: "λ_ref (FIT)",
+        hint: "Base failure rate in FIT — used when the base standard is Custom",
     },
 ];
@@ -184,4 +228,13 @@
     ],
     quantity: ["qty", "quantity", "count", "qtyperunit", "qtyreq"],
+    // Normalized like every other entry; none shorter than three letters, so the
+    // substring pass cannot claim an unrelated column.
+    ratedVoltage: ["voltage", "ratedvoltage", "voltagerating", "vrated", "vmax", "ratedv"],
+    ratedPower: ["power", "ratedpower", "powerrating", "wattage", "prated"],
+    ratedTemperature: ["temperature", "temp", "ratedtemperature", "maxtemperature", "maxtemp",
+        "operatingtemperature", "temprange", "tmax"],
+    dielectric: ["dielectric", "tempco", "temperaturecoefficient", "tcc"],
+    package: ["package", "footprint", "case", "casepackage", "pkg"],
+    lambdaRef: ["lambdaref", "reffit", "lambdareffit", "fit", "failurerate", "basefit", "fitrate"],
 };
 
@@ -519,4 +572,13 @@
                     color: res.duplicateOf ? "orange" : "yellow",
                     autoClose: res.duplicateOf ? false : 8000,
+                });
+            }
+            // Feature 8 (D12): what the prefill found, and whether the AI ran.
+            if (res.prefill) {
+                notifications.show({
+                    title: "BOM pre-filled",
+                    message: prefillSummaryText(res.prefill),
+                    color: res.prefill.needsReview || !res.prefill.aiUsed ? "yellow" : "green",
+                    autoClose: res.prefill.needsReview ? 12000 : 6000,
                 });
             }
```

- [ ] **Step 2: Gates.** `npx tsc --noEmit` exits 0, and `npx eslint components/reliability-standards/ImportBomModal.tsx` reports no errors.

- [ ] **Step 3: Commit**

```bash
git add components/reliability-standards/ImportBomModal.tsx
git commit -q -F - <<'EOF'
Map the BOM rating columns and show what the prefill found

Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>
EOF
```

---

### Task 9: The Base step — provenance tag, needs-review marker and filter (D12)

**Files:**
- Create: `components/reliability-standards/acceleration/Prefill.tsx`
- Modify: `components/reliability-standards/Phase1Base.tsx` (the imports, `RowState`, `ComponentRowProps`, the Name cell ~L300-351, `toRow` ~L824-885, `addRow`, the filter ~L921, `onDeleteExisting` ~L1630, the toolbar ~L1655, both `<ComponentRow>` uses)

**Interfaces:**
- Consumes: `partField`, `partTriple`, `reviewReasons`, `reviewedPatch` and `sameTriple`.
- Produces:
  - `Prefill.tsx` with `PrefillTag({from})`, `Tagged({label, from})` and `BomSays({m, partKey, onUse, disabled})`.
  - `RowState` gains `prefill`, `review`, `reviewPatch` and `pkg`.
  - The Name cell shows a gray `BOM`/`AI` tag while the current type equals `partData.leaf`.
  - The Name cell also shows a yellow needs-review icon. Its popover lists the reasons and offers **Mark reviewed**, which sends a `partData` PATCH.
  - The toolbar gains a **Needs review (n)** toggle.
- The grid reads the stored triple as before. The import writes `base_component` + `component` (data-book) or `component` (Custom), so the prefilled type appears with no other change (Task 13 checks it in the browser).

- [ ] **Step 1: Create `Prefill.tsx`**

```tsx
// components/reliability-standards/acceleration/Prefill.tsx
"use client";
/** Provenance marks for values a BOM import pre-filled (feature 8, D12):
 *  a neutral `BOM` / `AI` tag beside a field, and a `BOM says …` chip under a
 *  saved value that differs from the BOM. Mantine defaults, gray (F7 D8). */
import React from "react";
import { Badge, Button, Group, Tooltip } from "@mantine/core";
import type { PartKey, PartSource } from "@/types/reliabilityStandards";
import { type Prefill, formatPart } from "@/lib/acceleration/partData";

export function PrefillTag({ from }: { from?: PartSource | null }) {
    if (from !== "rule" && from !== "ai") return null;
    return (
        <Badge size="xs" variant="outline" color="gray" style={{ textTransform: "none" }}>
            {from === "rule" ? "BOM" : "AI"}
        </Badge>
    );
}

/** A field label followed by its tag. */
export function Tagged({ label, from }: { label: React.ReactNode; from?: PartSource | null }) {
    return <Group gap={6} component="span">{label}<PrefillTag from={from} /></Group>;
}

/** The BOM's (or AI's) value under a saved value that differs; one click uses it. */
export function BomSays({ m, partKey, onUse, disabled }: {
    m?: Prefill<number | string> | null;
    partKey: PartKey;
    onUse: () => void;
    disabled: boolean;
}) {
    if (!m) return null;
    return (
        <Tooltip label={m.evidence ?? ""} disabled={!m.evidence} withinPortal>
            <Button size="compact-xs" variant="default" disabled={disabled} onClick={onUse}>
                {m.from === "ai" ? "AI says" : "BOM says"} {formatPart(partKey, m.value)} · use it
            </Button>
        </Tooltip>
    );
}
```

- [ ] **Step 2: Apply the diff to `Phase1Base.tsx`** (CRLF)

```diff
--- a/components/reliability-standards/Phase1Base.tsx
+++ b/components/reliability-standards/Phase1Base.tsx
@@ -61,4 +61,5 @@
     Pagination,
     Menu,
+    Popover,
 } from "@mantine/core";
 import {
@@ -85,4 +86,6 @@
     ComponentType,
     MergeHighlight,
+    PartDataPatch,
+    PartSource,
     StandardsCatalogue,
     findBaseSubtype,
@@ -92,4 +95,6 @@
 import { hasVocabulary } from "@/lib/standards/catalogue";
 import { parseResistanceOhms, pickBandSubtype } from "@/lib/standards/valueBands";
+import { partField, partTriple, reviewReasons, reviewedPatch, sameTriple } from "@/lib/acceleration/partData";
+import { PrefillTag } from "./acceleration/Prefill";
 import { reliabilityStandardsApi } from "@/lib/api/reliabilityStandards";
 import type { BatchCreateItem, BatchUpdateItem } from "@/lib/api/reliabilityStandards";
@@ -162,4 +167,14 @@
     manufacturer?: string | null;
     mpn?: string | null;
+
+    // --- BOM prefill (feature 8), read-only here --------------------------
+    // The type the import chose and where from; its tag shows while the row's
+    // current type is still this one.
+    prefill: { from: PartSource; triple: ComponentType } | null;
+    // Why the row needs review (D12), and the PATCH that marks it reviewed.
+    review: string[];
+    reviewPatch: PartDataPatch | null;
+    // Package from the BOM (display only, spec section 5).
+    pkg?: string;
 }
 
@@ -220,4 +235,13 @@
     onDeleteExisting: (id: string) => void;
     onDeleteNew: (row: RowState) => void;
+    onMarkReviewed: (row: RowState) => void;
+}
+
+/** The row's current type in the vocabulary it is selected in. */
+function currentTriple(r: RowState, isDataBookBase: boolean): ComponentType | null {
+    const [cc, t, s] = isDataBookBase
+        ? [r.baseClass, r.baseTechnology, r.baseSubtype]
+        : [r.componentClass, r.technology, r.subtype];
+    return cc && t && s ? { component_class: cc, technology: t, subtype: s } : null;
 }
 
@@ -239,4 +263,5 @@
     onDeleteExisting,
     onDeleteNew,
+    onMarkReviewed,
 }: ComponentRowProps) {
     const onPatch = (patch: Partial<RowState>) =>
@@ -281,4 +306,8 @@
             : null;
 
+    // Feature 8 (D12): the BOM / AI tag on a pre-filled type, while unchanged.
+    const prefillFrom =
+        r.prefill && sameTriple(r.prefill.triple, currentTriple(r, isDataBookBase)) ? r.prefill.from : null;
+
     const hl: { label: string; dropped: DroppedField[] } | null = (() => {
         if (!importHighlight) return null;
@@ -316,5 +345,5 @@
                         </Tooltip>
                     )}
-                    {(r.manufacturer || r.mpn) && (
+                    {(r.manufacturer || r.mpn || r.pkg) && (
                         <Tooltip
                             multiline
@@ -324,4 +353,5 @@
                                     {r.manufacturer && <Text size="xs">Mfr: {r.manufacturer}</Text>}
                                     {r.mpn && <Text size="xs">MPN: {r.mpn}</Text>}
+                                    {r.pkg && <Text size="xs">Package: {r.pkg}</Text>}
                                 </Stack>
                             }
@@ -342,4 +372,34 @@
                             {hl.label}
                         </Badge>
+                    )}
+                    {prefillFrom && (
+                        <Tooltip label="Component type pre-filled by the BOM import">
+                            <span><PrefillTag from={prefillFrom} /></span>
+                        </Tooltip>
+                    )}
+                    {r.review.length > 0 && (
+                        <Popover width={320} withArrow shadow="md" withinPortal position="bottom-start">
+                            <Popover.Target>
+                                <ActionIcon variant="subtle" color="yellow" size="sm" aria-label="Needs review">
+                                    <IconAlertTriangle size={14} />
+                                </ActionIcon>
+                            </Popover.Target>
+                            <Popover.Dropdown>
+                                <Stack gap={6}>
+                                    <Text size="xs" fw={600}>Needs review</Text>
+                                    {r.review.map((reason, i) => (
+                                        <Text key={i} size="xs">{reason}</Text>
+                                    ))}
+                                    {r.reviewPatch && (
+                                        <Group justify="flex-end">
+                                            <Button size="compact-xs" variant="default" disabled={isReadOnly}
+                                                onClick={() => onMarkReviewed(r)}>
+                                                Mark reviewed
+                                            </Button>
+                                        </Group>
+                                    )}
+                                </Stack>
+                            </Popover.Dropdown>
+                        </Popover>
                     )}
                 </Group>
@@ -658,4 +718,6 @@
     // Search filter over existing rows (by name).
     const [query, setQuery] = useState("");
+    // Needs-review filter (feature 8, D12).
+    const [reviewOnly, setReviewOnly] = useState(false);
 
     // Netlist upload (auto-create drafts from a SPICE .net file).
@@ -882,4 +944,12 @@
             manufacturer: c.manufacturer,
             mpn: c.mpn,
+            prefill: (() => {
+                const leaf = partTriple(c, "leaf");
+                return leaf && leaf.from !== "user" ? { from: leaf.from, triple: leaf.value } : null;
+            })(),
+            review: reviewReasons(c),
+            reviewPatch: reviewedPatch(c),
+            pkg: typeof partField(c, "package")?.value === "string"
+                ? (partField(c, "package")?.value as string) : undefined,
         };
     };
@@ -919,6 +989,9 @@
     );
 
+    const reviewCount = existingRows.filter((r) => r.review.length > 0).length;
     const visibleExistingRows = existingRows.filter(
-        (r) => query.trim() === "" || r.name.toLowerCase().includes(query.trim().toLowerCase()),
+        (r) =>
+            (query.trim() === "" || r.name.toLowerCase().includes(query.trim().toLowerCase())) &&
+            (!reviewOnly || r.review.length > 0),
     );
 
@@ -1056,4 +1129,7 @@
                 lambdaPackage: "",
                 elementCount: "",
+                prefill: null,
+                review: [],
+                reviewPatch: null,
             },
         ]);
@@ -1629,4 +1705,21 @@
     );
     const onDeleteExisting = useCallback((id: string) => void deleteRow(id), [deleteRow]);
+    // "Mark reviewed": the flagged part-data values, re-sent as the user's own.
+    const onMarkReviewed = useCallback(
+        (row: RowState) => {
+            if (!row.id || !row.reviewPatch) return;
+            reliabilityStandardsApi
+                .updateComponent(row.id, { partData: row.reviewPatch })
+                .then(() => onChanged())
+                .catch((err: unknown) =>
+                    notifications.show({
+                        title: "Could not mark reviewed",
+                        message: err instanceof Error ? err.message : "Update failed",
+                        color: "red",
+                    }),
+                );
+        },
+        [onChanged],
+    );
     const onDeleteNew = useCallback(
         (row: RowState) => {
@@ -1654,12 +1747,28 @@
                 <Group justify="space-between" align="center" wrap="nowrap">
                     {existingRows.length > 0 ? (
-                        <TextInput
-                            placeholder="Search components by name…"
-                            value={query}
-                            onChange={(e) => setQuery(e.currentTarget.value)}
-                            leftSection={<IconSearch size={16} />}
-                            size="xs"
-                            style={{ maxWidth: 320, flex: 1 }}
-                        />
+                        <Group gap="xs" wrap="nowrap" style={{ flex: 1 }}>
+                            <TextInput
+                                placeholder="Search components by name…"
+                                value={query}
+                                onChange={(e) => setQuery(e.currentTarget.value)}
+                                leftSection={<IconSearch size={16} />}
+                                size="xs"
+                                style={{ maxWidth: 320, flex: 1 }}
+                            />
+                            {(reviewCount > 0 || reviewOnly) && (
+                                <Button
+                                    size="xs"
+                                    variant={reviewOnly ? "light" : "default"}
+                                    color={reviewOnly ? "yellow" : undefined}
+                                    leftSection={<IconAlertTriangle size={14} />}
+                                    onClick={() => {
+                                        setReviewOnly((v) => !v);
+                                        setPage(1);
+                                    }}
+                                >
+                                    Needs review ({reviewCount})
+                                </Button>
+                            )}
+                        </Group>
                     ) : (
                         <Text size="xs" c="dimmed">
@@ -1802,4 +1911,5 @@
                             onDeleteExisting={onDeleteExisting}
                             onDeleteNew={onDeleteNew}
+                            onMarkReviewed={onMarkReviewed}
                         />
                     ))}
@@ -1823,4 +1933,5 @@
                             onDeleteExisting={onDeleteExisting}
                             onDeleteNew={onDeleteNew}
+                            onMarkReviewed={onMarkReviewed}
                         />
                     ))}
```

- [ ] **Step 3: Gates.**
  - `npx tsc --noEmit` exits 0.
  - `npx eslint` on the two files reports no errors.
  - `npm run test:unit` counts `# pass 56`.

- [ ] **Step 4: Commit**

```bash
git add components/reliability-standards/acceleration/Prefill.tsx components/reliability-standards/Phase1Base.tsx
git commit -q -F - <<'EOF'
Show pre-filled types, review reasons and a Needs-review filter in Base

Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>
EOF
```

---

### Task 10: The mapping step — the `auto` tag, with Undo (D6)

**Files:**
- Modify: `components/reliability-standards/MappingReview.tsx` (the imports, `persist` ~L145-197, the Confirmed cell ~L376-393)

**Interfaces:**
- Consumes: `isAutoConfirmed` and `updateComponent(..., {partData})`.
- Produces:
  - A confirmed row whose stored mapping equals `partData.mapping` shows `auto` + **Undo**. Undo sends `{mappingConfirmed: false, partData: {mapping: null}}`.
  - Every un-confirm or override through `persist` also deletes `partData.mapping`.
  - The override Select still works on auto rows.

- [ ] **Step 1: Apply the diff**

```diff
--- a/components/reliability-standards/MappingReview.tsx
+++ b/components/reliability-standards/MappingReview.tsx
@@ -85,4 +85,5 @@
 } from "@/types/reliabilityStandards";
 import { reliabilityStandardsApi } from "@/lib/api/reliabilityStandards";
+import { isAutoConfirmed } from "@/lib/acceleration/partData";
 
 interface Props {
@@ -180,4 +181,6 @@
             await reliabilityStandardsApi.updateComponent(c.id, {
                 mappingConfirmed: confirmed,
+                // An un-confirm drops the import's auto-confirmation (feature 8).
+                ...(confirmed ? {} : { partData: { mapping: null } }),
             });
             return;
@@ -194,5 +197,26 @@
             draft_request: patch,
             mappingConfirmed: confirmed,
+            ...(confirmed ? {} : { partData: { mapping: null } }),
         });
+    };
+
+    /** Undo an auto-confirmation (feature 8, D6): back to awaiting the user. */
+    const onUnconfirm = async (c: ReliabilityComponent) => {
+        setBusy(c.id);
+        try {
+            await reliabilityStandardsApi.updateComponent(c.id, {
+                mappingConfirmed: false,
+                partData: { mapping: null },
+            });
+            onChanged();
+        } catch (err) {
+            notifications.show({
+                title: "Could not undo",
+                message: err instanceof Error ? err.message : "Update failed",
+                color: "red",
+            });
+        } finally {
+            setBusy(null);
+        }
     };
 
@@ -380,4 +404,27 @@
                                             </ThemeIcon>
                                             <Text size="xs" c="teal">Confirmed</Text>
+                                            {isAutoConfirmed(c) && (
+                                                <>
+                                                    <Tooltip
+                                                        multiline
+                                                        w={260}
+                                                        label="Confirmed at import: an unambiguous type picked with high confidence."
+                                                    >
+                                                        <Badge size="xs" variant="outline" color="gray" style={{ textTransform: "none" }}>
+                                                            auto
+                                                        </Badge>
+                                                    </Tooltip>
+                                                    <Button
+                                                        size="compact-xs"
+                                                        variant="subtle"
+                                                        color="gray"
+                                                        onClick={() => onUnconfirm(c)}
+                                                        loading={busy === c.id}
+                                                        disabled={isReadOnly || (busy !== null && busy !== c.id)}
+                                                    >
+                                                        Undo
+                                                    </Button>
+                                                </>
+                                            )}
                                         </Group>
                                     ) : (
```

- [ ] **Step 2: Gates.** `npx tsc --noEmit` exits 0, and `npx eslint components/reliability-standards/MappingReview.tsx` reports no errors.

- [ ] **Step 3: Commit**

```bash
git add components/reliability-standards/MappingReview.tsx
git commit -q -F - <<'EOF'
Tag auto-confirmed mappings and let the user undo them

Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>
EOF
```

---

### Task 11: Acceleration adapters take part-data defaults (D5, D7, D8, D12)

**Files:**
- Modify: `lib/acceleration/types.ts` (`Adapter<F>`)
- Modify: `lib/acceleration/suggestions.ts`
- Modify: `lib/acceleration/specAdapter.ts` (`SpecForm`, `init` ~L45-77, a new `partInputs`)
- Modify: `lib/acceleration/iecAdapter.ts` (`IecForm`, `init` ~L132-187, a new `partInputs`, pi_I in `gaps` ~L296 and `build` ~L384)
- Modify (minimal, to keep the tree compiling): `acceleration/SpecSectionInputs.tsx` and `acceleration/IecSectionInputs.tsx`. The two removed `…FromBom` booleans become `tags`; Task 12 builds the real UI.
- Test: `lib/acceleration/fixtures.ts`, `specAdapter.test.ts`, `iecAdapter.test.ts`, `suggestions.test.ts`

**Interfaces:**
- Consumes: `partNumber`, `partChoice`, `resolve`, `Resolved`, `Prefill`, `PartInput`, `MODE_PART_KEY`, `modeInputPrefill`, `storedTriple` and `overridePatch`.
- Produces:
  - `Adapter<F>.partInputs(ctx, c, f) -> Partial<Record<PartKey, PartInput>>`.
  - `SpecForm`: `uMaxFromBom` is replaced by `tags` and `mismatch` over `SpecPartField = "uMax"|"rated"|"quality"|"modeInput"`.
  - `IecForm`: `uRatFromBom` is replaced by `tags` and `mismatch` over `IecPartField`, and the form gains `iMode`, `iOp` and `iRat`. `IEC_PART_KEY` maps each field to its `PartKey`.
  - `suggestions.ts`: `legacyRatedVoltage(c)` and `legacyLongLife(c)`, rule-sourced and for capacitors only.
- Rules:
  - A saved request value wins; a differing non-user part-data value becomes its `mismatch`.
  - A missing value takes part data and its tag; a `user` source is used untagged.

- [ ] **Step 1: Write the failing tests**

```diff
--- a/lib/acceleration/fixtures.ts
+++ b/lib/acceleration/fixtures.ts
@@ -52,4 +52,6 @@
     LAMP: T("lamp", "halogen", "standard"),
     B62380: T("resistor", "film", "standard"),
+    LED: T("opto_emitter", "led", "standard"),
+    CERAMIC: T("capacitor", "ceramic", "standard"),
 };
 
@@ -94,5 +96,10 @@
             { technology: "metal_oxide", label: "Metal Oxide", subtypes: [sub("standard", "none", 85)] }] },
         { component_class: "capacitor", label: "Capacitor", family: "capacitor", technologies: [
-            { technology: "film", label: "Film", subtypes: [sub("paper_metallized", "ratio_cap", 40)] }] },
+            { technology: "film", label: "Film", subtypes: [sub("paper_metallized", "ratio_cap", 40)] },
+            { technology: "ceramic", label: "Ceramic", subtypes: [
+                { ...sub("standard", "ratio_cap", 40), mode_input: "ceramic_class" as const }] }] },
+        { component_class: "opto_emitter", label: "Opto Emitter", family: "optoelectronic", technologies: [
+            { technology: "led", label: "LED", subtypes: [
+                { ...sub("standard", "none", 25), current: "ratio_led" as const, mode_input: "package_type" as const }] }] },
         { component_class: "logic", label: "Logic", family: "ic", technologies: [
             { technology: "cmos", label: "CMOS", subtypes: [sub("logic_analog_switch_bus", "absolute", 70)] }] },
```

```diff
--- a/lib/acceleration/specAdapter.test.ts
+++ b/lib/acceleration/specAdapter.test.ts
@@ -2,4 +2,5 @@
 import assert from "node:assert/strict";
 import { specAdapter } from "./specAdapter";
+import { omitKey, overridePatch } from "./partData";
 import { CATALOGUE, OP_TAX, comp, doc, triples } from "./fixtures";
 import type { AdapterContext } from "./types";
@@ -16,5 +17,5 @@
     assert.equal(f.uMode, "split");
     assert.equal(f.uMax, 63);
-    assert.equal(f.uMaxFromBom, true);
+    assert.equal(f.tags.uMax, "rule");
 });
 
@@ -108,5 +109,5 @@
     assert.equal(f.uOp, 12.5);
     assert.equal(f.uMax, 25);
-    assert.equal(f.uMaxFromBom, false);
+    assert.equal(f.tags.uMax, undefined);
 });
 
@@ -126,2 +127,49 @@
     assert.equal(specAdapter.setCell(ctx, c, ratio, "theta", 65).theta, 65);
 });
+
+// --- feature 8: part data ---------------------------------------------------------
+
+const RULE = (value: unknown) => ({ value, source: "rule" as const, evidence: "e", confidence: "high" as const });
+const AI = (value: unknown) => ({ value, source: "ai" as const, evidence: "e", confidence: "medium" as const });
+const withPart = (extra: Record<string, unknown>, partData: Record<string, unknown>) =>
+    comp({ base_component: triples.MKT, ...extra }, { partData });
+
+test("part data pre-fills U_max, the rated temperature and LL, each tagged", () => {
+    const f = specAdapter.init(ctx, withPart({}, { ratedVoltage: AI(50), ratedTemperature: RULE(105), qualityGrade: RULE("LL") }));
+    assert.equal(f.uMode, "split");
+    assert.equal(f.uMax, 50);
+    assert.equal(f.rated, 105);
+    assert.equal(f.quality, "LL");
+    assert.deepEqual(f.tags, { uMax: "ai", rated: "rule", quality: "rule" });
+    assert.deepEqual(f.mismatch, {});
+});
+
+test("a saved value wins and a differing BOM value becomes the chip", () => {
+    const f = specAdapter.init(ctx, withPart({ voltage: { u_op: 12.5, u_rat: 25 } }, { ratedVoltage: RULE(63) }));
+    assert.equal(f.uMax, 25);
+    assert.equal(f.tags.uMax, undefined);
+    assert.equal(f.mismatch.uMax?.value, 63);
+});
+
+test("the user's own part data is used untagged and is never a mismatch", () => {
+    const f = specAdapter.init(ctx, withPart({}, { ratedVoltage: { ...RULE(40), source: "user" } }));
+    assert.equal(f.uMax, 40);
+    assert.deepEqual(f.tags, {});
+});
+
+test("long life in a capacitor's description fills LL (D7); a regulator's 5 V is no U_max (D8)", () => {
+    const cap = specAdapter.init(ctx, mkt({ bom_description: "Aluminium electrolytic 25V long life" }));
+    assert.equal(cap.quality, "LL");
+    assert.equal(cap.tags.quality, "rule");
+    const ic = specAdapter.init(ctx, comp({ base_component: triples.CMOS_B, bom_description: "5V LDO regulator" }));
+    assert.equal(ic.uMax, "");
+    assert.equal(ic.tags.uMax, undefined);
+});
+
+test("a save records only the values the user typed away from the BOM", () => {
+    const c = withPart({}, { ratedVoltage: RULE(63) });
+    const f = specAdapter.init(ctx, c);
+    assert.equal(overridePatch(c, specAdapter.partInputs(ctx, c, f)), null);
+    const edited = { ...f, uMax: 40, tags: omitKey(f.tags, "uMax") };
+    assert.deepEqual(overridePatch(c, specAdapter.partInputs(ctx, c, edited)), { ratedVoltage: { value: 40 } });
+});
```

```diff
--- a/lib/acceleration/iecAdapter.test.ts
+++ b/lib/acceleration/iecAdapter.test.ts
@@ -2,4 +2,5 @@
 import assert from "node:assert/strict";
 import { iecAdapter } from "./iecAdapter";
+import { overridePatch } from "./partData";
 import { BASE_TAX, CATALOGUE, TAX, comp, doc, triples } from "./fixtures";
 import type { AdapterContext } from "./types";
@@ -34,5 +35,5 @@
     assert.equal(f.uMode, "split");
     assert.equal(f.uRat, 63);
-    assert.equal(f.uRatFromBom, true);
+    assert.equal(f.tags.uRat, "rule");
     assert.ok(iecAdapter.gaps(ctx, c, f).some((g) => g.field === "uOp" && g.section === "pi_U"));
     const req = iecAdapter.build(ctx, c, { ...f, thetaOpDirect: 70, uOp: 37.8 })!;
@@ -106,2 +107,70 @@
     assert.equal(iecAdapter.summary(ctx, c, deltaT).theta, "θ_amb + ΔT");
 });
+
+// --- feature 8: part data ---------------------------------------------------------
+
+const RULE = (value: unknown) => ({ value, source: "rule" as const, evidence: "e", confidence: "high" as const });
+const AI = (value: unknown) => ({ value, source: "ai" as const, evidence: "e", confidence: "medium" as const });
+const mctx: AdapterContext = { ...ctx, document: doc("Custom", "IEC61709", "IEC61709") };
+
+test("a resistor's BOM power starts on the P_rat method with θ_max filled", () => {
+    const c = comp({ component: triples.RES, lambda_ref: 0.4 },
+                   { partData: { ratedPower: RULE(0.25), ratedTemperature: RULE(155) } });
+    const f = iecAdapter.init(ctx, c);
+    assert.equal(f.thetaOpMethod, "resistor_computed");
+    assert.equal(f.pRat, 0.25);
+    assert.equal(f.thetaMax, 155);
+    assert.deepEqual(f.tags, { pRat: "rule", thetaMax: "rule", ratedTemp: "rule" });
+    assert.deepEqual(iecAdapter.gaps(ctx, c, f).map((g) => g.field), ["thetaAmb", "pOp"]);
+});
+
+test("an LED's rated current opens split current entry; the ratio is computed", () => {
+    const c = comp({ component: triples.LED, lambda_ref: 1 },
+                   { partData: { ledCurrent: RULE(0.02), packageType: AI("window") } });
+    const f = iecAdapter.init(mctx, c);
+    assert.equal(f.iMode, "split");
+    assert.equal(f.iRat, 0.02);
+    assert.equal(f.packageType, "window");
+    assert.equal(f.tags.modeInput, "ai");
+    assert.deepEqual(iecAdapter.gaps(mctx, c, f).map((g) => g.field), ["thetaOpDirect", "iOp"]);
+    const req = iecAdapter.build(mctx, c, { ...f, thetaOpDirect: 40, iOp: 0.01 })!;
+    assert.deepEqual(req.current, { i_op_over_i_rat: 0.5 });
+    assert.deepEqual(req.failure_mode, { package_type: "window" });
+});
+
+test("relay contact ratings and construction come from part data", () => {
+    const c = comp({ component: triples.RELAY, lambda_ref: 10 }, { partData: {
+        contactVoltage: RULE(250), contactCurrent: RULE(5), relayConstruction: AI("metal_glass_ceramic") } });
+    const f = iecAdapter.init(ctx, c);
+    assert.equal(f.relayURat, 250);
+    assert.equal(f.relayIRat, 5);
+    assert.equal(f.relayConstruction, "metal_glass_ceramic");
+    assert.deepEqual(iecAdapter.gaps(ctx, c, f).map((g) => g.field), ["thetaOpDirect", "relayS", "relaySRef"]);
+});
+
+test("a ceramic class is pre-filled; a saved class that differs is flagged", () => {
+    const c = comp({ component: triples.CERAMIC, lambda_ref: 1 },
+                   { partData: { ceramicClass: RULE("class2_3"), ratedVoltage: RULE(50) } });
+    const f = iecAdapter.init(mctx, c);
+    assert.equal(f.ceramicClass, "class2_3");
+    assert.equal(f.uRat, 50);
+    assert.equal(f.uMode, "split");
+    const saved = comp({ component: triples.CERAMIC, lambda_ref: 1, failure_mode: { ceramic_class: "class1" } },
+                       { partData: { ceramicClass: RULE("class2_3") } });
+    const g = iecAdapter.init(mctx, saved);
+    assert.equal(g.ceramicClass, "class1");
+    assert.equal(g.mismatch.modeInput?.value, "class2_3");
+});
+
+test("the legacy description voltage fills U_rat only on a capacitor (D8)", () => {
+    const ic = iecAdapter.init(ctx, comp({ component: triples.CMOS, lambda_ref: 5, bom_description: "5V LDO regulator" }));
+    assert.equal(ic.uRat, "");
+});
+
+test("a save patches only what the user changed away from the BOM", () => {
+    const c = comp({ component: triples.RELAY, lambda_ref: 10 }, { partData: { contactVoltage: RULE(250) } });
+    const f = iecAdapter.init(ctx, c);
+    assert.equal(overridePatch(c, iecAdapter.partInputs(ctx, c, f)), null);
+    assert.deepEqual(overridePatch(c, iecAdapter.partInputs(ctx, c, { ...f, relayURat: 125 })),
+                     { contactVoltage: { value: 125 } });
+});
```

```diff
--- a/lib/acceleration/suggestions.test.ts
+++ b/lib/acceleration/suggestions.test.ts
@@ -19,5 +19,5 @@
 });
 
-test("long life only suggests LL", () => {
+test("long life reads as LL", () => {
     assert.equal(suggestQualityGrade("470uF 25V long life"), "LL");
     assert.equal(suggestQualityGrade("Long-life electrolytic"), "LL");
```

- [ ] **Step 2: Run them to verify they fail**

Run: `npm run test:unit`
Expected: the new tests FAIL (e.g. `TypeError: Cannot read properties of undefined (reading 'uMax')`, `partInputs is not a function`).

- [ ] **Step 3: Implement**

```diff
--- a/lib/acceleration/types.ts
+++ b/lib/acceleration/types.ts
@@ -2,8 +2,9 @@
 /** Shared vocabulary of the acceleration step's pure logic (feature 7). */
 import type {
-    BaseTaxonomyResponse, ComponentType, FailureRateRequest, OperatingTaxonomyResponse,
+    BaseTaxonomyResponse, ComponentType, FailureRateRequest, OperatingTaxonomyResponse, PartKey,
     ReliabilityComponent, ReliabilityDocument, StandardsCatalogue, TaxonomyResponse,
 } from "@/types/reliabilityStandards";
 import type { Num } from "./num";
+import type { PartInput } from "./partData";
 
 /** One accordion. Factor keys match breakdown.factors; the other three are
@@ -71,3 +72,6 @@
     /** Read-only text for inputs the Table cannot edit inline. */
     summary(ctx: AdapterContext, c: ReliabilityComponent, f: F): { theta: string | null; voltage: string | null };
+    /** The part-data inputs the form holds, beside the saved values, so a save
+     *  can record the ones the user typed away from the BOM (feature 8, D4). */
+    partInputs(ctx: AdapterContext, c: ReliabilityComponent, f: F): Partial<Record<PartKey, PartInput>>;
 }
```

```diff
--- a/lib/acceleration/suggestions.ts
+++ b/lib/acceleration/suggestions.ts
@@ -1,12 +1,14 @@
 // lib/acceleration/suggestions.ts
 /**
- * Hints read from a BOM row's Description (feature 7, D10). The BOM import keeps
- * the text as `request.bom_description` until the row is first computed.
+ * Hints read from a BOM row's Description (feature 7, D10), kept for rows
+ * imported before part data existed (feature 8). The BOM import keeps the text
+ * as `request.bom_description` until the row is first computed.
  *
- * A rated voltage PRE-FILLS U_max / U_rat (tagged "from BOM"; the user can
- * overwrite it). "Long life" only SUGGESTS quality grade LL -- a grade is never
- * defaulted.
+ * Feature 8 narrows them to where they are ratings (D8) and fills LL when the
+ * text says long life (D7): legacyRatedVoltage / legacyLongLife return a
+ * rule-sourced prefill for CAPACITORS only -- "5V LDO regulator" is not a U_rat.
  */
 import type { ReliabilityComponent } from "@/types/reliabilityStandards";
+import { type Prefill, storedTriple } from "./partData";
 
 export function bomDescription(c: ReliabilityComponent): string | null {
@@ -29,2 +31,16 @@
     return text && /long[\s-]?life/i.test(text) ? "LL" : null;
 }
+
+const isCapacitor = (c: ReliabilityComponent) => storedTriple(c)?.component_class === "capacitor";
+
+/** The description's voltage as a capacitor's rated voltage, or null. */
+export function legacyRatedVoltage(c: ReliabilityComponent): Prefill<number> | null {
+    const v = isCapacitor(c) ? parseRatedVoltage(bomDescription(c)) : null;
+    return v === null ? null : { value: v, from: "rule", evidence: `Description: ${bomDescription(c)}` };
+}
+
+/** "long life" in a capacitor's description as quality grade LL, or null. */
+export function legacyLongLife(c: ReliabilityComponent): Prefill<"LL"> | null {
+    return isCapacitor(c) && suggestQualityGrade(bomDescription(c))
+        ? { value: "LL", from: "rule", evidence: `Description: ${bomDescription(c)}` } : null;
+}
```

```diff
--- a/lib/acceleration/specAdapter.ts
+++ b/lib/acceleration/specAdapter.ts
@@ -12,5 +12,5 @@
 import type {
     BaseComponentType, ComponentType, FailureModeInput, FailureRateRequest,
-    OperatingTaxonomySubtype, ReliabilityComponent,
+    OperatingTaxonomySubtype, PartKey, PartSource, ReliabilityComponent,
 } from "@/types/reliabilityStandards";
 import { findBaseSubtype } from "@/types/reliabilityStandards";
@@ -19,6 +19,13 @@
 } from "@/lib/standards/catalogue";
 import { type Num, numOrNull } from "./num";
-import { bomDescription, parseRatedVoltage } from "./suggestions";
+import {
+    MODE_PART_KEY, type PartInput, type Prefill, type Resolved, modeInputPrefill, partChoice,
+    partNumber, resolve,
+} from "./partData";
+import { legacyLongLife, legacyRatedVoltage } from "./suggestions";
 import type { Adapter, AdapterContext, Cell, CellKey, Gap, SectionKey } from "./types";
+
+/** Form fields a BOM prefill can supply (feature 8). */
+export type SpecPartField = "uMax" | "rated" | "quality" | "modeInput";
 
 export interface SpecForm {
@@ -28,6 +35,4 @@
     uMode: "ratio" | "split";
     ratio: Num; uOp: Num; uMax: Num;
-    /** U_max was pre-filled from the BOM description and not edited since. */
-    uMaxFromBom: boolean;
     /** Absolute supply voltage (CMOS B). */
     u: Num;
@@ -37,4 +42,8 @@
     k: Num;
     modeInput: FailureModeInput;
+    /** Where a pre-filled value came from, per field, until it is edited (D12). */
+    tags: Partial<Record<SpecPartField, PartSource>>;
+    /** The BOM's value where a saved value differs from it (the chip). */
+    mismatch: Partial<Record<SpecPartField, Prefill<number | string>>>;
 }
 
@@ -57,22 +66,61 @@
     const drift = q.drift_sensitive as boolean | null | undefined;
     const split = typeof v?.u_op === "number" && typeof v?.u_rat === "number";
-    const bomUMax = v ? null : parseRatedVoltage(bomDescription(c));
+    const ratio = typeof v?.u_op_over_u_rat === "number";
+    // Feature 8: part data (else a legacy capacitor description) fills what the
+    // saved request lacks; a saved value that differs is kept and flagged.
+    const uMax: Resolved<number> = ratio && !split ? resolve<number>(null, null)
+        : resolve(split ? (v?.u_rat as number) : null, partNumber(c, "ratedVoltage") ?? legacyRatedVoltage(c));
+    const rated = resolve(typeof q.rated_junction_temp === "number" ? q.rated_junction_temp : null,
+                          partNumber(c, "ratedTemperature"));
+    const storedGrade = q.quality_grade === "LL" || q.quality_grade === "GP" ? q.quality_grade : null;
+    const grade = resolve<string>(storedGrade, partChoice(c, "qualityGrade", ["LL"] as const) ?? legacyLongLife(c));
+    const fm = (q.failure_mode as FailureModeInput | undefined) ?? {};
+    const mi = specModeInput(ctx, c);
+    const mode = mi ? resolve<number | string>((fm[mi] as number | string | null | undefined) ?? null,
+                                               modeInputPrefill(c, mi)) : null;
+    const tags: SpecForm["tags"] = {};
+    const mismatch: SpecForm["mismatch"] = {};
+    const record = (k: SpecPartField, r: Resolved<number | string> | null) => {
+        if (r?.from) tags[k] = r.from;
+        if (r?.mismatch) mismatch[k] = r.mismatch;
+    };
+    record("uMax", uMax); record("rated", rated); record("quality", grade); record("modeInput", mode);
     return {
         opClass: oc?.component_class ?? null, opTech: oc?.technology ?? null, opSubtype: oc?.subtype ?? null,
         theta: top?.method === "direct" && top.theta_op !== undefined ? top.theta_op : "",
-        rated: (q.rated_junction_temp as number | null | undefined) ?? "",
-        uMode: split || (typeof v?.u_op_over_u_rat !== "number" && bomUMax !== null) ? "split" : "ratio",
+        rated: rated.value,
+        uMode: split || (!ratio && uMax.value !== "") ? "split" : "ratio",
         ratio: v?.u_op_over_u_rat ?? "",
         uOp: split ? (v?.u_op as number) : "",
-        uMax: split ? (v?.u_rat as number) : bomUMax ?? "",
-        uMaxFromBom: !split && bomUMax !== null,
+        uMax: uMax.value,
         u: !split && typeof v?.u_op === "number" ? v.u_op : "",
-        quality: (q.quality_grade as "LL" | "GP" | null | undefined) ?? null,
+        quality: grade.value === "LL" || grade.value === "GP" ? grade.value : null,
         drift: drift === undefined || drift === null ? null : drift ? "yes" : "no",
         intermittent: !!dc && dc.w !== undefined && dc.w < 1,
         w: dc?.w ?? "", theta0: dc?.theta_0 ?? "",
         k: ms?.k ?? "",
-        modeInput: (q.failure_mode as FailureModeInput | undefined) ?? {},
-    };
+        modeInput: mi && mode?.from ? { ...fm, [mi]: mode.value } : fm,
+        tags, mismatch,
+    };
+}
+
+/** The form's part-data inputs beside the saved values, for the override
+ *  PATCH (feature 8, D4). */
+function partInputs(ctx: AdapterContext, c: ReliabilityComponent, f: SpecForm): Partial<Record<PartKey, PartInput>> {
+    const q = c.request ?? {};
+    const v = q.voltage as StoredVoltage | undefined;
+    const fm = (q.failure_mode as FailureModeInput | undefined) ?? {};
+    const out: Partial<Record<PartKey, PartInput>> = {
+        ratedTemperature: { value: f.rated, stored: typeof q.rated_junction_temp === "number" ? q.rated_junction_temp : null },
+        qualityGrade: { value: f.quality, stored: typeof q.quality_grade === "string" ? q.quality_grade : null },
+    };
+    if (f.uMode === "split") out.ratedVoltage = { value: f.uMax, stored: typeof v?.u_rat === "number" ? v.u_rat : null };
+    const mi = specModeInput(ctx, c);
+    const key = mi ? MODE_PART_KEY[mi] : null;
+    if (mi && key) {
+        out[key] = { value: (f.modeInput[mi] as string | null | undefined) ?? null,
+                     stored: (fm[mi] as string | null | undefined) ?? null };
+    }
+    return out;
 }
 
@@ -272,4 +320,4 @@
     sections, gaps, build,
     lambdaRef: (ctx, c) => lambdaRef(ctx, c),
-    partType, modelTriple, cells, setCell, summary,
+    partType, modelTriple, cells, setCell, summary, partInputs,
 };
```

```diff
--- a/lib/acceleration/iecAdapter.ts
+++ b/lib/acceleration/iecAdapter.ts
@@ -12,11 +12,15 @@
  */
 import type {
-    BaseComponentType, ComponentType, CustomOperatingInput, FailureRateRequest,
-    ReliabilityComponent, TaxonomySubtype, ThetaOpInput, ThetaRefInput,
+    BaseComponentType, ComponentType, CustomOperatingInput, FailureModeInput, FailureRateRequest,
+    PartKey, PartSource, ReliabilityComponent, TaxonomySubtype, ThetaOpInput, ThetaRefInput,
 } from "@/types/reliabilityStandards";
 import { findBaseSubtype, needsUserBaseRate } from "@/types/reliabilityStandards";
 import { hasVocabulary, modesSplits } from "@/lib/standards/catalogue";
 import { type Num, numOrNull } from "./num";
-import { bomDescription, parseRatedVoltage } from "./suggestions";
+import {
+    MODE_PART_KEY, type PartInput, type Prefill, type Resolved, modeInputPrefill, partChoice,
+    partNumber, resolve,
+} from "./partData";
+import { legacyRatedVoltage } from "./suggestions";
 import type { Adapter, AdapterContext, Cell, CellKey, Gap, SectionKey } from "./types";
 
@@ -25,4 +29,16 @@
 export type ThetaRefMethod = "table" | "custom" | "inductor_ref";
 type Load = "resistive" | "capacitive" | "inductive";
+
+/** Form fields a BOM prefill can supply (feature 8). */
+export type IecPartField =
+    | "uRat" | "pRat" | "thetaMax" | "ratedTemp" | "iRat"
+    | "relayURat" | "relayIRat" | "relayConstruction" | "switchURat" | "switchIRat" | "modeInput";
+
+/** The part-data key behind each prefillable field (modeInput: see MODE_PART_KEY). */
+export const IEC_PART_KEY: Record<Exclude<IecPartField, "modeInput">, PartKey> = {
+    uRat: "ratedVoltage", pRat: "ratedPower", thetaMax: "ratedTemperature", ratedTemp: "ratedTemperature",
+    iRat: "ledCurrent", relayURat: "contactVoltage", relayIRat: "contactCurrent",
+    relayConstruction: "relayConstruction", switchURat: "contactVoltage", switchIRat: "contactCurrent",
+};
 
 export interface IecForm {
@@ -36,6 +52,7 @@
     uMode: "ratio" | "split";
     uOp: Num; uRatio: Num; uRat: Num;
-    /** U_rat was pre-filled from the BOM description and not edited since. */
-    uRatFromBom: boolean;
+    /** LED current entry: I_op and I_rat (the ratio is computed), or the ratio. */
+    iMode: "ratio" | "split";
+    iOp: Num; iRat: Num;
     iRatio: Num; ratedTemp: Num;
     relayURat: Num; relayIRat: Num; relayLoad: Load; relayCurrentType: "dc" | "ac";
@@ -47,4 +64,8 @@
     packageType: "window" | "fibre" | ""; ceramicClass: "class1" | "class2_3" | "";
     nominalVoltage: Num; material: "si" | "gaas" | "";
+    /** Where a pre-filled value came from, per field, until it is edited (D12). */
+    tags: Partial<Record<IecPartField, PartSource>>;
+    /** The BOM's value where a saved value differs from it (the chip). */
+    mismatch: Partial<Record<IecPartField, Prefill<number | string>>>;
 }
 
@@ -130,5 +151,7 @@
 }
 
-function init(_ctx: AdapterContext, c: ReliabilityComponent): IecForm {
+const numOrNone = (r: Rec, k: string): number | null => (typeof r[k] === "number" ? (r[k] as number) : null);
+
+function init(ctx: AdapterContext, c: ReliabilityComponent): IecForm {
     const r = c.request ?? {};
     const top = obj(r.theta_op), tref = obj(r.theta_ref), volt = obj(r.voltage);
@@ -137,9 +160,44 @@
     const m = top.method;
     const derived = m === "computed" || m === "delta_t" || m === "resistor_computed";
-    const hasVoltage = r.voltage !== undefined && r.voltage !== null;
     const split = typeof volt.u_op === "number" && typeof volt.u_rat === "number";
-    const bomURat = hasVoltage ? null : parseRatedVoltage(bomDescription(c));
+    const ratioV = typeof volt.u_op_over_u_rat === "number";
+    // Feature 8: part data fills what the saved request lacks, scoped to the
+    // part's family; a saved value that differs is kept and flagged.
+    const fam = iecFamily(ctx, c);
+    const res = m === "resistor_computed";
+    const uRat: Resolved<number> = ratioV && !split ? resolve<number>(null, null)
+        : resolve(numOrNone(volt, "u_rat"), partNumber(c, "ratedVoltage") ?? legacyRatedVoltage(c));
+    const pRat = resolve(res ? numOrNone(top, "p_rat") : null, fam === "resistor" ? partNumber(c, "ratedPower") : null);
+    const thetaMax = resolve(res ? numOrNone(top, "theta_max") : null,
+                             fam === "resistor" ? partNumber(c, "ratedTemperature") : null);
+    const ratedTemp = resolve(numOrNone(r, "rated_junction_temp"), partNumber(c, "ratedTemperature"));
+    const iRatioStored = typeof cur.i_op_over_i_rat === "number";
+    const iRat = iRatioStored ? resolve<number>(null, null) : resolve(null, partNumber(c, "ledCurrent"));
+    const relayURat = resolve(numOrNone(relay, "u_rat"), fam === "relay" ? partNumber(c, "contactVoltage") : null);
+    const relayIRat = resolve(numOrNone(relay, "i_rat"), fam === "relay" ? partNumber(c, "contactCurrent") : null);
+    const switchURat = resolve(numOrNone(sw, "u_rat"), fam === "switch" ? partNumber(c, "contactVoltage") : null);
+    const switchIRat = resolve(numOrNone(sw, "i_rat"), fam === "switch" ? partNumber(c, "contactCurrent") : null);
+    const construction = resolve<string>(
+        typeof relay.supporting_construction === "string" ? relay.supporting_construction : null,
+        fam === "relay" ? partChoice(c, "relayConstruction", ["plastic", "metal_glass_ceramic"] as const) : null);
+    const mi = iecModeInput(ctx, c);
+    const mode = mi ? resolve<number | string>((fm[mi] as number | string | null | undefined) ?? null,
+                                               modeInputPrefill(c, mi)) : null;
+    const tags: IecForm["tags"] = {};
+    const mismatch: IecForm["mismatch"] = {};
+    const record = (k: IecPartField, x: Resolved<number | string> | null) => {
+        if (x?.from) tags[k] = x.from;
+        if (x?.mismatch) mismatch[k] = x.mismatch;
+    };
+    record("uRat", uRat); record("pRat", pRat); record("thetaMax", thetaMax); record("ratedTemp", ratedTemp);
+    record("iRat", iRat); record("relayURat", relayURat); record("relayIRat", relayIRat);
+    record("relayConstruction", construction); record("switchURat", switchURat); record("switchIRat", switchIRat);
+    record("modeInput", mode);
+    const modeValue = (k: keyof FailureModeInput): unknown => (mi === k && mode?.from ? mode.value : fm[k]);
     return {
-        thetaOpMethod: derived ? (m as ThetaOpMethod) : "direct",
+        // A resistor with a BOM power rating starts on the P_rat method (D5):
+        // only θ_amb and P_op are then left to enter.
+        thetaOpMethod: derived ? (m as ThetaOpMethod) : !m && fam === "resistor" && pRat.value !== ""
+            ? "resistor_computed" : "direct",
         thetaOpDirect: m === "direct" ? numField(top, "theta_op") : "",
         thetaAmb: derived ? numField(top, "theta_amb") : "",
@@ -147,6 +205,6 @@
         rThAmb: m === "computed" ? numField(top, "r_th_amb") : "",
         deltaT: m === "delta_t" ? numField(top, "delta_t") : "",
-        thetaMax: m === "resistor_computed" ? numField(top, "theta_max") : "",
-        pRat: m === "resistor_computed" ? numField(top, "p_rat") : "",
+        thetaMax: thetaMax.value,
+        pRat: pRat.value,
         thetaRefMethod: tref.method === "custom" ? "custom" : tref.method === "inductor_ref" ? "inductor_ref" : "table",
         refAmbient: tref.method === "custom" ? numField(tref, "ref_ambient") : 40,
@@ -158,18 +216,19 @@
             : typeof volt.u_op_over_u_rat === "number" || split ? "ratio" : "none",
         currentMode: typeof cur.i_op_over_i_rat === "number" ? "ratio_led" : "none",
-        uMode: split || (typeof volt.u_op_over_u_rat !== "number" && bomURat !== null) ? "split" : "ratio",
+        uMode: split || (!ratioV && uRat.value !== "") ? "split" : "ratio",
         uOp: numField(volt, "u_op"),
         uRatio: numField(volt, "u_op_over_u_rat"),
-        uRat: typeof volt.u_rat === "number" ? volt.u_rat : bomURat ?? "",
-        uRatFromBom: !hasVoltage && bomURat !== null,
+        uRat: uRat.value,
+        iMode: !iRatioStored && iRat.value !== "" ? "split" : "ratio",
+        iOp: "", iRat: iRat.value,
         iRatio: numField(cur, "i_op_over_i_rat"),
-        ratedTemp: typeof r.rated_junction_temp === "number" ? r.rated_junction_temp : "",
-        relayURat: numField(relay, "u_rat"), relayIRat: numField(relay, "i_rat"),
+        ratedTemp: ratedTemp.value,
+        relayURat: relayURat.value, relayIRat: relayIRat.value,
         relayLoad: (relay.load_type as Load | undefined) ?? "resistive",
         relayCurrentType: (relay.current_type as "dc" | "ac" | undefined) ?? "dc",
         relayAuCoating: relay.au_coating === true, relayTungsten: relay.tungsten_pre_contact === true,
         relayS: numField(relay, "s"), relaySRef: numField(relay, "s_ref"),
-        relayConstruction: (relay.supporting_construction as IecForm["relayConstruction"] | undefined) ?? "plastic",
-        switchURat: numField(sw, "u_rat"), switchIRat: numField(sw, "i_rat"),
+        relayConstruction: (construction.value || "plastic") as IecForm["relayConstruction"],
+        switchURat: switchURat.value, switchIRat: switchIRat.value,
         switchLoad: (sw.load_type as Load | undefined) ?? "resistive",
         switchCurrentType: (sw.current_type as "dc" | "ac" | undefined) ?? "dc",
@@ -180,9 +239,54 @@
             ({ key, value: typeof value === "number" ? value : "" })),
         k: numField(ms, "k"),
-        packageType: (fm.package_type as IecForm["packageType"] | undefined) ?? "",
-        ceramicClass: (fm.ceramic_class as IecForm["ceramicClass"] | undefined) ?? "",
-        nominalVoltage: numField(fm, "nominal_voltage_v"),
-        material: (fm.material as IecForm["material"] | undefined) ?? "",
+        packageType: (modeValue("package_type") as IecForm["packageType"] | undefined) ?? "",
+        ceramicClass: (modeValue("ceramic_class") as IecForm["ceramicClass"] | undefined) ?? "",
+        nominalVoltage: typeof modeValue("nominal_voltage_v") === "number" ? (modeValue("nominal_voltage_v") as number) : "",
+        material: (modeValue("material") as IecForm["material"] | undefined) ?? "",
+        tags, mismatch,
     };
+}
+
+/** The mode-only input's current form value. */
+function modeFormValue(f: IecForm, k: keyof FailureModeInput): Num | string | null {
+    if (k === "package_type") return f.packageType || null;
+    if (k === "ceramic_class") return f.ceramicClass || null;
+    if (k === "material") return f.material || null;
+    return f.nominalVoltage;
+}
+
+/** The form's part-data inputs beside the saved values, for the override
+ *  PATCH (feature 8, D4). Only fields the part's model actually uses. */
+function partInputs(ctx: AdapterContext, c: ReliabilityComponent, f0: IecForm): Partial<Record<PartKey, PartInput>> {
+    const f = sync(ctx, c, f0);
+    const q = c.request ?? {};
+    const top = obj(q.theta_op), volt = obj(q.voltage), relay = obj(q.relay), sw = obj(q.switch), fm = obj(q.failure_mode);
+    const fam = iecFamily(ctx, c);
+    const out: Partial<Record<PartKey, PartInput>> = {};
+    if (fam === "lamp" || (RATIO_KINDS.includes(f.voltageMode) && f.uMode === "split")) {
+        out.ratedVoltage = { value: f.uRat, stored: numOrNone(volt, "u_rat") };
+    }
+    if (fam === "resistor" && f.thetaOpMethod === "resistor_computed") {
+        out.ratedPower = { value: f.pRat, stored: numOrNone(top, "p_rat") };
+        out.ratedTemperature = { value: f.thetaMax, stored: numOrNone(top, "theta_max") };
+    } else {
+        out.ratedTemperature = { value: f.ratedTemp, stored: numOrNone(q as Rec, "rated_junction_temp") };
+    }
+    if (f.currentMode === "ratio_led" && f.iMode === "split") out.ledCurrent = { value: f.iRat, stored: null };
+    if (fam === "relay") {
+        out.contactVoltage = { value: f.relayURat, stored: numOrNone(relay, "u_rat") };
+        out.contactCurrent = { value: f.relayIRat, stored: numOrNone(relay, "i_rat") };
+        out.relayConstruction = { value: f.relayConstruction,
+            stored: typeof relay.supporting_construction === "string" ? relay.supporting_construction : null };
+    }
+    if (fam === "switch") {
+        out.contactVoltage = { value: f.switchURat, stored: numOrNone(sw, "u_rat") };
+        out.contactCurrent = { value: f.switchIRat, stored: numOrNone(sw, "i_rat") };
+    }
+    const mi = iecModeInput(ctx, c);
+    const key = mi ? MODE_PART_KEY[mi] : null;
+    if (mi && key) {
+        out[key] = { value: modeFormValue(f, mi), stored: (fm[mi] as string | null | undefined) ?? null };
+    }
+    return out;
 }
 
@@ -294,5 +398,12 @@
         }
     }
-    if (f.currentMode === "ratio_led") needNum(f.iRatio, "iRatio", "I_op / I_rat", "pi_I");
+    if (f.currentMode === "ratio_led") {
+        if (f.iMode === "split") {
+            needNum(f.iOp, "iOp", "I_op (A)", "pi_I");
+            needPositive(f.iRat, "iRat", "I_rat (A) > 0", "pi_I");
+        } else {
+            needNum(f.iRatio, "iRatio", "I_op / I_rat", "pi_I");
+        }
+    }
     if (fam === "relay") {
         needNum(f.relayURat, "relayURat", "U_rat (V)", "pi_ES");
@@ -382,5 +493,8 @@
         req.voltage = f.uMode === "split" ? { u_op: n(f.uOp), u_rat: n(f.uRat) } : { u_op_over_u_rat: n(f.uRatio) };
     }
-    if (f.currentMode === "ratio_led") req.current = { i_op_over_i_rat: n(f.iRatio) };
+    if (f.currentMode === "ratio_led") {
+        // The engine takes only the ratio; split entry computes it here.
+        req.current = { i_op_over_i_rat: f.iMode === "split" ? n(f.iOp) / n(f.iRat) : n(f.iRatio) };
+    }
     if (fam === "relay") {
         req.relay = {
@@ -462,4 +576,4 @@
     partType: (ctx, c) => partType(ctx, c),
     modelTriple: (ctx, c) => modelTriple(ctx, c),
-    cells, setCell, summary,
+    cells, setCell, summary, partInputs,
 };
```

```diff
--- a/components/reliability-standards/acceleration/SpecSectionInputs.tsx
+++ b/components/reliability-standards/acceleration/SpecSectionInputs.tsx
@@ -8,4 +8,5 @@
 import { type SpecForm, specLeaf, specModeInput } from "@/lib/acceleration/specAdapter";
 import { bomDescription, suggestQualityGrade } from "@/lib/acceleration/suggestions";
+import { omitKey } from "@/lib/acceleration/partData";
 import { numOrNull } from "@/lib/acceleration/num";
 import type { AdapterContext, Gap, SectionKey } from "@/lib/acceleration/types";
@@ -96,7 +97,7 @@
                                     onChange={(v) => set({ uOp: v })} min={0} disabled={disabled} styles={needStyle(gaps, "uOp")} />
                                 <NumberInput
-                                    label={<Group gap={6}>U_max (V){f.uMaxFromBom && (
+                                    label={<Group gap={6}>U_max (V){f.tags.uMax && (
                                         <Badge size="xs" variant="outline" color="gray" style={{ textTransform: "none" }}>from BOM</Badge>)}</Group>}
-                                    value={f.uMax} onChange={(v) => set({ uMax: v, uMaxFromBom: false })} min={0}
+                                    value={f.uMax} onChange={(v) => set({ uMax: v, tags: omitKey(f.tags, "uMax") })} min={0}
                                     disabled={disabled} styles={needStyle(gaps, "uMax")} />
                             </Group>
```

```diff
--- a/components/reliability-standards/acceleration/IecSectionInputs.tsx
+++ b/components/reliability-standards/acceleration/IecSectionInputs.tsx
@@ -12,4 +12,5 @@
     iecFamily, iecModeInput, iecTableThetaRef, iecThetaOpMethods, iecThetaRefMethods,
 } from "@/lib/acceleration/iecAdapter";
+import { omitKey } from "@/lib/acceleration/partData";
 import { numOrNull } from "@/lib/acceleration/num";
 import type { AdapterContext, Gap, SectionKey } from "@/lib/acceleration/types";
@@ -94,7 +95,7 @@
             const uOp = numOrNull(f.uOp), uRat = numOrNull(f.uRat);
             const ratioText = <Text size="xs" c="dimmed">U_op / U_rat = <b>{uOp !== null && uRat !== null && uRat > 0 ? (uOp / uRat).toFixed(3) : "?"}</b></Text>;
-            const uRatLabel = <Group gap={6}>U_rat (V){f.uRatFromBom && (
+            const uRatLabel = <Group gap={6}>U_rat (V){f.tags.uRat && (
                 <Badge size="xs" variant="outline" color="gray" style={{ textTransform: "none" }}>from BOM</Badge>)}</Group>;
-            const setURat = (v: number | string) => set({ uRat: v, uRatFromBom: false });
+            const setURat = (v: number | string) => set({ uRat: v, tags: omitKey(f.tags, "uRat") });
             if (fam === "lamp") {
                 return (
```

- [ ] **Step 4: Run the tests and gates.**
  - `npm run test:unit` counts `# pass 67`, `# fail 0`.
  - `npx tsc --noEmit` exits 0.
  - `npx eslint lib/acceleration/*.ts` and the two input files report no errors.

- [ ] **Step 5: Commit**

```bash
git add lib/acceleration/types.ts lib/acceleration/suggestions.ts lib/acceleration/specAdapter.ts lib/acceleration/iecAdapter.ts lib/acceleration/fixtures.ts lib/acceleration/specAdapter.test.ts lib/acceleration/iecAdapter.test.ts lib/acceleration/suggestions.test.ts components/reliability-standards/acceleration/SpecSectionInputs.tsx components/reliability-standards/acceleration/IecSectionInputs.tsx
git commit -q -F - <<'EOF'
Default acceleration inputs from BOM part data, with provenance

Saved values win and a differing BOM value is kept as a mismatch; LL is
filled where the BOM shows it (D7); a description voltage counts only on a
capacitor (D8).

Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>
EOF
```

---

### Task 12: Inputs show `BOM` / `AI` and `BOM says …`; the save records overrides (D4, D12)

**Files:**
- Modify: `components/reliability-standards/acceleration/SpecSectionInputs.tsx` (the imports, the pi_T rated field, pi_U U_max, pi_Q, modes)
- Modify: `components/reliability-standards/acceleration/IecSectionInputs.tsx` (the imports, the `num` helper, relay construction, U_rat, pi_I, modes)
- Modify: `components/reliability-standards/acceleration/AccelerationStep.tsx` (the imports, `save` ~L151-178, `runBulk` ~L205)

**Interfaces:**
- Consumes: `PrefillTag`, `Tagged` and `BomSays`; `omitKey`, `MODE_PART_KEY` and `overridePatch`; and `tags`, `mismatch`, `partInputs`, `IEC_PART_KEY` and `iMode`.
- Produces:
  - Each prefillable field carries its tag, and an edit drops it.
  - A differing saved value shows `BOM says 63 V · use it` (or `AI says …`) as its description.
  - The quality-grade "Apply suggestion" button is gone, because LL is now filled in.
  - IEC current entry gains an I_op / I_rat split.
  - Save and bulk compute send `partData: overridePatch(...)` with `request` when the user typed over BOM values.

- [ ] **Step 1: Apply the diffs** (the first two go on top of Task 11's small edits)

```diff
--- a/components/reliability-standards/acceleration/SpecSectionInputs.tsx
+++ b/components/reliability-standards/acceleration/SpecSectionInputs.tsx
@@ -4,12 +4,12 @@
  *  time. Labels come from the operating taxonomy; nothing names a family. */
 import React from "react";
-import { Badge, Button, Checkbox, Group, NumberInput, SegmentedControl, Select, Stack, Text } from "@mantine/core";
+import { Badge, Checkbox, Group, NumberInput, SegmentedControl, Select, Stack, Text } from "@mantine/core";
 import type { ReliabilityComponent } from "@/types/reliabilityStandards";
-import { type SpecForm, specLeaf, specModeInput } from "@/lib/acceleration/specAdapter";
-import { bomDescription, suggestQualityGrade } from "@/lib/acceleration/suggestions";
-import { omitKey } from "@/lib/acceleration/partData";
+import { type SpecForm, type SpecPartField, specLeaf, specModeInput } from "@/lib/acceleration/specAdapter";
+import { MODE_PART_KEY, omitKey } from "@/lib/acceleration/partData";
 import { numOrNull } from "@/lib/acceleration/num";
 import type { AdapterContext, Gap, SectionKey } from "@/lib/acceleration/types";
 import { ModeInputField } from "./ModeInputField";
+import { BomSays, PrefillTag, Tagged } from "./Prefill";
 
 export function GoldenTag() {
@@ -63,4 +63,9 @@
     const leaf = specLeaf(ctx, c, f);
     const spec = (key: string) => leaf?.inputs.find((i) => i.key === key);
+    // Take the BOM's value offered by a "BOM says …" chip (feature 8, D12).
+    const applyBom = (k: SpecPartField, patch: Partial<SpecForm>) => {
+        const m = f.mismatch[k];
+        if (m) set({ ...patch, tags: { ...f.tags, [k]: m.from }, mismatch: omitKey(f.mismatch, k) });
+    };
     switch (section) {
         case "pi_T":
@@ -71,7 +76,11 @@
                         value={f.theta} onChange={(v) => set({ theta: v })} disabled={disabled}
                         styles={needStyle(gaps, "theta")} />
-                    <NumberInput label="Rated component temperature (°C, optional)"
-                        description="Warns if θ₂ exceeds it; still computed."
-                        value={f.rated} onChange={(v) => set({ rated: v })} disabled={disabled} />
+                    <NumberInput label={<Tagged label="Rated component temperature (°C, optional)" from={f.tags.rated} />}
+                        description={f.mismatch.rated
+                            ? <BomSays m={f.mismatch.rated} partKey="ratedTemperature" disabled={disabled}
+                                onUse={() => applyBom("rated", { rated: f.mismatch.rated!.value as number })} />
+                            : "Warns if θ₂ exceeds it; still computed."}
+                        value={f.rated} onChange={(v) => set({ rated: v, tags: omitKey(f.tags, "rated") })}
+                        disabled={disabled} />
                 </Stack>
             );
@@ -97,6 +106,8 @@
                                     onChange={(v) => set({ uOp: v })} min={0} disabled={disabled} styles={needStyle(gaps, "uOp")} />
                                 <NumberInput
-                                    label={<Group gap={6}>U_max (V){f.tags.uMax && (
-                                        <Badge size="xs" variant="outline" color="gray" style={{ textTransform: "none" }}>from BOM</Badge>)}</Group>}
+                                    label={<Tagged label="U_max (V)" from={f.tags.uMax} />}
+                                    description={f.mismatch.uMax && (
+                                        <BomSays m={f.mismatch.uMax} partKey="ratedVoltage" disabled={disabled}
+                                            onUse={() => applyBom("uMax", { uMax: f.mismatch.uMax!.value as number })} />)}
                                     value={f.uMax} onChange={(v) => set({ uMax: v, tags: omitKey(f.tags, "uMax") })} min={0}
                                     disabled={disabled} styles={needStyle(gaps, "uMax")} />
@@ -114,21 +125,20 @@
             );
         }
-        case "pi_Q": {
-            const suggestion = f.quality === null ? suggestQualityGrade(bomDescription(c)) : null;
-            return (
-                <Stack gap="xs">
-                    <SegmentedControl value={f.quality ?? ""} disabled={disabled}
-                        onChange={(v) => set({ quality: v as "LL" | "GP" })}
-                        data={[{ label: "LL · long life", value: "LL" }, { label: "GP · general purpose", value: "GP" }]} />
-                    {suggestion && (
-                        <Button size="compact-xs" variant="default" disabled={disabled}
-                            onClick={() => set({ quality: suggestion })}>
-                            Apply suggestion: {suggestion} (BOM says “long life”)
-                        </Button>
-                    )}
-                    <Text size="xs" c="dimmed">Never defaulted: the grade is a property of the part you bought.</Text>
-                </Stack>
-            );
-        }
+        case "pi_Q":
+            return (
+                <Stack gap="xs">
+                    <Group gap={6}>
+                        <SegmentedControl value={f.quality ?? ""} disabled={disabled}
+                            onChange={(v) => set({ quality: v as "LL" | "GP", tags: omitKey(f.tags, "quality") })}
+                            data={[{ label: "LL · long life", value: "LL" }, { label: "GP · general purpose", value: "GP" }]} />
+                        <PrefillTag from={f.tags.quality} />
+                    </Group>
+                    <BomSays m={f.mismatch.quality} partKey="qualityGrade" disabled={disabled}
+                        onUse={() => applyBom("quality", { quality: f.mismatch.quality!.value as "LL" | "GP" })} />
+                    <Text size="xs" c="dimmed">
+                        Filled only where the BOM shows long life (D7); GP is never assumed.
+                    </Text>
+                </Stack>
+            );
         case "pi_D":
             return (
@@ -167,8 +177,19 @@
         case "modes": {
             const mi = specModeInput(ctx, c);
-            return mi ? (
-                <ModeInputField modeKey={mi} value={f.modeInput} disabled={disabled}
-                    onChange={(m) => set({ modeInput: m })} />
-            ) : null;
+            if (!mi) return null;
+            const m = f.mismatch.modeInput;
+            return (
+                <Stack gap={4}>
+                    <ModeInputField modeKey={mi} value={f.modeInput} disabled={disabled}
+                        onChange={(next) => set({ modeInput: next, tags: omitKey(f.tags, "modeInput") })} />
+                    {(f.tags.modeInput || m) && (
+                        <Group gap={6}>
+                            <PrefillTag from={f.tags.modeInput} />
+                            <BomSays m={m} partKey={MODE_PART_KEY[mi] ?? "ratedVoltage"} disabled={disabled}
+                                onUse={() => applyBom("modeInput", { modeInput: { ...f.modeInput, [mi]: m?.value } })} />
+                        </Group>
+                    )}
+                </Stack>
+            );
         }
         default:
```

```diff
--- a/components/reliability-standards/acceleration/IecSectionInputs.tsx
+++ b/components/reliability-standards/acceleration/IecSectionInputs.tsx
@@ -5,16 +5,23 @@
  *  Phase2Operating's, regrouped under the factor they feed. */
 import React from "react";
-import { Badge, Button, Checkbox, Group, NumberInput, SegmentedControl, Select, Stack, Text, TextInput, Textarea } from "@mantine/core";
+import { Button, Checkbox, Group, NumberInput, SegmentedControl, Select, Stack, Text, TextInput, Textarea } from "@mantine/core";
 import { IconPlus, IconX } from "@tabler/icons-react";
 import type { ComponentType, FailureModeInput, ReliabilityComponent } from "@/types/reliabilityStandards";
 import {
-    type IecForm, type ThetaOpMethod, type ThetaRefMethod, THETA_OP_METHOD_LABEL,
+    IEC_PART_KEY, type IecForm, type IecPartField, type ThetaOpMethod, type ThetaRefMethod, THETA_OP_METHOD_LABEL,
     iecFamily, iecModeInput, iecTableThetaRef, iecThetaOpMethods, iecThetaRefMethods,
 } from "@/lib/acceleration/iecAdapter";
-import { omitKey } from "@/lib/acceleration/partData";
+import { MODE_PART_KEY, omitKey } from "@/lib/acceleration/partData";
 import { numOrNull } from "@/lib/acceleration/num";
 import type { AdapterContext, Gap, SectionKey } from "@/lib/acceleration/types";
 import { ModeInputField } from "./ModeInputField";
 import { GoldenTag, needStyle } from "./SpecSectionInputs";
+import { BomSays, PrefillTag, Tagged } from "./Prefill";
+
+type PartFormField = Exclude<IecPartField, "modeInput">;
+const isPartField = (field: keyof IecForm): field is PartFormField => field in IEC_PART_KEY;
+const MODE_FORM_FIELD = {
+    package_type: "packageType", ceramic_class: "ceramicClass", nominal_voltage_v: "nominalVoltage", material: "material",
+} as const;
 
 const LOADS = [{ value: "resistive", label: "Resistive" }, { value: "capacitive", label: "Capacitive / incandescent lamp" },
@@ -35,8 +42,25 @@
     const fam = iecFamily(ctx, c);
     const tech = (c.request?.component as ComponentType | undefined)?.technology;
-    const num = (label: React.ReactNode, field: keyof IecForm, extra: Partial<React.ComponentProps<typeof NumberInput>> = {}) => (
-        <NumberInput label={label} value={f[field] as number | string} disabled={disabled}
-            onChange={(v) => set({ [field]: v } as Partial<IecForm>)} styles={needStyle(gaps, field)} {...extra} />
-    );
+    // Take the BOM's value offered by a "BOM says …" chip (feature 8, D12).
+    const applyBom = (k: IecPartField, patch: Partial<IecForm>) => {
+        const m = f.mismatch[k];
+        if (m) set({ ...patch, tags: { ...f.tags, [k]: m.from }, mismatch: omitKey(f.mismatch, k) });
+    };
+    // A number field; a prefillable one carries its BOM / AI tag, loses it when
+    // edited, and shows the chip when the saved value differs from the BOM.
+    const num = (label: React.ReactNode, field: keyof IecForm, extra: Partial<React.ComponentProps<typeof NumberInput>> = {}) => {
+        const part = isPartField(field) ? field : null;
+        const m = part ? f.mismatch[part] : undefined;
+        return (
+            <NumberInput label={part ? <Tagged label={label} from={f.tags[part]} /> : label}
+                value={f[field] as number | string} disabled={disabled}
+                onChange={(v) => set({ [field]: v, ...(part ? { tags: omitKey(f.tags, part) } : {}) } as Partial<IecForm>)}
+                styles={needStyle(gaps, field)} {...extra}
+                description={part && m
+                    ? <BomSays m={m} partKey={IEC_PART_KEY[part]} disabled={disabled}
+                        onUse={() => applyBom(part, { [field]: m.value } as Partial<IecForm>)} />
+                    : extra.description} />
+        );
+    };
     switch (section) {
         case "pi_T": {
@@ -84,7 +108,13 @@
                     )}
                     {fam === "relay" && (
-                        <Select label="Supporting construction" value={f.relayConstruction} disabled={disabled}
+                        <Select label={<Tagged label="Supporting construction" from={f.tags.relayConstruction} />}
+                            value={f.relayConstruction} disabled={disabled}
+                            description={f.mismatch.relayConstruction && (
+                                <BomSays m={f.mismatch.relayConstruction} partKey="relayConstruction" disabled={disabled}
+                                    onUse={() => applyBom("relayConstruction", {
+                                        relayConstruction: f.mismatch.relayConstruction!.value as IecForm["relayConstruction"] })} />)}
                             data={[{ value: "plastic", label: "Plastic" }, { value: "metal_glass_ceramic", label: "Metal / glass / ceramic" }]}
-                            onChange={(v) => set({ relayConstruction: (v as IecForm["relayConstruction"]) || "plastic" })} />
+                            onChange={(v) => set({ relayConstruction: (v as IecForm["relayConstruction"]) || "plastic",
+                                                   tags: omitKey(f.tags, "relayConstruction") })} />
                     )}
                     {num("Rated θ_j,max (°C, optional)", "ratedTemp", { description: "Warns if θ_op exceeds it; still computed." })}
@@ -95,7 +125,9 @@
             const uOp = numOrNull(f.uOp), uRat = numOrNull(f.uRat);
             const ratioText = <Text size="xs" c="dimmed">U_op / U_rat = <b>{uOp !== null && uRat !== null && uRat > 0 ? (uOp / uRat).toFixed(3) : "?"}</b></Text>;
-            const uRatLabel = <Group gap={6}>U_rat (V){f.tags.uRat && (
-                <Badge size="xs" variant="outline" color="gray" style={{ textTransform: "none" }}>from BOM</Badge>)}</Group>;
+            const uRatLabel = <Tagged label="U_rat (V)" from={f.tags.uRat} />;
             const setURat = (v: number | string) => set({ uRat: v, tags: omitKey(f.tags, "uRat") });
+            const uRatSays = f.mismatch.uRat && (
+                <BomSays m={f.mismatch.uRat} partKey="ratedVoltage" disabled={disabled}
+                    onUse={() => applyBom("uRat", { uRat: f.mismatch.uRat!.value as number, uMode: "split" })} />);
             if (fam === "lamp") {
                 return (
@@ -103,5 +135,6 @@
                         <Group grow align="flex-start">
                             {num(<Group gap={6}>U_op (V)<GoldenTag /></Group>, "uOp")}
-                            <NumberInput label={uRatLabel} value={f.uRat} onChange={setURat} disabled={disabled} styles={needStyle(gaps, "uRat")} />
+                            <NumberInput label={uRatLabel} value={f.uRat} onChange={setURat} disabled={disabled}
+                                description={uRatSays} styles={needStyle(gaps, "uRat")} />
                         </Group>
                         {ratioText}
@@ -121,5 +154,6 @@
                             <Group grow align="flex-start">
                                 {num(<Group gap={6}>U_op (V)<GoldenTag /></Group>, "uOp")}
-                                <NumberInput label={uRatLabel} value={f.uRat} onChange={setURat} disabled={disabled} styles={needStyle(gaps, "uRat")} />
+                                <NumberInput label={uRatLabel} value={f.uRat} onChange={setURat} disabled={disabled}
+                                    description={uRatSays} styles={needStyle(gaps, "uRat")} />
                             </Group>
                             {ratioText}
@@ -129,6 +163,26 @@
             );
         }
-        case "pi_I":
-            return num("I_op / I_rat — current ratio", "iRatio", { step: 0.01, decimalScale: 3 });
+        case "pi_I": {
+            // Split entry when the BOM gave the LED's rated current (feature 8).
+            const iOp = numOrNull(f.iOp), iRat = numOrNull(f.iRat);
+            return (
+                <Stack gap="xs">
+                    <SegmentedControl size="xs" value={f.iMode} disabled={disabled}
+                        onChange={(v) => set({ iMode: v as IecForm["iMode"] })}
+                        data={[{ label: "I_op and I_rat", value: "split" }, { label: "I_op / I_rat directly", value: "ratio" }]} />
+                    {f.iMode === "split" ? (
+                        <>
+                            <Group grow align="flex-start">
+                                {num(<Group gap={6} component="span">I_op (A)<GoldenTag /></Group>, "iOp", { step: 0.001, decimalScale: 4 })}
+                                {num("I_rat (A)", "iRat", { step: 0.001, decimalScale: 4 })}
+                            </Group>
+                            <Text size="xs" c="dimmed">
+                                I_op / I_rat = <b>{iOp !== null && iRat !== null && iRat > 0 ? (iOp / iRat).toFixed(3) : "?"}</b>
+                            </Text>
+                        </>
+                    ) : num("I_op / I_rat — current ratio", "iRatio", { step: 0.01, decimalScale: 3 })}
+                </Stack>
+            );
+        }
         case "pi_ES":
             if (fam === "switch" && tech === "dip_fix_coding_foil") {
@@ -209,10 +263,21 @@
                 nominal_voltage_v: numOrNull(f.nominalVoltage), material: f.material || null,
             };
-            return (
-                <ModeInputField modeKey={mi} value={value} disabled={disabled}
-                    onChange={(m) => set({
-                        packageType: m.package_type ?? "", ceramicClass: m.ceramic_class ?? "",
-                        nominalVoltage: m.nominal_voltage_v ?? "", material: m.material ?? "",
-                    })} />
+            const m = f.mismatch.modeInput;
+            return (
+                <Stack gap={4}>
+                    <ModeInputField modeKey={mi} value={value} disabled={disabled}
+                        onChange={(next) => set({
+                            packageType: next.package_type ?? "", ceramicClass: next.ceramic_class ?? "",
+                            nominalVoltage: next.nominal_voltage_v ?? "", material: next.material ?? "",
+                            tags: omitKey(f.tags, "modeInput"),
+                        })} />
+                    {(f.tags.modeInput || m) && (
+                        <Group gap={6}>
+                            <PrefillTag from={f.tags.modeInput} />
+                            <BomSays m={m} partKey={MODE_PART_KEY[mi] ?? "ratedVoltage"} disabled={disabled}
+                                onUse={() => applyBom("modeInput", { [MODE_FORM_FIELD[mi]]: m?.value } as Partial<IecForm>)} />
+                        </Group>
+                    )}
+                </Stack>
             );
         }
```

```diff
--- a/components/reliability-standards/acceleration/AccelerationStep.tsx
+++ b/components/reliability-standards/acceleration/AccelerationStep.tsx
@@ -27,4 +27,5 @@
 import { type IecForm, iecAdapter } from "@/lib/acceleration/iecAdapter";
 import { applyBulk } from "@/lib/acceleration/bulk";
+import { overridePatch } from "@/lib/acceleration/partData";
 import {
     defaultOpenSections, rowState, sectionMeta, type SectionMeta, shownBreakdown, sortSections,
@@ -153,7 +154,10 @@
         if (!r?.request) return false;
         const sentJson = JSON.stringify(r.request);
+        // Values the user typed away from the BOM become their own (feature 8,
+        // D4), so a re-import never overwrites them (D10).
+        const partData = overridePatch(r.c, adapter.partInputs(ctx, r.c, r.f));
         setSaving(id);
         try {
-            await reliabilityStandardsApi.updateComponent(id, { request: r.request });
+            await reliabilityStandardsApi.updateComponent(id, { request: r.request, ...(partData ? { partData } : {}) });
             // Only clear the unsaved flag when the row's CURRENT inputs still build
             // the request that was just sent -- an edit made while this save was in
@@ -203,5 +207,7 @@
             const sentJson = JSON.stringify(r.request);
             try {
-                const updated = await reliabilityStandardsApi.updateComponent(r.c.id, { request: r.request as FailureRateRequest });
+                const partData = overridePatch(r.c, adapter.partInputs(ctx, r.c, r.f));
+                const updated = await reliabilityStandardsApi.updateComponent(r.c.id, {
+                    request: r.request as FailureRateRequest, ...(partData ? { partData } : {}) });
                 report.computed.push({ id: r.c.id, name: r.c.name, lambdaOp: updated?.breakdown?.lambda_op ?? null });
                 // Same guard as save(): only clear unsaved if the row's current
```

- [ ] **Step 2: Gates.**
  - `npx tsc --noEmit` exits 0.
  - `npx eslint` on the three files reports no errors.
  - `npm run test:unit` counts `# pass 67`.

- [ ] **Step 3: Commit**

```bash
git add components/reliability-standards/acceleration/SpecSectionInputs.tsx components/reliability-standards/acceleration/IecSectionInputs.tsx components/reliability-standards/acceleration/AccelerationStep.tsx
git commit -q -F - <<'EOF'
Tag pre-filled acceleration inputs and record the user's overrides

Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>
EOF
```

---

### Task 13: Verification and docs (controller-run, not dispatched)

- [ ] **Step 1: Live backend check.**
  - Run from `_wt-accel-backend` with the real key from `.env`: `PYTHONUTF8=1 ../backend-reliability-standards/venv/Scripts/python <scratchpad>/f8_live.py`. The script lives in the scratchpad and is never committed.
  - It imports both sample BOMs into the scratch document "F8 prefill e2e", prints the prefill summary and ten rows, and deletes everything it made.

```python
import json
from fastapi.testclient import TestClient
from pymongo import MongoClient
from app.config import settings
from app.deps import verify_supabase_token
from app.main import app

app.dependency_overrides[verify_supabase_token] = lambda: {"id": "f8", "email": "f8@slikworks.app"}
BOMS = [("C:/Users/SundaraSasiKoushikDi/Downloads/slikworks_sample_bom.xlsx", "Custom"),
        ("C:/Users/SundaraSasiKoushikDi/Internship_Projects/SLIKWORKS/sn29500-test/sn29500_test_bom.csv", "SN29500")]
MAPPING = {"name": "RefDes", "valueModel": "Value", "partType": "Part Type", "description": "Description",
           "manufacturer": "Manufacturer", "mpn": "MPN", "quantity": "Qty"}
with TestClient(app) as c:
    for path, norm in BOMS:
        body = {"name": "F8 prefill e2e", "baseNorm": norm, "operatingNorm": "SN29500" if norm == "SN29500" else "IEC61709"}
        doc = c.post("/api/v1/projects/f8-scratch/reliability-standards", json=body).json()["id"]
        try:
            with open(path, "rb") as fh:
                r = c.post(f"/api/v1/reliability-standards/{doc}/components/import-bom",
                           files={"file": (path.rsplit("/", 1)[1], fh.read())}, data={"mapping": json.dumps(MAPPING)})
            out = r.json()
            print(norm, r.status_code, out["prefill"], out["warnings"][:3])
            for row in out["created"][:10]:
                print(" ", row["name"], row["request"].get("base_component") or row["request"].get("component"),
                      {k: v["value"] for k, v in row["partData"].items()}, row["mappingConfirmed"])
        finally:
            c.delete(f"/api/v1/reliability-standards/{doc}")        # cascades the components
            MongoClient(settings.MONGODB_URL)[settings.DATABASE_NAME].bom_imports.delete_many({"documentId": doc})
```

  Expected:
  - Both imports return 201 with `aiUsed: True`.
  - On the SN BOM, MKT and X7R are found by rule, RN1 gets 8 elements, and R1 lands in the `> 100 kΩ` band.
  - On the sample BOM, no relay or LDO row has a `ratedVoltage`, and no Zener has a `ratedPower`.
  - Record the summary numbers. If `aiDropped` is high, inspect one answer before touching a rule.

- [ ] **Step 2: Short browser check (Claude in Chrome).**
  - Restart the backend on port 5011 (`--reload` misses edits) and start the frontend.
  - In a document with base SN 29500, import `sn29500_test_bom.csv` through the modal. The rating columns are listed and a "BOM pre-filled" toast appears.
  - The Base step shows `BOM`/`AI` tags and R1's needs-review marker, and the filter narrows the grid.
  - The mapping step shows `auto` on C1; the Acceleration step shows U_max 63 V tagged `BOM` on C1.
  - Delete the test document.

- [ ] **Step 3: Docs status.**
  - In `docs/planning/feature-08-bom-prefill.md`, set the status line to `**Status:** 🟢 Implemented (2026-09-28), verified at the API level (live key) and in the browser.`
  - In `docs/planning/README.md`, set row 8 to `🟢 Implemented (backend + frontend)`.

```bash
git add docs/planning/feature-08-bom-prefill.md docs/planning/README.md
git commit -q -F - <<'EOF'
Record the BOM prefill as implemented and verified

Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>
EOF
```
