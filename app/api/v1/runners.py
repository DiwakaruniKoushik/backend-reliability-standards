# app/api/v1/runners.py
"""
Simulation runners: pairing a machine, and the job transport it long-polls.

TWO AUDIENCES, TWO CREDENTIALS, AND THEY MUST NOT BE CONFUSED
    The `/runners/...` routes are used by a signed-in person in the browser and
    authenticate with a Supabase JWT. The `/runner/...` routes are used by the
    agent process on someone's laptop and authenticate with a runner token
    issued at pairing. They are kept in one module so the boundary is visible in
    one place, and every route below states which dependency guards it.

    A runner token is deliberately NOT a user token. It can poll for jobs
    dispatched to its own machine and report their results; it cannot read a
    document, list projects, or see anything belonging to the user who paired
    it. If it leaks, what leaks is the ability to receive that user's decks --
    bad, and revocable from the UI without touching their account.

WHY POLLING RATHER THAN THE SERVER CALLING THE LAPTOP
    The laptop has no public address and no inbound ports, and a corporate
    network would drop the connection even if it did. So the agent connects out
    and holds a request open until a job appears or the wait expires. That also
    makes the poll the heartbeat: a machine that is not asking for work is a
    machine that cannot be dispatched to, which is exactly what `online` means.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Annotated, Any, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel

from app.deps import get_db, verify_supabase_token
from app.repositories.runner_installer_repo import RunnerInstallerRepo
from app.repositories.runner_repo import RunnerRepo

logger = logging.getLogger(__name__)
router = APIRouter()

#: Upper bound on how long one poll may hold a connection. Long enough that an
#: idle runner is nearly always already waiting when a job is queued (so pickup
#: looks instant), short enough to sit inside any sane proxy idle timeout.
MAX_POLL_WAIT = 30.0
POLL_TICK = 0.5


# ---------------------------------------------------------------- agent auth --

async def require_runner(
    authorization: Optional[str] = Header(default=None),
    db=Depends(get_db),
) -> dict[str, Any]:
    """Resolve a runner bearer token to its runner record.

    Distinct from verify_supabase_token on purpose: a runner has no Supabase
    identity and must never be able to borrow one.
    """
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(401, "missing runner token")
    runner = await RunnerRepo(db).authenticate(authorization[7:])
    if runner is None:
        raise HTTPException(401, "invalid runner token")
    return runner


# ------------------------------------------------------- user-facing routes --

@router.post("/runners/pairing-code")
async def create_pairing_code(
    user: Annotated[dict, Depends(verify_supabase_token)],
    db=Depends(get_db),
) -> dict[str, Any]:
    """Mint a single-use code for the signed-in user to type into their agent.

    The code is what carries the identity. The agent cannot prove who it belongs
    to, so binding happens here, where the JWT already did.
    """
    return await RunnerRepo(db).create_pairing_code(str(user.get("id", "")))


@router.get("/runners")
async def list_runners(
    user: Annotated[dict, Depends(verify_supabase_token)],
    db=Depends(get_db),
) -> list[dict[str, Any]]:
    """This user's paired machines. Never anyone else's."""
    return await RunnerRepo(db).list_for_user(str(user.get("id", "")))


#: Where a built installer is looked for, most specific first. Set
#: RUNNER_INSTALLER_PATH in the deployment to point at whatever the release
#: pipeline dropped there.
def _installer_path() -> Optional[Path]:
    import os

    explicit = os.getenv("RUNNER_INSTALLER_PATH")
    candidates = [Path(explicit)] if explicit else []
    # A local build, so a developer gets the download without extra setup.
    root = Path(__file__).resolve().parents[3]
    candidates += sorted(
        (root / "packaging" / "Output").glob("SlikworksRunner-Setup-*.exe"),
        reverse=True,
    )
    return next((p for p in candidates if p.is_file()), None)


def _version_from_name(name: str) -> Optional[str]:
    """SlikworksRunner-Setup-1.2.3.exe -> 1.2.3"""
    stem = Path(name).stem
    return stem.rsplit("-", 1)[-1] if "-" in stem else None


@router.get("/runners/installer/info")
async def installer_info(
    user: Annotated[dict, Depends(verify_supabase_token)],
    db=Depends(get_db),
) -> dict[str, Any]:
    """Whether this deployment can hand out the runner, and which build.

    Reported separately from the download itself so the UI can show an honest
    "not published on this server" instead of a button that 404s.

    A PUBLISHED build wins over a local one: on a developer's machine both may
    exist, and the published one is what everybody else is getting.
    """
    published = await RunnerInstallerRepo(db).latest()
    if published:
        meta = published.get("metadata") or {}
        return {"available": True,
                "version": meta.get("version") or _version_from_name(published["filename"]),
                "sizeBytes": published.get("length"),
                "filename": published["filename"],
                "source": "published"}

    path = _installer_path()
    if path is None:
        return {"available": False, "version": None, "sizeBytes": None,
                "filename": None, "source": None}
    return {"available": True, "version": _version_from_name(path.name),
            "sizeBytes": path.stat().st_size, "filename": path.name,
            "source": "local"}


@router.get("/runners/installer")
async def download_installer(
    user: Annotated[dict, Depends(verify_supabase_token)],
    db=Depends(get_db),
):
    """Stream the Windows installer.

    Behind the user's JWT deliberately: this is an internal tool that pairs to
    an account, not a public download, and an unauthenticated binary endpoint is
    a needless thing to expose.
    """
    repo = RunnerInstallerRepo(db)
    published = await repo.latest()
    if published:
        return StreamingResponse(
            repo.open_stream(published["_id"]),
            media_type="application/vnd.microsoft.portable-executable",
            headers={
                "Content-Disposition": f'attachment; filename="{published["filename"]}"',
                "Content-Length": str(published.get("length", "")),
            },
        )

    path = _installer_path()
    if path is None:
        raise HTTPException(
            404,
            "no runner installer is published on this server. Build one with "
            "packaging/build_runner.ps1 and publish it with "
            "scripts/publish_runner_installer.py.",
        )
    return FileResponse(path,
                        media_type="application/vnd.microsoft.portable-executable",
                        filename=path.name)


@router.delete("/runners/{runner_id}")
async def revoke_runner(
    runner_id: str,
    user: Annotated[dict, Depends(verify_supabase_token)],
    db=Depends(get_db),
) -> dict[str, bool]:
    """Unpair a machine. Scoped by owner, so an id alone is not enough."""
    ok = await RunnerRepo(db).delete_runner(runner_id, str(user.get("id", "")))
    if not ok:
        raise HTTPException(404, "unknown runner")
    return {"deleted": True}


# ------------------------------------------------------ agent-facing routes --

class PairRequest(BaseModel):
    code: str
    hostname: str
    capabilities: dict[str, Any] = {}


@router.post("/runner/pair")
async def pair(req: PairRequest, db=Depends(get_db)) -> dict[str, Any]:
    """Redeem a pairing code. The only agent route without a runner token --
    it is how the token is obtained.

    The raw token is returned here and nowhere else; only its digest is stored.
    """
    repo = RunnerRepo(db)
    code = req.code.strip().upper()
    user_id = await repo.redeem_pairing_code(code)
    if user_id is None:
        # Say WHICH of the three things went wrong. "Invalid or expired" sends
        # someone hunting for a typo when the real answer is "make a new one".
        raise HTTPException(400, await repo.explain_code(code))
    runner, token = await repo.create_runner(
        user_id=user_id, hostname=req.hostname.strip() or "unnamed",
        capabilities=req.capabilities)
    logger.info("runner paired: %s (%s) for user %s",
                runner["id"], runner["hostname"], user_id)
    return {"runnerId": runner["id"], "runnerToken": token}


@router.get("/runner/jobs")
async def poll_jobs(
    runner: Annotated[dict, Depends(require_runner)],
    wait: float = 25.0,
    db=Depends(get_db),
) -> Any:
    """Long-poll for the next job; 204 when none arrives within `wait`.

    Every call is also this runner's heartbeat, including the ticks while it is
    waiting -- otherwise a runner that sat idle through a long poll would look
    offline the moment someone tried to dispatch to it.
    """
    repo = RunnerRepo(db)
    await repo.touch(runner["id"])
    await repo.mark_stale()

    loop = asyncio.get_event_loop()
    deadline = loop.time() + max(0.0, min(wait, MAX_POLL_WAIT))
    while True:
        job = await repo.claim_next(runner["id"])
        if job is not None:
            return job
        if loop.time() >= deadline:
            return Response(status_code=204)
        await asyncio.sleep(POLL_TICK)
        await repo.touch(runner["id"])


class ProgressRequest(BaseModel):
    done: int
    total: int


@router.post("/runner/jobs/{job_id}/progress")
async def job_progress(
    job_id: str,
    req: ProgressRequest,
    runner: Annotated[dict, Depends(require_runner)],
    db=Depends(get_db),
) -> dict[str, bool]:
    repo = RunnerRepo(db)
    if not await repo.set_progress(job_id, runner["id"], req.done, req.total):
        raise HTTPException(404, "unknown job")
    await repo.touch(runner["id"])
    return {"ok": True}


class ResultRequest(BaseModel):
    """Measurements only. The runner does not decide anything.

    detected/not-detected and coverage are computed by this service from these
    numbers, so a machine with a different LTspice build changes the physics it
    reports -- which is recorded -- but never the verdict.
    """

    results: list[dict[str, Any]]
    #: Which simulator the runner ran, and its version. Runners have sent both
    #: since the simulator map existed, but they were not declared here, so
    #: pydantic dropped them and a run carried only the deprecated
    #: `ltspiceVersion` (holding whichever simulator's version).
    simulator: Optional[str] = None
    simulatorVersion: Optional[str] = None
    #: Deprecated: the version of whichever simulator ran, for old servers.
    ltspiceVersion: Optional[str] = None
    agentVersion: Optional[str] = None
    hostname: Optional[str] = None


@router.post("/runner/jobs/{job_id}/result")
async def job_result(
    job_id: str,
    req: ResultRequest,
    runner: Annotated[dict, Depends(require_runner)],
    db=Depends(get_db),
) -> dict[str, bool]:
    repo = RunnerRepo(db)
    if not await repo.complete(job_id, runner["id"], req.model_dump()):
        raise HTTPException(404, "unknown job")
    await repo.touch(runner["id"])
    return {"ok": True}


class FailRequest(BaseModel):
    error: str


@router.post("/runner/jobs/{job_id}/fail")
async def job_fail(
    job_id: str,
    req: FailRequest,
    runner: Annotated[dict, Depends(require_runner)],
    db=Depends(get_db),
) -> dict[str, bool]:
    """A job the runner could not execute. Reported rather than left to go stale,
    so the user sees the real reason instead of a ten-minute silence."""
    repo = RunnerRepo(db)
    if not await repo.fail_job(job_id, runner["id"], req.error):
        raise HTTPException(404, "unknown job")
    await repo.touch(runner["id"])
    return {"ok": True}
