# tests/test_reqif_export.py
"""Feature 4, Part B -- the FM->SM ReqIF export builder
(app/services/reqif_export.py).

Pure: build_reqif() returns bytes from assembled rows + measures, so these run
with no app and no database. Round-trips the output through the `reqif` library
(the same library the import path uses) and asserts the object/relation counts,
the dedup, deleted-measure tolerance, and byte-stability.
"""
from __future__ import annotations

import pytest

from app.models.fmeda_sheet import FmedaRow
from app.services.reqif_export import _guid, build_reqif

reqif = pytest.importorskip("reqif")
from reqif.parser import ReqIFParser  # noqa: E402


def _row(**over) -> FmedaRow:
    base = dict(
        id="r1", rowNumber=1, componentId="c1", componentName="R1",
        componentFailureRate=10.0, failureMode="Open",
        failureModeDistribution=50.0, failureRateFm=5.0,
        systemEffectId="se1", systemEffectTitle="x",
    )
    base.update(over)
    return FmedaRow(**base)


def _parse(xml: bytes):
    bundle = ReqIFParser.parse_from_string(xml.decode("utf-8"))
    return bundle


def test_round_trips_with_no_exceptions():
    rows = [_row(residualSafetyMeasureId="sm_a",
                 residualSafetyMeasureName="Window comparator")]
    sms = [{"id": "sm_a", "name": "Window comparator", "description": "range check"}]
    bundle = _parse(build_reqif(rows, sms))
    assert bundle.exceptions == []
    content = bundle.core_content.req_if_content
    # 1 failure mode + 1 measure = 2 objects; 1 mitigatedBy relation.
    assert len(content.spec_objects) == 2
    assert len(content.spec_relations) == 1
    assert len(content.specifications) == 1


def test_failure_modes_deduped_by_component_and_mode():
    # Two rows, same component + mode -> ONE failure-mode object; two distinct
    # measures -> two measure objects; two relations.
    rows = [
        _row(id="r1", residualSafetyMeasureId="sm_a", residualSafetyMeasureName="A"),
        _row(id="r2", latentSafetyMeasureId="sm_b", latentSafetyMeasureName="B"),
    ]
    sms = [{"id": "sm_a", "name": "A", "description": ""},
           {"id": "sm_b", "name": "B", "description": ""}]
    content = _parse(build_reqif(rows, sms)).core_content.req_if_content
    assert len(content.spec_objects) == 3      # 1 FM + 2 SM
    assert len(content.spec_relations) == 2


def test_tolerates_deleted_measure_via_stored_name():
    # The measure id is not in the effects list (deleted); the link survives via
    # the name frozen on the row rather than crashing or dropping silently.
    rows = [_row(residualSafetyMeasureId="sm_gone",
                 residualSafetyMeasureName="Stale name")]
    bundle = _parse(build_reqif(rows, []))
    assert bundle.exceptions == []
    content = bundle.core_content.req_if_content
    assert len(content.spec_objects) == 2      # FM + the recovered SM
    assert len(content.spec_relations) == 1


def test_link_with_no_measure_and_no_name_is_skipped():
    rows = [_row(residualSafetyMeasureId="sm_x", residualSafetyMeasureName="")]
    content = _parse(build_reqif(rows, [])).core_content.req_if_content
    assert len(content.spec_objects) == 1      # only the FM
    assert len(content.spec_relations) == 0


def test_two_pins_of_one_mode_get_two_failure_mode_objects():
    # Two pin rows of the SAME component + mode (feature 11) must not dedupe
    # into one Failure Mode object -- they are different pins of the part.
    rows = [_row(id="r1", pin=0, pinNet="N7"),
            _row(id="r2", pin=2, pinNet="N3")]
    content = _parse(build_reqif(rows, [])).core_content.req_if_content
    assert len(content.spec_objects) == 2      # two distinct FM objects


def test_a_part_level_failure_modes_identifier_is_unchanged_by_pin_rows():
    # A part-level row (row.pin is None) must hash the SAME string it did
    # before feature 11 -- "component\x1fmode", with no trailing separator for
    # an absent pin -- so every existing export's failure-mode IDENTIFIERs
    # stay stable. (Important 2 in the final-fix review.)
    rows = [_row(id="r1", componentName="R1", failureMode="open_circuit")]
    content = _parse(build_reqif(rows, [])).core_content.req_if_content
    assert len(content.spec_objects) == 1       # only the part-level FM
    expected_id = _guid("fm", "R1", "open_circuit")
    assert content.spec_objects[0].identifier == expected_id


def test_output_is_byte_stable():
    rows = [_row(residualSafetyMeasureId="sm_a", residualSafetyMeasureName="A")]
    sms = [{"id": "sm_a", "name": "A", "description": ""}]
    assert build_reqif(rows, sms) == build_reqif(rows, sms)
