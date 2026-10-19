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

# ============================================================================
# F1.2 -- the BOM quantity multiplier, at the SERVICE level: no Mongo, no
# HTTP, no fixtures from below. A component created from a Qty>1 BOM line
# (app/services/bom_parser.py) carries quantity=N; this proves
# failureRateFm = lambda x alpha x N at generation (fmeda_sheet_service.py's
# FmedaSheetService.generate) and that the multiplier then flows, undisturbed,
# through _apply_rates (fmeda_math.py's residual/latent/dpfDetected, all
# derived FROM failureRateFm) and into compute_metrics (fmeda_metrics.py,
# which only ever sums what is already stored on the row) -- with nothing
# along the way re-applying it. Built as two otherwise-identical single-
# component sheets differing ONLY in quantity, so every comparison below
# isolates that one variable rather than summing across rows.
# ============================================================================

def test_quantity_multiplies_failure_rate_fm_and_flows_into_metrics():
    from app.services.fmeda_metrics import compute_metrics
    from app.services.fmeda_sheet_service import FmedaSheetService

    effects = [{"id": "se1", "title": "Loss of output", "description": ""}]
    breakdown = {"lambda_op": 20.0, "modes": [
        {"mode": "open_circuit", "percent": 50.0, "lambda_mode": 10.0}]}

    comp_qty1 = {"id": "c1", "name": "R1", "quantity": 1, "breakdown": breakdown}
    comp_qty2 = {"id": "c2", "name": "R2", "quantity": 2, "breakdown": breakdown}

    sheet1 = FmedaSheetService().generate("doc", [comp_qty1], effects, None)
    sheet2 = FmedaSheetService().generate("doc", [comp_qty2], effects, None)
    row1, row2 = sheet1.rows[0], sheet2.rows[0]

    # lambda (componentFailureRate) and alpha (failureModeDistribution) are
    # PER-UNIT and must carry through untouched -- only the row's aggregate
    # contribution (failureRateFm) is scaled by quantity.
    assert row1.component_failure_rate == row2.component_failure_rate == pytest.approx(20.0)
    assert (row1.failure_mode_distribution == row2.failure_mode_distribution
            == pytest.approx(50.0))
    assert row1.failure_rate_fm == pytest.approx(10.0)            # 20 x 50%
    assert row2.failure_rate_fm == pytest.approx(20.0)            # 20 x 50% x 2
    assert row2.failure_rate_fm == pytest.approx(2 * row1.failure_rate_fm)

    # Give both rows an identical residual assessment so fmeda_math has
    # something non-trivial to derive from failureRateFm.
    for row in (row1, row2):
        row.residual_safety_violation = True
        row.residual_coverage = "Medium"

    sheet_module._apply_rates(sheet1)
    sheet_module._apply_rates(sheet2)
    # residualFailureRate/dpfDetected (fmeda_math.py, via _apply_rates) are
    # both linear in failureRateFm, so they must inherit the same 2x.
    assert sheet2.rows[0].residual_failure_rate == pytest.approx(
        2 * sheet1.rows[0].residual_failure_rate)
    assert sheet2.rows[0].dpf_detected == pytest.approx(
        2 * sheet1.rows[0].dpf_detected)

    m1 = compute_metrics(sheet1.model_dump(by_alias=True)["rows"], effects)[
        "systemEffectMetrics"][0]
    m2 = compute_metrics(sheet2.model_dump(by_alias=True)["rows"], effects)[
        "systemEffectMetrics"][0]
    # compute_metrics only ever sums what is already stored on the row -- it
    # must not re-apply (or fail to inherit) the multiplier (no double-apply,
    # no missed-apply).
    assert m2["totalFailureRate"] == pytest.approx(2 * m1["totalFailureRate"])
    assert m2["totalSafetyRelatedFailureRate"] == pytest.approx(
        2 * m1["totalSafetyRelatedFailureRate"])
    assert m2["totalResidualFailureRate"] == pytest.approx(
        2 * m1["totalResidualFailureRate"])
    assert m2["totalDpfDet"] == pytest.approx(2 * m1["totalDpfDet"])


