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
    assert out["detectedLambda"] == pytest.approx(4.0)       # open circuit credited once
    assert out["excludedLambda"] == pytest.approx(2.0)
    assert out["coverage"] == pytest.approx(4.0 / 12.0)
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
