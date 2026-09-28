# tests/test_bom_ai.py
"""Feature 8 (D1, D3, D11): the batched Claude call and the validation of its
answer. complete_json is replaced in the ai module's namespace, so no test
touches the network or needs a key."""
import asyncio
import json

import pytest

import app.services.bom_enrichment.ai as ai
from app.services.bom_enrichment.candidates import candidates_for
from app.services.llm_client import LLMNotConfiguredError

SN = candidates_for("SN29500")


def _rows(n):
    return [{"id": f"r{i}", "value": "10K", "description": "Carbon film resistor"} for i in range(n)]


def _validate(item):
    props, dropped = ai.validate_response({"rows": [item]}, SN, {item["id"]})
    return props.get(item["id"]), dropped


def test_a_valid_answer_is_kept():
    p, dropped = _validate({"id": "r0", "leaf": "capacitor/ceramic/mdc", "confidence": "HIGH",
                            "evidence": "MLCC X7R",
                            "fields": {"ratedVoltage": {"value": 50, "evidence": "50V"},
                                       "ceramicClass": {"value": "Class2_3", "evidence": "X7R"},
                                       "package": {"value": "0603", "evidence": "0603"}}})
    assert dropped == 0
    assert p.leaf == "capacitor/ceramic/mdc" and p.confidence == "high"
    assert p.fields["ratedVoltage"].value == 50.0
    assert p.fields["ceramicClass"].value == "class2_3"
    assert p.fields["package"].value == "0603"


def test_a_leaf_outside_the_document_taxonomy_is_dropped():
    p, dropped = _validate({"id": "r0", "leaf": "capacitor/ceramic/standard", "confidence": "high"})
    assert p.leaf is None and dropped == 1        # a 61709 key, not an SN leaf


@pytest.mark.parametrize("key, value", [
    ("ratedVoltage", 0.1), ("ratedVoltage", 50_000), ("ratedVoltage", -5), ("ratedVoltage", True),
    ("ratedVoltage", "fifty"), ("ratedPower", 2000), ("ratedTemperature", 20),
    ("elementCount", 2.5), ("elementCount", 65), ("ledCurrent", 20), ("contactCurrent", 500),
    ("ceramicClass", "class4"), ("qualityGrade", "GP"), ("material", "ge"),
    ("package", "x" * 30), ("lambdaRef", 10), ("colour", "red"),
])
def test_invalid_values_are_dropped_and_counted(key, value):
    p, dropped = _validate({"id": "r0", "leaf": None, "confidence": "low",
                            "fields": {key: {"value": value, "evidence": "e"}}})
    assert p.fields == {} and dropped == 1


def test_numbers_may_arrive_as_strings_and_bare_values():
    p, _ = _validate({"id": "r0", "confidence": "low",
                      "fields": {"ratedVoltage": "63", "elementCount": {"value": 8.0}}})
    assert p.fields["ratedVoltage"].value == 63.0 and p.fields["ratedVoltage"].evidence == ""
    assert p.fields["elementCount"].value == 8


def test_long_life_needs_evidence():
    no_ev, dropped = _validate({"id": "r0", "confidence": "low",
                                "fields": {"qualityGrade": {"value": "LL", "evidence": ""}}})
    assert "qualityGrade" not in no_ev.fields and dropped == 1
    with_ev, _ = _validate({"id": "r0", "confidence": "low",
                            "fields": {"qualityGrade": {"value": "ll", "evidence": "Nichicon UHE long-life series"}}})
    assert with_ev.fields["qualityGrade"].value == "LL"


def test_unknown_confidence_is_low_and_foreign_ids_are_ignored():
    props, _ = ai.validate_response(
        [{"id": "r0", "confidence": "certain"}, {"id": "zzz", "leaf": None}], SN, {"r0"})
    assert props["r0"].confidence == "low"
    assert "zzz" not in props


def test_garbage_is_no_proposals():
    assert ai.validate_response("nope", SN, {"r0"}) == ({}, 0)
    assert ai.validate_response({"rows": "x"}, SN, {"r0"}) == ({}, 0)


def test_the_system_prompt_lists_the_leaves_and_the_voltage_rule():
    system = ai.build_system(SN)
    assert "capacitor/metallized_film/pet | Metallized film, polyethylene terephthalate (MKT) | codes MKT" in system
    assert "resistor/carbon_film/le_100k | Carbon film, <= 100 kOhm | resistance <= 100000 Ω" in system
    assert "NEVER a relay coil voltage, a regulator's output voltage, or a Zener/TVS working voltage" in system


def _stub(monkeypatch, answer):
    calls = []

    async def fake(prompt, *, system=None, max_tokens=1024):
        rows = json.loads(prompt.split("\n", 1)[1])
        calls.append([r["id"] for r in rows])
        return answer(rows)

    monkeypatch.setattr(ai, "complete_json", fake)
    return calls


def test_rows_go_in_batches_of_at_most_thirty(monkeypatch):
    calls = _stub(monkeypatch, lambda rows: {"rows": [
        {"id": r["id"], "leaf": "resistor/carbon_film/le_100k", "confidence": "high"} for r in rows]})
    out = asyncio.run(ai.propose(_rows(65), SN))
    assert [len(c) for c in sorted(calls, key=len, reverse=True)] == [30, 30, 5]
    assert out.used is True and out.error is None
    assert len(out.proposals) == 65


def test_no_api_key_means_rules_only(monkeypatch):
    async def fake(*a, **k):
        raise LLMNotConfiguredError("no key")

    monkeypatch.setattr(ai, "complete_json", fake)
    out = asyncio.run(ai.propose(_rows(3), SN))
    assert out.used is False and out.proposals == {}
    assert out.error == "ANTHROPIC_API_KEY is not configured"


def test_a_failed_call_is_reported_not_raised(monkeypatch):
    async def fake(*a, **k):
        raise RuntimeError("rate limited")

    monkeypatch.setattr(ai, "complete_json", fake)
    out = asyncio.run(ai.propose(_rows(3), SN))
    assert out.used is False and out.error == "AI call failed: rate limited"


def test_nothing_to_ask_makes_no_call(monkeypatch):
    calls = _stub(monkeypatch, lambda rows: {"rows": []})
    assert asyncio.run(ai.propose([], SN)).used is False
    assert calls == []
