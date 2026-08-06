# tests/test_runner_store.py
"""The runner store: pairing, tokens, tenancy, and job claiming.

Three properties here are not performance concerns but correctness ones, and
each has a way of failing silently:

  - a pairing code redeemed twice would hand a second machine access to a user's
    account;
  - a job claimed twice would run the same campaign on two machines, and the
    slower result would overwrite the faster one with no error anywhere;
  - a runner offered another user's job would execute someone else's circuit,
    which is their IP.

None of those raise on their own, so they are asserted directly.
"""
from __future__ import annotations

import asyncio
import os
from datetime import datetime, timedelta, timezone

import pytest
from motor.motor_asyncio import AsyncIOMotorClient

from app.repositories.runner_repo import RunnerRepo, _hash

TEST_DB = "slikworks_runner_store_test"
USER_A = "user-a"
USER_B = "user-b"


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
    """Run one async body against a clean store, and return what it returns.

    Each call owns its event loop and builds the Motor client inside it. A
    shared loop would be simpler, but a Motor client is bound to the loop that
    created it, and a pytest session that ran other suites first leaves the
    default loop closed -- these tests would then fail for reasons that have
    nothing to do with what they assert.
    """
    def go(body):
        async def main():
            db = AsyncIOMotorClient(mongo_url)[TEST_DB]
            for c in ("runners", "runner_pairing_codes", "runner_jobs"):
                await db[c].delete_many({})
            return await body(RunnerRepo(db))

        return asyncio.run(main())

    return go


async def _pair(repo, user=USER_A, host="box", ltspice=True):
    code = (await repo.create_pairing_code(user))["code"]
    owner = await repo.redeem_pairing_code(code)
    return await repo.create_runner(
        user_id=owner, hostname=host,
        capabilities={"ltspice": ltspice, "ltspiceVersion": "24.0"})


# ---- pairing ----------------------------------------------------------------

def test_a_code_pairs_the_machine_to_the_user_who_minted_it(check):
    """The machine never asserts an identity -- the code carries it."""
    async def body(repo):
        return await _pair(repo, USER_A)

    runner, _token = check(body)
    assert runner["userId"] == USER_A
    assert runner["hostname"] == "box"


def test_a_pairing_code_cannot_be_redeemed_twice(check):
    async def body(repo):
        code = (await repo.create_pairing_code(USER_A))["code"]
        return (await repo.redeem_pairing_code(code),
                await repo.redeem_pairing_code(code))

    first, second = check(body)
    assert first == USER_A
    assert second is None


def test_an_unknown_code_redeems_to_nothing(check):
    async def body(repo):
        return await repo.redeem_pairing_code("ZZZZZZZZ")

    assert check(body) is None


def test_the_raw_token_is_never_stored(check):
    """A database disclosure must not yield working credentials."""
    async def body(repo):
        _runner, token = await _pair(repo)
        return token, await repo.runners.find_one({})

    token, stored = check(body)
    assert stored["tokenHash"] == _hash(token)
    assert token not in str(stored)


def test_a_token_authenticates_to_its_own_runner(check):
    async def body(repo):
        runner, token = await _pair(repo)
        return (runner, await repo.authenticate(token),
                await repo.authenticate("nope"))

    runner, good, bad = check(body)
    assert good["id"] == runner["id"]
    assert bad is None


# ---- online / capability gating ---------------------------------------------

def test_a_runner_is_offline_until_it_polls(check):
    """`online` is derived from the heartbeat, so a machine that has never
    checked in cannot be dispatched to."""
    async def body(repo):
        runner, _ = await _pair(repo)
        before = (await repo.list_for_user(USER_A))[0]["online"]
        await repo.touch(runner["id"])
        after = (await repo.list_for_user(USER_A))[0]["online"]
        return before, after

    before, after = check(body)
    assert before is False
    assert after is True


def test_a_runner_without_ltspice_is_not_offered_work(check):
    """Dispatching to it would fail at execution instead of being reported."""
    async def body(repo):
        no_lt, _ = await _pair(repo, USER_A, host="linux-box", ltspice=False)
        await repo.touch(no_lt["id"])
        return await repo.online_for_user(USER_A)

    assert check(body) == []


def test_one_users_runner_is_never_offered_to_another(check):
    async def body(repo):
        a, _ = await _pair(repo, USER_A, host="a-box")
        b, _ = await _pair(repo, USER_B, host="b-box")
        await repo.touch(a["id"])
        await repo.touch(b["id"])
        return await repo.online_for_user(USER_A)

    got = check(body)
    assert [r["hostname"] for r in got] == ["a-box"]


