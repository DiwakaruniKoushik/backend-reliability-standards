# app/engine/injection/recipes.py
"""
How each IEC 61709 failure mode reaches a circuit -- or why it cannot.

THE CENTRAL FACT
    The modes norm emits 31 distinct mode keys across Annex A. Nine of them have
    a circuit-level representation. The other 22 do not, and that is not a gap to
    be closed later -- "no display", "phase-noise degradation" and "loss of
    isolation" are simply not states a SPICE netlist can be put into.

WHY EVERY MODE IS LISTED, INCLUDING THE ONES WE CANNOT INJECT
    Diagnostic coverage is computed over FAILURE RATE, not over fault count:

        DC = sum(lambda_mode where detected) / sum(lambda_mode over ALL modes)

    A mode dropped from the denominator inflates the result. So a mode with no
    injection is recorded with a REASON and its lambda still counts against us.
    Silence here would be the difference between "we detect 40% of the failure
    rate" and a number that merely looks good.

SELECTION
    The norm resolves an Annex A group per component and records it in
    `breakdown.modes_detail["mode_group"]`. That group id is the key used here --
    no re-classification, no second opinion about what the part is.

PIN ROLES
    A two-terminal SPICE element has conventional pin order (anode first), so
    most groups need nothing. Subcircuit instances do not: `.subckt` declares its
    own pin order, so a role map is needed to know which pin of an X is the
    anode. Where a role is undeclared the rule falls back to position.
"""

from __future__ import annotations

from dataclasses import dataclass, field

# --- rules an injectable mechanism can dispatch to ---------------------------
# Each is implemented in rules.py. Kept as strings so this module stays pure
# data and can be read as a table.
RULE_OPEN_TERMINAL = "open_terminal"
RULE_SHORT_PINS = "short_pins"
RULE_PARALLEL_R = "parallel_r"
RULE_FORCE_NODE = "force_node"
RULE_VALUE_DRIFT = "value_drift"
RULE_DIODE_FORWARD_DRIFT = "diode_forward_drift"


@dataclass(frozen=True)
class Mechanism:
    """One failure mode and how (or whether) it is injected."""

    mode: str
    label: str
    rule: str | None                       # None => not injectable
    per_pin: bool = False                  # expands to one fault per pin
    needs_supply_net: bool = False
    params: dict[str, float] = field(default_factory=dict)
    reason: str = ""                       # required when rule is None
    note: str = ""


def _no(mode: str, label: str, reason: str) -> Mechanism:
    return Mechanism(mode=mode, label=label, rule=None, reason=reason)


