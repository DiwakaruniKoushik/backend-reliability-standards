# tests/test_bom_prefill_import.py
"""Feature 8 end to end at the API: POST .../components/import-bom runs the
prefill (rules + one mocked AI call + merge) and a re-import respects the
user's own part data (D10). Local mongod, else testcontainers, else skipped
(the test_effects_api.py harness). The AI is replaced in the ai module's
namespace; no test needs a key or the network."""
from __future__ import annotations

import asyncio
import csv
import io
import json
import os

import pytest
from fastapi.testclient import TestClient
from motor.motor_asyncio import AsyncIOMotorClient

import app.services.bom_enrichment.ai as ai_module
from app.deps import get_db, verify_supabase_token
from app.main import app
from app.services.bom_enrichment.pipeline import enrich
from app.services.bom_parser import BomParser
from app.services.llm_client import LLMNotConfiguredError

TEST_DB = "slikworks_bom_prefill_test"
PROJECT_ID = "proj-prefill-1"
BASE = "/api/v1"
HEADERS = ["RefDes", "Value", "Part Type", "Description", "Manufacturer", "MPN", "Qty", "λ_ref FIT"]
MAPPING = {"name": "RefDes", "valueModel": "Value", "partType": "Part Type",
           "description": "Description", "manufacturer": "Manufacturer", "mpn": "MPN",
           "quantity": "Qty", "lambdaRef": "λ_ref FIT"}
# Rows copied from sn29500-test/sn29500_test_bom.csv.
SN_ROWS = [
    ["C1", "100nF", "Capacitor", "Film capacitor MKT 63V", "WIMA", "MKS2C031001A00KSSD", "1", ""],
    ["C3", "10nF", "Capacitor", "Ceramic X7R 50V", "Murata", "GRM188R71H103KA01D", "1", ""],
    ["R1", "220K", "Resistor", "Carbon film resistor 0.25W", "Yageo", "CFR-25JB-52-220K", "1", ""],
    ["RN1", "10K", "Resistor", "Thick-film resistor network 8 elements", "Bourns", "4610X-101-103LF", "1", ""],
    ["U1", "74HC00", "IC", "CMOS B quad NAND gate logic", "Nexperia", "74HC00D", "1", ""],
]
AI_LEAVES = {
    "Carbon film resistor 0.25W": ("resistor/carbon_film/le_100k", "high"),       # band fixes it
    "Thick-film resistor network 8 elements": ("resistor/network/standard", "high"),
    "CMOS B quad NAND gate logic": ("logic/cmos_b_logic/ssi_msi", "high"),
    "Metal film resistor": ("resistor/metal_film/standard", "high"),              # Custom doc
}


def _csv(rows):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(HEADERS)
    w.writerows(rows)
    return buf.getvalue().encode("utf-8")


def _local_mongo():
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
    async def _fake_user():
        return {"id": "prefill-user", "email": "t@slikworks.app"}

    async def _override_db():
        yield AsyncIOMotorClient(mongo_url)[TEST_DB]

    async def wipe():
        db = AsyncIOMotorClient(mongo_url)[TEST_DB]
        for col in ("reliability_documents", "reliability_components", "bom_imports"):
            await db[col].delete_many({})

    asyncio.new_event_loop().run_until_complete(wipe())
    app.dependency_overrides[verify_supabase_token] = _fake_user
    app.dependency_overrides[get_db] = _override_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture
def fake_ai(monkeypatch):
    """Answer from AI_LEAVES by description; counts the calls."""
    calls = []

    async def fake(prompt, *, system=None, max_tokens=1024):
        rows = json.loads(prompt.split("\n", 1)[1])
        calls.append(len(rows))
        out = []
        for r in rows:
            leaf, conf = AI_LEAVES.get(r.get("description"), (None, "low"))
            out.append({"id": r["id"], "leaf": leaf, "confidence": conf, "evidence": "fake"})
        return {"rows": out}

    monkeypatch.setattr(ai_module, "complete_json", fake)
    return calls


def _doc(client, **norms):
    r = client.post(f"{BASE}/projects/{PROJECT_ID}/reliability-standards",
                    json={"name": "Prefill doc", **norms})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _import(client, doc_id, rows):
    r = client.post(f"{BASE}/reliability-standards/{doc_id}/components/import-bom",
                    files={"file": ("bom.csv", _csv(rows), "text/csv")},
                    data={"mapping": json.dumps(MAPPING)})
    assert r.status_code == 201, r.text
    return r.json()


