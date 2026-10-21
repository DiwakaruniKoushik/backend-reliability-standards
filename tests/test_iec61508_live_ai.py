# tests/test_iec61508_live_ai.py
"""F19 with the REAL assistant: a 61508 document generated end to end through
the HTTP API, with the LLM call left in place.

Opt-in (it spends API calls): set RUN_LIVE_AI=1 and an ANTHROPIC_API_KEY.
Local Mongo only, never the preview DB from .env.

The answers are the model's, so nothing here asserts a particular class.
It asserts what must hold for ANY answer: every row is assessed (not
"unavailable"), the class is one of the three, the lambda columns follow the
class and the DC band exactly, a measure is only kept on dangerous rows and
is one of the document's, and the Metrics response agrees with an
independent recomputation from the stored rows.
"""
from __future__ import annotations

import asyncio
import os
import socket
import threading
import time

os.environ["MONGODB_URL"] = os.getenv("TEST_MONGO_URL", "mongodb://localhost:27017")

import pytest
from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorClient

FAKE_USER = {"id": "iec61508-live", "email": "iec61508-live@slikworks.app"}
PROJECT_ID = "proj-iec61508-live"
TEST_DB = "slikworks_f19_iec61508_live_ai"
DC = {"None": 0.0, "Low": 0.6, "Medium": 0.9, "High": 0.99}

pytestmark = pytest.mark.skipif(
    os.getenv("RUN_LIVE_AI") != "1", reason="live AI test: set RUN_LIVE_AI=1")

EFFECTS = {
    "systemEffects": [
        {"id": "E1", "title": "Overcurrent trip does not open the contactor on demand",
         "description": "The safety function: on overcurrent the board must open the "
                        "motor contactor within 50 ms.", "source": "manual"},
    ],
    "safetyMeasures": [
        {"id": "M1", "name": "Shunt readback comparison",
         "description": "MCU compares the shunt amplifier output with a second, "
                        "independent sense channel every 1 ms.", "source": "manual"},
        {"id": "M2", "name": "External window watchdog",
         "description": "Independent watchdog resets the MCU and opens the contactor "
                        "if the MCU stops servicing it.", "source": "manual"},
    ],
}


def _component(doc_id, name, cls, sub, tech, modes, order):
    total = sum(lam for _, lam in modes)
    return {
        "_id": ObjectId(), "documentId": doc_id, "projectId": PROJECT_ID, "name": name,
        "mappingConfirmed": True, "status": "computed", "order": order,
        "request": {"component": {"component_class": cls, "subtype": sub,
                                  "technology": tech}},
        "breakdown": {
            "lambda_op": total,
            "modes": [{"mode": k, "label": k, "lambda_mode": lam,
                       "percent": round(100 * lam / total, 6)} for k, lam in modes],
            "modes_detail": {"status": "computed", "mode_group": ""},
        },
    }


def _free_port():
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

    mongo = os.environ["MONGODB_URL"]
    assert "localhost" in mongo or "127.0.0.1" in mongo

    async def _fake_user():
        return FAKE_USER

    async def _override_db():
        yield AsyncIOMotorClient(mongo)[TEST_DB]

    async def _drop():
        await AsyncIOMotorClient(mongo).drop_database(TEST_DB)

    asyncio.new_event_loop().run_until_complete(_drop())
    app.dependency_overrides[verify_supabase_token] = _fake_user
    app.dependency_overrides[get_db] = _override_db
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
    client = httpx.Client(base_url=f"{base}/api/v1", timeout=300)
    try:
        yield client, mongo
    finally:
        client.close()
        srv.should_exit = True
        thread.join(timeout=10)
        app.dependency_overrides.clear()


def test_live_ai_61508_sheet_is_consistent(api):
    client, mongo = api
    r = client.post(f"/projects/{PROJECT_ID}/reliability-standards",
                    json={"name": "Live 61508", "analysisMode": "standards",
                          "safetyStandard": "IEC61508"})
    assert r.status_code in (200, 201), r.text
    doc_id = r.json()["id"]

    comps = [
        _component(doc_id, "R_SHUNT", "resistor", "fixed", "metal_film",
                   [("open_circuit", 0.6), ("short_circuit", 0.2), ("drift", 0.4)], 0),
        _component(doc_id, "U_AMP", "analog", "amplifier", "cmos",
                   [("output_stuck_low", 4.0), ("output_stuck_high", 4.0)], 1),
        _component(doc_id, "K_CONTACTOR", "relay", "general_purpose", "",
                   [("contacts_welded", 6.0), ("coil_open", 4.0)], 2),
        _component(doc_id, "LED_STATUS", "optoelectronic", "led", "",
                   [("open_circuit", 1.0)], 3),
    ]

    async def seed():
        await AsyncIOMotorClient(mongo)[TEST_DB].reliability_components.insert_many(comps)
    asyncio.new_event_loop().run_until_complete(seed())
    assert client.put(f"/reliability-standards/{doc_id}/effects", json=EFFECTS).status_code == 200

    r = client.post(f"/reliability-standards/{doc_id}/fmeda/generate")
    assert r.status_code == 200, r.text
    rows = client.get(f"/reliability-standards/{doc_id}/fmeda").json()["rows"]
    assert len(rows) == 8

    for row in rows:
        cls = row["failureClass"]
        assert cls in ("safe", "dangerous", "noEffect"), row
        assert row["residualSource"] == "ai", (row["componentName"], row["failureMode"])
        assert row["residualRationale"].strip()
        lam = row["failureRateFm"]
        if cls == "dangerous":
            dc = DC[row["residualCoverage"]]
            assert row["lambdaDD"] == pytest.approx(lam * dc, abs=1e-6)
            assert row["lambdaDU"] == pytest.approx(lam * (1 - dc), abs=1e-6)
            assert row["lambdaS"] is None
            if row["residualSafetyMeasureId"]:
                assert row["residualSafetyMeasureId"] in ("M1", "M2")
            else:
                assert row["residualCoverage"] == "None"
        elif cls == "safe":
            assert row["lambdaS"] == pytest.approx(lam)
            assert row["lambdaDD"] is None and row["lambdaDU"] is None
        else:
            assert (row["lambdaS"], row["lambdaDD"], row["lambdaDU"]) == (None, None, None)
        print(f"{row['componentName']:12} {row['failureMode']:18} {cls:9} "
              f"{row['residualCoverage']:6} {row['residualSafetyMeasureId']}  "
              f"{row['residualRationale'][:90]}")

    client.put(f"/reliability-standards/{doc_id}/iec61508",
               json={"elementType": "B", "hft": 0, "targetSil": 2})
    m = client.get(f"/reliability-standards/{doc_id}/fmeda/metrics").json()
    # One effect: nothing is de-duplicated, every row counts.
    assert m["notCountedRows"] == 0
    s = sum(r["lambdaS"] or 0 for r in rows)
    dd = sum(r["lambdaDD"] or 0 for r in rows)
    du = sum(r["lambdaDU"] or 0 for r in rows)
    assert m["sumS"] == pytest.approx(s, abs=1e-5)
    assert m["sumDD"] == pytest.approx(dd, abs=1e-5)
    assert m["sumDU"] == pytest.approx(du, abs=1e-5)
    if s + dd + du:
        assert m["sff"] == pytest.approx((s + dd) / (s + dd + du), abs=1e-6)
    print(f"SFF={m['sff']} band={m['band']} maxSil={m['maxSil']} "
          f"meets={m['meetsTarget']} required={m['requiredSff']} duBudget={m['duBudget']}")
