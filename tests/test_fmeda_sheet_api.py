# tests/test_fmeda_sheet_api.py
"""The form sheet over HTTP: generate, read, edit, and the recalculation that
must happen on every save.

Recalculating server-side on save is the point -- a client that computed the
rates itself could disagree with the metrics endpoint, and the disagreement
would only show up as a wrong SPFM.
"""
from __future__ import annotations

import os

import pytest
from bson import ObjectId
from fastapi.testclient import TestClient
from motor.motor_asyncio import AsyncIOMotorClient

import app.api.v1.fmeda_sheet as sheet_module
from app.deps import get_db, verify_supabase_token
from app.main import app

TEST_DB = "slikworks_fmeda_sheet_test"
DOC_ID = "6a1f0d50deffe78f6ae2ad9a"
PROJECT_ID = "proj-1"
BASE = f"/api/v1/reliability-standards/{DOC_ID}"

COMPONENTS = [{
    "_id": "c1", "documentId": DOC_ID, "projectId": PROJECT_ID, "name": "D1",
    "lambdaOp": 20.0, "order": 0,
    "breakdown": {"modes": [{"mode": "open_circuit", "percent": 100.0,
                             "lambda_mode": 20.0}]},
}]

# The document's one system effect plus its one safety measure, exactly as
# seeded below. Also reused by the metrics tests to re-seed this document's
# effects: test_generating_without_system_effects_explains_itself clears them
# via a direct DB write partway through the file and never restores them, and
# the `client` fixture is module-scoped -- one shared Mongo instance across
# every test here, in file order -- so a later test cannot assume this
# document still has a system effect unless it puts one back itself.
EFFECTS_SEED = {
    "systemEffects": [{"id": "se1", "title": "Loss of output",
                       "description": ""}],
    "safetyMeasures": [{"id": "sm1", "name": "Window comparator",
                        "description": ""}],
}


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

    async def _fake_user():
        return {"id": "u", "email": "t@slikworks.app"}

    async def _override_db():
        yield AsyncIOMotorClient(mongo_url)[TEST_DB]

    app.dependency_overrides[verify_supabase_token] = _fake_user
    app.dependency_overrides[get_db] = _override_db

    async def seed():
        db = AsyncIOMotorClient(mongo_url)[TEST_DB]
        for c in ("reliability_documents", "reliability_components",
                  "fmeda_sheets", "fault_simulation_runs"):
            await db[c].delete_many({})
        await db.reliability_documents.insert_one({
            "_id": ObjectId(DOC_ID), "projectId": PROJECT_ID, "name": "doc",
            "effects": EFFECTS_SEED,
        })
        await db.reliability_components.insert_many(COMPONENTS)

    asyncio.new_event_loop().run_until_complete(seed())
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture(autouse=True)
def no_real_ai(monkeypatch):
    """Generation must not depend on a live model in tests."""
    async def fake_fill(rows, effects, measures):
        for r in rows:
            r.residual_safety_violation = True
            r.residual_rationale = "stubbed"
            r.residual_safety_measure_id = "sm1"
            r.residual_safety_measure_name = "Window comparator"
            r.residual_coverage = "Medium"
        return rows

    monkeypatch.setattr(sheet_module.FmedaAiService, "fill_rows",
                        staticmethod(fake_fill))


def test_generating_creates_rows_and_computes_rates(client):
    r = client.post(f"{BASE}/fmeda/generate")
    assert r.status_code == 200, r.text
    rows = r.json()["rows"]
    assert len(rows) == 1
    # base 20 FIT, Medium residual coverage -> 20 x (1 - 0.9)
    assert rows[0]["residualFailureRate"] == pytest.approx(2.0)
    assert rows[0]["latentFailureRate"] == 0.0
    # dpfDetected is computed on generate too (via _apply_rates): the DETECTED
    # share, base x cov_r = 20 x 0.9 = 18.0, the complement of residual's 2.0.
    assert rows[0]["dpfDetected"] == pytest.approx(18.0)


