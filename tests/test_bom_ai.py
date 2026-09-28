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


def test_rows_go_in_batches_of_at_most_batch_size(monkeypatch):
    calls = _stub(monkeypatch, lambda rows: {"rows": [
        {"id": r["id"], "leaf": "resistor/carbon_film/le_100k", "confidence": "high"} for r in rows]})
    n = 2 * ai.BATCH_SIZE + 5
    out = asyncio.run(ai.propose(_rows(n), SN))
    assert [len(c) for c in sorted(calls, key=len, reverse=True)] == [ai.BATCH_SIZE, ai.BATCH_SIZE, 5]
    assert out.used is True and out.error is None
    assert len(out.proposals) == n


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


def test_malformed_shapes_are_dropped_without_raising():
    """Final-review fix #2: an id that is not a string (e.g. a list, which a
    real reply like {"id": ["r0"]} produces) used to make `item.get("id") not
    in row_ids` raise TypeError: unhashable type -- a non-dict item and a
    non-dict `fields` value must equally be tolerated, not just id."""
    props, dropped = ai.validate_response(
        {"rows": [
            {"id": ["r0"], "leaf": None},                       # id not a str
            "not-a-row-object",                                  # item not a dict
            {"id": "r1", "fields": "not-a-dict"},                # fields not a dict
            {"id": "r2", "fields": {"ratedVoltage": ["bad", "shape"]}},
        ]},
        SN, {"r0", "r1", "r2"})
    assert set(props.keys()) == {"r1", "r2"}
    assert props["r1"].fields == {} and props["r2"].fields == {}
    assert dropped == 1        # only r2's out-of-shape field value is a counted drop


def test_an_overall_deadline_cancels_unfinished_batches_as_rules_only(monkeypatch):
    """Final-review fix #4: past OVERALL_DEADLINE_SECONDS, unfinished batches
    are cancelled and their rows fall back to rules-only; the cancellation is
    recorded as the outcome's error so a fast sibling batch's proposals are
    kept and reported (fix #3's "partly failed" warning can then fire)."""
    monkeypatch.setattr(ai, "OVERALL_DEADLINE_SECONDS", 0.05)
    n = ai.BATCH_SIZE + 5     # forces two batches

    async def fake(prompt, *, system=None, max_tokens=1024):
        rows = json.loads(prompt.split("\n", 1)[1])
        if rows[0]["id"] == "r0":
            await asyncio.sleep(5)     # never finishes within the deadline
        return {"rows": [{"id": r["id"], "leaf": "resistor/carbon_film/le_100k",
                          "confidence": "high"} for r in rows]}

    monkeypatch.setattr(ai, "complete_json", fake)
    out = asyncio.run(ai.propose(_rows(n), SN))
    assert out.used is True                            # the fast batch still counts
    assert len(out.proposals) == n - ai.BATCH_SIZE      # only the fast batch's rows
    assert out.error is not None and "timed out" in out.error


def test_mixed_outcome_keeps_the_good_batch_and_reports_the_bad(monkeypatch):
    """Final-review fix #2: validate_response must run INSIDE the per-batch
    try, so an unexpected failure validating one batch's reply is isolated --
    reported as that batch's error -- instead of propagating out of
    asyncio.gather and losing every batch's proposals, including the sibling
    batch that validated fine."""
    n = ai.BATCH_SIZE + 5     # forces two batches
    real_validate = ai.validate_response

    def flaky_validate(raw, cands, row_ids):
        if "r0" in row_ids:
            raise ValueError("boom")
        return real_validate(raw, cands, row_ids)

    monkeypatch.setattr(ai, "validate_response", flaky_validate)
    _stub(monkeypatch, lambda rows: {"rows": [
        {"id": r["id"], "leaf": "resistor/carbon_film/le_100k", "confidence": "high"} for r in rows]})

    out = asyncio.run(ai.propose(_rows(n), SN))
    assert out.used is True                          # the good batch still counts
    assert len(out.proposals) == n - ai.BATCH_SIZE    # only the good batch's rows
    assert out.error == "AI call failed: boom"
