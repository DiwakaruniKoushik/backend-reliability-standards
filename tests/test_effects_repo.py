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
from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorClient

from app.repositories.effects_repo import EffectsRepo

TEST_DB = "slikworks_effects_test"
DOC = "6a1f0d50deffe78f6ae2ad9a"
# Valid 24-hex id, deliberately never inserted -- stands in for "a document_id
# that matches nothing", distinct from DOC (which the `check` fixture seeds).
MISSING_DOC = "6a1f0d50deffe78f6ae2ad9b"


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
            # replace() no longer upserts (Finding 1) -- it only ever updates a
            # document that already exists. Seed one shaped like a real record
            # (not just a bare _id) so the tests below exercise the same
            # matched_count path production traffic takes.
            await db.reliability_documents.insert_one({
                "_id": ObjectId(DOC),
                "projectId": "proj-1",
                "name": "Test Document",
            })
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


def test_get_with_a_malformed_id_returns_a_fresh_empty_list_each_time(check):
    """Regression: get() on a malformed id used to hand back a shared
    module-level constant, so mutating one caller's "empty" result corrupted
    every later caller's result for the rest of the process."""
    async def body(repo):
        first = await repo.get("not-an-objectid")
        first["systemEffects"].append("MUTATED")
        second = await repo.get("not-an-objectid")
        return second

    got = check(body)
    assert got == {"systemEffects": [], "safetyMeasures": []}


def test_replace_against_a_missing_document_does_not_create_one(check):
    """Regression: replace() used to upsert, so a document_id matching nothing
    silently inserted a bare {_id, effects, updatedAt} record -- missing every
    field (projectId, name, status, baseNorm) a real document has."""
    async def body(repo):
        before = await repo.col.count_documents({})
        result = await repo.replace(MISSING_DOC, {
            "systemEffects": [{"id": "x", "title": "X", "description": ""}],
            "safetyMeasures": [],
        })
        after = await repo.col.count_documents({})
        return result, before, after

    result, before, after = check(body)
    assert result == {"systemEffects": [], "safetyMeasures": []}
    assert after == before


def test_oid_of_a_falsy_value_returns_none():
    """Regression: ObjectId(None) does not raise -- it manufactures a fresh,
    random id, so an unguarded _oid() would turn "no id at all" into "a
    real-looking id that happens to match nothing" instead of signaling
    absence to the caller."""
    assert EffectsRepo._oid(None) is None
    assert EffectsRepo._oid("") is None