def _by_name(rows):
    return {c["name"]: c for c in rows}


def test_an_sn_bom_arrives_with_types_ratings_and_mappings(client, fake_ai):
    doc = _doc(client, baseNorm="SN29500", operatingNorm="SN29500")
    body = _import(client, doc, SN_ROWS)
    rows = _by_name(body["created"])
    assert fake_ai == [5]                                        # one batched call

    c1 = rows["C1"]
    assert c1["request"]["base_component"] == {"component_class": "capacitor",
                                               "technology": "metallized_film", "subtype": "pet"}
    assert c1["request"]["component"]["technology"] == "film"
    assert "parsed_family" not in c1["request"]                  # D5: hint cleared
    assert c1["mappingConfirmed"] is True                        # D6
    assert c1["partData"]["ratedVoltage"]["value"] == 63
    assert c1["partData"]["ratedVoltage"]["source"] == "rule"

    assert rows["C3"]["request"]["failure_mode"] == {"ceramic_class": "class2_3"}
    assert rows["RN1"]["request"]["element_count"] == 8
    assert rows["R1"]["request"]["base_component"]["subtype"] == "gt_100k"
    assert body["reviewReasons"][rows["R1"]["id"]][0].startswith("Part type: The value '220K'")
    assert rows["R1"]["id"] in body["needsReview"]
    assert rows["U1"]["request"]["base_component"]["technology"] == "cmos_b_logic"

    assert body["prefill"] == {"rows": 5, "typesFound": 5, "ratingsFilled": 5, "needsReview": 1,
                               "aiUsed": True, "aiError": None, "aiDropped": 0}
    assert body["statistics"]["needs_review"] == 1              # the prefill's count


def test_without_a_key_the_rules_still_run(client, monkeypatch):
    async def no_key(*a, **k):
        raise LLMNotConfiguredError("no key")

    monkeypatch.setattr(ai_module, "complete_json", no_key)
    doc = _doc(client, baseNorm="SN29500", operatingNorm="SN29500")
    body = _import(client, doc, SN_ROWS)
    rows = _by_name(body["created"])
    assert rows["C1"]["request"]["base_component"]["subtype"] == "pet"   # SN code, no AI needed
    assert "base_component" not in rows["U1"]["request"]
    assert body["reviewReasons"][rows["U1"]["id"]] == ["No SN 29500 type found for this row"]
    assert body["prefill"]["aiUsed"] is False
    assert body["prefill"]["aiError"] == "ANTHROPIC_API_KEY is not configured"
    assert any("rules only" in w for w in body["warnings"])


def test_reimport_keeps_the_users_part_data(client, fake_ai):
    doc = _doc(client, baseNorm="SN29500", operatingNorm="SN29500")
    first = _by_name(_import(client, doc, SN_ROWS)["created"])
    c1 = first["C1"]["id"]
    r = client.patch(f"{BASE}/components/{c1}", json={"partData": {"ratedVoltage": {"value": 50}}})
    assert r.status_code == 200, r.text
    assert r.json()["partData"]["ratedVoltage"]["source"] == "user"

    changed = [list(row) for row in SN_ROWS]
    changed[0][3] = "Film capacitor MKT 100V 105°C"              # same value, new text
    changed[1][1] = "22nF"                                       # value change -> replaced
    body = _import(client, doc, changed)
    listed = _by_name(client.get(f"{BASE}/reliability-standards/{doc}/components").json())

    assert listed["C1"]["partData"]["ratedVoltage"] == {
        "value": 50, "source": "user", "evidence": "Entered by the user", "confidence": "high"}
    assert listed["C1"]["partData"]["ratedTemperature"]["value"] == 105    # refreshed
    assert listed["C1"]["mappingConfirmed"] is True                        # kept
    assert body["unchanged"] >= 1 and listed["C1"]["id"] not in {c["id"] for c in body["updated"]}
    assert listed["C3"]["id"] in {c["id"] for c in body["updated"]}
    assert listed["C3"]["partData"]["ceramicClass"]["value"] == "class2_3"