#: Every mode key the IEC 61709 norm can emit, and its disposition.
MECHANISMS: dict[str, Mechanism] = {

    # ---- injectable ---------------------------------------------------------
    "open_circuit": Mechanism(
        "open_circuit", "Open circuit", RULE_OPEN_TERMINAL,
        note="Terminal is disconnected and bridged by 1 G, rather than the "
             "device being deleted: that keeps the part's junction capacitance "
             "in the circuit, which a lifted bond wire would not remove.",
    ),
    "short_circuit": Mechanism(
        "short_circuit", "Short circuit", RULE_SHORT_PINS,
        note="1 milliohm added in PARALLEL, so the device stays present and any "
             "control terminal it has still loads its driver.",
    ),
    "welded": Mechanism(
        "welded", "Welded (short)", RULE_SHORT_PINS,
        note="A welded relay contact is electrically a short across the same "
             "two terminals; the mechanism differs, the circuit state does not.",
    ),
    "drift": Mechanism(
        "drift", "Drift", RULE_VALUE_DRIFT, params={"pct": 50.0},
        note="Annex A tabulates that drift OCCURS but not by how much, so the "
             "magnitude is our modelling choice, not the standard's. 50% is a "
             "deliberate far-out-of-tolerance default; sweeping it is the more "
             "honest treatment and is deferred.",
    ),
    "fixed_to_0": Mechanism(
        "fixed_to_0", "Input/output fixed to 0 (stuck at ground)",
        RULE_FORCE_NODE, per_pin=True,
    ),
    "fixed_to_1": Mechanism(
        "fixed_to_1", "Input/output fixed to 1 (stuck at U_cc)",
        RULE_FORCE_NODE, per_pin=True, needs_supply_net=True,
    ),
    "forward_leakage_current_drift": Mechanism(
        "forward_leakage_current_drift", "Forward leakage current drift",
        RULE_PARALLEL_R, params={"ohms": 1e5},
        note="Loss of forward blocking, modelled as a leakage path across the "
             "main terminals. The interesting question is at what leakage the "
             "circuit misbehaves, so this wants sweeping; a single point is a "
             "Phase 1 simplification.",
    ),
    "short_circuit_reverse_degradation": Mechanism(
        "short_circuit_reverse_degradation", "Short circuit (reverse degradation)",
        RULE_PARALLEL_R, params={"ohms": 1e6},
        note="Reverse leakage rising until it swamps the signal. Flows the SAME "
             "direction as photocurrent in a detector, so it adds to the signal "
             "rather than opposing it.",
    ),
    "short_circuit_forward_degradation": Mechanism(
        "short_circuit_forward_degradation", "Short circuit (forward degradation)",
        RULE_DIODE_FORWARD_DRIFT, params={"severity": 1.0},
        note="Named as a short but the mechanism is wear-out: forward voltage "
             "collapses as the junction degrades. Injected as a model drift so "
             "the trajectory is visible, not only the end state.",
    ),

    # ---- optical: real physics, but needs a link this data model lacks ------
    # These are injectable in principle -- scale the photocurrent the emitter
    # feeds -- but that requires knowing WHICH source in the netlist carries a
    # given part's optical path. Nothing in the reliability-standards data model
    # expresses that pairing, and it cannot be derived: coupling between an
    # emitter and a fibre is a mechanical property, and with two emitters and two
    # detectors nothing says which talks to which.
    "coupling": _no(
        "coupling", "Coupling",
        "requires an optical-path declaration (which source carries this part's "
        "light); not derivable from the netlist"),
    "coupling_failure": _no(
        "coupling_failure", "Coupling failure (high drop in output power)",
        "requires an optical-path declaration; not derivable from the netlist"),
    "optical_coupling_or_fibre": _no(
        "optical_coupling_or_fibre", "Optical coupling, or fibre",
        "requires an optical-path declaration; not derivable from the netlist"),
    "broken_fibre": _no(
        "broken_fibre", "Broken fibre (no output power)",
        "requires an optical-path declaration; not derivable from the netlist"),
    "diode_failure": _no(
        "diode_failure", "Diode failure (spectrum degradation, current increase)",
        "bundles spectrum degradation -- which has no SPICE representation at "
        "all, since nodal analysis has no wavelength state variable -- with "
        "effects that need an optical-path declaration"),

    # ---- no circuit-level representation ------------------------------------
    "no_display": _no("no_display", "No display",
                      "display behaviour, not a circuit state"),
    "frozen_display": _no("frozen_display", "Frozen display",
                          "display behaviour, not a circuit state"),
    "corrupted_display": _no("corrupted_display", "Corrupted display",
                             "display behaviour, not a circuit state"),
    "no_output": _no("no_output", "No output",
                     "an output-level outcome, not a topology change; which "
                     "element state produces it is component-specific"),
    "no_oscillation": _no("no_oscillation", "No oscillation",
                          "oscillator behaviour; a crystal is not modelled as a "
                          "resonant network in these netlists"),
    "frequency_error": _no("frequency_error", "Frequency error",
                           "frequency-domain deviation, not representable as a "
                           "topology or value change in a transient run"),
    "jitter": _no("jitter", "Jitter",
                  "a timing-noise property, not a circuit state"),
    "phase_noise": _no("phase_noise", "Phase-noise degradation",
                       "a spectral property; transient analysis has no phase-"
                       "noise state variable"),
    "spurious": _no("spurious", "Spurious output",
                    "a spectral property, not a topology change"),
    "tuning_loss": _no("tuning_loss", "Tuning loss",
                       "loss of an adjustment range, not a circuit state"),
    "insertion_loss": _no("insertion_loss", "Insertion-loss increase",
                          "an RF network parameter; these netlists carry no "
                          "S-parameter representation"),
    "isolation_loss": _no("isolation_loss", "Loss of isolation / directivity",
                          "an RF network parameter, not a lumped element state"),
    "sensitivity_drift": _no("sensitivity_drift", "Sensitivity drift",
                             "a transducer transfer-function property"),
    "loss_of_output": _no("loss_of_output", "Loss of output",
                          "a transducer outcome, not a topology change"),
    "control": _no("control", "Control / interface failure",
                   "a control-interface behaviour, outside the analogue circuit"),
    "control_oven": _no("control_oven", "Control / oven failure",
                        "a thermal-control behaviour, outside the circuit"),
    "stuck": _no("stuck", "Stuck / fails to adjust",
                 "failure of a variable part to CHANGE value; expressing it "
                 "needs a nominal-versus-adjusted concept the model lacks"),
}


#: Pin roles for groups whose parts are subcircuit instances, where positional
#: order is not conventional. Two-terminal elements are omitted: SPICE already
#: orders them anode-first.
PIN_ROLES: dict[str, tuple[str, ...]] = {
    "thyristor": ("anode", "cathode", "gate"),
    "triac_diac": ("anode", "cathode", "gate"),
    "a7_relay": ("common", "normally_open", "normally_closed"),
}


def mechanism(mode: str) -> Mechanism:
    """Look up a mode. Unknown modes are reported, never silently ignored."""
    m = MECHANISMS.get(mode)
    if m is None:
        return Mechanism(
            mode=mode, label=mode, rule=None,
            reason=f"unrecognised failure mode {mode!r}: no injection recipe is "
                   "defined for it. This means the modes norm emitted a key this "
                   "table does not know about, and should be reported.",
        )
    return m


def is_injectable(mode: str) -> bool:
    return mechanism(mode).rule is not None


def injectable_modes() -> list[str]:
    return sorted(m.mode for m in MECHANISMS.values() if m.rule is not None)


def pin_role_index(mode_group: str, role: str, default: int) -> int:
    """Positional index of a named pin role for a group, or `default`."""
    roles = PIN_ROLES.get(mode_group, ())
    return roles.index(role) if role in roles else default
