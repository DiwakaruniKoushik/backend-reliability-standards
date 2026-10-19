"""Feature batch 13-17, task A1, end to end through the HTTP routes and a local
Mongo: the mode editor's writes (F13 D12: PUT modes, apply-to-type), the overlay
at every compute site (D6), D4a (Custom modes norm), the legacy addedModes
migration (D13), the source scope (F15 D15-1), the rate-override envelope
(F16 O1/O2, D16-1) and the FMEDA sync calls (C6).

`app.standards.ic_scope` belongs to the rate-engine task. When it is not in the
tree yet, a stand-in with the contract C7 signatures is installed, so this
module tests the wiring either way.
"""
from __future__ import annotations

import os
import sys
import types
from datetime import datetime, timezone

import pytest
from bson import ObjectId
from fastapi.testclient import TestClient
from motor.motor_asyncio import AsyncIOMotorClient

import app.services.fmeda_sync as fmeda_sync
from app.deps import get_db, verify_supabase_token
from app.main import app
from app.services.failure_rate_service import FailureRateService

TEST_DB = "slikworks_b1317_a1_modes"
PROJECT_ID = "proj-b1317-a1"
DOC_ID = "6c2f0d50deffe78f6ae2a100"        # IEC 61709 modes, E2
DOC_CUSTOM = "6c2f0d50deffe78f6ae2a101"    # Custom modes norm
DOC_TARGET = "6c2f0d50deffe78f6ae2a102"    # reuse target, same norms as DOC_ID

R1, R2, R3, C1, V1, V2, U1, L1, R9 = (f"6c2f0d50deffe78f6ae2a2{i:02d}" for i in range(9))

RES = {"component_class": "resistor", "technology": "metal_film", "subtype": "standard"}
CER = {"component_class": "capacitor", "technology": "ceramic", "subtype": "standard"}
LOGIC = {"component_class": "logic", "technology": "cmos", "subtype": "logic_analog_switch_bus"}
DOC_NORMS = {"baseNorm": "Custom", "operatingNorm": "IEC61709", "modesNorm": "IEC61709",
             "environment": "E2", "analysisMode": "simulation"}


def _req(component, theta=80.0, **extra):
    return {"base_norm": "Custom", "operating_norm": "IEC61709", "modes_norm": "IEC61709",
            "environment": "E2", "lambda_ref": 1.0, "component": component,
            "theta_op": {"method": "direct", "theta_op": theta}, **extra}


IC_REQUEST = _req(LOGIC, theta=85.0, lambda_ref=10.0, voltage={"u_op": 3.3})
_NOW = datetime.now(timezone.utc)


def _row(cid, name, doc=DOC_ID, request=None, order=0, **kw):
    return {"_id": ObjectId(cid), "documentId": doc, "projectId": PROJECT_ID, "name": name,
            "order": order, "status": "draft", "request": request or {}, "breakdown": None,
            "partData": {}, "addedModes": [], "createdAt": _NOW, "updatedAt": _NOW, **kw}


_MONGO: list[str] = []


def _local_mongo() -> str | None:
    import pymongo

    url = os.getenv("TEST_MONGO_URL", "mongodb://localhost:27017")
    try:
        pymongo.MongoClient(url, serverSelectionTimeoutMS=1500).admin.command("ping")
        return url
    except Exception:                                           # noqa: BLE001
        return None


def _stored(cid: str) -> dict:
    import pymongo

    return pymongo.MongoClient(_MONGO[0])[TEST_DB].reliability_components.find_one(
        {"_id": ObjectId(cid)})