def test_quantity_defaults_to_1_and_is_a_no_op_for_an_ordinary_row():
    """Every manual/netlist-derived row has quantity=1 (the repo floors it
    there); this pins that generate() treats an ABSENT `quantity` key on the
    component dict the same way -- default to 1, never KeyError, never treat
    a missing value as 0 (which would zero the row instead of leaving it
    unmultiplied)."""
    from app.services.fmeda_sheet_service import FmedaSheetService

    effects = [{"id": "se1", "title": "Loss of output", "description": ""}]
    comp_no_quantity_key = {
        "id": "c1", "name": "R1",
        "breakdown": {"lambda_op": 20.0, "modes": [
            {"mode": "open_circuit", "percent": 50.0, "lambda_mode": 10.0}]},
    }
    row = FmedaSheetService().generate(
        "doc", [comp_no_quantity_key], effects, None).rows[0]
    assert row.failure_rate_fm == pytest.approx(10.0)   # unchanged: 20 x 50% x 1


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
    async def fake_fill(rows, effects, measures, simulated=True):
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


def test_a_client_cannot_rewrite_the_simulation_flag_or_the_component_identity(
    client,
):
    """The simulated flag and the component identity/rate are findings, not
    opinions: a save that could flip `simulated` would relabel an unsimulated
    mode as measured, and one that could rename the component or rewrite its
    failure rate would poison the metrics. Those stay server-owned.

    NOTE the local effect and the row's system effect are deliberately NOT here
    any more -- they are editable in the drawer now (Part A). The next test
    pins that they round-trip; this one pins what STAYED locked alongside them.
    """
    client.post(f"{BASE}/fmeda/generate")
    sheet = client.get(f"{BASE}/fmeda").json()
    original = dict(sheet["rows"][0])
    sheet["rows"][0]["simulated"] = True
    sheet["rows"][0]["simulationDetected"] = True
    sheet["rows"][0]["componentName"] = "Q9"
    sheet["rows"][0]["failureRateFm"] = 0.0

    row = client.put(f"{BASE}/fmeda", json=sheet).json()["rows"][0]
    assert row["simulated"] == original["simulated"]
    assert row["simulationDetected"] == original["simulationDetected"]
    assert row["componentName"] == "D1"
    assert row["failureRateFm"] == pytest.approx(20.0)


def test_a_put_cannot_author_the_pin_or_its_net(client):
    """pin/pinNet (feature 11) are generated -- they come from the document's
    netlist pin sets at generation time, the same treatment as componentId or
    failureMode. D1 (this document's only component) has no netlist import
    here, so it is generated as a part-level row with no pin; a PUT sending
    one anyway must not stick."""
    client.post(f"{BASE}/fmeda/generate")
    sheet = client.get(f"{BASE}/fmeda").json()
    assert sheet["rows"][0]["pin"] is None
    assert sheet["rows"][0]["pinNet"] is None

    sheet["rows"][0]["pin"] = 3
    sheet["rows"][0]["pinNet"] = "N9"
    row = client.put(f"{BASE}/fmeda", json=sheet).json()["rows"][0]
    assert row["pin"] is None
    assert row["pinNet"] is None


def test_global_effect_and_local_effect_round_trip_while_the_rate_is_restored(
    client,
):
    """Part A: Global Effect (systemEffectId/systemEffectTitle) and Local effect
    are edited directly in the drawer, so a PUT that changes them sees them
    saved verbatim -- moving those three out of _GENERATED_COLUMNS is exactly
    what makes the edit stick instead of being restored away. The failure rate
    stays server-owned in the very same save: a bogus failureRateFm is still
    discarded, and dpfDetected is recomputed from the restored rate.
    """
    client.post(f"{BASE}/fmeda/generate")
    sheet = client.get(f"{BASE}/fmeda").json()

    sheet["rows"][0]["systemEffectId"] = "se-remapped"
    sheet["rows"][0]["systemEffectTitle"] = "Loss of braking"
    sheet["rows"][0]["localEffect"] = "ADC reads full-scale when the divider opens"
    sheet["rows"][0]["failureRateFm"] = 0.0     # bogus: the server owns the rate

    row = client.put(f"{BASE}/fmeda", json=sheet).json()["rows"][0]
    # the three editable fields survive the round trip, un-restored
    assert row["systemEffectId"] == "se-remapped"
    assert row["systemEffectTitle"] == "Loss of braking"
    assert row["localEffect"] == "ADC reads full-scale when the divider opens"
    # the generated rate is still restored, and dpfDetected recomputed from it
    assert row["failureRateFm"] == pytest.approx(20.0)
    assert row["dpfDetected"] == pytest.approx(18.0)   # 20 x 0.9 (Medium, stub)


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


