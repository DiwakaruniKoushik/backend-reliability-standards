# tests/test_fmeda_batch_sync_api.py
"""Feature batch 13-17 over HTTP with a real Mongo: the FMEDA sheet kept in
step with failure-mode edits (F13 D11), external sources (F15 D15-1), lambda
changes (F16 O6) and the Add-failure-mode endpoint writing overrides (D12).

Every scenario goes through the endpoints a user's browser calls: generate
the sheet, save a judgement, edit modes on the Failure modes step
(PUT /components/{id}/modes, PUT /components/{id}/source-scope), add a mode
from the sheet, and read the sheet, the metrics and the export back. The
assistant is stubbed; everything else is the real service stack.

Own database (slikworks_b1317_b1_sync): other suites run in parallel.
"""
from __future__ import annotations

import asyncio
import io
import os

import pymongo
import pytest
from bson import ObjectId
from fastapi.testclient import TestClient
from motor.motor_asyncio import AsyncIOMotorClient
from openpyxl import load_workbook

from app.deps import get_db, verify_supabase_token
from app.main import app
from app.services.fmeda_ai_service import FmedaAiService
from app.services.fmeda_sheet_service import STALE_PREFIX, SUM_WARNING_PREFIX

TEST_DB = "slikworks_b1317_b1_sync"
DOC = "6a1f0d50deffe78f6ae2b100"
PROJECT = "proj-b1"
R5 = "6a1f0d50deffe78f6ae2b101"     # metal-film resistor: open 40 / drift 60
C3 = "6a1f0d50deffe78f6ae2b102"     # carbon-film resistor, the untouched control
V1 = "6a1f0d50deffe78f6ae2b103"     # a voltage source

EFFECTS = {
    "systemEffects": [{"id": "se1", "title": "Loss of output", "description": ""}],
    "safetyMeasures": [{"id": "sm1", "name": "Window comparator", "description": ""}],
}


def _mongo_url() -> str:
    url = os.getenv("TEST_MONGO_URL", "mongodb://localhost:27017")
    try:
        pymongo.MongoClient(url, serverSelectionTimeoutMS=1500).admin.command("ping")
    except Exception:                                           # noqa: BLE001
        pytest.skip("no local mongod")
    return url


@pytest.fixture(scope="module")
def mongo():
    url = _mongo_url()
    yield url, pymongo.MongoClient(url)[TEST_DB]


@pytest.fixture(scope="module")
def client(mongo):
    url, _ = mongo

    async def _fake_user():
        return {"id": "u", "email": "t@slikworks.app"}

    async def _override_db():
        yield AsyncIOMotorClient(url)[TEST_DB]

    app.dependency_overrides[verify_supabase_token] = _fake_user
    app.dependency_overrides[get_db] = _override_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture
def ai_calls(monkeypatch):
    """The assistant, stubbed: every row it is asked about gets a Medium
    verdict, and the rows it saw are recorded."""
    seen: list = []

    async def fake_fill(self, rows, effects, measures, simulated=True):
        for r in rows:
            seen.append((r.component_name, r.failure_mode_key, r.failure_mode))
            r.residual_safety_violation = True
            r.residual_rationale = "stubbed"
            r.residual_safety_measure_id = "sm1"
            r.residual_safety_measure_name = "Window comparator"
            r.residual_coverage = "Medium"
            r.residual_source = "ai"
        return rows

    monkeypatch.setattr(FmedaAiService, "fill_rows", fake_fill)
    return seen


def _resistor(cid, name, tech, lam, modes, order):
    return {
        "_id": ObjectId(cid), "documentId": DOC, "projectId": PROJECT,
        "name": name, "order": order, "status": "computed",
        "request": {"component": {"component_class": "resistor", "technology": tech,
                                  "subtype": "standard"},
                    "environment": "E2"},
        "breakdown": {"lambda_op": lam, "modes": modes,
                      "modes_detail": {"status": "computed"}},
    }


