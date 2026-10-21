# tests/test_iec61508_api.py
"""IEC 61508 (feature 19) over HTTP: the document's safety standard and its
system parameters, a generated 61508 sheet, the PUT that keeps a user's
judgement and re-rates a flipped class, the in-place sync, and the metrics
endpoint's shape under each standard.

Same harness as test_fmeda_sheet_api.py: a local mongod (or a testcontainer)
through the get_db override, never the database in .env, and the assistant
stubbed at FmedaAiService.fill_rows so every number is a hand calculation.
"""
from __future__ import annotations

import asyncio
import os

import pytest
from bson import ObjectId
from fastapi.testclient import TestClient
from motor.motor_asyncio import AsyncIOMotorClient

import app.api.v1.fmeda_sheet as sheet_module
from app.deps import get_db, verify_supabase_token
from app.main import app

TEST_DB = "slikworks_f19_iec61508_api_test"
PROJECT_ID = "proj-f19"
API = "/api/v1"

EFFECTS = {
    "systemEffects": [
        {"id": "E1", "title": "Loss of trip", "description": ""},
        {"id": "E2", "title": "Spurious trip", "description": ""},
    ],
    "safetyMeasures": [
        {"id": "M1", "name": "Window comparator", "description": ""},
    ],
}

#: (component, mode key, effect id) -> (failureClass, measure id, coverage),
#: what the stubbed assistant answers on a 61508 document.
VERDICTS = {
    ("R1", "open_circuit", "E1"): ("dangerous", "M1", "High"),
    ("R1", "open_circuit", "E2"): ("safe", None, "None"),
    ("R1", "short_circuit", "E1"): ("dangerous", None, "None"),
    ("R1", "short_circuit", "E2"): ("dangerous", "M1", "Medium"),
    # E2 is the worst row of this mode, so it is the counted one
    ("R1", "drift", "E1"): ("safe", None, "None"),
    ("R1", "drift", "E2"): ("dangerous", "M1", "Low"),
}


def _local_mongo() -> str | None:
    import pymongo

    url = os.getenv("TEST_MONGO_URL", "mongodb://localhost:27017")
    # Never anything but a local mongod: the .env database is the Railway
    # PREVIEW one.
    if "localhost" not in url and "127.0.0.1" not in url:
        return None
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


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def _db(mongo_url):
    """A synchronous handle for seeding and inspecting, outside any loop."""
    import pymongo

    return pymongo.MongoClient(mongo_url)[TEST_DB]


@pytest.fixture(scope="module")
def client(mongo_url):
    async def _fake_user():
        return {"id": "u", "email": "t@slikworks.app"}

    async def _override_db():
        yield AsyncIOMotorClient(mongo_url)[TEST_DB]

    _db(mongo_url).client.drop_database(TEST_DB)
    app.dependency_overrides[verify_supabase_token] = _fake_user
    app.dependency_overrides[get_db] = _override_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture
def ai_calls(monkeypatch):
    """The assistant, stubbed. Records the standard each call was made under
    and answers like the real service does for that standard."""
    calls: list[str] = []

    async def fake_fill(rows, effects, measures, simulated=True,
                        standard="ISO26262"):
        calls.append(standard)
        for r in rows:
            if standard == "IEC61508":
                cls, measure, cov = VERDICTS.get(
                    (r.component_name, r.failure_mode_key, r.system_effect_id),
                    ("dangerous", None, "None"))
                r.failure_class = cls
                r.residual_safety_measure_id = measure
                r.residual_coverage = cov
            else:
                r.residual_safety_violation = True
                r.residual_coverage = "Medium"
            r.residual_rationale = "stubbed"
            r.residual_source = "ai"
        return rows

    monkeypatch.setattr(sheet_module.FmedaAiService, "fill_rows",
                        staticmethod(fake_fill))
    return calls


def _component(doc_id: str, modes: list[tuple[str, float]]) -> dict:
    total = sum(lam for _, lam in modes)
    return {
        "_id": ObjectId(), "documentId": doc_id, "projectId": PROJECT_ID,
        "name": "R1", "order": 0, "status": "computed",
        "breakdown": {"lambda_op": total, "modes": [
            {"mode": k, "label": k, "lambda_mode": lam,
             "percent": round(100 * lam / total, 6)} for k, lam in modes]},
    }


