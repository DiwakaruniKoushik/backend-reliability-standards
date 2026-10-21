# tests/test_iec61508_ai.py
"""Feature 19 -- the AI fill on an IEC 61508 document.

Claude is stubbed, as in tests/test_fmeda_ai.py. What is under test: the 61508
prompt carries the IEC 61508-4 definitions and no automotive wording, each
failure class is parsed into failureClass and the residual fields, a measure
and DC are only kept on a dangerous row with a known measure, every "no
answer" is unassessed dangerous with DC None, and the ISO 26262 prompt is
byte-for-byte what it was before the feature.
"""
from __future__ import annotations

import asyncio
import hashlib

import app.services.fmeda_ai_service as ai_module
from app.models.fmeda_sheet import FmedaRow
from app.services.fmeda_ai_service import FmedaAiService

EFFECTS = [{"id": "se1", "title": "Loss of trip", "description": ""}]
MEASURES = [{"id": "sm1", "name": "Window comparator", "description": "ADC range"}]


def make_row(**kw) -> FmedaRow:
    base = dict(
        id="r1", rowNumber=1, componentId="c1", componentName="D1",
        componentFailureRate=20.0, failureMode="open_circuit",
        failureModeDistribution=100.0, failureRateFm=20.0,
        localEffect="pp out of band on i(D1): 2.1e-10 -> 1.5e-15",
        simulated=True, simulationDetected=True,
        systemEffectId="se1", systemEffectTitle="Loss of trip",
    )
    base.update(kw)
    return FmedaRow(**base)


def stub(monkeypatch, payload):
    async def fake(prompt, *, system=None, max_tokens=1024):
        fake.prompt = prompt
        fake.system = system
        if isinstance(payload, Exception):
            raise payload
        return payload

    monkeypatch.setattr(ai_module, "complete_json", fake)
    return fake


def fill(row, standard="IEC61508", simulated=True):
    return asyncio.run(FmedaAiService().fill_rows(
        [row], EFFECTS, MEASURES, simulated=simulated, standard=standard))[0]


# ------------------------------------------------------------------ prompt --

def test_61508_prompt_has_the_61508_wording_and_no_iso_26262(monkeypatch):
    fake = stub(monkeypatch, {"failureClass": "safe", "rationale": "r",
                              "safetyMeasureId": None, "coverage": "None"})
    fill(make_row())
    text = fake.system + "\n" + fake.prompt
    assert "under IEC 61508" in fake.system
    assert "IEC 61508-4" in fake.prompt
    assert '"failureClass": "safe" | "dangerous" | "noEffect"' in fake.prompt
    # The three definitions, and the no-effect warning that keeps the SFF honest.
    assert "failed state" in fake.prompt and "on demand" in fake.prompt
    assert "spurious trip" in fake.prompt and "safe state" in fake.prompt
    assert 'Do NOT call such a failure "safe"' in fake.prompt
    for wording in ("ISO 26262", "automotive", "ASIL", "residualSafetyViolation"):
        assert wording not in text
    # The simulated variant shows the observed local effect.
    assert "LOCAL EFFECT" in fake.prompt


def test_61508_standards_only_prompt_drops_the_local_effect(monkeypatch):
    fake = stub(monkeypatch, {"failureClass": "safe", "rationale": "r",
                              "safetyMeasureId": None, "coverage": "None"})
    fill(make_row(), simulated=False)
    assert "WITHOUT circuit simulation" in fake.prompt
    assert "LOCAL EFFECT" not in fake.prompt
    assert "pp out of band" not in fake.prompt
    assert "IEC 61508-4" in fake.prompt


#: sha256 of system prompt + task prompt for _GOLDEN_ROW under the ISO 26262
#: path, taken from the code as it was before feature 19. Any change to the
#: 26262 wording, even whitespace, fails here.
_GOLDEN_SIMULATED = "d0369a508824e69c8138c5e7aa142f751e2623e58b67d4a7c26a0f574f352bd2"
_GOLDEN_STANDARDS = "d9d1ba7b6cefd5b18e7b1ab966817f6d72d9438642b8ca0b9073db7d01166074"


def _golden_row() -> FmedaRow:
    return make_row(localEffect="pp out of band", systemEffectTitle="Loss of output",
                    modeDescription="desc")


def test_iso26262_prompt_is_byte_for_byte_unchanged(monkeypatch):
    payload = {"residualSafetyViolation": True, "rationale": "r",
               "safetyMeasureId": "sm1", "coverage": "High"}
    for simulated, golden in ((True, _GOLDEN_SIMULATED), (False, _GOLDEN_STANDARDS)):
        fake = stub(monkeypatch, payload)
        # Both the default and the explicit ISO26262 argument take this path.
        for kwargs in ({}, {"standard": "ISO26262"}):
            asyncio.run(FmedaAiService().fill_rows(
                [_golden_row()], EFFECTS, MEASURES, simulated=simulated, **kwargs))
            digest = hashlib.sha256((fake.system + fake.prompt).encode()).hexdigest()
            assert digest == golden