def _seed(db, *, analysis_mode="simulation", with_source=False, runs=None):
    for col in ("reliability_documents", "reliability_components", "fmeda_sheets",
                "fault_simulation_runs", "netlist_imports"):
        db[col].delete_many({})
    db.reliability_documents.insert_one({
        "_id": ObjectId(DOC), "projectId": PROJECT, "name": "b1",
        "baseNorm": "Custom", "operatingNorm": "IEC61709", "modesNorm": "IEC61709",
        "environment": "E2", "analysisMode": analysis_mode, "effects": EFFECTS,
    })
    db.reliability_components.insert_many([
        _resistor(R5, "R5", "metal_film", 10.0, [
            {"mode": "open_circuit", "label": "Open circuit", "percent": 40.0,
             "lambda_mode": 4.0},
            {"mode": "drift", "label": "Drift", "percent": 60.0, "lambda_mode": 6.0}], 0),
        _resistor(C3, "C3", "carbon_film", 5.0, [
            {"mode": "open_circuit", "label": "Open circuit", "percent": 100.0,
             "lambda_mode": 5.0}], 1),
    ])
    if with_source:
        db.reliability_components.insert_one({
            "_id": ObjectId(V1), "documentId": DOC, "projectId": PROJECT,
            "name": "V1", "order": 2, "status": "computed",
            "request": {"source_kind": "voltage"},
            "breakdown": {"lambda_op": 5.0, "modes": []},
        })
    if runs:
        db.fault_simulation_runs.insert_one({
            "documentId": DOC, "projectId": PROJECT, "state": "done",
            "settings": {}, "runCount": len(runs), "runs": runs,
            "createdAt": "2026-10-19T00:00:00+00:00",
            "updatedAt": "2026-10-19T00:00:00+00:00"})


def _run(label, mode, *, detected=True, **extra):
    return {"faultId": 1, "label": label, "designator": label.split(":")[0],
            "mode": mode, "status": "ok", "detected": detected,
            "reasons": ["DC shift on v(out): 3.30 -> 3.63"] if detected else [],
            **extra}


def _sheet(client):
    r = client.get(f"/api/v1/reliability-standards/{DOC}/fmeda")
    assert r.status_code == 200, r.text
    return r.json()


def _rows(sheet, cid, key=None):
    return [r for r in sheet["rows"] if r["componentId"] == cid
            and (key is None or r["failureModeKey"] == key)]


def _generate(client):
    r = client.post(f"/api/v1/reliability-standards/{DOC}/fmeda/generate")
    assert r.status_code == 200, r.text
    return r.json()


def _judge_by_hand(client, cids):
    """Save a human 'no violation' verdict on every row of these components."""
    sheet = _sheet(client)
    for r in sheet["rows"]:
        if r["componentId"] in cids:
            r["residualSafetyViolation"] = False
            r["latentCoverage"] = "High"
            r["recommendedAction"] = "keep"
    saved = client.put(f"/api/v1/reliability-standards/{DOC}/fmeda", json=sheet)
    assert saved.status_code == 200, saved.text
    return saved.json()


def _put_modes(client, cid, overrides):
    r = client.put(f"/api/v1/components/{cid}/modes", json={"overrides": overrides})
    assert r.status_code == 200, r.text
    return r.json()


def _sum_warnings(sheet):
    return [w for w in sheet["warnings"] if w.startswith(SUM_WARNING_PREFIX)]


# -- D11: edits sync in place -------------------------------------------------

def test_an_edited_percent_and_label_rerate_the_rows_and_keep_the_judgement(
        client, mongo, ai_calls):
    _, db = mongo
    _seed(db)
    _generate(client)
    before = _judge_by_hand(client, {R5, C3})
    drift_before = {r["id"]: r for r in _rows(before, R5, "drift")}
    c3_before = {r["id"]: r for r in _rows(before, C3)}
    ai_calls.clear()

    _put_modes(client, R5, [{"kind": "edit", "mode": "drift", "percent": 50.0,
                             "label": "Value drift", "note": "measured on the bench"}])

    sheet = _sheet(client)
    drift = _rows(sheet, R5, "drift")
    assert {r["id"] for r in drift} == set(drift_before)       # same rows, in place
    for r in drift:
        assert r["failureMode"] == "Value drift"
        assert r["failureModeDistribution"] == pytest.approx(50.0)
        assert r["failureRateFm"] == pytest.approx(5.0)           # 10 FIT x 50%
        assert r["modeSource"] == "edited"
        assert r["modeNote"] == "measured on the bench"
        # the human judgement survived
        assert r["residualSafetyViolation"] is False
        assert r["residualSource"] == "user"
        assert r["latentCoverage"] == "High"
        assert r["recommendedAction"] == "keep"
    # the other component is untouched
    assert {r["id"]: r for r in _rows(sheet, C3)} == c3_before
    # nothing new to assess
    assert ai_calls == []
    # D2: 40 + 50 = 90%, named, not blocked, not normalised
    sums = _sum_warnings(sheet)
    assert len(sums) == 1 and "R5 (90%)" in sums[0] and "C3" not in sums[0]

    # fixing the sum clears the warning
    _put_modes(client, R5, [{"kind": "edit", "mode": "drift", "percent": 60.0,
                             "label": "Value drift"}])
    assert _sum_warnings(_sheet(client)) == []


