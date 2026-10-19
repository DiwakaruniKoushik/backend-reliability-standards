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
#: Independent V/I sources (feature 15). `source_scale` multiplies every LEVEL
#: of the source's waveform, `source_set_zero` drives it to 0 V / 0 A, and
#: `source_disconnect` opens a voltage source's positive terminal (a current
#: source is set to 0 A instead: forcing current into a 1 G open is not a
#: disconnected supply, it is a numerical problem).
RULE_SOURCE_SCALE = "source_scale"
RULE_SOURCE_SET_ZERO = "source_set_zero"
RULE_SOURCE_DISCONNECT = "source_disconnect"

#: Which netlist cards a mechanism may be applied to. "any" means a part;
#: the source kinds restrict it to independent V and/or I cards.
APPLIES_ANY = "any"
APPLIES_VOLTAGE_SOURCE = "voltage_source"
APPLIES_CURRENT_SOURCE = "current_source"
APPLIES_SOURCE = "source"


@dataclass(frozen=True)
class ParamSpec:
    """One tunable parameter of a mechanism (feature batch 13-17, C5).

    `minimum`/`maximum` are inclusive. `nonzero` refuses exactly 0, which for
    a percentage would leave the circuit unchanged and read as "not detected"
    rather than "not examined" (feature 12, D1). `sweepable` says a list of
    values (a sweep, F14) is accepted for it.
    """

    name: str
    unit: str
    default: float
    minimum: float
    maximum: float
    sweepable: bool = True
    nonzero: bool = False

    def check(self, value: float) -> None:
        """Raise ValueError naming the parameter when `value` is out of range."""
        if self.nonzero and value == 0:
            raise ValueError(f"{self.name} must not be 0")
        if not (self.minimum <= value <= self.maximum):
            raise ValueError(
                f"{self.name} must be between {self.minimum:g} and {self.maximum:g}"
                + (f" {self.unit}" if self.unit else "") + f", got {value:g}")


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
    #: The tunable params, with their ranges. The FIRST sweepable one is the
    #: param a sweep list varies (feature 14).
    param_specs: tuple[ParamSpec, ...] = ()
    applies_to: str = APPLIES_ANY

    def sweep_param(self) -> ParamSpec | None:
        """The param a sweep varies, or None when nothing is sweepable."""
        return next((p for p in self.param_specs if p.sweepable), None)


def _no(mode: str, label: str, reason: str) -> Mechanism:
    return Mechanism(mode=mode, label=label, rule=None, reason=reason)


_DRIFT_PCT = ParamSpec("pct", "%", 50.0, -99.0, 99.0, nonzero=True)
_LEAK_FWD_OHMS = ParamSpec("ohms", "ohm", 1e5, 1.0, 1e12)
_LEAK_REV_OHMS = ParamSpec("ohms", "ohm", 1e6, 1.0, 1e12)
_SEVERITY = ParamSpec("severity", "", 1.0, 0.01, 1.0)
_OVER_PCT = ParamSpec("pct", "%", 20.0, 0.1, 500.0)
_UNDER_PCT = ParamSpec("pct", "%", -20.0, -99.9, -0.1)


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
        param_specs=(_DRIFT_PCT,),
        note="Annex A tabulates that drift OCCURS but not by how much, so the "
             "magnitude is our modelling choice, not the standard's. 50% is a "
             "deliberate far-out-of-tolerance default; a sweep (feature 14) "
             "examines several sizes under one mode.",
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
        RULE_PARALLEL_R, params={"ohms": 1e5}, param_specs=(_LEAK_FWD_OHMS,),
        note="Loss of forward blocking, modelled as a leakage path across the "
             "main terminals. The interesting question is at what leakage the "
             "circuit misbehaves, so this wants sweeping; a single point is a "
             "Phase 1 simplification.",
    ),
    "short_circuit_reverse_degradation": Mechanism(
        "short_circuit_reverse_degradation", "Short circuit (reverse degradation)",
        RULE_PARALLEL_R, params={"ohms": 1e6}, param_specs=(_LEAK_REV_OHMS,),
        note="Reverse leakage rising until it swamps the signal. Flows the SAME "
             "direction as photocurrent in a detector, so it adds to the signal "
             "rather than opposing it.",
    ),
    "short_circuit_forward_degradation": Mechanism(
        "short_circuit_forward_degradation", "Short circuit (forward degradation)",
        RULE_DIODE_FORWARD_DRIFT, params={"severity": 1.0}, param_specs=(_SEVERITY,),
        note="Named as a short but the mechanism is wear-out: forward voltage "
             "collapses as the junction degrades. Injected as a model drift so "
             "the trajectory is visible, not only the end state.",
    ),

    # ---- independent sources (feature 15) -----------------------------------
    # No standard tabulates supply failure modes; ISO 26262-5 Annex D lists
    # under/over-voltage and loss of supply among a power supply's fault
    # models, and these are the ones a transient netlist can represent. The
    # percentages a source's modes carry are always the user's own (presets
    # are offered, never applied).
    "over_voltage": Mechanism(
        "over_voltage", "Over-voltage", RULE_SOURCE_SCALE, params={"pct": 20.0},
        param_specs=(_OVER_PCT,), applies_to=APPLIES_VOLTAGE_SOURCE,
        note="Every level of the source's waveform (DC value, PULSE V1/V2, SIN "
             "offset and amplitude, PWL values, EXP V1/V2) is multiplied by "
             "1 + pct/100; times are untouched.",
    ),
    "under_voltage": Mechanism(
        "under_voltage", "Under-voltage", RULE_SOURCE_SCALE, params={"pct": -20.0},
        param_specs=(_UNDER_PCT,), applies_to=APPLIES_VOLTAGE_SOURCE,
    ),
    "over_current": Mechanism(
        "over_current", "Over-current", RULE_SOURCE_SCALE, params={"pct": 20.0},
        param_specs=(_OVER_PCT,), applies_to=APPLIES_CURRENT_SOURCE,
    ),
    "under_current": Mechanism(
        "under_current", "Under-current", RULE_SOURCE_SCALE, params={"pct": -20.0},
        param_specs=(_UNDER_PCT,), applies_to=APPLIES_CURRENT_SOURCE,
    ),
    "loss_of_supply": Mechanism(
        "loss_of_supply", "Loss of supply (open)", RULE_SOURCE_DISCONNECT,
        applies_to=APPLIES_SOURCE,
        note="A voltage source's positive terminal is opened and bridged by "
             "1 G, as for an open circuit; a current source is set to 0 A.",
    ),
    "output_collapse": Mechanism(
        "output_collapse", "Output collapsed to 0", RULE_SOURCE_SET_ZERO,
        applies_to=APPLIES_SOURCE,
        note="Every level of the waveform is set to 0: 0 V for a voltage "
             "source (its node held at the reference), 0 A for a current source.",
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
