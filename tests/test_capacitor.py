# tests/test_capacitor.py
"""
Capacitor STRUCTURAL guards + the two capacitor-specific subtleties. Mirrors
test_discrete_semi.py / test_optoelectronic.py.

WHAT THIS PROVES
    - every capacitor taxonomy row resolves to the capacitor plugin
    - constant_set tags all resolve in BOTH CAP_PI_U and CAP_PI_T
    - fixed capacitors apply pi_U * pi_T (Eq 23); variable caps apply pi_T only
      (pi_U = 1)
    - pi_T == 1 on the diagonal (theta_op == theta_ref == 40) for every type
    - the Ea2 = 0.0 case (aluminium-solid) computes DIFFERENTLY from Ea2 = None
      (0.0 keeps the second Arrhenius term as a constant; None drops it) -- the
      silent-miscompute cell
    - a fixed cap without U_op/U_rat raises MissingRequiredInput
    - a couple of anchor values already verified against Tables 38/40

WHAT THIS DOES NOT PROVE (deferred, documented gap)
    Full Table 38 (pi_U) / Table 40 (pi_T) cell-for-cell transcription. pi_U
    uses the verified pi_u_ratio; pi_T uses the verified pi_t. Anchor cells are
    checked; the full grids are a follow-up (paste tables as text).
"""

from __future__ import annotations

import math

import pytest
from app.engine.types import OperatingInputs

from app.engine.families import capacitor
from app.engine.exceptions import MissingRequiredInput
from app.engine.registry import get_plugin
from app.engine.stress_factors import pi_t
from app.engine.taxonomy import all_keys, lookup


def _cap_keys():
    return [k for k in all_keys() if lookup(*k)["family"] == "capacitor"]


# ---------------------------------------------------------------------------
# Guard 1: every capacitor row resolves to the capacitor plugin, and every
# constant_set tag exists in BOTH plugin dicts (pi_U where applicable, pi_T).
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("key", _cap_keys())
def test_cap_row_resolves_and_tags_known(key):
    row = lookup(*key)
    assert get_plugin(row["family"]) is capacitor

    cs = row["constant_set"]
    # pi_T constants must exist for EVERY capacitor type (incl. variable).
    assert cs in capacitor.CAP_PI_T, f"{key} constant_set {cs!r} missing from CAP_PI_T"

    # pi_U constants must exist for every FIXED type (voltage_spec set); the
    # variable leaf (voltage_spec None) has no CAP_PI_U entry by design.
    if row.get("voltage_spec") is not None:
        assert row["voltage_spec"]["kind"] == "ratio_cap"
        assert cs in capacitor.CAP_PI_U, f"{key} fixed cap {cs!r} missing from CAP_PI_U"
    else:
        assert cs == "cap_variable", f"{key} has no voltage_spec but is not the variable leaf"
        assert cs not in capacitor.CAP_PI_U


# ---------------------------------------------------------------------------
# Guard 2: theta_ref is 40 for every capacitor (Table 36).
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("key", _cap_keys())
def test_cap_theta_ref_is_40(key):
    assert lookup(*key)["theta_ref"] == 40.0


# ---------------------------------------------------------------------------
# Guard 3: fixed caps -> {pi_T, pi_U}; variable -> {pi_T} only.
# ---------------------------------------------------------------------------

def test_fixed_cap_applies_pi_u_and_pi_t():
    row = lookup("capacitor", "ceramic", "standard")
    cond = capacitor.build_conditions(row, OperatingInputs(theta_op=85.0, theta_ref=40.0, u_op_over_u_rat=0.7))
    r = capacitor.evaluate(cond)
    assert set(r.factors) == {"pi_T", "pi_U"}
    assert r.detail["pi_u_form"] == "ratio_cap"


def test_variable_cap_pi_t_only():
    row = lookup("capacitor", "variable", "standard")
    cond = capacitor.build_conditions(row, OperatingInputs(theta_op=85.0, theta_ref=40.0))
    r = capacitor.evaluate(cond)
    assert set(r.factors) == {"pi_T"}
    assert r.detail["pi_u_form"] == "none"


