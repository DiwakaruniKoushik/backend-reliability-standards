# tests/test_iec61508_e2e.py
"""F19 end to end, the way the site drives it: a real uvicorn on a real port,
a local Mongo (never the preview DB), and every step through the HTTP API.

  create an IEC 61508 document -> effects + measures -> generate the sheet
  (AI assessed) -> first Metrics visit (no inputs yet) -> set the system
  parameters -> metrics -> change them -> a user edit on the sheet -> metrics
  -> Excel export; plus an ISO 26262 document beside it that must behave as
  before.

Components are seeded straight into Mongo with a computed breakdown (as the
other e2e tests do), because the failure-rate engine is not what F19 changes.

The assistant is replaced by a deterministic stand-in at the LLM boundary
(complete_json), so every number below is a hand calculation. It parses the
real per-row prompt the service builds, so the prompt still has to name the
component, the failure mode and the one system effect of the row.

Hand calculation (FIT). Two effects, E1 "Loss of trip" and E2 "Spurious trip":

  RSENSE1 open   0.8  E1 dangerous High(.99)  E2 safe        -> DD .792 DU .008
  RSENSE1 short  1.2  E1 safe                 E2 noEffect    -> S 1.2
  CFILT3 short   1.0  E1 dangerous None       E2 dangerous Medium
                      worst row = lowest DC = E1             -> DD 0    DU 1.0
  UMCU1 open     3.0  E1 dangerous Low(.6)    E2 safe        -> DD 1.8  DU 1.2

  sumS 1.2, sumDD 2.592, sumDU 2.208, total 6.0, SFF 3.792 / 6 = 0.632
  Type B, HFT 1 -> band 60-90 -> SIL 2 (meets a SIL 2 target)
  Type B, HFT 0 -> SIL 1 (fails SIL 2; needs >= 90 %: DU budget 0.1 x 6 = 0.6)

  User then gives CFILT3/E1 measure M1 at High: the group's lowest DC is now
  E2's Medium -> DD .9 DU .1; sumDD 3.492, sumDU 1.308, SFF 4.692 / 6 = 0.782
"""
from __future__ import annotations

import asyncio
import io
import os
import re
import socket
import threading
import time

# Before anything imports app.config: the backend .env points at the Railway
# PREVIEW database. Environment variables win over .env, so the whole app
# (startup included) talks to the local mongod only.
os.environ["MONGODB_URL"] = os.getenv("TEST_MONGO_URL", "mongodb://localhost:27017")

import pytest
from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorClient

FAKE_USER = {"id": "iec61508-user", "email": "iec61508@slikworks.app"}
PROJECT_ID = "proj-iec61508-e2e"
TEST_DB = "slikworks_f19_iec61508_e2e"


def _local_mongo() -> str | None:
    import pymongo

    url = os.environ["MONGODB_URL"]
    if "localhost" not in url and "127.0.0.1" not in url:
        return None
    try:
        pymongo.MongoClient(url, serverSelectionTimeoutMS=1500).admin.command("ping")
        return url
    except Exception:                                           # noqa: BLE001
        return None


MONGO = _local_mongo()
pytestmark = pytest.mark.skipif(MONGO is None, reason="no local mongod")

EFFECTS = {
    "systemEffects": [
        {"id": "E1", "title": "Loss of trip", "description": "", "source": "manual"},
        {"id": "E2", "title": "Spurious trip", "description": "", "source": "manual"},
    ],
    "safetyMeasures": [
        {"id": "M1", "name": "Window comparator", "description": "", "source": "manual"},
        {"id": "M2", "name": "Watchdog", "description": "", "source": "manual"},
    ],
}

#: (component, mode, effect title) -> the assistant's answer.
VERDICTS = {
    ("RSENSE1", "open_circuit", "Loss of trip"): ("dangerous", "M1", "High"),
    ("RSENSE1", "open_circuit", "Spurious trip"): ("safe", None, "None"),
    ("RSENSE1", "short_circuit", "Loss of trip"): ("safe", None, "None"),
    ("RSENSE1", "short_circuit", "Spurious trip"): ("noEffect", None, "None"),
    ("CFILT3", "short_circuit", "Loss of trip"): ("dangerous", None, "None"),
    ("CFILT3", "short_circuit", "Spurious trip"): ("dangerous", "M2", "Medium"),
    ("UMCU1", "open_circuit", "Loss of trip"): ("dangerous", "M2", "Low"),
    ("UMCU1", "open_circuit", "Spurious trip"): ("safe", None, "None"),
}
PROMPTS: list[str] = []