def test_the_sheet_is_read_back_after_generation(client):
    client.post(f"{BASE}/fmeda/generate")
    got = client.get(f"{BASE}/fmeda").json()
    assert len(got["rows"]) == 1
    assert got["rows"][0]["componentName"] == "D1"


def test_editing_a_row_recomputes_the_rates_server_side(client):
    """The client sends columns, never rates."""
    client.post(f"{BASE}/fmeda/generate")
    sheet = client.get(f"{BASE}/fmeda").json()
    sheet["rows"][0]["residualCoverage"] = "None"
    sheet["rows"][0]["latentSafetyViolation"] = True
    sheet["rows"][0]["latentCoverage"] = "Low"

    saved = client.put(f"{BASE}/fmeda", json=sheet).json()
    row = saved["rows"][0]
    assert row["residualFailureRate"] == pytest.approx(20.0)   # 20 x (1 - 0)
    assert row["latentFailureRate"] == pytest.approx(0.0)      # cov_r 0 -> latent 0


def test_a_client_supplied_failure_rate_is_ignored(client):
    """Rates are derived. Accepting them would let a stale client poison the
    metrics with numbers that no longer match the columns."""
    client.post(f"{BASE}/fmeda/generate")
    sheet = client.get(f"{BASE}/fmeda").json()
    sheet["rows"][0]["residualFailureRate"] = 12345.0
    saved = client.put(f"{BASE}/fmeda", json=sheet).json()
    assert saved["rows"][0]["residualFailureRate"] == pytest.approx(2.0)


# ---- what a PUT is and is not allowed to author -----------------------------
#
# "Rates are always recomputed" was true and still narrower than it sounded:
# only residualFailureRate/latentFailureRate were re-derived, while everything
# the formula CONSUMES was taken from the client verbatim. Recomputing from
# inputs the caller supplied is not recomputing.

def test_a_client_supplied_failure_rate_input_is_ignored_too(client):
    """The headline case: a stale or wrong client sends failureRateFm 0 on
    every row. The rates are then dutifully "recomputed" -- from zero -- and
    the totals, and pmhf, come out a clean 0.0 that the metrics panel renders
    as a real answer with hasData true. lambda and alpha go the same way, and
    all three come from the failure-rate calculation, not from the editor.

    Each column is compared against what generation actually stored rather
    than a number written here, so the test cannot drift from the fixture --
    note that COMPONENTS above carries lambdaOp at the component ROOT, which
    generation deliberately ignores (lambda_op lives inside `breakdown`), so
    the stored componentFailureRate is legitimately 0.0.
    """
    client.post(f"{BASE}/fmeda/generate")
    sheet = client.get(f"{BASE}/fmeda").json()
    stored = dict(sheet["rows"][0])
    assert stored["failureRateFm"] == pytest.approx(20.0)   # pin the premise

    sheet["rows"][0]["failureRateFm"] = 0.0                 # the headline case
    sheet["rows"][0]["componentFailureRate"] = 999.0
    sheet["rows"][0]["failureModeDistribution"] = 1.0

    row = client.put(f"{BASE}/fmeda", json=sheet).json()["rows"][0]
    assert row["failureRateFm"] == pytest.approx(stored["failureRateFm"])
    assert row["componentFailureRate"] == pytest.approx(
        stored["componentFailureRate"])
    assert row["failureModeDistribution"] == pytest.approx(
        stored["failureModeDistribution"])
    # 20 FIT at Medium coverage, as generated -- not the 0.0 a zeroed
    # failureRateFm would have "recomputed" to.
    assert row["residualFailureRate"] == pytest.approx(2.0)