def test_iso26262_path_never_writes_failure_class(monkeypatch):
    stub(monkeypatch, {"residualSafetyViolation": False, "rationale": "r",
                       "safetyMeasureId": None, "coverage": "None",
                       "failureClass": "safe"})
    r = fill(make_row(), standard="ISO26262")
    assert r.failure_class is None
    assert r.residual_safety_violation is False


# ----------------------------------------------------------------- parsing --

def test_dangerous_row_keeps_the_measure_and_dc(monkeypatch):
    stub(monkeypatch, {"failureClass": "dangerous",
                       "rationale": "  An open diode removes the trip path. ",
                       "safetyMeasureId": "sm1", "coverage": "High"})
    r = fill(make_row())
    assert r.failure_class == "dangerous"
    assert r.residual_safety_violation is True
    assert r.residual_rationale == "An open diode removes the trip path."
    assert r.residual_safety_measure_id == "sm1"
    assert r.residual_safety_measure_name == "Window comparator"
    assert r.residual_coverage == "High"
    assert r.residual_source == "ai"


def test_safe_row_drops_the_measure_and_dc(monkeypatch):
    """A safe failure needs no diagnostic: a measure or band in the reply is
    discarded, not stored."""
    stub(monkeypatch, {"failureClass": "safe", "rationale": "Trips the output.",
                       "safetyMeasureId": "sm1", "coverage": "High"})
    r = fill(make_row())
    assert r.failure_class == "safe"
    assert r.residual_safety_violation is False
    assert r.residual_safety_measure_id is None
    assert r.residual_safety_measure_name == ""
    assert r.residual_coverage == "None"
    assert r.residual_source == "ai"


def test_no_effect_row_drops_the_measure_and_dc(monkeypatch):
    stub(monkeypatch, {"failureClass": "noEffect", "rationale": "Not in the path.",
                       "safetyMeasureId": "sm1", "coverage": "Medium"})
    r = fill(make_row())
    assert r.failure_class == "noEffect"
    assert r.residual_safety_violation is False
    assert r.residual_safety_measure_id is None
    assert r.residual_coverage == "None"
    assert r.residual_source == "ai"


def test_unknown_measure_is_dropped_and_claims_no_dc(monkeypatch):
    """An invented measure id is dropped, and with it the band: DC without a
    real diagnostic behind it would move rate from lambda_DU to lambda_DD."""
    stub(monkeypatch, {"failureClass": "dangerous", "rationale": "r",
                       "safetyMeasureId": "sm_invented", "coverage": "High"})
    r = fill(make_row())
    assert r.failure_class == "dangerous"
    assert r.residual_safety_measure_id is None
    assert r.residual_safety_measure_name == ""
    assert r.residual_coverage == "None"
    assert r.residual_source == "ai"


def test_unknown_coverage_becomes_none(monkeypatch):
    stub(monkeypatch, {"failureClass": "dangerous", "rationale": "r",
                       "safetyMeasureId": "sm1", "coverage": "Very high"})
    r = fill(make_row())
    assert r.residual_safety_measure_id == "sm1"
    assert r.residual_coverage == "None"


# -------------------------------------------------------------- unassessed --

def _assert_unassessed(r: FmedaRow) -> None:
    assert r.failure_class == "dangerous"
    assert r.residual_safety_violation is True
    assert r.residual_coverage == "None"
    assert r.residual_safety_measure_id is None
    assert r.residual_safety_measure_name == ""
    assert r.residual_source == "unavailable"
    assert "Review it by hand" in r.residual_rationale


def test_invalid_class_is_unassessed_dangerous(monkeypatch):
    for bad in ("Safe", "SAFE", "no effect", "", None, True, 1):
        stub(monkeypatch, {"failureClass": bad, "rationale": "r",
                           "safetyMeasureId": "sm1", "coverage": "High"})
        _assert_unassessed(fill(make_row()))


def test_missing_class_is_unassessed_dangerous(monkeypatch):
    stub(monkeypatch, {"rationale": "chatty answer", "safetyMeasureId": "sm1",
                       "coverage": "High"})
    _assert_unassessed(fill(make_row()))


def test_failed_call_is_unassessed_dangerous(monkeypatch):
    stub(monkeypatch, RuntimeError("provider down"))
    r = fill(make_row())
    _assert_unassessed(r)
    assert "unavailable" in r.residual_rationale


def test_non_dict_reply_is_unassessed_dangerous(monkeypatch):
    stub(monkeypatch, ["dangerous"])
    _assert_unassessed(fill(make_row()))


def test_ai_cannot_touch_latent_or_computed_columns(monkeypatch):
    stub(monkeypatch, {"failureClass": "dangerous", "rationale": "r",
                       "safetyMeasureId": "sm1", "coverage": "High",
                       "lambdaDU": 999.0, "lambdaS": 1.0, "sffExcludedBy": "x",
                       "latentSafetyViolation": True, "status": "Completed"})
    r = fill(make_row())
    assert r.lambda_du is None and r.lambda_s is None and r.lambda_dd is None
    assert r.sff_excluded_by is None
    assert r.latent_safety_violation is False
    assert r.status == "In Progress"