async def fake_complete_json(prompt: str, *, system=None, max_tokens=1024):
    PROMPTS.append(f"{system}\n{prompt}")
    comp = re.search(r"COMPONENT\s+(\S+)", prompt).group(1)
    mode = re.search(r"FAILURE MODE\s+(\S+)", prompt).group(1)
    titles = [e["title"] for e in EFFECTS["systemEffects"] if e["title"] in prompt]
    assert len(titles) == 1, f"the row prompt must name exactly one effect: {titles}"
    if "61508" in f"{system}{prompt}":
        cls, measure, cov = VERDICTS[(comp, mode, titles[0])]
        return {"failureClass": cls, "rationale": f"{comp} {mode} stub",
                "safetyMeasureId": measure, "coverage": cov}
    return {"residualSafetyViolation": True, "rationale": "stub",
            "safetyMeasureId": None, "coverage": "None"}


def _component(doc_id: str, name: str, modes: list[tuple[str, float]], order: int) -> dict:
    return {
        "_id": ObjectId(), "documentId": doc_id, "projectId": PROJECT_ID, "name": name,
        "mappingConfirmed": True, "status": "computed", "order": order,
        "request": {"component": {"component_class": "resistor", "subtype": "fixed",
                                  "technology": "metal_film"}},
        "breakdown": {
            "lambda_op": sum(lam for _, lam in modes),
            "modes": [{"mode": k, "label": k, "lambda_mode": lam,
                       "percent": round(100 * lam / sum(x for _, x in modes), 6)}
                      for k, lam in modes],
            "modes_detail": {"status": "computed", "mode_group": ""},
        },
    }


def _components(doc_id: str) -> list[dict]:
    return [
        _component(doc_id, "RSENSE1", [("open_circuit", 0.8), ("short_circuit", 1.2)], 0),
        _component(doc_id, "CFILT3", [("short_circuit", 1.0)], 1),
        _component(doc_id, "UMCU1", [("open_circuit", 3.0)], 2),
    ]


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture(scope="module")
def api():
    import httpx
    import uvicorn

    from app.config import settings
    from app.deps import get_db, verify_supabase_token
    from app.main import app

    # The app's own startup connects to settings.MONGODB_URL (tests/conftest.py
    # pins it to the local mongod); refuse to start against anything else.
    assert any(h in settings.MONGODB_URL for h in ("localhost", "127.0.0.1")), settings.MONGODB_URL
    from app.services import fmeda_ai_service

    async def _fake_user():
        return FAKE_USER

    async def _override_db():
        yield AsyncIOMotorClient(MONGO)[TEST_DB]

    async def _drop():
        await AsyncIOMotorClient(MONGO).drop_database(TEST_DB)

    asyncio.new_event_loop().run_until_complete(_drop())
    app.dependency_overrides[verify_supabase_token] = _fake_user
    app.dependency_overrides[get_db] = _override_db
    original = fmeda_ai_service.complete_json
    fmeda_ai_service.complete_json = fake_complete_json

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
    client = httpx.Client(base_url=f"{base}/api/v1", timeout=60)
    try:
        yield client
    finally:
        client.close()
        srv.should_exit = True
        thread.join(timeout=10)
        fmeda_ai_service.complete_json = original
        app.dependency_overrides.clear()


def _seed_components(doc_id: str) -> None:
    async def run():
        db = AsyncIOMotorClient(MONGO)[TEST_DB]
        await db.reliability_components.insert_many(_components(doc_id))
    asyncio.new_event_loop().run_until_complete(run())


def _create(api, **extra) -> dict:
    r = api.post(f"/projects/{PROJECT_ID}/reliability-standards",
                 json={"name": "F19 doc", "analysisMode": "standards", **extra})
    assert r.status_code in (200, 201), r.text
    return r.json()


def _prepare(api, **extra) -> str:
    doc = _create(api, **extra)
    _seed_components(doc["id"])
    r = api.put(f"/reliability-standards/{doc['id']}/effects", json=EFFECTS)
    assert r.status_code == 200, r.text
    r = api.post(f"/reliability-standards/{doc['id']}/fmeda/generate")
    assert r.status_code == 200, r.text
    return doc["id"]


def _row(rows, comp, mode, effect_id):
    hits = [r for r in rows if r["componentName"] == comp
            and r["failureModeKey"] == mode and r["systemEffectId"] == effect_id]
    assert len(hits) == 1, (comp, mode, effect_id, len(hits))
    return hits[0]