def _create(client, **extra) -> dict:
    r = client.post(f"{API}/projects/{PROJECT_ID}/reliability-standards",
                    json={"name": "F19", "analysisMode": "standards", **extra})
    assert r.status_code == 201, r.text
    return r.json()


def _prepare(client, mongo_url, *, modes=None, **extra) -> tuple[str, str]:
    """A document with effects and one component R1; returns (doc, comp)."""
    doc_id = _create(client, **extra)["id"]
    comp = _component(doc_id, modes or [("open_circuit", 0.8),
                                        ("short_circuit", 1.2)])
    _db(mongo_url).reliability_components.insert_one(comp)
    r = client.put(f"{API}/reliability-standards/{doc_id}/effects", json=EFFECTS)
    assert r.status_code == 200, r.text
    return doc_id, str(comp["_id"])


def _row(rows, mode, effect):
    hits = [r for r in rows if r["failureModeKey"] == mode
            and r["systemEffectId"] == effect]
    assert len(hits) == 1
    return hits[0]


# ---- the document -------------------------------------------------------------

def test_create_defaults_to_iso26262(client):
    doc = _create(client)
    assert doc["safetyStandard"] == "ISO26262"
    assert doc["iec61508"] is None
    got = client.get(f"{API}/reliability-standards/{doc['id']}").json()
    assert got["safetyStandard"] == "ISO26262" and got["iec61508"] is None


def test_create_persists_iec61508(client):
    doc = _create(client, safetyStandard="IEC61508")
    assert doc["safetyStandard"] == "IEC61508"
    got = client.get(f"{API}/reliability-standards/{doc['id']}").json()
    assert got["safetyStandard"] == "IEC61508" and got["iec61508"] is None


def test_an_unknown_standard_is_rejected(client):
    r = client.post(f"{API}/projects/{PROJECT_ID}/reliability-standards",
                    json={"name": "x", "safetyStandard": "DO178"})
    assert r.status_code == 422


def test_a_document_stored_before_the_field_reads_as_iso26262(client, mongo_url):
    from datetime import datetime, timezone

    oid = ObjectId()
    now = datetime.now(timezone.utc)
    _db(mongo_url).reliability_documents.insert_one(
        {"_id": oid, "projectId": PROJECT_ID, "name": "old",
         "createdAt": now, "updatedAt": now})
    got = client.get(f"{API}/reliability-standards/{oid}").json()
    assert got["safetyStandard"] == "ISO26262" and got["iec61508"] is None


def test_put_iec61508_inputs(client):
    doc_id = _create(client, safetyStandard="IEC61508")["id"]
    body = {"elementType": "B", "hft": 1, "targetSil": 3}
    r = client.put(f"{API}/reliability-standards/{doc_id}/iec61508", json=body)
    assert r.status_code == 200, r.text
    assert r.json()["iec61508"] == body
    assert client.get(f"{API}/reliability-standards/{doc_id}").json()["iec61508"] == body
    # editable afterwards
    body = {"elementType": "A", "hft": 0, "targetSil": 1}
    r = client.put(f"{API}/reliability-standards/{doc_id}/iec61508", json=body)
    assert r.json()["iec61508"] == body


@pytest.mark.parametrize("bad", [
    {"elementType": "C", "hft": 0, "targetSil": 1},
    {"elementType": "A", "hft": 3, "targetSil": 1},
    {"elementType": "A", "hft": -1, "targetSil": 1},
    {"elementType": "A", "hft": 0, "targetSil": 0},
    {"elementType": "A", "hft": 0, "targetSil": 5},
    {"elementType": "A", "hft": 0},
])
def test_put_iec61508_out_of_range_is_422(client, bad):
    doc_id = _create(client, safetyStandard="IEC61508")["id"]
    r = client.put(f"{API}/reliability-standards/{doc_id}/iec61508", json=bad)
    assert r.status_code == 422


@pytest.mark.parametrize("doc_id", [str(ObjectId()), "not-an-id"])
def test_put_iec61508_unknown_document_is_404(client, doc_id):
    r = client.put(f"{API}/reliability-standards/{doc_id}/iec61508",
                   json={"elementType": "A", "hft": 0, "targetSil": 1})
    assert r.status_code == 404


def test_put_iec61508_on_an_iso26262_document_is_422(client):
    doc_id = _create(client)["id"]
    r = client.put(f"{API}/reliability-standards/{doc_id}/iec61508",
                   json={"elementType": "A", "hft": 0, "targetSil": 1})
    assert r.status_code == 422
    assert "ISO 26262" in r.json()["detail"]
    assert client.get(f"{API}/reliability-standards/{doc_id}").json()["iec61508"] is None


