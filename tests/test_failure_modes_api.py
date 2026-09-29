# tests/test_failure_modes_api.py
"""Feature 9, D3 / D5: the Failure-modes step over HTTP -- listing every row's
modes (drafts included) and setting one mode-only input without disturbing an
already-computed lambda_op."""
from __future__ import annotations

import os

import pytest
from bson import ObjectId
from fastapi.testclient import TestClient
from motor.motor_asyncio import AsyncIOMotorClient

from app.deps import get_db, verify_supabase_token
from app.main import app

TEST_DB = "slikworks_failure_modes_test"
DOC_ID = "6a1f0d50deffe78f6ae2ad9a"
PROJECT_ID = "proj-1"

R1_ID = "6a1f0d50deffe78f6ae2ad01"
C1_ID = "6a1f0d50deffe78f6ae2ad02"
C2_ID = "6a1f0d50deffe78f6ae2ad03"
C3_ID = "6a1f0d50deffe78f6ae2ad04"

RESISTOR = {"component_class": "resistor", "technology": "metal_film", "subtype": "standard"}
CERAMIC = {"component_class": "capacitor", "technology": "ceramic", "subtype": "standard"}

COMPONENTS = [
    {   # R1: draft metal-film resistor -- no mode-only input needed at all.
        "_id": ObjectId(R1_ID), "documentId": DOC_ID, "projectId": PROJECT_ID,
        "name": "R1", "order": 0, "status": "draft",
        "request": {"component": RESISTOR},
        "breakdown": None, "partData": {}, "addedModes": [],
    },
    {   # C1: draft ceramic capacitor, no mode input set yet -> needs_input.
        "_id": ObjectId(C1_ID), "documentId": DOC_ID, "projectId": PROJECT_ID,
        "name": "C1", "order": 1, "status": "draft",
        "request": {"component": CERAMIC},
        "breakdown": None, "partData": {}, "addedModes": [],
    },
    {   # C2: computed ceramic capacitor, ceramic_class=class1, already split.
        "_id": ObjectId(C2_ID), "documentId": DOC_ID, "projectId": PROJECT_ID,
        "name": "C2", "order": 2, "status": "computed",
        "request": {"component": CERAMIC, "failure_mode": {"ceramic_class": "class1"}},
        "breakdown": {
            "lambda_op": 10.0,
            "modes": [
                {"mode": "short_circuit", "label": "Short circuit", "percent": 70.0, "lambda_mode": 7.0},
                {"mode": "open_circuit", "label": "Open circuit", "percent": 10.0, "lambda_mode": 1.0},
                {"mode": "drift", "label": "Drift", "percent": 20.0, "lambda_mode": 2.0},
            ],
            "modes_detail": {"status": "computed", "mode_group": "a6_ceramic",
                             "table": "a6_ceramic_class1", "ceramic_class": "class1"},
        },
        "partData": {}, "addedModes": [],
    },
    {   # C3: computed, no split yet (needs_input), with an added mode already
        # merged into the stored breakdown -- proves resplit keeps it (D7).
        "_id": ObjectId(C3_ID), "documentId": DOC_ID, "projectId": PROJECT_ID,
        "name": "C3", "order": 3, "status": "computed",
        "request": {"component": CERAMIC},
        "breakdown": {
            "lambda_op": 10.0,
            "modes": [{"mode": "no_output", "label": "No output", "percent": 5.0, "lambda_mode": 0.5}],
            "modes_detail": {"status": "needs_input", "input": "ceramic_class"},
            "warnings": ["No failure-mode split yet: ceramic_class is required; "
                        "λ_op is unaffected; set it on the Failure-modes step."],
        },
        "partData": {},
        "addedModes": [{"mode": "no_output", "label": "No output", "percent": 5.0}],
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
        for c in ("reliability_documents", "reliability_components"):
            await db[c].delete_many({})
        await db.reliability_documents.insert_one({
            "_id": ObjectId(DOC_ID), "projectId": PROJECT_ID, "name": "doc",
            "baseNorm": "Custom", "operatingNorm": "IEC61709", "modesNorm": "IEC61709",
            "environment": "E2",
        })
        await db.reliability_components.insert_many(
            [dict(c) for c in COMPONENTS])

    asyncio.new_event_loop().run_until_complete(seed())
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _get(component_id: str) -> dict:
    """Read a component straight from Mongo (bypassing the API), so a test
    can pin the exact stored shape rather than the envelope the API returns."""
    import pymongo

    return pymongo.MongoClient(_MONGO_URL[0])[TEST_DB].reliability_components.find_one(
        {"_id": ObjectId(component_id)})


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