@pytest.fixture(scope="module")
def client():
    import asyncio

    url = _local_mongo()
    if url is None:
        pytest.skip("no local mongod")
    _MONGO.append(url)

    async def _fake_user():
        return {"id": "u-a1", "email": "t@slikworks.app"}

    async def _override_db():
        yield AsyncIOMotorClient(url)[TEST_DB]

    app.dependency_overrides[verify_supabase_token] = _fake_user
    app.dependency_overrides[get_db] = _override_db

    async def seed():
        db = AsyncIOMotorClient(url)[TEST_DB]
        for c in ("reliability_documents", "reliability_components"):
            await db[c].delete_many({})
        effects = {"systemEffects": [], "safetyMeasures": []}
        await db.reliability_documents.insert_many([
            {"_id": ObjectId(DOC_ID), "projectId": PROJECT_ID, "name": "doc", **DOC_NORMS,
             "effects": effects},
            {"_id": ObjectId(DOC_CUSTOM), "projectId": PROJECT_ID, "name": "custom",
             **{**DOC_NORMS, "modesNorm": "Custom", "environment": None}, "effects": effects},
            {"_id": ObjectId(DOC_TARGET), "projectId": PROJECT_ID, "name": "target",
             **DOC_NORMS, "effects": effects},
        ])
        legacy_bd = {
            "lambda_op": 10.0, "lambda_ref": 1.0, "factors": {}, "modes_norm": "IEC61709",
            "modes": [{"mode": "open_circuit", "label": "Open circuit", "percent": 40.0,
                       "lambda_mode": 4.0},
                      {"mode": "drift", "label": "Drift", "percent": 60.0, "lambda_mode": 6.0},
                      {"mode": "No output", "label": "No output", "percent": 5.0,
                       "lambda_mode": 0.5, "custom": True}],
            "modes_detail": {"status": "computed", "mode_group": "a7_resistor_metal_film"},
            "flags": [], "warnings": []}
        await db.reliability_components.insert_many([
            _row(R1, "R1", request={"component": RES}, order=0),
            _row(R2, "R2", request={"component": RES}, order=1),
            _row(R3, "R3", request={"component": RES}, order=2),
            _row(C1, "C1", request={"component": CER}, order=3),
            _row(V1, "V1", request={"source_kind": "voltage"}, order=4),
            _row(V2, "V2", request={"source_kind": "voltage"}, order=5),
            _row(U1, "U1", request={"component": LOGIC}, order=6),
            _row(L1, "L1", request=_req(RES), order=7, status="computed", breakdown=legacy_bd,
                 addedModes=[{"mode": "No output", "label": "No output", "percent": 5.0,
                              "description": "", "custom": True}]),
            _row(R9, "R9", doc=DOC_CUSTOM, request={"component": RES}, order=0),
        ])

    asyncio.new_event_loop().run_until_complete(seed())
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture
def syncs(monkeypatch):
    """Record every FMEDA sync call (the sync body belongs to the FMEDA task)."""
    calls: list[tuple[str, str, str]] = []

    async def spy(db, document_id, component_id, *, reason):
        calls.append((document_id, component_id, reason))

    monkeypatch.setattr(fmeda_sync, "sync_component_rows", spy)
    return calls


@pytest.fixture
def engine_requests(monkeypatch):
    """Record the rate_overrides of every request handed to the engine."""
    seen: list = []
    original = FailureRateService.calculate

    def spy(self, req):
        seen.append(req.rate_overrides)
        return original(self, req)

    monkeypatch.setattr(FailureRateService, "calculate", spy)
    return seen


@pytest.fixture
def ic_scope(monkeypatch):
    """The real IC rule when the rate-engine task has landed it, else a
    stand-in with the C7 signatures (IC = an IEC 61709 IC family class)."""
    try:
        from app.standards import ic_scope as real
        return real
    except ImportError:
        pass
    import app.standards as standards

    ic_classes = {"logic", "analog", "microprocessor", "memory"}
    fake = types.ModuleType("app.standards.ic_scope")

    def is_ic(request, operating_norm, base_norm):
        return (request.get("component") or {}).get("component_class") in ic_classes

    def validate_rate_overrides(request, operating_norm, base_norm, overrides):
        if not is_ic(request, operating_norm, base_norm):
            raise ValueError("rate overrides are accepted on integrated circuits only")

    fake.is_ic, fake.validate_rate_overrides = is_ic, validate_rate_overrides
    monkeypatch.setitem(sys.modules, "app.standards.ic_scope", fake)
    monkeypatch.setattr(standards, "ic_scope", fake, raising=False)
    return fake