# ---- the sheet ----------------------------------------------------------------

def test_generate_a_61508_sheet(client, mongo_url, ai_calls):
    doc_id, _ = _prepare(client, mongo_url, safetyStandard="IEC61508")
    r = client.post(f"{API}/reliability-standards/{doc_id}/fmeda/generate")
    assert r.status_code == 200, r.text
    assert ai_calls == ["IEC61508"]
    rows = r.json()["rows"]
    assert len(rows) == 4

    open_e1 = _row(rows, "open_circuit", "E1")
    assert open_e1["failureClass"] == "dangerous"
    assert open_e1["residualSafetyViolation"] is True
    assert open_e1["lambdaS"] is None
    assert open_e1["lambdaDD"] == pytest.approx(0.792)
    assert open_e1["lambdaDU"] == pytest.approx(0.008)
    open_e2 = _row(rows, "open_circuit", "E2")
    assert open_e2["residualSafetyViolation"] is False
    assert (open_e2["lambdaS"], open_e2["lambdaDD"], open_e2["lambdaDU"]) == (
        pytest.approx(0.8), None, None)
    short_e1 = _row(rows, "short_circuit", "E1")
    assert (short_e1["lambdaDD"], short_e1["lambdaDU"]) == (0, pytest.approx(1.2))
    assert all(r["residualFailureRate"] == 0 and r["latentFailureRate"] == 0
               and r["dpfDetected"] == 0 for r in rows)

    # each mode counted once, through its worst row
    assert open_e1["sffExcludedBy"] is None
    assert open_e2["sffExcludedBy"] == open_e1["id"]
    short_e2 = _row(rows, "short_circuit", "E2")
    assert short_e1["sffExcludedBy"] is None
    assert short_e2["sffExcludedBy"] == short_e1["id"]


def test_generate_an_iso26262_sheet_is_unchanged(client, mongo_url, ai_calls):
    doc_id, _ = _prepare(client, mongo_url)
    rows = client.post(f"{API}/reliability-standards/{doc_id}/fmeda/generate").json()["rows"]
    assert ai_calls == ["ISO26262"]
    for r in rows:
        assert r["residualFailureRate"] == pytest.approx(r["failureRateFm"] * 0.1)
        assert r["dpfDetected"] == pytest.approx(r["failureRateFm"] * 0.9)
        assert (r["failureClass"], r["lambdaS"], r["lambdaDD"], r["lambdaDU"],
                r["sffExcludedBy"]) == (None, None, None, None, None)


def test_put_keeps_the_judgement_and_rerates_a_flipped_class(client, mongo_url,
                                                             ai_calls):
    doc_id, _ = _prepare(client, mongo_url, safetyStandard="IEC61508")
    client.post(f"{API}/reliability-standards/{doc_id}/fmeda/generate")
    sheet = client.get(f"{API}/reliability-standards/{doc_id}/fmeda").json()

    flip = _row(sheet["rows"], "open_circuit", "E1")
    flip["failureClass"] = "safe"
    # computed columns sent by a client are not taken
    flip["lambdaDU"] = 123.0
    flip["sffExcludedBy"] = "forged"
    # and neither is the derived violation flag
    other = _row(sheet["rows"], "short_circuit", "E1")
    other["residualSafetyViolation"] = False

    r = client.put(f"{API}/reliability-standards/{doc_id}/fmeda", json=sheet)
    assert r.status_code == 200, r.text
    rows = client.get(f"{API}/reliability-standards/{doc_id}/fmeda").json()["rows"]

    flipped = _row(rows, "open_circuit", "E1")
    assert flipped["failureClass"] == "safe"
    assert flipped["residualSource"] == "user"
    assert flipped["residualSafetyViolation"] is False
    assert (flipped["lambdaS"], flipped["lambdaDD"], flipped["lambdaDU"]) == (
        pytest.approx(0.8), None, None)
    # both rows of the open mode are safe now: the lower rowNumber counts
    open_e2 = _row(rows, "open_circuit", "E2")
    assert flipped["sffExcludedBy"] is None
    assert open_e2["sffExcludedBy"] == flipped["id"]

    untouched = _row(rows, "short_circuit", "E1")
    assert untouched["residualSafetyViolation"] is True
    assert untouched["residualSource"] == "ai"
    assert untouched["lambdaDU"] == pytest.approx(1.2)


