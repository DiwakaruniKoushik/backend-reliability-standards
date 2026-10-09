# tests/test_simulator_selection.py
"""Picking which simulator runs a campaign.

THE NETLIST IS EVIDENCE; A PROJECT SETTING IS ONLY A MEMORY
    `SimulationRequest.simulator` supplies a fallback, nothing more. Detection
    runs fresh against the netlist's own markers on every call and wins
    outright when confident. When the two disagree, that has to be visible
    (`mismatch`) rather than resolved quietly -- a stale setting should cost a
    warning, never a wrong tool choice in a safety document.

REGISTRY-DRIVEN, NOT AN ENUM
    The request field is validated against `REGISTRY`, so a third simulator
    needs no edit to the model. This file is exempt from
    test_no_simulator_name_branching's literal-name guard (it only scans
    `app/`), so it names `ltspice`/`altium` freely to build fixtures.
"""

from __future__ import annotations

import hashlib
import os

import pytest

from bson import ObjectId  # noqa: E402
from motor.motor_asyncio import AsyncIOMotorClient  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from pydantic import ValidationError  # noqa: E402

from app.deps import get_db, verify_supabase_token  # noqa: E402
from app.main import app  # noqa: E402
from app.models.fault_simulation import MeasurementSignal, SimulationRequest  # noqa: E402
from app.services.simulators.registry import REGISTRY  # noqa: E402

FAKE_USER = {"id": "sim-select-test-user", "email": "sim-select@slikworks.app"}
PROJECT_ID = "proj-sim-select-1"
DOC_ID = "6b2f0d50deffe78f6ae2adaa"

#: Confidently LTspice: `.backanno` is a marker no other dialect claims (and
#: the Altium dialect's own foreign check excludes it outright).
LT_NET = (
    "* board.asc\n"
    "V1 vcc 0 DC 5\n"
    "R1 vcc out 1k\n"
    "Rload out 0 10k\n"
    ".tran 0 1m 0 1u\n"
    ".backanno\n"
    ".end\n"
)

COMPONENTS = [
    {
        "_id": "c-r1", "documentId": DOC_ID, "projectId": PROJECT_ID,
        "name": "R1", "mappingConfirmed": True, "status": "computed", "order": 0,
        "request": {}, "breakdown": {
            "modes": [{"mode": "open_circuit", "label": "Open circuit",
                       "percent": 100.0, "lambda_mode": 50.0}],
            "modes_detail": {"status": "computed",
                             "mode_group": "a7_resistor_metal_film"},
        },
    },
]

TEST_DB = "slikworks_simulator_selection_test"


# ---- model-level: the field and its validation ------------------------------

def _one_signal():
    return [MeasurementSignal(kind="v", a="out")]


def test_simulator_none_means_decide_automatically():
    req = SimulationRequest(tsettle=0.0, signals=_one_signal(), simulator=None)
    assert req.simulator is None


def test_every_registered_simulator_is_a_legal_choice():
    """Validated against REGISTRY, not a hardcoded enum -- so this loop, not a
    literal, is what proves a third registered tool needs no edit here."""
    for name in REGISTRY:
        req = SimulationRequest(tsettle=0.0, signals=_one_signal(), simulator=name)
        assert req.simulator == name


def test_an_unregistered_simulator_name_is_rejected():
    with pytest.raises(ValidationError):
        SimulationRequest(tsettle=0.0, signals=_one_signal(),
                          simulator="not-a-real-simulator")


# ---- API fixtures -------------------------------------------------------------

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

    import asyncio

    async def seed():
        db = AsyncIOMotorClient(conn)[TEST_DB]
        await db.reliability_documents.delete_many({})
        await db.reliability_components.delete_many({})
        await db.netlist_imports.delete_many({})
        await db.fault_simulation_runs.delete_many({})
        await db.reliability_documents.insert_one({
            "_id": ObjectId(DOC_ID), "projectId": PROJECT_ID, "name": "Sim select doc",
            "baseNorm": "IEC62380", "operatingNorm": "IEC61709",
            "modesNorm": "IEC61709", "environment": "E2", "status": "draft",
            "version": 1,
        })
        await db.reliability_components.insert_many(COMPONENTS)
        await db.netlist_imports.insert_one({
            "documentId": DOC_ID, "projectId": PROJECT_ID, "filename": "sel.net",
            "content": LT_NET,
            "contentSha256": hashlib.sha256(LT_NET.encode()).hexdigest(),
            "encoding": "utf-8", "sizeBytes": len(LT_NET.encode()),
            "importedBy": FAKE_USER["email"], "statistics": {}, "skipped": [],
            "warnings": [], "createdComponentIds": [],
            "createdAt": "2026-09-18T00:00:00+00:00",
        })

    asyncio.run(seed())

    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


