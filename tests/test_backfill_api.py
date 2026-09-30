# tests/test_backfill_api.py
"""Feature 10, D11/D17: POST .../backfill applies a finished run's golden
operating point to a document's components over HTTP, and the PATCH
.../components/{id} endpoint sets envelope fields as source "user" -- the
ambient/R_th/θ_br, or a golden value the user corrected (fixture pattern
mirrors tests/test_failure_modes_api.py)."""
from __future__ import annotations

import os

import pytest
from bson import ObjectId
from fastapi.testclient import TestClient
from motor.motor_asyncio import AsyncIOMotorClient

from app.deps import get_db, verify_supabase_token
from app.main import app

TEST_DB = "slikworks_backfill_test"
DOC_ID = "6b2f0d50deffe78f6ae2ad9a"
PROJECT_ID = "proj-1"

R1_ID = "6b2f0d50deffe78f6ae2ad01"
C1_ID = "6b2f0d50deffe78f6ae2ad02"
U1_ID = "6b2f0d50deffe78f6ae2ad03"
K1_ID = "6b2f0d50deffe78f6ae2ad04"
SRC1_ID = "6b2f0d50deffe78f6ae2ad05"

RESISTOR = {"component_class": "resistor", "technology": "metal_film", "subtype": "standard"}
CERAMIC = {"component_class": "capacitor", "technology": "ceramic", "subtype": "standard"}
LOGIC_CMOS = {"component_class": "logic", "technology": "cmos", "subtype": "standard"}
RELAY = {"component_class": "relay", "technology": "electromechanical", "subtype": "standard"}

COMPONENTS = [
    {   # R1: resistor -- no U_op policy, but its p.avg still backfills pOp.
        "_id": ObjectId(R1_ID), "documentId": DOC_ID, "projectId": PROJECT_ID,
        "name": "R1", "order": 0, "status": "draft",
        "request": {"component": RESISTOR},
        "breakdown": None, "partData": {}, "addedModes": [], "operatingPoint": {},
        "createdAt": "2026-09-29T00:00:00+00:00", "updatedAt": "2026-09-29T00:00:00+00:00",
    },
    {   # C1: ceramic capacitor -- takes u.peak.
        "_id": ObjectId(C1_ID), "documentId": DOC_ID, "projectId": PROJECT_ID,
        "name": "C1", "order": 1, "status": "draft",
        "request": {"component": CERAMIC},
        "breakdown": None, "partData": {}, "addedModes": [], "operatingPoint": {},
        "createdAt": "2026-09-29T00:00:00+00:00", "updatedAt": "2026-09-29T00:00:00+00:00",
    },
    {   # U1: logic CMOS -- its golden probe is keyed "XU1" on the netlist.
        "_id": ObjectId(U1_ID), "documentId": DOC_ID, "projectId": PROJECT_ID,
        "name": "U1", "order": 2, "status": "draft",
        "request": {"component": LOGIC_CMOS},
        "breakdown": None, "partData": {}, "addedModes": [], "operatingPoint": {},
        "createdAt": "2026-09-29T00:00:00+00:00", "updatedAt": "2026-09-29T00:00:00+00:00",
    },
    {   # K1: a typed row with no matching probe -- reported missing.
        "_id": ObjectId(K1_ID), "documentId": DOC_ID, "projectId": PROJECT_ID,
        "name": "K1", "order": 3, "status": "draft",
        "request": {"component": RELAY},
        "breakdown": None, "partData": {}, "addedModes": [], "operatingPoint": {},
        "createdAt": "2026-09-29T00:00:00+00:00", "updatedAt": "2026-09-29T00:00:00+00:00",
    },
    {   # SRC1: an imported-analysis "source" row (request.source_kind set) --
        # not a physical part on THIS circuit, so it must never appear in
        # either `applied` or `missingFromNetlist` even though it has no
        # matching probe and even carries a `component` triple of its own.
        "_id": ObjectId(SRC1_ID), "documentId": DOC_ID, "projectId": PROJECT_ID,
        "name": "SRC1", "order": 4, "status": "draft",
        "request": {"component": RESISTOR, "source_kind": "imported_analysis"},
        "breakdown": None, "partData": {}, "addedModes": [], "operatingPoint": {},
        "createdAt": "2026-09-29T00:00:00+00:00", "updatedAt": "2026-09-29T00:00:00+00:00",
    },
]

_MONGO_URL: list[str] = []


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


async def _seed_run(db, *, op_point: dict, status: str = "ok") -> str:
    """A minimal finished fault-simulation run: only the fields backfill.py
    and apply_run actually read (opPoint/opPointStatus/documentId)."""
    doc = {
        "documentId": DOC_ID, "projectId": PROJECT_ID,
        "netlistImportId": "import-1", "settings": {}, "state": "done", "error": None,
        "goldenStatus": "ok", "goldenMeasures": {}, "goldenWarnings": [],
        "runs": [], "excluded": [], "totalLambda": 0.0, "detectedLambda": 0.0,
        "excludedLambda": 0.0, "runCount": 0, "progress": {"done": 1, "total": 1},
        "opPoint": op_point, "opPointStatus": status, "opPointWarnings": [],
        "createdAt": "2026-09-29T00:00:00+00:00", "updatedAt": "2026-09-29T00:00:00+00:00",
    }
    res = await db.fault_simulation_runs.insert_one(doc)
    return str(res.inserted_id)


