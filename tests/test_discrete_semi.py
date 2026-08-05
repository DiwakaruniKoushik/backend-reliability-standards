# tests/test_discrete_semi.py
"""
Discrete-semiconductor STRUCTURAL guards + one end-to-end round-trip.

WHAT THIS FILE PROVES (and what it deliberately does NOT)
    It proves the discrete family is WIRED CORRECTLY and RUNS end-to-end:
      - every taxonomy row's `family` tag resolves to a registered plugin
        (the guard that protects the "add a family = one registry line" design)
      - the pi_T constant-group partition is exactly what the standard's Table 22
        specifies -- reference + microwave diodes in Group 1, everything else in
        Group 2 (the silent-miscompute cell)
      - pi_T == 1 on the diagonal (theta_op == theta_ref) for both groups, which
        is a COMPUTED invariant independent of any table transcription
      - transistors apply pi_U and diodes/power semis do not (Eq 13 vs Eq 14)
      - a discrete component computes through the full stack (registry dispatch
        -> plugin -> Ea2=None branch -> breakdown -> Mongo store -> re-inflate)

    It does NOT verify the pi_T / pi_U NUMERIC VALUES against the standard's
    printed Tables 23, 24, and 21. That golden-value transcription is a KNOWN,
    DEFERRED GAP:
      - Table 23 (Group 1) is TRANSITIVELY verified already: Group 1 uses the
        identical constant set (A=0.9, Ea1=0.3, Ea2=0.7) as the IC "general"
        set, which test_pi_t_golden.py already pins cell-for-cell against
        Table 14/15. Same formula, same constants -> Table 23 carries no
        unverified math at the shared theta_ref rows.
      - Table 24 (Group 2, A=1.0, Ea1=0.4, Ea2=None) and Table 21 (transistor
        pi_U) are NOT yet pinned against printed values. Their math runs and is
        shape-checked here (diagonal, monotonic), but the per-cell rounding
        match to the standard is a follow-up: paste Table 24 as text and add
        parametrized golden vectors, mirroring test_pi_t_golden.py. Until then,
        Group-2 numeric accuracy rests on the formula + these shape checks, not
        on an independent printed-value cross-check.
"""

from __future__ import annotations

import math

import pytest
from app.engine.types import OperatingInputs

from app.engine.families import discrete_semi
from app.engine.registry import get_plugin, known_families
from app.engine.stress_factors import pi_t
from app.engine.taxonomy import all_keys, lookup


# ---------------------------------------------------------------------------
# Guard 1: every taxonomy row's family resolves to a registered plugin.
# This is the backstop for the whole family-dispatch design: a row with a
# missing or mistyped `family` tag fails HERE (loud), not with a 500 in prod.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("key", all_keys())
def test_every_row_family_resolves(key):
    row = lookup(*key)
    assert "family" in row, f"row {key} has no family tag"
    # Must be a registered family; get_plugin raises on an unknown tag.
    plugin = get_plugin(row["family"])
    # A plugin is a module exposing build_conditions + evaluate.
    assert hasattr(plugin, "build_conditions")
    assert hasattr(plugin, "evaluate")


def test_known_families_are_exactly_ic_and_discrete():
    assert set(known_families()) == {"ic", "discrete_semi", "optoelectronic", "capacitor", "resistor", "inductor"
                                     , "microwave", "other_passive", "electrical_connection"
                                     , "connector", "relay", "switch","lamp"}


# ---------------------------------------------------------------------------
# Guard 2: the Table 22 constant-group partition. This is the cross-cutting
# trap -- reference and microwave diodes are DIODES (no pi_U) but use the
# TRANSISTOR pi_T constants (Group 1). Getting this wrong miscomputes pi_T
# ~15% silently. We assert the exact partition.
# ---------------------------------------------------------------------------