BASE = f"/api/v1/reliability-standards/{DOC_ID}"

#: A second registered simulator to disagree with, so long as the registry
#: actually holds more than one. Skipped everywhere it is needed if not.
_OTHERS = [n for n in REGISTRY if n != "ltspice"]


# ---- GET /api/v1/simulators ---------------------------------------------------

def test_the_registry_endpoint_lists_every_entry_as_data(client):
    r = client.get("/api/v1/simulators")
    assert r.status_code == 200, r.text
    rows = r.json()
    assert {row["name"] for row in rows} == set(REGISTRY)
    for row in rows:
        assert set(row) == {"name", "label", "available", "runsOn", "runner",
                            "detail", "accepts", "compatible"}
        assert isinstance(row["available"], bool)
        # No netlist to judge against in the bare listing.
        assert row["compatible"] is None


# ---- GET .../simulation/capability, widened ------------------------------------

def test_capability_carries_a_per_entry_list_and_the_detected_dialect(client):
    r = client.get(f"{BASE}/simulation/capability")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["hasNetlist"] is True
    assert {row["name"] for row in body["simulators"]} == set(REGISTRY)
    # The netlist carries an unambiguous LTspice marker (.backanno).
    assert body["detectedDialect"]["name"] == "ltspice"
    assert body["detectedDialect"]["confident"] is True
    # No project setting was supplied, so nothing to disagree with.
    assert body["mismatch"] is None


def test_capability_rejects_an_unregistered_project_setting(client):
    r = client.get(f"{BASE}/simulation/capability?simulator=not-a-real-simulator")
    assert r.status_code == 422


@pytest.mark.skipif(not _OTHERS, reason="only one simulator registered")
def test_capability_surfaces_a_mismatch_rather_than_resolving_it_quietly(client):
    other = _OTHERS[0]
    r = client.get(f"{BASE}/simulation/capability?simulator={other}")
    assert r.status_code == 200, r.text
    body = r.json()
    # The netlist's own markers still win the resolution...
    assert body["detectedDialect"]["name"] == "ltspice"
    assert body["detectedDialect"]["confident"] is True
    # ...but the disagreement with the remembered setting is shown, not hidden.
    assert body["mismatch"] is not None
    assert "ltspice" in body["mismatch"].lower() or "LTspice" in body["mismatch"]


# ---- POST .../simulation: request validation and provenance -------------------

def test_starting_a_campaign_with_an_unknown_simulator_is_rejected(client):
    r = client.post(f"{BASE}/simulation", json={
        "tsettle": 0.0,
        "signals": [{"kind": "v", "a": "out"}],
        "simulator": "not-a-real-simulator",
    })
    assert r.status_code == 422


def test_the_run_persists_the_choice_and_what_it_resolved_to(client):
    r = client.post(f"{BASE}/simulation", json={
        "tsettle": 1e-4,
        "signals": [{"kind": "v", "a": "out"}],
        # No simulator given -- decide automatically.
    })
    assert r.status_code == 202, r.text
    body = r.json()
    assert body["simulator"] == "ltspice"          # the netlist's own marker
    assert body["simulatorMismatch"] is None

    run = client.get(f"/api/v1/simulations/{body['id']}").json()
    s = run["settings"]
    assert s["simulator"] is None                  # the choice: none given
    assert s["resolvedSimulator"] == "ltspice"      # what actually ran
    assert s["simulatorMismatch"] is None


@pytest.mark.skipif(not _OTHERS, reason="only one simulator registered")
def test_a_mismatched_choice_is_shown_and_the_netlist_still_wins(client):
    other = _OTHERS[0]
    r = client.post(f"{BASE}/simulation", json={
        "tsettle": 1e-4,
        "signals": [{"kind": "v", "a": "out"}],
        "simulator": other,
    })
    assert r.status_code == 202, r.text
    body = r.json()
    assert body["simulator"] == "ltspice"           # netlist wins over the ask
    assert body["simulatorMismatch"] is not None

    run = client.get(f"/api/v1/simulations/{body['id']}").json()
    s = run["settings"]
    assert s["simulator"] == other                  # the choice, kept as asked
    assert s["resolvedSimulator"] == "ltspice"       # the tool actually used
    assert s["simulatorMismatch"] is not None
