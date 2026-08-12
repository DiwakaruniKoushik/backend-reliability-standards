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

# An FMEA analysis shaped as the FMEA backend REALLY stores it: both lists live
# in an "effects" subdocument, and there is no top-level systemEffects anywhere.
# This fixture used to seed the effects at the top level, which is why the
# import passed its tests for a shape that does not exist in the database and
# returned nothing at all in production.
#
# Checked against the shared database (fmea_db_preview) rather than inferred:
# of 47 `analyses` documents, ZERO have a top-level systemEffects, 36 have
# effects.systemEffects and the same 36 have effects.safetyMeasures. The
# producer side agrees -- analysis_repo.create() writes {"effects": None} and
# there is no top-level writer; fmea.py, fmea_service.py and models/fmea.py's
# EffectsData all read analysis["effects"]["systemEffects"].
#
# Safety measures are seeded here because the FMEA backend stores them right
# alongside, keyed by `title` (not `name`, which is what THIS service's
# SafetyMeasure model uses) -- a difference any future measures import has to
# translate, and one an invented fixture would have hidden.
FMEA_ANALYSIS = {
    "projectId": PROJECT_ID,
    "effects": {
        "systemEffects": [
            {"id": "fe1", "title": "Loss of assist",
             "description": "Driver loses steering assist"},
            {"id": "fe2", "title": "Unintended output", "description": ""},
        ],
        "safetyMeasures": [
            {"id": "fsm1", "title": "Torque monitor",
             "description": "Compares commanded against measured torque"},
        ],
    },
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
        await db.analyses.insert_one(FMEA_ANALYSIS)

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


def test_the_import_reads_the_effects_subdocument_not_a_top_level_key(
    client, mongo_url
):
    """The defect this file's fixture used to hide, pinned as its own test.

    The import read analysis["systemEffects"], a key the FMEA backend has
    never written, so it returned [] for every project that had an FMEA --
    "Import from FMEA" produced nothing, ever, and looked exactly like "this
    project has no FMEA".

    Seeding BOTH shapes is what makes this fail loudly rather than quietly:
    the top-level key holds a decoy, so the old path comes back with
    "Top-level decoy" instead of an empty list. A test that seeded only the
    correct shape would fail with [] -- indistinguishable from a lookup that
    matched no analysis at all, and it would still pass against any future
    change that reads BOTH paths and merges them, which would import
    phantom effects from documents nothing writes.
    """
    import asyncio

    doc_id = "6a1f0d50deffe78f6ae2ae11"
    project_id = "6a1f0d50deffe78f6ae2ae22"

    async def seed():
        db = AsyncIOMotorClient(mongo_url)[TEST_DB]
        await db.reliability_documents.insert_one({
            "_id": ObjectId(doc_id), "projectId": project_id, "name": "doc",
        })
        await db.analyses.insert_one({
            "projectId": project_id,
            "systemEffects": [
                {"id": "decoy", "title": "Top-level decoy", "description": ""},
            ],
            "effects": {"systemEffects": [
                {"id": "fe7", "title": "Real effect", "description": ""},
            ]},
        })

    asyncio.new_event_loop().run_until_complete(seed())

    got = client.get(f"/api/v1/reliability-standards/{doc_id}/effects/from-fmea")
    assert got.status_code == 200
    assert [e["title"] for e in got.json()["systemEffects"]] == ["Real effect"]


def test_an_analysis_whose_effects_are_null_imports_nothing_instead_of_erroring(
    client, mongo_url
):
    """`{"effects": None}` is the shape analysis_repo.create() writes, and 11
    of the 47 analyses in the shared database are still sitting in it -- an
    FMEA that exists but whose Effects tab was never filled in. Reaching into
    a None for "systemEffects" would 500 the import for every one of them."""
    import asyncio

    doc_id = "6a1f0d50deffe78f6ae2ae33"
    project_id = "6a1f0d50deffe78f6ae2ae44"

    async def seed():
        db = AsyncIOMotorClient(mongo_url)[TEST_DB]
        await db.reliability_documents.insert_one({
            "_id": ObjectId(doc_id), "projectId": project_id, "name": "doc",
        })
        await db.analyses.insert_one({"projectId": project_id, "effects": None})

    asyncio.new_event_loop().run_until_complete(seed())

    r = client.get(f"/api/v1/reliability-standards/{doc_id}/effects/from-fmea")
    assert r.status_code == 200
    assert r.json()["systemEffects"] == []


def test_a_project_with_several_analyses_imports_one_that_actually_has_effects(
    client, mongo_url
):
    """The other half of "the import silently comes back empty".

    A project may hold more than one analysis: one in the shared database has
    12, of which 5 carry no effects at all. An unqualified find_one is free to
    return any of them, so the import was a coin toss even once it read the
    right key. Two effect-less analyses are seeded FIRST here so a naive
    natural-order find_one picks one of them.
    """
    import asyncio

    doc_id = "6a1f0d50deffe78f6ae2ae55"
    project_id = "6a1f0d50deffe78f6ae2ae66"

    async def seed():
        db = AsyncIOMotorClient(mongo_url)[TEST_DB]
        await db.reliability_documents.insert_one({
            "_id": ObjectId(doc_id), "projectId": project_id, "name": "doc",
        })
        await db.analyses.insert_many([
            {"projectId": project_id, "effects": None},
            {"projectId": project_id,
             "effects": {"systemEffects": [], "safetyMeasures": []}},
            {"projectId": project_id,
             "effects": {"systemEffects": [
                 {"id": "fe8", "title": "The populated one", "description": ""},
             ]}},
        ])

    asyncio.new_event_loop().run_until_complete(seed())

    got = client.get(f"/api/v1/reliability-standards/{doc_id}/effects/from-fmea")
    assert got.status_code == 200
    assert [e["title"] for e in got.json()["systemEffects"]] == ["The populated one"]


def test_importing_when_the_project_has_no_fmea_is_empty_not_an_error(client):
    """A project without an FMEA is normal, not a failure."""
    r = client.get("/api/v1/reliability-standards/6a1f0d50deffe78f6ae2adbb"
                   "/effects/from-fmea")
    assert r.status_code == 200
    assert r.json()["systemEffects"] == []


def test_importing_when_this_documents_projectid_is_stored_as_an_objectid(
    client, mongo_url
):
    """Regression: the projectId candidate lookup used to only cover both
    storage types when THIS document's own projectId happened to be a string
    (str + ObjectId(str)). When reliability_documents stores it as an
    ObjectId instead, the old code derived two ObjectId candidates and no
    string one, so a string-typed analyses.projectId matched nothing --
    indistinguishable from "no FMEA" even though one exists. The fixture
    above seeds matching types on both sides, which is why it never caught
    this; here the two sides are deliberately different types."""
    import asyncio

    doc_id = "6a1f0d50deffe78f6ae2addd"
    project_id_str = "6a1f0d50deffe78f6ae2adee"

    async def seed():
        db = AsyncIOMotorClient(mongo_url)[TEST_DB]
        await db.reliability_documents.insert_one({
            "_id": ObjectId(doc_id),
            "projectId": ObjectId(project_id_str),   # stored as ObjectId
            "name": "doc with ObjectId projectId",
        })
        await db.analyses.insert_one({
            "projectId": project_id_str,             # stored as string
            "effects": {"systemEffects": [
                {"id": "fe9", "title": "Cross-type match", "description": ""},
            ]},
        })

    asyncio.new_event_loop().run_until_complete(seed())

    r = client.get(f"/api/v1/reliability-standards/{doc_id}/effects/from-fmea")
    assert r.status_code == 200
    titles = [e["title"] for e in r.json()["systemEffects"]]
    assert titles == ["Cross-type match"]


# ---- PUT against a document that is not there -------------------------------
#
# EffectsRepo.replace() no longer upserts (Task 1 review): a write against a
# document_id that matches nothing returns the SAME {[], []} shape as a
# legitimate write of two empty lists, so the repo result alone cannot tell
# "saved" from "silently discarded" apart. The route must check existence
# itself and fail loudly rather than pass that ambiguity on to the caller.

def test_put_against_an_unknown_document_is_404_not_a_silent_200(client):
    unknown = "6a1f0d50deffe78f6ae2adcc"  # well-formed id, never seeded
    r = client.put(f"/api/v1/reliability-standards/{unknown}/effects",
                   json={"systemEffects": [], "safetyMeasures": []})
    assert r.status_code == 404


def test_put_against_a_malformed_document_id_is_404(client):
    r = client.put("/api/v1/reliability-standards/not-an-objectid/effects",
                   json={"systemEffects": [], "safetyMeasures": []})
    assert r.status_code == 404