def test_removing_a_mode_drops_its_rows_and_restoring_it_from_the_sheet_brings_them_back(
        client, mongo, ai_calls):
    _, db = mongo
    _seed(db)
    _generate(client)
    _judge_by_hand(client, {R5})
    drift_ids = {r["id"] for r in _rows(_sheet(client), R5, "drift")}

    _put_modes(client, R5, [{"kind": "remove", "mode": "open_circuit",
                             "note": "potted, cannot open"}])
    sheet = _sheet(client)
    assert _rows(sheet, R5, "open_circuit") == []
    assert {r["id"] for r in _rows(sheet, R5, "drift")} == drift_ids
    assert [r["rowNumber"] for r in sheet["rows"]] == list(range(1, len(sheet["rows"]) + 1))

    # D3: the removal's note reaches the export even though it has no row
    xlsx = client.get(f"/api/v1/reliability-standards/{DOC}/fmeda/export")
    assert xlsx.status_code == 200, xlsx.text
    ws = load_workbook(io.BytesIO(xlsx.content))["Mode Changes"]
    assert [c.value for c in ws[2]][:4] == ["R5", "open_circuit", "Open circuit", "removed"]
    assert ws.cell(row=2, column=7).value == "potted, cannot open"

    # the sheet's Add-failure-mode offers it back, and adding it restores it
    offered = client.get(
        f"/api/v1/reliability-standards/{DOC}/components/{R5}/available-modes").json()
    assert [m["mode"] for m in offered] == ["open_circuit"]
    ai_calls.clear()
    r = client.post(f"/api/v1/reliability-standards/{DOC}/components/{R5}/failure-modes",
                    json={"mode": "open_circuit", "name": "Open circuit",
                          "distributionPct": 40.0})
    assert r.status_code == 200, r.text
    restored = _rows(r.json(), R5, "open_circuit")
    assert len(restored) == 1
    assert restored[0]["modeSource"] == "standard"     # a plain restore, not an edit
    assert restored[0]["failureRateFm"] == pytest.approx(4.0)
    assert ai_calls == [("R5", "open_circuit", "Open circuit")]
    stored = db.reliability_components.find_one({"_id": ObjectId(R5)})
    assert stored["modeOverrides"] == []
    # the drift rows and their judgement are still there
    assert all(r["residualSource"] == "user" for r in _rows(r.json(), R5, "drift"))


def test_adding_a_custom_mode_from_the_sheet_writes_a_custom_override(
        client, mongo, ai_calls):
    _, db = mongo
    _seed(db)
    _generate(client)
    _judge_by_hand(client, {C3})
    ai_calls.clear()

    r = client.post(f"/api/v1/reliability-standards/{DOC}/components/{R5}/failure-modes",
                    json={"name": "Thermal runaway", "distributionPct": 30.0,
                          "description": "element overheats and drifts high"})
    assert r.status_code == 200, r.text
    sheet = r.json()
    custom = [x for x in _rows(sheet, R5) if x["failureMode"] == "Thermal runaway"]
    assert len(custom) == 1
    key = custom[0]["failureModeKey"]
    assert key.startswith("cm_") and len(key) == 11
    assert custom[0]["modeSource"] == "custom"
    assert custom[0]["modeDescription"] == "element overheats and drifts high"
    assert custom[0]["failureRateFm"] == pytest.approx(3.0)
    assert custom[0]["residualFailureRate"] == pytest.approx(0.3)   # Medium: 3 x 0.1
    assert custom[0]["simulateAs"] is None                           # not mapped yet
    assert ai_calls == [("R5", key, "Thermal runaway")]
    # stored as an override on the component, not appended to the breakdown
    stored = db.reliability_components.find_one({"_id": ObjectId(R5)})
    assert stored["modeOverrides"] == [{
        "kind": "custom", "mode": key, "label": "Thermal runaway", "percent": 30.0,
        "description": "element overheats and drifts high"}]
    # the other component keeps its human judgement
    assert all(x["residualSource"] == "user" for x in _rows(sheet, C3))
    assert "R5 (130%)" in _sum_warnings(sheet)[0]

    # a mode the component already has is refused, not duplicated
    dup = client.post(f"/api/v1/reliability-standards/{DOC}/components/{R5}/failure-modes",
                      json={"mode": "drift", "name": "Drift", "distributionPct": 10.0})
    assert dup.status_code == 422


