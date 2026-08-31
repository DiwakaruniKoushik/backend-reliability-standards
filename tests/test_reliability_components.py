# tests/test_reliability_components.py
"""
Integration tests for the Reliability Standards COMPONENT routes -- the layer
where persistence meets the engine.

Proves the things that could only be asserted, not executed, while building:
  - engine-on-write: a created component carries a STORED breakdown computed by
    the real engine (FLASH row -> lambda_op ~= 52.1, matching the /failure-rate
    golden path).
  - the dump(mode="json") -> store -> read -> model_validate round-trip: the
    request comes back intact, including the discriminated-union theta_op.
  - decision 1a: an engine-rejecting request (CMOS row missing voltage) returns
    422 and persists NOTHING.
  - projectId is inherited from the parent document, not the client.
  - 404s: create under a missing document, get a missing component.
  - BOM order, update-recompute vs name-only update, delete, and the CASCADE
    (delete document -> its components are gone).

Same harness as test_reliability_documents.py: testcontainers mongo:7.0, auth
overridden with a fake user, graceful skip if Docker/testcontainers absent.
"""

from __future__ import annotations

import csv
import io
import json

import pytest

pytest.importorskip(
    "testcontainers.mongodb",
    reason="testcontainers not installed; skipping DB-backed component tests",
)
from testcontainers.mongodb import MongoDbContainer  # noqa: E402
from motor.motor_asyncio import AsyncIOMotorClient  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.deps import get_db, verify_supabase_token  # noqa: E402

FAKE_USER = {"id": "supabase-test-user", "email": "tester@slikworks.app"}
PROJECT_ID = "proj-components-1"
BASE = "/api/v1"


# --- FLASH happy-path request (matches the /failure-rate golden path) --------

def _flash_request(**overrides):
    req = {
        "base_norm": "Custom",
        "operating_norm": "IEC61709",
        "modes_norm": "Custom",
        "component": {
            "component_class": "memory",
            "technology": "mos_cmos_bicmos",
            "subtype": "flash",
        },
        "lambda_ref": 10.0,
        "theta_op": {"method": "direct", "theta_op": 85},
        "theta_ref": {"method": "table"},
    }
    req.update(overrides)
    return req


# --- fixtures ----------------------------------------------------------------

@pytest.fixture(scope="module")
def mongo_container():
    try:
        with MongoDbContainer("mongo:7.0") as container:
            yield container
    except Exception as exc:
        pytest.skip(f"Could not start mongo:7.0 testcontainer: {exc}")


@pytest.fixture(scope="module")
def client(mongo_container):
    conn = mongo_container.get_connection_url()

    async def _fake_user():
        return FAKE_USER

    async def _override_db():
        client_ = AsyncIOMotorClient(conn)
        return client_["reliability_test_db"]

    app.dependency_overrides[verify_supabase_token] = _fake_user
    app.dependency_overrides[get_db] = _override_db

    with TestClient(app) as c:
        yield c

    app.dependency_overrides.clear()


@pytest.fixture
def document(client):
    """A fresh parent document to hang components on."""
    r = client.post(
        f"{BASE}/projects/{PROJECT_ID}/reliability-standards",
        json={"name": "Components Test Doc"},
    )
    assert r.status_code == 201, r.text
    return r.json()


# --- create + engine-on-write ------------------------------------------------

def test_create_component_computes_and_persists(client, document):
    doc_id = document["id"]
    r = client.post(
        f"{BASE}/reliability-standards/{doc_id}/components",
        json={"name": "U1 Flash", "request": _flash_request()},
    )
    assert r.status_code == 201, r.text
    comp = r.json()

    # envelope camelCase, projectId inherited from the document (not client)
    assert comp["documentId"] == doc_id
    assert comp["projectId"] == PROJECT_ID
    assert comp["name"] == "U1 Flash"
    assert comp["order"] == 0  # first row, auto-assigned

    # engine actually ran: stored breakdown carries the golden lambda_op
    b = comp["breakdown"]
    assert abs(b["lambda_op"] - 52.1) < 0.5
    assert "pi_T" in b["factors"] and "pi_U" not in b["factors"]
    assert b["detail"]["constant_set"] == "special"

    # request round-trips intact, including the discriminated-union theta_op
    assert comp["request"]["theta_op"]["method"] == "direct"
    assert comp["request"]["theta_op"]["theta_op"] == 85
    assert comp["request"]["component"]["subtype"] == "flash"


