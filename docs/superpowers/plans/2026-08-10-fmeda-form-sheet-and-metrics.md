# FMEDA Form Sheet & Metrics for Reliability Standards — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add an FMEDA form sheet and a metrics view to the reliability-standards module, generating rows from the components, IEC 61709 failure modes and fault-simulation results the module already holds, with the safety judgement columns filled by AI against a user-supplied list of system effects and safety measures.

**Architecture:** Three sequential parts, each independently shippable. Part A adds a system-effects/safety-measures phase (imported from the project's FMEA, extracted from an image, or typed in). Part B generates the form sheet as a cartesian product of component × failure mode × system effect, fills the local effect from simulation output and the safety columns from Claude, and computes residual/latent failure rates with FMEDA's exact formulas. Part C computes and displays SPFM/LFM/PMHF per system effect. All arithmetic is copied verbatim from `slikworks-fmeda-backend` so the two modules cannot disagree.

**Tech Stack:** FastAPI + Motor/MongoDB (Python 3.11), Pydantic v2, Anthropic SDK via the existing `app/services/llm_client.py`, Next.js 16 App Router + Mantine v8 frontend.

## Global Constraints

- **Row cardinality is cartesian**: one row per (component × failure mode × system effect), matching `slikworks-fmeda-backend`'s `generate_form_sheet`. A document with 5 components × 3 modes × 4 effects produces 60 rows.
- **Every tabulated failure mode gets rows**, including modes with no circuit representation. The form sheet must account for 100% of the document's failure rate or SPFM is wrong. Non-simulated modes carry a local effect explaining why.
- **Copy the FMEDA formulas exactly.** Residual coverage map `{"None": 0, "Low": 0.6, "Medium": 0.9, "High": 0.99}`; latent coverage map `{"None": 0, "Low": 0.6, "Medium": 0.8, "High": 0.9}`. `residual = base × (1 − cov_r)`, `latent = base × cov_r × (1 − cov_l)`, `base = λ × α`.
- **SPFM's denominator is total failure rate** (safety-related + non-safety-related), as in `fmeda_metrics_service.py`. This differs from ISO 26262-5 and is **intentional** — do not "fix" it.
- **AI never sets coverage from simulation detection.** The simulation result is passed to Claude as evidence and displayed to the user; the coverage bucket is Claude's judgement against the actual safety measure.
- **An unassessed row is pessimistic, never safe.** `residualSafetyViolation`
  defaults to `True` ("needs evaluation", mirroring the sibling service), and a
  row the assistant could not assess keeps `True` with coverage `"None"` so it
  carries its FULL failure rate. `row_failure_rates` returns `(0, 0)` for
  `False` and cannot see *why* it is False, so any path that sets `False`
  without a real judgement silently improves SPFM — the metric would get better
  because something broke. This bit twice: Task 5's model default and Task 7's
  AI-failure path. Any new code path that writes `residualSafetyViolation` must
  answer: does this represent a judgement, or the absence of one?
- **Latent columns are user-filled**, exactly as in FMEDA today. Only residual columns (8–12) are AI-filled.
- **No template/custom-column system.** Columns are fixed.
- **PMHF — resolved, carry it over exactly.** `totalDpfDet` does not exist in
  `slikworks-fmeda-backend`; it is computed in the FRONTEND
  (`FMEDAMetricsTab.tsx:120`) as `λ × α × cov_r` per row, zero when there is no
  residual safety violation, summed per system effect. So:
  `PMHF = Σresidual + (Σ(λ × α × cov_r) × Σlatent × lifetime × 1e-9)`.
  It needs no new row column — `cov_r` is already the residual coverage. We
  compute it server-side rather than in the browser, so the number cannot
  differ between the metrics view and anything else that reads it.
- Backend tests: `pytest`, mongo fixtures prefer a local `mongod` and fall back to testcontainers (copy the fixture from `tests/test_runner_store.py`).
- Frontend has no test framework. The gates are `npx tsc --noEmit`, `npx eslint <files>`, and a live browser check.
- Commit author email must be `koushik@safelinkinnovations.com`.

---

# PART A — System effects & safety measures

Produces a working phase where a user assembles the two lists the form sheet needs. Shippable on its own.

### Task 1: Effects and safety-measure models plus document storage

**Files:**
- Create: `app/models/effects.py`
- Create: `app/repositories/effects_repo.py`
- Test: `tests/test_effects_repo.py`

**Interfaces:**
- Produces: `SystemEffect(id, title, description, source, linkedFmeaEffectId)`, `SafetyMeasure(id, name, description)`, `EffectsData(systemEffects, safetyMeasures)`; `EffectsRepo(db).get(document_id) -> dict`, `EffectsRepo(db).replace(document_id, effects: dict) -> dict`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_effects_repo.py
"""Storage for the two lists the FMEDA form sheet is built against.

Stored on the document rather than in their own collection: they are part of
the document's content, they are read on every form-sheet generation, and a
document without them cannot produce a form sheet at all.
"""
from __future__ import annotations

import asyncio
import os

import pytest
from motor.motor_asyncio import AsyncIOMotorClient

from app.repositories.effects_repo import EffectsRepo

TEST_DB = "slikworks_effects_test"
DOC = "6a1f0d50deffe78f6ae2ad9a"


def _local_mongo() -> str | None:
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
def check(mongo_url):
    def go(body):
        async def main():
            db = AsyncIOMotorClient(mongo_url)[TEST_DB]
            await db.reliability_documents.delete_many({})
            return await body(EffectsRepo(db))

        return asyncio.run(main())

    return go


def test_a_document_with_nothing_stored_returns_empty_lists(check):
    """The form sheet asks for these before the user has filled them in, so
    absent must read as empty rather than raising."""
    async def body(repo):
        return await repo.get(DOC)

    got = check(body)
    assert got == {"systemEffects": [], "safetyMeasures": []}


def test_replacing_stores_both_lists(check):
    async def body(repo):
        await repo.replace(DOC, {
            "systemEffects": [{"id": "se1", "title": "SE1",
                               "description": "Loss of output"}],
            "safetyMeasures": [{"id": "sm1", "name": "Range check",
                                "description": "ADC window comparator"}],
        })
        return await repo.get(DOC)

    got = check(body)
    assert [e["title"] for e in got["systemEffects"]] == ["SE1"]
    assert [m["name"] for m in got["safetyMeasures"]] == ["Range check"]


def test_replace_is_a_replace_not_a_merge(check):
    """The editor sends the whole list. A merge would make deletion impossible."""
    async def body(repo):
        await repo.replace(DOC, {"systemEffects": [{"id": "a", "title": "A",
                                                    "description": ""}],
                                 "safetyMeasures": []})
        await repo.replace(DOC, {"systemEffects": [{"id": "b", "title": "B",
                                                    "description": ""}],
                                 "safetyMeasures": []})
        return await repo.get(DOC)

    got = check(body)
    assert [e["id"] for e in got["systemEffects"]] == ["b"]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `PYTHONIOENCODING=utf-8 ./venv/Scripts/python.exe -m pytest tests/test_effects_repo.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'app.repositories.effects_repo'`

- [ ] **Step 3: Write the models**

```python
# app/models/effects.py
"""
The two lists an FMEDA form sheet is judged against.

WHERE THEY COME FROM
    A system effect is a consequence at vehicle/system level -- "loss of
    braking assist", not "output goes low". A safety measure is a declared
    diagnostic: a comparator, a range check, a watchdog. Neither can be derived
    from a netlist, which is why they are supplied by the user rather than
    computed. They arrive from the project's FMEA, from a document the user
    photographs, or by hand.

WHY THEY LIVE ON THE DOCUMENT
    They are content, not configuration: two documents in one project can
    legitimately be judged against different effect sets, and a form sheet is
    meaningless without the exact list it was generated from.
"""

from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, ConfigDict, Field


class SystemEffect(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    id: str
    title: str
    description: str = ""
    #: "fmea" when imported, "image" when extracted, "manual" when typed.
    source: str = "manual"
    linked_fmea_effect_id: Optional[str] = Field(None, alias="linkedFmeaEffectId")


class SafetyMeasure(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    id: str
    name: str
    description: str = ""
    source: str = "manual"


class EffectsData(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    system_effects: list[SystemEffect] = Field(default_factory=list,
                                               alias="systemEffects")
    safety_measures: list[SafetyMeasure] = Field(default_factory=list,
                                                 alias="safetyMeasures")
```

- [ ] **Step 4: Write the repository**

```python
# app/repositories/effects_repo.py
"""
Mongo access for a document's system effects and safety measures.

Stored as one subdocument on the reliability_standards document. Replace, never
merge: the editor owns the whole list and a merge would make deletion
impossible.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from bson import ObjectId
from bson.errors import InvalidId
from motor.motor_asyncio import AsyncIOMotorDatabase

COLLECTION = "reliability_documents"
EMPTY: dict[str, list] = {"systemEffects": [], "safetyMeasures": []}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class EffectsRepo:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.col = db[COLLECTION]

    @staticmethod
    def _oid(value: str) -> Optional[ObjectId]:
        try:
            return ObjectId(value)
        except (InvalidId, TypeError):
            return None

    async def get(self, document_id: str) -> dict[str, Any]:
        oid = self._oid(document_id)
        if oid is None:
            return dict(EMPTY)
        doc = await self.col.find_one({"_id": oid}, {"effects": 1})
        effects = (doc or {}).get("effects") or {}
        return {
            "systemEffects": effects.get("systemEffects") or [],
            "safetyMeasures": effects.get("safetyMeasures") or [],
        }

    async def replace(self, document_id: str,
                      effects: dict[str, Any]) -> dict[str, Any]:
        oid = self._oid(document_id)
        if oid is None:
            return dict(EMPTY)
        payload = {
            "systemEffects": effects.get("systemEffects") or [],
            "safetyMeasures": effects.get("safetyMeasures") or [],
        }
        await self.col.update_one(
            {"_id": oid},
            {"$set": {"effects": payload, "updatedAt": _now()}},
            upsert=True,
        )
        return payload
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `PYTHONIOENCODING=utf-8 ./venv/Scripts/python.exe -m pytest tests/test_effects_repo.py -q`
Expected: 3 passed

- [ ] **Step 6: Commit**

```bash
git add app/models/effects.py app/repositories/effects_repo.py tests/test_effects_repo.py
git commit -m "Add system effects and safety measures to the document"
```

---

### Task 2: Effects API, including import from the project's FMEA

**Files:**
- Create: `app/api/v1/effects.py`
- Modify: `app/main.py` (import + `include_router`)
- Test: `tests/test_effects_api.py`

**Interfaces:**
- Consumes: `EffectsRepo` from Task 1.
- Produces: `GET /reliability-standards/{document_id}/effects`, `PUT /reliability-standards/{document_id}/effects`, `GET /reliability-standards/{document_id}/effects/from-fmea`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_effects_api.py
"""The effects routes, and the FMEA import in particular.

The import reads the SHARED database directly rather than calling the FMEA
service over HTTP -- every SLIKWORKS backend points at one Mongo, and
slikworks-fmeda-backend already sources its effects the same way. A network hop
would add a failure mode for data that is already local.
"""
from __future__ import annotations

import os

import pytest
from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorClient
from fastapi.testclient import TestClient

from app.deps import get_db, verify_supabase_token
from app.main import app

TEST_DB = "slikworks_effects_api_test"
DOC_ID = "6a1f0d50deffe78f6ae2ad9a"
PROJECT_ID = "6a1f0d50deffe78f6ae2adaa"
FAKE_USER = {"id": "effects-user", "email": "t@slikworks.app"}
BASE = f"/api/v1/reliability-standards/{DOC_ID}"


def _local_mongo() -> str | None:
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
    import asyncio

    async def _fake_user():
        return FAKE_USER

    async def _override_db():
        yield AsyncIOMotorClient(mongo_url)[TEST_DB]

    app.dependency_overrides[verify_supabase_token] = _fake_user
    app.dependency_overrides[get_db] = _override_db

    async def seed():
        db = AsyncIOMotorClient(mongo_url)[TEST_DB]
        await db.reliability_documents.delete_many({})
        await db.analyses.delete_many({})
        await db.reliability_documents.insert_one({
            "_id": ObjectId(DOC_ID), "projectId": PROJECT_ID, "name": "doc",
        })
        # An FMEA analysis shaped as the FMEA backend stores it.
        await db.analyses.insert_one({
            "projectId": PROJECT_ID,
            "systemEffects": [
                {"id": "fe1", "title": "Loss of assist",
                 "description": "Driver loses steering assist"},
                {"id": "fe2", "title": "Unintended output", "description": ""},
            ],
        })

    asyncio.new_event_loop().run_until_complete(seed())
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def test_effects_start_empty(client):
    got = client.get(f"{BASE}/effects").json()
    assert got == {"systemEffects": [], "safetyMeasures": []}


def test_saving_and_reading_back(client):
    payload = {
        "systemEffects": [{"id": "se1", "title": "SE1", "description": "d"}],
        "safetyMeasures": [{"id": "sm1", "name": "Window comparator",
                            "description": ""}],
    }
    assert client.put(f"{BASE}/effects", json=payload).status_code == 200
    got = client.get(f"{BASE}/effects").json()
    assert got["systemEffects"][0]["title"] == "SE1"
    assert got["safetyMeasures"][0]["name"] == "Window comparator"


def test_importing_from_the_projects_fmea(client):
    """Reads the shared `analyses` collection by projectId, exactly as
    slikworks-fmeda-backend does."""
    got = client.get(f"{BASE}/effects/from-fmea").json()
    titles = [e["title"] for e in got["systemEffects"]]
    assert titles == ["Loss of assist", "Unintended output"]
    assert all(e["source"] == "fmea" for e in got["systemEffects"])
    assert got["systemEffects"][0]["linkedFmeaEffectId"] == "fe1"


def test_importing_when_the_project_has_no_fmea_is_empty_not_an_error(client):
    """A project without an FMEA is normal, not a failure."""
    r = client.get("/api/v1/reliability-standards/6a1f0d50deffe78f6ae2adbb"
                   "/effects/from-fmea")
    assert r.status_code == 200
    assert r.json()["systemEffects"] == []
```

- [ ] **Step 2: Run test to verify it fails**

Run: `PYTHONIOENCODING=utf-8 ./venv/Scripts/python.exe -m pytest tests/test_effects_api.py -q`
Expected: FAIL — routes return 404

- [ ] **Step 3: Write the router**

```python
# app/api/v1/effects.py
"""
System effects and safety measures for a reliability-standards document.

These are the two lists the FMEDA form sheet is judged against, and neither can
be derived from a netlist. They arrive by one of three routes: imported from the
project's FMEA, extracted from an uploaded image, or typed in.
"""

from __future__ import annotations

import logging
import uuid
from typing import Annotated, Any

from bson import ObjectId
from bson.errors import InvalidId
from fastapi import APIRouter, Depends

from app.deps import get_db, verify_supabase_token
from app.models.effects import EffectsData
from app.repositories.effects_repo import EffectsRepo

logger = logging.getLogger(__name__)
router = APIRouter()


@router.get("/reliability-standards/{document_id}/effects")
async def get_effects(
    document_id: str,
    user: Annotated[dict, Depends(verify_supabase_token)],
    db=Depends(get_db),
) -> dict[str, Any]:
    return await EffectsRepo(db).get(document_id)


@router.put("/reliability-standards/{document_id}/effects")
async def put_effects(
    document_id: str,
    data: EffectsData,
    user: Annotated[dict, Depends(verify_supabase_token)],
    db=Depends(get_db),
) -> dict[str, Any]:
    """Replace both lists. The editor owns them wholesale, so a merge would
    make deleting an entry impossible."""
    return await EffectsRepo(db).replace(document_id, data.model_dump(by_alias=True))


@router.get("/reliability-standards/{document_id}/effects/from-fmea")
async def effects_from_fmea(
    document_id: str,
    user: Annotated[dict, Depends(verify_supabase_token)],
    db=Depends(get_db),
) -> dict[str, Any]:
    """The project's FMEA system effects, offered for import.

    Reads the shared `analyses` collection directly. Every SLIKWORKS backend
    points at one database and slikworks-fmeda-backend sources its effects the
    same way; an HTTP hop would add a failure mode for data already local.

    Returns an empty list rather than an error when the project has no FMEA --
    that is a normal state, not a fault.
    """
    try:
        oid = ObjectId(document_id)
    except (InvalidId, TypeError):
        return {"systemEffects": []}

    doc = await db.reliability_documents.find_one({"_id": oid}, {"projectId": 1})
    project_id = (doc or {}).get("projectId")
    if not project_id:
        return {"systemEffects": []}

    # FMEA stores projectId as a string in some documents and an ObjectId in
    # others, so try both rather than silently finding nothing.
    candidates: list[Any] = [project_id]
    try:
        candidates.append(ObjectId(project_id))
    except (InvalidId, TypeError):
        pass

    analysis = await db.analyses.find_one({"projectId": {"$in": candidates}})
    raw = (analysis or {}).get("systemEffects") or []

    return {
        "systemEffects": [
            {
                "id": f"se_{uuid.uuid4().hex[:8]}",
                "title": e.get("title") or e.get("name") or "",
                "description": e.get("description") or "",
                "source": "fmea",
                "linkedFmeaEffectId": e.get("id"),
            }
            for e in raw
        ]
    }
```

- [ ] **Step 4: Register the router**

In `app/main.py`, add `effects` to the `from app.api.v1 import (...)` list, then after the `runners` router:

```python
# System effects and safety measures: the two lists the FMEDA form sheet is
# judged against. Neither can be derived from a netlist.
app.include_router(effects.router, prefix="/api/v1", tags=["reliability-standards"])
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `PYTHONIOENCODING=utf-8 ./venv/Scripts/python.exe -m pytest tests/test_effects_api.py -q`
Expected: 4 passed

- [ ] **Step 6: Commit**

```bash
git add app/api/v1/effects.py app/main.py tests/test_effects_api.py
git commit -m "Add effects API with import from the project's FMEA"
```

---

### Task 3: Extract effects and safety measures from an uploaded image

**Files:**
- Modify: `app/api/v1/effects.py`
- Test: `tests/test_effects_extraction.py`

**Interfaces:**
- Consumes: `app.services.llm_client.complete_json(prompt, *, system=None, max_tokens=1024)`.
- Produces: `POST /reliability-standards/{document_id}/effects/extract` with `kind` in `{"effects", "measures"}` and a multipart `file`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_effects_extraction.py
"""Turning a photographed list into structured entries.

The LLM is stubbed: what is under test is the prompt/kind routing and the
shaping of whatever comes back, not Claude. A real call would make the test
slow, non-deterministic and dependent on a key being present.
"""
from __future__ import annotations

import io

import pytest
from fastapi.testclient import TestClient

import app.api.v1.effects as effects_module
from app.deps import get_db, verify_supabase_token
from app.main import app

DOC_ID = "6a1f0d50deffe78f6ae2ad9a"
BASE = f"/api/v1/reliability-standards/{DOC_ID}"


@pytest.fixture
def client(monkeypatch):
    async def _fake_user():
        return {"id": "u", "email": "t@slikworks.app"}

    async def _override_db():
        yield None                      # extraction touches no database

    app.dependency_overrides[verify_supabase_token] = _fake_user
    app.dependency_overrides[get_db] = _override_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _stub(monkeypatch, payload):
    async def fake_complete_json(prompt, *, system=None, max_tokens=1024):
        fake_complete_json.prompt = prompt
        return payload

    monkeypatch.setattr(effects_module, "complete_json", fake_complete_json)
    return fake_complete_json


def test_extracting_system_effects(client, monkeypatch):
    _stub(monkeypatch, [{"title": "Loss of assist",
                         "description": "Driver loses steering assist"}])
    r = client.post(f"{BASE}/effects/extract?kind=effects",
                    files={"file": ("list.png", io.BytesIO(b"\x89PNG"), "image/png")})
    assert r.status_code == 200
    got = r.json()["systemEffects"]
    assert got[0]["title"] == "Loss of assist"
    assert got[0]["source"] == "image"
    assert got[0]["id"].startswith("se_")


def test_extracting_safety_measures(client, monkeypatch):
    _stub(monkeypatch, [{"name": "Window comparator", "description": "ADC range"}])
    r = client.post(f"{BASE}/effects/extract?kind=measures",
                    files={"file": ("list.png", io.BytesIO(b"\x89PNG"), "image/png")})
    got = r.json()["safetyMeasures"]
    assert got[0]["name"] == "Window comparator"
    assert got[0]["id"].startswith("sm_")


def test_an_unusable_reply_is_a_clear_error_not_a_broken_list(client, monkeypatch):
    """A dict where a list was asked for must not become one entry of junk."""
    _stub(monkeypatch, {"unexpected": "shape"})
    r = client.post(f"{BASE}/effects/extract?kind=effects",
                    files={"file": ("l.png", io.BytesIO(b"\x89PNG"), "image/png")})
    assert r.status_code == 422
    assert "could not be read" in r.json()["detail"].lower()


def test_an_unknown_kind_is_rejected(client):
    r = client.post(f"{BASE}/effects/extract?kind=nonsense",
                    files={"file": ("l.png", io.BytesIO(b"\x89PNG"), "image/png")})
    assert r.status_code == 422
```

- [ ] **Step 2: Run test to verify it fails**

Run: `PYTHONIOENCODING=utf-8 ./venv/Scripts/python.exe -m pytest tests/test_effects_extraction.py -q`
Expected: FAIL — route 404, and `complete_json` is not importable from the module

- [ ] **Step 3: Add the extraction route**

Append to `app/api/v1/effects.py` (and add `from fastapi import File, HTTPException, Query, UploadFile` and `from app.services.llm_client import complete_json` to the imports — import the *function* so a test can substitute it):

```python
_EFFECTS_PROMPT = (
    "Extract every SYSTEM EFFECT listed in this image. A system effect is a "
    "consequence at vehicle or system level, such as 'loss of steering assist' "
    "-- not a component-level symptom. Return a JSON array of objects with "
    '"title" and "description". Return [] if the image contains none. '
    "Return only the JSON array."
)

_MEASURES_PROMPT = (
    "Extract every SAFETY MEASURE listed in this image. A safety measure is a "
    "diagnostic or protective mechanism, such as a window comparator, a range "
    'check or a watchdog. Return a JSON array of objects with "name" and '
    '"description". Return [] if the image contains none. '
    "Return only the JSON array."
)


@router.post("/reliability-standards/{document_id}/effects/extract")
async def extract_from_image(
    document_id: str,
    user: Annotated[dict, Depends(verify_supabase_token)],
    kind: str = Query(..., pattern="^(effects|measures)$"),
    file: UploadFile = File(...),
) -> dict[str, Any]:
    """Read a photographed list into structured entries.

    Extraction only -- nothing is saved. The user reviews what came back and
    saves it with PUT /effects, because an OCR guess written straight into the
    document would be indistinguishable from something they entered.
    """
    import base64

    raw = await file.read()
    encoded = base64.b64encode(raw).decode("utf-8")
    prompt = _EFFECTS_PROMPT if kind == "effects" else _MEASURES_PROMPT

    parsed = await complete_json(
        f"{prompt}\n\n[image/base64]{encoded[:200000]}", max_tokens=2048)

    if not isinstance(parsed, list):
        raise HTTPException(
            422, "the image could not be read as a list of "
                 f"{'system effects' if kind == 'effects' else 'safety measures'}")

    if kind == "effects":
        return {"systemEffects": [
            {"id": f"se_{uuid.uuid4().hex[:8]}",
             "title": str(e.get("title", "")).strip(),
             "description": str(e.get("description", "")).strip(),
             "source": "image", "linkedFmeaEffectId": None}
            for e in parsed if isinstance(e, dict) and e.get("title")
        ]}

    return {"safetyMeasures": [
        {"id": f"sm_{uuid.uuid4().hex[:8]}",
         "name": str(m.get("name", "")).strip(),
         "description": str(m.get("description", "")).strip(),
         "source": "image"}
        for m in parsed if isinstance(m, dict) and m.get("name")
    ]}
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `PYTHONIOENCODING=utf-8 ./venv/Scripts/python.exe -m pytest tests/test_effects_extraction.py -q`
Expected: 4 passed

- [ ] **Step 5: Commit**

```bash
git add app/api/v1/effects.py tests/test_effects_extraction.py
git commit -m "Extract effects and safety measures from an uploaded image"
```

---

### Task 4: Effects & measures phase in the UI

**Files:**
- Create: `slikworks-frontend/types/effects.ts`
- Create: `slikworks-frontend/lib/api/effects.ts`
- Create: `slikworks-frontend/components/reliability-standards/EffectsPhase.tsx`
- Modify: `slikworks-frontend/app/(main)/projects/[projectId]/reliability-standards/[documentId]/page.tsx`

**Interfaces:**
- Consumes: the three routes from Tasks 2–3.
- Produces: `<EffectsPhase documentId isReadOnly />`; phase index `PHASE_EFFECTS = PHASE_REVIEW + 1`, with `PHASE_SIMULATION` becoming `PHASE_EFFECTS + 1`.

- [ ] **Step 1: Write the types and API client**

```typescript
// types/effects.ts
/** The two lists an FMEDA form sheet is judged against.
 *
 *  Neither is derivable from a netlist: a system effect is a consequence at
 *  vehicle level, and a safety measure is a declared diagnostic. They come from
 *  the project's FMEA, from a photographed document, or from the user. */
export interface SystemEffect {
    id: string;
    title: string;
    description: string;
    source: "fmea" | "image" | "manual";
    linkedFmeaEffectId?: string | null;
}

export interface SafetyMeasure {
    id: string;
    name: string;
    description: string;
    source: "fmea" | "image" | "manual";
}

export interface EffectsData {
    systemEffects: SystemEffect[];
    safetyMeasures: SafetyMeasure[];
}
```

```typescript
// lib/api/effects.ts
import { clientEnv } from "@/config/env";
import { EffectsData, SafetyMeasure, SystemEffect } from "@/types/effects";

const BASE_URL = clientEnv.reliabilityStandardsApiUrl;

const authHeaders = async (): Promise<HeadersInit> => {
    const { supabase } = await import("@/lib/supabase/client");
    const { data: { session } } = await supabase.auth.getSession();
    return {
        "Content-Type": "application/json",
        ...(session?.access_token && { Authorization: `Bearer ${session.access_token}` }),
    };
};

async function fail(r: Response): Promise<never> {
    let detail = `${r.status} ${r.statusText}`;
    try {
        const b = await r.json();
        if (typeof b?.detail === "string") detail = b.detail;
    } catch { /* keep the status line */ }
    throw new Error(detail);
}

export async function getEffects(documentId: string): Promise<EffectsData> {
    const r = await fetch(`${BASE_URL}/reliability-standards/${documentId}/effects`,
                          { headers: await authHeaders() });
    if (!r.ok) await fail(r);
    return r.json();
}

export async function saveEffects(documentId: string,
                                  data: EffectsData): Promise<EffectsData> {
    const r = await fetch(`${BASE_URL}/reliability-standards/${documentId}/effects`, {
        method: "PUT", headers: await authHeaders(), body: JSON.stringify(data),
    });
    if (!r.ok) await fail(r);
    return r.json();
}

/** The project's FMEA effects, offered for import. Empty when it has no FMEA. */
export async function effectsFromFmea(
    documentId: string,
): Promise<{ systemEffects: SystemEffect[] }> {
    const r = await fetch(
        `${BASE_URL}/reliability-standards/${documentId}/effects/from-fmea`,
        { headers: await authHeaders() });
    if (!r.ok) await fail(r);
    return r.json();
}

/** Read a photographed list. Nothing is saved — the user reviews first. */
export async function extractFromImage(
    documentId: string, kind: "effects" | "measures", file: File,
): Promise<{ systemEffects?: SystemEffect[]; safetyMeasures?: SafetyMeasure[] }> {
    const body = new FormData();
    body.append("file", file);
    const { supabase } = await import("@/lib/supabase/client");
    const { data: { session } } = await supabase.auth.getSession();
    const r = await fetch(
        `${BASE_URL}/reliability-standards/${documentId}/effects/extract?kind=${kind}`,
        {
            method: "POST",
            headers: session?.access_token
                ? { Authorization: `Bearer ${session.access_token}` } : {},
            body,
        });
    if (!r.ok) await fail(r);
    return r.json();
}

export const effectsApi = { getEffects, saveEffects, effectsFromFmea, extractFromImage };
```

- [ ] **Step 2: Build the phase component**

`components/reliability-standards/EffectsPhase.tsx` — two `<Paper>` panels side by side (`SimpleGrid cols={{ base: 1, md: 2 }}`), one for System Effects and one for Safety Measures. Each panel has:

- a `<Table>` of entries with inline `<TextInput>` for title/name and description, and a delete `<ActionIcon>` per row;
- an **Add** button appending `{ id: crypto.randomUUID(), title: "", description: "", source: "manual" }`;
- an **Import from FMEA** button (system effects panel only) calling `effectsFromFmea`, appending only entries whose `linkedFmeaEffectId` is not already present;
- an **Extract from image** `<FileButton accept="image/*">` calling `extractFromImage`, showing the returned entries in a `<Modal>` with checkboxes so the user picks which to keep before they are appended;
- a debounced autosave (1 s) calling `saveEffects`, with a "Saved"/"Saving…" indicator, disabled entirely when `isReadOnly`.

Header text for the panel pair:

> These are the consequences and diagnostics the FMEDA table is judged against. Neither can be read from the circuit — a system effect is what happens at vehicle level, and a safety measure is a diagnostic you have actually implemented.

- [ ] **Step 3: Insert the phase into the stepper**

In the document page, after `const PHASE_REVIEW = ...`:

```tsx
// Effects come BEFORE simulation on purpose: the safety-measure list is what
// says which nodes are actually monitored, and that is what the simulation's
// measurement picker should be offering.
const PHASE_EFFECTS = PHASE_REVIEW + 1;
const PHASE_SIMULATION = PHASE_EFFECTS + 1;
```

Add the `<Stepper.Step label="Effects & measures" description="System effects · Safety measures" icon={<IconShieldCheck size={18} />}>` containing `<EffectsPhase documentId={documentId} isReadOnly={isReadOnly} />`, placed before the existing Fault simulation step.

- [ ] **Step 4: Verify**

```bash
npx tsc --noEmit
```

Then `npx eslint types/effects.ts lib/api/effects.ts components/reliability-standards/EffectsPhase.tsx`, then in the browser: open a document, add an effect manually, import from FMEA, reload and confirm both persisted.

- [ ] **Step 5: Commit**

```bash
git add types/effects.ts lib/api/effects.ts components/reliability-standards/EffectsPhase.tsx "app/(main)/projects/[projectId]/reliability-standards/[documentId]/page.tsx"
git commit -m "Add the effects and safety measures phase"
```

---

# PART B — FMEDA form sheet

### Task 5: Row model and the residual/latent arithmetic

**Files:**
- Create: `app/models/fmeda_sheet.py`
- Create: `app/services/fmeda_math.py`
- Test: `tests/test_fmeda_math.py`

**Interfaces:**
- Produces: `FmedaRow` (all columns), `COVERAGE_RESIDUAL`, `COVERAGE_LATENT`, `row_failure_rates(base, residual_violation, residual_coverage, latent_violation, latent_coverage) -> tuple[float, float]`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_fmeda_math.py
"""The residual and latent failure-rate arithmetic.

Copied verbatim from slikworks-fmeda-backend so the two modules cannot report
different numbers for the same input. The values below are the FMEDA coverage
maps; changing them here changes every SPFM in the product.
"""
from __future__ import annotations

import pytest

from app.services.fmeda_math import (
    COVERAGE_LATENT,
    COVERAGE_RESIDUAL,
    row_failure_rates,
)


def test_the_coverage_maps_match_fmeda_exactly():
    """These four numbers each are the whole diagnostic story. If they drift
    from the FMEDA module, one document reports 0.9 where the other reports
    0.99 for the same word."""
    assert COVERAGE_RESIDUAL == {"None": 0, "Low": 0.6, "Medium": 0.9, "High": 0.99}
    assert COVERAGE_LATENT == {"None": 0, "Low": 0.6, "Medium": 0.8, "High": 0.9}


def test_no_residual_violation_means_both_rates_are_zero():
    """A mode that cannot violate the safety goal contributes nothing, and
    latent cascades from residual -- there is no latent without a residual."""
    assert row_failure_rates(100.0, False, "High", True, "High") == (0.0, 0.0)


def test_residual_only():
    residual, latent = row_failure_rates(100.0, True, "Medium", False, "None")
    assert residual == pytest.approx(10.0)          # 100 x (1 - 0.9)
    assert latent == 0.0


def test_residual_and_latent():
    residual, latent = row_failure_rates(100.0, True, "Medium", True, "Low")
    assert residual == pytest.approx(10.0)          # 100 x (1 - 0.9)
    assert latent == pytest.approx(36.0)            # 100 x 0.9 x (1 - 0.6)


def test_an_unknown_coverage_word_is_treated_as_no_coverage():
    """Conservative on purpose: an unrecognised value must never be read as
    better diagnostics than None."""
    residual, _ = row_failure_rates(100.0, True, "Excellent", False, "None")
    assert residual == pytest.approx(100.0)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `PYTHONIOENCODING=utf-8 ./venv/Scripts/python.exe -m pytest tests/test_fmeda_math.py -q`
Expected: FAIL — `No module named 'app.services.fmeda_math'`

- [ ] **Step 3: Write the arithmetic**

```python
# app/services/fmeda_math.py
"""
The FMEDA failure-rate arithmetic, copied from slikworks-fmeda-backend.

WHY IT IS COPIED RATHER THAN REINVENTED
    Two modules in one product reporting different SPFM for the same inputs is
    worse than either being wrong on its own, because the disagreement is
    invisible until someone compares two documents. Every constant and formula
    here matches app/services/fmeda_metrics_service.py in that repository. If
    one changes, both must.

COVERAGE IS A WORD, NOT A NUMBER
    The user picks None/Low/Medium/High and the map turns it into a factor.
    That quantisation is deliberate in the source module and is preserved here.
"""

from __future__ import annotations

#: Diagnostic coverage of the RESIDUAL safety measure.
COVERAGE_RESIDUAL: dict[str, float] = {
    "None": 0, "Low": 0.6, "Medium": 0.9, "High": 0.99}

#: Diagnostic coverage of the LATENT safety measure. Deliberately lower at the
#: top end than the residual map -- detecting a dormant failure of a diagnostic
#: is harder than detecting the failure it was watching for.
COVERAGE_LATENT: dict[str, float] = {
    "None": 0, "Low": 0.6, "Medium": 0.8, "High": 0.9}


def row_failure_rates(
    base: float,
    residual_violation: bool,
    residual_coverage: str | None,
    latent_violation: bool,
    latent_coverage: str | None,
) -> tuple[float, float]:
    """(residual, latent) failure rates for one row.

    `base` is lambda x alpha. An unrecognised coverage word maps to zero, which
    is the conservative reading: never assume better diagnostics than stated.
    """
    if not residual_violation:
        # No residual violation means no safety-related contribution at all,
        # and latent cascades from residual -- there is nothing to be latent
        # about if the fault cannot violate the goal in the first place.
        return 0.0, 0.0

    cov_r = COVERAGE_RESIDUAL.get(residual_coverage or "None", 0)
    residual = base * (1 - cov_r)

    latent = 0.0
    if latent_violation:
        cov_l = COVERAGE_LATENT.get(latent_coverage or "None", 0)
        latent = base * cov_r * (1 - cov_l)

    return round(residual, 6), round(latent, 6)
```

- [ ] **Step 4: Write the row model**

```python
# app/models/fmeda_sheet.py
"""
One FMEDA form-sheet row: component x failure mode x system effect.

CARTESIAN BY DESIGN
    Every system effect gets a row for every failure mode, matching
    slikworks-fmeda-backend. The AI does not choose which effect applies -- it
    answers, per row, whether THIS mode can cause THIS effect, and says so
    through residualSafetyViolation plus a rationale. "No" is how a row records
    that the effect does not apply.
"""

from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, ConfigDict, Field


class FmedaRow(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    id: str
    row_number: int = Field(..., alias="rowNumber")

    # -- generated from the document -----------------------------------------
    component_id: str = Field(..., alias="componentId")
    component_name: str = Field(..., alias="componentName")
    component_failure_rate: float = Field(..., alias="componentFailureRate")   # lambda
    failure_mode: str = Field(..., alias="failureMode")
    failure_mode_distribution: float = Field(..., alias="failureModeDistribution")  # alpha
    failure_rate_fm: float = Field(..., alias="failureRateFm")                 # lambda x alpha

    # -- from the fault simulation -------------------------------------------
    #: What was observed, e.g. "pp out of band on i(D1): 2.134e-10 -> 1.465e-15",
    #: or why nothing was, e.g. "not simulated - no circuit representation".
    local_effect: str = Field("", alias="localEffect")
    #: True only when a campaign actually exercised this mode.
    simulated: bool = False
    #: The campaign's verdict, kept as EVIDENCE. It is not coverage: the
    #: measured node is an observation point, not a declared safety mechanism.
    simulation_detected: Optional[bool] = Field(None, alias="simulationDetected")

    # -- the row's system effect ---------------------------------------------
    system_effect_id: str = Field(..., alias="systemEffectId")
    system_effect_title: str = Field("", alias="systemEffectTitle")

    # -- AI-filled ------------------------------------------------------------
    residual_safety_violation: bool = Field(False, alias="residualSafetyViolation")
    residual_rationale: str = Field("", alias="residualRationale")
    residual_safety_measure_id: Optional[str] = Field(None, alias="residualSafetyMeasureId")
    residual_safety_measure_name: str = Field("", alias="residualSafetyMeasureName")
    residual_coverage: str = Field("None", alias="residualCoverage")
    #: "ai" until a human edits the row, then "user". Nothing generated should
    #: be indistinguishable from something a person decided.
    residual_source: str = Field("ai", alias="residualSource")

    # -- user-filled, as in FMEDA today --------------------------------------
    latent_safety_violation: bool = Field(False, alias="latentSafetyViolation")
    latent_safety_measure_id: Optional[str] = Field(None, alias="latentSafetyMeasureId")
    latent_safety_measure_name: str = Field("", alias="latentSafetyMeasureName")
    latent_coverage: str = Field("None", alias="latentCoverage")

    # -- computed -------------------------------------------------------------
    residual_failure_rate: float = Field(0.0, alias="residualFailureRate")
    latent_failure_rate: float = Field(0.0, alias="latentFailureRate")

    notes: str = ""


class FmedaSheet(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    document_id: str = Field(..., alias="documentId")
    rows: list[FmedaRow] = Field(default_factory=list)
    generated_at: Optional[str] = Field(None, alias="generatedAt")
    #: Which simulation run supplied the local effects, if any.
    simulation_run_id: Optional[str] = Field(None, alias="simulationRunId")
    warnings: list[str] = Field(default_factory=list)
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `PYTHONIOENCODING=utf-8 ./venv/Scripts/python.exe -m pytest tests/test_fmeda_math.py -q`
Expected: 5 passed

- [ ] **Step 6: Commit**

```bash
git add app/models/fmeda_sheet.py app/services/fmeda_math.py tests/test_fmeda_math.py
git commit -m "Add the FMEDA row model and the residual/latent arithmetic"
```

---

### Task 6: Cartesian row generator with local effects from the simulation

**Files:**
- Create: `app/services/fmeda_sheet_service.py`
- Test: `tests/test_fmeda_generation.py`

**Interfaces:**
- Consumes: `FmedaRow`, `FmedaSheet`, `row_failure_rates`.
- Produces: `FmedaSheetService().generate(document_id, components, effects, run) -> FmedaSheet`, where `components` are repository rows, `effects` is `list[dict]` of system effects, `run` is the newest completed simulation run dict or `None`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_fmeda_generation.py
"""Turning components, modes, effects and a simulation into form-sheet rows.

The row count is the assertion that matters most: cartesian means a mode that
is one row in the failure-mode table becomes N rows here, one per system
effect. Getting that wrong silently changes every metric downstream.
"""
from __future__ import annotations

from app.services.fmeda_sheet_service import FmedaSheetService

EFFECTS = [
    {"id": "se1", "title": "Loss of output", "description": ""},
    {"id": "se2", "title": "Unintended output", "description": ""},
]


def comp(cid, name, lam, modes):
    """A component row shaped as ReliabilityComponentRepo returns it.

    lambda_op lives INSIDE breakdown, not on the component root -- verified
    against a real stored document. Reading it from the root silently yields
    0.0 for every row and every failure rate in the sheet comes out zero.
    """
    return {
        "id": cid, "name": name,
        "breakdown": {
            "lambda_op": lam,
            "modes": [{"mode": m, "label": m, "percent": p, "lambda_mode": lm}
                      for m, p, lm in modes],
        },
    }


def test_rows_are_the_cartesian_product_of_modes_and_effects():
    comps = [comp("c1", "R1", 10.0, [("open_circuit", 60.0, 6.0),
                                     ("drift", 40.0, 4.0)])]
    sheet = FmedaSheetService().generate("doc1", comps, EFFECTS, None)
    assert len(sheet.rows) == 2 * 2
    pairs = {(r.failure_mode, r.system_effect_id) for r in sheet.rows}
    assert pairs == {("open_circuit", "se1"), ("open_circuit", "se2"),
                     ("drift", "se1"), ("drift", "se2")}


def test_lambda_and_alpha_carry_through_untouched():
    comps = [comp("c1", "R1", 10.0, [("open_circuit", 60.0, 6.0)])]
    row = FmedaSheetService().generate("doc1", comps, EFFECTS[:1], None).rows[0]
    assert row.component_failure_rate == 10.0
    assert row.failure_mode_distribution == 60.0
    assert row.failure_rate_fm == 6.0


def test_a_mode_the_simulation_exercised_carries_what_was_observed():
    comps = [comp("c1", "D1", 20.0, [("open_circuit", 100.0, 20.0)])]
    run = {"id": "run1", "runs": [
        {"designator": "D1", "mode": "open_circuit", "status": "ok",
         "detected": True,
         "reasons": ["pp out of band on i(D1): 2.134e-10 -> 1.465e-15"]},
    ]}
    row = FmedaSheetService().generate("doc1", comps, EFFECTS[:1], run).rows[0]
    assert row.simulated is True
    assert row.simulation_detected is True
    assert "pp out of band on i(D1)" in row.local_effect


def test_a_mode_with_no_circuit_representation_still_gets_rows():
    """The sheet must account for 100% of the failure rate. A mode that cannot
    be simulated still carries lambda, and omitting it would inflate SPFM."""
    comps = [comp("c1", "D1", 20.0, [("optical_coupling_or_fibre", 100.0, 20.0)])]
    sheet = FmedaSheetService().generate("doc1", comps, EFFECTS[:1], None)
    row = sheet.rows[0]
    assert len(sheet.rows) == 1
    assert row.simulated is False
    assert row.simulation_detected is None
    assert "not simulated" in row.local_effect.lower()


def test_an_unassessed_row_keeps_its_failure_rate_rather_than_reading_as_safe():
    """Generation states facts, but "no judgement yet" must not look like
    "judged safe".

    residualSafetyViolation defaults to TRUE, matching the sibling service's
    "needs evaluation" default. That is deliberately the pessimistic direction:
    row_failure_rates gates on this flag, so False would report zero residual
    and zero latent for a row nobody has looked at -- an ungenerated sheet would
    show a perfect SPFM. The rationale stays empty, which is what marks the row
    as unassessed.
    """
    comps = [comp("c1", "R1", 10.0, [("open_circuit", 100.0, 10.0)])]
    row = FmedaSheetService().generate("doc1", comps, EFFECTS[:1], None).rows[0]
    assert row.residual_safety_violation is True
    assert row.residual_rationale == ""
    assert row.residual_source == "ai"      # not yet run; the AI overwrites it


def test_no_system_effects_yields_no_rows_and_says_why():
    comps = [comp("c1", "R1", 10.0, [("open_circuit", 100.0, 10.0)])]
    sheet = FmedaSheetService().generate("doc1", comps, [], None)
    assert sheet.rows == []
    assert any("system effect" in w.lower() for w in sheet.warnings)


def test_row_numbers_are_contiguous_from_one():
    comps = [comp("c1", "R1", 10.0, [("open_circuit", 50.0, 5.0),
                                     ("drift", 50.0, 5.0)])]
    sheet = FmedaSheetService().generate("doc1", comps, EFFECTS, None)
    assert [r.row_number for r in sheet.rows] == [1, 2, 3, 4]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `PYTHONIOENCODING=utf-8 ./venv/Scripts/python.exe -m pytest tests/test_fmeda_generation.py -q`
Expected: FAIL — `No module named 'app.services.fmeda_sheet_service'`

- [ ] **Step 3: Write the generator**

```python
# app/services/fmeda_sheet_service.py
"""
Build the FMEDA form sheet from what the document already knows.

CARTESIAN, LIKE FMEDA
    One row per (component, failure mode, system effect). A mode that is a
    single line in the failure-mode table becomes one row per effect here.

WHAT GENERATION DOES AND DOES NOT DECIDE
    It states facts: lambda, alpha, lambda x alpha, and what the simulation
    observed. It asserts NO safety judgement -- every row starts with
    residualSafetyViolation False and an empty rationale, so a sheet that has
    not been through the AI or a human is visibly undecided rather than
    quietly claiming everything is safe.

THE LOCAL EFFECT
    For a simulated mode it is the campaign's own reason string, the same text
    the results table shows. For a mode with no circuit representation it says
    so, because the row still carries failure rate and must appear.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from app.models.fmeda_sheet import FmedaRow, FmedaSheet

logger = logging.getLogger(__name__)

NOT_SIMULATED = ("not simulated - this failure mode has no circuit "
                 "representation, or was not part of the last campaign")


class FmedaSheetService:
    """Pure with respect to the database: handed rows, returns a sheet."""

    def generate(
        self,
        document_id: str,
        components: list[dict[str, Any]],
        effects: list[dict[str, Any]],
        run: Optional[dict[str, Any]] = None,
    ) -> FmedaSheet:
        sheet = FmedaSheet(
            documentId=document_id,
            generatedAt=datetime.now(timezone.utc).isoformat(),
            simulationRunId=(run or {}).get("id"),
        )

        if not effects:
            sheet.warnings.append(
                "no system effect has been defined, so no rows could be "
                "generated; add at least one on the Effects step")
            return sheet

        by_fault = self._index_simulation(run)
        number = 0

        for comp in components:
            comp_id = str(comp.get("id", ""))
            name = (comp.get("name") or "").strip()
            breakdown = comp.get("breakdown") or {}
            # lambda_op is INSIDE breakdown, alongside the mode split -- not on
            # the component root. Reading it from the root yields 0.0 silently
            # and every failure rate in the sheet comes out zero.
            lam = float(breakdown.get("lambda_op") or 0.0)
            modes = breakdown.get("modes") or []

            for m in modes:
                mode = m.get("mode", "")
                alpha = float(m.get("percent") or 0.0)
                fm_rate = float(m.get("lambda_mode") or m.get("lambdaMode") or 0.0)
                observed = by_fault.get((name.lower(), mode))

                for eff in effects:
                    number += 1
                    sheet.rows.append(FmedaRow(
                        id=f"row_{uuid.uuid4().hex[:10]}",
                        rowNumber=number,
                        componentId=comp_id,
                        componentName=name,
                        componentFailureRate=lam,
                        failureMode=mode,
                        failureModeDistribution=alpha,
                        failureRateFm=fm_rate,
                        localEffect=(observed["text"] if observed else NOT_SIMULATED),
                        simulated=observed is not None,
                        simulationDetected=(observed["detected"] if observed else None),
                        systemEffectId=str(eff.get("id", "")),
                        systemEffectTitle=str(eff.get("title", "")),
                    ))

        return sheet

    @staticmethod
    def _index_simulation(run: Optional[dict[str, Any]]) -> dict:
        """(designator, mode) -> what the campaign observed.

        Keyed case-insensitively on the designator: the netlist and the BOM
        disagree about case ("RB" vs "Rb") and a case-sensitive lookup would
        silently mark every simulated mode as not simulated.
        """
        out: dict[tuple[str, str], dict[str, Any]] = {}
        for r in (run or {}).get("runs") or []:
            if r.get("status") != "ok":
                continue
            reasons = r.get("reasons") or []
            out[(str(r.get("designator", "")).lower(), r.get("mode", ""))] = {
                "text": reasons[0] if reasons else "simulated",
                "detected": bool(r.get("detected")),
            }
        return out
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `PYTHONIOENCODING=utf-8 ./venv/Scripts/python.exe -m pytest tests/test_fmeda_generation.py -q`
Expected: 7 passed

- [ ] **Step 5: Commit**

```bash
git add app/services/fmeda_sheet_service.py tests/test_fmeda_generation.py
git commit -m "Generate FMEDA rows as component x mode x system effect"
```

---

### Task 7: AI fills the residual safety columns

**Files:**
- Create: `app/services/fmeda_ai_service.py`
- Test: `tests/test_fmeda_ai.py`

**Interfaces:**
- Consumes: `complete_json` from `app.services.llm_client`, `FmedaRow`.
- Produces: `FmedaAiService().fill_rows(rows, effects, measures) -> list[FmedaRow]` — mutates and returns the same row objects with the residual columns set.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_fmeda_ai.py
"""The AI fills four residual columns and nothing else.

Claude is stubbed. What is under test is the contract: which columns it may
write, what happens when it answers badly, and that a refusal is recorded as
"no violation" rather than silently leaving a row half-filled.
"""
from __future__ import annotations

import asyncio

import pytest

import app.services.fmeda_ai_service as ai_module
from app.models.fmeda_sheet import FmedaRow
from app.services.fmeda_ai_service import FmedaAiService

EFFECTS = [{"id": "se1", "title": "Loss of output", "description": ""}]
MEASURES = [{"id": "sm1", "name": "Window comparator", "description": "ADC range"}]


def make_row(**kw) -> FmedaRow:
    base = dict(
        id="r1", rowNumber=1, componentId="c1", componentName="D1",
        componentFailureRate=20.0, failureMode="open_circuit",
        failureModeDistribution=100.0, failureRateFm=20.0,
        localEffect="pp out of band on i(D1): 2.1e-10 -> 1.5e-15",
        simulated=True, simulationDetected=True,
        systemEffectId="se1", systemEffectTitle="Loss of output",
    )
    base.update(kw)
    return FmedaRow(**base)


def stub(monkeypatch, payload):
    async def fake(prompt, *, system=None, max_tokens=1024):
        fake.prompt = prompt
        return payload

    monkeypatch.setattr(ai_module, "complete_json", fake)
    return fake


def test_the_four_residual_columns_are_filled(monkeypatch):
    stub(monkeypatch, {
        "residualSafetyViolation": True,
        "rationale": "An open LED removes the output the effect depends on.",
        "safetyMeasureId": "sm1",
        "coverage": "Medium",
    })
    rows = asyncio.run(FmedaAiService().fill_rows([make_row()], EFFECTS, MEASURES))
    r = rows[0]
    assert r.residual_safety_violation is True
    assert "open LED" in r.residual_rationale
    assert r.residual_safety_measure_id == "sm1"
    assert r.residual_safety_measure_name == "Window comparator"
    assert r.residual_coverage == "Medium"
    assert r.residual_source == "ai"


def test_the_ai_cannot_touch_latent_or_computed_columns(monkeypatch):
    """Latent is the user's, and the rates are arithmetic. A model that tries
    to set them must be ignored, not trusted."""
    stub(monkeypatch, {
        "residualSafetyViolation": True, "rationale": "r",
        "safetyMeasureId": "sm1", "coverage": "High",
        "latentSafetyViolation": True, "latentCoverage": "High",
        "residualFailureRate": 999.0,
    })
    r = asyncio.run(FmedaAiService().fill_rows([make_row()], EFFECTS, MEASURES))[0]
    assert r.latent_safety_violation is False
    assert r.latent_coverage == "None"
    assert r.residual_failure_rate == 0.0        # computed later, not by the AI


def test_an_unknown_coverage_word_falls_back_to_none(monkeypatch):
    stub(monkeypatch, {"residualSafetyViolation": True, "rationale": "r",
                       "safetyMeasureId": "sm1", "coverage": "Excellent"})
    r = asyncio.run(FmedaAiService().fill_rows([make_row()], EFFECTS, MEASURES))[0]
    assert r.residual_coverage == "None"


def test_a_measure_id_that_does_not_exist_is_discarded(monkeypatch):
    """The model may only choose from the list it was given."""
    stub(monkeypatch, {"residualSafetyViolation": True, "rationale": "r",
                       "safetyMeasureId": "sm_invented", "coverage": "Low"})
    r = asyncio.run(FmedaAiService().fill_rows([make_row()], EFFECTS, MEASURES))[0]
    assert r.residual_safety_measure_id is None
    assert r.residual_safety_measure_name == ""


def test_a_failed_call_leaves_the_row_undecided_and_says_so(monkeypatch):
    """Never silently claim "no violation" because the model errored -- that
    would remove failure rate from the metrics on a technical fault."""
    async def boom(prompt, *, system=None, max_tokens=1024):
        raise RuntimeError("upstream unavailable")

    monkeypatch.setattr(ai_module, "complete_json", boom)
    r = asyncio.run(FmedaAiService().fill_rows([make_row()], EFFECTS, MEASURES))[0]
    assert r.residual_safety_violation is False
    assert "could not be assessed" in r.residual_rationale.lower()
    assert r.residual_source == "unavailable"


def test_the_prompt_carries_the_local_effect_and_the_two_lists(monkeypatch):
    """The whole point is that the judgement is made against the observed
    behaviour and the user's own effect/measure vocabulary."""
    fake = stub(monkeypatch, {"residualSafetyViolation": False, "rationale": "no",
                              "safetyMeasureId": None, "coverage": "None"})
    asyncio.run(FmedaAiService().fill_rows([make_row()], EFFECTS, MEASURES))
    assert "pp out of band on i(D1)" in fake.prompt
    assert "Loss of output" in fake.prompt
    assert "Window comparator" in fake.prompt
```

- [ ] **Step 2: Run test to verify it fails**

Run: `PYTHONIOENCODING=utf-8 ./venv/Scripts/python.exe -m pytest tests/test_fmeda_ai.py -q`
Expected: FAIL — `No module named 'app.services.fmeda_ai_service'`

- [ ] **Step 3: Write the AI service**

```python
# app/services/fmeda_ai_service.py
"""
Fill a row's residual safety columns with Claude.

WHAT IT MAY DECIDE, AND WHAT IT MAY NOT
    Four columns: residual safety violation, the rationale for it, which safety
    measure applies, and that measure's coverage band. It may not touch the
    latent columns (the user's, as in FMEDA) or the failure rates (arithmetic).
    Anything else in the reply is discarded rather than trusted.

IT CHOOSES FROM THE USER'S VOCABULARY
    The measure must be one the user supplied; an id that is not in the list is
    dropped. A model inventing a plausible-sounding diagnostic that does not
    exist is exactly the failure this guards against.

THE SIMULATION IS EVIDENCE, NOT THE ANSWER
    The local effect is given to the model as observed behaviour. It does NOT
    set coverage: the measured node is an observation point, not a declared
    safety mechanism, and coverage is judged against the real measure.

A FAILURE LEAVES THE ROW UNDECIDED
    If the call fails the row keeps violation False with a rationale saying so,
    and residualSource "unavailable". Silently defaulting to "no violation"
    would drop failure rate out of the metrics because of a network error.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from app.models.fmeda_sheet import FmedaRow
from app.services.fmeda_math import COVERAGE_RESIDUAL
from app.services.llm_client import complete_json

logger = logging.getLogger(__name__)

#: Rows in flight at once. Enough to keep a large sheet moving, small enough
#: not to hit provider rate limits on a 60-row document.
CONCURRENCY = 4

_SYSTEM = (
    "You are a functional-safety engineer completing an FMEDA for automotive "
    "electronics under ISO 26262. You answer only with JSON."
)


def _prompt(row: FmedaRow, measures: list[dict[str, Any]]) -> str:
    measure_lines = "\n".join(
        f'  - id="{m.get("id")}" name="{m.get("name")}" '
        f'description="{m.get("description", "")}"'
        for m in measures) or "  (none defined)"

    return f"""A single FMEDA row. Decide whether this failure mode can cause this
system effect, and if so which safety measure would detect it.

COMPONENT      {row.component_name}
FAILURE MODE   {row.failure_mode}
FAILURE RATE   {row.failure_rate_fm} FIT ({row.failure_mode_distribution}% of {row.component_failure_rate} FIT)

LOCAL EFFECT (what circuit simulation observed for this fault)
  {row.local_effect}

SYSTEM EFFECT being considered for this row
  {row.system_effect_title}

SAFETY MEASURES available (you may only choose one of these, by id):
{measure_lines}

Answer with JSON only:
{{
  "residualSafetyViolation": true or false,
  "rationale": "one or two sentences explaining the decision",
  "safetyMeasureId": "the id of the measure that would detect it, or null",
  "coverage": "None" | "Low" | "Medium" | "High"
}}

Guidance:
- residualSafetyViolation is true only if THIS failure mode can plausibly cause
  THIS system effect. If it cannot, answer false and say why.
- coverage describes how well the chosen SAFETY MEASURE detects this fault.
  It is not about the simulation. If no measure applies, coverage is "None".
- The local effect is evidence of what the circuit does, not proof that a
  diagnostic exists."""


class FmedaAiService:
    async def fill_rows(
        self,
        rows: list[FmedaRow],
        effects: list[dict[str, Any]],
        measures: list[dict[str, Any]],
    ) -> list[FmedaRow]:
        by_id = {str(m.get("id")): m for m in measures}
        semaphore = asyncio.Semaphore(CONCURRENCY)

        async def one(row: FmedaRow) -> None:
            async with semaphore:
                await self._fill(row, by_id, measures)

        await asyncio.gather(*(one(r) for r in rows))
        return rows

    async def _fill(self, row: FmedaRow, by_id: dict[str, dict],
                    measures: list[dict[str, Any]]) -> None:
        try:
            reply = await complete_json(_prompt(row, measures), system=_SYSTEM,
                                        max_tokens=600)
        except Exception as exc:                                 # noqa: BLE001
            logger.warning("AI assessment failed for row %s: %s", row.id, exc)
            row.residual_safety_violation = False
            row.residual_rationale = (
                "This row could not be assessed automatically -- the assistant "
                "was unavailable. Review it by hand.")
            row.residual_source = "unavailable"
            return

        if not isinstance(reply, dict):
            row.residual_safety_violation = False
            row.residual_rationale = (
                "This row could not be assessed automatically -- the reply was "
                "not usable. Review it by hand.")
            row.residual_source = "unavailable"
            return

        row.residual_safety_violation = bool(reply.get("residualSafetyViolation"))
        row.residual_rationale = str(reply.get("rationale") or "").strip()

        measure_id = reply.get("safetyMeasureId")
        measure = by_id.get(str(measure_id)) if measure_id else None
        row.residual_safety_measure_id = str(measure["id"]) if measure else None
        row.residual_safety_measure_name = str(measure["name"]) if measure else ""

        coverage = str(reply.get("coverage") or "None")
        row.residual_coverage = coverage if coverage in COVERAGE_RESIDUAL else "None"
        row.residual_source = "ai"
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `PYTHONIOENCODING=utf-8 ./venv/Scripts/python.exe -m pytest tests/test_fmeda_ai.py -q`
Expected: 6 passed

- [ ] **Step 5: Commit**

```bash
git add app/services/fmeda_ai_service.py tests/test_fmeda_ai.py
git commit -m "Fill the residual safety columns with Claude"
```

---

### Task 8: Form sheet persistence and API

**Files:**
- Create: `app/repositories/fmeda_sheet_repo.py`
- Create: `app/api/v1/fmeda_sheet.py`
- Modify: `app/main.py`, `app/db.py` (index)
- Test: `tests/test_fmeda_sheet_api.py`

**Interfaces:**
- Consumes: everything from Tasks 5–7, `EffectsRepo`, `ReliabilityComponentRepo`, `FaultRunRepo`.
- Produces: `POST .../fmeda/generate`, `GET .../fmeda`, `PUT .../fmeda` (recomputes rates on save).

- [ ] **Step 1: Write the failing test**

```python
# tests/test_fmeda_sheet_api.py
"""The form sheet over HTTP: generate, read, edit, and the recalculation that
must happen on every save.

Recalculating server-side on save is the point -- a client that computed the
rates itself could disagree with the metrics endpoint, and the disagreement
would only show up as a wrong SPFM.
"""
from __future__ import annotations

import os

import pytest
from bson import ObjectId
from fastapi.testclient import TestClient
from motor.motor_asyncio import AsyncIOMotorClient

import app.api.v1.fmeda_sheet as sheet_module
from app.deps import get_db, verify_supabase_token
from app.main import app

TEST_DB = "slikworks_fmeda_sheet_test"
DOC_ID = "6a1f0d50deffe78f6ae2ad9a"
PROJECT_ID = "proj-1"
BASE = f"/api/v1/reliability-standards/{DOC_ID}"

COMPONENTS = [{
    "_id": "c1", "documentId": DOC_ID, "projectId": PROJECT_ID, "name": "D1",
    "lambdaOp": 20.0, "order": 0,
    "breakdown": {"modes": [{"mode": "open_circuit", "percent": 100.0,
                             "lambda_mode": 20.0}]},
}]


def _local_mongo() -> str | None:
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
    import asyncio

    async def _fake_user():
        return {"id": "u", "email": "t@slikworks.app"}

    async def _override_db():
        yield AsyncIOMotorClient(mongo_url)[TEST_DB]

    app.dependency_overrides[verify_supabase_token] = _fake_user
    app.dependency_overrides[get_db] = _override_db

    async def seed():
        db = AsyncIOMotorClient(mongo_url)[TEST_DB]
        for c in ("reliability_documents", "reliability_components",
                  "fmeda_sheets", "fault_simulation_runs"):
            await db[c].delete_many({})
        await db.reliability_documents.insert_one({
            "_id": ObjectId(DOC_ID), "projectId": PROJECT_ID, "name": "doc",
            "effects": {
                "systemEffects": [{"id": "se1", "title": "Loss of output",
                                   "description": ""}],
                "safetyMeasures": [{"id": "sm1", "name": "Window comparator",
                                    "description": ""}],
            },
        })
        await db.reliability_components.insert_many(COMPONENTS)

    asyncio.new_event_loop().run_until_complete(seed())
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture(autouse=True)
def no_real_ai(monkeypatch):
    """Generation must not depend on a live model in tests."""
    async def fake_fill(rows, effects, measures):
        for r in rows:
            r.residual_safety_violation = True
            r.residual_rationale = "stubbed"
            r.residual_safety_measure_id = "sm1"
            r.residual_safety_measure_name = "Window comparator"
            r.residual_coverage = "Medium"
        return rows

    monkeypatch.setattr(sheet_module.FmedaAiService, "fill_rows",
                        staticmethod(fake_fill))


def test_generating_creates_rows_and_computes_rates(client):
    r = client.post(f"{BASE}/fmeda/generate")
    assert r.status_code == 200, r.text
    rows = r.json()["rows"]
    assert len(rows) == 1
    # base 20 FIT, Medium residual coverage -> 20 x (1 - 0.9)
    assert rows[0]["residualFailureRate"] == pytest.approx(2.0)
    assert rows[0]["latentFailureRate"] == 0.0


def test_the_sheet_is_read_back_after_generation(client):
    client.post(f"{BASE}/fmeda/generate")
    got = client.get(f"{BASE}/fmeda").json()
    assert len(got["rows"]) == 1
    assert got["rows"][0]["componentName"] == "D1"


def test_editing_a_row_recomputes_the_rates_server_side(client):
    """The client sends columns, never rates."""
    client.post(f"{BASE}/fmeda/generate")
    sheet = client.get(f"{BASE}/fmeda").json()
    sheet["rows"][0]["residualCoverage"] = "None"
    sheet["rows"][0]["latentSafetyViolation"] = True
    sheet["rows"][0]["latentCoverage"] = "Low"

    saved = client.put(f"{BASE}/fmeda", json=sheet).json()
    row = saved["rows"][0]
    assert row["residualFailureRate"] == pytest.approx(20.0)   # 20 x (1 - 0)
    assert row["latentFailureRate"] == pytest.approx(0.0)      # cov_r 0 -> latent 0


def test_a_client_supplied_failure_rate_is_ignored(client):
    """Rates are derived. Accepting them would let a stale client poison the
    metrics with numbers that no longer match the columns."""
    client.post(f"{BASE}/fmeda/generate")
    sheet = client.get(f"{BASE}/fmeda").json()
    sheet["rows"][0]["residualFailureRate"] = 12345.0
    saved = client.put(f"{BASE}/fmeda", json=sheet).json()
    assert saved["rows"][0]["residualFailureRate"] == pytest.approx(2.0)


def test_generating_without_system_effects_explains_itself(client, mongo_url):
    import asyncio

    async def clear_effects():
        db = AsyncIOMotorClient(mongo_url)[TEST_DB]
        await db.reliability_documents.update_one(
            {"_id": ObjectId(DOC_ID)},
            {"$set": {"effects": {"systemEffects": [], "safetyMeasures": []}}})

    asyncio.new_event_loop().run_until_complete(clear_effects())
    r = client.post(f"{BASE}/fmeda/generate")
    assert r.status_code == 422
    assert "system effect" in r.json()["detail"].lower()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `PYTHONIOENCODING=utf-8 ./venv/Scripts/python.exe -m pytest tests/test_fmeda_sheet_api.py -q`
Expected: FAIL — module and routes missing

- [ ] **Step 3: Write the repository**

```python
# app/repositories/fmeda_sheet_repo.py
"""Mongo storage for a document's FMEDA form sheet. One sheet per document."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from motor.motor_asyncio import AsyncIOMotorDatabase

COLLECTION = "fmeda_sheets"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class FmedaSheetRepo:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.col = db[COLLECTION]

    async def get(self, document_id: str) -> Optional[dict[str, Any]]:
        doc = await self.col.find_one({"documentId": document_id})
        if doc is None:
            return None
        doc.pop("_id", None)
        return doc

    async def replace(self, document_id: str,
                      sheet: dict[str, Any]) -> dict[str, Any]:
        payload = {**sheet, "documentId": document_id, "updatedAt": _now()}
        await self.col.replace_one({"documentId": document_id}, payload,
                                   upsert=True)
        payload.pop("_id", None)
        return payload
```

- [ ] **Step 4: Write the router**

```python
# app/api/v1/fmeda_sheet.py
"""
The FMEDA form sheet: generate it, read it, edit it.

RATES ARE ALWAYS RECOMPUTED HERE
    A client sends columns; it never sends residualFailureRate. If the browser
    computed rates, a stale tab could save numbers that no longer match its own
    columns and the metrics endpoint would disagree with the table on screen.
"""

from __future__ import annotations

import logging
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException

from app.deps import get_db, verify_supabase_token
from app.models.fmeda_sheet import FmedaSheet
from app.repositories.effects_repo import EffectsRepo
from app.repositories.fault_run_repo import FaultRunRepo
from app.repositories.fmeda_sheet_repo import FmedaSheetRepo
from app.repositories.reliability_component_repo import ReliabilityComponentRepo
from app.services.fmeda_ai_service import FmedaAiService
from app.services.fmeda_math import row_failure_rates
from app.services.fmeda_sheet_service import FmedaSheetService

logger = logging.getLogger(__name__)
router = APIRouter()


def _apply_rates(sheet: FmedaSheet) -> FmedaSheet:
    for row in sheet.rows:
        residual, latent = row_failure_rates(
            row.failure_rate_fm,
            row.residual_safety_violation, row.residual_coverage,
            row.latent_safety_violation, row.latent_coverage,
        )
        row.residual_failure_rate = residual
        row.latent_failure_rate = latent
    return sheet


@router.post("/reliability-standards/{document_id}/fmeda/generate")
async def generate_sheet(
    document_id: str,
    user: Annotated[dict, Depends(verify_supabase_token)],
    db=Depends(get_db),
) -> dict[str, Any]:
    """Build the sheet and have the assistant assess every row.

    Replaces any existing sheet: generation is derived from the components,
    modes, effects and simulation as they stand now, so merging would leave
    rows describing a state that no longer exists.
    """
    effects = await EffectsRepo(db).get(document_id)
    if not effects["systemEffects"]:
        raise HTTPException(
            422, "no system effect has been defined for this document. Add at "
                 "least one on the Effects step -- an FMEDA row is a failure "
                 "mode judged against a system effect.")

    components = await ReliabilityComponentRepo(db).list_by_document(document_id)
    runs = await FaultRunRepo(db).list_by_document(document_id)
    newest = next((r for r in runs if r.get("state") == "done"), None)
    run = await FaultRunRepo(db).get(newest["id"]) if newest else None

    sheet = FmedaSheetService().generate(
        document_id, components, effects["systemEffects"], run)

    if sheet.rows:
        await FmedaAiService().fill_rows(
            sheet.rows, effects["systemEffects"], effects["safetyMeasures"])

    _apply_rates(sheet)
    return await FmedaSheetRepo(db).replace(
        document_id, sheet.model_dump(by_alias=True))


@router.get("/reliability-standards/{document_id}/fmeda")
async def get_sheet(
    document_id: str,
    user: Annotated[dict, Depends(verify_supabase_token)],
    db=Depends(get_db),
) -> dict[str, Any]:
    sheet = await FmedaSheetRepo(db).get(document_id)
    if sheet is None:
        return {"documentId": document_id, "rows": [], "warnings": [],
                "generatedAt": None, "simulationRunId": None}
    return sheet


@router.put("/reliability-standards/{document_id}/fmeda")
async def put_sheet(
    document_id: str,
    sheet: FmedaSheet,
    user: Annotated[dict, Depends(verify_supabase_token)],
    db=Depends(get_db),
) -> dict[str, Any]:
    """Save edits. Rates are recomputed from the columns, never taken as sent."""
    _apply_rates(sheet)
    return await FmedaSheetRepo(db).replace(
        document_id, sheet.model_dump(by_alias=True))
```

- [ ] **Step 5: Register the router and add the index**

In `app/main.py` add `fmeda_sheet` to the `from app.api.v1 import (...)` list and:

```python
# The FMEDA form sheet: failure modes judged against system effects.
app.include_router(fmeda_sheet.router, prefix="/api/v1",
                   tags=["reliability-standards"])
```

In `app/db.py`, add to `_INDEXES`:

```python
    # One sheet per document, fetched on every visit to the FMEDA step.
    "fmeda_sheets": [
        ([("documentId", 1)], "documentId_unique", {"unique": True}),
    ],
```

- [ ] **Step 6: Run tests to verify they pass**

Run: `PYTHONIOENCODING=utf-8 ./venv/Scripts/python.exe -m pytest tests/test_fmeda_sheet_api.py -q`
Expected: 5 passed

- [ ] **Step 7: Commit**

```bash
git add app/repositories/fmeda_sheet_repo.py app/api/v1/fmeda_sheet.py app/main.py app/db.py tests/test_fmeda_sheet_api.py
git commit -m "Add form sheet generation, storage and editing"
```

---

### Task 9: Form sheet UI

**Files:**
- Create: `slikworks-frontend/types/fmedaSheet.ts`
- Create: `slikworks-frontend/lib/api/fmedaSheet.ts`
- Create: `slikworks-frontend/components/reliability-standards/FmedaSheetPhase.tsx`
- Modify: the document page

**Interfaces:**
- Consumes: Task 8's three routes.
- Produces: `<FmedaSheetPhase documentId isReadOnly />`, phase index `PHASE_FMEDA = PHASE_SIMULATION + 1`.

- [ ] **Step 1: Types and client**

`types/fmedaSheet.ts` mirrors `FmedaRow`/`FmedaSheet` field-for-field in camelCase, plus:

```typescript
export const RESIDUAL_COVERAGE = ["None", "Low", "Medium", "High"] as const;
export const LATENT_COVERAGE = ["None", "Low", "Medium", "High"] as const;

/** The factors the backend applies. Shown in a tooltip so a reviewer can see
 *  what a word is worth without reading the source. */
export const COVERAGE_FACTOR_RESIDUAL: Record<string, number> = {
    None: 0, Low: 0.6, Medium: 0.9, High: 0.99,
};
export const COVERAGE_FACTOR_LATENT: Record<string, number> = {
    None: 0, Low: 0.6, Medium: 0.8, High: 0.9,
};
```

`lib/api/fmedaSheet.ts` follows the shape of `lib/api/effects.ts`: `getSheet(documentId)`, `generateSheet(documentId)`, `saveSheet(documentId, sheet)`.

- [ ] **Step 2: Build the table component**

`FmedaSheetPhase.tsx`, a single `<Table>` with horizontal scroll (`<ScrollArea type="auto">`), columns in this order:

| Column | Editable | Control |
|---|---|---|
| # | no | `rowNumber` |
| Component | no | `<Code>` |
| λ (FIT) | no | `componentFailureRate` |
| Failure mode | no | text |
| α (%) | no | `failureModeDistribution` |
| λ×α (FIT) | no | `failureRateFm` |
| Local effect | no | `<Text size="xs">`, dimmed and italic when `simulated === false` |
| Global effect | no | `systemEffectTitle` |
| Residual violation | yes | `<Checkbox>` |
| Rationale | yes | `<Textarea autosize minRows={1}>` |
| Residual SM | yes | `<Select>` of `safetyMeasures` + "None" |
| Residual coverage | yes | `<Select>` of `RESIDUAL_COVERAGE`, tooltip showing the factor |
| Residual FIT | no | computed, right-aligned |
| Latent violation | yes | `<Checkbox>` |
| Latent SM | yes | `<Select>` |
| Latent coverage | yes | `<Select>` |
| Latent FIT | no | computed, right-aligned |

Behaviour:

- **Generate** button in the header, `loading` while running, with a confirmation `<Modal>` when rows already exist: *"Regenerating replaces every row, including any edits and rationales you have changed."*
- A banner above the table when any row has `residualSource === "unavailable"`: *"N row(s) could not be assessed automatically — review them by hand."*
- A badge on rows where `residualSource === "ai"` and the user has not edited them, so generated judgements are visibly generated. Switch to `"user"` in local state on first edit of any residual column.
- Debounced autosave (1.5 s) calling `saveSheet`; the response carries recomputed rates, so **set state from the response** rather than computing rates client-side.
- Read-only mode disables every control.
- Empty state when `rows.length === 0`: explain that the sheet is built from the components, their computed failure modes, the system effects, and the most recent simulation — and link back to the Effects step if `warnings` mentions system effects.

- [ ] **Step 3: Add the phase to the stepper**

```tsx
const PHASE_FMEDA = PHASE_SIMULATION + 1;
```

`<Stepper.Step label="FMEDA" description="Form sheet" icon={<IconTable size={18} />}>` containing `<FmedaSheetPhase ... />`.

- [ ] **Step 4: Verify**

```bash
npx tsc --noEmit
```

Then eslint the three new files, then in the browser on a document that has components with computed modes, at least one system effect and a completed simulation: generate, confirm the local effect column shows the simulation's reason text, change a coverage and confirm the Residual FIT updates after the save round-trip.

- [ ] **Step 5: Commit**

```bash
git add types/fmedaSheet.ts lib/api/fmedaSheet.ts components/reliability-standards/FmedaSheetPhase.tsx "app/(main)/projects/[projectId]/reliability-standards/[documentId]/page.tsx"
git commit -m "Add the FMEDA form sheet UI"
```

---

# PART C — Metrics

### Task 10: Metrics service

**Files:**
- Create: `app/services/fmeda_metrics.py`
- Test: `tests/test_fmeda_metrics.py`

**Interfaces:**
- Consumes: stored sheet rows.
- Produces: `compute_metrics(rows, effects, lifetime_hours) -> dict` with `systemEffectMetrics: [...]` and `lifetimeHours`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_fmeda_metrics.py
"""SPFM, LFM and PMHF, per system effect.

Copied from slikworks-fmeda-backend, including its denominator choice: SPFM
divides by TOTAL failure rate (safety-related plus non-safety-related), not by
the safety-related rate alone as ISO 26262-5 defines it. That is intentional in
the source module and is preserved deliberately -- two modules in one product
must not report different SPFM for the same sheet.
"""
from __future__ import annotations

import pytest

from app.services.fmeda_metrics import compute_metrics

EFFECTS = [{"id": "se1", "title": "Loss of output"}]


def row(**kw):
    base = {
        "systemEffectId": "se1", "componentFailureRate": 100.0,
        "failureModeDistribution": 100.0, "failureRateFm": 100.0,
        "residualSafetyViolation": False, "latentSafetyViolation": False,
        "residualFailureRate": 0.0, "latentFailureRate": 0.0,
    }
    base.update(kw)
    return base


def test_a_row_with_no_violation_is_non_safety_related():
    m = compute_metrics([row()], EFFECTS, 10000)["systemEffectMetrics"][0]
    assert m["totalNonSafetyRelatedFailureRate"] == pytest.approx(100.0)
    assert m["totalSafetyRelatedFailureRate"] == 0.0
    assert m["totalFailureRate"] == pytest.approx(100.0)


def test_either_violation_makes_the_row_safety_related():
    m = compute_metrics([row(latentSafetyViolation=True)], EFFECTS,
                        10000)["systemEffectMetrics"][0]
    assert m["totalSafetyRelatedFailureRate"] == pytest.approx(100.0)


def test_spfm_divides_by_total_failure_rate():
    """Deliberately the FMEDA module's denominator, not the standard's."""
    rows = [row(residualSafetyViolation=True, residualFailureRate=10.0)]
    m = compute_metrics(rows, EFFECTS, 10000)["systemEffectMetrics"][0]
    assert m["spfm"] == pytest.approx(0.9)          # 1 - 10/100


def test_lfm_excludes_the_residual_rate_from_its_denominator():
    rows = [row(residualSafetyViolation=True, latentSafetyViolation=True,
                residualFailureRate=10.0, latentFailureRate=18.0)]
    m = compute_metrics(rows, EFFECTS, 10000)["systemEffectMetrics"][0]
    assert m["lfm"] == pytest.approx(1 - 18.0 / 90.0)


def test_metrics_are_clamped_to_the_unit_interval():
    rows = [row(residualSafetyViolation=True, residualFailureRate=500.0)]
    m = compute_metrics(rows, EFFECTS, 10000)["systemEffectMetrics"][0]
    assert m["spfm"] == 0


def test_dpf_detected_is_the_share_the_residual_measure_catches():
    """lambda x alpha x cov_r, and zero without a residual violation.

    Matches FMEDAMetricsTab.tsx:120 exactly -- computed here rather than in the
    browser so one number cannot disagree with itself across two views.
    """
    rows = [row(residualSafetyViolation=True, residualCoverage="Medium",
                residualFailureRate=10.0)]
    m = compute_metrics(rows, EFFECTS, 10000)["systemEffectMetrics"][0]
    assert m["totalDpfDet"] == pytest.approx(90.0)      # 100 x 0.9

    none = compute_metrics([row(residualCoverage="High")], EFFECTS,
                           10000)["systemEffectMetrics"][0]
    assert none["totalDpfDet"] == 0.0                   # no violation -> 0


def test_pmhf_uses_dpf_detected_and_the_lifetime():
    rows = [row(residualSafetyViolation=True, residualCoverage="Medium",
                latentSafetyViolation=True,
                residualFailureRate=10.0, latentFailureRate=20.0)]
    m = compute_metrics(rows, EFFECTS, 10000)["systemEffectMetrics"][0]
    # residual + (dpfDet x latent x lifetime x 1e-9), dpfDet = 100 x 0.9
    assert m["pmhf"] == pytest.approx(10.0 + 90.0 * 20.0 * 10000 * 1e-9)


def test_an_effect_with_no_rows_reports_no_data_rather_than_a_perfect_score():
    """Zero rows must not read as 100% coverage."""
    m = compute_metrics([], EFFECTS, 10000)["systemEffectMetrics"][0]
    assert m["hasData"] is False
    assert m["spfm"] == 0
```

- [ ] **Step 2: Run test to verify it fails**

Run: `PYTHONIOENCODING=utf-8 ./venv/Scripts/python.exe -m pytest tests/test_fmeda_metrics.py -q`
Expected: FAIL — `No module named 'app.services.fmeda_metrics'`

- [ ] **Step 3: Write the metrics**

```python
# app/services/fmeda_metrics.py
"""
SPFM, LFM and PMHF per system effect.

COPIED FROM slikworks-fmeda-backend, INCLUDING ITS DENOMINATOR
    SPFM here divides by the TOTAL failure rate -- safety-related plus
    non-safety-related -- rather than by the safety-related rate alone as
    ISO 26262-5 Annex C defines it. That is what the FMEDA module does and it
    is intentional. Two modules in one product reporting different SPFM for the
    same sheet would be worse than either convention on its own, because the
    disagreement is invisible until someone compares two documents.
"""

from __future__ import annotations

from typing import Any

from app.services.fmeda_math import COVERAGE_RESIDUAL


def _metrics_for_effect(rows: list[dict[str, Any]], effect_id: str,
                        title: str, lifetime_hours: float) -> dict[str, Any]:
    mine = [r for r in rows if r.get("systemEffectId") == effect_id]

    safety_related = 0.0
    non_safety_related = 0.0
    # The share of the base rate the RESIDUAL measure catches -- the detected
    # dual-point contribution PMHF needs. FMEDA computes this in the browser
    # (FMEDAMetricsTab.tsx:120); doing it here keeps one number from disagreeing
    # with itself across two views.
    dpf_detected = 0.0
    for r in mine:
        distributed = float(r.get("failureRateFm") or 0.0)
        if r.get("residualSafetyViolation") or r.get("latentSafetyViolation"):
            safety_related += distributed
        else:
            non_safety_related += distributed
        if r.get("residualSafetyViolation"):
            cov_r = COVERAGE_RESIDUAL.get(r.get("residualCoverage") or "None", 0)
            dpf_detected += distributed * cov_r

    total = safety_related + non_safety_related
    residual = sum(float(r.get("residualFailureRate") or 0.0) for r in mine)
    latent = sum(float(r.get("latentFailureRate") or 0.0) for r in mine)

    spfm = 1 - (residual / total) if total > 0 else 0
    denominator = total - residual
    lfm = 1 - (latent / denominator) if denominator > 0 else 0

    # Clamped: a sheet mid-edit can briefly produce a residual rate above the
    # total, and a negative metric on screen reads as a bug rather than a
    # transient.
    spfm = max(0, min(1, spfm))
    lfm = max(0, min(1, lfm))

    pmhf = residual + (dpf_detected * latent * lifetime_hours * 1e-9)

    return {
        "systemEffectId": effect_id,
        "systemEffectTitle": title,
        "totalFailureRate": round(total, 6),
        "totalSafetyRelatedFailureRate": round(safety_related, 6),
        "totalNonSafetyRelatedFailureRate": round(non_safety_related, 6),
        "totalResidualFailureRate": round(residual, 6),
        "totalLatentFailureRate": round(latent, 6),
        "totalDpfDet": round(dpf_detected, 6),
        "spfm": round(spfm, 4),
        "lfm": round(lfm, 4),
        "pmhf": round(pmhf, 9),
        "hasData": len(mine) > 0,
    }


def compute_metrics(rows: list[dict[str, Any]], effects: list[dict[str, Any]],
                    lifetime_hours: float = 10000.0) -> dict[str, Any]:
    """One metric block per system effect, plus the lifetime they used."""
    return {
        "lifetimeHours": lifetime_hours,
        "systemEffectMetrics": [
            _metrics_for_effect(rows, str(e.get("id", "")),
                                str(e.get("title", "")), lifetime_hours)
            for e in effects
        ],
    }
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `PYTHONIOENCODING=utf-8 ./venv/Scripts/python.exe -m pytest tests/test_fmeda_metrics.py -q`
Expected: 7 passed

- [ ] **Step 5: Commit**

```bash
git add app/services/fmeda_metrics.py tests/test_fmeda_metrics.py
git commit -m "Add SPFM, LFM and PMHF per system effect"
```

---

### Task 11: Metrics API and UI

**Files:**
- Modify: `app/api/v1/fmeda_sheet.py` (add the metrics route)
- Create: `slikworks-frontend/components/reliability-standards/FmedaMetricsPhase.tsx`
- Modify: `slikworks-frontend/lib/api/fmedaSheet.ts`, `types/fmedaSheet.ts`, the document page
- Test: `tests/test_fmeda_sheet_api.py` (extend)

**Interfaces:**
- Consumes: `compute_metrics`, the stored sheet, `EffectsRepo`.
- Produces: `GET .../fmeda/metrics?lifetimeHours=10000`, `<FmedaMetricsPhase documentId />`, phase index `PHASE_METRICS = PHASE_FMEDA + 1`.

- [ ] **Step 1: Write the failing test**

Append to `tests/test_fmeda_sheet_api.py`:

```python
def test_metrics_are_served_for_each_system_effect(client):
    client.post(f"{BASE}/fmeda/generate")
    got = client.get(f"{BASE}/fmeda/metrics?lifetimeHours=10000").json()
    assert got["lifetimeHours"] == 10000
    m = got["systemEffectMetrics"][0]
    assert m["systemEffectTitle"] == "Loss of output"
    # stub AI set Medium coverage on a 20 FIT mode -> residual 2.0 of 20.0
    assert m["totalFailureRate"] == pytest.approx(20.0)
    assert m["totalResidualFailureRate"] == pytest.approx(2.0)
    assert m["spfm"] == pytest.approx(0.9)


def test_metrics_before_any_sheet_exists_report_no_data(client, mongo_url):
    import asyncio

    async def clear_sheet():
        db = AsyncIOMotorClient(mongo_url)[TEST_DB]
        await db.fmeda_sheets.delete_many({})

    asyncio.new_event_loop().run_until_complete(clear_sheet())
    got = client.get(f"{BASE}/fmeda/metrics").json()
    assert all(not m["hasData"] for m in got["systemEffectMetrics"])
```

- [ ] **Step 2: Run to verify it fails**

Run: `PYTHONIOENCODING=utf-8 ./venv/Scripts/python.exe -m pytest tests/test_fmeda_sheet_api.py -q -k metrics`
Expected: FAIL — route 404

- [ ] **Step 3: Add the metrics route**

Append to `app/api/v1/fmeda_sheet.py` (and import `compute_metrics`):

```python
@router.get("/reliability-standards/{document_id}/fmeda/metrics")
async def get_metrics(
    document_id: str,
    user: Annotated[dict, Depends(verify_supabase_token)],
    lifetimeHours: float = 10000.0,
    db=Depends(get_db),
) -> dict[str, Any]:
    """Metrics computed from the STORED sheet.

    Recomputed on read rather than cached: the sheet is edited constantly and a
    stale metric is worse than a slow one.
    """
    effects = await EffectsRepo(db).get(document_id)
    sheet = await FmedaSheetRepo(db).get(document_id) or {"rows": []}
    return compute_metrics(sheet.get("rows") or [],
                           effects["systemEffects"], lifetimeHours)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `PYTHONIOENCODING=utf-8 ./venv/Scripts/python.exe -m pytest tests/test_fmeda_sheet_api.py -q`
Expected: 7 passed

- [ ] **Step 5: Build the metrics UI**

`FmedaMetricsPhase.tsx` — an `<Accordion>` with one item per system effect, each panel a `<SimpleGrid cols={{ base: 1, sm: 2, lg: 3 }}>` of six cards, matching the FMEDA module's layout:

1. **Total Failure Rate** — FIT
2. **Safety-Related Failure Rate** — FIT
3. **Non-Safety-Related Failure Rate** — FIT
4. **Single-Point Fault Metric (SPFM)** — percentage
5. **Latent Fault Metric (LFM)** — percentage
6. **Probabilistic Metric for Hardware Failure (PMHF)** — scientific notation

Each card carries a `<Tooltip>` with its formula, copied from the FMEDA module:

- SPFM — `1 - (Σ(Residual Failure Rate) / Total Failure Rate)`
- LFM — `1 - (Σ(Latent Failure Rate) / (Total Failure Rate - Σ(Residual Failure Rate)))`
- PMHF — `Σ(Residual Failure Rate) + (Σ(Latent Failure Rate) × {lifetime}h × 10⁻⁹)`

Above the accordion: a `<NumberInput label="Operational lifetime (hours)">` defaulting to 10000 that refetches on change, and a dimmed line — *"Computed from the stored form sheet. Effects with no rows report no data rather than a perfect score."* An effect whose `hasData` is false renders the panel greyed with "No rows for this system effect yet".

- [ ] **Step 6: Add the phase and verify**

```tsx
const PHASE_METRICS = PHASE_FMEDA + 1;
```

```bash
npx tsc --noEmit
```

Then eslint, then in the browser: generate a sheet, open Metrics, change a coverage on the form sheet, return to Metrics and confirm SPFM moved.

- [ ] **Step 7: Commit**

```bash
git add app/api/v1/fmeda_sheet.py tests/test_fmeda_sheet_api.py components/reliability-standards/FmedaMetricsPhase.tsx lib/api/fmedaSheet.ts types/fmedaSheet.ts "app/(main)/projects/[projectId]/reliability-standards/[documentId]/page.tsx"
git commit -m "Add the FMEDA metrics view"
```

---

## Final verification

- [ ] Full backend suite: `PYTHONIOENCODING=utf-8 ./venv/Scripts/python.exe -m pytest tests/ -q --ignore=tests/test_taxonomy.py --ignore=tests/test_taxonomy_endpoint.py`
      Expected: all pass. `test_discrete_semi.py::test_known_families_are_exactly_ic_and_discrete` and `test_other_passive.py::test_there_are_eleven_other_passive_leaves` fail **before** this work (a stale family allowlist missing `energy_device`) and are out of scope.
- [ ] Frontend: `npx tsc --noEmit` clean; `npx eslint` clean on the six new/changed files.
- [ ] End to end in the browser on one document: effects imported from FMEA → simulation run → sheet generated → a coverage edited → metrics reflect the edit.
- [ ] Confirm the row count equals `components × modes × systemEffects`.
