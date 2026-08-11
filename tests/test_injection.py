# tests/test_injection.py
"""Injection layer: netlist parsing, the recipe table, and each rule.

Pure tests -- no simulator, no database. That is the point of keeping
`app/engine/injection` free of I/O.
"""
from __future__ import annotations

import pytest

from app.engine.injection import (
    InjectionError,
    InjectionSpec,
    apply_fault,
    build_inventory,
    injectable_modes,
    is_injectable,
    mechanism,
    strip_simulation_directives,
    subckt_pin_names,
)
from app.engine.injection.recipes import MECHANISMS

NET = """* demo
VCC vcc 0 DC 5
VIN vin 0 PULSE(0 5 0 10n 10n 2u 4u)
R1 vcc nout 10k
R2 nout 0 10k
C1 nout 0 100n
D1 nout 0 DLED
XU1 vin nout vcc 0 BUF
.model DLED D(IS=1e-20 N=2 RS=5)
.subckt BUF a y vdd vss
Rin a vss 100Meg
Bint int vss V = v(a,vss)
Rout int y 100
.ends
.end
"""


# ---- netlist primitives -----------------------------------------------------

def test_inventory_finds_top_level_parts_with_their_nets():
    inv = build_inventory(NET)
    des = [c.designator for c in inv.components]
    assert des == ["C1", "D1", "R1", "R2", "VCC", "VIN", "XU1"]
    assert inv.by_designator("R1").nodes == ["vcc", "nout"]
    assert inv.by_designator("D1").model == "DLED"


def test_parts_inside_a_subckt_definition_are_not_injectable_targets():
    """Rin/Bint/Rout are inside `.subckt BUF`. A fault applies to an instance,
    not to a definition shared by every instance of it."""
    des = [c.designator for c in build_inventory(NET).components]
    assert "Rin" not in des and "Rout" not in des and "Bint" not in des


def test_subckt_instance_pins_are_read_in_order():
    assert build_inventory(NET).by_designator("XU1").nodes == [
        "vin", "nout", "vcc", "0"]


def test_subckt_pin_names_come_from_the_definition():
    """This is what makes semantic injection on a subcircuit possible: the
    taxonomy knows what a part IS, the .subckt line knows its pin order."""
    assert subckt_pin_names(NET, "BUF") == ["a", "y", "vdd", "vss"]


def test_designator_lookup_is_case_insensitive():
    """SPICE is case-insensitive; a BOM row's name is free text."""
    assert build_inventory(NET).by_designator("r1") is not None


def test_simulation_directives_are_stripped_and_reported():
    text = "* t\n.ac dec 10 1 1meg\nR1 a 0 1k\n.control\nrun\n.endc\n.end\n"
    net, removed = strip_simulation_directives(text)
    assert ".ac" not in net and "run" not in net
    assert "R1 a 0 1k" in net
    assert len(removed) == 2      # reported, not silently dropped


def test_the_decks_own_tran_survives_stripping():
    """The time window belongs to the deck, not to the run settings.

    Rewriting it dropped the maximum timestep and any `uic`/`startup`, which is
    what made a fast circuit simulate as a flat line.
    """
    text = "* t\n.tran 0 200u 0 1n uic\nR1 a 0 1k\n.ac dec 10 1 1meg\n.end\n"
    net, removed = strip_simulation_directives(text)
    assert ".tran 0 200u 0 1n uic" in net
    assert ".ac" not in net
    assert not any(".tran" in r for r in removed)


# ---- the recipe table -------------------------------------------------------

def test_every_mode_is_either_injectable_or_carries_a_reason():
    """A mode with neither a rule nor a reason would vanish from the coverage
    denominator without explanation."""
    for m in MECHANISMS.values():
        assert m.rule is not None or m.reason, f"{m.mode} has no rule and no reason"


def test_the_injectable_set_is_the_expected_nine():
    assert injectable_modes() == [
        "drift",
        "fixed_to_0",
        "fixed_to_1",
        "forward_leakage_current_drift",
        "open_circuit",
        "short_circuit",
        "short_circuit_forward_degradation",
        "short_circuit_reverse_degradation",
        "welded",
    ]


def test_optical_modes_are_excluded_for_a_stated_reason():
    """Injectable in principle, but nothing in this data model says which source
    carries a given part's light."""
    for mode in ("coupling", "coupling_failure", "broken_fibre",
                 "optical_coupling_or_fibre", "diode_failure"):
        assert not is_injectable(mode)
        assert "optical-path" in mechanism(mode).reason or \
               "wavelength" in mechanism(mode).reason


def test_an_unknown_mode_is_reported_not_ignored():
    m = mechanism("something_new_from_the_norm")
    assert m.rule is None
    assert "unrecognised" in m.reason


# ---- rules ------------------------------------------------------------------

def test_open_circuit_isolates_the_pin_and_keeps_the_device():
    out = apply_fault(NET, InjectionSpec(designator="D1", mode="open_circuit"))
    assert "D1 D1_pin0_open 0 DLED" in out
    # %.9g, so 1e9 renders as "1e+09" -- valid SPICE, and what the bridge value
    # has always looked like.
    assert "Rflt_D1 nout D1_pin0_open 1e+09" in out
    assert "DLED" in out          # the device itself survives