def test_iec61508_document_end_to_end(api):
    doc = _create(api, safetyStandard="IEC61508")
    assert doc["safetyStandard"] == "IEC61508"
    assert doc.get("iec61508") is None
    doc_id = doc["id"]
    _seed_components(doc_id)
    assert api.put(f"/reliability-standards/{doc_id}/effects", json=EFFECTS).status_code == 200

    PROMPTS.clear()
    r = api.post(f"/reliability-standards/{doc_id}/fmeda/generate")
    assert r.status_code == 200, r.text
    assert len(PROMPTS) == 8
    assert all("61508" in p and "26262" not in p for p in PROMPTS)

    rows = api.get(f"/reliability-standards/{doc_id}/fmeda").json()["rows"]
    assert len(rows) == 8

    # λ columns per class; None is N/A.
    r1 = _row(rows, "RSENSE1", "open_circuit", "E1")
    assert r1["failureClass"] == "dangerous" and r1["residualCoverage"] == "High"
    assert r1["lambdaDD"] == pytest.approx(0.792) and r1["lambdaDU"] == pytest.approx(0.008)
    assert r1["lambdaS"] is None and r1["residualSafetyViolation"] is True
    assert r1["residualSafetyMeasureId"] == "M1" and r1["residualSource"] == "ai"
    safe = _row(rows, "RSENSE1", "short_circuit", "E1")
    assert safe["lambdaS"] == pytest.approx(1.2)
    assert safe["lambdaDD"] is None and safe["lambdaDU"] is None
    assert safe["residualSafetyViolation"] is False
    no_eff = _row(rows, "RSENSE1", "short_circuit", "E2")
    assert no_eff["failureClass"] == "noEffect"
    assert (no_eff["lambdaS"], no_eff["lambdaDD"], no_eff["lambdaDU"]) == (None, None, None)
    bare = _row(rows, "CFILT3", "short_circuit", "E1")
    assert bare["lambdaDD"] == 0 and bare["lambdaDU"] == pytest.approx(1.0)
    # 26262-only computed columns are zero on a 61508 row.
    assert all(r["residualFailureRate"] == 0 and r["latentFailureRate"] == 0
               and r["dpfDetected"] == 0 for r in rows)

    # Each failure mode counted once, through its worst row.
    assert _row(rows, "RSENSE1", "open_circuit", "E2")["sffExcludedBy"] == r1["id"]
    assert r1["sffExcludedBy"] is None
    assert _row(rows, "CFILT3", "short_circuit", "E2")["sffExcludedBy"] == bare["id"]
    assert bare["sffExcludedBy"] is None
    assert no_eff["sffExcludedBy"] == safe["id"]
    assert sum(1 for r in rows if r["sffExcludedBy"] is None) == 4

    # First Metrics visit: SFF is known, the SIL verdict waits for the inputs.
    m = api.get(f"/reliability-standards/{doc_id}/fmeda/metrics").json()
    assert m["standard"] == "IEC61508" and m["inputs"] is None
    assert m["sumS"] == pytest.approx(1.2)
    assert m["sumDD"] == pytest.approx(2.592)
    assert m["sumDU"] == pytest.approx(2.208)
    assert m["sff"] == pytest.approx(0.632)
    assert m["band"] == 1
    assert m["maxSil"] is None and m["meetsTarget"] is None
    assert m["countedRows"] == 4 and m["notCountedRows"] == 4
    assert m["silTable"]["B"][0] == [0, 1, 2]
    assert m["topDuContributors"][0]["componentName"] == "UMCU1"
    assert m["topDuContributors"][0]["lambdaDU"] == pytest.approx(1.2)

    # The system parameters, then the verdict.
    r = api.put(f"/reliability-standards/{doc_id}/iec61508",
                json={"elementType": "B", "hft": 1, "targetSil": 2})
    assert r.status_code == 200, r.text
    assert r.json()["iec61508"] == {"elementType": "B", "hft": 1, "targetSil": 2}
    got = api.get(f"/reliability-standards/{doc_id}")
    assert got.json()["iec61508"]["targetSil"] == 2
    assert got.json()["safetyStandard"] == "IEC61508"
    m = api.get(f"/reliability-standards/{doc_id}/fmeda/metrics").json()
    assert m["maxSil"] == 2 and m["targetSil"] == 2 and m["meetsTarget"] is True

    r = api.put(f"/reliability-standards/{doc_id}/iec61508",
                json={"elementType": "B", "hft": 0, "targetSil": 2})
    assert r.status_code == 200, r.text
    m = api.get(f"/reliability-standards/{doc_id}/fmeda/metrics").json()
    assert m["maxSil"] == 1 and m["meetsTarget"] is False
    assert m["requiredSff"] == pytest.approx(0.9)
    assert m["duBudget"] == pytest.approx(0.6)
    assert m["targetReachable"] is True

    # SIL 4 at HFT 0 is not reachable at any SFF.
    api.put(f"/reliability-standards/{doc_id}/iec61508",
            json={"elementType": "B", "hft": 0, "targetSil": 4})
    m = api.get(f"/reliability-standards/{doc_id}/fmeda/metrics").json()
    assert m["targetReachable"] is False and m["requiredSff"] is None
    assert m["hftNeeded"] == 1

    # Out-of-range inputs are refused.
    bad = api.put(f"/reliability-standards/{doc_id}/iec61508",
                  json={"elementType": "C", "hft": 3, "targetSil": 5})
    assert bad.status_code == 422

    # A user edit on the sheet: CFILT3/E1 gets M1 at High.
    sheet = api.get(f"/reliability-standards/{doc_id}/fmeda").json()
    edited = _row(sheet["rows"], "CFILT3", "short_circuit", "E1")
    edited.update(residualSafetyMeasureId="M1", residualSafetyMeasureName="Window comparator",
                  residualCoverage="High")
    # A client cannot author the computed columns.
    edited["lambdaDU"] = 0.0
    r = api.put(f"/reliability-standards/{doc_id}/fmeda", json=sheet)
    assert r.status_code == 200, r.text
    rows = api.get(f"/reliability-standards/{doc_id}/fmeda").json()["rows"]
    e1 = _row(rows, "CFILT3", "short_circuit", "E1")
    e2 = _row(rows, "CFILT3", "short_circuit", "E2")
    assert e1["residualSource"] == "user"
    assert e1["lambdaDD"] == pytest.approx(0.99) and e1["lambdaDU"] == pytest.approx(0.01)
    assert e1["sffExcludedBy"] == e2["id"] and e2["sffExcludedBy"] is None

    api.put(f"/reliability-standards/{doc_id}/iec61508",
            json={"elementType": "B", "hft": 0, "targetSil": 2})
    m = api.get(f"/reliability-standards/{doc_id}/fmeda/metrics").json()
    assert m["sumDD"] == pytest.approx(3.492)
    assert m["sumDU"] == pytest.approx(1.308)
    assert m["sff"] == pytest.approx(0.782)
    assert m["maxSil"] == 1 and m["meetsTarget"] is False

    # A user flips the class: the λ moves column.
    sheet = api.get(f"/reliability-standards/{doc_id}/fmeda").json()
    flip = _row(sheet["rows"], "UMCU1", "open_circuit", "E1")
    flip["failureClass"] = "safe"
    assert api.put(f"/reliability-standards/{doc_id}/fmeda", json=sheet).status_code == 200
    rows = api.get(f"/reliability-standards/{doc_id}/fmeda").json()["rows"]
    flipped = _row(rows, "UMCU1", "open_circuit", "E1")
    assert flipped["residualSource"] == "user"
    assert flipped["lambdaS"] == pytest.approx(3.0)
    assert flipped["lambdaDD"] is None and flipped["lambdaDU"] is None
    m = api.get(f"/reliability-standards/{doc_id}/fmeda/metrics").json()
    # S 1.2 + 3.0, DD .792 + .9, DU .008 + .1 -> (4.2 + 1.692) / 6
    assert m["sff"] == pytest.approx(5.892 / 6)
    assert m["maxSil"] == 2 and m["meetsTarget"] is True

    # Excel: the 61508 column set and a metrics sheet.
    r = api.get(f"/reliability-standards/{doc_id}/fmeda/export")
    assert r.status_code == 200, r.text
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(r.content))
    text = " | ".join(str(c.value) for ws in wb.worksheets for row in ws.iter_rows()
                      for c in row if c.value is not None)
    for needle in ("Safe/Dangerous", "Dangerous", "No effect", "N/A", "SFF",
                   "Table 3", "SIL"):
        assert needle in text, needle
    assert "SPFM" not in text and "PMHF" not in text
    assert "Latent" not in text


