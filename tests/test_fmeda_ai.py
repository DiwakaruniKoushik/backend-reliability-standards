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


def test_the_ai_leaves_the_workflow_columns_and_dpf_detected_alone(monkeypatch):
    """status and recommendedAction are the user's workflow, and dpfDetected is
    computed by _apply_rates -- none of the three are the assistant's to write.
    Even when the reply tries to set them, they stay at the row's defaults."""
    stub(monkeypatch, {
        "residualSafetyViolation": True, "rationale": "r",
        "safetyMeasureId": "sm1", "coverage": "High",
        "status": "Completed", "recommendedAction": "ship it",
        "dpfDetected": 999.0,
    })
    r = asyncio.run(FmedaAiService().fill_rows([make_row()], EFFECTS, MEASURES))[0]
    assert r.status == "In Progress"
    assert r.recommended_action == ""
    assert r.dpf_detected == 0.0        # computed later, not by the AI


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


# ---- a reply without an explicit verdict is not an assessment ----------------
#
# complete_json validates no schema, so a reply can be a perfectly good dict
# and still contain no answer. bool(reply.get("residualSafetyViolation")) made
# every one of those False -- and False is not "unknown", it is the assessed
# claim that this failure mode CANNOT cause this system effect: the row's rate
# drops out of the safety-related total (row_failure_rates returns (0,0)),
# SPFM improves, and the row is badged "AI" as though the assistant had cleared
# it. That is the exact inversion this module exists to prevent, arrived at
# through a partial reply rather than a failed call.

@pytest.mark.parametrize("payload, why", [
    ({"rationale": "hmm"}, "the key is missing entirely"),
    ({}, "the reply is empty"),
    ({"residualSafetyViolation": None}, "the verdict is null"),
    ({"residualSafetyViolation": "false"}, "the verdict is a string"),
    ({"residualSafetyViolation": "true"}, "a TRUE-ish string is no better"),
    ({"residualSafetyViolation": 0}, "the verdict is a number"),
    ({"residualSafetyViolation": 1}, "1 is not True either"),
])
def test_a_reply_with_no_boolean_verdict_is_unassessed_not_a_clean_bill(
    monkeypatch, payload, why
):
    """Every one of these used to produce violation False, source "ai" and
    rates (0.0, 0.0) -- a row reading "assessed and safe" that nobody assessed.

    The strings and the numbers are rejected deliberately rather than parsed:
    "false" and 0 are a model formatting an answer instead of giving one, and
    inferring a safety verdict from a formatting accident is exactly the kind
    of helpfulness a functional-safety artifact cannot afford. Note that
    Python's isinstance(1, bool) is False, so the ints land here too.
    """
    stub(monkeypatch, payload)
    row = asyncio.run(FmedaAiService().fill_rows([make_row()], EFFECTS, MEASURES))[0]

    assert row.residual_safety_violation is True, why
    assert row.residual_source == "unavailable", why
    assert row.residual_coverage == "None", why
    assert "could not be assessed" in row.residual_rationale.lower()

    # The property that actually matters: the row keeps its full failure rate
    # rather than silently vanishing from the metrics.
    residual, latent = row_failure_rates(
        row.failure_rate_fm,
        row.residual_safety_violation, row.residual_coverage,
        row.latent_safety_violation, row.latent_coverage,
    )
    assert residual == row.failure_rate_fm
    assert latent == 0.0


def test_a_missing_verdict_does_not_keep_a_coverage_the_reply_still_offered(
    monkeypatch,
):
    """A reply can omit the verdict and still name a measure and a coverage
    band. Keeping those would leave a row claiming High diagnostic coverage
    from a measure nothing decided applies -- and if a human later flips the
    violation flag to True, that unearned coverage is what the residual rate
    is computed from. An unassessed row claims no diagnostics at all."""
    stub(monkeypatch, {"rationale": "r", "safetyMeasureId": "sm1",
                       "coverage": "High"})
    row = asyncio.run(FmedaAiService().fill_rows([make_row()], EFFECTS, MEASURES))[0]
    assert row.residual_coverage == "None"
    assert row.residual_safety_measure_id is None
    assert row.residual_safety_measure_name == ""


def test_an_explicit_false_is_a_real_verdict_and_is_honoured(monkeypatch):
    """The other side of the strictness, and the reason this cannot simply
    treat "not True" as unassessed: "this mode cannot cause this effect" is a
    legitimate, common and useful answer. A JSON boolean false IS an
    assessment -- it keeps source "ai", its rationale, and the (0.0, 0.0)
    rates that follow from it."""
    stub(monkeypatch, {"residualSafetyViolation": False,
                       "rationale": "An open LED cannot raise the output.",
                       "safetyMeasureId": None, "coverage": "None"})
    row = asyncio.run(FmedaAiService().fill_rows([make_row()], EFFECTS, MEASURES))[0]

    assert row.residual_safety_violation is False
    assert row.residual_source == "ai"
    assert "open LED" in row.residual_rationale
    assert row_failure_rates(
        row.failure_rate_fm,
        row.residual_safety_violation, row.residual_coverage,
        row.latent_safety_violation, row.latent_coverage,
    ) == (0.0, 0.0)