def test_short_circuit_is_parallel_so_the_device_stays_present():
    out = apply_fault(NET, InjectionSpec(designator="D1", mode="short_circuit"))
    assert "Rflt_D1 nout 0 0.001" in out
    assert "D1 nout 0 DLED" in out


def test_welded_is_electrically_the_same_edit_as_a_short():
    a = apply_fault(NET, InjectionSpec(designator="D1", mode="short_circuit"))
    b = apply_fault(NET, InjectionSpec(designator="D1", mode="welded"))
    assert a == b


def test_drift_scales_the_value_and_leaves_the_nets_alone():
    out = apply_fault(NET, InjectionSpec(designator="R1", mode="drift",
                                         params={"pct": 50.0}))
    assert "R1 vcc nout 15000" in out


def test_drift_on_a_part_with_no_numeric_value_fails_loudly():
    """D1's token 3 is a model name. Silently doing nothing would simulate as
    'not detected', which is a wrong answer rather than a missing one."""
    with pytest.raises(InjectionError, match="driftable"):
        apply_fault(NET, InjectionSpec(designator="D1", mode="drift"))


def test_stuck_at_0_holds_an_undriven_net_with_an_ideal_source():
    out = apply_fault(NET, InjectionSpec(designator="XU1", mode="fixed_to_0", pin=1))
    assert "Vflt_XU1_nout nout 0 DC 0" in out
    assert "XU1 vin nout vcc 0 BUF" in out       # net held, device untouched


def test_stuck_at_1_references_the_supply_net_not_a_voltage():
    out = apply_fault(NET, InjectionSpec(
        designator="XU1", mode="fixed_to_1", pin=1, supply_net="vcc"))
    assert "Vflt_XU1_nout nout vcc DC 0" in out


def test_stuck_at_on_a_hard_driven_net_isolates_the_pin_instead():
    """vin already carries VIN. Forcing it would put two ideal sources in
    parallel, which is singular -- so the DEVICE side is held."""
    out = apply_fault(NET, InjectionSpec(designator="XU1", mode="fixed_to_0", pin=0))
    assert "XU1 XU1_pin0_stuck nout vcc 0 BUF" in out
    assert "Vflt_XU1_XU1_pin0_stuck XU1_pin0_stuck 0 DC 0" in out
    assert "VIN vin 0 PULSE(0 5 0 10n 10n 2u 4u)" in out   # driver survives


def test_stuck_at_never_uses_a_resistor_to_a_rail():
    """A resistor does not hold the node and ill-conditions the matrix."""
    for mode, kw in (("fixed_to_0", {}), ("fixed_to_1", {"supply_net": "vcc"})):
        out = apply_fault(NET, InjectionSpec(
            designator="XU1", mode=mode, pin=1, **kw))
        assert "Rflt_XU1" not in out


def test_holding_a_pin_at_the_net_it_already_is_is_refused():
    with pytest.raises(InjectionError, match="self-loop"):
        apply_fault(NET, InjectionSpec(
            designator="XU1", mode="fixed_to_1", pin=2, supply_net="vcc"))


def test_fixed_to_1_without_a_supply_net_fails_loudly():
    with pytest.raises(InjectionError, match="supply net"):
        apply_fault(NET, InjectionSpec(designator="XU1", mode="fixed_to_1", pin=1))


def test_leakage_drift_bridges_the_main_terminals():
    out = apply_fault(NET, InjectionSpec(
        designator="D1", mode="forward_leakage_current_drift",
        params={"ohms": 1e5}))
    assert "Rflt_D1 nout 0 100000" in out


def test_forward_degradation_clones_the_model_preserving_type_and_params():
    out = apply_fault(NET, InjectionSpec(
        designator="D1", mode="short_circuit_forward_degradation",
        params={"severity": 1.0}))
    clone = next(l for l in out.split("\n") if l.startswith(".model DLED_flt"))
    body = dict(kv.split("=") for kv in clone.split("(")[1].rstrip(")").split())
    assert clone.startswith(".model DLED_flt D(")     # type preserved
    assert float(body["IS"]) > 1e-20                  # saturation current up
    assert float(body["N"]) < 2.0                     # ideality down
    assert "D1 nout 0 DLED_flt" in out
    assert ".model DLED D(" in out                    # original kept for others


def test_a_renamed_component_fails_with_an_explanation():
    """component.name is the join key and is user-editable."""
    with pytest.raises(InjectionError, match="diverged"):
        apply_fault(NET, InjectionSpec(designator="Input resistor",
                                       mode="open_circuit"))


def test_a_non_injectable_mode_refuses_rather_than_returning_the_deck_unchanged():
    with pytest.raises(InjectionError, match="no circuit representation"):
        apply_fault(NET, InjectionSpec(designator="D1", mode="no_display"))


def test_injection_never_mutates_the_input_netlist():
    before = NET
    apply_fault(NET, InjectionSpec(designator="R1", mode="open_circuit"))
    assert NET == before