def test_a_client_cannot_rewrite_the_simulation_evidence_or_the_row_identity(
    client,
):
    """The local effect, the simulated flag and which system effect the row is
    judged against are findings, not opinions. A save that could rewrite them
    could relabel an unsimulated mode as simulated, or move a judgement onto a
    different safety goal, and the rationale beside it would still read as if
    it were about the original row."""
    client.post(f"{BASE}/fmeda/generate")
    sheet = client.get(f"{BASE}/fmeda").json()
    original = dict(sheet["rows"][0])
    sheet["rows"][0]["simulated"] = True
    sheet["rows"][0]["localEffect"] = "looks fine to me"
    sheet["rows"][0]["systemEffectTitle"] = "Something else entirely"
    sheet["rows"][0]["componentName"] = "Q9"

    row = client.put(f"{BASE}/fmeda", json=sheet).json()["rows"][0]
    assert row["simulated"] == original["simulated"]
    assert row["localEffect"] == original["localEffect"]
    assert row["systemEffectTitle"] == original["systemEffectTitle"]
    assert row["componentName"] == "D1"


def test_a_client_cannot_claim_the_assistant_assessed_an_unassessed_row(
    client, mongo_url
):
    """residualSource is provenance, and "unavailable" is the only thing
    standing between a row nobody could assess and a row that reads assessed.
    The editor guards this carefully -- only a verdict or a coverage word
    retires the marker, not a note typed beside it -- but the server used to
    take residualSource straight from the request body, so a PUT could assert
    "ai" and the badge, tint and banner all disappeared with no verdict made.
    """
    import asyncio

    async def mark_unavailable():
        db = AsyncIOMotorClient(mongo_url)[TEST_DB]
        await db.fmeda_sheets.update_one(
            {"documentId": DOC_ID},
            {"$set": {"rows.$[].residualSource": "unavailable",
                      "rows.$[].residualCoverage": "None",
                      "rows.$[].residualSafetyViolation": True}})

    client.post(f"{BASE}/fmeda/generate")
    asyncio.new_event_loop().run_until_complete(mark_unavailable())

    sheet = client.get(f"{BASE}/fmeda").json()
    assert sheet["rows"][0]["residualSource"] == "unavailable"

    # A note about the row, plus a claim that the assistant decided it.
    sheet["rows"][0]["residualRationale"] = "chased this up with the supplier"
    sheet["rows"][0]["residualSource"] = "ai"
    row = client.put(f"{BASE}/fmeda", json=sheet).json()["rows"][0]
    assert row["residualSource"] == "unavailable"
    assert row["residualRationale"] == "chased this up with the supplier"

    # An actual verdict does retire it -- and lands as the human's, never
    # as the assistant's, however the request labelled it.
    sheet = client.get(f"{BASE}/fmeda").json()
    sheet["rows"][0]["residualCoverage"] = "High"
    sheet["rows"][0]["residualSource"] = "ai"
    row = client.put(f"{BASE}/fmeda", json=sheet).json()["rows"][0]
    assert row["residualSource"] == "user"


def test_saving_an_untouched_row_leaves_the_assistants_attribution_alone(client):
    """The other direction: a save that changes nothing about the residual
    assessment -- a latent edit, a note, or just an autosave -- must not
    relabel the assistant's verdict as a human's. Attribution that drifts on
    every autosave is attribution nobody can rely on."""
    client.post(f"{BASE}/fmeda/generate")
    sheet = client.get(f"{BASE}/fmeda").json()
    assert sheet["rows"][0]["residualSource"] == "ai"

    sheet["rows"][0]["recommendedAction"] = "ask the supplier about the derating"
    sheet["rows"][0]["latentSafetyViolation"] = True
    row = client.put(f"{BASE}/fmeda", json=sheet).json()["rows"][0]
    assert row["residualSource"] == "ai"
    assert row["recommendedAction"] == "ask the supplier about the derating"

    # A real residual edit still moves it.
    sheet = client.get(f"{BASE}/fmeda").json()
    sheet["rows"][0]["residualSafetyViolation"] = False
    row = client.put(f"{BASE}/fmeda", json=sheet).json()["rows"][0]
    assert row["residualSource"] == "user"


