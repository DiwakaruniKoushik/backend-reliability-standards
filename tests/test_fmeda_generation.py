# tests/test_fmeda_generation.py
"""Turning components, modes, effects and a simulation into form-sheet rows.

The row count is the assertion that matters most: cartesian means a mode that
is one row in the failure-mode table becomes N rows here, one per system
effect. Getting that wrong silently changes every metric downstream.
"""
from __future__ import annotations

from app.models.fmeda_sheet import FmedaRow
from app.services.fmeda_sheet_service import FmedaSheetService
from app.services.pin_targets import PinTarget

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


def test_generated_rows_carry_the_workflow_defaults_and_no_notes():
    """Generation asserts no safety judgement, but every row still starts with
    the user-editable workflow columns at their defaults -- "In Progress", no
    recommended action -- and the old free-text notes column is gone. The model
    defaults supply these; the generator does not touch them. dpfDetected is
    left 0.0 here: _apply_rates (in the route) computes it after the AI fills
    the residual verdict, so generation alone never sets it.
    """
    comps = [comp("c1", "R1", 10.0, [("open_circuit", 100.0, 10.0)])]
    row = FmedaSheetService().generate("doc1", comps, EFFECTS[:1], None).rows[0]
    assert row.status == "In Progress"
    assert row.recommended_action == ""
    assert row.dpf_detected == 0.0
    assert "notes" not in FmedaRow.model_fields


# ---- components with no computed mode split are IN the sheet, as placeholders
#
# A component only becomes real rows if it has a failure-mode breakdown. One
# that does not -- still a draft, or calculated but never split into modes --
# used to leave NO trace: fewer rows, and a `total` in every metric that quietly
# omitted that part's entire failure rate, so a 12-component netlist with 4
# uncomputed produced a sheet covering 8 that read BETTER than the real circuit.
# It is now emitted as one inert `incomplete` placeholder row per system effect
# (zero rate, "(not analysed)", no AI), so the part is visible and can be
# analysed -- while still being named in the warning as a gap, never coverage.

def _incomplete_rows(sheet):
    return [r for r in sheet.rows if r.incomplete]


def test_a_component_with_no_breakdown_becomes_an_incomplete_placeholder_row():
    """The draft case: no failure rate calculated at all. It still appears in
    the sheet, as an inert placeholder that carries no rate and never reads as
    assessed, plus a warning that names it."""
    comps = [
        comp("c1", "R1", 10.0, [("open_circuit", 100.0, 10.0)]),
        {"id": "c2", "name": "U7", "breakdown": None},   # draft, as stored
    ]
    sheet = FmedaSheetService().generate("doc1", comps, EFFECTS[:1], None)

    # one real row + one placeholder (1 effect), not the single row of before
    assert len(sheet.rows) == 2
    placeholder = next(r for r in sheet.rows if r.component_id == "c2")
    assert placeholder.incomplete is True
    assert placeholder.failure_rate_fm == 0.0
    assert placeholder.failure_mode_distribution == 0.0
    assert placeholder.component_failure_rate == 0.0   # a draft has no lambda
    assert placeholder.local_effect == ""
    assert "not analysed" in placeholder.failure_mode.lower()
    # never read as AI-decided -- the AI is deliberately not run on a placeholder
    assert placeholder.residual_source == "unavailable"
    # and it is still named as a gap, not silently dropped
    joined = " ".join(sheet.warnings)
    assert "U7" in joined, "the warning must name the component, not just count it"
    assert "1 of 2" in joined
    assert "covered" not in joined.lower(), "the warning must not read as coverage"


def test_a_component_calculated_with_an_empty_mode_split_carries_its_lambda():
    """Distinct from the draft case: this one HAS a failure rate, so its
    placeholder carries the component lambda (informational) even though the
    per-mode rate is still 0, and the warning says the SPLIT is what is missing,
    not the calculation."""
    comps = [
        comp("c1", "R1", 10.0, [("open_circuit", 100.0, 10.0)]),
        {"id": "c2", "name": "C9", "breakdown": {"lambda_op": 4.0, "modes": []}},
    ]
    sheet = FmedaSheetService().generate("doc1", comps, EFFECTS[:1], None)

    assert len(sheet.rows) == 2
    placeholder = next(r for r in sheet.rows if r.component_id == "c2")
    assert placeholder.incomplete is True
    assert placeholder.component_failure_rate == 4.0   # the known lambda_op
    assert placeholder.failure_rate_fm == 0.0          # no mode to apportion to
    joined = " ".join(sheet.warnings)
    assert "C9" in joined
    assert "failure mode" in joined.lower()