def test_a_newer_golden_only_run_does_not_replace_the_fault_campaign(
        client, mongo_url):
    """Feature 10 (D8): a golden-run-only campaign injects nothing -- `runs`
    is empty and `runCount` is 0 -- so taking it as "the campaign" would
    mark every mode "not simulated". The sheet must keep reading the newest
    run that actually simulated faults, even when a golden-only run is newer."""
    import asyncio

    def run_doc(created: str, *, golden_only: bool) -> dict:
        return {
            "documentId": DOC_ID, "projectId": PROJECT_ID, "state": "done",
            "settings": {"goldenOnly": golden_only},
            "runCount": 0 if golden_only else 1,
            "runs": [] if golden_only else [{
                "faultId": 1, "componentId": "c1", "designator": "D1",
                "mode": "open_circuit", "status": "ok", "detected": True,
                "label": "D1 open"}],
            "createdAt": created, "updatedAt": created,
        }

    async def seed() -> tuple[str, str]:
        db = AsyncIOMotorClient(mongo_url)[TEST_DB]
        campaign = await db.fault_simulation_runs.insert_one(
            run_doc("2026-09-29T00:00:00+00:00", golden_only=False))
        golden = await db.fault_simulation_runs.insert_one(
            run_doc("2026-09-30T00:00:00+00:00", golden_only=True))
        return str(campaign.inserted_id), str(golden.inserted_id)

    async def clear() -> None:
        await AsyncIOMotorClient(mongo_url)[TEST_DB].fault_simulation_runs.delete_many({})

    campaign_id, _golden_id = asyncio.new_event_loop().run_until_complete(seed())
    try:
        r = client.post(f"{BASE}/fmeda/generate")
        assert r.status_code == 200, r.text
        assert r.json()["simulationRunId"] == campaign_id
    finally:
        asyncio.new_event_loop().run_until_complete(clear())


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


# ============================================================================
# Feature 1 -- add a failure mode to a component (Part B).
#
# These run against their OWN document (DOC_B), seeded fresh inside each test,
# for the reason EFFECTS_SEED's docstring spells out: the `client` fixture is
# module-scoped and every test here shares one Mongo instance. Adding components
# to the shared DOC_ID would change the row count every len(...)==1 assertion
# above depends on. A separate document keeps these isolated and order-free.
#
# The components carry a real ObjectId _id (the add-mode / available-modes
# endpoints look them up via ReliabilityComponentRepo.get, which parses the id
# as an ObjectId -- unlike the shared "c1" string-id fixture, which is only ever
# reached through list_by_document) and a taxonomy triple in their stored
# request, which is what selects the Annex A table.
# ============================================================================

DOC_B = "6a1f0d50deffe78f6ae2adbb"
PROJECT_B = "proj-b"
CA_ID = "6a1f0d50deffe78f6ae2ad01"   # R5, metal-film resistor (A.7: open/drift)
CB_ID = "6a1f0d50deffe78f6ae2ad02"   # C3, carbon-film resistor (untouched control)

B_EFFECTS = {
    "systemEffects": [
        {"id": "se1", "title": "Loss of output", "description": ""},
        {"id": "se2", "title": "Unintended output", "description": ""},
    ],
    "safetyMeasures": [{"id": "sm1", "name": "Window comparator",
                        "description": ""}],
}


