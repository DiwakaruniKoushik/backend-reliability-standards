# tests/test_runner_e2e.py
"""A campaign dispatched to a RUNNER and executed there on real LTspice.

This is the path the deployed service actually takes: a Linux container that
cannot run LTspice hands the decks to a paired machine and judges the numbers
that come back. Everything else is already covered by test_fault_simulation_api,
which runs the same campaign in-process -- so what is proved here is that
routing it through a runner changes the ROUTE and not the ANSWER.

WHY A REAL SERVER RATHER THAN TestClient
    TestClient executes background tasks inline, blocking the request that
    queued them. The dispatcher waits for a runner; the runner cannot poll a
    blocked server; the test would deadlock. So uvicorn runs on a real port in a
    thread and the runner talks to it exactly as it would in production.

WHY _discover_locally IS FORCED TO RETURN NONE
    This machine has LTspice, so the service would run the campaign itself and
    never dispatch. Forcing the route's local-discovery seam to report nothing
    reproduces the deployed condition, which is the only condition where the
    runner matters.
"""
from __future__ import annotations

import asyncio
import hashlib
import os
import socket
import threading
import time

import pytest

from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorClient

from app.services.simulators import find_ltspice

FAKE_USER = {"id": "runner-e2e-user", "email": "runner@slikworks.app"}
OTHER_USER = {"id": "someone-else", "email": "other@slikworks.app"}
PROJECT_ID = "proj-runner-1"
DOC_ID = "6a1f0d50deffe78f6ae2ad9b"
TEST_DB = "slikworks_runner_e2e_test"

NET = """* runner e2e
VCC vcc 0 DC 5
Rs vcc nled 100
D1 nled 0 DLED
Rload nled 0 10k
.model DLED D(IS=1e-20 N=2 RS=5)
.tran 1u 1m
.end
"""

COMPONENTS = [
    {
        "_id": "re-rs", "documentId": DOC_ID, "projectId": PROJECT_ID,
        "name": "Rs", "mappingConfirmed": True, "status": "computed", "order": 0,
        "request": {}, "breakdown": {
            "modes": [{"mode": "open_circuit", "label": "Open circuit",
                       "percent": 100.0, "lambda_mode": 50.0}],
            "modes_detail": {"status": "computed",
                             "mode_group": "a7_resistor_metal_film"},
        },
    },
    {
        "_id": "re-d1", "documentId": DOC_ID, "projectId": PROJECT_ID,
        "name": "D1", "mappingConfirmed": True, "status": "computed", "order": 1,
        "request": {}, "breakdown": {
            "modes": [
                {"mode": "short_circuit", "label": "Short circuit",
                 "percent": 60.0, "lambda_mode": 60.0},
                # No circuit representation: stays in the denominator, which is
                # what makes the coverage figure below a real assertion.
                {"mode": "optical_coupling_or_fibre", "label": "Optical coupling",
                 "percent": 40.0, "lambda_mode": 40.0},
            ],
            "modes_detail": {"status": "computed",
                             "mode_group": "a3_led_window_fixed"},
        },
    },
]


def _local_mongo() -> str | None:
    import pymongo

    url = os.getenv("TEST_MONGO_URL", "mongodb://localhost:27017")
    try:
        pymongo.MongoClient(url, serverSelectionTimeoutMS=1500).admin.command("ping")
        return url
    except Exception:                                           # noqa: BLE001
        return None


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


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