def test_the_two_reasons_are_reported_separately_and_both_get_placeholders():
    """Three components in, THREE rows out now (one real + two placeholders) --
    the reviewer's scenario, updated. A reviewer still has to tell which parts
    need calculating from which need recalculating, so the two reasons are not
    collapsed into one line."""
    comps = [
        comp("c1", "R1", 10.0, [("open_circuit", 100.0, 10.0)]),
        {"id": "c2", "name": "U7", "breakdown": {}},      # never calculated
        {"id": "c3", "name": "C9",                        # calculated, no split
         "breakdown": {"lambda_op": 4.0, "modes": []}},
    ]
    sheet = FmedaSheetService().generate("doc1", comps, EFFECTS[:1], None)

    assert len(sheet.rows) == 3
    assert len(_incomplete_rows(sheet)) == 2
    assert "2 of 3" in " ".join(sheet.warnings)
    draft_line = next(w for w in sheet.warnings if "U7" in w)
    split_line = next(w for w in sheet.warnings if "C9" in w)
    assert draft_line is not split_line, (
        "the not-calculated and no-mode-split cases carry different "
        "instructions and must not share a line")


def test_placeholder_rows_are_cartesian_over_effects_too():
    """An uncomputed component gets one placeholder PER system effect, exactly
    like a real mode, so the sheet stays uniform (one row per component x
    effect) and per-effect metrics see the component under every effect."""
    comps = [{"id": "c1", "name": "U7", "breakdown": None}]
    sheet = FmedaSheetService().generate("doc1", comps, EFFECTS, None)  # 2 effects
    assert len(sheet.rows) == 2
    assert {r.system_effect_id for r in sheet.rows} == {"se1", "se2"}
    assert all(r.incomplete for r in sheet.rows)
    assert [r.row_number for r in sheet.rows] == [1, 2]


def test_a_sheet_that_covers_every_component_carries_no_warnings():
    """The channel has to stay quiet when there is nothing wrong, or a real
    warning is just more noise above the table."""
    comps = [comp("c1", "R1", 10.0, [("open_circuit", 100.0, 10.0)]),
             comp("c2", "C1", 5.0, [("short_circuit", 100.0, 5.0)])]
    sheet = FmedaSheetService().generate("doc1", comps, EFFECTS[:1], None)
    assert len(sheet.rows) == 2
    assert sheet.warnings == []


def test_a_document_with_no_components_at_all_says_so():
    comps: list = []
    sheet = FmedaSheetService().generate("doc1", comps, EFFECTS[:1], None)
    assert sheet.rows == []
    assert any("component" in w.lower() for w in sheet.warnings)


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


def test_rows_accumulate_across_multiple_components_with_different_mode_counts():
    """Every other test in this file uses a single component, so none of them
    can tell a correct implementation from one that only reads
    components[0] or restarts row numbering at each component. Two
    components with DIFFERENT mode counts close both gaps at once: the
    total must be the sum of each component's own mode x effect product,
    and row numbers must run contiguously across the whole sheet, not
    restart per component.
    """
    comps = [
        comp("c1", "R1", 10.0, [("open_circuit", 60.0, 6.0),
                                 ("drift", 40.0, 4.0)]),
        comp("c2", "C1", 5.0, [("open_circuit", 50.0, 2.5),
                                ("drift", 30.0, 1.5),
                                ("short_circuit", 20.0, 1.0)]),
    ]
    sheet = FmedaSheetService().generate("doc1", comps, EFFECTS, None)
    # c1: 2 modes x 2 effects = 4 rows. c2: 3 modes x 2 effects = 6 rows.
    assert len(sheet.rows) == 4 + 6
    assert [r.row_number for r in sheet.rows] == list(range(1, 11))
    assert sum(1 for r in sheet.rows if r.component_id == "c1") == 4
    assert sum(1 for r in sheet.rows if r.component_id == "c2") == 6


def test_designator_matching_is_case_insensitive():
    """The netlist and the BOM disagree about case ("RB" vs "Rb"); the
    lookup normalises both sides to lower(). Losing that normalisation would
    make every row for a mismatched-case component silently read as not
    simulated even though a campaign ran and produced evidence.
    """
    comps = [comp("c1", "Rb", 10.0, [("open_circuit", 100.0, 10.0)])]
    run = {"id": "run1", "runs": [
        {"designator": "RB", "mode": "open_circuit", "status": "ok",
         "detected": True, "reasons": ["pp out of band on i(RB)"]},
    ]}
    row = FmedaSheetService().generate("doc1", comps, EFFECTS[:1], run).rows[0]
    assert row.simulated is True
    assert "pp out of band on i(RB)" in row.local_effect


