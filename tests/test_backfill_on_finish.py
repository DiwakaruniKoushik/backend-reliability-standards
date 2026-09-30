# tests/test_backfill_on_finish.py
"""Feature 10, D9/D11: what `_execute` records when a run finishes with an
operating point and the AUTOMATIC backfill runs for real.

- a typed BOM row the netlist has no probe for is warned in the exact
  wording the frontend's summary line counts ("<name>: not found in the
  netlist", lib/simulation/opPointSummary.ts);
- an LTspice `D§LED1` card's result is stored with its instance name and
  backfills the BOM row `LED1`.

Drives `_execute` directly with a fake FaultSimulationService (no LTspice),
same harness as tests/test_backfill_failure_is_non_fatal.py.
"""
from __future__ import annotations

import asyncio
import os

import pytest
from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorClient

from app.api.v1 import fault_simulation as fs
from app.models.fault_simulation import FaultPlan, SimulationRequest, SimulationState
from app.models.operating_point import OpProbe
from app.repositories.fault_run_repo import FaultRunRepo
from app.services.fault_simulation_service import CampaignOutcome
from app.services.simulators.base import SimResult

TEST_DB = "slikworks_backfill_on_finish_test"
DOC_ID = "6d2f0d50deffe78f6ae2ad9a"
PROJECT_ID = "proj-1"
LED1_ID = "6d2f0d50deffe78f6ae2ad01"
K1_ID = "6d2f0d50deffe78f6ae2ad02"

OP_POINT = {"DLED1": {"kind": "two", "q": {"i.avg": 0.012, "p.avg": 0.024}}}
PROBES = [OpProbe(ref="DLED1", card="D§LED1", kind="two", nodes={"a": "a", "b": "0"})]


def _local_mongo() -> str | None:
    import pymongo

    url = os.getenv("TEST_MONGO_URL", "mongodb://localhost:27017")
    try:
        pymongo.MongoClient(url, serverSelectionTimeoutMS=1500).admin.command("ping")
        return url
    except Exception:                                           # noqa: BLE001
        return None


class _FakeService:
    def __init__(self, *, executor):
        self.executor = executor

    def run_campaign(self, **kwargs):
        return CampaignOutcome(
            golden=SimResult("ok", op_point=OP_POINT), runs=[], total_lambda=0.0,
            detected_lambda=0.0, excluded_lambda=0.0, failed_runs=0, waves={},
            op_point=OP_POINT,
        )


def _component(oid: str, name: str, triple: dict) -> dict:
    return {
        "_id": ObjectId(oid), "documentId": DOC_ID, "projectId": PROJECT_ID,
        "name": name, "order": 0, "status": "draft", "request": {"component": triple},
        "breakdown": None, "partData": {}, "addedModes": [], "operatingPoint": {},
        "createdAt": "2026-09-30T00:00:00+00:00", "updatedAt": "2026-09-30T00:00:00+00:00",
    }


def test_the_finished_run_warns_in_the_exact_wording_and_matches_an_instance_name(monkeypatch):
    url = _local_mongo()
    if not url:
        pytest.skip("no local mongod for this test")
    db = AsyncIOMotorClient(url)[TEST_DB]
    loop = asyncio.new_event_loop()

    async def seed() -> str:
        for c in ("reliability_components", "fault_simulation_runs"):
            await db[c].delete_many({})
        await db.reliability_components.insert_many([
            _component(LED1_ID, "LED1", {"component_class": "opto_emitter",
                                         "technology": "led", "subtype": "standard"}),
            _component(K1_ID, "K1", {"component_class": "relay",
                                     "technology": "electromechanical", "subtype": "standard"}),
        ])
        run = await FaultRunRepo(db).create(
            document_id=DOC_ID, project_id=PROJECT_ID, netlist_import_id="import-1",
            state=SimulationState.RUNNING.value, total_lambda=0.0,
            excluded_lambda=0.0, excluded=[], run_count=0,
        )
        return run["id"]

    run_id = loop.run_until_complete(seed())
    monkeypatch.setattr(fs, "FaultSimulationService", _FakeService)
    request = SimulationRequest.model_validate({"tsettle": 0.0, "signals": [], "goldenOnly": True})
    try:
        loop.run_until_complete(fs._execute(
            db, run_id, "* net\n.tran 0 1m 0 1u\n.end\n",
            FaultPlan(document_id=DOC_ID, netlist_import_id="import-1"), request,
            None, "", "ltspice", PROBES, False, DOC_ID,
        ))
        saved = loop.run_until_complete(FaultRunRepo(db).get(run_id))
        assert saved["state"] == SimulationState.DONE.value
        assert saved["opPointWarnings"] == ["K1: not found in the netlist"]
        assert saved["opPoint"]["DLED1"]["instName"] == "LED1"

        led = loop.run_until_complete(db.reliability_components.find_one({"_id": ObjectId(LED1_ID)}))
        assert led["operatingPoint"]["iOp"]["value"] == 0.012
        assert led["operatingPoint"]["iOp"]["source"] == "golden"
    finally:
        for c in ("reliability_components", "fault_simulation_runs"):
            loop.run_until_complete(db[c].delete_many({}))