@pytest.fixture(scope="module")
def server(mongo_url):
    """A real uvicorn on a real port, with a seeded document and no local LTspice."""
    import asyncio

    import httpx
    import uvicorn

    from app.api.v1 import fault_simulation as fs
    from app.deps import get_db, verify_supabase_token
    from app.main import app

    async def _fake_user():
        return FAKE_USER

    async def _override_db():
        yield AsyncIOMotorClient(mongo_url)[TEST_DB]

    app.dependency_overrides[verify_supabase_token] = _fake_user
    app.dependency_overrides[get_db] = _override_db

    # Reproduce the deployed condition: no simulator on the service itself.
    original_find = fs._discover_locally
    fs._discover_locally = lambda spec: None

    async def seed():
        db = AsyncIOMotorClient(mongo_url)[TEST_DB]
        for c in ("reliability_documents", "reliability_components",
                  "netlist_imports", "runners", "runner_jobs",
                  "runner_pairing_codes", "fault_simulation_runs",
                  "fault_simulation_waves"):
            await db[c].delete_many({})
        await db.reliability_documents.insert_one({
            "_id": ObjectId(DOC_ID), "projectId": PROJECT_ID, "name": "Runner doc",
            "baseNorm": "IEC62380", "operatingNorm": "IEC61709",
            "modesNorm": "IEC61709", "environment": "E2", "status": "draft",
            "version": 1,
        })
        await db.reliability_components.insert_many(COMPONENTS)
        await db.netlist_imports.insert_one({
            "documentId": DOC_ID, "projectId": PROJECT_ID, "filename": "runner.net",
            "content": NET,
            "contentSha256": hashlib.sha256(NET.encode()).hexdigest(),
            "encoding": "utf-8", "sizeBytes": len(NET.encode()),
            "importedBy": FAKE_USER["email"], "statistics": {}, "skipped": [],
            "warnings": [], "createdComponentIds": [],
        })

    asyncio.new_event_loop().run_until_complete(seed())

    port = _free_port()
    cfg = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    srv = uvicorn.Server(cfg)
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()

    base = f"http://127.0.0.1:{port}"
    for _ in range(200):
        try:
            httpx.get(f"{base}/health", timeout=1)
            break
        except Exception:                                       # noqa: BLE001
            time.sleep(0.05)
    else:
        pytest.fail("server did not start")

    yield base

    srv.should_exit = True
    thread.join(timeout=10)
    fs._discover_locally = original_find
    app.dependency_overrides.clear()


def _api(base: str) -> str:
    return f"{base}/api/v1"


def _pair(base: str, hostname: str = "test-box", ltspice: bool = True) -> str:
    """Mint a code as the signed-in user and redeem it as a machine."""
    import httpx

    code = httpx.post(f"{_api(base)}/runners/pairing-code",
                      headers={"Authorization": "Bearer user"},
                      timeout=10).json()["code"]
    from runner import RUNNER_VERSION

    got = httpx.post(f"{_api(base)}/runner/pair", timeout=10, json={
        "code": code, "hostname": hostname,
        "capabilities": {"ltspice": ltspice, "ltspiceVersion": "test",
                         "agentVersion": RUNNER_VERSION},
    })
    got.raise_for_status()
    return got.json()["runnerToken"]


# ---- the gate ---------------------------------------------------------------

def test_without_a_paired_machine_the_campaign_is_refused_up_front(server):
    """Not queued and then failed -- refused, with a reason a user can act on."""
    import httpx

    r = httpx.post(f"{_api(server)}/reliability-standards/{DOC_ID}/simulation",
                   headers={"Authorization": "Bearer user"}, timeout=30,
                   json={"tsettle": 5e-4,
                         "signals": [{"kind": "v", "a": "nled"}]})
    assert r.status_code == 503
    assert "runner" in r.text.lower()


