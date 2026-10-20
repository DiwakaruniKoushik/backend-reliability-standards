# app/repositories/runner_repo.py
"""
Mongo store for simulation runners and the jobs dispatched to them.

Pure persistence: no HTTP, no Pydantic, no simulator. Stores and returns plain
dicts already API-shaped, like the other repos here.

THREE COLLECTIONS
    runner_pairing_codes  short-lived, single-use codes minted by a signed-in
                          user and redeemed once by a machine
    runners               paired machines: owner, hostname, capabilities, and
                          the SHA-256 of the bearer token (never the token)
    runner_jobs           campaigns queued for a runner, with the deck payload

WHY THE TOKEN IS ONLY EVER STORED HASHED
    A runner token authorises executing decks on someone's machine. Storing it
    in the clear would make a database dump directly usable, so the raw value is
    returned exactly once at pairing and only its digest is kept -- the same
    reasoning as a password hash, and the same consequence: a lost token is
    re-paired, not recovered.

WHY CLAIMING IS A SINGLE ATOMIC UPDATE
    Two runners owned by the same user long-poll simultaneously and will race
    for the same queued job. `find_one_and_update` filtered on the state the row
    must still be in makes the claim the same operation as the read, so exactly
    one poller can win. Selecting first and updating afterwards would let both
    read `queued` and both proceed -- the campaign would run twice and the
    second result would silently overwrite the first.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from bson import ObjectId
from bson.errors import InvalidId
from motor.motor_asyncio import AsyncIOMotorDatabase, AsyncIOMotorGridFSBucket

from app.models.runner import RunnerCapabilities

CODE_COLLECTION = "runner_pairing_codes"
RUNNER_COLLECTION = "runners"
JOB_COLLECTION = "runner_jobs"
#: GridFS bucket holding finished jobs' results (too large for a document).
RESULT_BUCKET = "runner_job_results"

#: Pairing codes are read aloud or copied between two windows, so they are short
#: and unambiguous: no O/0, no I/1/L.
_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
CODE_LENGTH = 8

#: How long a pairing code stays valid.
#:
#: Thirty minutes, not ten. The window has to cover what the user actually does
#: with the code -- download an installer, install it, launch it, find the
#: window, type eight characters -- and ten minutes expired mid-setup on the
#: first real attempt. The code is single-use and scoped to receiving one user's
#: simulation jobs, so a longer window costs very little.
CODE_TTL_SECONDS = 1800

#: A runner heartbeats on every poll. Longer than the poll wait, so a runner
#: mid-request is never briefly reported offline.
ONLINE_WINDOW_SECONDS = 90

#: A claimed job whose runner stops reporting goes back on the queue. It must be
#: longer than the LONGEST a single deck can take, because the runner reports
#: progress only between decks and goes quiet for the whole of a deck: with a
#: golden bounded at 600 s and a fault at 6x it (~3600 s), a mid-deck gap of
#: nearly an hour is legitimate. Anything shorter reaps a live campaign and --
#: with a second runner idle and polling -- lets it re-claim and re-run the job.
#: Kept in step with the dispatcher's stall timeout (executors.AGENT_STALL_TIMEOUT).
STALE_AFTER_SECONDS = 3900


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    """Re-attach UTC to a datetime read back from Mongo.

    BSON stores dates as UTC milliseconds with no offset, and Motor hands them
    back NAIVE unless the client was built with tz_aware=True -- which is the
    caller's choice, not this repo's. Comparing one of those against an aware
    now() raises TypeError, so every stored date is normalised on the way out
    rather than trusting the client's configuration.
    """
    if dt is None or dt.tzinfo is not None:
        return dt
    return dt.replace(tzinfo=timezone.utc)


def _iso(dt: Optional[datetime]) -> Optional[str]:
    dt = _as_utc(dt)
    return dt.isoformat() if dt else None


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class RunnerRepo:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.codes = db[CODE_COLLECTION]
        self.runners = db[RUNNER_COLLECTION]
        self.jobs = db[JOB_COLLECTION]
        self._db = db

    # -- helpers --------------------------------------------------------------

    @staticmethod
    def _oid(value: str) -> Optional[ObjectId]:
        try:
            return ObjectId(value)
        except (InvalidId, TypeError):
            return None

    @staticmethod
    def _runner_api(doc: dict[str, Any], now: Optional[datetime] = None) -> dict[str, Any]:
        """Shape a runner for the API. Never includes the token digest."""
        now = now or _now()
        seen = _as_utc(doc.get("lastSeen"))
        return {
            "id": str(doc["_id"]),
            "userId": doc.get("userId", ""),
            "hostname": doc.get("hostname", ""),
            # Normalised on the way OUT, not on the way in: machines paired
            # before the simulators map existed have the old flags stored in
            # Mongo and will not re-pair just because the server changed. Reading
            # them through the model fills the map in, so dispatch can filter on
            # one shape without a migration or a stranded machine.
            "capabilities": RunnerCapabilities.model_validate(
                doc.get("capabilities") or {}).model_dump(by_alias=True),
            "createdAt": _iso(doc.get("createdAt")),
            "lastSeen": _iso(seen),
            "online": bool(seen) and (now - seen) < timedelta(
                seconds=ONLINE_WINDOW_SECONDS),
        }

    # -- pairing --------------------------------------------------------------

    async def create_pairing_code(self, user_id: str) -> dict[str, Any]:
        """Mint a single-use code for this user.

        The code carries the owner, so redeeming it is what binds the machine to
        the user. The machine never sends a user identity of its own -- it has
        no way to prove one.
        """
        code = "".join(secrets.choice(_ALPHABET) for _ in range(CODE_LENGTH))
        expires = _now() + timedelta(seconds=CODE_TTL_SECONDS)
        await self.codes.insert_one({
            "code": code,
            "userId": user_id,
            "expiresAt": expires,
            # Kept for a day AFTER it stops working, and the TTL index runs off
            # this rather than expiresAt. An expired row that has already been
            # deleted is indistinguishable from one that never existed, so the
            # user gets "invalid code" when the truth is "you took too long" --
            # which sends them looking for a typo that is not there.
            "purgeAt": expires + timedelta(days=1),
            "usedAt": None,
            "createdAt": _now(),
        })
        return {"code": code, "expiresAt": _iso(expires)}

    async def explain_code(self, code: str) -> str:
        """Why a redeem failed, in words the user can act on.

        Only called on the failure path, so the cost of a second lookup buys a
        message that distinguishes the three cases people actually hit.
        """
        doc = await self.codes.find_one({"code": code})
        if doc is None:
            return ("that pairing code is not recognised -- check for a typo, "
                    "or create a new one in the web app")
        if doc.get("usedAt") is not None:
            return ("that pairing code has already been used. Codes work once; "
                    "create a new one in the web app to connect another machine")
        return ("that pairing code has expired. Create a new one in the web app "
                "-- they are valid for 30 minutes")

    async def redeem_pairing_code(self, code: str) -> Optional[str]:
        """Consume a code, returning the user it belongs to.

        Marking used and reading the owner are one update, so two machines
        racing the same code cannot both pair.
        """
        doc = await self.codes.find_one_and_update(
            {"code": code, "usedAt": None, "expiresAt": {"$gt": _now()}},
            {"$set": {"usedAt": _now()}},
        )
        return doc["userId"] if doc else None

    async def create_runner(self, *, user_id: str, hostname: str,
                            capabilities: dict[str, Any]) -> tuple[dict[str, Any], str]:
        """Register a machine. Returns (runner, RAW token) -- token not stored."""
        token = secrets.token_urlsafe(32)
        doc = {
            "userId": user_id,
            "hostname": hostname,
            "capabilities": capabilities,
            "tokenHash": _hash(token),
            "createdAt": _now(),
            "lastSeen": None,
        }
        res = await self.runners.insert_one(doc)
        doc["_id"] = res.inserted_id
        return self._runner_api(doc), token

    async def authenticate(self, token: str) -> Optional[dict[str, Any]]:
        """Resolve a raw bearer token to its runner, or None."""
        doc = await self.runners.find_one({"tokenHash": _hash(token)})
        return self._runner_api(doc) if doc else None

    async def touch(self, runner_id: str) -> None:
        """Heartbeat. Every poll is one, which is what drives `online`."""
        oid = self._oid(runner_id)
        if oid is not None:
            await self.runners.update_one({"_id": oid},
                                          {"$set": {"lastSeen": _now()}})

    async def list_for_user(self, user_id: str) -> list[dict[str, Any]]:
        now = _now()
        cur = self.runners.find({"userId": user_id}).sort("createdAt", -1)
        return [self._runner_api(d, now) async for d in cur]

    async def online_for_user(self, user_id: str) -> list[dict[str, Any]]:
        """This user's runners that are polling AND can run LTspice.

        Both halves still matter: a machine that is awake but has no simulator
        at all cannot take any job, and offering it one would fail at execution
        instead of being reported honestly up front.

        But WHICH simulator is the caller's filter, not this one. A machine that
        is useless for one tool may be exactly right for another, and excluding
        it here would hide it from every dispatch rather than only the one it
        cannot serve.
        """
        cutoff = _now() - timedelta(seconds=ONLINE_WINDOW_SECONDS)
        cur = self.runners.find({
            "userId": user_id,
            "lastSeen": {"$gt": cutoff},
        }).sort("lastSeen", -1)
        # Filtered after normalisation rather than in the query: a machine
        # paired before the map existed has only the legacy flags stored, and a
        # Mongo query over the map would not see it.
        return [r for r in [self._runner_api(d) async for d in cur]
                if r["capabilities"].get("simulators")]

    async def delete_runner(self, runner_id: str, user_id: str) -> bool:
        """Revoke. Scoped by owner so an id alone is not enough to unpair."""
        oid = self._oid(runner_id)
        if oid is None:
            return False
        res = await self.runners.delete_one({"_id": oid, "userId": user_id})
        return res.deleted_count == 1

    # -- jobs -----------------------------------------------------------------

    async def enqueue(self, *, runner_id: str, run_id: str, user_id: str,
                      payload: dict[str, Any]) -> str:
        res = await self.jobs.insert_one({
            "runnerId": runner_id,
            "runId": run_id,
            "userId": user_id,
            "state": "queued",
            "payload": payload,
            "result": None,
            "error": None,
            "done": 0,
            "total": len(payload.get("decks") or []),
            "createdAt": _now(),
            "updatedAt": _now(),
        })
        return str(res.inserted_id)

    async def claim_next(self, runner_id: str) -> Optional[dict[str, Any]]:
        """Atomically take the oldest queued-or-stale job for this runner."""
        doc = await self.jobs.find_one_and_update(
            {"runnerId": runner_id, "state": {"$in": ["queued", "stale"]}},
            {"$set": {"state": "claimed", "updatedAt": _now()}},
            sort=[("createdAt", 1)],
            return_document=True,
        )
        if doc is None:
            return None
        payload = dict(doc.get("payload") or {})
        payload["jobId"] = str(doc["_id"])
        return payload

    async def mark_stale(self) -> int:
        """Requeue jobs whose runner stopped reporting."""
        res = await self.jobs.update_many(
            {"state": {"$in": ["claimed", "running"]},
             "updatedAt": {"$lt": _now() - timedelta(seconds=STALE_AFTER_SECONDS)}},
            {"$set": {"state": "stale", "updatedAt": _now()}},
        )
        return res.modified_count

    async def get_job(self, job_id: str, runner_id: str) -> Optional[dict[str, Any]]:
        """Fetch a job, scoped to the runner that holds it.

        A runner may only touch jobs dispatched to it; the id is not a
        capability on its own.
        """
        oid = self._oid(job_id)
        if oid is None:
            return None
        doc = await self.jobs.find_one({"_id": oid, "runnerId": runner_id})
        if doc is None:
            return None
        out = dict(doc)
        out["id"] = str(out.pop("_id"))
        return out

    async def set_progress(self, job_id: str, runner_id: str,
                           done: int, total: int) -> bool:
        oid = self._oid(job_id)
        if oid is None:
            return False
        res = await self.jobs.update_one(
            {"_id": oid, "runnerId": runner_id},
            {"$set": {"state": "running", "done": done, "total": total,
                      "updatedAt": _now()}},
        )
        return res.matched_count == 1

    async def complete(self, job_id: str, runner_id: str,
                       result: dict[str, Any]) -> bool:
        oid = self._oid(job_id)
        if oid is None:
            return False
        # The result carries every deck's decimated waveforms, so a campaign of
        # a few dozen decks (sweep variants add one each) passes MongoDB's 16 MB
        # document limit and the update fails with DocumentTooLarge. It is
        # stored gzip-compressed in GridFS instead, with only its id on the job.
        if await self.jobs.count_documents({"_id": oid, "runnerId": runner_id}) == 0:
            return False
        blob = gzip.compress(json.dumps(result, default=str).encode("utf-8"))
        file_id = await self._results_bucket().upload_from_stream(
            f"job-{job_id}.json.gz", blob, metadata={"jobId": job_id})
        res = await self.jobs.update_one(
            {"_id": oid, "runnerId": runner_id},
            {"$set": {"state": "done", "result": None, "resultFileId": file_id,
                      "updatedAt": _now()}},
        )
        return res.matched_count == 1

    async def fail_job(self, job_id: str, runner_id: str, error: str) -> bool:
        oid = self._oid(job_id)
        if oid is None:
            return False
        res = await self.jobs.update_one(
            {"_id": oid, "runnerId": runner_id},
            {"$set": {"state": "failed", "error": error[:2000],
                      "updatedAt": _now()}},
        )
        return res.matched_count == 1

    async def job_status(self, job_id: str) -> Optional[dict[str, Any]]:
        """Everything the DISPATCHER needs while a job is in flight.

        Not runner-scoped, unlike get_job: this is read by the service that
        queued the work, which is not the runner and holds no runner token.
        """
        oid = self._oid(job_id)
        if oid is None:
            return None
        doc = await self.jobs.find_one(
            {"_id": oid}, {"payload": 0})           # the decks are not needed
        if doc is None:
            return None
        return {
            "id": str(doc["_id"]),
            "state": doc.get("state"),
            "done": doc.get("done", 0),
            "total": doc.get("total", 0),
            "result": await self._load_result(doc),
            "error": doc.get("error"),
        }

    async def await_result(self, job_id: str) -> Optional[dict[str, Any]]:
        """One poll of a dispatched job's terminal state. Caller does the waiting.

        Returns None while the job is still in flight, so the caller can also
        surface progress rather than blocking blindly on a result.
        """
        oid = self._oid(job_id)
        if oid is None:
            return None
        doc = await self.jobs.find_one({"_id": oid})
        if doc is None:
            return {"state": "failed", "error": "job disappeared"}
        if doc["state"] in ("done", "failed"):
            return {"state": doc["state"], "result": await self._load_result(doc),
                    "error": doc.get("error")}
        return None

    async def _load_result(self, doc: dict[str, Any]) -> Optional[dict[str, Any]]:
        """A job's result: from GridFS when `complete` stored it there, else the
        inline `result` of a job written before results moved out."""
        file_id = doc.get("resultFileId")
        if file_id is None:
            return doc.get("result")
        stream = await self._results_bucket().open_download_stream(file_id)
        return json.loads(gzip.decompress(await stream.read()))

    def _results_bucket(self) -> AsyncIOMotorGridFSBucket:
        return AsyncIOMotorGridFSBucket(self._db, bucket_name=RESULT_BUCKET)
