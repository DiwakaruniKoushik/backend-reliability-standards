# tests/test_reliability_documents.py
"""
Integration tests for the Reliability Standards DOCUMENT routes.

Exercises the full authed stack: router -> service -> repo -> Mongo, with the
exception->HTTP mapping (404 on missing/malformed id). Auth is overridden with
a fake user (no Supabase network call). The DB is a real Mongo via
testcontainers (mongo:7.0), matching the SLIKWORKS fleet's repo-test pattern.

SEAMS (fleet-standard)
    - Auth: app.dependency_overrides[verify_supabase_token] -> fake user dict.
    - DB:   app.dependency_overrides[get_db] -> testcontainer motor db. The
            motor client is recreated per module against the running container
            to avoid cross-loop binding errors.

GRACEFUL SKIP
    If testcontainers / Docker is not available on the machine, the whole
    module is skipped (not failed) -- so the green suite still passes on a box
    without Docker. Run it where Docker is present for real coverage.
"""

from __future__ import annotations

import pytest

testcontainers = pytest.importorskip(
    "testcontainers.mongodb",
    reason="testcontainers not installed; skipping DB-backed document tests",
)
from testcontainers.mongodb import MongoDbContainer  # noqa: E402
from motor.motor_asyncio import AsyncIOMotorClient  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.deps import get_db, verify_supabase_token  # noqa: E402

FAKE_USER = {"id": "supabase-test-user", "email": "tester@slikworks.app"}
PROJECT_ID = "test-project-123"


@pytest.fixture(scope="module")
def mongo_container():
    try:
        with MongoDbContainer("mongo:7.0") as container:
            yield container
    except Exception as exc:  # Docker not running, image pull blocked, etc.
        pytest.skip(f"Could not start mongo:7.0 testcontainer: {exc}")


@pytest.fixture(scope="module")
def client(mongo_container):
    """TestClient with auth + db overridden. The db override yields a motor db
    bound to the container; recreated here (module scope) so it is not shared
    across event loops from other test modules."""
    conn = mongo_container.get_connection_url()

    async def _fake_user():
        return FAKE_USER

    async def _override_db():
        # Fresh client bound to whatever loop the request runs on.
        client_ = AsyncIOMotorClient(conn)
        return client_["reliability_test_db"]

    app.dependency_overrides[verify_supabase_token] = _fake_user
    app.dependency_overrides[get_db] = _override_db

    with TestClient(app) as c:
        yield c

    app.dependency_overrides.clear()


BASE = "/api/v1"


def test_create_document(client):
    r = client.post(
        f"{BASE}/projects/{PROJECT_ID}/reliability-standards",
        json={"name": "Board A BOM"},
    )
    assert r.status_code == 201, r.text
    body = r.json()
    # camelCase on the wire (Option A)
    assert body["name"] == "Board A BOM"
    assert body["projectId"] == PROJECT_ID
    assert body["status"] == "draft"
    assert body["version"] == 1
    assert "id" in body and body["id"]
    assert "createdAt" in body and "updatedAt" in body


def test_list_documents_returns_created(client):
    client.post(
        f"{BASE}/projects/{PROJECT_ID}/reliability-standards",
        json={"name": "Board B BOM"},
    )
    r = client.get(f"{BASE}/projects/{PROJECT_ID}/reliability-standards")
    assert r.status_code == 200, r.text
    rows = r.json()
    assert isinstance(rows, list)
    names = {row["name"] for row in rows}
    assert "Board B BOM" in names
    # list item shape (lightweight)
    row = rows[0]
    assert set(row.keys()) == {"id", "name", "status", "version", "updatedAt"}


def test_get_document_roundtrip(client):
    created = client.post(
        f"{BASE}/projects/{PROJECT_ID}/reliability-standards",
        json={"name": "Roundtrip Doc"},
    ).json()
    doc_id = created["id"]
    r = client.get(f"{BASE}/reliability-standards/{doc_id}")
    assert r.status_code == 200, r.text
    assert r.json()["id"] == doc_id
    assert r.json()["name"] == "Roundtrip Doc"


def test_get_missing_document_404(client):
    # well-formed-but-absent ObjectId
    r = client.get(f"{BASE}/reliability-standards/507f1f77bcf86cd799439011")
    assert r.status_code == 404


def test_get_malformed_id_404(client):
    # malformed id -> repo returns None -> 404 (not 500)
    r = client.get(f"{BASE}/reliability-standards/not-an-objectid")
    assert r.status_code == 404


def test_update_status(client):
    created = client.post(
        f"{BASE}/projects/{PROJECT_ID}/reliability-standards",
        json={"name": "Status Doc"},
    ).json()
    doc_id = created["id"]
    r = client.patch(
        f"{BASE}/reliability-standards/{doc_id}",
        json={"status": "in_progress"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "in_progress"


def test_rename_document(client):
    created = client.post(
        f"{BASE}/projects/{PROJECT_ID}/reliability-standards",
        json={"name": "Old Name"},
    ).json()
    doc_id = created["id"]
    r = client.patch(
        f"{BASE}/reliability-standards/{doc_id}/rename",
        json={"name": "New Name"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["name"] == "New Name"


def test_delete_document(client):
    created = client.post(
        f"{BASE}/projects/{PROJECT_ID}/reliability-standards",
        json={"name": "Delete Me"},
    ).json()
    doc_id = created["id"]
    r = client.delete(f"{BASE}/reliability-standards/{doc_id}")
    assert r.status_code == 200, r.text
    assert r.json()["success"] is True
    # gone now
    assert client.get(f"{BASE}/reliability-standards/{doc_id}").status_code == 404


def test_delete_missing_404(client):
    r = client.delete(f"{BASE}/reliability-standards/507f1f77bcf86cd799439011")
    assert r.status_code == 404

# NOTE on auth: these tests override verify_supabase_token with a fake user, so
# they exercise the routes past auth. A dedicated "401 without a token" test was
# intentionally omitted here because toggling the module-scoped override mid-run
# is flaky. The auth dependency itself (verify_supabase_token) is the same one
# used across the fleet and is unit-covered there; here we assert the routes are
# reachable *with* a valid identity, which is what the document layer adds.