def _seed_doc_b(mongo_url):
    """A fresh two-component document. cA is a metal-film resistor (Annex A.7
    tabulates open circuit 40 / drift 60); it already carries the open-circuit
    mode, so `drift` is the one available mode left. cB is a separate computed
    component whose rows and judgements must survive an edit to cA."""
    import asyncio

    async def seed():
        db = AsyncIOMotorClient(mongo_url)[TEST_DB]
        await db.reliability_documents.delete_many({"_id": ObjectId(DOC_B)})
        await db.reliability_components.delete_many({"documentId": DOC_B})
        await db.fmeda_sheets.delete_many({"documentId": DOC_B})
        await db.reliability_documents.insert_one({
            "_id": ObjectId(DOC_B), "projectId": PROJECT_B, "name": "docB",
            # A real IEC 61709 modes document: a mode edit re-splits the
            # stored lambda by the standard split plus the user's overlay
            # (feature batch 13-17), and under the Custom modes norm there is
            # no standard split at all.
            "modesNorm": "IEC61709", "environment": "E2",
            "effects": B_EFFECTS,
        })
        await db.reliability_components.insert_many([
            {"_id": ObjectId(CA_ID), "documentId": DOC_B, "projectId": PROJECT_B,
             "name": "R5", "order": 0,
             "request": {"component": {"component_class": "resistor",
                                       "technology": "metal_film",
                                       "subtype": "standard"},
                         "environment": "E2"},
             "breakdown": {"lambda_op": 10.0, "modes": [
                 {"mode": "open_circuit", "label": "Open circuit",
                  "percent": 40.0, "lambda_mode": 4.0}]}},
            {"_id": ObjectId(CB_ID), "documentId": DOC_B, "projectId": PROJECT_B,
             "name": "C3", "order": 1,
             "request": {"component": {"component_class": "resistor",
                                       "technology": "carbon_film",
                                       "subtype": "standard"},
                         "environment": "E2"},
             "breakdown": {"lambda_op": 5.0, "modes": [
                 {"mode": "open_circuit", "label": "Open circuit",
                  "percent": 100.0, "lambda_mode": 5.0}]}},
        ])

    asyncio.new_event_loop().run_until_complete(seed())


def _b(path: str) -> str:
    return f"/api/v1/reliability-standards/{DOC_B}{path}"


def test_available_modes_excludes_modes_already_on_the_component(client, mongo_url):
    """The read endpoint advertises the Annex A modes for the component's type,
    MINUS the ones already on it. A metal-film resistor tabulates open circuit
    and drift; cA already has open circuit, so only drift is offered -- each row
    carrying its default percentage from the table."""
    _seed_doc_b(mongo_url)
    got = client.get(_b(f"/components/{CA_ID}/available-modes"))
    assert got.status_code == 200, got.text
    modes = got.json()
    assert [m["mode"] for m in modes] == ["drift"], (
        "open_circuit is already on the component and must be excluded")
    assert modes[0]["defaultPercent"] == pytest.approx(60.0)
    assert modes[0]["label"] == "Drift"


def test_available_modes_404s_on_an_unknown_component(client, mongo_url):
    _seed_doc_b(mongo_url)
    unknown = "6a1f0d50deffe78f6ae2adff"     # well-formed id, never seeded
    assert client.get(
        _b(f"/components/{unknown}/available-modes")).status_code == 404
    # and a component that exists but under a DIFFERENT document must not resolve
    assert client.get(
        f"{BASE}/components/{CA_ID}/available-modes").status_code == 404


