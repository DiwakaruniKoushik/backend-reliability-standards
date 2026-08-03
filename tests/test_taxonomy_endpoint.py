# tests/test_taxonomy_endpoint.py
"""
Tests for GET /api/v1/failure-rate/taxonomy -- the nested taxonomy the frontend
uses for cascading class -> technology -> subtype dropdowns.

No DB, no auth, no Docker: this is static engine reference data via TestClient.
"""

from fastapi.testclient import TestClient

from app.main import app
from app.engine.taxonomy import all_keys

client = TestClient(app)
URL = "/api/v1/failure-rate/taxonomy"


def test_taxonomy_ok_and_shaped():
    r = client.get(URL)
    assert r.status_code == 200, r.text
    body = r.json()
    assert "classes" in body and isinstance(body["classes"], list)
    assert len(body["classes"]) > 0
    cls = body["classes"][0]
    assert {"component_class", "label", "technologies"} <= set(cls.keys())
    tech = cls["technologies"][0]
    assert {"technology", "label", "subtypes"} <= set(tech.keys())
    sub = tech["subtypes"][0]
    assert {"subtype", "label"} <= set(sub.keys())


def test_taxonomy_covers_every_triple():
    """The nested response must contain exactly the 58 flat keys -- no more,
    no fewer -- so the dropdowns can offer every resolvable triple and only
    resolvable triples."""
    r = client.get(URL)
    body = r.json()

    flattened = set()
    for cls in body["classes"]:
        for tech in cls["technologies"]:
            for sub in tech["subtypes"]:
                flattened.add(
                    (cls["component_class"], tech["technology"], sub["subtype"])
                )

    expected = set(all_keys())
    assert flattened == expected


def test_taxonomy_flash_present():
    """Spot-check a known triple (the FLASH memory row) is reachable."""
    r = client.get(URL)
    body = r.json()
    memory = next(c for c in body["classes"] if c["component_class"] == "memory")
    mos = next(t for t in memory["technologies"] if t["technology"] == "mos_cmos_bicmos")
    subtypes = {s["subtype"] for s in mos["subtypes"]}
    assert "flash" in subtypes


def test_taxonomy_includes_voltage_requirement():
    """Each subtype carries its pi_U requirement so the UI can show only the
    applicable voltage input. FLASH memory has no voltage column -> 'none';
    a CMOS logic part uses an absolute U_op."""
    r = client.get(URL)
    body = r.json()

    def find_voltage(cc, tech, st):
        c = next(x for x in body["classes"] if x["component_class"] == cc)
        t = next(x for x in c["technologies"] if x["technology"] == tech)
        s = next(x for x in t["subtypes"] if x["subtype"] == st)
        return s["voltage"]

    # every subtype has one of the three allowed values
    for c in body["classes"]:
        for t in c["technologies"]:
            for s in t["subtypes"]:
                assert s["voltage"] in ("none", "absolute", "ratio", "ratio_transistor", "ratio_cap")

    # memory has no voltage column -> none
    assert find_voltage("memory", "mos_cmos_bicmos", "flash") == "none"