def test_a_published_installer_is_offered_and_downloads_byte_for_byte(server, mongo_url):
    """The download has to be exact.

    A truncated or re-encoded installer still 200s and still looks like a file;
    the user only finds out when Windows refuses it. So the bytes are compared
    against what was published, not just the status code.
    """
    import hashlib

    import httpx

    from app.repositories.runner_installer_repo import RunnerInstallerRepo

    payload = b"MZ" + b"slikworks-installer-payload" * 5000     # ~135 KB
    digest = hashlib.sha256(payload).hexdigest()

    async def publish():
        db = AsyncIOMotorClient(mongo_url)[TEST_DB]
        return await RunnerInstallerRepo(db).publish(
            filename="SlikworksRunner-Setup-9.9.9.exe", data=payload,
            version="9.9.9", published_by="test")

    asyncio.new_event_loop().run_until_complete(publish())
    auth = {"Authorization": "Bearer user"}

    info = httpx.get(f"{_api(server)}/runners/installer/info",
                     headers=auth, timeout=20).json()
    assert info["available"] is True
    assert info["version"] == "9.9.9"
    assert info["sizeBytes"] == len(payload)
    assert info["source"] == "published"

    got = httpx.get(f"{_api(server)}/runners/installer", headers=auth, timeout=60)
    assert got.status_code == 200
    assert hashlib.sha256(got.content).hexdigest() == digest
    assert "SlikworksRunner-Setup-9.9.9.exe" in got.headers["content-disposition"]


def test_the_installer_download_requires_a_session(server):
    """It pairs to an account, so it is not an anonymous binary endpoint.

    The fixture overrides auth for every other test, so that override is lifted
    here -- otherwise this would pass against a route with no dependency at all,
    which is exactly the mistake it exists to catch.
    """
    import httpx

    from app.deps import verify_supabase_token
    from app.main import app

    override = app.dependency_overrides.pop(verify_supabase_token)
    try:
        got = httpx.get(f"{_api(server)}/runners/installer", timeout=20)
    finally:
        app.dependency_overrides[verify_supabase_token] = override
    assert got.status_code == 401


def test_a_machine_without_ltspice_does_not_count_as_available(server):
    """Pairing a Linux box must not make the Simulate button work."""
    import httpx

    _pair(server, hostname="no-ltspice", ltspice=False)
    r = httpx.get(f"{_api(server)}/reliability-standards/{DOC_ID}/simulation/capability",
                  headers={"Authorization": "Bearer user"}, timeout=10)
    body = r.json()
    assert body["simulatorAvailable"] is False
    assert body["runsOn"] is None


# ---- the whole path ---------------------------------------------------------

@pytest.fixture(scope="module")
def runner_result(server):
    """Start a real runner, dispatch a campaign to it, return the finished run.

    Order matters and mirrors reality: a machine is only dispatchable once it
    has checked in, so the runner is polling BEFORE anything is queued. Pairing
    and immediately dispatching would -- correctly -- be refused.
    """
    import tempfile

    import httpx

    if find_ltspice() is None:
        pytest.skip("LTspice not installed")

    token = _pair(server)
    auth = {"Authorization": "Bearer user"}

    from runner import config as rcfg
    from runner.__main__ import run_loop

    cfg = rcfg.RunnerConfig(
        server_url=server, runner_id="x", runner_token=token,
        work_dir=str(tempfile.mkdtemp()), poll_wait=5.0)
    stop = threading.Event()
    thread = threading.Thread(target=run_loop, args=(cfg,),
                              kwargs={"stop": stop}, daemon=True)
    thread.start()

    try:
        # Wait for the first heartbeat -- that is what makes it dispatchable.
        for _ in range(100):
            rows = httpx.get(f"{_api(server)}/runners", headers=auth,
                             timeout=10).json()
            if any(r["online"] and r["hostname"] == "test-box" for r in rows):
                break
            time.sleep(0.1)
        else:
            pytest.fail("the runner never checked in")

        started = httpx.post(
            f"{_api(server)}/reliability-standards/{DOC_ID}/simulation",
            headers=auth, timeout=30,
            json={"tsettle": 5e-4,
                  "signals": [{"kind": "v", "a": "nled"},
                              {"kind": "i", "device": "VCC", "a": "VCC"}]})
        assert started.status_code == 202, started.text
        body = started.json()
        assert body["runnerId"], "the campaign should have been dispatched"
        run_id = body["id"]

        for _ in range(360):
            got = httpx.get(f"{_api(server)}/simulations/{run_id}",
                            headers=auth, timeout=10).json()
            if got["state"] in ("done", "error"):
                yield got
                return
            time.sleep(0.5)
        pytest.fail("the dispatched campaign did not finish")
    finally:
        stop.set()
        thread.join(timeout=15)