def test_adding_a_custom_mode_creates_rows_without_touching_other_components(
    client, mongo_url
):
    """The write endpoint appends a mode to the component and rebuilds only that
    component's rows: the new mode gets one row per system effect with computed
    rates, while another component's rows -- and a human judgement recorded on
    them -- are preserved untouched."""
    _seed_doc_b(mongo_url)
    gen = client.post(_b("/fmeda/generate"))
    assert gen.status_code == 200, gen.text
    # cA: 1 mode x 2 effects = 2 rows; cB: 1 mode x 2 effects = 2 rows.
    sheet = client.get(_b("/fmeda")).json()
    assert len(sheet["rows"]) == 4

    # Record a distinctive HUMAN judgement on cB's rows: "no violation". This is
    # what must survive editing cA -- not just the rows, the assessment on them.
    for r in sheet["rows"]:
        if r["componentId"] == CB_ID:
            r["residualSafetyViolation"] = False
    saved = client.put(_b("/fmeda"), json=sheet).json()
    cb_before = {r["id"]: r for r in saved["rows"] if r["componentId"] == CB_ID}
    assert cb_before and all(
        r["residualSource"] == "user" and r["residualSafetyViolation"] is False
        for r in cb_before.values())

    # Add a pure-custom mode to cA (no `mode` key -> custom), 30% of its 10 FIT.
    resp = client.post(
        _b(f"/components/{CA_ID}/failure-modes"),
        json={"name": "Thermal runaway", "distributionPct": 30.0,
              "description": "element overheats and drifts high"})
    assert resp.status_code == 200, resp.text
    out = resp.json()

    # cA now has open_circuit (2) + the custom mode (2) = 4 rows; cB still 2.
    ca_rows = [r for r in out["rows"] if r["componentId"] == CA_ID]
    cb_rows = {r["id"]: r for r in out["rows"] if r["componentId"] == CB_ID}
    # The add re-splits cA by the full Annex A.7 table, so the drift mode the
    # seed left out joins open circuit: open (2) + drift (2) + custom (2).
    assert len(ca_rows) == 6
    assert len(out["rows"]) == 8

    # the new mode is one row per effect, with computed rates
    custom = [r for r in ca_rows if r["failureMode"] == "Thermal runaway"]
    assert {r["systemEffectId"] for r in custom} == {"se1", "se2"}
    for r in custom:
        assert r["failureRateFm"] == pytest.approx(3.0)     # 10 x 30%
        assert r["failureModeDistribution"] == pytest.approx(30.0)
        # stub AI set Medium coverage -> residual = 3.0 x (1 - 0.9) = 0.3
        assert r["residualFailureRate"] == pytest.approx(0.3)
        assert r["incomplete"] is False

    # cB's rows AND their human judgement are untouched
    assert set(cb_rows) == set(cb_before)
    for rid, r in cb_rows.items():
        assert r["residualSafetyViolation"] is False
        assert r["residualSource"] == "user"
        assert r["residualFailureRate"] == cb_before[rid]["residualFailureRate"]


def test_a_mode_distribution_may_exceed_100_percent_and_still_computes(
    client, mongo_url
):
    """Distribution is NOT renormalised. cA already carries open circuit at 40%;
    adding a mode at 80% takes the component's alpha sum to 120%, and the new
    mode's rate is computed straight from its own alpha (lambda x 80%), not
    scaled down to fit under 100%."""
    _seed_doc_b(mongo_url)
    client.post(_b("/fmeda/generate"))

    resp = client.post(
        _b(f"/components/{CA_ID}/failure-modes"),
        json={"name": "Cracked substrate", "distributionPct": 80.0})
    assert resp.status_code == 200, resp.text
    new = [r for r in resp.json()["rows"]
           if r["failureMode"] == "Cracked substrate"]
    assert len(new) == 2
    for r in new:
        # 10 FIT x 80% = 8.0 -- the un-renormalised rate
        assert r["failureRateFm"] == pytest.approx(8.0)
        assert r["residualFailureRate"] == pytest.approx(0.8)   # 8.0 x 0.1


def test_adding_a_mode_404s_on_an_unknown_component(client, mongo_url):
    _seed_doc_b(mongo_url)
    unknown = "6a1f0d50deffe78f6ae2adfe"
    resp = client.post(_b(f"/components/{unknown}/failure-modes"),
                       json={"name": "X", "distributionPct": 10.0})
    assert resp.status_code == 404


# ============================================================================
# Feature 11 (task B3) -- one FMEDA row per IC pin.
#
# Own document (DOC_C), same isolation reasoning as DOC_B above: generating a
# per-pin sheet changes the row count, which would break every len(rows)==1
# assertion the shared DOC_ID tests depend on. This document additionally
# carries a netlist import, which generate_sheet must load to compute pin
# sets (D10) -- DOC_ID and DOC_B deliberately have none, so they keep
# exercising the part-level (no pin sets) path those tests already pin.
# ============================================================================