def test_create_rejecting_request_422_persists_nothing(client, document):
    doc_id = document["id"]
    # CMOS row needs U_op; omit voltage -> MissingRequiredInput -> 422
    bad = _flash_request(
        component={"component_class": "logic", "technology": "cmos",
                   "subtype": "bus_driver_receiver"},
    )
    r = client.post(
        f"{BASE}/reliability-standards/{doc_id}/components",
        json={"name": "Bad Row", "request": bad},
    )
    assert r.status_code == 422, r.text

    # nothing persisted: the document has no such component
    rows = client.get(f"{BASE}/reliability-standards/{doc_id}/components").json()
    assert all(row["name"] != "Bad Row" for row in rows)


def test_create_under_missing_document_404(client):
    r = client.post(
        f"{BASE}/reliability-standards/507f1f77bcf86cd799439011/components",
        json={"name": "Orphan", "request": _flash_request()},
    )
    assert r.status_code == 404, r.text


# --- list in BOM order -------------------------------------------------------

def test_list_components_in_order(client, document):
    doc_id = document["id"]
    for name in ("A", "B", "C"):
        client.post(
            f"{BASE}/reliability-standards/{doc_id}/components",
            json={"name": name, "request": _flash_request()},
        )
    rows = client.get(f"{BASE}/reliability-standards/{doc_id}/components").json()
    orders = [row["order"] for row in rows]
    assert orders == sorted(orders)  # ascending order
    assert [row["name"] for row in rows] == ["A", "B", "C"]


# --- get ---------------------------------------------------------------------

def test_get_component(client, document):
    doc_id = document["id"]
    created = client.post(
        f"{BASE}/reliability-standards/{doc_id}/components",
        json={"name": "Getter", "request": _flash_request()},
    ).json()
    cid = created["id"]
    r = client.get(f"{BASE}/components/{cid}")
    assert r.status_code == 200, r.text
    assert r.json()["id"] == cid


def test_get_missing_component_404(client):
    r = client.get(f"{BASE}/components/507f1f77bcf86cd799439011")
    assert r.status_code == 404


# --- update: recompute vs name-only -----------------------------------------

def test_update_request_recomputes(client, document):
    doc_id = document["id"]
    created = client.post(
        f"{BASE}/reliability-standards/{doc_id}/components",
        json={"name": "Recompute", "request": _flash_request()},
    ).json()
    cid = created["id"]
    base_lambda = created["breakdown"]["lambda_op"]

    # double lambda_ref -> lambda_op should double (pi factors unchanged)
    new_req = _flash_request(lambda_ref=20.0)
    r = client.patch(f"{BASE}/components/{cid}", json={"request": new_req})
    assert r.status_code == 200, r.text
    assert abs(r.json()["breakdown"]["lambda_op"] - 2 * base_lambda) < 1e-6


