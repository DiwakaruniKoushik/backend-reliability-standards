# tests/test_fmeda_generation.py
"""Turning components, modes, effects and a simulation into form-sheet rows.

The row count is the assertion that matters most: cartesian means a mode that
is one row in the failure-mode table becomes N rows here, one per system
effect. Getting that wrong silently changes every metric downstream.
"""
from __future__ import annotations

from app.services.fmeda_sheet_service import FmedaSheetService

EFFECTS = [
    {"id": "se1", "title": "Loss of output", "description": ""},
    {"id": "se2", "title": "Unintended output", "description": ""},
]


def comp(cid, name, lam, modes):
    """A component row shaped as ReliabilityComponentRepo returns it.

    lambda_op lives INSIDE breakdown, not on the component root -- verified
    against a real stored document. Reading it from the root silently yields
    0.0 for every row and every failure rate in the sheet comes out zero.
    """
    return {
        "id": cid, "name": name,
        "breakdown": {
            "lambda_op": lam,
            "modes": [{"mode": m, "label": m, "percent": p, "lambda_mode": lm}
                      for m, p, lm in modes],
        },
    }


def test_rows_are_the_cartesian_product_of_modes_and_effects():
    comps = [comp("c1", "R1", 10.0, [("open_circuit", 60.0, 6.0),
                                     ("drift", 40.0, 4.0)])]
    sheet = FmedaSheetService().generate("doc1", comps, EFFECTS, None)
    assert len(sheet.rows) == 2 * 2
    pairs = {(r.failure_mode, r.system_effect_id) for r in sheet.rows}
    assert pairs == {("open_circuit", "se1"), ("open_circuit", "se2"),
                     ("drift", "se1"), ("drift", "se2")}


def test_lambda_and_alpha_carry_through_untouched():
    comps = [comp("c1", "R1", 10.0, [("open_circuit", 60.0, 6.0)])]
    row = FmedaSheetService().generate("doc1", comps, EFFECTS[:1], None).rows[0]
    assert row.component_failure_rate == 10.0
    assert row.failure_mode_distribution == 60.0
    assert row.failure_rate_fm == 6.0


def test_a_mode_the_simulation_exercised_carries_what_was_observed():
    comps = [comp("c1", "D1", 20.0, [("open_circuit", 100.0, 20.0)])]
    run = {"id": "run1", "runs": [
        {"designator": "D1", "mode": "open_circuit", "status": "ok",
         "detected": True,
         "reasons": ["pp out of band on i(D1): 2.134e-10 -> 1.465e-15"]},
    ]}
    row = FmedaSheetService().generate("doc1", comps, EFFECTS[:1], run).rows[0]
    assert row.simulated is True
    assert row.simulation_detected is True
    assert "pp out of band on i(D1)" in row.local_effect


def test_a_mode_with_no_circuit_representation_still_gets_rows():
    """The sheet must account for 100% of the failure rate. A mode that cannot
    be simulated still carries lambda, and omitting it would inflate SPFM."""
    comps = [comp("c1", "D1", 20.0, [("optical_coupling_or_fibre", 100.0, 20.0)])]
    sheet = FmedaSheetService().generate("doc1", comps, EFFECTS[:1], None)
    row = sheet.rows[0]
    assert len(sheet.rows) == 1
    assert row.simulated is False
    assert row.simulation_detected is None
    assert "not simulated" in row.local_effect.lower()


def test_an_unassessed_row_keeps_its_failure_rate_rather_than_reading_as_safe():
    """Generation states facts, but "no judgement yet" must not look like
    "judged safe".

    residualSafetyViolation defaults to TRUE, matching the sibling service's
    "needs evaluation" default. That is deliberately the pessimistic direction:
    row_failure_rates gates on this flag, so False would report zero residual
    and zero latent for a row nobody has looked at -- an ungenerated sheet would
    show a perfect SPFM. The rationale stays empty, which is what marks the row
    as unassessed.
    """
    comps = [comp("c1", "R1", 10.0, [("open_circuit", 100.0, 10.0)])]
    row = FmedaSheetService().generate("doc1", comps, EFFECTS[:1], None).rows[0]
    assert row.residual_safety_violation is True
    assert row.residual_rationale == ""
    assert row.residual_source == "ai"      # not yet run; the AI overwrites it


def test_no_system_effects_yields_no_rows_and_says_why():
    comps = [comp("c1", "R1", 10.0, [("open_circuit", 100.0, 10.0)])]
    sheet = FmedaSheetService().generate("doc1", comps, [], None)
    assert sheet.rows == []
    assert any("system effect" in w.lower() for w in sheet.warnings)


def test_row_numbers_are_contiguous_from_one():
    comps = [comp("c1", "R1", 10.0, [("open_circuit", 50.0, 5.0),
                                     ("drift", 50.0, 5.0)])]
    sheet = FmedaSheetService().generate("doc1", comps, EFFECTS, None)
    assert [r.row_number for r in sheet.rows] == [1, 2, 3, 4]
