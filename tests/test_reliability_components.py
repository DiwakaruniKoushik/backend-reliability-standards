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