def test_a_failed_simulation_is_not_confused_with_never_attempted():
    """A fault the campaign tried and that errored is an open risk -- nobody
    has verified its effect -- not an accepted structural limitation. The
    two must not render as the same text: collapsing them would let a
    safety reviewer read "not simulated" for a fault that actually broke
    the tooling.
    """
    comps = [comp("c1", "D1", 20.0, [("open_circuit", 100.0, 20.0)])]
    run = {"id": "run1", "runs": [
        {"designator": "D1", "mode": "open_circuit", "status": "failed",
         "error": "convergence failure at t=1.2ms"},
    ]}
    row = FmedaSheetService().generate("doc1", comps, EFFECTS[:1], run).rows[0]
    assert row.simulated is False
    assert "convergence failure at t=1.2ms" in row.local_effect
    assert "not simulated" not in row.local_effect.lower()


def test_a_stored_failed_run_shows_its_own_error():
    """A campaign stores a failed run's error in `reasons` (FaultRunResult has
    no `error` field), so the text must read it from there rather than fall
    back to the bare status word."""
    comps = [comp("c1", "D1", 20.0, [("open_circuit", 100.0, 20.0)])]
    run = {"id": "run1", "runs": [
        {"designator": "D1", "mode": "open_circuit", "status": "failed",
         "reasons": ["timestep too small at t=0.4ms"]},
    ]}
    row = FmedaSheetService().generate("doc1", comps, EFFECTS[:1], run).rows[0]
    assert "timestep too small at t=0.4ms" in row.local_effect


# ---- one mode, several pins -------------------------------------------------
# The plan expands an IC's stuck-at and open-circuit modes to one fault per
# pin (fault_plan_service._expand). The campaign's own coverage credits the
# mode as detected if ANY pin is (FaultSimulationService._tally); the sheet
# must read the same verdict, whatever order the pins' runs are stored in.

def _pin_run(pin, *, status="ok", detected=False, reasons=()):
    return {"designator": "XU1", "mode": "fixed_to_0",
            "label": f"XU1:pin{pin}_fixed_to_0", "status": status,
            "detected": detected, "reasons": list(reasons)}


def _ic_row(runs):
    comps = [comp("c1", "XU1", 10.0, [("fixed_to_0", 50.0, 5.0)])]
    run = {"id": "run1", "runs": runs}
    return FmedaSheetService().generate("doc1", comps, EFFECTS[:1], run).rows[0]


def test_a_per_pin_mode_is_detected_when_any_pin_is():
    """Pin 0 detected, pin 2 did not. The sheet used to keep only the LAST
    pin's run and read "not detected" for a mode the coverage counted."""
    row = _ic_row([_pin_run(0, detected=True, reasons=["dc out of band on v(a)"]),
                   _pin_run(2)])
    assert row.simulated is True
    assert row.simulation_detected is True
    assert "detected on pin 0: dc out of band on v(a)" in row.local_effect
    assert "not detected on pin 2" in row.local_effect


def test_a_per_pin_mode_detected_on_no_pin_says_which_pins_were_tried():
    row = _ic_row([_pin_run(0), _pin_run(2)])
    assert row.simulated is True
    assert row.simulation_detected is False
    assert "not detected on pins 0, 2" in row.local_effect


def test_a_failed_pin_does_not_hide_a_detection_on_another():
    row = _ic_row([_pin_run(0, detected=True, reasons=["pp out of band on v(a)"]),
                   _pin_run(2, status="failed", reasons=["convergence failure"])])
    assert row.simulated is True
    assert row.simulation_detected is True
    assert "no result on pin 2: convergence failure" in row.local_effect


def test_a_per_pin_mode_with_every_pin_failed_is_an_attempt_not_a_verdict():
    row = _ic_row([_pin_run(0, status="failed", reasons=["convergence failure"]),
                   _pin_run(2, status="failed", reasons=["timestep too small"])])
    assert row.simulated is False
    assert row.simulation_detected is None
    assert "simulation attempted but produced no result" in row.local_effect
    assert "pin 0: convergence failure" in row.local_effect


# ---- feature 11: one FMEDA row per IC pin, and the drift wording (task B3) --