def test_revoking_is_scoped_to_the_owner(check):
    """An id alone must not be enough to unpair someone else's machine."""
    async def body(repo):
        a, _ = await _pair(repo, USER_A)
        return (await repo.delete_runner(a["id"], USER_B),
                await repo.delete_runner(a["id"], USER_A))

    wrong, right = check(body)
    assert wrong is False
    assert right is True


# ---- jobs -------------------------------------------------------------------

def test_a_job_is_delivered_once_even_when_two_polls_race(check):
    """The claim is the read. Select-then-update would let both pollers win,
    running the campaign twice and losing one of the results."""
    async def body(repo):
        runner, _ = await _pair(repo)
        await repo.enqueue(runner_id=runner["id"], run_id="run1",
                           user_id=USER_A, payload={"decks": [{"faultId": 0}]})
        return await asyncio.gather(
            repo.claim_next(runner["id"]), repo.claim_next(runner["id"]))

    got = check(body)
    assert sum(1 for j in got if j is not None) == 1


def test_a_claimed_job_carries_its_own_id_for_reporting_back(check):
    async def body(repo):
        runner, _ = await _pair(repo)
        job_id = await repo.enqueue(runner_id=runner["id"], run_id="run1",
                                    user_id=USER_A, payload={"decks": []})
        return job_id, await repo.claim_next(runner["id"])

    job_id, claimed = check(body)
    assert claimed["jobId"] == job_id


def test_a_runner_cannot_touch_a_job_dispatched_to_another(check):
    async def body(repo):
        a, _ = await _pair(repo, USER_A, host="a-box")
        b, _ = await _pair(repo, USER_B, host="b-box")
        job_id = await repo.enqueue(runner_id=a["id"], run_id="run1",
                                    user_id=USER_A, payload={"decks": []})
        return (await repo.get_job(job_id, b["id"]),
                await repo.set_progress(job_id, b["id"], 1, 2),
                await repo.complete(job_id, b["id"], {"results": []}),
                await repo.fail_job(job_id, b["id"], "nope"))

    got, progressed, completed, failed = check(body)
    assert got is None
    assert (progressed, completed, failed) == (False, False, False)


def test_a_job_whose_runner_went_quiet_returns_to_the_queue(check):
    """A laptop that sleeps mid-campaign must not strand the user forever."""
    async def body(repo):
        runner, _ = await _pair(repo)
        await repo.enqueue(runner_id=runner["id"], run_id="run1",
                           user_id=USER_A, payload={"decks": []})
        await repo.claim_next(runner["id"])
        held = await repo.claim_next(runner["id"])
        await repo.jobs.update_many({}, {"$set": {
            "updatedAt": datetime.now(timezone.utc) - timedelta(hours=2)}})
        await repo.mark_stale()
        return held, await repo.claim_next(runner["id"])

    held, requeued = check(body)
    assert held is None                      # not handed out twice while alive
    assert requeued is not None              # but reclaimable once it goes quiet


def test_a_result_is_readable_only_once_the_job_is_terminal(check):
    """The caller polls this; returning a half-finished job as a result would
    classify a campaign against measurements that are still arriving."""
    async def body(repo):
        runner, _ = await _pair(repo)
        job_id = await repo.enqueue(runner_id=runner["id"], run_id="run1",
                                    user_id=USER_A, payload={"decks": []})
        await repo.claim_next(runner["id"])
        mid = await repo.await_result(job_id)
        await repo.set_progress(job_id, runner["id"], 1, 2)
        during = await repo.await_result(job_id)
        await repo.complete(job_id, runner["id"], {"results": [{"faultId": 0}]})
        return mid, during, await repo.await_result(job_id)

    mid, during, after = check(body)
    assert mid is None and during is None
    assert after["state"] == "done"
    assert after["result"]["results"] == [{"faultId": 0}]


def test_progress_is_visible_to_the_dispatcher_while_the_job_runs(check):
    """The user watches a progress bar; it is fed from here."""
    async def body(repo):
        runner, _ = await _pair(repo)
        job_id = await repo.enqueue(runner_id=runner["id"], run_id="run1",
                                    user_id=USER_A, payload={"decks": []})
        await repo.claim_next(runner["id"])
        await repo.set_progress(job_id, runner["id"], 3, 7)
        return await repo.job_status(job_id)

    got = check(body)
    assert (got["state"], got["done"], got["total"]) == ("running", 3, 7)


def test_a_failed_job_reports_its_error_not_a_result(check):
    async def body(repo):
        runner, _ = await _pair(repo)
        job_id = await repo.enqueue(runner_id=runner["id"], run_id="run1",
                                    user_id=USER_A, payload={"decks": []})
        await repo.claim_next(runner["id"])
        await repo.fail_job(job_id, runner["id"], "LTspice not found")
        return await repo.await_result(job_id)

    got = check(body)
    assert got["state"] == "failed"
    assert "LTspice not found" in got["error"]