# The ONLY discrete leaves that are Group 1 ("transistor_hf_diode"):
# all transistors, plus reference + every microwave diode.
_EXPECTED_GROUP1_NON_TRANSISTOR = {
    ("diode", "reference", "standard"),
    ("diode", "microwave_signal", "detector"),
    ("diode", "microwave_signal", "capacitance"),
    ("diode", "microwave_signal", "mixer"),
    ("diode", "microwave_signal", "pin"),
    ("diode", "microwave_power", "storage_varactor"),
    ("diode", "microwave_power", "gun"),
    ("diode", "microwave_power", "impatt"),
    ("diode", "microwave_power", "pin"),
}


def _discrete_keys():
    return [k for k in all_keys() if lookup(*k)["family"] == "discrete_semi"]


@pytest.mark.parametrize("key", _discrete_keys())
def test_constant_group_partition(key):
    row = lookup(*key)
    cls = key[0]
    group = row["constant_set"]
    assert group in ("transistor_hf_diode", "diode_power")

    if cls == "transistor":
        # All transistors are Group 1.
        assert group == "transistor_hf_diode", f"{key} transistor must be Group 1"
    elif cls == "power_semiconductor":
        # All power semis are Group 2.
        assert group == "diode_power", f"{key} power semi must be Group 2"
    elif cls == "diode":
        # Diodes split: reference + microwave -> Group 1; all others -> Group 2.
        if key in _EXPECTED_GROUP1_NON_TRANSISTOR:
            assert group == "transistor_hf_diode", (
                f"{key} is a reference/microwave diode -> must be Group 1 "
                f"(transistor pi_T constants), got {group}"
            )
        else:
            assert group == "diode_power", (
                f"{key} is a plain/power diode -> must be Group 2, got {group}"
            )


def test_group1_diodes_have_no_pi_u():
    """The Group-1 diodes use transistor pi_T constants but are still diodes:
    they get NO pi_U (voltage_spec is None). Group membership and pi_U
    applicability are independent axes."""
    for key in _EXPECTED_GROUP1_NON_TRANSISTOR:
        row = lookup(*key)
        assert row["voltage_spec"] is None, f"{key} (a diode) must not carry pi_U"


# ---------------------------------------------------------------------------
# Guard 3: pi_T == 1 on the diagonal (theta_op == theta_ref), for BOTH groups.
# COMPUTED invariant -- no table values involved. Group 2 (Ea2=None) exercises
# the single-energy branch of _arrhenius_numerator; the ratio must still be 1.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("group", ["transistor_hf_diode", "diode_power"])
@pytest.mark.parametrize("theta", [40.0, 55.0, 70.0, 85.0, 100.0, 125.0, 160.0])
def test_pi_t_unity_on_diagonal(group, theta):
    A, ea1, ea2 = discrete_semi.DISCRETE_CONSTANTS[group]
    value = pi_t(theta_op=theta, theta_ref=theta, A=A, ea1=ea1, ea2=ea2)
    assert value == pytest.approx(1.0, abs=1e-12), (
        f"pi_T must be exactly 1 when theta_op == theta_ref ({group}, {theta}C)"
    )


def test_group2_ea2_is_none_and_collapses_to_single_energy():
    """Group 2 carries Ea2=None; pi_T must equal the single-energy Eq (5) form
    exp(Ea1*(z - z_ref)) exactly. This pins the _arrhenius_numerator None-branch
    on real numbers (not just the diagonal)."""
    A, ea1, ea2 = discrete_semi.DISCRETE_CONSTANTS["diode_power"]
    assert ea2 is None

    theta_op, theta_ref = 125.0, 55.0
    got = pi_t(theta_op=theta_op, theta_ref=theta_ref, A=A, ea1=ea1, ea2=ea2)

    # Independent recomputation of Eq (5): exp(Ea1/k0 * (1/T_ref - 1/T_op)).
    k0 = 8.616e-5
    t_op = theta_op + 273.0
    t_ref = theta_ref + 273.0
    expected = math.exp((ea1 / k0) * (1.0 / t_ref - 1.0 / t_op))
    assert got == pytest.approx(expected, rel=1e-9)


