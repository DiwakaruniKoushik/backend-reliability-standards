# tests/test_op_point_ngspice_e2e.py
"""F18 end to end, the way the site runs it: a full simulation on ngspice,
dispatched to a paired runner, fills the document's operating points.

A real uvicorn on a real port with a local Mongo (never the preview DB), the
service forced to have no simulator of its own (the deployed condition, see
test_runner_e2e.py), and a real runner loop executing the decks on ngspice.
The Altium fixture is the one whose operating point was verified on Altium
itself (tests/test_op_point_altium.py), so every asserted number is known:
  C1  U_op = u.peak    = 12 V           Q1  U_op = uce.peak = 0.8366 V
  U1  U_op = supply.avg = 12 V, P_op = 144 mW (1k across 12 V)
  R1  P_op = 124.6 mW                   D1  P_op = 0.70 V * 5.65 mA
Skipped without ngspice (NGSPICE_PATH) or a local mongod.
"""
from __future__ import annotations

import asyncio
import hashlib
import os
import socket
import tempfile
import threading
import time
from pathlib import Path

import pytest
from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorClient

from app.services.simulators.ngspice.engine import find_ngspice

FAKE_USER = {"id": "ngspice-op-user", "email": "ngspice-op@slikworks.app"}
PROJECT_ID = "proj-ngspice-op"
DOC_ID = "6a1f0d50deffe78f6ae2ad18"
TEST_DB = "slikworks_f18_ngspice_op_e2e"
NSX = (Path(__file__).parent / "fixtures" / "altium" / "op_point_demo.nsx").read_text()


def part(cid: str, name: str, cls: str, modes: list[dict], subtype: str = "",
         technology: str = "") -> dict:
    return {
        "_id": ObjectId(cid), "documentId": DOC_ID, "projectId": PROJECT_ID, "name": name,
        "mappingConfirmed": True, "status": "computed",
        "request": {"component": {"component_class": cls, "subtype": subtype,
                                  "technology": technology}},
        "breakdown": {"lambda_op": sum(m["lambda_mode"] for m in modes), "modes": modes,
                      "modes_detail": {"status": "computed", "mode_group": ""}},
    }


def mode(key: str, lam: float, pct: float = 100.0) -> dict:
    return {"mode": key, "label": key, "percent": pct, "lambda_mode": lam}


COMPONENTS = [
    part("6a1f0d50deffe78f6ae2ad01", "R1", "resistor", [mode("open_circuit", 5.0)], "fixed", "metal_film"),
    part("6a1f0d50deffe78f6ae2ad02", "C1", "capacitor", [mode("short_circuit", 4.0)], "ceramic", "class_2"),
    part("6a1f0d50deffe78f6ae2ad03", "D1", "diode", [mode("short_circuit", 3.0)], "general_purpose", "si"),
    part("6a1f0d50deffe78f6ae2ad04", "Q1", "transistor", [mode("short_circuit", 2.0)], "bipolar", "si"),
    part("6a1f0d50deffe78f6ae2ad05", "U1", "analog", [mode("open_circuit", 1.0)], "amplifier", "cmos"),
]


def _local_mongo() -> str | None:
    import pymongo

    url = os.getenv("TEST_MONGO_URL", "mongodb://localhost:27017")
    try:
        pymongo.MongoClient(url, serverSelectionTimeoutMS=1500).admin.command("ping")
        return url
    except Exception:                                           # noqa: BLE001
        return None


MONGO = _local_mongo()
pytestmark = [
    pytest.mark.skipif(find_ngspice() is None, reason="ngspice is not installed here"),
    pytest.mark.skipif(MONGO is None, reason="no local mongod"),
]


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture(scope="module")
def server():
    import httpx
    import uvicorn

    from app.api.v1 import fault_simulation as fs
    from app.deps import get_db, verify_supabase_token
    from app.main import app

    async def _fake_user():
        return FAKE_USER

    async def _override_db():
        yield AsyncIOMotorClient(MONGO)[TEST_DB]

    app.dependency_overrides[verify_supabase_token] = _fake_user
    app.dependency_overrides[get_db] = _override_db
    original_find = fs._discover_locally
    fs._discover_locally = lambda spec: None      # the deployed condition: no local simulator

    async def seed():
        client = AsyncIOMotorClient(MONGO)
        await client.drop_database(TEST_DB)
        db = client[TEST_DB]
        await db.reliability_documents.insert_one({
            "_id": ObjectId(DOC_ID), "projectId": PROJECT_ID, "name": "F18 doc",
            "baseNorm": "IEC62380", "operatingNorm": "IEC61709", "modesNorm": "IEC61709",
            "environment": "E2", "status": "draft", "version": 1,
        })
        await db.reliability_components.insert_many(
            [{**c, "order": i} for i, c in enumerate(COMPONENTS)])
        await db.netlist_imports.insert_one({
            "documentId": DOC_ID, "projectId": PROJECT_ID, "filename": "op_point_demo.nsx",
            "content": NSX, "contentSha256": hashlib.sha256(NSX.encode()).hexdigest(),
            "encoding": "utf-8", "sizeBytes": len(NSX.encode()),
            "importedBy": FAKE_USER["email"], "statistics": {}, "skipped": [],
            "warnings": [], "createdComponentIds": [],
        })

    asyncio.new_event_loop().run_until_complete(seed())
    port = _free_port()
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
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
    import pymongo
    pymongo.MongoClient(MONGO).drop_database(TEST_DB)


