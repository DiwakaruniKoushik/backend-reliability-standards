# tests/test_runner_result_size.py
"""A runner job result larger than MongoDB's 16 MB document limit.

Reproduces the preview failure of 2026-10-20: a sweep campaign's result
(every deck's decimated waveforms) made `runner_jobs.update_one` raise
DocumentTooLarge, so POST /runner/jobs/{id}/result answered 500 and the
campaign stopped. Needs a local mongod (TEST_MONGO_URL); skipped otherwise.
"""
from __future__ import annotations

import asyncio
import os

import pytest
from bson import ObjectId

TEST_DB = "slikworks_b1317_runner_result_size"


def _mongo_url():
    import pymongo

    url = os.getenv("TEST_MONGO_URL", "mongodb://localhost:27017")
    try:
        pymongo.MongoClient(url, serverSelectionTimeoutMS=1500).admin.command("ping")
        return url
    except Exception:                                           # noqa: BLE001
        return None


URL = _mongo_url()


@pytest.mark.skipif(URL is None, reason="no local mongod")
def test_a_result_over_16_mb_is_stored_and_read_back():
    from motor.motor_asyncio import AsyncIOMotorClient

    from app.repositories.runner_repo import RunnerRepo

    async def scenario():
        client = AsyncIOMotorClient(URL)
        await client.drop_database(TEST_DB)
        db = client[TEST_DB]
        repo = RunnerRepo(db)
        job_id = ObjectId()
        await repo.jobs.insert_one({"_id": job_id, "runnerId": "r1", "state": "running"})
        # ~20 MB of waveform points across 40 decks, the shape a sweep makes.
        wave = [[i * 1e-6, 0.5 + (i % 997) * 1e-3] for i in range(25_000)]
        result = {"results": [{"deckId": d, "status": "ok", "measures": {"v(MID).dc": 2.5},
                               "waves": {"v(MID)": wave}} for d in range(40)]}
        assert await repo.complete(str(job_id), "r1", result)
        assert not await repo.complete(str(job_id), "someone-else", result)
        got = await repo.await_result(str(job_id))
        status = await repo.job_status(str(job_id)) if hasattr(repo, "job_status") else None
        await client.drop_database(TEST_DB)
        return got, status

    got, status = asyncio.run(scenario())
    assert got["state"] == "done"
    assert len(got["result"]["results"]) == 40
    assert got["result"]["results"][7]["waves"]["v(MID)"][123] == pytest.approx([123e-6, 0.623])
    if status is not None:
        assert len(status["result"]["results"]) == 40
