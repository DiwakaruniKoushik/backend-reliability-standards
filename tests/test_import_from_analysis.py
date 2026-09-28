# tests/test_import_from_analysis.py
"""Feature 5A -- reuse an existing analysis
(ReliabilityComponentService.import_from_analysis).

Exercises the orchestration directly against a database: the norm gate (verbatim
'computed' copy when all four axes match, 'drafts' when they differ), the
merge-by-RefDes rule (an existing RefDes is updated only when its value changed,
else left alone), the effects/measures union with dedup, and the same-project /
self-import guards.

Runs against a local mongod if one is reachable (TEST_MONGO_URL or
localhost:27017), otherwise a testcontainers mongo:7.0, otherwise skips --
the same pattern as test_effects_repo.py.
"""
from __future__ import annotations

import asyncio
import os

import pytest
from motor.motor_asyncio import AsyncIOMotorClient

from app.engine.ports import ModuleTaxonomyAdapter
from app.repositories.effects_repo import EffectsRepo
from app.repositories.reliability_component_repo import ReliabilityComponentRepo
from app.repositories.reliability_document_repo import ReliabilityDocumentRepo
from app.models.failure_rate import FailureRateRequest
from app.services.failure_rate_service import FailureRateService
from app.services.reliability_component_service import ReliabilityComponentService

TEST_DB = "slikworks_import_from_test"


def _flash_request() -> FailureRateRequest:
    return FailureRateRequest.model_validate({
        "base_norm": "Custom",
        "operating_norm": "IEC61709",
        "modes_norm": "Custom",
        "component": {"component_class": "memory",
                      "technology": "mos_cmos_bicmos", "subtype": "flash"},
        "lambda_ref": 10.0,
        "theta_op": {"method": "direct", "theta_op": 85},
        "theta_ref": {"method": "table"},
    })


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
    """Run an async body with a clean service + docs helper against TEST_DB."""
    def go(body):
        async def main():
            db = AsyncIOMotorClient(mongo_url)[TEST_DB]
            for col in ("reliability_documents", "reliability_components"):
                await db[col].delete_many({})
            svc = ReliabilityComponentService(
                db, FailureRateService(taxonomy=ModuleTaxonomyAdapter()))
            docs = ReliabilityDocumentRepo(db)
            return await body(db, svc, docs)
        return asyncio.run(main())
    return go


async def _make_doc(docs, project_id="proj-1", **norms):
    created = await docs.create(project_id, "Doc", **norms)
    return created["id"]


def test_verbatim_copy_when_norms_match(run):
    async def body(db, svc, docs):
        source = await _make_doc(docs)
        target = await _make_doc(docs)
        await svc.create_component(document_id=source, name="U1",
                                   request=_flash_request())
        await EffectsRepo(db).replace(source, {
            "systemEffects": [{"id": "se1", "title": "Loss of assist",
                               "description": "d", "source": "manual"}],
            "safetyMeasures": [{"id": "sm1", "name": "Watchdog",
                                "description": "", "source": "manual"}],
        })

        result = await svc.import_from_analysis(target_id=target, source_id=source)
        assert result["normCompatible"] is True
        assert result["importedAs"] == "computed"
        assert len(result["createdComponents"]) == 1
        comp = result["createdComponents"][0]
        assert comp["status"] == "computed"
        assert comp["breakdown"] is not None      # copied verbatim, not recomputed
        assert result["mergedSystemEffects"] == 1
        assert result["mergedSafetyMeasures"] == 1

        merged = await EffectsRepo(db).get(target)
        assert [e["title"] for e in merged["systemEffects"]] == ["Loss of assist"]
        assert merged["systemEffects"][0]["source"] == "imported"
        assert merged["safetyMeasures"][0]["source"] == "imported"
    run(body)