def test_the_dispatched_campaign_completes(runner_result):
    assert runner_result["state"] == "done", runner_result.get("error")
    assert runner_result["goldenStatus"] == "ok"
    assert runner_result["goldenMeasures"]["v(nled).dc"] > 1.5


def test_the_runner_produces_the_same_answer_as_running_in_process(runner_result):
    """Routing through a runner changes the route, not the arithmetic.

    Rs:open_circuit (50 FIT) and D1:short_circuit (60 FIT) are both detected;
    D1's 40 FIT optical mode has no circuit representation and stays in the
    denominator. 110 of 150 FIT -- the same weighting the in-process path
    applies in test_fault_simulation_api, on the same seed shape.

    The excluded mode is what makes this an assertion rather than a tautology:
    if a runner-dispatched campaign quietly dropped what it could not simulate,
    coverage would read 100% and look better, not broken.
    """
    runs = {r["label"]: r for r in runner_result["runs"]}
    assert set(runs) == {"Rs:open_circuit", "D1:short_circuit"}
    assert all(r["status"] == "ok" for r in runs.values())
    assert all(r["detected"] for r in runs.values())
    assert runner_result["detectedLambda"] == 110.0
    assert runner_result["totalLambda"] == 150.0
    assert runner_result["coverage"] == pytest.approx(110.0 / 150.0)


def test_the_run_records_which_machine_and_which_ltspice_produced_it(runner_result):
    """Two engineers on different LTspice builds can legitimately disagree.

    That has to be visible ON THE RUN, not inferred afterwards from who happened
    to be logged in -- so the executor's provenance is stored with the numbers.
    """
    where = runner_result["executedOn"]
    assert where["ranOn"] == "runner"
    assert where["runnerId"]
    assert where["simulator"]
    assert where["hostname"] == socket.gethostname()
    # A real version string from the machine that ran it, not a placeholder.
    assert where["ltspiceVersion"]
    assert where["simulatorVersion"]
    assert where["agentVersion"]


def test_waveforms_captured_on_the_runner_are_stored_and_served(server, runner_result):
    """The traces have to survive the trip, or the graphs are empty in
    production while every number looks right."""
    import httpx

    run_id = runner_result["id"]
    auth = {"Authorization": "Bearer user"}
    sigs = httpx.get(f"{_api(server)}/simulations/{run_id}/signals",
                     headers=auth, timeout=10).json()
    assert "v(nled)" in sigs

    fault_id = runner_result["runs"][0]["faultId"]
    wave = httpx.get(
        f"{_api(server)}/simulations/{run_id}/wave/{fault_id}/v%28nled%29",
        headers=auth, timeout=10).json()
    assert len(wave["fault"]["t"]) > 10
    assert wave["golden"] is not None and len(wave["golden"]["t"]) > 10


# --- the whole Altium-availability chain, as the browser sees it -------------