def test_a_netlist_row_without_a_type_is_filled_not_overwritten(client, fake_ai):
    doc = _doc(client, baseNorm="SN29500", operatingNorm="SN29500")
    r = client.post(f"{BASE}/reliability-standards/{doc}/components/draft",
                    json={"name": "C1", "valueModel": "100nF", "request": {"parsed_family": "capacitor",
                                                                            "netlist_card_name": "CC1"}})
    assert r.status_code == 201, r.text
    body = _import(client, doc, SN_ROWS[:1])
    [c1] = body["updated"]
    assert c1["request"]["base_component"]["subtype"] == "pet"
    assert c1["request"]["netlist_card_name"] == "CC1"          # netlist data kept
    assert "parsed_family" not in c1["request"]
    assert c1["mappingConfirmed"] is True


def test_a_custom_document_gets_an_iec61709_leaf_and_its_lambda_ref(client, fake_ai):
    doc = _doc(client)                                           # Custom / IEC61709 / Custom
    body = _import(client, doc, [["R2", "10K", "Resistor", "Metal film resistor", "Vishay", "MRS25", "1", "0.2"]])
    [r2] = body["created"]
    assert r2["request"]["component"] == {"component_class": "resistor", "technology": "metal_film",
                                          "subtype": "standard"}
    assert r2["request"]["lambda_ref"] == 0.2
    assert "base_component" not in r2["request"]
    assert r2["mappingConfirmed"] is False


def test_the_pipeline_asks_once_per_distinct_row(fake_ai):
    rows = [["R1-R40", "10K", "Resistor", "Metal film resistor", "Vishay", "MRS25", "1", ""]]
    parsed = asyncio.run(BomParser().parse(_csv(rows), "bom.csv", MAPPING, classify_with_llm=False))
    assert len(parsed.components) == 40
    out = asyncio.run(enrich(parsed.components, base_norm="Custom"))
    assert fake_ai == [1] and out.summary["typesFound"] == 40


def test_a_prefill_failure_never_fails_the_import(client, fake_ai, monkeypatch):
    import app.services.bom_enrichment.pipeline as pipeline

    def boom(*args, **kwargs):
        raise RuntimeError("odd row")

    monkeypatch.setattr(pipeline, "merge_row", boom)
    doc = _doc(client, baseNorm="SN29500", operatingNorm="SN29500")
    body = _import(client, doc, SN_ROWS[:2])
    assert len(body["created"]) == 2
    assert all(c["partData"] == {} for c in body["created"])
    assert body["prefill"]["aiError"] == "BOM prefill failed: odd row"
    assert any("imported without it" in w for w in body["warnings"])


def test_ai_payload_truncates_long_text_fields():
    """Final-review fix #5: _ai_payload caps each text field it sends to the
    AI at 300 chars, so one runaway BOM description can't bloat the prompt."""
    import app.services.bom_enrichment.pipeline as pipeline
    from app.services.bom_parser import ParsedBomComponent

    long_desc = "X" * 500
    c = ParsedBomComponent(name="C1", value_model="100nF", quantity=1,
                           manufacturer=None, mpn=None, part_type="Capacitor",
                           description=long_desc)
    payload = pipeline._ai_payload(c)
    assert len(payload["description"]) == 300
    assert payload["description"] == long_desc[:300]


def test_a_partly_failed_ai_run_still_warns(monkeypatch):
    """Final-review fix #3: when some AI batches succeed and others fail
    (aiUsed=True, aiError set), a warning must still be added -- not only
    when the AI is unavailable altogether (aiUsed=False)."""
    import app.services.bom_enrichment.pipeline as pipeline
    from app.services.bom_enrichment.ai import AiOutcome, AiProposal

    rows = [["R1", "10K", "Resistor", "Metal film resistor", "Vishay", "MRS25", "1", ""],
            ["R2", "22K", "Resistor", "A different odd resistor", "Vishay", "MRS26", "1", ""]]
    parsed = asyncio.run(BomParser().parse(_csv(rows), "bom.csv", MAPPING, classify_with_llm=False))

    async def partial_propose(asks, cands):
        # One batch answered (asks[0]); the other failed -- exactly the
        # "some batches succeeded, one didn't" outcome the pipeline must warn
        # about even though aiUsed is True.
        return AiOutcome(proposals={asks[0]["id"]: AiProposal(leaf=None, confidence="low", evidence="")},
                         used=True, error="AI call failed: rate limited")

    monkeypatch.setattr(pipeline.ai, "propose", partial_propose)
    out = asyncio.run(pipeline.enrich(parsed.components, base_norm="SN29500"))
    assert out.summary["aiUsed"] is True
    assert out.summary["aiError"] == "AI call failed: rate limited"
    assert any("only part of the BOM" in w and "1 rows got rules only" in w for w in out.warnings)