def test_status_and_recommended_action_round_trip_but_dpf_detected_is_server_owned(
    client,
):
    """The two sides of the new columns. Status and Recommended Action are the
    engineer's, so a PUT that sends them sees them saved verbatim -- they are
    NOT generated columns, so _restore_generated must leave them alone. DPF
    Detected is the opposite: server-computed like the two failure rates, so a
    bogus value in the request body is replaced, never trusted.

    DPF Detected arithmetic (fmeda_math.dpf_detected):
        base = failureRateFm = 20.0 FIT; residualCoverage "Medium" -> cov_r 0.9;
        residualSafetyViolation True -> dpfDetected = 20.0 x 0.9 = 18.0 FIT.
    (The AI stub sets Medium coverage and a True verdict at generate time.)
    """
    client.post(f"{BASE}/fmeda/generate")
    sheet = client.get(f"{BASE}/fmeda").json()

    sheet["rows"][0]["status"] = "In Review"
    sheet["rows"][0]["recommendedAction"] = "add a window comparator on the ADC"
    sheet["rows"][0]["dpfDetected"] = 123456.0    # bogus: the server owns this

    row = client.put(f"{BASE}/fmeda", json=sheet).json()["rows"][0]
    # user-editable columns survive the round trip untouched
    assert row["status"] == "In Review"
    assert row["recommendedAction"] == "add a window comparator on the ADC"
    # dpfDetected recomputed server-side, the client's 123456.0 discarded
    assert row["dpfDetected"] == pytest.approx(18.0)      # 20 x 0.9
    # and the retired free-text notes column is absent from the row entirely
    assert "notes" not in row


def test_dpf_detected_is_zero_when_the_row_has_no_residual_violation(client):
    """The other half of the DPF arithmetic: with residualSafetyViolation false
    there is nothing for a residual measure to catch, so dpfDetected is 0.0
    regardless of the coverage word on the row -- 20 x 0.99 is NOT what a
    non-violating row detects. Ties dpfDetected to the same gate the residual
    rate uses (both zero here)."""
    client.post(f"{BASE}/fmeda/generate")
    sheet = client.get(f"{BASE}/fmeda").json()
    sheet["rows"][0]["residualSafetyViolation"] = False
    sheet["rows"][0]["residualCoverage"] = "High"   # would be 19.8 if it counted

    row = client.put(f"{BASE}/fmeda", json=sheet).json()["rows"][0]
    assert row["dpfDetected"] == 0.0
    assert row["residualFailureRate"] == 0.0        # no violation -> no residual


def test_a_save_cannot_erase_the_sheets_generation_record(client, mongo_url):
    """warnings carries "these components are not covered by this sheet"
    (fmeda_sheet_service.py). It is generation's finding, not part of the
    edit, so a client that omits it -- an older build, or a tab that never
    round-tripped the field -- must not be able to make a partial sheet look
    complete. Same for generatedAt and simulationRunId."""
    import asyncio

    async def plant_warning():
        db = AsyncIOMotorClient(mongo_url)[TEST_DB]
        await db.fmeda_sheets.update_one(
            {"documentId": DOC_ID},
            {"$set": {"warnings": ["1 of 2 components are not covered by this "
                                   "sheet: U7."],
                      "generatedAt": "2026-01-01T00:00:00+00:00",
                      "simulationRunId": "run-42"}})

    client.post(f"{BASE}/fmeda/generate")
    asyncio.new_event_loop().run_until_complete(plant_warning())

    sheet = client.get(f"{BASE}/fmeda").json()
    sheet["warnings"] = []
    sheet["generatedAt"] = None
    sheet["simulationRunId"] = None

    saved = client.put(f"{BASE}/fmeda", json=sheet).json()
    assert saved["warnings"] == ["1 of 2 components are not covered by this "
                                 "sheet: U7."]
    assert saved["generatedAt"] == "2026-01-01T00:00:00+00:00"
    assert saved["simulationRunId"] == "run-42"