def test_norm_mismatch_imports_as_drafts(run):
    async def body(db, svc, docs):
        source = await _make_doc(docs, base_norm="Custom")
        target = await _make_doc(docs, base_norm="IEC62380")   # differs -> mismatch
        await svc.create_component(document_id=source, name="U1",
                                   request=_flash_request())

        result = await svc.import_from_analysis(target_id=target, source_id=source)
        assert result["normCompatible"] is False
        assert result["importedAs"] == "drafts"
        comp = result["createdComponents"][0]
        assert comp["status"] == "draft"
        assert comp["breakdown"] is None          # not trusted under new norms
    run(body)


def test_existing_refdes_same_value_left_alone(run):
    async def body(db, svc, docs):
        source = await _make_doc(docs)
        target = await _make_doc(docs)
        # Same RefDes already present in the target, and neither carries a
        # distinguishing value -> merge leaves the target row untouched.
        await svc.create_component(document_id=target, name="U1",
                                   request=_flash_request())
        await svc.create_component(document_id=source, name="U1",
                                   request=_flash_request())

        result = await svc.import_from_analysis(target_id=target, source_id=source)
        assert result["createdComponents"] == []
        assert result["updatedComponents"] == []
        assert result["unchanged"] == 1
    run(body)


def test_existing_refdes_updated_on_value_change(run):
    async def body(db, svc, docs):
        source = await _make_doc(docs)
        target = await _make_doc(docs)
        # Same RefDes, DIFFERENT value -> merge replaces the target row with the
        # source's data. Norms match, so the source is computed and the updated
        # row stays computed; the old computed breakdown counts as cleared.
        await svc.create_component(document_id=target, name="U1",
                                   request=_flash_request(), value_model="OLD")
        await svc.create_component(document_id=source, name="U1",
                                   request=_flash_request(), value_model="NEW")

        result = await svc.import_from_analysis(target_id=target, source_id=source)
        assert result["createdComponents"] == []
        assert len(result["updatedComponents"]) == 1
        updated = result["updatedComponents"][0]
        assert updated["valueModel"] == "NEW"
        assert updated["status"] == "computed"
        assert result["computedCleared"] == 1
    run(body)


def test_same_value_backfills_metadata_and_null_never_wipes(run):
    """merge_components: a same-value re-import must BACKFILL/OVERWRITE metadata
    (MPN/manufacturer) the row lacks -- the netlist-then-BOM case that dropped the
    MPN -- and a later metadata-less re-import must NEVER wipe it."""
    async def body(db, svc, docs):
        doc = await _make_doc(docs)
        comps = ReliabilityComponentRepo(db)

        # 1) netlist-like import: a value, but no MPN/manufacturer.
        first = await svc.merge_components(document_id=doc, incoming=[
            {"name": "R1", "value": "10k", "request": {}, "status": "draft"},
        ])
        assert len(first["created"]) == 1
        assert first["created"][0]["mpn"] is None

        # 2) BOM-like import: SAME RefDes, SAME value, now WITH metadata. Value is
        #    unchanged, so previously the row was left alone and the MPN was lost.
        #    Now the row must be UPDATED (highlighted) with the metadata backfilled,
        #    while its status stays 'draft' (part unchanged -> no recompute).
        second = await svc.merge_components(document_id=doc, incoming=[
            {"name": "R1", "value": "10k", "manufacturer": "Yageo",
             "mpn": "RC0805FR-0710KL", "request": {}, "status": "draft"},
        ])
        assert second["created"] == []
        assert second["unchanged"] == 0
        assert len(second["updated"]) == 1
        assert second["updated"][0]["mpn"] == "RC0805FR-0710KL"
        assert second["updated"][0]["manufacturer"] == "Yageo"
        assert second["computedCleared"] == 0     # part unchanged -> nothing cleared

        # 3) netlist-like re-import: SAME value, NO metadata. Must be a no-op that
        #    KEEPS the existing MPN (a null incoming field never clears it).
        third = await svc.merge_components(document_id=doc, incoming=[
            {"name": "R1", "value": "10k", "request": {}, "status": "draft"},
        ])
        assert third["updated"] == []
        assert third["unchanged"] == 1
        rows = await comps.list_by_document(doc)
        assert rows[0]["mpn"] == "RC0805FR-0710KL"
        assert rows[0]["manufacturer"] == "Yageo"
    run(body)


