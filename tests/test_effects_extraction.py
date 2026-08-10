# tests/test_effects_extraction.py
"""Turning a photographed list into structured entries.

The LLM is stubbed: what is under test is the prompt/kind routing and the
shaping of whatever comes back, not Claude. A real call would make the test
slow, non-deterministic and dependent on a key being present.
"""
from __future__ import annotations

import io

import pytest
from fastapi.testclient import TestClient

import app.api.v1.effects as effects_module
from app.deps import get_db, verify_supabase_token
from app.main import app

DOC_ID = "6a1f0d50deffe78f6ae2ad9a"
BASE = f"/api/v1/reliability-standards/{DOC_ID}"


@pytest.fixture
def client(monkeypatch):
    async def _fake_user():
        return {"id": "u", "email": "t@slikworks.app"}

    async def _override_db():
        yield None                      # extraction touches no database

    app.dependency_overrides[verify_supabase_token] = _fake_user
    app.dependency_overrides[get_db] = _override_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _stub(monkeypatch, payload):
    async def fake_complete_json(prompt, *, system=None, max_tokens=1024):
        fake_complete_json.prompt = prompt
        return payload

    monkeypatch.setattr(effects_module, "complete_json", fake_complete_json)
    return fake_complete_json


def test_extracting_system_effects(client, monkeypatch):
    _stub(monkeypatch, [{"title": "Loss of assist",
                         "description": "Driver loses steering assist"}])
    r = client.post(f"{BASE}/effects/extract?kind=effects",
                    files={"file": ("list.png", io.BytesIO(b"\x89PNG"), "image/png")})
    assert r.status_code == 200
    got = r.json()["systemEffects"]
    assert got[0]["title"] == "Loss of assist"
    assert got[0]["source"] == "image"
    assert got[0]["id"].startswith("se_")


def test_extracting_safety_measures(client, monkeypatch):
    _stub(monkeypatch, [{"name": "Window comparator", "description": "ADC range"}])
    r = client.post(f"{BASE}/effects/extract?kind=measures",
                    files={"file": ("list.png", io.BytesIO(b"\x89PNG"), "image/png")})
    got = r.json()["safetyMeasures"]
    assert got[0]["name"] == "Window comparator"
    assert got[0]["id"].startswith("sm_")


def test_an_unusable_reply_is_a_clear_error_not_a_broken_list(client, monkeypatch):
    """A dict where a list was asked for must not become one entry of junk."""
    _stub(monkeypatch, {"unexpected": "shape"})
    r = client.post(f"{BASE}/effects/extract?kind=effects",
                    files={"file": ("l.png", io.BytesIO(b"\x89PNG"), "image/png")})
    assert r.status_code == 422
    assert "could not be read" in r.json()["detail"].lower()


def test_an_unknown_kind_is_rejected(client):
    r = client.post(f"{BASE}/effects/extract?kind=nonsense",
                    files={"file": ("l.png", io.BytesIO(b"\x89PNG"), "image/png")})
    assert r.status_code == 422