DOC_C = "6a1f0d50deffe78f6ae2adcc"
PROJECT_C = "proj-c"
XU1_ID = "6a1f0d50deffe78f6ae2ad03"

C_EFFECTS = {
    "systemEffects": [{"id": "se1", "title": "Loss of output", "description": ""}],
    "safetyMeasures": [],
}

#: XU1's pins, in netlist node order: vin(0), nout(1), vcc(2, a named supply
#: rail), 0(3, ground). fixed_to_0 is per-pin (D3/D4) and skips the two rail
#: pins, so it expands to exactly the two signal pins, vin and nout.
NET_C = """* api ic e2e
VCC vcc 0 DC 5
XU1 vin nout vcc 0 BUF
D1 nout 0 DLED
.model DLED D(IS=1e-20 N=2 RS=5)
.subckt BUF a y vdd vss
Rin a vss 100Meg
Rout a y 100
.ends
.tran 1u 1m
.end
"""


def _seed_doc_c(mongo_url):
    """One IC (XU1) with a stuck-at-0 mode, plus the netlist import it came
    from -- generate_sheet must load that import (NetlistImportRepo) and
    expand the mode into one row per signal pin."""
    import asyncio

    async def seed():
        db = AsyncIOMotorClient(mongo_url)[TEST_DB]
        await db.reliability_documents.delete_many({"_id": ObjectId(DOC_C)})
        await db.reliability_components.delete_many({"documentId": DOC_C})
        await db.fmeda_sheets.delete_many({"documentId": DOC_C})
        await db.netlist_imports.delete_many({"documentId": DOC_C})
        await db.reliability_documents.insert_one({
            "_id": ObjectId(DOC_C), "projectId": PROJECT_C, "name": "docC",
            "effects": C_EFFECTS,
        })
        await db.reliability_components.insert_one({
            "_id": ObjectId(XU1_ID), "documentId": DOC_C, "projectId": PROJECT_C,
            "name": "XU1", "order": 0,
            "breakdown": {"lambda_op": 10.0, "modes": [
                {"mode": "fixed_to_0", "label": "Fixed to 0",
                 "percent": 50.0, "lambda_mode": 5.0}]},
        })
        await db.netlist_imports.insert_one({
            "documentId": DOC_C, "projectId": PROJECT_C, "filename": "ic.net",
            "content": NET_C, "contentSha256": "x", "encoding": "utf-8",
            "sizeBytes": len(NET_C.encode()), "importedBy": "t@slikworks.app",
            "statistics": {}, "skipped": [], "warnings": [],
            "createdComponentIds": [], "createdAt": "2026-09-30T00:00:00+00:00",
        })

    asyncio.new_event_loop().run_until_complete(seed())


def _c(path: str) -> str:
    return f"/api/v1/reliability-standards/{DOC_C}{path}"


def test_generate_makes_one_row_per_ic_pin_from_the_stored_netlist(client, mongo_url):
    _seed_doc_c(mongo_url)
    r = client.post(_c("/fmeda/generate"))
    assert r.status_code == 200, r.text
    rows = r.json()["rows"]
    # fixed_to_0 expands to the two signal pins; vcc and 0 are rails.
    assert len(rows) == 2
    assert sorted((row["pin"], row["pinNet"]) for row in rows) == [
        (0, "vin"), (1, "nout")]
    # failureMode is the display label, failureModeKey the identity (C6).
    assert all(row["failureModeKey"] == "fixed_to_0"
               and row["failureMode"] == "Fixed to 0" for row in rows)
    # D3: the mode's lambda is shared across its pins, so the part total
    # (5.0 FIT) is unchanged by expanding it into two rows.
    assert sum(row["failureRateFm"] for row in rows) == pytest.approx(5.0)


@pytest.mark.xfail(strict=False, reason=(
    "needs FaultPlanService.pin_sets to key on identity and call pin_targets "
    "with mode_simulate_as - task A3"))