def test_only_computed_source_rows_import(run):
    async def body(db, svc, docs):
        source = await _make_doc(docs)
        target = await _make_doc(docs)
        # A draft in the source has nothing computed to reuse -> not imported.
        await svc.create_draft_component(document_id=source, name="D1",
                                         draft_request={})
        await svc.create_component(document_id=source, name="U1",
                                   request=_flash_request())

        result = await svc.import_from_analysis(target_id=target, source_id=source)
        names = [c["name"] for c in result["createdComponents"]]
        assert names == ["U1"]
    run(body)


def test_cross_project_raises_permission_error(run):
    async def body(db, svc, docs):
        source = await _make_doc(docs, project_id="proj-A")
        target = await _make_doc(docs, project_id="proj-B")
        with pytest.raises(PermissionError):
            await svc.import_from_analysis(target_id=target, source_id=source)
    run(body)


def test_self_import_raises_value_error(run):
    async def body(db, svc, docs):
        doc = await _make_doc(docs)
        with pytest.raises(ValueError):
            await svc.import_from_analysis(target_id=doc, source_id=doc)
    run(body)


def test_missing_document_returns_none(run):
    async def body(db, svc, docs):
        target = await _make_doc(docs)
        missing = "6a1f0d50deffe78f6ae2ad9b"   # valid 24-hex, never inserted
        assert await svc.import_from_analysis(
            target_id=target, source_id=missing) is None
    run(body)


def test_a_reused_row_keeps_its_part_data(run):
    """Feature 8 (task 6 controller ruling): import_from_analysis passes the
    source row's partData through to merge_components, so a reused computed
    row keeps whatever part data (including a user override) the source had."""
    async def body(db, svc, docs):
        source = await _make_doc(docs)
        target = await _make_doc(docs)
        created = await svc.create_component(document_id=source, name="U1",
                                             request=_flash_request())
        patched = await svc.update_component(
            created.id, part_data={"ratedVoltage": {"value": 50}})
        assert patched.part_data["ratedVoltage"]["source"] == "user"

        result = await svc.import_from_analysis(target_id=target, source_id=source)
        assert len(result["createdComponents"]) == 1
        comp = result["createdComponents"][0]
        assert comp["partData"]["ratedVoltage"] == {
            "value": 50, "source": "user",
            "evidence": "Entered by the user", "confidence": "high"}
    run(body)


def test_reuse_onto_unchanged_target_row_keeps_its_part_data(run):
    """Final-review fix #1: list_by_document always returns partData as a
    dict ({} for a source row that never had any), so import_from_analysis
    used to pass that {} straight into merge_components, whose same-value
    path then ran preserve_user_fields(old, {}) and wiped the TARGET row's
    own BOM-derived partData and its auto-confirmed mapping on every reuse of
    an unrelated, unchanged row. Reuse must never refresh partData on the
    unchanged path."""
    async def body(db, svc, docs):
        source = await _make_doc(docs)
        target = await _make_doc(docs)

        # Target row: BOM-imported earlier, carries a rule-found rating and
        # an auto-confirmed mapping.
        await svc.merge_components(document_id=target, incoming=[{
            "name": "U1", "value": "10k", "request": {}, "status": "draft",
            "mapping_confirmed": True,
            "part_data": {"ratedVoltage": {
                "value": 16, "source": "rule",
                "evidence": "16V in Value column", "confidence": "high"}},
        }])

        # Source row: same RefDes, same value, no part data of its own.
        await svc.create_component(document_id=source, name="U1",
                                   request=_flash_request(), value_model="10k")

        result = await svc.import_from_analysis(target_id=target, source_id=source)
        assert result["createdComponents"] == []
        assert result["updatedComponents"] == []
        assert result["unchanged"] == 1

        rows = await ReliabilityComponentRepo(db).list_by_document(target)
        assert rows[0]["partData"]["ratedVoltage"] == {
            "value": 16, "source": "rule",
            "evidence": "16V in Value column", "confidence": "high"}
        assert rows[0]["mappingConfirmed"] is True
    run(body)