# -- D11: stale evidence ------------------------------------------------------

def test_remapping_a_simulated_mode_marks_its_rows_stale_until_reverted(
        client, mongo, ai_calls):
    _, db = mongo
    _seed(db, runs=[_run("R5:drift[pct=50]", "drift"),
                    _run("R5:open_circuit", "open_circuit", detected=False)])
    sheet = _generate(client)
    drift = _rows(sheet, R5, "drift")[0]
    evidence = drift["localEffect"]
    assert drift["simulated"] and evidence.startswith("at +50% drift: ")
    assert drift["simulateAs"] == "drift" and drift["stale"] is False

    _put_modes(client, R5, [{"kind": "edit", "mode": "drift", "params": {"pct": [20.0, -20.0]}}])
    drift = _rows(_sheet(client), R5, "drift")[0]
    assert drift["stale"] is True
    assert drift["localEffect"] == STALE_PREFIX + evidence
    assert drift["simulated"] is True                     # the evidence is kept
    assert _rows(_sheet(client), R5, "open_circuit")[0]["stale"] is False

    _put_modes(client, R5, [])
    drift = _rows(_sheet(client), R5, "drift")[0]
    assert drift["stale"] is False
    assert drift["localEffect"] == evidence


def test_a_swept_campaign_rolls_up_conservatively_under_one_heading(
        client, mongo, ai_calls):
    _, db = mongo
    _seed(db, runs=[
        _run("R5:drift#1[pct=20]", "drift", variant=1, variantCount=2,
             variantParams={"pct": 20.0}, simulateAs="drift"),
        _run("R5:drift#2[pct=-20]", "drift", detected=False, variant=2,
             variantCount=2, variantParams={"pct": -20.0}, simulateAs="drift"),
    ])
    sheet = _generate(client)
    drift = _rows(sheet, R5, "drift")
    assert len(drift) == 1                                  # one heading per mode
    row = drift[0]
    assert row["simulated"] is True and row["simulationDetected"] is False
    assert row["failureRateFm"] == pytest.approx(6.0)       # lambda not split
    assert [v["text"] for v in row["variantResults"]] == [
        "at +20% drift: detected, DC shift on v(out): 3.30 -> 3.63",
        "at -20% drift: not detected"]


# -- F15 D15-1: external sources ----------------------------------------------

def test_an_external_source_is_evidence_only_until_it_is_made_part_of_the_item(
        client, mongo, ai_calls):
    _, db = mongo
    _seed(db, with_source=True)
    _put_modes(client, V1, [
        {"kind": "custom", "label": "Over-voltage", "percent": 50.0,
         "simulateAs": "drift", "params": {"pct": 20.0}},
        {"kind": "custom", "label": "Loss of supply", "percent": 50.0}])
    _generate(client)
    sheet = _sheet(client)
    v1 = _rows(sheet, V1)
    assert len(v1) == 2
    assert all(r["external"] and r["failureRateFm"] == 0.0 for r in v1)

    metrics = client.get(f"/api/v1/reliability-standards/{DOC}/fmeda/metrics").json()
    se1 = metrics["systemEffectMetrics"][0]
    assert se1["totalFailureRate"] == pytest.approx(15.0)     # R5 10 + C3 5, no V1
    assert metrics["externalRows"] == {"count": 2, "componentIds": [V1]}
    assert metrics["incompleteRows"]["count"] == 0

    r = client.put(f"/api/v1/components/{V1}/source-scope", json={"sourceScope": "item"})
    assert r.status_code == 200, r.text
    v1 = _rows(_sheet(client), V1)
    assert [r_["external"] for r_ in v1] == [False, False]
    assert sum(r_["failureRateFm"] for r_ in v1) == pytest.approx(5.0)
    metrics = client.get(f"/api/v1/reliability-standards/{DOC}/fmeda/metrics").json()
    assert metrics["systemEffectMetrics"][0]["totalFailureRate"] == pytest.approx(20.0)
    assert metrics["externalRows"]["count"] == 0


# -- F16 O6: a lambda change flows into the rows ------------------------------