@pytest.fixture(scope="module")
def finished_run(server):
    """Pair an ngspice runner, start a FULL simulation on ngspice, wait for it."""
    import httpx

    from runner import RUNNER_VERSION
    from runner import config as rcfg
    from runner.__main__ import run_loop

    api, auth = f"{server}/api/v1", {"Authorization": "Bearer user"}
    code = httpx.post(f"{api}/runners/pairing-code", headers=auth, timeout=10).json()["code"]
    paired = httpx.post(f"{api}/runner/pair", timeout=10, json={
        "code": code, "hostname": "ngspice-box",
        "capabilities": {"simulators": {"ngspice": "47"}, "agentVersion": RUNNER_VERSION}})
    paired.raise_for_status()

    cfg = rcfg.RunnerConfig(server_url=server, runner_id="x",
                            runner_token=paired.json()["runnerToken"],
                            work_dir=tempfile.mkdtemp(), poll_wait=5.0)
    stop = threading.Event()
    thread = threading.Thread(target=run_loop, args=(cfg,), kwargs={"stop": stop}, daemon=True)
    thread.start()
    try:
        for _ in range(100):
            rows = httpx.get(f"{api}/runners", headers=auth, timeout=10).json()
            if any(r["online"] and r["hostname"] == "ngspice-box" for r in rows):
                break
            time.sleep(0.1)
        else:
            pytest.fail("the runner never checked in")

        started = httpx.post(
            f"{api}/reliability-standards/{DOC_ID}/simulation", headers=auth, timeout=30,
            json={"tsettle": 1e-4, "simulator": "ngspice",
                  "signals": [{"kind": "v", "a": "A"}, {"kind": "v", "a": "C"}]})
        assert started.status_code == 202, started.text
        body = started.json()
        assert body["runnerId"], "the campaign should have been dispatched to the runner"
        for _ in range(240):
            got = httpx.get(f"{api}/simulations/{body['id']}", headers=auth, timeout=10).json()
            if got["state"] in ("done", "error"):
                return got
            time.sleep(0.5)
        pytest.fail("the campaign did not finish")
    finally:
        stop.set()
        thread.join(timeout=15)


def _components() -> dict[str, dict]:
    import pymongo
    db = pymongo.MongoClient(MONGO)[TEST_DB]
    return {c["name"]: c for c in db.reliability_components.find({"documentId": DOC_ID})}


def test_the_full_campaign_ran_on_ngspice_with_faults(finished_run):
    assert finished_run["state"] == "done", finished_run.get("error")
    assert finished_run["executedOn"]["simulator"] == "ngspice"
    assert finished_run["goldenStatus"] == "ok"
    assert finished_run["runs"], "a full simulation injects faults, not only the golden deck"


def test_the_run_reports_a_measured_operating_point(finished_run):
    assert finished_run["opPointStatus"] == "ok"
    op = finished_run["opPoint"]
    assert {"R1", "C1", "D1", "Q1", "M1", "U1"} <= set(op)
    assert op["U1"]["q"]["p.avg"] == pytest.approx(0.144, rel=1e-4)
    # Every typed row matched a probe; M1 has no row, which is not a warning.
    assert not [w for w in finished_run["opPointWarnings"] if "not found" in w]


def test_the_acceleration_fields_are_filled_from_the_golden_run(finished_run):
    comps = _components()
    run_id = finished_run["id"]

    def field(name: str, key: str) -> dict:
        f = (comps[name].get("operatingPoint") or {}).get(key)
        assert f is not None, f"{name} has no {key}: {comps[name].get('operatingPoint')}"
        assert f["source"] == "golden" and f["runId"] == run_id
        return f

    assert field("C1", "uOp")["value"] == pytest.approx(12.0, rel=1e-4)
    assert field("C1", "uOp")["stat"] == "u.peak"
    assert field("Q1", "uOp")["value"] == pytest.approx(0.8366, rel=1e-3)
    assert field("Q1", "pOp")["value"] == pytest.approx(0.009433, rel=1e-3)
    assert field("U1", "uOp")["value"] == pytest.approx(12.0, rel=1e-4)
    assert field("U1", "pOp")["value"] == pytest.approx(0.144, rel=1e-4)
    assert field("R1", "pOp")["value"] == pytest.approx(0.124621, rel=1e-3)
    assert field("D1", "pOp")["value"] == pytest.approx(0.70 * 0.00565, rel=1e-2)