def test_an_ic_mode_gets_one_row_per_pin_with_its_share():
    comps = [comp("c1", "XU1", 10.0, [("fixed_to_0", 50.0, 5.0)])]
    pins = {("xu1", "fixed_to_0"): [PinTarget(0, "N7"), PinTarget(2, "N3")]}
    rows = FmedaSheetService().generate("d", comps, EFFECTS[:1], None, pin_sets=pins).rows
    assert [(r.pin, r.pin_net) for r in rows] == [(0, "N7"), (2, "N3")]
    assert all(r.failure_mode == "fixed_to_0" for r in rows)
    assert [r.failure_mode_distribution for r in rows] == [25.0, 25.0]
    assert sum(r.failure_rate_fm for r in rows) == 5.0


def test_each_pin_row_takes_its_own_pins_verdict():
    comps = [comp("c1", "XU1", 10.0, [("fixed_to_0", 50.0, 5.0)])]
    pins = {("xu1", "fixed_to_0"): [PinTarget(0, "N7"), PinTarget(2, "N3")]}
    run = {"runs": [
        {"designator": "XU1", "mode": "fixed_to_0", "pin": 0, "label": "XU1:pin0_fixed_to_0",
         "status": "ok", "detected": True, "reasons": ["dc out of band on v(a)"]},
        {"designator": "XU1", "mode": "fixed_to_0", "label": "XU1:pin2_fixed_to_0",   # older run: no pin field
         "status": "ok", "detected": False, "reasons": []}]}
    rows = FmedaSheetService().generate("d", comps, EFFECTS[:1], run, pin_sets=pins).rows
    assert [(r.pin, r.simulation_detected) for r in rows] == [(0, True), (2, False)]
    assert rows[0].local_effect == "dc out of band on v(a)"


def test_a_pre_per_pin_open_circuit_run_fills_pin_0_and_leaves_other_pins_unsimulated():
    # Spec D12: a run stored before per-pin expansion (66461ec) carries no
    # `pin` field and no `:pin(\d+)_` in its label -- it ran on pin 0 only.
    # Pin 0's row reads that run's verdict; every other pin still reads
    # "not simulated", since the campaign never touched it.
    comps = [comp("c1", "XU1", 10.0, [("open_circuit", 90.0, 9.0)])]
    pins = {("xu1", "open_circuit"): [PinTarget(0, "vcc"), PinTarget(1, "0")]}
    run = {"runs": [{"designator": "XU1", "mode": "open_circuit", "label": "XU1:open_circuit",
                     "status": "ok", "detected": True, "reasons": ["x"]}]}      # pre-66461ec run
    rows = FmedaSheetService().generate("d", comps, EFFECTS[:1], run, pin_sets=pins).rows
    pin0_rows = [r for r in rows if r.pin == 0]
    pin1_rows = [r for r in rows if r.pin == 1]
    assert pin0_rows and pin1_rows
    assert all(r.simulated is True and r.local_effect == "x" for r in pin0_rows)
    assert all(r.simulated is False and "not simulated" in r.local_effect.lower()
               for r in pin1_rows)


def test_the_quantity_multiplies_each_pin_row():
    c = comp("c1", "XU1", 10.0, [("fixed_to_0", 50.0, 5.0)]); c["quantity"] = 2
    pins = {("xu1", "fixed_to_0"): [PinTarget(0, "a"), PinTarget(1, "b")]}
    rows = FmedaSheetService().generate("d", [c], EFFECTS[:1], None, pin_sets=pins).rows
    assert [r.failure_rate_fm for r in rows] == [5.0, 5.0]


def test_a_drift_row_names_the_drift_size_it_was_simulated_at():
    comps = [comp("c1", "R1", 10.0, [("drift", 40.0, 4.0)])]
    run = {"runs": [{"designator": "R1", "mode": "drift", "label": "R1:drift[pct=-20]",
                     "status": "ok", "detected": True, "reasons": ["dc out of band on v(out)"]}]}
    row = FmedaSheetService().generate("d", comps, EFFECTS[:1], run).rows[0]
    assert row.local_effect == "at -20% drift: dc out of band on v(out)"


def test_a_drift_rows_pct_parses_even_in_exponent_notation():
    # Minor 7: Python's `{v:g}` formats a small-magnitude pct in exponent
    # notation ("1e-05", not "0.00001"); the label parser must still read it,
    # rather than silently reading as no pct at all.
    comps = [comp("c1", "R1", 10.0, [("drift", 40.0, 4.0)])]
    run = {"runs": [{"designator": "R1", "mode": "drift", "label": "R1:drift[pct=1e-05]",
                     "status": "ok", "detected": True, "reasons": ["dc out of band on v(out)"]}]}
    row = FmedaSheetService().generate("d", comps, EFFECTS[:1], run).rows[0]
    assert row.local_effect == "at +1e-05% drift: dc out of band on v(out)"
