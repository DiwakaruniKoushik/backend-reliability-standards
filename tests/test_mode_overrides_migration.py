"""Feature batch 13-17, F13 D13: scripts/migrate_added_modes.py against a local
Mongo test database: dry run by default, --apply writes, idempotent, and the
migrated component reads exactly as it did before."""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path

import pytest
from bson import ObjectId

from app.repositories.reliability_component_repo import ReliabilityComponentRepo
from app.services.failure_modes_service import FailureModesService

TEST_DB = "slikworks_b1317_a1_migrate"
_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "migrate_added_modes.py"
_spec = importlib.util.spec_from_file_location("migrate_added_modes", _SCRIPT)
migrate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(migrate)

RES = {"component_class": "resistor", "technology": "metal_film", "subtype": "standard"}
ADDED = [{"mode": "No output", "label": "No output", "percent": 5.0, "custom": True},
         {"mode": "short_circuit", "label": "Short circuit", "percent": 2.0, "custom": False}]


@pytest.fixture
def db():
    import pymongo

    url = os.getenv("TEST_MONGO_URL", "mongodb://localhost:27017")
    try:
        client = pymongo.MongoClient(url, serverSelectionTimeoutMS=1500)
        client.admin.command("ping")
    except Exception:                                           # noqa: BLE001
        pytest.skip("no local mongod")
    d = client[TEST_DB]
    d.reliability_components.delete_many({})
    d.reliability_components.insert_many([
        {"_id": ObjectId(), "documentId": "d", "name": "R1", "status": "draft",
         "request": {"component": RES}, "addedModes": ADDED,
         "modeOverrides": [{"kind": "edit", "mode": "drift", "percent": 50.0}]},
        {"_id": ObjectId(), "documentId": "d", "name": "R2", "status": "draft",
         "request": {"component": RES}, "addedModes": []},
    ])
    yield d
    client.drop_database(TEST_DB)


def _view(doc):
    api = ReliabilityComponentRepo._to_api(doc)
    return FailureModesService().view(api, environment="E2", modes_norm="IEC61709")


def test_dry_run_changes_nothing(db, capsys):
    before = list(db.reliability_components.find())
    assert migrate.main(["--mongo-url", "mongodb://localhost:27017", "--db", TEST_DB]) == 0
    assert "would migrate R1" in capsys.readouterr().out
    assert list(db.reliability_components.find()) == before


def test_apply_moves_entries_keeps_their_keys_and_is_idempotent(db):
    r1 = db.reliability_components.find_one({"name": "R1"})
    view_before = _view(r1).model_dump()
    summary = migrate.run(db, apply=True)
    assert summary["changed"] == 1 and summary["components"][0]["name"] == "R1"
    r1 = db.reliability_components.find_one({"name": "R1"})
    assert r1["addedModes"] == []
    assert [(o["kind"], o["mode"], o.get("simulateAs", "-")) for o in r1["modeOverrides"]] == [
        ("edit", "drift", "-"), ("custom", "No output", "-"),
        ("custom", "short_circuit", "short_circuit")]
    # The component reads the same after the move.
    assert _view(r1).model_dump() == view_before
    assert migrate.run(db, apply=True)["changed"] == 0
