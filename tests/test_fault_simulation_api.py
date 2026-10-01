# tests/test_fault_simulation_api.py
"""
The fault-simulation routes over HTTP: router -> service -> repo -> Mongo,
and a real LTspice campaign driven end to end through the API.

Follows the fleet pattern used by the document/component route tests: auth and
db are overridden and Mongo is real.

It differs in ONE way, deliberately. Those modules skip entirely when Docker is
unavailable, which on a normal dev box means these routes would never actually
be exercised. Here a local mongod is preferred, a testcontainer is the fallback,
and only the absence of both skips. The campaign tests skip additionally where
LTspice is absent, since that genuinely cannot be provisioned on demand.

Seeded directly into Mongo rather than through parse-netlist: that route invokes
an LLM classifier for unresolved parts, which would make these tests depend on a
network call and an API key to prove something unrelated.
"""

from __future__ import annotations

import hashlib
import os
import time

import pytest

from bson import ObjectId  # noqa: E402
from motor.motor_asyncio import AsyncIOMotorClient  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.deps import get_db, verify_supabase_token  # noqa: E402
from app.main import app  # noqa: E402
from app.services.simulators import find_ltspice  # noqa: E402

FAKE_USER = {"id": "sim-test-user", "email": "tester@slikworks.app"}
PROJECT_ID = "proj-sim-1"
DOC_ID = "6a1f0d50deffe78f6ae2ad9a"