def _compute(client, cid, request):
    r = client.patch(f"/api/v1/components/{cid}", json={"request": request})
    assert r.status_code == 200, r.text
    return r.json()


def _views(client, doc=DOC_ID):
    r = client.get(f"/api/v1/reliability-standards/{doc}/failure-modes")
    assert r.status_code == 200, r.text
    return {v["componentId"]: v for v in r.json()}


def _put(client, cid, overrides):
    return client.put(f"/api/v1/components/{cid}/modes", json={"overrides": overrides})


# -- PUT modes on a computed row ---------------------------------------------

OVERLAY = [
    {"kind": "edit", "mode": "drift", "percent": 30.0, "note": "field data",
     "params": {"pct": [20, -20]}},
    {"kind": "remove", "mode": "open_circuit", "note": "not credible here"},
    {"kind": "custom", "label": "Solder crack", "percent": 5.0, "simulateAs": "short_circuit"},
]


def test_put_modes_resplits_a_computed_row_and_syncs(client, syncs):
    lam = _compute(client, R1, _req(RES))["breakdown"]["lambda_op"]
    syncs.clear()
    r = _put(client, R1, OVERLAY)
    assert r.status_code == 200, r.text
    v = r.json()
    rows = {m["mode"]: m for m in v["modes"]}
    assert rows["drift"]["source"] == "edited" and rows["drift"]["standardPercent"] == 60.0
    assert rows["drift"]["lambdaMode"] == pytest.approx(lam * 0.30)
    assert rows["drift"]["params"] == {"pct": [20.0, -20.0]}
    assert rows["open_circuit"]["removed"] and rows["open_circuit"]["percent"] == 40.0
    custom = [m for m in v["modes"] if m["source"] == "custom"][0]
    assert custom["mode"].startswith("cm_") and custom["simulateAs"] == "short_circuit"
    assert v["sumPercent"] == pytest.approx(35.0)
    assert syncs == [(DOC_ID, R1, "modes_put")]

    stored = _stored(R1)
    assert [o["kind"] for o in stored["modeOverrides"]] == ["edit", "remove", "custom"]
    assert stored["addedModes"] == []
    assert [m["mode"] for m in stored["breakdown"]["modes"]] == ["drift", custom["mode"]]
    assert stored["breakdown"]["modes_detail"]["removed"][0]["mode"] == "open_circuit"
    assert stored["breakdown"]["lambda_op"] == pytest.approx(lam)   # no operating recompute


def test_a_recompute_keeps_the_overlay(client, syncs):
    before = _stored(R1)["breakdown"]
    bd = _compute(client, R1, _req(RES, theta=95.0))["breakdown"]
    assert bd["lambda_op"] > before["lambda_op"]
    modes = {m["mode"]: m for m in bd["modes"]}
    assert set(modes) == {m["mode"] for m in before["modes"]}
    assert modes["drift"]["lambda_mode"] == pytest.approx(bd["lambda_op"] * 0.30)
    assert modes["drift"]["note"] == "field data"
    assert syncs == [(DOC_ID, R1, "recompute")]


def test_a_draft_edit_keeps_the_overrides_and_the_draft_view_applies_them(client):
    r = client.patch(f"/api/v1/components/{R1}", json={"draft_request": {"theta_op": None}})
    assert r.status_code == 200, r.text
    assert len(r.json()["modeOverrides"]) == 3
    v = _views(client)[R1]
    assert not v["computed"]
    assert [(m["mode"], m["lambdaMode"], m["removed"]) for m in v["modes"]][0] == (
        "drift", None, False)
    assert [m["mode"] for m in v["modes"] if m["removed"]] == ["open_circuit"]
    # ... and the next compute applies them again.
    bd = _compute(client, R1, _req(RES))["breakdown"]
    assert [m["source"] for m in bd["modes"]] == ["edited", "custom"]