def test_a_row_the_stored_sheet_does_not_have_is_refused(client):
    """A row id the server never generated is a row whose component, failure
    rate and system effect cannot be checked against anything -- accepting it
    would reopen every hole above under a new id. It also means the tab is
    stale: generation replaces the sheet and mints fresh ids, so these rows
    describe a state that no longer exists."""
    client.post(f"{BASE}/fmeda/generate")
    sheet = client.get(f"{BASE}/fmeda").json()
    sheet["rows"][0]["id"] = "row_invented"
    sheet["rows"][0]["failureRateFm"] = 0.0

    r = client.put(f"{BASE}/fmeda", json=sheet)
    assert r.status_code == 422
    assert "stored sheet" in r.json()["detail"].lower()

    # And nothing was written: the real row is untouched.
    row = client.get(f"{BASE}/fmeda").json()["rows"][0]
    assert row["failureRateFm"] == pytest.approx(20.0)


def test_generating_without_system_effects_explains_itself(client, mongo_url):
    import asyncio

    async def clear_effects():
        db = AsyncIOMotorClient(mongo_url)[TEST_DB]
        await db.reliability_documents.update_one(
            {"_id": ObjectId(DOC_ID)},
            {"$set": {"effects": {"systemEffects": [], "safetyMeasures": []}}})

    asyncio.new_event_loop().run_until_complete(clear_effects())
    r = client.post(f"{BASE}/fmeda/generate")
    assert r.status_code == 422
    assert "system effect" in r.json()["detail"].lower()


# ---- generate/PUT against a document that is not there -----------------------
#
# FmedaSheetRepo.replace() upserts, so the routes themselves must refuse a
# document_id that matches nothing or is malformed -- exactly like
# effects.py's put_effects -- otherwise a stale tab or a typo'd id would
# silently create a sheet keyed to nothing and come back 200.

def test_put_against_an_unknown_document_is_404_and_does_not_create_a_sheet(
    client, mongo_url
):
    """The status code alone can't catch an upsert regression: a 404 that
    still lets the repo write would leave a phantom sheet behind. Count the
    collection before and after so a wrongly-created document fails the test
    even if someone "fixes" only the status code."""
    import asyncio

    unknown = "6a1f0d50deffe78f6ae2adcc"  # well-formed id, never seeded

    async def sheet_count() -> int:
        db = AsyncIOMotorClient(mongo_url)[TEST_DB]
        return await db.fmeda_sheets.count_documents({})

    before = asyncio.new_event_loop().run_until_complete(sheet_count())
    r = client.put(f"/api/v1/reliability-standards/{unknown}/fmeda",
                   json={"documentId": unknown, "rows": []})
    assert r.status_code == 404
    after = asyncio.new_event_loop().run_until_complete(sheet_count())
    assert after == before


def test_generating_against_an_unknown_document_is_404(client):
    unknown = "6a1f0d50deffe78f6ae2addd"  # well-formed id, never seeded
    r = client.post(f"/api/v1/reliability-standards/{unknown}/fmeda/generate")
    assert r.status_code == 404


def test_put_against_a_malformed_document_id_is_404(client):
    r = client.put("/api/v1/reliability-standards/not-an-objectid/fmeda",
                   json={"documentId": "not-an-objectid", "rows": []})
    assert r.status_code == 404


def test_generating_against_a_malformed_document_id_is_404(client):
    r = client.post(
        "/api/v1/reliability-standards/not-an-objectid/fmeda/generate")
    assert r.status_code == 404


# ---- GET .../fmeda/metrics against a document that is not there --------------
#
# Unlike get_sheet, the metrics route must tell "unknown document" apart from
# "a real document with no rows yet" -- both would otherwise look identical
# (an empty systemEffectMetrics/all-hasData-false response), so it calls
# _require_document like the write routes above, even though it never writes.

