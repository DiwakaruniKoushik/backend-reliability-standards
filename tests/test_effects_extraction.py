# tests/test_effects_extraction.py
"""Turning a photographed list into structured entries.

The LLM is stubbed: what is under test is the prompt/kind routing, that the
actual image bytes (not a text-embedded blob) reach the client call, and the
shaping of whatever comes back -- not Claude itself. A real call would make
the test slow, non-deterministic and dependent on a key being present.
"""
from __future__ import annotations

import base64
import io

import pytest
from fastapi.testclient import TestClient

import app.api.v1.effects as effects_module
from app.deps import get_db, verify_supabase_token
from app.main import app
from app.services.llm_client import LLMNotConfiguredError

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
    """Replace complete_json_with_image and record exactly what the route
    sent it -- the prompt, the image bytes, and the media type -- so a test
    can tell "the right image reached the model" from "some string that
    happened to satisfy isinstance(parsed, list)."
    """
    async def fake(prompt, *, image_base64, media_type, system=None, max_tokens=1024):
        fake.prompt = prompt
        fake.image_base64 = image_base64
        fake.media_type = media_type
        return payload

    monkeypatch.setattr(effects_module, "complete_json_with_image", fake)
    return fake


def test_extracting_system_effects(client, monkeypatch):
    body = b"\x89PNG\r\nnot a real png but stands in for one"
    stub = _stub(monkeypatch, [{"title": "Loss of assist",
                                "description": "Driver loses steering assist"}])
    r = client.post(f"{BASE}/effects/extract?kind=effects",
                    files={"file": ("list.png", io.BytesIO(body), "image/png")})
    assert r.status_code == 200
    got = r.json()["systemEffects"]
    assert got[0]["title"] == "Loss of assist"
    assert got[0]["source"] == "image"
    assert got[0]["id"].startswith("se_")

    # kind=effects must route to the EFFECTS prompt, not the measures one --
    # swapping the two constants would still pass every other assertion here.
    assert stub.prompt == effects_module._EFFECTS_PROMPT
    # The actual uploaded bytes, base64-encoded whole, must reach the model --
    # not a truncated slice and not text glued onto the prompt string.
    assert stub.image_base64 == base64.b64encode(body).decode("utf-8")
    assert stub.media_type == "image/png"


def test_extracting_safety_measures(client, monkeypatch):
    body = b"\x89PNG\r\nanother stand-in image"
    stub = _stub(monkeypatch, [{"name": "Window comparator", "description": "ADC range"}])
    r = client.post(f"{BASE}/effects/extract?kind=measures",
                    files={"file": ("list.png", io.BytesIO(body), "image/png")})
    assert r.status_code == 200
    got = r.json()["safetyMeasures"]
    assert got[0]["name"] == "Window comparator"
    assert got[0]["id"].startswith("sm_")

    # kind=measures must route to the MEASURES prompt.
    assert stub.prompt == effects_module._MEASURES_PROMPT
    assert stub.image_base64 == base64.b64encode(body).decode("utf-8")


def test_a_non_image_content_type_falls_back_to_png(client, monkeypatch):
    """The browser (or curl) can send any Content-Type on the part, or none.
    Anthropic rejects a media_type outside image/*, so a non-image claim must
    not be forwarded as-is."""
    stub = _stub(monkeypatch, [{"title": "T", "description": ""}])
    r = client.post(f"{BASE}/effects/extract?kind=effects",
                    files={"file": ("list", io.BytesIO(b"\x89PNG"),
                                    "application/octet-stream")})
    assert r.status_code == 200
    assert stub.media_type == "image/png"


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


def test_oversize_image_is_rejected_before_calling_the_model(client, monkeypatch):
    """A phone photo well past Anthropic's ceiling must fail fast and clearly
    -- not get silently sliced (the old, wrong behaviour) and not spend a
    network round trip finding out the model would have refused it anyway."""
    def fail_if_called(*args, **kwargs):
        raise AssertionError("the model must not be called for an oversized file")

    monkeypatch.setattr(effects_module, "complete_json_with_image", fail_if_called)

    oversized = b"x" * (effects_module._MAX_IMAGE_BYTES + 1)
    r = client.post(f"{BASE}/effects/extract?kind=effects",
                    files={"file": ("big.png", io.BytesIO(oversized), "image/png")})
    assert r.status_code == 413


def test_when_the_assistant_is_not_configured_the_error_is_503_not_500(client, monkeypatch):
    """No ANTHROPIC_API_KEY must read as a server-configuration problem, not
    an unhandled 500 and not the same 422 used for an unreadable image."""
    async def fake_not_configured(prompt, *, image_base64, media_type,
                                  system=None, max_tokens=1024):
        raise LLMNotConfiguredError("ANTHROPIC_API_KEY is not set.")

    monkeypatch.setattr(effects_module, "complete_json_with_image", fake_not_configured)

    r = client.post(f"{BASE}/effects/extract?kind=effects",
                    files={"file": ("l.png", io.BytesIO(b"\x89PNG"), "image/png")})
    assert r.status_code == 503