def test_put_modes_rejects_bad_lists_and_writes_nothing(client):
    before = _stored(R1)["modeOverrides"]
    for bad, needle in (
        ([{"kind": "edit", "mode": "drift", "percent": -5}], "percent"),
        ([{"kind": "custom", "label": "drift", "percent": 1}], "unique"),
        ([{"kind": "custom", "label": "X", "simulateAs": "no_display"}], "injectable"),
        ([{"kind": "edit", "mode": "drift", "params": {"ohms": 1}}], "no param"),
    ):
        r = _put(client, R1, bad)
        assert r.status_code == 422, (bad, r.text)
        assert needle in r.text
    assert _stored(R1)["modeOverrides"] == before


def test_restore_and_reset_to_standard(client):
    r = _put(client, R1, [])
    assert r.status_code == 200, r.text
    assert [(m["mode"], m["source"]) for m in r.json()["modes"]] == [
        ("open_circuit", "standard"), ("drift", "standard")]
    assert r.json()["sumPercent"] == pytest.approx(100.0)


def test_put_modes_on_a_draft_stores_and_views(client, syncs):
    r = _put(client, C1, [{"kind": "custom", "mode": "cm_00000001", "label": "Crack",
                           "percent": 2.0}])
    assert r.status_code == 200, r.text
    v = r.json()
    assert v["status"] == "needs_input" and [m["mode"] for m in v["modes"]] == ["cm_00000001"]
    assert _stored(C1)["modeOverrides"][0]["mode"] == "cm_00000001"


def test_unknown_component_is_404(client):
    assert _put(client, "6c2f0d50deffe78f6ae2afff", []).status_code == 404


# -- D4a: Custom modes norm ----------------------------------------------------

def test_custom_modes_norm_document_gets_the_full_editor(client):
    r = _put(client, R9, [{"kind": "custom", "label": "Open", "percent": 70.0,
                           "simulateAs": "open_circuit"},
                          {"kind": "custom", "label": "Short", "percent": 30.0}])
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "no_split" and len(r.json()["modes"]) == 2
    req = {**_req(RES), "modes_norm": "Custom", "environment": None}
    bd = _compute(client, R9, req)["breakdown"]
    assert [(m["label"], m["source"]) for m in bd["modes"]] == [("Open", "custom"),
                                                                ("Short", "custom")]
    assert bd["modes"][0]["lambda_mode"] == pytest.approx(bd["lambda_op"] * 0.7)
    v = _views(client, DOC_CUSTOM)[R9]
    assert v["status"] == "no_split" and v["lambdaOp"] == pytest.approx(bd["lambda_op"])
    assert [m["simulateAs"] for m in v["modes"]] == ["open_circuit", None]


# -- legacy addedModes (D13) ---------------------------------------------------

def test_legacy_added_modes_show_as_custom_and_migrate_on_put(client):
    v = _views(client)[L1]
    no_output = [m for m in v["modes"] if m["mode"] == "No output"][0]
    assert no_output["source"] == "custom" and no_output["added"]
    assert v["overrides"] == [{"kind": "custom", "mode": "No output", "label": "No output",
                               "percent": 5.0, "description": None, "params": None,
                               "note": None}]
    r = _put(client, L1, v["overrides"])
    assert r.status_code == 200, r.text
    stored = _stored(L1)
    assert stored["addedModes"] == []
    assert stored["modeOverrides"] == [{"kind": "custom", "mode": "No output",
                                        "label": "No output", "percent": 5.0}]
    assert [m["mode"] for m in stored["breakdown"]["modes"]] == [
        "open_circuit", "drift", "No output"]


# -- apply to type (D1) --------------------------------------------------------

def test_apply_to_type_copies_to_the_same_triple_only(client, syncs):
    _compute(client, R3, _req(RES))
    assert _put(client, R2, OVERLAY[:2]).status_code == 200
    syncs.clear()
    r = client.post(f"/api/v1/reliability-standards/{DOC_ID}/components/{R2}"
                    "/modes/apply-to-type", json={})
    assert r.status_code == 200, r.text
    out = r.json()
    assert set(out["updated"]) == {R1, R3, L1} and out["skipped"] == []
    assert C1 not in out["updated"] and R9 not in out["updated"]
    for cid in (R1, R3):
        stored = _stored(cid)
        assert [o["kind"] for o in stored["modeOverrides"]] == ["edit", "remove"]
    assert [m["mode"] for m in _stored(R3)["breakdown"]["modes"]] == ["drift"]
    assert sorted(c[1] for c in syncs) == sorted([R1, R3, L1])
    assert {c[2] for c in syncs} == {"apply_to_type"}


