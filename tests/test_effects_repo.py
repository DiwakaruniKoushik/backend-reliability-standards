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