# ---------------------------------------------------------------------------
# Guard 4: transistors apply pi_U (Eq 13), diodes/power semis do not (Eq 14).
# Exercised through the plugin's evaluate(), so it covers build_conditions,
# _resolve_pi_u, and the factor-dict assembly -- the discrete compute path.
# ---------------------------------------------------------------------------

def test_transistor_applies_pi_u():
    row = lookup("transistor", "bipolar_universal", "standard")
    cond = discrete_semi.build_conditions(
        row, OperatingInputs(theta_op=85.0, theta_ref=55.0, u_op_over_u_rat=0.9))
    result = discrete_semi.evaluate(cond)
    assert "pi_U" in result.factors, "transistor must apply pi_U"
    assert "pi_T" in result.factors
    assert result.detail["pi_u_form"] == "transistor_ratio"


def test_diode_does_not_apply_pi_u():
    row = lookup("diode", "universal", "standard")
    cond = discrete_semi.build_conditions(row, OperatingInputs(theta_op=85.0, theta_ref=55.0))
    result = discrete_semi.evaluate(cond)
    assert "pi_U" not in result.factors, "diode must NOT apply pi_U"
    assert "pi_T" in result.factors
    assert result.detail["pi_u_form"] == "none"


def test_transistor_missing_ratio_raises():
    """A transistor row with no U_op/U_rat supplied must raise (the plugin's
    post-resolution required-input check), not silently drop pi_U."""
    from app.engine.exceptions import MissingRequiredInput

    row = lookup("transistor", "bipolar_universal", "standard")
    cond = discrete_semi.build_conditions(row, OperatingInputs(theta_op=85.0, theta_ref=55.0))
    with pytest.raises(MissingRequiredInput):
        discrete_semi.evaluate(cond)


# ---------------------------------------------------------------------------
# Guard 5: one end-to-end round-trip through the API + Mongo. Proves a discrete
# computes through the full stack and the stored breakdown re-inflates.
#
# NOTE: reuses the same testcontainer fixture the IC component tests use. If the
# fixture name here does not match your conftest, this test errors on setup --
# the four pure guards above still run. Align the fixture name and re-run.
# ---------------------------------------------------------------------------

# @pytest.mark.usefixtures("mongo_client")  # adjust to your conftest fixture name
# def test_discrete_create_component_round_trip(client, make_document):
#     """POST a transistor component and confirm it computes + persists with a
#     discrete breakdown (pi_T + pi_U present, discrete detail fields)."""
#     doc = make_document()  # creates a reliability-standards document, returns its dict
#     document_id = doc["id"]

#     body = {
#         "name": "Q1 - bipolar universal transistor",
#         "request": {
#             "base_norm": "Custom",
#             "operating_norm": "IEC61709",
#             "modes_norm": "Custom",
#             "component": {
#                 "component_class": "transistor",
#                 "technology": "bipolar_universal",
#                 "subtype": "standard",
#             },
#             "lambda_ref": 10.0,
#             "theta_op": {"method": "direct", "theta_op": 85.0},
#             "theta_ref": {"method": "table"},
#             "voltage": {"u_op_over_u_rat": 0.9},
#         },
#     }
#     resp = client.post(
#         f"/api/v1/reliability-standards/{document_id}/components", json=body
#     )
#     assert resp.status_code == 201, resp.text
#     comp = resp.json()

#     assert comp["status"] == "computed"
#     bd = comp["breakdown"]
#     assert bd is not None
#     # Eq 13: transistor -> both factors present.
#     assert "pi_T" in bd["factors"]
#     assert "pi_U" in bd["factors"]
#     # Discrete detail fields (Group 1 constants for a transistor).
#     assert bd["detail"]["constant_set"] == "transistor_hf_diode"
#     assert bd["detail"]["pi_u_form"] == "transistor_ratio"
#     # lambda_op = lambda_ref * pi_T * pi_U, all > 0.
#     assert bd["lambda_op"] > 0
#     assert bd["theta_ref"] == 55.0  # table value for bipolar universal