def test_regenerate_and_put_unassessed_rows(client, mongo_url, ai_calls):
    """A row the assistant could not assess: dangerous, DC None, source
    "unavailable" -> whole rate in lambda_DU; a coverage pick makes it the
    user's."""
    doc_id, _ = _prepare(client, mongo_url, safetyStandard="IEC61508",
                         modes=[("drift", 2.0)])
    client.post(f"{API}/reliability-standards/{doc_id}/fmeda/generate")

    db = _db(mongo_url)
    stored = db.fmeda_sheets.find_one({"documentId": doc_id})
    for r in stored["rows"]:
        r.update(failureClass=None, residualSource="unavailable",
                 residualCoverage="None")
    db.fmeda_sheets.replace_one({"_id": stored["_id"]}, stored)

    sheet = client.get(f"{API}/reliability-standards/{doc_id}/fmeda").json()
    # a note alone does not retire "unavailable"
    sheet["rows"][0]["residualRationale"] = "looked at it"
    sheet["rows"][1]["residualCoverage"] = "Low"
    rows = client.put(f"{API}/reliability-standards/{doc_id}/fmeda",
                      json=sheet).json()["rows"]
    assert rows[0]["failureClass"] == "dangerous"
    assert rows[0]["residualSource"] == "unavailable"
    assert rows[0]["lambdaDU"] == pytest.approx(2.0)
    assert rows[1]["residualSource"] == "user"
    assert rows[1]["lambdaDU"] == pytest.approx(0.8)


def test_the_sync_assesses_new_rows_under_iec61508(client, mongo_url, ai_calls):
    from app.services.fmeda_sync import sync_component_rows

    doc_id, comp_id = _prepare(client, mongo_url, safetyStandard="IEC61508",
                               modes=[("open_circuit", 0.8)])
    client.post(f"{API}/reliability-standards/{doc_id}/fmeda/generate")
    ai_calls.clear()

    async def add_mode_and_sync():
        db = AsyncIOMotorClient(mongo_url)[TEST_DB]
        await db.reliability_components.update_one(
            {"_id": ObjectId(comp_id)},
            {"$set": {"breakdown.lambda_op": 2.0, "breakdown.modes": [
                {"mode": "open_circuit", "label": "open_circuit",
                 "lambda_mode": 0.8, "percent": 40.0},
                {"mode": "short_circuit", "label": "short_circuit",
                 "lambda_mode": 1.2, "percent": 60.0}]}})
        await sync_component_rows(db, doc_id, comp_id, reason="test")
    _run(add_mode_and_sync())

    assert ai_calls == ["IEC61508"]
    rows = client.get(f"{API}/reliability-standards/{doc_id}/fmeda").json()["rows"]
    assert len(rows) == 4
    new = _row(rows, "short_circuit", "E2")
    assert new["failureClass"] == "dangerous" and new["residualCoverage"] == "Medium"
    assert new["lambdaDD"] == pytest.approx(1.08)
    assert new["lambdaDU"] == pytest.approx(0.12)
    # the new mode's E1 row has DC None, the lowest: it is the counted one
    assert new["sffExcludedBy"] == _row(rows, "short_circuit", "E1")["id"]


# ---- metrics ------------------------------------------------------------------

def test_metrics_shape_under_iso26262(client, mongo_url, ai_calls):
    doc_id, _ = _prepare(client, mongo_url)
    client.post(f"{API}/reliability-standards/{doc_id}/fmeda/generate")
    m = client.get(f"{API}/reliability-standards/{doc_id}/fmeda/metrics",
                   params={"lifetimeHours": 5000}).json()
    assert m["standard"] == "ISO26262"
    assert m["lifetimeHours"] == 5000
    assert set(m) == {"standard", "lifetimeHours", "systemEffectMetrics",
                      "orphanedRows", "incompleteRows", "externalRows"}
    assert {"spfm", "lfm", "pmhf"} <= set(m["systemEffectMetrics"][0])