# ---------------------------------------------------------------------------
# Guard 4: pi_T == 1 on the diagonal (theta_op == theta_ref == 40) for every
# capacitor type. COMPUTED invariant, covers both single- and two-energy sets.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("cs", sorted(capacitor.CAP_PI_T))
def test_cap_pi_t_unity_on_diagonal(cs):
    A, ea1, ea2 = capacitor.CAP_PI_T[cs]
    assert pi_t(theta_op=40.0, theta_ref=40.0, A=A, ea1=ea1, ea2=ea2) == pytest.approx(1.0, abs=1e-12)


# ---------------------------------------------------------------------------
# Guard 5: THE Ea2 = 0.0 vs None DISTINCTION (aluminium-solid). This is the
# silent-miscompute cell. Ea2 = 0.0 keeps (1-A)*exp(0*z) = (1-A) as a real
# constant term; Ea2 = None drops the term entirely. They must differ.
# ---------------------------------------------------------------------------

def test_alu_solid_ea2_is_literal_zero_not_none():
    A, ea1, ea2 = capacitor.CAP_PI_T["cap_alu_solid"]
    assert ea2 == 0.0 and ea2 is not None, "aluminium-solid Ea2 must be literal 0.0, not None"


def test_ea2_zero_differs_from_ea2_none():
    """With the same A, Ea1 and an off-diagonal temperature, Ea2=0.0 and
    Ea2=None give DIFFERENT pi_T. Guards against silently treating 0.0 as None."""
    A, ea1, _ = capacitor.CAP_PI_T["cap_alu_solid"]  # A=0.40, ea1=0.14
    with_zero = pi_t(theta_op=100.0, theta_ref=40.0, A=A, ea1=ea1, ea2=0.0)
    with_none = pi_t(theta_op=100.0, theta_ref=40.0, A=A, ea1=ea1, ea2=None)
    assert with_zero != pytest.approx(with_none), (
        "Ea2=0.0 must not compute the same as Ea2=None"
    )


def test_ea2_zero_matches_manual_two_energy():
    """Independently recompute the Ea2=0.0 two-energy form to pin it."""
    A, ea1, ea2 = capacitor.CAP_PI_T["cap_alu_solid"]
    theta_op, theta_ref = 100.0, 40.0
    got = pi_t(theta_op=theta_op, theta_ref=theta_ref, A=A, ea1=ea1, ea2=ea2)
    k0 = 8.616e-5
    z = (1 / k0) * (1 / 313.0 - 1 / (theta_op + 273.0))
    z_ref = (1 / k0) * (1 / 313.0 - 1 / (theta_ref + 273.0))
    num = A * math.exp(ea1 * z) + (1 - A) * math.exp(0.0 * z)      # exp(0)=1
    den = A * math.exp(ea1 * z_ref) + (1 - A) * math.exp(0.0 * z_ref)
    assert got == pytest.approx(num / den, rel=1e-9)


# ---------------------------------------------------------------------------
# Guard 6: a fixed cap without U_op/U_rat raises (post-resolution required
# input, like the transistor/LED voltage/current checks).
# ---------------------------------------------------------------------------

def test_fixed_cap_missing_ratio_raises():
    row = lookup("capacitor", "ceramic", "standard")
    cond = capacitor.build_conditions(row, OperatingInputs(theta_op=85.0, theta_ref=40.0))
    with pytest.raises(MissingRequiredInput):
        capacitor.evaluate(cond)


# ---------------------------------------------------------------------------
# Guard 7: anchor values already verified against Tables 38/40 (regression
# pins so a future constant edit can't silently drift them).
# ---------------------------------------------------------------------------

def test_pi_u_anchor_tantalum_solid_ratio_1():
    # Table 38 tantalum-solid at U_op/U_rat = 1.0 -> 154.
    row = lookup("capacitor", "tantalum_electrolytic", "solid")
    cond = capacitor.build_conditions(row, OperatingInputs(theta_op=40.0, theta_ref=40.0, u_op_over_u_rat=1.0))
    r = capacitor.evaluate(cond)
    assert r.factors["pi_U"] == pytest.approx(154.0, rel=0.02)


def test_pi_t_anchor_paper_100c():
    # Table 40 paper/metallized-film row at theta_op=100 (theta_ref=40) ~ 33.
    A, ea1, ea2 = capacitor.CAP_PI_T["cap_paper_metallized_film"]
    assert pi_t(theta_op=100.0, theta_ref=40.0, A=A, ea1=ea1, ea2=ea2) == pytest.approx(33.0, rel=0.05)