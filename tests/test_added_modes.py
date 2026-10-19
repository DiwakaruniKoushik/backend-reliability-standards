# tests/test_added_modes.py
"""Feature 9, D7: a mode the user added survives every recompute.

Also D6a: the two compute sites (create/update) fill a missing mode-only
discriminator from the row's stored part data before computing.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone

import pytest
from bson import ObjectId
from fastapi.testclient import TestClient
from motor.motor_asyncio import AsyncIOMotorClient

import app.api.v1.fmeda_sheet as sheet_module
from app.deps import get_db, verify_supabase_token
from app.main import app

TEST_DB = "slikworks_added_modes_test"
DOC_ID = "6b2f0d50deffe78f6ae2ad9a"
PROJECT_ID = "proj-added-modes"

R1_ID = "6b2f0d50deffe78f6ae2ad01"
C9_ID = "6b2f0d50deffe78f6ae2ad02"

# A complete, valid request for a Custom-base / IEC61709-operating metal-film
# resistor (copied from tests/test_legacy_paths_unchanged.py's
# "custom_61709_resistor" case) plus the document's IEC61709 modes norm and
# E2 environment, so the row is genuinely tabulated (Annex A.7) and needs no
# mode-only input at all.
R1_REQUEST = {
    "base_norm": "Custom", "operating_norm": "IEC61709", "modes_norm": "IEC61709",
    "environment": "E2", "lambda_ref": 1.0,
    "component": {"component_class": "resistor", "technology": "metal_film", "subtype": "standard"},
    "theta_op": {"method": "direct", "theta_op": 80},
}
# The genuine engine output for R1_REQUEST above (captured via POST
# /api/v1/failure-rate so the seed is byte-real, not hand-waved).
R1_BREAKDOWN = {
    "lambda_op": 1.7811686497982329, "lambda_ref": 1.0,
    "factors": {"pi_T": 1.7811686497982329},
    "theta_op": 80.0, "theta_op_method": "direct",
    "theta_ref": 55.0, "theta_ref_method": "table",
    "base_norm": "Custom", "operating_norm": "IEC61709", "modes_norm": "IEC61709",
    "detail": {"constant_set": "resistor", "A": 0.873, "ea1": 0.16, "ea2": 0.44},
    "flags": [], "warnings": [],
    "modes": [
        {"mode": "open_circuit", "label": "Open circuit", "percent": 40.0, "lambda_mode": 0.7124674599192932},
        {"mode": "drift", "label": "Drift", "percent": 60.0, "lambda_mode": 1.0687011898789398},
    ],
    "modes_detail": {"status": "computed", "component": ["resistor", "metal_film", "standard"],
                     "mode_group": "a7_resistor_metal_film", "table": "a7_resistor_metal_film",
                     "environment": "E2", "environment_applies": False, "percent_total": 100.0,
                     "modes_norm": "IEC61709"},
}

# A complete ceramic-capacitor operating request (copied from
# "custom_61709_ceramic_modes" in tests/test_legacy_paths_unchanged.py) with
# NO failure_mode -- D6a must supply ceramic_class from partData instead.
C9_REQUEST = {
    "base_norm": "Custom", "operating_norm": "IEC61709", "modes_norm": "IEC61709",
    "environment": "E2", "lambda_ref": 2.0,
    "component": {"component_class": "capacitor", "technology": "ceramic", "subtype": "standard"},
    "theta_op": {"method": "direct", "theta_op": 60},
    "voltage": {"u_op_over_u_rat": 0.5},
}

_NOW = datetime.now(timezone.utc)

COMPONENTS = [
    {   # R1: computed, tabulated metal-film resistor -- no mode-only input.
        "_id": ObjectId(R1_ID), "documentId": DOC_ID, "projectId": PROJECT_ID,
        "name": "R1", "order": 0, "status": "computed",
        "request": R1_REQUEST, "breakdown": R1_BREAKDOWN,
        "partData": {}, "addedModes": [],
        "createdAt": _NOW, "updatedAt": _NOW,
    },
    {   # C9: draft ceramic capacitor, no failure_mode set, but a BOM prefill
        # gave its ceramic class (feature 8) -- D6a must use it.
        "_id": ObjectId(C9_ID), "documentId": DOC_ID, "projectId": PROJECT_ID,
        "name": "C9", "order": 1, "status": "draft",
        "request": {"component": {"component_class": "capacitor", "technology": "ceramic", "subtype": "standard"}},
        "breakdown": None,
        "partData": {"ceramicClass": {"value": "class2_3", "source": "rule"}},
        "addedModes": [],
        "createdAt": _NOW, "updatedAt": _NOW,
    },
]

EFFECTS_SEED = {
    "systemEffects": [{"id": "se1", "title": "Loss of output", "description": ""}],
    "safetyMeasures": [],
}

_MONGO_URL: list[str] = []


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
    import asyncio

    _MONGO_URL.append(mongo_url)

    async def _fake_user():
        return {"id": "u", "email": "t@slikworks.app"}

    async def _override_db():
        yield AsyncIOMotorClient(mongo_url)[TEST_DB]

    app.dependency_overrides[verify_supabase_token] = _fake_user
    app.dependency_overrides[get_db] = _override_db

    async def seed():
        db = AsyncIOMotorClient(mongo_url)[TEST_DB]
        for c in ("reliability_documents", "reliability_components"):
            await db[c].delete_many({})
        await db.reliability_documents.insert_one({
            "_id": ObjectId(DOC_ID), "projectId": PROJECT_ID, "name": "doc",
            "baseNorm": "Custom", "operatingNorm": "IEC61709", "modesNorm": "IEC61709",
            "environment": "E2", "effects": EFFECTS_SEED,
        })
        await db.reliability_components.insert_many([dict(c) for c in COMPONENTS])

    asyncio.new_event_loop().run_until_complete(seed())
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture(autouse=True)
def no_real_ai(monkeypatch):
    """add_failure_mode assesses the new row through the assistant; a unit
    test must not depend on a live model."""
    async def fake_fill(rows, effects, measures, simulated=True):
        for r in rows:
            r.residual_safety_violation = False
            r.residual_rationale = "stubbed"
        return rows

    monkeypatch.setattr(sheet_module.FmedaAiService, "fill_rows", staticmethod(fake_fill))


def _get(component_id: str) -> dict:
    """Read a component straight from Mongo (bypassing the API), so a test
    can pin the exact stored shape."""
    import pymongo

    return pymongo.MongoClient(_MONGO_URL[0])[TEST_DB].reliability_components.find_one(
        {"_id": ObjectId(component_id)})


def test_add_failure_mode_records_it_on_the_envelope(client):
    r = client.post(
        f"/api/v1/reliability-standards/{DOC_ID}/components/{R1_ID}/failure-modes",
        json={"name": "No output", "distributionPct": 5.0})
    assert r.status_code == 200, r.text
    # Feature batch 13-17 (D12/D13): new writes go to modeOverrides as a
    # custom mode with a "cm_" key; addedModes is retired.
    stored = _get(R1_ID)
    assert [(o["kind"], o["label"]) for o in stored["modeOverrides"]] == [
        ("custom", "No output")]
    assert stored["modeOverrides"][0]["mode"].startswith("cm_")
    assert stored["addedModes"] == []


def test_a_recompute_keeps_the_added_mode_rescaled(client):
    comp = client.get(f"/api/v1/components/{R1_ID}").json()
    req = dict(comp["request"])
    req["theta_op"] = {"method": "direct", "theta_op": 85.0}       # a hotter part -> new lambda
    r = client.patch(f"/api/v1/components/{R1_ID}", json={"request": req})
    assert r.status_code == 200, r.text
    bd = _get(R1_ID)["breakdown"]
    added = [m for m in bd["modes"] if m["label"] == "No output"]
    assert len(added) == 1
    assert added[0]["lambda_mode"] == pytest.approx(bd["lambda_op"] * 0.05)


def test_a_draft_edit_does_not_drop_added_modes(client):
    r = client.patch(f"/api/v1/components/{R1_ID}", json={"draft_request": {"theta_op": None}})
    assert r.status_code == 200, r.text
    assert [(o["kind"], o["label"]) for o in _get(R1_ID)["modeOverrides"]] == [
        ("custom", "No output")]


def test_resplit_keeps_added_modes():
    from app.services.failure_modes_service import FailureModesService

    bd = {"lambda_op": 10.0, "modes": [], "modes_detail": {"status": "needs_input"}, "warnings": []}
    out = FailureModesService().resplit(
        bd, {"ceramic_class": "class1"}, environment="E2", modes_norm="IEC61709",
        component=("capacitor", "ceramic", "standard"),
        added=[{"mode": "no_output", "label": "No output", "percent": 5.0}])
    assert [(m["mode"], m["lambda_mode"]) for m in out["modes"]][-1] == ("no_output", 0.5)


def test_compute_fills_the_mode_input_from_part_data(client):
    """D6a: a BOM's ceramic class (partData only) is used when the Acceleration
    step computes, so the row gets its split without anyone re-entering it."""
    r = client.patch(f"/api/v1/components/{C9_ID}", json={"request": C9_REQUEST})
    assert r.status_code == 200, r.text
    assert [m["percent"] for m in _get(C9_ID)["breakdown"]["modes"]] == [90.0, 10.0]