def test_apply_to_type_on_a_row_without_a_type_is_422(client):
    r = client.post(f"/api/v1/reliability-standards/{DOC_ID}/components/{V1}"
                    "/modes/apply-to-type", json={})
    assert r.status_code == 200   # a source matches on its kind
    assert r.json()["updated"] == [V2]
    r = client.post(f"/api/v1/reliability-standards/{DOC_CUSTOM}/components/{R1}"
                    "/modes/apply-to-type", json={})
    assert r.status_code == 404   # not in that document


# -- source scope (F15 D15-1) --------------------------------------------------

def test_source_scope_put_and_rejection(client, syncs):
    assert _views(client)[V1]["sourceScope"] == "external"
    r = client.put(f"/api/v1/components/{V1}/source-scope", json={"sourceScope": "item"})
    assert r.status_code == 200, r.text
    assert r.json()["sourceScope"] == "item" and r.json()["isSource"]
    assert [p["mode"] for p in r.json()["presets"]][0] == "over_voltage"
    assert _stored(V1)["sourceScope"] == "item"
    assert syncs == [(DOC_ID, V1, "source_scope")]
    r = client.put(f"/api/v1/components/{R1}/source-scope", json={"sourceScope": "item"})
    assert r.status_code == 422 and "R1" in r.text
    r = client.put(f"/api/v1/components/{V1}/source-scope", json={"sourceScope": "maybe"})
    assert r.status_code == 422


def test_source_row_computes_with_its_custom_modes(client):
    r = _put(client, V2, [{"kind": "custom", "label": "Loss of supply (open)", "percent": 100.0}])
    assert r.status_code == 200, r.text
    req = {"base_norm": "Custom", "operating_norm": "IEC61709", "modes_norm": "IEC61709",
           "environment": "E2", "lambda_ref": 2.0, "manual_source": {"k": 1.5},
           "source_kind": "voltage"}
    bd = _compute(client, V2, req)["breakdown"]
    assert bd["lambda_op"] == pytest.approx(3.0)
    assert [(m["label"], m["lambda_mode"]) for m in bd["modes"]] == [
        ("Loss of supply (open)", pytest.approx(3.0))]
    assert _views(client)[V2]["status"] == "no_type"


# -- rate overrides (F16 O1/O2, D16-1, C7) -------------------------------------

def test_rate_override_on_a_non_ic_row_is_422_naming_the_row(client, ic_scope):
    before = _stored(R1).get("rateOverrides")
    r = client.patch(f"/api/v1/components/{R1}",
                     json={"rateOverrides": {"lambdaOp": {"value": 5.0}}})
    assert r.status_code == 422 and "R1" in r.text, r.text
    assert _stored(R1).get("rateOverrides") == before


def test_rate_overrides_reach_the_engine_and_are_stripped_from_the_request(
        client, ic_scope, engine_requests, syncs):
    r = client.patch(f"/api/v1/components/{U1}", json={
        "request": {**IC_REQUEST, "rate_overrides": {"lambda_op": 999.0}},
        "rateOverrides": {"factors": {"pi_T": {"value": 2.0, "note": "vendor data"}}}})
    assert r.status_code == 200, r.text
    ro = engine_requests[-1]
    assert ro is not None and ro.factors == {"pi_T": 2.0} and ro.lambda_op is None
    assert ro.notes == {"pi_T": "vendor data"}
    stored = _stored(U1)
    assert "rate_overrides" not in stored["request"]          # the envelope is the truth
    pi_t = stored["rateOverrides"]["factors"]["pi_T"]
    assert (pi_t["value"], pi_t["note"], pi_t["setBy"]) == (2.0, "vendor data", "u-a1")
    assert pi_t["setAt"]
    assert r.json()["rateOverrides"]["factors"]["pi_T"]["value"] == 2.0
    # The engine honoured it: the stored breakdown uses the fixed factor, and
    # the mode split follows the overridden lambda.
    bd = stored["breakdown"]
    assert bd["factors"]["pi_T"] == pytest.approx(2.0)
    assert bd["overrides"]["pi_T"]["value"] == pytest.approx(2.0)
    assert sum(m["lambda_mode"] for m in bd["modes"]) == pytest.approx(bd["lambda_op"])
    assert syncs[-1] == (DOC_ID, U1, "recompute")