NET = """* api e2e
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
        "_id": "c-rs", "documentId": DOC_ID, "projectId": PROJECT_ID,
        "name": "Rs", "mappingConfirmed": True, "status": "computed", "order": 0,
        "request": {}, "breakdown": {
            "modes": [{"mode": "open_circuit", "label": "Open circuit",
                       "percent": 100.0, "lambda_mode": 50.0}],
            "modes_detail": {"status": "computed",
                             "mode_group": "a7_resistor_metal_film"},
        },
    },
    {
        "_id": "c-d1", "documentId": DOC_ID, "projectId": PROJECT_ID,
        "name": "D1", "mappingConfirmed": True, "status": "computed", "order": 1,
        "request": {}, "breakdown": {
            "modes": [
                {"mode": "short_circuit", "label": "Short circuit",
                 "percent": 60.0, "lambda_mode": 60.0},
                # No circuit representation -- must stay in the denominator.
                {"mode": "optical_coupling_or_fibre", "label": "Optical coupling",
                 "percent": 40.0, "lambda_mode": 40.0},
            ],
            "modes_detail": {"status": "computed",
                             "mode_group": "a3_led_window_fixed"},
        },
    },
    {
        # Unconfirmed: its Annex A table came from a classification nobody
        # checked, so it must not be simulated by default.
        "_id": "c-load", "documentId": DOC_ID, "projectId": PROJECT_ID,
        "name": "Rload", "mappingConfirmed": False, "status": "computed",
        "order": 2, "request": {}, "breakdown": {
            "modes": [{"mode": "open_circuit", "label": "Open circuit",
                       "percent": 100.0, "lambda_mode": 10.0}],
            "modes_detail": {"status": "computed",
                             "mode_group": "a7_resistor_metal_film"},
        },
    },
]


# A second, separate document for the adjustable-drift tests (feature 12): a
# plain resistor whose only mode is `drift`. Kept apart from DOC_ID/COMPONENTS
# above because those assert an EXACT set of planned faults and an exact
# lambda accounting -- adding a drift-capable row there would change both.
DOC2_ID = "6a1f0d50deffe78f6ae2ad9c"

NET2 = """* drift doc
VCC vcc 0 DC 5
R1 vcc nout 10k
Rload nout 0 10k
.tran 1u 1m
.end
"""

COMPONENTS2 = [
    {
        "_id": "c-r1", "documentId": DOC2_ID, "projectId": PROJECT_ID,
        "name": "R1", "mappingConfirmed": True, "status": "computed", "order": 0,
        "request": {}, "breakdown": {
            "modes": [{"mode": "drift", "label": "Drift",
                       "percent": 100.0, "lambda_mode": 20.0}],
            "modes_detail": {"status": "computed",
                             "mode_group": "a7_resistor_metal_film"},
        },
    },
]


TEST_DB = "slikworks_fault_sim_test"


def _local_mongo() -> str | None:
    """A local mongod, if one is listening. Cheaper than a container and does
    not need Docker running -- which it often is not on a dev box."""
    import pymongo

    url = os.getenv("TEST_MONGO_URL", "mongodb://localhost:27017")
    try:
        pymongo.MongoClient(url, serverSelectionTimeoutMS=1500).admin.command("ping")
        return url
    except Exception:                                           # noqa: BLE001
        return None


@pytest.fixture(scope="module")
def mongo_url():
    """Prefer a local mongod; fall back to a testcontainer; skip if neither.

    Skipping outright when Docker is down would mean these routes are never
    exercised on a normal dev machine, which is where they most need checking.
    """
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
def client(mongo_url):
    conn = mongo_url

    async def _fake_user():
        return FAKE_USER

    async def _override_db():
        db = AsyncIOMotorClient(conn)[TEST_DB]
        yield db

    app.dependency_overrides[verify_supabase_token] = _fake_user
    app.dependency_overrides[get_db] = _override_db

    # Seed: a document, its components, and the netlist they came from.
    import asyncio

    async def seed():
        db = AsyncIOMotorClient(conn)[TEST_DB]
        await db.reliability_documents.delete_many({})
        await db.reliability_components.delete_many({})
        await db.netlist_imports.delete_many({})
        # ObjectId, not the string: the document repo looks rows up by
        # ObjectId(document_id), so a string _id would never match.
        await db.reliability_documents.insert_one({
            "_id": ObjectId(DOC_ID), "projectId": PROJECT_ID, "name": "Sim doc",
            "baseNorm": "IEC62380", "operatingNorm": "IEC61709",
            "modesNorm": "IEC61709", "environment": "E2", "status": "draft",
            "version": 1,
        })
        await db.reliability_components.insert_many(COMPONENTS)
        await db.netlist_imports.insert_one({
            "documentId": DOC_ID, "projectId": PROJECT_ID, "filename": "e2e.net",
            "content": NET,
            "contentSha256": hashlib.sha256(NET.encode()).hexdigest(),
            "encoding": "utf-8", "sizeBytes": len(NET.encode()),
            "importedBy": FAKE_USER["email"], "statistics": {}, "skipped": [],
            "warnings": [], "createdComponentIds": [],
            "createdAt": "2026-08-05T00:00:00+00:00",
        })

        await db.reliability_documents.insert_one({
            "_id": ObjectId(DOC2_ID), "projectId": PROJECT_ID, "name": "Drift doc",
            "baseNorm": "IEC62380", "operatingNorm": "IEC61709",
            "modesNorm": "IEC61709", "environment": "E2", "status": "draft",
            "version": 1,
        })
        await db.reliability_components.insert_many(COMPONENTS2)
        await db.netlist_imports.insert_one({
            "documentId": DOC2_ID, "projectId": PROJECT_ID, "filename": "drift.net",
            "content": NET2,
            "contentSha256": hashlib.sha256(NET2.encode()).hexdigest(),
            "encoding": "utf-8", "sizeBytes": len(NET2.encode()),
            "importedBy": FAKE_USER["email"], "statistics": {}, "skipped": [],
            "warnings": [], "createdComponentIds": [],
            "createdAt": "2026-08-05T00:00:00+00:00",
        })

    asyncio.run(seed())

    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


BASE = f"/api/v1/reliability-standards/{DOC_ID}"
BASE2 = f"/api/v1/reliability-standards/{DOC2_ID}"


# ---- capability -------------------------------------------------------------

def test_capability_separates_no_netlist_from_no_simulator(client):
    r = client.get(f"{BASE}/simulation/capability")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["hasNetlist"] is True
    # Whether LTspice is present is a property of THIS machine, not the document.
    assert body["simulatorAvailable"] == (find_ltspice() is not None)


def test_a_document_with_no_netlist_reports_it_rather_than_failing(client):
    r = client.get("/api/v1/reliability-standards/no-such-doc/simulation/capability")
    assert r.status_code == 200
    assert r.json()["hasNetlist"] is False


# ---- plan -------------------------------------------------------------------

@pytest.fixture(scope="module")
def plan(client):
    r = client.post(f"{BASE}/simulation/plan")
    assert r.status_code == 200, r.text
    return r.json()


def test_the_plan_lists_only_injectable_faults(plan):
    assert sorted(f["label"] for f in plan["faults"]) == [
        "D1:short_circuit", "Rs:open_circuit"]


def test_the_unconfirmed_row_is_excluded_with_that_reason(plan):
    e = next(e for e in plan["excluded"] if e["designator"] == "Rload")
    assert e["reason"] == "not_confirmed"


def test_the_optical_mode_is_excluded_as_not_representable(plan):
    e = next(e for e in plan["excluded"]
             if e["mode"] == "optical_coupling_or_fibre")
    assert e["reason"] == "not_representable"
    assert e["lambdaMode"] == 40.0


def test_the_plan_states_what_share_it_can_examine(plan):
    assert plan["injectableLambda"] == 110.0
    assert plan["excludedLambda"] == 50.0        # 40 optical + 10 unconfirmed
    assert plan["totalLambda"] == 160.0


def test_confirmation_can_be_waived_by_query(client):
    r = client.post(f"{BASE}/simulation/plan?require_confirmed=false")
    labels = sorted(f["label"] for f in r.json()["faults"])
    assert "Rload:open_circuit" in labels


# ---- the adjustable drift size (feature 12) ----------------------------------

def test_drift_pct_in_the_body_changes_the_fault_label(client):
    r = client.post(f"{BASE2}/simulation/plan", json={"driftPct": -20})
    assert r.status_code == 200, r.text
    labels = [f["label"] for f in r.json()["faults"]]
    assert labels == ["R1:drift[pct=-20]"]


def test_the_query_form_still_works_with_no_body(client):
    r = client.post(f"{BASE2}/simulation/plan?supply_net=vcc")
    assert r.status_code == 200, r.text
    labels = [f["label"] for f in r.json()["faults"]]
    assert labels == ["R1:drift[pct=50]"]


def test_a_zero_drift_pct_is_rejected(client):
    r = client.post(f"{BASE2}/simulation/plan", json={"driftPct": 0})
    assert r.status_code == 422
    assert "-99 and +99" in r.text


def test_an_out_of_range_override_is_rejected(client):
    r = client.post(f"{BASE2}/simulation/plan",
                    json={"driftOverrides": {"c-r1": 100}})
    assert r.status_code == 422
    assert "-99 and +99" in r.text
    # Minor 4 / D5: the message names the PART the bad override belongs to,
    # not just the rule it broke.
    assert "driftOverrides[c-r1]" in r.text


def test_the_campaign_drift_pct_message_is_unchanged_by_the_override_naming(client):
    # The campaign-level field keeps its plain message -- there is no part to
    # name, so it must not read "driftOverrides[...]".
    r = client.post(f"{BASE2}/simulation/plan", json={"driftPct": 0})
    assert r.status_code == 422
    assert "driftOverrides" not in r.text


def test_a_body_only_plan_request_uses_the_bodys_supply_net(client):
    # No query string at all -- the body alone must select the supply net
    # (feature 12, D4): a stuck-at-1 fault is held at it, and the plan's own
    # supplyNet reports it.
    r = client.post(f"{BASE2}/simulation/plan", json={"supplyNet": "vcc"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["supplyNet"] == "vcc"


def test_the_run_stores_the_drift_settings(client):
    r = client.post(f"{BASE2}/simulation", json={
        "tsettle": 5e-4,
        "signals": [{"kind": "v", "a": "nout"}],
        "driftPct": -20,
        "driftOverrides": {"c-r1": 30},
    })
    assert r.status_code == 202, r.text
    run_id = r.json()["id"]
    got = client.get(f"/api/v1/simulations/{run_id}").json()
    assert got["settings"]["driftPct"] == -20
    assert got["settings"]["driftOverrides"] == {"c-r1": 30}


# ---- preview ----------------------------------------------------------------

def test_preview_returns_the_faulted_deck(client):
    r = client.post(f"{BASE}/simulation/preview",
                    json={"designator": "Rs", "mode": "open_circuit"})
    assert r.status_code == 200, r.text
    net = r.json()["netlist"]
    assert "Rs_pin0_open" in net
    assert ".tran" in net          # the deck's own analysis, carried through


def test_preview_of_an_impossible_fault_explains_itself(client):
    r = client.post(f"{BASE}/simulation/preview",
                    json={"designator": "D1", "mode": "no_display"})
    assert r.status_code == 422
    assert "no circuit representation" in r.json()["detail"]


# ---- the campaign -----------------------------------------------------------

@pytest.fixture(scope="module")
def finished_run(client):
    if find_ltspice() is None:
        pytest.skip("LTspice not installed")
    r = client.post(f"{BASE}/simulation", json={
        "tsettle": 5e-4,
        "signals": [{"kind": "v", "a": "nled"},
                    {"kind": "i", "device": "VCC", "a": "VCC"}],
    })
    assert r.status_code == 202, r.text
    run_id = r.json()["id"]

    for _ in range(240):
        got = client.get(f"/api/v1/simulations/{run_id}").json()
        if got["state"] in ("done", "error"):
            return got
        time.sleep(0.5)
    pytest.fail("simulation did not finish in time")


def test_the_campaign_completes(finished_run):
    assert finished_run["state"] == "done", finished_run.get("error")
    assert finished_run["goldenStatus"] == "ok"
    assert finished_run["goldenMeasures"]["v(nled).dc"] > 1.5


def test_both_injectable_faults_ran_and_were_detected(finished_run):
    runs = {r["label"]: r for r in finished_run["runs"]}
    assert set(runs) == {"Rs:open_circuit", "D1:short_circuit"}
    assert all(r["status"] == "ok" for r in runs.values())
    assert all(r["detected"] for r in runs.values())


def test_coverage_is_weighted_by_failure_rate(finished_run):
    """Both simulated faults detected is 100% by count. By failure rate it is
    110/160 = 69%, because 50 FIT could not be examined at all."""
    assert finished_run["detectedLambda"] == 110.0
    assert finished_run["totalLambda"] == 160.0
    assert finished_run["coverage"] == pytest.approx(0.6875)


def test_the_run_pins_the_netlist_import_it_used(finished_run):
    """A later re-upload must not silently reinterpret stored results."""
    assert finished_run["netlistImportId"]


def test_the_excluded_modes_are_stored_with_the_run(finished_run):
    modes = {e["mode"] for e in finished_run["excluded"]}
    assert "optical_coupling_or_fibre" in modes


def test_the_run_records_the_settings_that_produced_it(finished_run):
    """Coverage is only interpretable next to what was watched.

    A stored 69% measured on v(nled) and i(VCC) is a different claim from 69%
    measured on one node, so the settings travel with the result rather than
    living only in the browser that launched it.
    """
    s = finished_run["settings"]
    assert s["tran"] == ".tran 1u 1m" and s["tsettle"] == 5e-4
    assert {sig["a"] for sig in s["signals"]} == {"nled", "VCC"}
    assert set(s["faults"]) == {"Rs:open_circuit", "D1:short_circuit"}


def test_the_run_appears_in_the_document_listing(client, finished_run):
    rows = client.get(f"{BASE}/simulations").json()
    assert any(r["id"] == finished_run["id"] for r in rows)
    # list view must not drag measurements along
    assert "runs" not in rows[0]
    # ...but it must carry enough to label a run in a picker
    row = next(r for r in rows if r["id"] == finished_run["id"])
    assert row["settings"]["signals"]
    assert row["createdAt"]

