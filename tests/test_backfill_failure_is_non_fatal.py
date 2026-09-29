# tests/test_backfill_failure_is_non_fatal.py
"""Review fix, Task 7 round 1: a bug in the AUTOMATIC backfill
(`apply_run`, called from `_execute` in fault_simulation.py the moment a run
finishes with `opPointStatus == "ok"`) must not leave the run stuck RUNNING
forever. The campaign itself already succeeded by the time `apply_run` runs
-- `outcome`/`waves` are computed and worth keeping -- so the call is wrapped
in its own try/except: on failure it logs, records
`f"backfill failed: {exc}"` in `opPointWarnings`, and `_execute` still
reaches `repo.finish()` with `state == DONE` and the golden `opPoint` kept.

Drives `_execute` directly (not through the HTTP route) with a fake
`FaultSimulationService` so the test needs no LTspice: only Mongo and the
real repo/finish path are exercised for real.
"""
from __future__ import annotations

import asyncio
import os

import pytest
from motor.motor_asyncio import AsyncIOMotorClient

from app.api.v1 import fault_simulation as fs
from app.models.fault_simulation import FaultPlan, SimulationRequest, SimulationState
from app.models.operating_point import OpProbe
from app.repositories.fault_run_repo import FaultRunRepo
from app.services.fault_simulation_service import CampaignOutcome
from app.services.simulators.base import SimResult

TEST_DB = "slikworks_backfill_failure_test"
DOC_ID = "6c2f0d50deffe78f6ae2ad9a"
PROJECT_ID = "proj-1"

GOLDEN_OP_POINT = {"R1": {"kind": "two", "q": {"p.avg": 0.1}}}


def _local_mongo() -> str | None:
    import pymongo

    url = os.getenv("TEST_MONGO_URL", "mongodb://localhost:27017")
    try:
        pymongo.MongoClient(url, serverSelectionTimeoutMS=1500).admin.command("ping")
        return url
    except Exception:                                           # noqa: BLE001
        return None


@pytest.fixture()
def mongo_url():
    url = _local_mongo()
    if not url:
        pytest.skip("no local mongod for this test")
    return url


class _FakeService:
    """Stands in for FaultSimulationService: returns a scripted
    CampaignOutcome without touching a real simulator, so `op_point_status`
    resolves to "ok" (capability True, probes sent, `outcome.op_point` set)
    and `_execute`'s backfill hook actually runs."""

    def __init__(self, *, executor):
        self.executor = executor

    def run_campaign(self, **kwargs):
        golden = SimResult("ok", op_point=GOLDEN_OP_POINT)
        return CampaignOutcome(
            golden=golden, runs=[], total_lambda=0.0, detected_lambda=0.0,
            excluded_lambda=0.0, failed_runs=0, waves={},
            op_point=GOLDEN_OP_POINT,
        )


def test_a_failed_backfill_still_finishes_the_run_done(mongo_url, monkeypatch):
    db = AsyncIOMotorClient(mongo_url)[TEST_DB]
    loop = asyncio.new_event_loop()

    async def seed() -> str:
        run = await FaultRunRepo(db).create(
            document_id=DOC_ID, project_id=PROJECT_ID,
            netlist_import_id="import-1", state=SimulationState.RUNNING.value,
            total_lambda=0.0, excluded_lambda=0.0, excluded=[], run_count=0,
        )
        return run["id"]

    run_id = loop.run_until_complete(seed())

    monkeypatch.setattr(fs, "FaultSimulationService", _FakeService)

    async def _raise(*args, **kwargs):
        raise RuntimeError("boom")

    # `_execute` imports apply_run LOCALLY (`from app.services.backfill_service
    # import apply_run`) at call time, so patching the source module's
    # attribute is what a local import actually picks up.
    monkeypatch.setattr("app.services.backfill_service.apply_run", _raise)

    plan = FaultPlan(document_id=DOC_ID, netlist_import_id="import-1")
    request = SimulationRequest.model_validate(
        {"tsettle": 0.0, "signals": [], "goldenOnly": True})
    probe = OpProbe(ref="R1", card="R1", kind="two", nodes={"a": "n1", "b": "0"})

    loop.run_until_complete(fs._execute(
        db, run_id, "* net\n.tran 0 1m 0 1u\n.end\n", plan, request,
        None, "", "ltspice", [probe], False, DOC_ID,
    ))

    saved = loop.run_until_complete(FaultRunRepo(db).get(run_id))
    assert saved["state"] == SimulationState.DONE.value
    assert saved["opPointStatus"] == "ok"
    assert saved["opPoint"] == GOLDEN_OP_POINT          # kept despite the failure
    assert any("backfill failed" in w and "boom" in w for w in saved["opPointWarnings"])

    loop.run_until_complete(db.fault_simulation_runs.delete_many({"documentId": DOC_ID}))