def test_add_failure_mode_yields_per_pin_rows_for_an_ic_mode(client, mongo_url):
    """add_failure_mode must use the SAME per-pin expansion a full generate
    does (D10), not just add a part-level row, when the document has a stored
    netlist and the new mode is one the planner expands per pin.

    open_circuit on XU1 (a subcircuit with no declared pin roles) expands to
    every one of its four pins -- including the two rails, unlike a stuck-at
    mode (D2)."""
    _seed_doc_c(mongo_url)
    gen = client.post(_c("/fmeda/generate"))
    assert gen.status_code == 200, gen.text

    resp = client.post(
        _c(f"/components/{XU1_ID}/failure-modes"),
        json={"mode": "open_circuit", "name": "Open circuit",
              "distributionPct": 90.0})
    assert resp.status_code == 200, resp.text
    # XU1's split has no open circuit, so this becomes a custom mode ("cm_"
    # key) simulated as open_circuit, labelled with the name sent.
    new_rows = [r for r in resp.json()["rows"] if r["failureMode"] == "Open circuit"]
    assert all(r["failureModeKey"].startswith("cm_")
               and r["simulateAs"] == "open_circuit" for r in new_rows)
    assert len(new_rows) == 4
    assert sorted((row["pin"], row["pinNet"]) for row in new_rows) == [
        (0, "vin"), (1, "nout"), (2, "vcc"), (3, "0")]
    assert sum(row["failureRateFm"] for row in new_rows) == pytest.approx(9.0)


DOC_D = "6a1f0d50deffe78f6ae2adcd"
PROJECT_D = "proj-d"
XU1_D_ID = "6a1f0d50deffe78f6ae2ad04"


def _seed_doc_d(mongo_url):
    """Same IC, netlist and mode as DOC_C, but analysisMode 'standards' (e.g.
    the document was simulated once, then switched to standards mode without
    its netlist import being deleted). A standards document has no circuit
    evidence to expand against (Minor 2): it must keep part-level rows even
    though a netlist import happens to exist."""
    import asyncio

    async def seed():
        db = AsyncIOMotorClient(mongo_url)[TEST_DB]
        await db.reliability_documents.delete_many({"_id": ObjectId(DOC_D)})
        await db.reliability_components.delete_many({"documentId": DOC_D})
        await db.fmeda_sheets.delete_many({"documentId": DOC_D})
        await db.netlist_imports.delete_many({"documentId": DOC_D})
        await db.reliability_documents.insert_one({
            "_id": ObjectId(DOC_D), "projectId": PROJECT_D, "name": "docD",
            "analysisMode": "standards", "effects": C_EFFECTS,
        })
        await db.reliability_components.insert_one({
            "_id": ObjectId(XU1_D_ID), "documentId": DOC_D, "projectId": PROJECT_D,
            "name": "XU1", "order": 0,
            "breakdown": {"lambda_op": 10.0, "modes": [
                {"mode": "fixed_to_0", "label": "Fixed to 0",
                 "percent": 50.0, "lambda_mode": 5.0}]},
        })
        await db.netlist_imports.insert_one({
            "documentId": DOC_D, "projectId": PROJECT_D, "filename": "ic.net",
            "content": NET_C, "contentSha256": "x", "encoding": "utf-8",
            "sizeBytes": len(NET_C.encode()), "importedBy": "t@slikworks.app",
            "statistics": {}, "skipped": [], "warnings": [],
            "createdComponentIds": [], "createdAt": "2026-09-30T00:00:00+00:00",
        })

    asyncio.new_event_loop().run_until_complete(seed())


def _d(path: str) -> str:
    return f"/api/v1/reliability-standards/{DOC_D}{path}"


def test_a_standards_document_with_a_stored_netlist_still_gets_part_level_rows(
    client, mongo_url,
):
    _seed_doc_d(mongo_url)
    r = client.post(_d("/fmeda/generate"))
    assert r.status_code == 200, r.text
    rows = r.json()["rows"]
    assert len(rows) == 1                   # one part-level row, not per-pin
    assert rows[0]["pin"] is None
    assert rows[0]["failureRateFm"] == pytest.approx(5.0)