def test_metrics_requires_authentication(client):
    """get_metrics keeps Depends(verify_supabase_token) like the write routes
    in this file (fmeda_sheet.py:150) -- nothing else here defends that,
    because the `client` fixture overrides the dependency for every request
    in the module. Popping the override for exactly one request exercises
    the REAL dependency (its missing-header branch, so no live Supabase call
    is needed) and restoring it in `finally` keeps every other test in this
    file unaffected. Same pop-then-restore idiom as test_runner_e2e.py's
    test_the_installer_download_requires_a_session, which establishes that
    toggling this particular module-scoped override mid-run is safe.
    """
    override = app.dependency_overrides.pop(verify_supabase_token)
    try:
        r = client.get(f"{BASE}/fmeda/metrics")
    finally:
        app.dependency_overrides[verify_supabase_token] = override
    assert r.status_code == 401


def test_metrics_against_an_unknown_document_is_404(client):
    unknown = "6a1f0d50deffe78f6ae2adee"  # well-formed id, never seeded
    r = client.get(f"/api/v1/reliability-standards/{unknown}/fmeda/metrics")
    assert r.status_code == 404


def test_metrics_against_a_malformed_document_id_is_404(client):
    r = client.get(
        "/api/v1/reliability-standards/not-an-objectid/fmeda/metrics")
    assert r.status_code == 404


def test_metrics_are_served_for_each_system_effect(client, mongo_url):
    import asyncio

    # A second effect, not in EFFECTS_SEED: this test is named "for each
    # system effect" but a route that silently returned only
    # systemEffectMetrics[0] would still pass it against a single seeded
    # effect -- the reviewer confirmed exactly that mutant survives.
    SECOND_EFFECT = {"id": "se2", "title": "Loss of input", "description": ""}

    async def restore_effects():
        # test_generating_without_system_effects_explains_itself (above)
        # clears this document's effects via a direct DB write and never
        # restores them. Re-seed rather than depend on running only right
        # after a specific earlier test -- see EFFECTS_SEED's docstring.
        db = AsyncIOMotorClient(mongo_url)[TEST_DB]
        effects = {
            "systemEffects": EFFECTS_SEED["systemEffects"] + [SECOND_EFFECT],
            "safetyMeasures": EFFECTS_SEED["safetyMeasures"],
        }
        await db.reliability_documents.update_one(
            {"_id": ObjectId(DOC_ID)}, {"$set": {"effects": effects}})

    asyncio.new_event_loop().run_until_complete(restore_effects())

    gen = client.post(f"{BASE}/fmeda/generate")
    assert gen.status_code == 200, gen.text

    # Generation is Cartesian (one component x one mode x each effect), so
    # this now produces 2 rows, one per effect. Give the se1 row a latent
    # violation so ITS pmhf actually depends on lifetimeHours -- with
    # latent == 0 (all generate alone leaves it at; the AI stub never sets
    # latentSafetyViolation) pmhf collapses to `residual` for every lifetime,
    # which is exactly how "lifetimeHours never reaches compute_metrics" and
    # "the query param silently renamed" both survived mutation testing.
    sheet = client.get(f"{BASE}/fmeda").json()
    se1_row = next(r for r in sheet["rows"] if r["systemEffectId"] == "se1")
    se1_row["latentSafetyViolation"] = True
    se1_row["latentCoverage"] = "Low"
    saved = client.put(f"{BASE}/fmeda", json=sheet).json()
    se1_saved = next(r for r in saved["rows"] if r["systemEffectId"] == "se1")
    # residualCoverage is still "Medium" (set by the AI stub at generate time
    # and left untouched here) -> cov_r 0.9, residual = 20 x (1-0.9) = 2.0
    # latentCoverage "Low" -> cov_l 0.6, latent = 20 x 0.9 x (1-0.6) = 7.2
    assert se1_saved["residualFailureRate"] == pytest.approx(2.0)
    assert se1_saved["latentFailureRate"] == pytest.approx(7.2)

    # A NON-default lifetime: 10000 is both the route's own default
    # (fmeda_sheet.py) and compute_metrics's default (fmeda_metrics.py), so
    # requesting it cannot tell "the query value reached compute_metrics"
    # apart from "compute_metrics quietly fell back to its own default".
    # 25000 can.
    got = client.get(f"{BASE}/fmeda/metrics?lifetimeHours=25000").json()
    assert got["lifetimeHours"] == 25000

    metrics = got["systemEffectMetrics"]
    assert len(metrics) == 2, "expected one metrics block per system effect"

    m1 = next(m for m in metrics if m["systemEffectId"] == "se1")
    assert m1["systemEffectTitle"] == "Loss of output"
    # stub AI set Medium coverage on a 20 FIT mode -> residual 2.0 of 20.0
    assert m1["totalFailureRate"] == pytest.approx(20.0)
    assert m1["totalResidualFailureRate"] == pytest.approx(2.0)
    assert m1["spfm"] == pytest.approx(0.9)
    # pmhf = residual + (dpf_detected x latent x lifetimeHours x 1e-9)
    #   dpf_detected = failureRateFm x cov_r(residual) = 20 x 0.9 = 18.0
    #   pmhf = 2.0 + (18.0 x 7.2 x 25000 x 1e-9)
    #        = 2.0 + (129.6 x 25000 x 1e-9)
    #        = 2.0 + (3240000 x 1e-9)
    #        = 2.0 + 0.00324
    #        = 2.00324
    # At the 10000 default this would instead be
    # 2.0 + (18.0 x 7.2 x 10000 x 1e-9) = 2.001296 -- a different number, so
    # this assertion actually depends on 25000 having reached compute_metrics.
    assert m1["pmhf"] == pytest.approx(2.00324)

    m2 = next(m for m in metrics if m["systemEffectId"] == "se2")
    assert m2["systemEffectTitle"] == "Loss of input"
    assert m2["hasData"] is True