def test_a_runner_advertising_altium_is_reported_available(server):
    """Pair with the REAL pairing payload and read the REAL capability route.

    Every other test in this file invents its own capabilities dict and posts
    that, so the runner's own payload was asserted nowhere and the seam between
    the two halves was never crossed. Two separate bugs lived in that seam at
    once -- the dialog advertised only the default simulator, and the capability
    route looked for an "altiumVersion" key that the model never produces -- and
    a user with Altium installed, freshly re-paired, was told it was
    unavailable. Either bug alone was enough to cause that.

    So this drives the actual chain: build_capabilities() -> POST /runner/pair
    -> stored -> GET /simulators -> the `available` flag the UI renders.
    """
    import httpx

    from runner import pairing

    original = pairing.discovery.discover
    pairing.discovery.discover = lambda cfg=None: {
        "ltspice": "26.0.1.1", "altium": "26.10.1.6"}
    try:
        caps = pairing.build_capabilities()
    finally:
        pairing.discovery.discover = original

    assert caps["simulators"]["altium"] == "26.10.1.6", (
        "the runner did not even advertise Altium; the rest of this test is "
        "meaningless without that")

    auth = {"Authorization": "Bearer user"}
    code = httpx.post(f"{_api(server)}/runners/pairing-code",
                      headers=auth, timeout=10).json()["code"]
    paired = httpx.post(f"{_api(server)}/runner/pair", timeout=10, json={
        "code": code, "hostname": "altium-box", "capabilities": caps,
    })
    paired.raise_for_status()

    # Poll once. A machine only counts as online once it has checked in, which
    # a real runner does every few seconds -- pairing alone leaves `lastSeen`
    # unset, and a runner that paired and then died must NOT be offered work.
    httpx.get(f"{_api(server)}/runner/jobs", params={"wait": 0},
              headers={"Authorization": f"Bearer {paired.json()['runnerToken']}"},
              timeout=10)

    entries = httpx.get(f"{_api(server)}/simulators",
                        headers=auth, timeout=10).json()
    by_name = {e["name"]: e for e in entries}

    assert by_name["altium"]["available"] is True, by_name["altium"]["detail"]
    assert by_name["altium"]["runsOn"] == "runner"
    assert by_name["altium"]["runner"]["hostname"] == "altium-box"
    assert by_name["altium"]["runner"]["version"] == "26.10.1.6"


# --- the runner's execution of a job carrying opPoint (feature 10, D6) -------
#
# The HTTP path above (`runner_result`) never sends `opPoint` -- nothing wires
# the probes into a dispatched campaign yet, that is a later task -- so these
# two exercise the piece THIS task owns directly: the same `execute_job` a
# real runner calls when it pulls a job off the wire, fed a job dict the way
# the server would build one.

def test_execute_job_returns_op_point_for_the_golden_deck(tmp_path):
    """A job carrying opPoint gets a row whose opPoint is filled in."""
    if find_ltspice() is None:
        pytest.skip("LTspice not installed")

    from app.services.operating_point.probes import build_probes
    from app.services.simulators.registry import get
    from runner.jobrunner import execute_job

    probes, save_all = build_probes(NET, get("ltspice").dialect)
    job = {
        "jobId": "op-point-job",
        "decks": [{"faultId": 0, "label": "golden", "netlist": NET}],
        "tsettle": 5e-4,
        "signals": [{"kind": "v", "a": "nled"}],
        "opPoint": [p.model_dump(by_alias=True) for p in probes],
        "opPointSaveAll": save_all,
    }
    rows = execute_job(job, find_ltspice(), tmp_path)
    assert len(rows) == 1 and rows[0]["status"] == "ok", rows[0].get("error")
    assert "Rs" in rows[0]["opPoint"], rows[0]["opPoint"]


def test_execute_job_without_op_point_still_completes(tmp_path):
    """An old-style job with no opPoint key at all still runs fine.

    This is the additive-keys guarantee: a job built before feature 10 (or by
    an unrelated caller that never learned about probes) has no `opPoint` key,
    and `execute_job` must not KeyError on it or add an opPoint the caller
    never asked for.
    """
    if find_ltspice() is None:
        pytest.skip("LTspice not installed")

    from runner.jobrunner import execute_job

    job = {
        "jobId": "no-op-point-job",
        "decks": [{"faultId": 0, "label": "golden", "netlist": NET}],
        "tsettle": 5e-4,
        "signals": [{"kind": "v", "a": "nled"}],
    }
    rows = execute_job(job, find_ltspice(), tmp_path)
    assert len(rows) == 1 and rows[0]["status"] == "ok", rows[0].get("error")
    assert "opPoint" not in rows[0]