def test_metrics_shape_under_iec61508(client, mongo_url, ai_calls):
    doc_id, _ = _prepare(client, mongo_url, safetyStandard="IEC61508")
    url = f"{API}/reliability-standards/{doc_id}/fmeda/metrics"

    # before any sheet: no data, and no verdict without inputs
    m = client.get(url).json()
    assert m["standard"] == "IEC61508" and m["inputs"] is None
    assert m["sff"] is None and m["maxSil"] is None and m["countedRows"] == 0

    client.post(f"{API}/reliability-standards/{doc_id}/fmeda/generate")
    m = client.get(url).json()
    # counted: open/E1 (DD .792, DU .008) and short/E1 (DU 1.2)
    assert m["sumS"] == 0
    assert m["sumDD"] == pytest.approx(0.792)
    assert m["sumDU"] == pytest.approx(1.208)
    assert m["sff"] == pytest.approx(0.792 / 2.0)
    assert m["band"] == 0 and m["maxSil"] is None
    assert m["countedRows"] == 2 and m["notCountedRows"] == 2
    assert m["silTable"]["A"][3] == [3, 4, 4]
    assert [c["failureMode"] for c in m["topDuContributors"]] == [
        "short_circuit", "open_circuit"]

    client.put(f"{API}/reliability-standards/{doc_id}/iec61508",
               json={"elementType": "A", "hft": 0, "targetSil": 2})
    m = client.get(url).json()
    assert m["inputs"] == {"elementType": "A", "hft": 0, "targetSil": 2}
    assert m["maxSil"] == 1 and m["targetSil"] == 2 and m["meetsTarget"] is False
    assert m["requiredSff"] == pytest.approx(0.6)
    assert m["targetReachable"] is True and m["hftNeeded"] is None
    assert m["duBudget"] == pytest.approx(0.4 * 2.0)


def test_deleting_the_counted_rows_effect_moves_the_mark_everywhere(
        client, mongo_url, ai_calls):
    """The counted row of a mode is under E2; E2 is then deleted. The sheet
    response, the metrics and the Excel "Counted in SFF" column must all
    count the E1 row from then on, before any further save."""
    import io

    from openpyxl import load_workbook

    doc_id, _ = _prepare(client, mongo_url, safetyStandard="IEC61508",
                         modes=[("drift", 2.0)])
    base = f"{API}/reliability-standards/{doc_id}"
    rows = client.post(f"{base}/fmeda/generate").json()["rows"]
    e1, e2 = _row(rows, "drift", "E1"), _row(rows, "drift", "E2")
    assert e1["sffExcludedBy"] == e2["id"] and e2["sffExcludedBy"] is None

    r = client.put(f"{base}/effects", json={
        "systemEffects": [EFFECTS["systemEffects"][0]],
        "safetyMeasures": EFFECTS["safetyMeasures"]})
    assert r.status_code == 200, r.text
    # the stored mark still names the deleted effect's row ...
    stored = _db(mongo_url).fmeda_sheets.find_one({"documentId": doc_id})
    assert {r["id"]: r["sffExcludedBy"] for r in stored["rows"]}[e1["id"]] == e2["id"]

    # ... but every reader works from the current effects
    rows = client.get(f"{base}/fmeda").json()["rows"]
    assert _row(rows, "drift", "E1")["sffExcludedBy"] is None
    assert _row(rows, "drift", "E2")["sffExcludedBy"] is None

    m = client.get(f"{base}/fmeda/metrics").json()
    assert m["countedRows"] == 1 and m["notCountedRows"] == 0
    assert m["orphanedRows"]["count"] == 1
    assert m["sumS"] == pytest.approx(2.0) and m["sumDU"] == 0
    assert m["sff"] == 1.0

    wb = load_workbook(io.BytesIO(client.get(f"{base}/fmeda/export").content))
    ws = wb["FMEDA"]
    header = [c.value for c in ws[1]]
    col = header.index("Counted in SFF")
    effect_col = header.index("System Effect")
    by_effect = {row[effect_col].value: row[col].value
                 for row in ws.iter_rows(min_row=2)}
    assert by_effect == {"Loss of trip": "Yes",
                         "Spurious trip": "No - orphaned row"}

    # a save stores the fresh marks too
    sheet = client.get(f"{base}/fmeda").json()
    rows = client.put(f"{base}/fmeda", json=sheet).json()["rows"]
    assert [r["sffExcludedBy"] for r in rows] == [None, None]


def test_metrics_unknown_document_is_404(client):
    r = client.get(f"{API}/reliability-standards/{ObjectId()}/fmeda/metrics")
    assert r.status_code == 404