def test_the_prompt_carries_the_local_effect_and_the_two_lists(monkeypatch):
    """The whole point is that the judgement is made against the observed
    behaviour and the user's own effect/measure vocabulary."""
    fake = stub(monkeypatch, {"residualSafetyViolation": False, "rationale": "no",
                              "safetyMeasureId": None, "coverage": "None"})
    asyncio.run(FmedaAiService().fill_rows([make_row()], EFFECTS, MEASURES))
    assert "pp out of band on i(D1)" in fake.prompt
    assert "Loss of output" in fake.prompt
    assert "Window comparator" in fake.prompt


# ---- the no-simulation ("standards") prompt variant -------------------------
#
# A "standards" document (app/models/reliability_document.py's analysisMode)
# has no circuit evidence at all -- no netlist, no fault campaign. Feeding the
# AI a LOCAL EFFECT block under a "what circuit simulation observed" heading
# when nothing was ever simulated would be worse than silence: it dresses up
# the absence of evidence as an observation. `simulated` selects the prompt's
# evidence base only; the JSON schema, the measure vocabulary and every safety
# semantic in this file (unassessed-stays-True, invented ids discarded, no
# boolean verdict is not a "no") must not move with it.

def test_the_default_and_explicit_simulated_prompt_names_circuit_simulation(
    monkeypatch,
):
    """simulated=True (the default, and every pre-existing caller's behaviour)
    still names the evidence as circuit simulation -- unchanged from before
    this flag existed."""
    fake = stub(monkeypatch, {"residualSafetyViolation": False, "rationale": "no",
                              "safetyMeasureId": None, "coverage": "None"})
    asyncio.run(FmedaAiService().fill_rows([make_row()], EFFECTS, MEASURES))
    assert "circuit simulation observed" in fake.prompt

    fake2 = stub(monkeypatch, {"residualSafetyViolation": False, "rationale": "no",
                               "safetyMeasureId": None, "coverage": "None"})
    asyncio.run(FmedaAiService().fill_rows([make_row()], EFFECTS, MEASURES,
                                           simulated=True))
    assert "circuit simulation observed" in fake2.prompt


def test_the_no_sim_prompt_drops_all_mention_of_circuit_simulation(monkeypatch):
    """The standards-only path must not claim simulation evidence exists that
    was never gathered -- the LOCAL EFFECT block is gone entirely, not filled
    with a placeholder. The JSON schema and the user's own effect/measure
    vocabulary are still there: only the evidence base changed."""
    fake = stub(monkeypatch, {"residualSafetyViolation": False, "rationale": "no",
                              "safetyMeasureId": None, "coverage": "None"})
    asyncio.run(FmedaAiService().fill_rows([make_row()], EFFECTS, MEASURES,
                                           simulated=False))
    assert "circuit simulation observed" not in fake.prompt
    assert "LOCAL EFFECT" not in fake.prompt
    # the observed-value string itself (only ever injected via the dropped
    # block) must not leak through some other path either
    assert "pp out of band on i(D1)" not in fake.prompt
    assert "Loss of output" in fake.prompt
    assert "Window comparator" in fake.prompt
    assert '"residualSafetyViolation": true or false' in fake.prompt


def test_a_failed_call_is_still_unassessed_in_the_no_sim_path(monkeypatch):
    """simulated=False must not change what happens when the assistant can't
    be reached -- _mark_unassessed's semantics (violation True, coverage
    "None", source "unavailable") are identical regardless of evidence base."""
    async def boom(prompt, *, system=None, max_tokens=1024):
        raise RuntimeError("upstream unavailable")

    monkeypatch.setattr(ai_module, "complete_json", boom)
    row = asyncio.run(FmedaAiService().fill_rows(
        [make_row()], EFFECTS, MEASURES, simulated=False))[0]
    assert row.residual_safety_violation is True
    assert row.residual_coverage == "None"
    assert row.residual_source == "unavailable"
    assert "could not be assessed" in row.residual_rationale.lower()


def test_an_invalid_measure_id_is_still_discarded_in_the_no_sim_path(monkeypatch):
    """The measure-id validation (only choose from what the user supplied) is
    part of the identical contract, not something the sim/no-sim branch may
    relax."""
    stub(monkeypatch, {"residualSafetyViolation": True, "rationale": "r",
                       "safetyMeasureId": "sm_invented", "coverage": "Low"})
    row = asyncio.run(FmedaAiService().fill_rows(
        [make_row()], EFFECTS, MEASURES, simulated=False))[0]
    assert row.residual_safety_measure_id is None
    assert row.residual_safety_measure_name == ""
