# tests/test_coverage_reweight.py
import pytest

from app.services.coverage_service import reweight

COMPS = [{"name": "R1", "status": "computed", "breakdown": {"lambda_op": 10.0, "modes": [
            {"mode": "open_circuit", "percent": 40.0, "lambda_mode": 4.0},
            {"mode": "drift", "percent": 60.0, "lambda_mode": 6.0}]}},
         {"name": "D1", "status": "computed", "breakdown": {"lambda_op": 2.0, "modes": [
            {"mode": "no_display", "percent": 100.0, "lambda_mode": 2.0}]}}]
RUN = {"runs": [
          {"designator": "R1", "mode": "open_circuit", "pin": 1, "detected": True, "status": "ok", "lambdaMode": 0.0},
          {"designator": "R1", "mode": "open_circuit", "pin": 2, "detected": False, "status": "ok", "lambdaMode": 0.0},
          {"designator": "R1", "mode": "drift", "detected": False, "status": "ok", "lambdaMode": 0.0}],
       "excluded": [{"componentId": "d", "designator": "D1", "mode": "no_display", "lambdaMode": 0.0}],
       "totalLambda": 0.0, "detectedLambda": 0.0, "excludedLambda": 0.0}


def test_a_run_made_before_lambda_gets_coverage_once_lambda_exists():
    out = reweight(RUN, COMPS)
    assert out["totalLambda"] == pytest.approx(12.0)
    # open_circuit's two pin entries (no explicit pinCount) split its 4.0
    # lambda across the 2 distinct pins recorded for that mode; only pin 1
    # detected, so only its 2.0 share is credited (feature 11).
    assert out["detectedLambda"] == pytest.approx(2.0)
    assert out["excludedLambda"] == pytest.approx(2.0)
    assert out["coverage"] == pytest.approx(2.0 / 12.0)
    assert out["pendingModes"] == 0


def test_a_draft_component_counts_as_pending():
    comps = [{"name": "R1", "status": "draft", "breakdown": None}] + COMPS[1:]
    out = reweight(RUN, comps)
    assert out["pendingModes"] == 2 and out["detectedLambda"] == 0.0


def test_reweight_tolerates_a_deleted_component():
    out = reweight(RUN, COMPS[1:])
    assert out["pendingModes"] == 2 and out["totalLambda"] == pytest.approx(2.0)


def test_a_failed_fault_run_is_never_credited():
    run = {**RUN, "runs": [{**RUN["runs"][0], "status": "failed"}]}
    assert reweight(run, COMPS)["detectedLambda"] == 0.0


def test_a_computed_source_excluded_with_no_split_is_not_pending():
    # A computed V/I source (or any row with no modes to split) is recorded in
    # `excluded` with the "-" placeholder mode, so it never appears in the
    # lambda index. It has an answer -- no lambda to weight -- not an unknown
    # lambda, so it must not count as pending.
    comps = COMPS + [{"name": "V1", "status": "computed",
                       "breakdown": {"lambda_op": 1.0, "modes": []}}]
    run = {**RUN, "excluded": RUN["excluded"] + [
        {"componentId": "v", "designator": "V1", "mode": "-", "lambdaMode": 0.0}]}
    out = reweight(run, comps)
    assert out["pendingModes"] == 0


# ---- feature 11: each pin credited its share --------------------------------

def test_reweight_credits_each_detected_pin_its_share():
    run = {"runs": [
        {"designator": "XU1", "mode": "open_circuit", "pin": 0, "pinCount": 2, "status": "ok", "detected": True},
        {"designator": "XU1", "mode": "open_circuit", "pin": 1, "pinCount": 2, "status": "ok", "detected": False}],
        "excluded": []}
    comps = [{"name": "XU1", "status": "computed",
              "breakdown": {"modes": [{"mode": "open_circuit", "lambda_mode": 10.0}]}}]
    out = reweight(run, comps)
    assert out["detectedLambda"] == 5.0 and out["totalLambda"] == 10.0 and out["coverage"] == 0.5


def test_reweight_reads_a_run_stored_before_pins_were_recorded():
    """Older runs have no pin/pinCount: the pin comes from the label and the
    pin count from the distinct pins recorded for that mode."""
    run = {"runs": [
        {"designator": "XU1", "mode": "fixed_to_0", "label": "XU1:pin0_fixed_to_0", "status": "ok", "detected": True},
        {"designator": "XU1", "mode": "fixed_to_0", "label": "XU1:pin2_fixed_to_0", "status": "ok", "detected": False}],
        "excluded": []}
    comps = [{"name": "XU1", "status": "computed",
              "breakdown": {"modes": [{"mode": "fixed_to_0", "lambda_mode": 8.0}]}}]
    out = reweight(run, comps)
    assert out["detectedLambda"] == 4.0 and out["totalLambda"] == 8.0


def test_reweight_is_unchanged_for_part_level_modes():
    run = {"runs": [{"designator": "R1", "mode": "open_circuit", "label": "R1:open_circuit",
                     "status": "ok", "detected": True}], "excluded": []}
    comps = [{"name": "R1", "status": "computed",
              "breakdown": {"modes": [{"mode": "open_circuit", "lambda_mode": 3.0}]}}]
    assert reweight(run, comps)["detectedLambda"] == 3.0


def test_reweight_credits_an_excluded_pin_its_share_in_the_total_only():
    """An excluded pin entry (pin + pinCount) counts its share in the total
    denominator but never in the detected lambda -- it was never simulated."""
    run = {"runs": [
        {"designator": "XU1", "mode": "fixed_to_0", "pin": 0, "pinCount": 2, "status": "ok", "detected": True}],
        "excluded": [
        {"designator": "XU1", "mode": "fixed_to_0", "pin": 1, "pinCount": 2, "componentId": "c1"}]}
    comps = [{"name": "XU1", "status": "computed",
              "breakdown": {"modes": [{"mode": "fixed_to_0", "lambda_mode": 6.0}]}}]
    out = reweight(run, comps)
    assert out["detectedLambda"] == 3.0
    assert out["excludedLambda"] == 3.0
    assert out["totalLambda"] == 6.0