def test_metrics_report_the_stored_rate_not_a_recomputed_one(client, mongo_url):
    """The commit's headline claim, from its own message and get_metrics's
    docstring (fmeda_sheet.py): rates are never recomputed on read, only on
    generate/PUT. Every other test's seeded data is self-consistent --
    residualFailureRate already equals what row_failure_rates() would derive
    from that same row's own columns -- so a route that WRONGLY recomputed on
    every read would still pass all of them; the reviewer confirmed this by
    writing that exact regression and watching every other test in this file
    pass anyway. Only a row whose STORED rate deliberately disagrees with its
    own columns can tell "served as stored" apart from "recomputed on read".
    """
    import asyncio

    async def seed_inconsistent_row():
        db = AsyncIOMotorClient(mongo_url)[TEST_DB]
        await db.reliability_documents.update_one(
            {"_id": ObjectId(DOC_ID)}, {"$set": {"effects": EFFECTS_SEED}})
        row = {
            "id": "row_inconsistent", "rowNumber": 1,
            "componentId": "c1", "componentName": "D1",
            "componentFailureRate": 20.0, "failureMode": "open_circuit",
            "failureModeDistribution": 100.0, "failureRateFm": 20.0,
            "localEffect": "", "simulated": False, "simulationDetected": None,
            "systemEffectId": "se1", "systemEffectTitle": "Loss of output",
            "residualSafetyViolation": True, "residualRationale": "",
            "residualSafetyMeasureId": None, "residualSafetyMeasureName": "",
            # If these columns were ever recomputed: cov_r("None") == 0, so
            # row_failure_rates would derive residual = 20 x (1-0) = 20.0 --
            # NOT the 999.0 stored below.
            "residualCoverage": "None", "residualSource": "user",
            "latentSafetyViolation": False, "latentSafetyMeasureId": None,
            "latentSafetyMeasureName": "", "latentCoverage": "None",
            "residualFailureRate": 999.0, "latentFailureRate": 0.0,
            "dpfDetected": 0.0, "status": "In Progress", "recommendedAction": "",
        }
        await db.fmeda_sheets.replace_one(
            {"documentId": DOC_ID},
            {"documentId": DOC_ID, "rows": [row], "generatedAt": None,
             "simulationRunId": None, "warnings": []},
            upsert=True)

    asyncio.new_event_loop().run_until_complete(seed_inconsistent_row())

    got = client.get(f"{BASE}/fmeda/metrics").json()
    m = next(m for m in got["systemEffectMetrics"]
            if m["systemEffectId"] == "se1")
    # A recompute-on-read bug would report 20.0 here (derived fresh from the
    # columns above). What was actually stored is 999.0.
    assert m["totalResidualFailureRate"] == pytest.approx(999.0)