@pytest.fixture(scope="module")
def client(mongo_url):
    import asyncio

    _MONGO_URL.append(mongo_url)

    async def _fake_user():
        return {"id": "u", "email": "t@slikworks.app"}

    async def _override_db():
        yield AsyncIOMotorClient(mongo_url)[TEST_DB]

    app.dependency_overrides[verify_supabase_token] = _fake_user
    app.dependency_overrides[get_db] = _override_db

    async def seed():
        db = AsyncIOMotorClient(mongo_url)[TEST_DB]
        for c in ("reliability_documents", "reliability_components", "fault_simulation_runs"):
            await db[c].delete_many({})
        await db.reliability_documents.insert_one({
            "_id": ObjectId(DOC_ID), "projectId": PROJECT_ID, "name": "doc",
            "baseNorm": "Custom", "operatingNorm": "IEC61709", "modesNorm": "IEC61709",
            "environment": "E2",
        })
        await db.reliability_components.insert_many([dict(c) for c in COMPONENTS])
        await _seed_run(db, op_point={
            "R1": {"kind": "two", "q": {"u.avg": 4.9, "p.avg": 0.02}},
            "C1": {"kind": "two", "q": {"u.peak": 12.3, "p.avg": 0.0}},
            "XU1": {"kind": "ic", "q": {"supply.avg": 5.0}},
        })

    asyncio.new_event_loop().run_until_complete(seed())
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _get(component_id: str) -> dict:
    """Read a component straight from Mongo, bypassing the API."""
    import pymongo

    return pymongo.MongoClient(_MONGO_URL[0])[TEST_DB].reliability_components.find_one(
        {"_id": ObjectId(component_id)})


def test_bom_u1_matches_card_xu1_and_missing_rows_are_listed(client):
    r = client.post(f"/api/v1/reliability-standards/{DOC_ID}/backfill", json={})
    assert r.status_code == 200, r.text
    body = r.json()
    assert sorted(body["applied"]) == ["C1", "R1", "U1"]
    assert body["missingFromNetlist"] == ["K1"]
    # SRC1 (request.source_kind set) is a "source" row, not a physical part
    # on this circuit -- it must be excluded from BOTH lists even though it
    # has no matching probe.
    assert "SRC1" not in body["applied"]
    assert "SRC1" not in body["missingFromNetlist"]

    u1 = _get(U1_ID)
    assert u1["operatingPoint"]["uOp"]["value"] == 5.0
    assert u1["operatingPoint"]["uOp"]["source"] == "golden"


def test_a_user_field_survives_a_rerun_and_golden_fields_refresh(client):
    # C1's uOp becomes a USER value.
    r = client.patch(f"/api/v1/components/{C1_ID}", json={"operatingPoint": {"uOp": {"value": 10}}})
    assert r.status_code == 200, r.text
    assert r.json()["operatingPoint"]["uOp"]["source"] == "user"

    db = AsyncIOMotorClient(_MONGO_URL[0])
    import asyncio

    run_id = asyncio.new_event_loop().run_until_complete(_seed_run(
        db[TEST_DB],
        op_point={
            "R1": {"kind": "two", "q": {"u.avg": 4.9, "p.avg": 0.05}},
            "C1": {"kind": "two", "q": {"u.peak": 13.0, "p.avg": 0.01}},
            "XU1": {"kind": "ic", "q": {"supply.avg": 5.2}},
        },
    ))

    r = client.post(f"/api/v1/reliability-standards/{DOC_ID}/backfill", json={"runId": run_id})
    assert r.status_code == 200, r.text

    c1 = _get(C1_ID)
    assert c1["operatingPoint"]["uOp"]["value"] == 10        # user value kept
    assert c1["operatingPoint"]["uOp"]["source"] == "user"

    r1 = _get(R1_ID)
    assert r1["operatingPoint"]["pOp"]["value"] == 0.05      # golden -> refreshed
    assert r1["operatingPoint"]["pOp"]["source"] == "golden"
    assert r1["operatingPoint"]["pOp"]["runId"] == run_id


def test_patch_rejects_an_unknown_or_out_of_range_field(client):
    r = client.patch(f"/api/v1/components/{R1_ID}", json={"operatingPoint": {"foo": {"value": 1}}})
    assert r.status_code == 422

    r = client.patch(f"/api/v1/components/{R1_ID}", json={"operatingPoint": {"rTh": {"value": -1}}})
    assert r.status_code == 422


@pytest.mark.parametrize("field", [{}, {"value": None}, {"value": "warm"}, {"value": True}])
def test_patch_rejects_a_malformed_field_with_422_not_500(client, field):
    """A field is `{value: <number>}` or null (clear it). Anything else is the
    caller's mistake and must say so, never surface as a server error."""
    r = client.patch(f"/api/v1/components/{R1_ID}", json={"operatingPoint": {"rTh": field}})
    assert r.status_code == 422, r.text
    assert "rTh" in r.text


def test_no_ok_run_is_409(client):
    empty_doc_id = "6b2f0d50deffe78f6ae2ad99"

    async def seed_empty():
        db = AsyncIOMotorClient(_MONGO_URL[0])[TEST_DB]
        await db.reliability_documents.insert_one({
            "_id": ObjectId(empty_doc_id), "projectId": PROJECT_ID, "name": "empty",
            "baseNorm": "Custom", "operatingNorm": "IEC61709", "modesNorm": "IEC61709",
            "environment": "E2",
        })

    import asyncio
    asyncio.new_event_loop().run_until_complete(seed_empty())

    r = client.post(f"/api/v1/reliability-standards/{empty_doc_id}/backfill", json={})
    assert r.status_code == 409