def test_iso26262_document_is_unchanged(api):
    doc_id = _prepare(api)
    got = api.get(f"/reliability-standards/{doc_id}/fmeda/metrics").json()
    assert got["standard"] == "ISO26262"
    assert {"spfm", "lfm", "pmhf"} <= set(got["systemEffectMetrics"][0])
    rows = api.get(f"/reliability-standards/{doc_id}/fmeda").json()["rows"]
    assert all(r.get("failureClass") is None and r.get("lambdaS") is None
               and r.get("lambdaDD") is None and r.get("lambdaDU") is None
               for r in rows)
    # Stub answers violation True / coverage None for 26262: full rate is residual.
    assert all(r["residualFailureRate"] == pytest.approx(r["failureRateFm"]) for r in rows)
    r = api.put(f"/reliability-standards/{doc_id}/iec61508",
                json={"elementType": "A", "hft": 0, "targetSil": 1})
    assert r.status_code == 422
    r = api.get(f"/reliability-standards/{doc_id}/fmeda/export")
    assert r.status_code == 200
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(r.content))
    text = " | ".join(str(c.value) for ws in wb.worksheets for row in ws.iter_rows()
                      for c in row if c.value is not None)
    assert "SPFM" in text and "Safe/Dangerous" not in text


def test_unknown_document_inputs_404(api):
    r = api.put(f"/reliability-standards/{ObjectId()}/iec61508",
                json={"elementType": "A", "hft": 0, "targetSil": 1})
    assert r.status_code == 404