def test_a_non_positive_lifetime_is_rejected(client):
    """pmhf = residual + (dpf_detected x latent x lifetimeHours x 1e-9)
    (fmeda_metrics.py) and, unlike spfm/lfm, pmhf has no clamp of its own. A
    zero or negative lifetime would not error -- it would silently produce a
    pmhf at or below the residual sum, a "response looks healthier than
    reality" bug. The route rejects it (fmeda_sheet.py's Query(gt=0)) before
    compute_metrics ever runs.
    """
    r = client.get(f"{BASE}/fmeda/metrics?lifetimeHours=0")
    assert r.status_code == 422
    r = client.get(f"{BASE}/fmeda/metrics?lifetimeHours=-1")
    assert r.status_code == 422


def test_metrics_before_any_sheet_exists_report_no_data(client, mongo_url):
    """Also restores whatever it deletes. fmeda_sheets.delete_many({}) used to
    wipe the WHOLE collection and never put anything back -- harmless only
    because this happened to be the last test in file order, which is exactly
    the hazard EFFECTS_SEED's docstring documents one collection over (a test
    that clears system effects and never restores them). Scoped to DOC_ID
    only, not every document's sheet, and restored in `finally` so a test
    appended after this one in the future cannot be surprised by a sheet that
    silently vanished.
    """
    import asyncio

    async def restore_effects():
        db = AsyncIOMotorClient(mongo_url)[TEST_DB]
        await db.reliability_documents.update_one(
            {"_id": ObjectId(DOC_ID)}, {"$set": {"effects": EFFECTS_SEED}})

    async def snapshot_and_clear_sheet():
        db = AsyncIOMotorClient(mongo_url)[TEST_DB]
        existing = await db.fmeda_sheets.find_one({"documentId": DOC_ID})
        await db.fmeda_sheets.delete_many({"documentId": DOC_ID})
        return existing

    async def restore_sheet(doc):
        if doc is None:
            return
        db = AsyncIOMotorClient(mongo_url)[TEST_DB]
        doc.pop("_id", None)
        await db.fmeda_sheets.replace_one(
            {"documentId": DOC_ID}, doc, upsert=True)

    asyncio.new_event_loop().run_until_complete(restore_effects())
    existing_sheet = asyncio.new_event_loop().run_until_complete(
        snapshot_and_clear_sheet())
    try:
        got = client.get(f"{BASE}/fmeda/metrics").json()
        # all() over an empty list is vacuously True, so a broken effects lookup
        # (e.g. this same document-effects-pollution hazard) would silently pass
        # this assertion -- pin a real, non-empty list first.
        assert got["systemEffectMetrics"], "expected the seeded system effect"
        assert all(not m["hasData"] for m in got["systemEffectMetrics"])
    finally:
        asyncio.new_event_loop().run_until_complete(
            restore_sheet(existing_sheet))