def test_a_lambda_change_resyncs_the_rows_and_names_the_override(client, mongo, ai_calls):
    from app.services.fmeda_sync import sync_component_rows

    url, db = mongo
    _seed(db)
    _generate(client)
    _judge_by_hand(client, {R5})
    ids = {r["id"] for r in _rows(_sheet(client), R5)}

    # What A1's rate-override PATCH stores: a new lambda and its audit.
    db.reliability_components.update_one({"_id": ObjectId(R5)}, {"$set": {
        "breakdown.lambda_op": 20.0,
        "breakdown.modes": [
            {"mode": "open_circuit", "label": "Open circuit", "percent": 40.0,
             "lambda_mode": 8.0},
            {"mode": "drift", "label": "Drift", "percent": 60.0, "lambda_mode": 12.0}],
        "breakdown.overrides": {"lambda_op": {"value": 20.0, "computed": 10.0,
                                              "note": "field data"}}}})

    async def go():
        await sync_component_rows(AsyncIOMotorClient(url)[TEST_DB], DOC, R5,
                                  reason="rate_override")
    asyncio.new_event_loop().run_until_complete(go())

    rows = _rows(_sheet(client), R5)
    assert {r["id"] for r in rows} == ids
    assert all(r["componentFailureRate"] == pytest.approx(20.0) for r in rows)
    assert all(r["lambdaSource"] == "overridden" and r["lambdaOverrides"] == ["lambda_op"]
               for r in rows)
    drift = [r for r in rows if r["failureModeKey"] == "drift"][0]
    assert drift["failureRateFm"] == pytest.approx(12.0)
    assert drift["residualSafetyViolation"] is False and drift["residualSource"] == "user"

    xlsx = client.get(f"/api/v1/reliability-standards/{DOC}/fmeda/export")
    ws = load_workbook(io.BytesIO(xlsx.content))["FMEDA"]
    header = [c.value for c in ws[1]]
    col = header.index("λ Source") + 1
    assert ws.cell(row=2, column=col).value == "overridden: λ_op"


# -- no sheet, legacy sheet -----------------------------------------------------

def test_a_document_without_a_sheet_gets_none_from_a_mode_edit(client, mongo, ai_calls):
    _, db = mongo
    _seed(db)
    _put_modes(client, R5, [{"kind": "edit", "mode": "drift", "percent": 50.0}])
    assert db.fmeda_sheets.find_one({"documentId": DOC}) is None
    assert ai_calls == []


def test_a_sheet_stored_before_the_batch_is_read_and_synced_without_losing_anything(
        client, mongo, ai_calls):
    _, db = mongo
    _seed(db)

    def legacy(rid, n, mode, alpha, fm):
        return {"id": rid, "rowNumber": n, "componentId": R5, "componentName": "R5",
                "componentFailureRate": 10.0, "failureMode": mode,
                "failureModeDistribution": alpha, "failureRateFm": fm,
                "localEffect": "at +50% drift: DC shift" if mode == "drift" else
                "not simulated", "simulated": mode == "drift",
                "simulationDetected": True if mode == "drift" else None,
                "incomplete": False, "systemEffectId": "se1",
                "systemEffectTitle": "Loss of output",
                "residualSafetyViolation": False, "residualRationale": "by hand",
                "residualSource": "user", "residualCoverage": "None",
                "latentSafetyViolation": False, "latentCoverage": "None",
                "residualFailureRate": 0.0, "latentFailureRate": 0.0,
                "dpfDetected": 0.0, "status": "Completed", "recommendedAction": ""}

    db.fmeda_sheets.insert_one({
        "documentId": DOC, "generatedAt": "2026-10-01T00:00:00+00:00",
        "simulationRunId": None, "warnings": [],
        "rows": [legacy("legacy_oc", 1, "open_circuit", 40.0, 4.0),
                 legacy("legacy_drift", 2, "drift", 60.0, 6.0)]})

    got = _sheet(client)
    assert [r["failureModeKey"] for r in got["rows"]] == ["open_circuit", "drift"]

    _put_modes(client, R5, [{"kind": "edit", "mode": "drift", "percent": 50.0}])
    rows = {r["id"]: r for r in _sheet(client)["rows"]}
    assert set(rows) == {"legacy_oc", "legacy_drift"}
    drift = rows["legacy_drift"]
    assert drift["failureMode"] == "Drift"                  # now the label
    assert drift["failureRateFm"] == pytest.approx(5.0)
    assert drift["stale"] is False                          # same mechanism as before
    assert drift["localEffect"] == "at +50% drift: DC shift"
    assert drift["residualRationale"] == "by hand" and drift["status"] == "Completed"