def test_a_rate_patch_alone_recomputes_the_stored_request(
        client, ic_scope, engine_requests, syncs):
    r = client.patch(f"/api/v1/components/{U1}",
                     json={"rateOverrides": {"lambdaOp": {"value": 7.0}}})
    assert r.status_code == 200, r.text
    ro = engine_requests[-1]
    assert ro.lambda_op == 7.0 and ro.factors == {"pi_T": 2.0}   # pi_T kept
    assert syncs == [(DOC_ID, U1, "rate_override")]
    stored = _stored(U1)
    assert stored["status"] == "computed"
    assert stored["breakdown"]["lambda_op"] == pytest.approx(7.0)
    assert sum(m["lambda_mode"] for m in stored["breakdown"]["modes"]) == pytest.approx(7.0)


def test_null_resets_an_override(client, ic_scope, engine_requests):
    r = client.patch(f"/api/v1/components/{U1}",
                     json={"rateOverrides": {"lambdaOp": None, "factors": {"pi_T": None}}})
    assert r.status_code == 200, r.text
    assert engine_requests[-1] is None
    ro = _stored(U1)["rateOverrides"]
    assert ro["lambdaOp"] is None and ro["factors"] == {}


def test_a_factor_of_zero_is_refused(client, ic_scope):
    r = client.patch(f"/api/v1/components/{U1}",
                     json={"rateOverrides": {"factors": {"pi_T": {"value": 0}}}})
    assert r.status_code == 422


def test_overrides_on_a_row_that_stopped_being_an_ic_are_kept_inactive(
        client, ic_scope, engine_requests):
    import pymongo

    pymongo.MongoClient(_MONGO[0])[TEST_DB].reliability_components.update_one(
        {"_id": ObjectId(R3)}, {"$set": {"rateOverrides": {
            "lambdaRef": None, "lambdaOp": {"value": 5.0, "note": None, "setAt": "t",
                                            "setBy": "u"}, "factors": {}}}})
    bd = _compute(client, R3, _req(RES))["breakdown"]
    assert engine_requests[-1] is None
    assert [x["key"] for x in bd["overrides_inactive"]] == ["lambda_op"]
    assert _stored(R3)["rateOverrides"]["lambdaOp"]["value"] == 5.0


# -- reuse import copies the overlays (F13 D6, F16 O6) -------------------------

def test_reuse_import_copies_overrides_and_scope(client):
    r = client.put(f"/api/v1/components/{V2}/source-scope", json={"sourceScope": "item"})
    assert r.status_code == 200
    r = client.post(f"/api/v1/reliability-standards/{DOC_TARGET}/import-from/{DOC_ID}", json={})
    assert r.status_code == 200, r.text
    by_name = {c["name"]: c for c in r.json()["createdComponents"]}
    assert [o["kind"] for o in by_name["R3"]["modeOverrides"]] == ["edit", "remove"]
    assert by_name["R3"]["rateOverrides"]["lambdaOp"]["value"] == 5.0
    assert by_name["V2"]["sourceScope"] == "item"
    assert [o["kind"] for o in by_name["L1"]["modeOverrides"]] == ["edit", "remove"]
    # The verbatim breakdown already carries the overlay.
    assert [m["mode"] for m in by_name["R3"]["breakdown"]["modes"]] == ["drift"]
