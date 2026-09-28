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
