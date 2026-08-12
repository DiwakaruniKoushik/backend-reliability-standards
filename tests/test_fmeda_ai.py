# tests/test_fmeda_ai.py
"""The AI fills four residual columns and nothing else.

Claude is stubbed. What is under test is the contract: which columns it may
write, what happens when it answers badly, and that a refusal is recorded as
unassessed -- still True, still carrying its full failure rate -- rather
than silently reading as "no violation".
"""
from __future__ import annotations

import asyncio

import pytest

import app.services.fmeda_ai_service as ai_module
from app.models.fmeda_sheet import FmedaRow
from app.services.fmeda_ai_service import FmedaAiService
from app.services.fmeda_math import row_failure_rates

EFFECTS = [{"id": "se1", "title": "Loss of output", "description": ""}]
MEASURES = [{"id": "sm1", "name": "Window comparator", "description": "ADC range"}]


def make_row(**kw) -> FmedaRow:
    base = dict(
        id="r1", rowNumber=1, componentId="c1", componentName="D1",
        componentFailureRate=20.0, failureMode="open_circuit",
        failureModeDistribution=100.0, failureRateFm=20.0,
        localEffect="pp out of band on i(D1): 2.1e-10 -> 1.5e-15",
        simulated=True, simulationDetected=True,
        systemEffectId="se1", systemEffectTitle="Loss of output",
    )
    base.update(kw)
    return FmedaRow(**base)


def stub(monkeypatch, payload):
    async def fake(prompt, *, system=None, max_tokens=1024):
        fake.prompt = prompt
        return payload

    monkeypatch.setattr(ai_module, "complete_json", fake)
    return fake


def test_the_four_residual_columns_are_filled(monkeypatch):
    stub(monkeypatch, {
        "residualSafetyViolation": True,
        "rationale": "An open LED removes the output the effect depends on.",
        "safetyMeasureId": "sm1",
        "coverage": "Medium",
    })
    rows = asyncio.run(FmedaAiService().fill_rows([make_row()], EFFECTS, MEASURES))
    r = rows[0]
    assert r.residual_safety_violation is True
    assert "open LED" in r.residual_rationale
    assert r.residual_safety_measure_id == "sm1"
    assert r.residual_safety_measure_name == "Window comparator"
    assert r.residual_coverage == "Medium"
    assert r.residual_source == "ai"


def test_the_ai_cannot_touch_latent_or_computed_columns(monkeypatch):
    """Latent is the user's, and the rates are arithmetic. A model that tries
    to set them must be ignored, not trusted."""
    stub(monkeypatch, {
        "residualSafetyViolation": True, "rationale": "r",
        "safetyMeasureId": "sm1", "coverage": "High",
        "latentSafetyViolation": True, "latentCoverage": "High",
        "residualFailureRate": 999.0,
    })
    r = asyncio.run(FmedaAiService().fill_rows([make_row()], EFFECTS, MEASURES))[0]
    assert r.latent_safety_violation is False
    assert r.latent_coverage == "None"
    assert r.residual_failure_rate == 0.0        # computed later, not by the AI


def test_an_unknown_coverage_word_falls_back_to_none(monkeypatch):
    stub(monkeypatch, {"residualSafetyViolation": True, "rationale": "r",
                       "safetyMeasureId": "sm1", "coverage": "Excellent"})
    r = asyncio.run(FmedaAiService().fill_rows([make_row()], EFFECTS, MEASURES))[0]
    assert r.residual_coverage == "None"


def test_a_measure_id_that_does_not_exist_is_discarded(monkeypatch):
    """The model may only choose from the list it was given."""
    stub(monkeypatch, {"residualSafetyViolation": True, "rationale": "r",
                       "safetyMeasureId": "sm_invented", "coverage": "Low"})
    r = asyncio.run(FmedaAiService().fill_rows([make_row()], EFFECTS, MEASURES))[0]
    assert r.residual_safety_measure_id is None
    assert r.residual_safety_measure_name == ""


def test_a_failed_call_leaves_the_row_undecided_and_says_so(monkeypatch):
    """An unassessed row must read as unsafe, not safe: violation stays True
    (FmedaRow's own "needs evaluation" default), and coverage is forced to
    "None" since no measure was ever identified. Never silently claim "no
    violation" because the model errored -- that would remove failure rate
    from the metrics on a technical fault."""
    async def boom(prompt, *, system=None, max_tokens=1024):
        raise RuntimeError("upstream unavailable")

    monkeypatch.setattr(ai_module, "complete_json", boom)
    r = asyncio.run(FmedaAiService().fill_rows([make_row()], EFFECTS, MEASURES))[0]
    assert r.residual_safety_violation is True
    assert r.residual_coverage == "None"
    assert "could not be assessed" in r.residual_rationale.lower()
    assert r.residual_source == "unavailable"


def test_an_unassessed_row_still_carries_its_failure_rate_into_the_metrics(monkeypatch):
    """The property that actually matters, not just the row's own fields:
    feed the unavailable-path row into the real arithmetic and confirm it
    contributes its FULL rate, not zero. row_failure_rates() only looks at
    violation/coverage -- it has no idea residualSource is "unavailable" --
    so this is the test that would have caught a False-on-failure regression
    that the row's fields alone could hide."""
    async def boom(prompt, *, system=None, max_tokens=1024):
        raise RuntimeError("upstream unavailable")

    monkeypatch.setattr(ai_module, "complete_json", boom)
    row = make_row()
    asyncio.run(FmedaAiService().fill_rows([row], EFFECTS, MEASURES))

    residual, latent = row_failure_rates(
        row.failure_rate_fm,
        row.residual_safety_violation, row.residual_coverage,
        row.latent_safety_violation, row.latent_coverage,
    )
    assert residual == row.failure_rate_fm   # full rate, NOT zeroed out
    assert latent == 0.0                     # no latent measure was ever claimed


def test_the_prompt_carries_the_local_effect_and_the_two_lists(monkeypatch):
    """The whole point is that the judgement is made against the observed
    behaviour and the user's own effect/measure vocabulary."""
    fake = stub(monkeypatch, {"residualSafetyViolation": False, "rationale": "no",
                              "safetyMeasureId": None, "coverage": "None"})
    asyncio.run(FmedaAiService().fill_rows([make_row()], EFFECTS, MEASURES))
    assert "pp out of band on i(D1)" in fake.prompt
    assert "Loss of output" in fake.prompt
    assert "Window comparator" in fake.prompt
