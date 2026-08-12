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

# The document's one system effect plus its one safety measure, exactly as
# seeded below. Also reused by the metrics tests to re-seed this document's
# effects: test_generating_without_system_effects_explains_itself clears them
# via a direct DB write partway through the file and never restores them, and
# the `client` fixture is module-scoped -- one shared Mongo instance across
# every test here, in file order -- so a later test cannot assume this
# document still has a system effect unless it puts one back itself.
EFFECTS_SEED = {
    "systemEffects": [{"id": "se1", "title": "Loss of output",
                       "description": ""}],
    "safetyMeasures": [{"id": "sm1", "name": "Window comparator",
                        "description": ""}],
}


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
            "effects": EFFECTS_SEED,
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


# ---- generate/PUT against a document that is not there -----------------------
#
# FmedaSheetRepo.replace() upserts, so the routes themselves must refuse a
# document_id that matches nothing or is malformed -- exactly like
# effects.py's put_effects -- otherwise a stale tab or a typo'd id would
# silently create a sheet keyed to nothing and come back 200.

def test_put_against_an_unknown_document_is_404_and_does_not_create_a_sheet(
    client, mongo_url
):
    """The status code alone can't catch an upsert regression: a 404 that
    still lets the repo write would leave a phantom sheet behind. Count the
    collection before and after so a wrongly-created document fails the test
    even if someone "fixes" only the status code."""
    import asyncio

    unknown = "6a1f0d50deffe78f6ae2adcc"  # well-formed id, never seeded

    async def sheet_count() -> int:
        db = AsyncIOMotorClient(mongo_url)[TEST_DB]
        return await db.fmeda_sheets.count_documents({})

    before = asyncio.new_event_loop().run_until_complete(sheet_count())
    r = client.put(f"/api/v1/reliability-standards/{unknown}/fmeda",
                   json={"documentId": unknown, "rows": []})
    assert r.status_code == 404
    after = asyncio.new_event_loop().run_until_complete(sheet_count())
    assert after == before


def test_generating_against_an_unknown_document_is_404(client):
    unknown = "6a1f0d50deffe78f6ae2addd"  # well-formed id, never seeded
    r = client.post(f"/api/v1/reliability-standards/{unknown}/fmeda/generate")
    assert r.status_code == 404


def test_put_against_a_malformed_document_id_is_404(client):
    r = client.put("/api/v1/reliability-standards/not-an-objectid/fmeda",
                   json={"documentId": "not-an-objectid", "rows": []})
    assert r.status_code == 404


def test_generating_against_a_malformed_document_id_is_404(client):
    r = client.post(
        "/api/v1/reliability-standards/not-an-objectid/fmeda/generate")
    assert r.status_code == 404


# ---- GET .../fmeda/metrics against a document that is not there --------------
#
# Unlike get_sheet, the metrics route must tell "unknown document" apart from
# "a real document with no rows yet" -- both would otherwise look identical
# (an empty systemEffectMetrics/all-hasData-false response), so it calls
# _require_document like the write routes above, even though it never writes.

def test_metrics_against_an_unknown_document_is_404(client):
    unknown = "6a1f0d50deffe78f6ae2adee"  # well-formed id, never seeded
    r = client.get(f"/api/v1/reliability-standards/{unknown}/fmeda/metrics")
    assert r.status_code == 404


def test_metrics_against_a_malformed_document_id_is_404(client):
    r = client.get(
        "/api/v1/reliability-standards/not-an-objectid/fmeda/metrics")
    assert r.status_code == 404


def test_metrics_are_served_for_each_system_effect(client, mongo_url):
    import asyncio

    async def restore_effects():
        # test_generating_without_system_effects_explains_itself (above)
        # clears this document's effects via a direct DB write and never
        # restores them. Re-seed rather than depend on running only right
        # after a specific earlier test -- see EFFECTS_SEED's docstring.
        db = AsyncIOMotorClient(mongo_url)[TEST_DB]
        await db.reliability_documents.update_one(
            {"_id": ObjectId(DOC_ID)}, {"$set": {"effects": EFFECTS_SEED}})

    asyncio.new_event_loop().run_until_complete(restore_effects())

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

    async def restore_effects():
        db = AsyncIOMotorClient(mongo_url)[TEST_DB]
        await db.reliability_documents.update_one(
            {"_id": ObjectId(DOC_ID)}, {"$set": {"effects": EFFECTS_SEED}})

    async def clear_sheet():
        db = AsyncIOMotorClient(mongo_url)[TEST_DB]
        await db.fmeda_sheets.delete_many({})

    asyncio.new_event_loop().run_until_complete(restore_effects())
    asyncio.new_event_loop().run_until_complete(clear_sheet())
    got = client.get(f"{BASE}/fmeda/metrics").json()
    # all() over an empty list is vacuously True, so a broken effects lookup
    # (e.g. this same document-effects-pollution hazard) would silently pass
    # this assertion -- pin a real, non-empty list first.
    assert got["systemEffectMetrics"], "expected the seeded system effect"
    assert all(not m["hasData"] for m in got["systemEffectMetrics"])