def test_update_name_only_keeps_breakdown(client, document):
    doc_id = document["id"]
    created = client.post(
        f"{BASE}/reliability-standards/{doc_id}/components",
        json={"name": "Before", "request": _flash_request()},
    ).json()
    cid = created["id"]
    before_lambda = created["breakdown"]["lambda_op"]

    r = client.patch(f"{BASE}/components/{cid}", json={"name": "After"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["name"] == "After"
    assert body["breakdown"]["lambda_op"] == before_lambda  # untouched


def test_update_rejecting_request_422(client, document):
    doc_id = document["id"]
    created = client.post(
        f"{BASE}/reliability-standards/{doc_id}/components",
        json={"name": "WillStayValid", "request": _flash_request()},
    ).json()
    cid = created["id"]
    bad = _flash_request(
        component={"component_class": "logic", "technology": "cmos",
                   "subtype": "bus_driver_receiver"},
    )
    r = client.patch(f"{BASE}/components/{cid}", json={"request": bad})
    assert r.status_code == 422, r.text
    # original breakdown untouched
    still = client.get(f"{BASE}/components/{cid}").json()
    assert still["request"]["component"]["subtype"] == "flash"


# --- delete ------------------------------------------------------------------

def test_delete_component(client, document):
    doc_id = document["id"]
    created = client.post(
        f"{BASE}/reliability-standards/{doc_id}/components",
        json={"name": "DeleteMe", "request": _flash_request()},
    ).json()
    cid = created["id"]
    assert client.delete(f"{BASE}/components/{cid}").status_code == 200
    assert client.get(f"{BASE}/components/{cid}").status_code == 404


def test_delete_missing_component_404(client):
    r = client.delete(f"{BASE}/components/507f1f77bcf86cd799439011")
    assert r.status_code == 404


# --- cascade: delete document purges its components --------------------------

def test_delete_document_cascades_components(client):
    # fresh document so the cascade is isolated
    doc = client.post(
        f"{BASE}/projects/{PROJECT_ID}/reliability-standards",
        json={"name": "Cascade Doc"},
    ).json()
    doc_id = doc["id"]

    ids = []
    for name in ("X", "Y"):
        c = client.post(
            f"{BASE}/reliability-standards/{doc_id}/components",
            json={"name": name, "request": _flash_request()},
        ).json()
        ids.append(c["id"])

    # sanity: both exist
    assert len(client.get(f"{BASE}/reliability-standards/{doc_id}/components").json()) == 2

    # delete the parent document
    assert client.delete(f"{BASE}/reliability-standards/{doc_id}").status_code == 200

    # components are gone (cascade)
    for cid in ids:
        assert client.get(f"{BASE}/components/{cid}").status_code == 404


# --- DRAFT workflow ----------------------------------------------------------
# A component can be persisted as a DRAFT (Phase 1: partial input, no compute),
# then finalized to COMPUTED (Phase 2: full request -> engine runs).

def _flash_base_only(**overrides):
    """The Phase-1 partial input: identity + base fields, NO operating inputs.
    Not a valid FailureRateRequest (no theta_op) -- that's the point of a draft."""
    req = {
        "component": {
            "component_class": "memory",
            "technology": "mos_cmos_bicmos",
            "subtype": "flash",
        },
        "lambda_ref": 10.0,
    }
    req.update(overrides)
    return req


def test_create_draft_no_breakdown(client, document):
    doc_id = document["id"]
    r = client.post(
        f"{BASE}/reliability-standards/{doc_id}/components/draft",
        json={"name": "Draft Row", "request": _flash_base_only()},
    )
    assert r.status_code == 201, r.text
    comp = r.json()
    assert comp["status"] == "draft"
    assert comp["breakdown"] is None          # no compute happened
    assert comp["projectId"] == PROJECT_ID     # still inherited
    # document norms stamped onto the partial input even in draft
    assert comp["request"]["operating_norm"] == "IEC61709"
    assert comp["request"]["component"]["subtype"] == "flash"


def test_create_draft_under_missing_document_404(client):
    r = client.post(
        f"{BASE}/reliability-standards/507f1f77bcf86cd799439011/components/draft",
        json={"name": "Orphan Draft", "request": _flash_base_only()},
    )
    assert r.status_code == 404, r.text


def test_finalize_draft_via_patch_computes(client, document):
    doc_id = document["id"]
    # 1) create as draft
    draft = client.post(
        f"{BASE}/reliability-standards/{doc_id}/components/draft",
        json={"name": "ToFinalize", "request": _flash_base_only()},
    ).json()
    cid = draft["id"]
    assert draft["status"] == "draft" and draft["breakdown"] is None

    # 2) finalize with a full request -> computes, flips to computed
    r = client.patch(f"{BASE}/components/{cid}", json={"request": _flash_request()})
    assert r.status_code == 200, r.text
    done = r.json()
    assert done["status"] == "computed"
    assert done["breakdown"] is not None
    assert abs(done["breakdown"]["lambda_op"] - 52.1) < 0.5  # golden path


def test_draft_edit_stays_draft(client, document):
    doc_id = document["id"]
    draft = client.post(
        f"{BASE}/reliability-standards/{doc_id}/components/draft",
        json={"name": "EditableDraft", "request": _flash_base_only()},
    ).json()
    cid = draft["id"]

    # edit the partial input via draft_request -> still a draft, no breakdown
    r = client.patch(
        f"{BASE}/components/{cid}",
        json={"draft_request": _flash_base_only(lambda_ref=25.0)},
    )
    assert r.status_code == 200, r.text
    edited = r.json()
    assert edited["status"] == "draft"
    assert edited["breakdown"] is None
    assert edited["request"]["lambda_ref"] == 25.0


def test_computed_component_reports_status(client, document):
    doc_id = document["id"]
    comp = client.post(
        f"{BASE}/reliability-standards/{doc_id}/components",
        json={"name": "DirectComputed", "request": _flash_request()},
    ).json()
    assert comp["status"] == "computed"
    assert comp["breakdown"] is not None


def test_finalize_draft_rejecting_request_422(client, document):
    doc_id = document["id"]
    draft = client.post(
        f"{BASE}/reliability-standards/{doc_id}/components/draft",
        json={"name": "BadFinalize", "request": _flash_base_only()},
    ).json()
    cid = draft["id"]
    # finalize with a CMOS row missing voltage -> 422, stays a draft
    bad = _flash_request(
        component={"component_class": "logic", "technology": "cmos",
                   "subtype": "bus_driver_receiver"},
    )
    r = client.patch(f"{BASE}/components/{cid}", json={"request": bad})
    assert r.status_code == 422, r.text
    still = client.get(f"{BASE}/components/{cid}").json()
    assert still["status"] == "draft"       # unchanged
    assert still["breakdown"] is None


# ==============================================================================
# BOM IMPORT (F1.2) -- POST .../components/import-bom
#
# The BOM-upload counterpart to parse-netlist above: multipart file + a `mapping`
# form field (JSON string), draft components created per row, a BomImport
# provenance record written afterwards. Deliberately uses ONLY Part Types the
# DETERMINISTIC synonym table resolves (see app/services/bom_parser.py) so
# these tests never call the Anthropic classifier -- "Lamp" is used for the
# needs-review case because it is a table entry that resolves only ONE
# taxonomy axis (family, not base_class), which is enough to set
# needs_review=True without a live LLM call. See tests/test_bom_parser.py for
# the parser's own (classifier-inclusive) coverage.
# ==============================================================================

BOM_HEADERS = ["RefDes", "Value", "Part Type", "Manufacturer", "MPN", "Qty"]
BOM_MAPPING = {
    "name": "RefDes",
    "valueModel": "Value",
    "partType": "Part Type",
    "manufacturer": "Manufacturer",
    "mpn": "MPN",
    "quantity": "Qty",
}


def _bom_csv(rows: list[list[str]]) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(BOM_HEADERS)
    w.writerows(rows)
    return buf.getvalue().encode("utf-8")


def _import_bom(client, doc_id: str, csv_bytes: bytes, mapping: dict | None = None):
    return client.post(
        f"{BASE}/reliability-standards/{doc_id}/components/import-bom",
        files={"file": ("bom.csv", csv_bytes, "text/csv")},
        data={"mapping": json.dumps(mapping if mapping is not None else BOM_MAPPING)},
    )


def test_import_bom_creates_draft_components_with_bom_metadata(client, document):
    doc_id = document["id"]
    csv_bytes = _bom_csv([
        ["R1", "10K", "Resistor", "Vishay", "CRCW0603-10K", ""],
        ["R2,R3", "4.7K", "Resistor", "", "", ""],
    ])
    r = _import_bom(client, doc_id, csv_bytes)
    assert r.status_code == 201, r.text
    body = r.json()

    assert body["filename"] == "bom.csv"
    assert {c["name"] for c in body["created"]} == {"R1", "R2", "R3"}
    assert body["errors"] == []
    assert body["bomImportId"]
    assert body["duplicateOf"] is None
    assert body["statistics"]["created"] == 3

    r1 = next(c for c in body["created"] if c["name"] == "R1")
    # draft, not computed: import-bom captures Phase-1 input, no engine call.
    assert r1["status"] == "draft"
    assert r1["documentId"] == doc_id
    assert r1["projectId"] == PROJECT_ID
    assert r1["valueModel"] == "10K"
    assert r1["manufacturer"] == "Vishay"
    assert r1["mpn"] == "CRCW0603-10K"
    assert r1["quantity"] == 1
    # deterministic Part-Type classification hint landed in the draft request
    assert r1["request"]["parsed_family"] == "resistor"
    assert r1["request"]["needs_review"] is False

    # grouped designator "R2,R3" expanded to two rows, quantity=1 each, no
    # manufacturer/mpn (those columns were blank on that row)
    r2 = next(c for c in body["created"] if c["name"] == "R2")
    assert r2["quantity"] == 1
    assert r2["manufacturer"] is None

    # actually persisted -- not just returned in the response
    listed = client.get(f"{BASE}/reliability-standards/{doc_id}/components").json()
    assert {c["name"] for c in listed} == {"R1", "R2", "R3"}


def test_import_bom_quantity_multiplier_persists_on_the_component(client, document):
    doc_id = document["id"]
    csv_bytes = _bom_csv([["C5", "100nF", "Capacitor", "", "", "5"]])
    r = _import_bom(client, doc_id, csv_bytes)
    assert r.status_code == 201, r.text
    created = r.json()["created"]
    assert len(created) == 1
    assert created[0]["quantity"] == 5


def test_import_bom_reports_created_rows_still_needing_review(client, document):
    doc_id = document["id"]
    csv_bytes = _bom_csv([
        ["R1", "10K", "Resistor", "", "", ""],       # resolves fully
        ["DS1", "", "Lamp", "", "", ""],              # family only -> needs review
    ])
    r = _import_bom(client, doc_id, csv_bytes)
    assert r.status_code == 201, r.text
    body = r.json()

    ds1_id = next(c["id"] for c in body["created"] if c["name"] == "DS1")
    r1_id = next(c["id"] for c in body["created"] if c["name"] == "R1")
    assert body["needsReview"] == [ds1_id]
    assert r1_id not in body["needsReview"]


def test_import_bom_skips_a_refdes_that_already_exists_in_the_document(
    client, document
):
    """The Feature-1 coexistence rule: a BOM row is never allowed to duplicate
    a row that is already in the document, regardless of how that row got
    there (manual create here; a prior BOM/netlist import in practice)."""
    doc_id = document["id"]
    client.post(
        f"{BASE}/reliability-standards/{doc_id}/components/draft",
        json={"name": "R1", "request": {}},
    )

    csv_bytes = _bom_csv([
        ["R1", "10K", "Resistor", "", "", ""],   # already exists -> skip
        ["R2", "10K", "Resistor", "", "", ""],   # new -> created
    ])
    r = _import_bom(client, doc_id, csv_bytes)
    assert r.status_code == 201, r.text
    body = r.json()

    assert [c["name"] for c in body["created"]] == ["R2"]
    assert {"name": "R1", "reason": "already exists"} in body["skipped"]
    # not silently absorbed into the parser's own skip count -- both are
    # counted in the combined total
    assert body["statistics"]["skipped"] == 1


def test_import_bom_skips_a_duplicate_designator_within_the_same_file(
    client, document
):
    """Two separate rows in ONE file both naming "R9": the second cannot slip
    past the existing-name check just because the first hasn't been
    "pre-existing" until this very import created it."""
    doc_id = document["id"]
    csv_bytes = _bom_csv([
        ["R9", "1K", "Resistor", "", "", ""],
        ["R9", "1K", "Resistor", "", "", ""],
    ])
    r = _import_bom(client, doc_id, csv_bytes)
    assert r.status_code == 201, r.text
    body = r.json()

    assert [c["name"] for c in body["created"]] == ["R9"]
    assert {"name": "R9", "reason": "already exists"} in body["skipped"]


def test_import_bom_reuploading_the_same_file_is_flagged_as_a_duplicate(
    client, document
):
    """sha256-based re-import detection (find_by_hash), independent of the
    row-level skip above: the SAME bytes uploaded twice must be flagged even
    though every row on the second pass is also skipped for already existing
    (a different reason, discovered a different way)."""
    doc_id = document["id"]
    csv_bytes = _bom_csv([["R1", "10K", "Resistor", "", "", ""]])

    first = _import_bom(client, doc_id, csv_bytes)
    assert first.status_code == 201, first.text
    first_body = first.json()
    assert first_body["duplicateOf"] is None
    assert len(first_body["created"]) == 1

    second = _import_bom(client, doc_id, csv_bytes)
    assert second.status_code == 201, second.text
    second_body = second.json()
    assert second_body["duplicateOf"] == first_body["bomImportId"]
    # the row was already created by the first import -> skipped, not
    # recreated -- duplicate detection does not depend on anything being
    # created this time.
    assert second_body["created"] == []
    assert {"name": "R1", "reason": "already exists"} in second_body["skipped"]


def test_import_bom_rejects_malformed_mapping_json(client, document):
    doc_id = document["id"]
    csv_bytes = _bom_csv([["R1", "10K", "Resistor", "", "", ""]])
    r = client.post(
        f"{BASE}/reliability-standards/{doc_id}/components/import-bom",
        files={"file": ("bom.csv", csv_bytes, "text/csv")},
        data={"mapping": "{not valid json"},
    )
    assert r.status_code == 422, r.text

    # not even an object -> also rejected
    r2 = client.post(
        f"{BASE}/reliability-standards/{doc_id}/components/import-bom",
        files={"file": ("bom.csv", csv_bytes, "text/csv")},
        data={"mapping": "[1, 2, 3]"},
    )
    assert r2.status_code == 422, r2.text


def test_import_bom_rejects_an_empty_file(client, document):
    doc_id = document["id"]
    r = client.post(
        f"{BASE}/reliability-standards/{doc_id}/components/import-bom",
        files={"file": ("bom.csv", b"", "text/csv")},
        data={"mapping": json.dumps(BOM_MAPPING)},
    )
    assert r.status_code == 422, r.text


def test_import_bom_rejects_a_file_with_no_data_rows(client, document):
    """Header-only CSV -> BomParseError -> 422, mirroring parse-netlist's
    malformed-input handling (never a 500, never a silent empty success)."""
    doc_id = document["id"]
    header_only = ",".join(BOM_HEADERS).encode("utf-8")
    r = client.post(
        f"{BASE}/reliability-standards/{doc_id}/components/import-bom",
        files={"file": ("bom.csv", header_only, "text/csv")},
        data={"mapping": json.dumps(BOM_MAPPING)},
    )
    assert r.status_code == 422, r.text


def test_import_bom_under_missing_document_404(client):
    csv_bytes = _bom_csv([["R1", "10K", "Resistor", "", "", ""]])
    r = client.post(
        f"{BASE}/reliability-standards/507f1f77bcf86cd799439011"
        f"/components/import-bom",
        files={"file": ("bom.csv", csv_bytes, "text/csv")},
        data={"mapping": json.dumps(BOM_MAPPING)},
    )
    assert r.status_code == 404, r.text