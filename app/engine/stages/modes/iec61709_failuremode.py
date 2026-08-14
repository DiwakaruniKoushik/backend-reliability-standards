# app/engine/stages/modes/iec61709_failuremode.py
"""
IEC 61709:2017 Annex A -- FAILURE MODES. The MODES axis of the three-norm model.

STAGE 3 of the pipeline (see stages/modes/protocol.py for the interface this
satisfies). A MODULE, not a class: unlike the operating norm -- which is a class
because it must be injected with a TaxonomyPort -- a modes norm needs no injected
dependency, since the Annex A tables are static data compiled in here. Same
structural-contract pattern as the family plugins in engine/registry.py. A
sibling norm (IEC 62380 / SN 29500 modes) would be another module in this package
exposing the same compute_failure_modes signature.

WHAT THIS IS
    The operating axis answers "how big is lambda_op". This answers "how does
    that lambda_op split into named failure modes". Annex A gives the split as
    tabulated PERCENTAGES of the total failure rate:

        lambda_mode = (percent / 100) * lambda_op

    Annex A comprises Tables A.1 to A.7 and that is the COMPLETE set (per the
    Annex A introduction). So a component type absent from those tables has no
    tabulated modes IN THE STANDARD -- it is not a gap in this transcription.
    That distinction matters for the message we surface to the user.

FAMILY-BLIND, EXACTLY LIKE `factors`
    Nothing here knows what an IC or a resistor is. A component's taxonomy
    triple maps to a MODE GROUP, the mode group selects an Annex A table, and
    the table yields (mode, label, percent) rows. Mode groups deliberately do
    NOT mirror `family`: A.2 mixes discrete semiconductors (transistors, diodes,
    thyristors) with optoelectronics (optocouplers, laser diodes), and A.6's
    feed-through / NTC rows apply to parts whose operating family is
    `other_passive`. Keying on the triple keeps those crossings honest.

WHY THE MAP LIVES HERE AND NOT ON THE TAXONOMY ROW
    `taxonomy.py` is ~229 rows of hand-transcribed PHYSICS constants (theta_ref,
    activation-energy sets). Failure-mode percentages are a different concern
    from a different annex, and tagging ~90 of those rows would mean editing that
    file for something that does not affect lambda_op at all. Instead the whole
    modes concern is contained in this module, and _validate() cross-checks every
    triple against the live taxonomy AT IMPORT -- so a taxonomy rename or removal
    fails loudly here instead of silently dropping a component's modes.

ENVIRONMENT (Table 1) APPLIES TO A.1 ONLY
    A.1 (digital ICs) is the ONLY table with an environment dimension: E1 splits
    50/50 stuck-at with open-circuit undefined, while E2 and E3 SHARE one row
    (5/5/90). Tables A.2-A.7 have no environment column, so for every other mode
    group the environment is recorded in the audit trail but does not change the
    split.

THREE OUTCOMES, DELIBERATELY DISTINCT
    1. mapped + resolvable          -> the split is computed.
    2. NOT mapped                   -> modes=[] plus a flag saying the standard
       does not tabulate modes for this type. NOT an exception: lambda_op is
       independently valid and must not be discarded because Annex A is silent.
    3. mapped but the table lacks the cell, or a required discriminator input is
       missing -> RAISE. Case 3 is either a defect in OUR table or a genuinely
       unanswerable question; silence there would hide it.

MODE-ONLY INPUTS (none of these affect lambda_op)
    Some Annex A rows split on an attribute the taxonomy does not carry, because
    it has no bearing on the stress model:
      package_type      "window" | "fibre"   -- A.3 LEDs, A.5 photodiodes. The
                        two columns differ a LOT (70/10/20 vs 40/10/50), so this
                        is REQUIRED, never defaulted.
      ceramic_class     "class1" | "class2_3" -- A.6 ceramic capacitors. Class I
                        (NPO-COG) is 70/10/20; X7R-X5R and 5ZU-Y5V-Y4T are BOTH
                        90/10, so the three-way table reduces to a two-way input.
      nominal_voltage_v float                -- A.6 aluminium electrolytic,
                        non-solid: the table splits at 350 V.

TRANSCRIPTION NOTES
    - "5ZU-Y5V-Y4T" is reproduced as the standard prints it. The industry
      designation is Z5U; this looks like a typo in IEC's own table. Since
      X7R-X5R and this row carry IDENTICAL percentages, the ambiguity cannot
      change any computed result.
    - A "-" cell is OMITTED from the output rather than emitted as 0, so we never
      assert a number the table declines to give. A.7's high-dissipation row is
      the one exception: it prints an explicit 0 for short circuit, which is a
      positive assertion ("does not occur") and IS emitted as 0.
    - Percentages of the modes actually emitted always sum to 100 (enforced at
      import by _validate()).

INTERPRETED MAPPINGS
    A few rows are mapped by engineering interpretation rather than a literal
    table row (a reference diode to the Zener row; a triac to Thyristors; glass
    capacitors to "Other technologies"; metal-oxide to high-dissipation film; a
    generic variable capacitor/resistor to the cermet/ceramic variable row; a
    transmitter module's material to its wavelength row). Every one of these
    attaches an advisory flag naming the interpretation, so the audit trail never
    passes an interpretation off as a direct reading of the standard.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from app.engine.exceptions import MissingRequiredInput
from app.engine.types import Environment, FailureMode

# ---------------------------------------------------------------------------
# THE ANNEX A TABLES
# ---------------------------------------------------------------------------
# table id -> ordered list of (mode key, human label, percent).
# Mode keys are stable machine identifiers; labels are worded as the standard
# words them. A "-" cell is simply absent from the list.

_TABLES: dict[str, list[tuple[str, str, float]]] = {
    # === Table A.1 -- ICs (digital). ENVIRONMENT-DEPENDENT; see _A1_BY_ENV. ==
    "a1_ic_digital_e1": [
        ("fixed_to_1", "Input/output fixed to 1 (stuck at U_cc)", 50.0),
        ("fixed_to_0", "Input/output fixed to 0 (stuck at ground)", 50.0),
        # open circuit: "-" in E1 -> omitted, not zero.
    ],
    "a1_ic_digital_e2_e3": [
        ("fixed_to_1", "Input/output fixed to 1 (stuck at U_cc)", 5.0),
        ("fixed_to_0", "Input/output fixed to 0 (stuck at ground)", 5.0),
        ("open_circuit", "Open circuit", 90.0),
    ],

    # === Table A.2 -- transistors, diodes, optocouplers =====================
    "a2_transistor_si": [
        ("short_circuit", "Short circuit", 85.0),
        ("open_circuit", "Open circuit", 15.0),
    ],
    "a2_transistor_gaas": [
        ("short_circuit", "Short circuit", 95.0),
        ("open_circuit", "Open circuit", 5.0),
    ],
    "a2_diode_si": [
        ("short_circuit", "Short circuit", 80.0),
        ("open_circuit", "Open circuit", 20.0),
    ],
    "a2_diode_gaas": [
        ("short_circuit", "Short circuit", 95.0),
        ("open_circuit", "Open circuit", 5.0),
    ],
    "a2_zener": [
        ("short_circuit", "Short circuit", 70.0),
        ("open_circuit", "Open circuit", 20.0),
        ("drift", "Drift", 10.0),
    ],
    "a2_thyristor": [
        ("short_circuit", "Short circuit", 20.0),
        ("open_circuit", "Open circuit", 20.0),
        ("forward_leakage_current_drift", "Forward leakage current drift", 60.0),
    ],
    "a2_optocoupler": [
        ("short_circuit", "Short circuit", 10.0),
        ("open_circuit", "Open circuit", 50.0),
        ("drift", "Drift", 40.0),
    ],
    "a2_laser_diode": [
        ("short_circuit", "Short circuit", 85.0),
        ("open_circuit", "Open circuit", 15.0),
    ],

    # === Table A.3 -- LEDs (package: window vs fibre) =======================
    "a3_led_window": [
        ("short_circuit_forward_degradation", "Short circuit (forward degradation)", 70.0),
        ("open_circuit", "Open circuit", 10.0),
        ("optical_coupling_or_fibre", "Optical coupling, or fibre", 20.0),
    ],
    "a3_led_fibre": [
        ("short_circuit_forward_degradation", "Short circuit (forward degradation)", 40.0),
        ("open_circuit", "Open circuit", 10.0),
        ("optical_coupling_or_fibre", "Optical coupling, or fibre", 50.0),
    ],

    # === Table A.4 -- laser diodes and modules ==============================
    "a4_laser_module_1300_1550": [
        ("diode_failure", "Diode failure (degradation of the spectrum, current increase)", 10.0),
        ("coupling_failure", "Coupling failure (high drop in output power)", 90.0),
    ],
    "a4_pump_laser_module": [
        ("diode_failure", "Diode failure (high current increase)", 90.0),
        ("coupling_failure", "Coupling failure (high drop in output power)", 10.0),
    ],
    "a4_module_transmission_850": [
        ("diode_failure", "Diode failure (no laser effect, degradation of the spectrum, current increase)", 80.0),
        ("coupling_failure", "Coupling failure (high drop in output power)", 10.0),
        ("broken_fibre", "Broken fibre (no output power)", 10.0),
    ],
    "a4_compact_disk_850": [
        ("diode_failure", "Diode failure (no laser effect, degradation of the spectrum, current increase)", 100.0),
    ],

    # === Table A.5 -- photodiodes and receiver modules ======================
    "a5_receiver_window": [
        ("short_circuit_reverse_degradation", "Short circuit (reverse degradation)", 80.0),
        ("open_circuit", "Open circuit", 20.0),
    ],
    "a5_receiver_fibre": [
        ("short_circuit_reverse_degradation", "Short circuit (reverse degradation)", 40.0),
        ("open_circuit", "Open circuit", 10.0),
        ("coupling", "Coupling", 50.0),
    ],

    # === Table A.6 -- capacitors ===========================================
    "a6_ceramic_class1": [
        ("short_circuit", "Short circuit", 70.0),
        ("open_circuit", "Open circuit", 10.0),
        ("drift", "Drift", 20.0),
    ],
    "a6_ceramic_class2_3": [
        ("short_circuit", "Short circuit", 90.0),
        ("open_circuit", "Open circuit", 10.0),
    ],
    "a6_feedthrough_capacitor": [
        ("short_circuit", "Short circuit", 70.0),
        ("open_circuit", "Open circuit", 30.0),
    ],
    "a6_alu_nonsolid_lt_350v": [
        ("short_circuit", "Short circuit", 30.0),
        ("open_circuit", "Open circuit", 30.0),
        ("drift", "Drift", 40.0),
    ],
    "a6_alu_nonsolid_gt_350v": [
        ("short_circuit", "Short circuit", 50.0),
        ("drift", "Drift", 50.0),
    ],
    "a6_alu_solid": [
        ("short_circuit", "Short circuit", 10.0),
        ("open_circuit", "Open circuit", 90.0),
    ],
    "a6_tantalum_nonsolid": [
        ("short_circuit", "Short circuit", 80.0),
        ("open_circuit", "Open circuit", 20.0),
    ],
    "a6_tantalum_solid": [
        ("short_circuit", "Short circuit", 80.0),
        ("open_circuit", "Open circuit", 20.0),
    ],
    "a6_metallized_film": [
        ("short_circuit", "Short circuit", 10.0),
        ("open_circuit", "Open circuit", 90.0),
    ],
    "a6_mica": [
        ("short_circuit", "Short circuit", 40.0),
        ("open_circuit", "Open circuit", 40.0),
        ("drift", "Drift", 20.0),
    ],
    "a6_variable_ceramic": [
        ("short_circuit", "Short circuit", 40.0),
        ("open_circuit", "Open circuit", 10.0),
        ("drift", "Drift", 50.0),
    ],
    "a6_other_technologies": [
        ("short_circuit", "Short circuit", 10.0),
        ("open_circuit", "Open circuit", 90.0),
    ],
    "a6_plastic_paper_rfi": [
        ("short_circuit", "Short circuit", 10.0),
        ("open_circuit", "Open circuit", 90.0),
    ],
    "a6_ntc_thermistor": [
        ("short_circuit", "Short circuit", 70.0),
        ("open_circuit", "Open circuit", 10.0),
        ("drift", "Drift", 20.0),
    ],

    # === Table A.7 -- resistors, inductive devices, relays =================
    "a7_resistor_carbon_film": [
        ("open_circuit", "Open circuit", 100.0),
    ],
    "a7_resistor_metal_film": [
        ("open_circuit", "Open circuit", 40.0),
        ("drift", "Drift", 60.0),
    ],
    "a7_resistor_high_dissipation_film": [
        ("open_circuit", "Open circuit", 100.0),
        # The standard prints an explicit 0 here (not "-"): a positive assertion
        # that short circuit does not occur. Emitted as 0, unlike "-" cells.
        ("short_circuit", "Short circuit", 0.0),
    ],
    "a7_resistor_wire_wound": [
        ("open_circuit", "Open circuit", 100.0),
    ],
    "a7_resistor_variable_cermet": [
        ("open_circuit", "Open circuit", 80.0),
        ("drift", "Drift", 20.0),
    ],
    "a7_resistor_network": [
        ("open_circuit", "Open circuit", 40.0),
        ("drift", "Drift", 60.0),
    ],
    "a7_inductive_device": [
        ("open_circuit", "Open circuit", 80.0),
        ("short_circuit", "Short circuit", 20.0),
    ],
    "a7_relay": [
        ("open_circuit", "Open circuit", 80.0),
        ("short_circuit", "Short circuit", 20.0),
    ],

    # === Bespoke splits (NO Annex A basis; applied by product decision) ======
    # A 50/50 open/short split used for connectors, passive fibre connections
    # (fibre / fibre pigtail / waveguide connector) and dispersion-compensating
    # fibre. IEC 61709 Annex A tabulates none of these; the split is an
    # engineering assignment, and every mapping onto it carries an advisory flag
    # saying so, so the audit trail never presents it as a reading of the table.
    "open_short_50_50": [
        ("open_circuit", "Open circuit", 50.0),
        ("short_circuit", "Short circuit", 50.0),
    ],

    # LCD / VFD display -- a passive display (Eq-20, no stress model) that Annex A
    # does not tabulate. Display-specific modes applied by product decision.
    "display_lcd_vfd": [
        ("no_display", "No display", 40.0),
        ("corrupted_display", "Corrupted display", 30.0),
        ("frozen_display", "Frozen display", 30.0),
    ],

    # === Bespoke other_passive splits (NO Annex A basis; product decisions) ==
    # Table 48 gives these types no stress model and no mode split; the modes and
    # percentages below are engineering assignments, each flagged as such.
    "resonator_crystal": [           # ceramic resonator + crystal
        ("no_oscillation", "No oscillation", 75.0),
        ("drift", "Drift", 20.0),
        ("short_circuit", "Short circuit", 5.0),
    ],
    "crystal_oscillator": [
        ("no_output", "No output", 55.0),
        ("frequency_error", "Frequency error", 30.0),
        ("jitter", "Jitter", 10.0),
        ("control_oven", "Control / oven failure", 5.0),
    ],
    "passive_filter": [              # other_passive filter (not feed-through)
        ("open_circuit", "Open circuit", 50.0),
        ("drift", "Drift", 30.0),
        ("short_circuit", "Short circuit", 20.0),
    ],
    "open_welded_85_15": [           # fuse + surge arrester (protective devices)
        ("open_circuit", "Open circuit", 85.0),
        ("welded", "Welded (short)", 15.0),
    ],
    "piezoelectric": [
        ("loss_of_output", "Loss of output", 55.0),
        ("sensitivity_drift", "Sensitivity drift", 35.0),
        ("short_circuit", "Short circuit", 10.0),
    ],
    "saw_vco": [
        ("no_output", "No output", 50.0),
        ("frequency_error", "Frequency error", 35.0),
        ("tuning_loss", "Tuning loss", 10.0),
        ("spurious", "Spurious output", 5.0),
    ],

    # === Microwave devices (bespoke; clause 12.2 gives no Annex A modes) =====
    # From the product owner's judgement table. One table per table-row so the
    # per-component mode descriptions survive even where percentages coincide.
    "mw_coaxial_waveguide": [
        ("open_circuit", "Path break at joints / connectors (open)", 45.0),
        ("drift", "VSWR / loss rise (oxidation, plating wear, moisture)", 40.0),
        ("short_circuit", "Arc-induced short", 15.0),
    ],
    "mw_load": [
        ("drift", "Resistive element degradation (VSWR rise)", 50.0),
        ("open_circuit", "Burnout / open under overpower", 35.0),
        ("short_circuit", "Short", 15.0),
    ],
    "mw_attenuator_fixed": [
        ("drift", "Attenuation value shift (thin-film degradation)", 50.0),
        ("open_circuit", "Open", 35.0),
        ("short_circuit", "Short", 15.0),
    ],
    "mw_attenuator_variable": [
        ("stuck", "Stuck / fails to adjust", 40.0),
        ("open_circuit", "Open", 35.0),
        ("drift", "Attenuation error (drift)", 20.0),
        ("short_circuit", "Short", 5.0),
    ],
    "mw_directional_coupler": [
        ("drift", "Directivity / coupling-factor degradation", 55.0),
        ("open_circuit", "Open on a port", 30.0),
        ("short_circuit", "Short", 15.0),
    ],
    "mw_element_common": [
        ("drift", "Response shift", 50.0),
        ("open_circuit", "Open", 35.0),
        ("short_circuit", "Short", 15.0),
    ],
    "mw_cavity": [
        ("drift", "Detuning / Q loss (thermal, mechanical, contamination)", 55.0),
        ("short_circuit", "Arcing / breakdown -> short", 30.0),
        ("open_circuit", "Open", 15.0),
    ],
    "mw_tuned": [
        ("stuck", "Stuck / fails to tune", 40.0),
        ("drift", "Detuning drift", 40.0),
        ("open_circuit", "Open", 15.0),
        ("short_circuit", "Short", 5.0),
    ],
    "mw_ferrite": [
        ("isolation_loss", "Loss of isolation / directivity", 60.0),
        ("insertion_loss", "Insertion-loss increase", 25.0),
        ("open_circuit", "Loss of path (open)", 15.0),
    ],
    "mw_filter": [
        ("drift", "Passband shift / insertion loss", 50.0),
        ("open_circuit", "Open", 35.0),
        ("short_circuit", "Loss of stopband rejection (short)", 15.0),
    ],
    "mw_splitter_combiner": [
        ("drift", "Amplitude / phase imbalance, isolation loss", 50.0),
        ("open_circuit", "Open on one port", 35.0),
        ("short_circuit", "Short", 15.0),
    ],
    "mw_synthesizer": [
        ("no_output", "Loss of lock / no output", 40.0),
        ("frequency_error", "Frequency error or spurs", 35.0),
        ("phase_noise", "Phase-noise degradation", 20.0),
        ("control", "Control / interface failure", 5.0),
    ],

    # Electrical connections -- fail predominantly open (clause 14.2, no Annex A
    # modes). Bespoke: 100 % open circuit.
    "connection_open": [
        ("open_circuit", "Open circuit", 100.0),
    ],
}

# A.1 is the only environment-dependent table. E2 and E3 SHARE one row.
_A1_BY_ENV: dict[str, str] = {
    "E1": "a1_ic_digital_e1",
    "E2": "a1_ic_digital_e2_e3",
    "E3": "a1_ic_digital_e2_e3",
}

# Mode groups that need a discriminator INPUT rather than resolving directly.
# group -> the input field name it requires.
_NEEDS_INPUT: dict[str, str] = {
    "ic_digital": "environment",
    "a3_led": "package_type",
    "a5_receiver": "package_type",
    "a6_ceramic": "ceramic_class",
    "a6_alu_nonsolid": "nominal_voltage_v",
    "a2_diode_material": "material",
}

# Advisory notes for mappings made by INTERPRETATION rather than a literal row.
_INTERP_REFERENCE_DIODE = (
    "Mapped to the Annex A.2 'Zener diodes' row by interpretation: a reference "
    "diode is a voltage-reference zener. A.2 has no separate reference-diode row."
)
_INTERP_TRIAC = (
    "Mapped to the Annex A.2 'Thyristors' row by interpretation: a triac/diac is "
    "functionally two antiparallel thyristors. A.2 has no separate triac row."
)
_INTERP_GLASS_CAP = (
    "Mapped to the Annex A.6 'Other technologies' row by interpretation: A.6 has "
    "no glass-dielectric row."
)
_INTERP_METAL_OXIDE = (
    "Mapped to the Annex A.7 'High dissipation film resistors' row by "
    "interpretation: metal-oxide is a film resistor rated for high dissipation "
    "(its Table 41 theta_ref of 85 C matches the high-power types)."
)
_INTERP_VARIABLE_CAP = (
    "Mapped to the Annex A.6 'Variable ceramic capacitors, disks' row by "
    "interpretation: the taxonomy leaf is a generic variable capacitor."
)
_INTERP_VARIABLE_RES = (
    "Mapped to the Annex A.7 'Variable (non wirewound cermet potentiometer)' row "
    "by interpretation: the taxonomy leaf is a generic variable resistor."
)
_INTERP_TX_MODULE_850 = (
    "Mapped to the Annex A.4 '0.85 um modules (transmission)' row by "
    "interpretation: GaAs/AlGaAs emitters operate at ~0.85 um."
)
_INTERP_TX_MODULE_1550 = (
    "Mapped to the Annex A.4 '1.3 um / 1.55 um modules' row by interpretation: "
    "InP/InGaAsP emitters operate at 1.3-1.55 um."
)
_INTERP_DISPLAY_LED_WINDOW = (
    "Annex A.3 'with window' column applied: a display LED is viewed directly and "
    "is never fibre-coupled, so the package question does not arise."
)
_INTERP_PHOTOTRANSISTOR_SI = (
    "Mapped to the Annex A.2 'Transistors / Silicon' row: a silicon "
    "phototransistor is a silicon transistor. A.2 tabulates Si and GaAs only."
)
_INTERP_PHOTOTRANSISTOR_NONSI = (
    "Mapped to the Annex A.2 'Transistors / Silicon' row (85/15 short/open) by "
    "product decision: A.2 tabulates only silicon and GaAs transistors, so an "
    "InP or Ge phototransistor has no row of its own; the silicon split is "
    "applied as the closest analogue, not a reading of the standard."
)
_INTERP_RECEIVER_AS_A5 = (
    "Mapped to the Annex A.5 photodiode / receiver-module split (package-"
    "dependent) by product decision. A.5 tabulates photodiodes and detector "
    "modules; a photo-element / solar component is receiver-class but not a "
    "literally tabulated row, so the same package-dependent split is applied as "
    "the closest analogue, not a direct reading of the standard."
)
_INTERP_FIBRE_EDFA_OPEN_SHORT = (
    "Failure-mode split (open 50 / short 50) applied by product decision, "
    "reusing the passive-fibre split. IEC 61709 Annex A does not tabulate modes "
    "for a fibre amplifier (EDFA); this is an engineering assignment, not a "
    "reading of the standard."
)
_INTERP_EMITTER_AS_A3_LED = (
    "Mapped to the Annex A.3 LED split (package-dependent: window vs fibre) by "
    "product decision. A.3 tabulates LEDs / IREDs; a semiconductor optical "
    "amplifier or a modulator is not an LED, but is a fibre-coupled active "
    "optical component, so the LED forward-degradation / open / optical-coupling "
    "split is applied as the closest analogue, not a reading of the standard."
)
_INTERP_ANALOG_IC_AS_A1 = (
    "Mapped to the Annex A.1 (digital IC) failure-mode split by product "
    "decision: IEC 61709 Annex A tabulates failure modes for digital ICs only, "
    "not for analog or analog-HF ICs. The A.1 environment-dependent split "
    "(stuck-at-1 / stuck-at-0 in E1; plus open circuit in E2/E3) is applied as "
    "the closest tabulated analogue and is not a direct reading of the standard "
    "for these types."
)
_INTERP_MICROWAVE_DIODE_MATERIAL = (
    "Annex A.2 splits diode failure modes by semiconductor material (silicon "
    "80/20 short/open; GaAs 95/5). The taxonomy does not record material for "
    "microwave diodes, so it is supplied as a mode-only input; the selected "
    "material chooses the A.2 column. Not a defaulted value: the two columns "
    "differ substantially."
)
_INTERP_GUNN_GAAS = (
    "Mapped to the Annex A.2 'GaAs diodes' row (95/5 short/open): a Gunn "
    "(transferred-electron) diode is inherently GaAs and cannot be silicon, so "
    "no material input is requested."
)
_INTERP_SPECIALIZED_POWER_SEMI_MATERIAL = (
    "Mapped to the Annex A.2 diode failure-mode split by product decision: "
    "'specialized' is a manufacturer-deferred catch-all power semiconductor "
    "(Table 19) with no dedicated Annex A row. The A.2 diode split (silicon "
    "80/20 short/open; GaAs 95/5) is applied by the supplied material as the "
    "closest tabulated analogue -- not a direct reading of the standard, which "
    "does not tabulate modes for an unspecified power semiconductor."
)


# ---------------------------------------------------------------------------
# TRIPLE -> MODE GROUP
# ---------------------------------------------------------------------------
# (component_class, technology, subtype) -> (mode_group, interpretation flags).
# A triple ABSENT from this map has no tabulated modes: outcome 2 (empty modes +
# a flag), never an exception. Written out explicitly rather than generated, so
# every mapping is auditable line by line against the annex.

_MODE_GROUPS: dict[tuple[str, str, str], tuple[str, list[str]]] = {}


def _map(triples: list[tuple[str, str, str]], group: str, flags: Optional[list[str]] = None) -> None:
    """Register a mode group for a list of triples (import-time helper)."""
    for t in triples:
        _MODE_GROUPS[t] = (group, list(flags or []))


# --- A.1: digital ICs -------------------------------------------------------
# Every IC class EXCEPT analog / analog_hf, which Annex A does not tabulate.
# `asic` is included in full per an explicit product decision (including the
# digital_analog_mixed_* and hv_gt_50v leaves).
_DIGITAL_IC_CLASSES = (
    "memory", "microprocessor", "logic", "asic",
    "asic_pld_nonerasable", "asic_pld_erasable",
)

# --- A.1: analog / analog-HF ICs, mapped to the digital split by decision -----
# Annex A tabulates NO analog-IC modes; these leaves fall outside A.1's own
# scope. By product decision they take the SAME environment-dependent A.1 split
# as the digital classes, each carrying an advisory flag so the audit trail
# never passes this off as a direct Annex A reading. Mapped to the `ic_digital`
# group rather than added to _DIGITAL_IC_CLASSES, which must keep meaning
# "digital only". _register_digital_ics() filters on that set, so it leaves these
# entries (and their flag) untouched.
_map([
    ("analog", "bipolar_bifet", "opamp_comparator_voltage_monitor"),
    ("analog", "cmos", "opamp_comparator_voltage_monitor"),
    ("analog", "all_tech", "reference_element"),
    ("analog", "all_tech", "switch_regulator"),
    ("analog", "all_tech", "power_amp_regulator_le_1w"),
    ("analog", "all_tech", "power_amp_regulator_gt_1w"),
    ("analog_hf", "bipolar", "hf_modulator_demod_pll_vco"),
    ("analog_hf", "cmos_bicmos", "hf_modulator_demod_pll_vco"),
    ("analog_hf", "bipolar", "transmitter_receiver"),
    ("analog_hf", "cmos_bicmos", "transmitter_receiver"),
    ("analog_hf", "gaas", "power_amp_receiver"),
], "ic_digital", [_INTERP_ANALOG_IC_AS_A1])

# --- A.2: transistors (silicon) --------------------------------------------
_map([
    ("transistor", "bipolar_universal", "standard"),
    ("transistor", "bipolar_array", "standard"),
    ("transistor", "bipolar_low_power", "standard"),
    ("transistor", "bipolar_power", "standard"),
    ("transistor", "fet", "junction"),
    ("transistor", "fet", "mos"),
    ("transistor", "mos_power", "standard"),
    ("transistor", "bipolar_microwave", "small_signal"),
    ("transistor", "bipolar_microwave", "power"),
    ("transistor", "mosfet_microwave", "small_signal"),
    ("transistor", "mosfet_microwave", "power"),
], "a2_transistor_si")

# --- A.2: transistors (GaAs) ------------------------------------------------
_map([
    ("transistor", "gaas_fet", "low_power"),
    ("transistor", "gaas_fet", "medium_power"),
    ("transistor", "gaas_fet", "high_power"),
], "a2_transistor_gaas")

# --- A.2: diodes (silicon) --------------------------------------------------
# Microwave signal/power diodes are deliberately NOT mapped: A.2 splits Si vs
# GaAs (80/20 vs 95/5) and the taxonomy does not record the material for those
# leaves. Pending a material subtype split, they report "no table" rather than
# guess. Gunn diodes in particular are inherently GaAs, not Si.
_map([
    ("diode", "universal", "standard"),
    ("diode", "schottky", "standard"),
    ("diode", "limiting_suppressor", "standard"),
    ("diode", "hv_rectifier", "standard"),
    ("power_semiconductor", "rectifier", "standard"),
    ("power_semiconductor", "bridge", "standard"),
    ("power_semiconductor", "schottky", "standard"),
], "a2_diode_si")

# --- A.2: microwave diodes (material-dependent) ----------------------------
# A.2 splits diode modes Si (80/20) vs GaAs (95/5); the taxonomy does not record
# material for these leaves, so it is a mode-only input (like package_type for
# LEDs) resolved at compute time via the `a2_diode_material` group. Gunn is the
# one exception: a transferred-electron diode is inherently GaAs, so it is pinned
# to the GaAs row directly and needs no input. `power_semiconductor/specialized`
# is deliberately still unmapped -- it is a manufacturer-deferred catch-all, not
# a diode, so the A.2 diode split does not apply to it; it reports "no table".
_map([
    ("diode", "microwave_signal", "detector"),
    ("diode", "microwave_signal", "capacitance"),
    ("diode", "microwave_signal", "mixer"),
    ("diode", "microwave_signal", "pin"),
    ("diode", "microwave_power", "storage_varactor"),
    ("diode", "microwave_power", "impatt"),
    ("diode", "microwave_power", "pin"),
], "a2_diode_material", [_INTERP_MICROWAVE_DIODE_MATERIAL])
_map([("diode", "microwave_power", "gun")], "a2_diode_gaas", [_INTERP_GUNN_GAAS])
# Specialized power semiconductor -- a Table 19 catch-all with no dedicated Annex
# A row. By product decision it takes the A.2 diode split via the same si/gaas
# material input, each carrying an advisory flag (see above).
_map([("power_semiconductor", "specialized", "standard")], "a2_diode_material",
     [_INTERP_SPECIALIZED_POWER_SEMI_MATERIAL])

_INTERP_LIGHT_BARRIER_AS_OPTOCOUPLER = (
    "Mapped to the Annex A.2 optocoupler split (10/50/40 short/open/drift) by "
    "product decision. A light barrier shares an optocoupler's emitter+detector "
    "construction but has an OPEN optical path, so its obstruction / "
    "contamination / misalignment failures are not captured by this split -- "
    "only the electrical modes are, taken as the optocoupler's."
)
_INTERP_OPTO_PASSIVE_AS_METAL_FILM = (
    "Mapped to the Annex A.7 metal-film resistor split (open 40 / drift 60) by "
    "product decision. IEC 61709 Annex A does not tabulate failure modes for "
    "passive optical components; open circuit (loss of the optical path) and "
    "drift (attenuation / isolation degradation) are applied as the closest "
    "analogue, not a reading of the standard."
)
_INTERP_DCF_OPEN_SHORT = (
    "Failure-mode split (open 50 / short 50) applied by product decision. "
    "IEC 61709 Annex A does not tabulate modes for dispersion-compensating "
    "fibre; this is an engineering assignment, not a reading of the standard."
)
_INTERP_CONNECTOR_OPEN_SHORT = (
    "Connector failure-mode split (open 50 / short 50) applied by product "
    "decision. IEC 61709 Annex A does not tabulate modes for connectors or "
    "passive fibre connections; this is an engineering assignment, not a "
    "reading of the standard."
)
_INTERP_SWITCH_AS_RELAY = (
    "Mapped to the Annex A.7 relay split (open 80 / short 20) by product "
    "decision: a switch / push-button is an electromechanical contact device "
    "with the same open (fails to close) / short (contacts weld) failure modes "
    "as a relay. A.7 tabulates relays but not switches separately."
)
_INTERP_OPTO_SWITCH_AS_RELAY = (
    "Mapped to the Annex A.7 relay split (open 80 / short 20) by product "
    "decision. IEC 61709 Annex A does not tabulate modes for an optical switch; "
    "the relay open/short split is applied as an analogue, not a reading of the "
    "standard."
)
_INTERP_DISPLAY_LCD_VFD = (
    "Failure-mode split (no display 40 / corrupted 30 / frozen 30) applied by "
    "product decision. An LCD / VFD is a passive display (IEC 61709 Eq-20, no "
    "stress model), and Annex A tabulates no modes for it, so these "
    "display-specific modes are an engineering assignment, not a reading of the "
    "standard."
)
_INTERP_HYBRID_RESISTOR_AS_METAL_FILM = (
    "Mapped to the Annex A.7 metal-film resistor split (open 40 / drift 60) by "
    "product decision. A.7 has no thin/thick-film hybrid resistor row; the "
    "metal-film split is applied as the closest analogue, not a reading of the "
    "standard."
)
_INTERP_OTHER_PASSIVE_BESPOKE = (
    "Failure-mode split applied by product decision. IEC 61709 Annex A does not "
    "tabulate modes for this component type (Table 48 gives it no stress model "
    "and no mode split); the modes and percentages are an engineering "
    "assignment, not a reading of the standard."
)
_INTERP_FEEDTHROUGH_AS_CAPACITOR = (
    "Mapped to the Annex A.6 feed-through capacitor split (short 70 / open 30) "
    "by product decision. A.6 tabulates the feed-through CAPACITOR only, not the "
    "filter; the capacitor split is applied to feed-through filters (and to the "
    "deprecated generic feed-through leaf) as the closest analogue."
)
_INTERP_PTC_AS_NTC = (
    "Mapped to the Annex A.6 NTC thermistor split (short 70 / open 10 / drift "
    "20) by product decision. A.6 tabulates the NTC only, and the taxonomy split "
    "PTC out specifically so it would NOT inherit the NTC split -- a PTC's "
    "failure behaviour differs (it tends to fail open / high-resistance). This "
    "override is therefore an approximation, not a reading of the standard."
)
_INTERP_VARISTOR_AS_METAL_FILM = (
    "Mapped to the Annex A.7 metal-film resistor split (open 40 / drift 60) by "
    "product decision. IEC 61709 Annex A does not tabulate modes for a varistor; "
    "the metal-film split is applied as an analogue, not a reading of the "
    "standard. Note a metal-oxide varistor commonly also fails SHORT, which this "
    "split does not represent."
)
_INTERP_LAMP_AS_METAL_FILM = (
    "Mapped to the Annex A.7 metal-film resistor split (open 40 / drift 60) by "
    "product decision. IEC 61709 Annex A does not tabulate modes for lamps; the "
    "metal-film split is applied as an analogue, not a reading of the standard. "
    "Note a lamp predominantly fails OPEN (filament burnout), which this split's "
    "40 % open may under-represent relative to its 60 % drift."
)
_INTERP_MICROWAVE_BESPOKE = (
    "Failure-mode split applied by product decision (engineering judgement). "
    "IEC 61709 Annex A does not tabulate modes for microwave devices (clause "
    "12.2 gives them no stress model), so these modes and percentages are an "
    "engineering assignment, not a reading of the standard."
)
_INTERP_CONNECTION_OPEN = (
    "Failure-mode split (open 100 %) applied by product decision. IEC 61709 "
    "Annex A does not tabulate modes for electrical connections (clause 14.2 "
    "gives them no stress model); an electrical connection fails predominantly "
    "open, so 100 % open circuit is the assigned split, not a reading of the "
    "standard."
)

# --- A.2: zener (+ reference diode by interpretation) ----------------------
_map([
    ("diode", "zener_signal", "voltage_protection"),
    ("diode", "zener_power", "stabilization"),
], "a2_zener")
_map([("diode", "reference", "standard")], "a2_zener", [_INTERP_REFERENCE_DIODE])

# --- A.2: thyristors (+ triac/diac by interpretation) ---------------------
_map([("power_semiconductor", "thyristor", "standard")], "a2_thyristor")
_map([("power_semiconductor", "triac_diac", "standard")], "a2_thyristor", [_INTERP_TRIAC])

# --- A.2: optocouplers (+ light barriers by decision) ----------------------
# Optocouplers take the literal A.2 row. Light barriers share the emitter+
# detector construction but have an OPEN optical path whose obstruction /
# contamination / misalignment failures A.2 does not cover; by product decision
# they take the SAME electrical split, with a flag noting the uncaptured modes.
_map([
    ("opto_coupler", "optocoupler", "bipolar_output"),
    ("opto_coupler", "optocoupler", "fet_output"),
    ("opto_coupler", "optocoupler", "subsequent_electronics"),
    ("opto_coupler", "optocoupler", "subsequent_power_electronics"),
], "a2_optocoupler")
_map([
    ("opto_coupler", "light_barrier", "diode_transistor_output"),
    ("opto_coupler", "light_barrier", "subsequent_electronics"),
], "a2_optocoupler", [_INTERP_LIGHT_BARRIER_AS_OPTOCOUPLER])

# --- A.2: bare laser diodes ------------------------------------------------
_map([
    ("opto_emitter", "laser_diode", "gaas"),
    ("opto_emitter", "laser_diode", "inp"),
], "a2_laser_diode")

# --- A.2: silicon phototransistor -----------------------------------------
_map([("opto_receiver", "phototransistor", "si")], "a2_transistor_si",
     [_INTERP_PHOTOTRANSISTOR_SI])
# InP / Ge phototransistors -> the same silicon split, by decision.
_map([
    ("opto_receiver", "phototransistor", "inp"),
    ("opto_receiver", "phototransistor", "ge"),
], "a2_transistor_si", [_INTERP_PHOTOTRANSISTOR_NONSI])

# --- A.3: LEDs / IREDs (package-dependent) --------------------------------
_map([
    ("opto_emitter", "led", "standard"),
    ("opto_emitter", "ired", "algaas"),
    ("opto_emitter", "ired", "inp"),
], "a3_led")
# SOAs and modulators are not LEDs, but are fibre-coupled active optical parts;
# by decision they take the same package-dependent A.3 split (prompts window /
# fibre), flagged as an analogue.
_map([
    ("opto_emitter", "soa", "gaas"),
    ("opto_emitter", "soa", "inp"),
    ("opto_emitter", "modulator", "inp"),
    ("opto_emitter", "modulator", "linbo3"),
], "a3_led", [_INTERP_EMITTER_AS_A3_LED])
# A display LED is viewed directly -> pinned to the "with window" column.
_map([("opto_emitter", "display_led", "standard")], "a3_led_window_fixed",
     [_INTERP_DISPLAY_LED_WINDOW])
# An LCD / VFD is NOT an LED (passive display, Eq-20). Bespoke display modes.
_map([("opto_emitter", "display_lcd_vfd", "standard")], "display_lcd_vfd",
     [_INTERP_DISPLAY_LCD_VFD])

# --- A.4: laser modules ---------------------------------------------------
_map([
    ("opto_emitter", "laser_pump", "gaas"),
    ("opto_emitter", "laser_pump", "inp"),
], "a4_pump_laser_module")
_map([("opto_emitter", "transmitter_module", "gaas")], "a4_module_transmission_850",
     [_INTERP_TX_MODULE_850])
_map([("opto_emitter", "transmitter_module", "inp")], "a4_laser_module_1300_1550",
     [_INTERP_TX_MODULE_1550])

# --- A.5: photodiodes / receiver modules (package-dependent) --------------
_map([
    ("opto_receiver", "photodiode", "si"),
    ("opto_receiver", "photodiode", "inp"),
    ("opto_receiver", "photodiode", "ge"),
    ("opto_receiver", "detector_module", "si"),
    ("opto_receiver", "detector_module", "inp"),
    ("opto_receiver", "detector_module", "ge"),
], "a5_receiver")
# photo-elements and solar components -> the same A.5 receiver split (still
# package-dependent), by decision. Material is the subtype and does not affect
# the split (A.5 has no material column), so all three materials map alike.
_map([
    ("opto_receiver", "photo_element", "si"),
    ("opto_receiver", "photo_element", "inp"),
    ("opto_receiver", "photo_element", "ge"),
    ("opto_receiver", "solar_component", "si"),
    ("opto_receiver", "solar_component", "inp"),
    ("opto_receiver", "solar_component", "ge"),
], "a5_receiver", [_INTERP_RECEIVER_AS_A5])

# --- A.6: capacitors ------------------------------------------------------
_map([("capacitor", "film", "paper_metallized")], "a6_metallized_film")
_map([
    ("capacitor", "film", "polycarbonate"),
    ("capacitor", "film", "polystyrene_pp_pet"),
], "a6_plastic_paper_rfi")
_map([("capacitor", "glass", "standard")], "a6_other_technologies", [_INTERP_GLASS_CAP])
_map([("capacitor", "mica", "standard")], "a6_mica")
_map([("capacitor", "ceramic", "standard")], "a6_ceramic")
_map([("capacitor", "hybrid", "deposited")], "a6_other_technologies")
_map([("capacitor", "aluminium_electrolytic", "non_solid")], "a6_alu_nonsolid")
_map([("capacitor", "aluminium_electrolytic", "solid")], "a6_alu_solid")
_map([("capacitor", "tantalum_electrolytic", "non_solid")], "a6_tantalum_nonsolid")
_map([("capacitor", "tantalum_electrolytic", "solid")], "a6_tantalum_solid")
_map([("capacitor", "variable", "standard")], "a6_variable_ceramic", [_INTERP_VARIABLE_CAP])

# --- A.6 + bespoke: rows whose operating family is other_passive ----------
# Table 48 BUNDLES PTC+NTC and feed-through capacitors+filters; A.6 tabulates
# only the NTC and only the feed-through CAPACITOR. The rest of Table 48's types
# get no Annex A mode split at all, so the mappings below onto bespoke tables
# (and the PTC/feed-through-filter reuses of the A.6 rows) are product decisions,
# each carrying its own flag.
_map([("other_passive", "thermistor", "ntc")], "a6_ntc_thermistor")
_map([("other_passive", "feedthrough", "capacitor")], "a6_feedthrough_capacitor")
# PTC + the deprecated generic thermistor -> the NTC split (see flag: this
# reverses the taxonomy's intent that a PTC not inherit the NTC split).
_map([
    ("other_passive", "thermistor", "ptc"),
    ("other_passive", "thermistor", "standard"),
], "a6_ntc_thermistor", [_INTERP_PTC_AS_NTC])
# feed-through filter + the deprecated generic feed-through -> capacitor split.
_map([
    ("other_passive", "feedthrough", "filter"),
    ("other_passive", "feedthrough", "standard"),
], "a6_feedthrough_capacitor", [_INTERP_FEEDTHROUGH_AS_CAPACITOR])
# varistor -> metal-film resistor split (see flag: does not represent short).
_map([("other_passive", "varistor", "standard")], "a7_resistor_metal_film",
     [_INTERP_VARISTOR_AS_METAL_FILM])
# Bespoke splits (no Annex A basis).
_map([
    ("other_passive", "ceramic_resonator", "standard"),
    ("other_passive", "crystal", "standard"),
], "resonator_crystal", [_INTERP_OTHER_PASSIVE_BESPOKE])
_map([("other_passive", "crystal_oscillator", "standard")], "crystal_oscillator",
     [_INTERP_OTHER_PASSIVE_BESPOKE])
_map([("other_passive", "filter", "standard")], "passive_filter",
     [_INTERP_OTHER_PASSIVE_BESPOKE])
_map([("other_passive", "fuse", "standard")], "open_welded_85_15",
     [_INTERP_OTHER_PASSIVE_BESPOKE])
_map([("other_passive", "surge_arrester", "standard")], "open_welded_85_15",
     [_INTERP_OTHER_PASSIVE_BESPOKE])
_map([("other_passive", "piezoelectric", "standard")], "piezoelectric",
     [_INTERP_OTHER_PASSIVE_BESPOKE])
_map([("other_passive", "saw_vco", "standard")], "saw_vco",
     [_INTERP_OTHER_PASSIVE_BESPOKE])

# --- A.7: resistors -------------------------------------------------------
# thin/thick-film hybrid resistors have no A.7 row; by product decision they take
# the metal-film split (see flag), rather than staying unmapped.
_map([("resistor", "carbon_film", "standard")], "a7_resistor_carbon_film")
_map([("resistor", "metal_film", "standard")], "a7_resistor_metal_film")
_map([
    ("resistor", "thin_film_hybrid", "standard"),
    ("resistor", "thick_film_hybrid", "standard"),
], "a7_resistor_metal_film", [_INTERP_HYBRID_RESISTOR_AS_METAL_FILM])
_map([("resistor", "metal_oxide", "standard")], "a7_resistor_high_dissipation_film",
     [_INTERP_METAL_OXIDE])
_map([("resistor", "wire_wound", "standard")], "a7_resistor_wire_wound")
_map([("resistor", "network_film", "standard")], "a7_resistor_network")
_map([("resistor", "variable", "standard")], "a7_resistor_variable_cermet",
     [_INTERP_VARIABLE_RES])

# --- Lamps (bespoke: metal-film resistor split by decision) ---------------
# IEC 61709 Annex A tabulates no modes for lamps; by product decision all lamp
# types take the metal-film resistor split (open 40 / drift 60), flagged.
_map([
    ("lamp", "incandescent_signal", "standard"),
    ("lamp", "halogen", "standard"),
    ("lamp", "incandescent_hv_traffic", "standard"),
    ("lamp", "glow", "standard"),
], "a7_resistor_metal_film", [_INTERP_LAMP_AS_METAL_FILM])

# --- Microwave devices (bespoke; all 20 leaves; from the judgement table) --
# family="microwave", lambda = lambda_ref (no stress model, clause 12.2); Annex A
# tabulates no modes. Splits are product decisions, one shared flag.
_map([("microwave", "coaxial_waveguide", "standard")], "mw_coaxial_waveguide",
     [_INTERP_MICROWAVE_BESPOKE])
_map([("microwave", "load", "standard")], "mw_load", [_INTERP_MICROWAVE_BESPOKE])
_map([("microwave", "attenuator_fixed", "standard")], "mw_attenuator_fixed",
     [_INTERP_MICROWAVE_BESPOKE])
_map([("microwave", "attenuator_variable", "standard")], "mw_attenuator_variable",
     [_INTERP_MICROWAVE_BESPOKE])
_map([("microwave", "directional_coupler", "standard")], "mw_directional_coupler",
     [_INTERP_MICROWAVE_BESPOKE])
# Row 6: microwave elements, fixed elements, fixed stubs, RF/microwave passives.
_map([
    ("microwave", "microwave_element", "standard"),
    ("microwave", "fixed_element", "standard"),
    ("microwave", "fixed_stub", "standard"),
    ("microwave", "rf_microwave_passive", "standard"),
], "mw_element_common", [_INTERP_MICROWAVE_BESPOKE])
_map([("microwave", "cavity", "standard")], "mw_cavity", [_INTERP_MICROWAVE_BESPOKE])
# Row 8: tuned stubs, tuned cavities, variable elements.
_map([
    ("microwave", "tuned_stub", "standard"),
    ("microwave", "tuned_cavity", "standard"),
    ("microwave", "variable_element", "standard"),
], "mw_tuned", [_INTERP_MICROWAVE_BESPOKE])
# Row 9: ferrite devices (Tx and Rx), isolator, circulator (the MICROWAVE ones;
# the opto_passive isolator/circulator were mapped separately).
_map([
    ("microwave", "ferrite_transmitter", "standard"),
    ("microwave", "ferrite_receiver", "standard"),
    ("microwave", "isolator", "standard"),
    ("microwave", "circulator", "standard"),
], "mw_ferrite", [_INTERP_MICROWAVE_BESPOKE])
_map([("microwave", "filter", "standard")], "mw_filter", [_INTERP_MICROWAVE_BESPOKE])
_map([("microwave", "splitter_combiner", "standard")], "mw_splitter_combiner",
     [_INTERP_MICROWAVE_BESPOKE])
_map([("microwave", "synthesizer", "standard")], "mw_synthesizer",
     [_INTERP_MICROWAVE_BESPOKE])

# --- Electrical connections (bespoke; all fail open) ----------------------
# family="electrical_connection", lambda = lambda_ref (no stress model, clause
# 14.2); Annex A tabulates no modes. By decision every connection type -> 100 %
# open circuit.
_map([
    ("electrical_connection", "solder", "standard"),
    ("electrical_connection", "wire_bond", "standard"),
    ("electrical_connection", "wire_wrap", "standard"),
    ("electrical_connection", "crimp", "standard"),
    ("electrical_connection", "termi_point", "standard"),
    ("electrical_connection", "press_in", "standard"),
    ("electrical_connection", "insulation_displacement", "standard"),
    ("electrical_connection", "screw", "standard"),
    ("electrical_connection", "clamp", "standard"),
], "connection_open", [_INTERP_CONNECTION_OPEN])

# --- A.7: inductive devices + relays (every leaf; all identical) ----------
_map([
    ("inductor", "emc", "le_3a"),
    ("inductor", "emc", "gt_3a"),
    ("inductor", "low_frequency", "standard"),
    ("inductor", "high_frequency", "standard"),
    ("inductor", "mains_smps_transformer", "standard"),
], "a7_inductive_device")
_map([
    ("relay", "low_current", "standard"),
    ("relay", "general_purpose", "standard"),
    ("relay", "automotive", "standard"),
], "a7_relay")

# --- Passive optical components + connectors (bespoke, no Annex A basis) ----
# Annex A tabulates modes for none of the following; each split below is a
# product decision, flagged as such.
# (3) attenuators / circulator / coupler-splitter / isolator / mux-demux-AWG
#     take the A.7 metal-film resistor split (open 40 / drift 60).
_map([
    ("opto_passive", "attenuator", "standard"),
    ("opto_passive", "circulator", "standard"),
    ("opto_passive", "coupler_splitter", "standard"),
    ("opto_passive", "isolator", "standard"),
    ("opto_passive", "mux_demux_awg", "standard"),
], "a7_resistor_metal_film", [_INTERP_OPTO_PASSIVE_AS_METAL_FILM])
# (4) dispersion-compensating fibre -> open 50 / short 50.
_map([("opto_passive", "dcf", "standard")], "open_short_50_50",
     [_INTERP_DCF_OPEN_SHORT])
# (5) the connector split (open 50 / short 50): the connector FAMILY, and the
#     passive fibre connections that are connector-like (fibre / fibre pigtail /
#     waveguide connector).
_map([
    ("connector", "plugin_no_load", "standard"),
    ("connector", "plugin_under_load", "standard"),
    ("connector", "coaxial_plug", "standard"),
    ("opto_passive", "fibre", "standard"),
    ("opto_passive", "fibre_pigtail", "standard"),
    ("opto_passive", "waveguide_connector", "standard"),
], "open_short_50_50", [_INTERP_CONNECTOR_OPEN_SHORT])
# fibre amplifier (EDFA) -> the same 50/50 passive-fibre split, by decision.
_map([("opto_emitter", "fibre_edfa", "standard")], "open_short_50_50",
     [_INTERP_FIBRE_EDFA_OPEN_SHORT])
# (6) switches (electromechanical: dip/coding, light-current, higher-load) and
#     the optical switch -> the A.7 relay split (open 80 / short 20).
_map([
    ("switch", "dip_fix_coding_foil", "standard"),
    ("switch", "light_current", "standard"),
    ("switch", "higher_load", "standard"),
], "a7_relay", [_INTERP_SWITCH_AS_RELAY])
_map([("opto_passive", "switch", "standard")], "a7_relay",
     [_INTERP_OPTO_SWITCH_AS_RELAY])


# ---------------------------------------------------------------------------
# RESOLUTION + COMPUTATION
# ---------------------------------------------------------------------------

# Direct group -> table aliases for groups that need no discriminator input.
# (A group whose name IS a table id resolves to itself; these are the extras.)
_GROUP_ALIASES: dict[str, str] = {
    "a3_led_window_fixed": "a3_led_window",   # display LED, pinned to "window"
}

_NO_TABLE_FLAG = (
    "IEC 61709 Annex A (Tables A.1-A.7) does not tabulate failure modes for this "
    "component type, so the failure rate is not split into modes. The operating "
    "failure rate is unaffected."
)


@dataclass(frozen=True)
class ModesResult:
    """Outcome of the modes axis for ONE component.

    modes  : the split (empty when Annex A does not tabulate this type).
    detail : audit record -- which table/group/environment produced the split, or
             why none was produced.
    flags  : advisory notes (no-table notice, interpretation notes).
    """
    modes: list[FailureMode]
    detail: dict
    flags: list[str]


def _resolve_table(
    group: str,
    *,
    environment: Environment,
    package_type: Optional[str],
    ceramic_class: Optional[str],
    nominal_voltage_v: Optional[float],
    material: Optional[str],
) -> str:
    """Mode group -> table id, consuming any discriminator input the group needs.

    Raises MissingRequiredInput when a required discriminator is absent or has an
    unrecognised value. Never defaults: the columns differ too much to guess.
    """
    if group == "ic_digital":
        table = _A1_BY_ENV.get(environment)
        if table is None:
            raise MissingRequiredInput(
                "environment",
                f"unknown environment {environment!r}; IEC 61709 Table 1 defines "
                f"E1, E2, E3.",
            )
        return table

    if group in ("a3_led", "a5_receiver"):
        if package_type is None:
            raise MissingRequiredInput(
                "package_type",
                "Annex A splits this component's failure modes by package type "
                "('window' or 'fibre'); the two columns differ substantially, so "
                "the package type must be supplied.",
            )
        if package_type not in ("window", "fibre"):
            raise MissingRequiredInput(
                "package_type",
                f"package_type must be 'window' or 'fibre', got {package_type!r}.",
            )
        base = "a3_led_" if group == "a3_led" else "a5_receiver_"
        return base + package_type

    if group == "a6_ceramic":
        if ceramic_class is None:
            raise MissingRequiredInput(
                "ceramic_class",
                "Annex A.6 splits ceramic capacitors by dielectric class; supply "
                "'class1' (NPO-COG, defined temperature coefficient) or "
                "'class2_3' (X7R-X5R / 5ZU-Y5V-Y4T).",
            )
        if ceramic_class not in ("class1", "class2_3"):
            raise MissingRequiredInput(
                "ceramic_class",
                f"ceramic_class must be 'class1' or 'class2_3', got "
                f"{ceramic_class!r}.",
            )
        return "a6_ceramic_" + ceramic_class

    if group == "a6_alu_nonsolid":
        if nominal_voltage_v is None:
            raise MissingRequiredInput(
                "nominal_voltage_v",
                "Annex A.6 splits non-solid aluminium electrolytic capacitors at "
                "a nominal voltage of 350 V; supply the nominal voltage (V).",
            )
        # The table's own boundary: "< 350 V" and "> 350 V". Exactly 350 V is not
        # a tabulated case; treat it with the lower row and flag nothing here --
        # the choice is documented, and the standard's intent is a low/high split.
        return (
            "a6_alu_nonsolid_lt_350v"
            if nominal_voltage_v <= 350.0
            else "a6_alu_nonsolid_gt_350v"
        )

    if group == "a2_diode_material":
        if material is None:
            raise MissingRequiredInput(
                "material",
                "Annex A.2 splits diode failure modes by semiconductor material; "
                "supply 'si' (silicon, 80/20 short/open) or 'gaas' (95/5). The "
                "two columns differ substantially, so material is not defaulted.",
            )
        if material not in ("si", "gaas"):
            raise MissingRequiredInput(
                "material",
                f"material must be 'si' or 'gaas', got {material!r}.",
            )
        return "a2_diode_si" if material == "si" else "a2_diode_gaas"

    # Groups that name their table directly (or via an alias).
    return _GROUP_ALIASES.get(group, group)


def compute_failure_modes(
    *,
    component_class: str,
    technology: str,
    subtype: str,
    lambda_op: float,
    environment: Environment,
    package_type: Optional[str] = None,
    ceramic_class: Optional[str] = None,
    nominal_voltage_v: Optional[float] = None,
    material: Optional[str] = None,
) -> ModesResult:
    """Split lambda_op into Annex A failure modes.

    Outcome 2 (type not tabulated) returns an EMPTY modes list plus a flag -- it
    is not an error, because lambda_op is independently valid and the standard is
    simply silent. Outcome 3 (missing discriminator input, unknown environment,
    or a table id that does not exist) RAISES.
    """
    key = (component_class, technology, subtype)
    entry = _MODE_GROUPS.get(key)

    if entry is None:
        return ModesResult(
            modes=[],
            detail={
                "status": "no_table",
                "component": list(key),
                "environment": environment,
                "reason": (
                    "no Annex A mode group is defined for this taxonomy triple"
                ),
            },
            flags=[_NO_TABLE_FLAG],
        )

    group, interp_flags = entry
    table_id = _resolve_table(
        group,
        environment=environment,
        package_type=package_type,
        ceramic_class=ceramic_class,
        nominal_voltage_v=nominal_voltage_v,
        material=material,
    )

    rows = _TABLES.get(table_id)
    if rows is None:
        # OUR data defect (a group pointing at a table that does not exist), not
        # a user situation -- fail loudly rather than silently emitting no modes.
        raise MissingRequiredInput(
            "mode_table",
            f"mode group {group!r} resolved to unknown Annex A table "
            f"{table_id!r}; this is a defect in the failure-mode table data.",
        )

    modes = [
        FailureMode(
            mode=mode,
            label=label,
            percent=percent,
            lambda_mode=lambda_op * percent / 100.0,
        )
        for mode, label, percent in rows
    ]

    detail = {
        "status": "computed",
        "component": list(key),
        "mode_group": group,
        "table": table_id,
        # Recorded for every component even though only A.1 varies by it, so the
        # audit trail always states the environment the analysis ran under.
        "environment": environment,
        "environment_applies": group == "ic_digital",
        "percent_total": sum(p for _, _, p in rows),
    }
    if package_type is not None:
        detail["package_type"] = package_type
    if ceramic_class is not None:
        detail["ceramic_class"] = ceramic_class
    if nominal_voltage_v is not None:
        detail["nominal_voltage_v"] = nominal_voltage_v
    if material is not None:
        detail["material"] = material

    return ModesResult(modes=modes, detail=detail, flags=list(interp_flags))


def is_tabulated(component_class: str, technology: str, subtype: str) -> bool:
    """Whether Annex A tabulates modes for this triple. Lets the API advertise
    which components can produce a split (and which mode-only inputs they need)
    without computing anything."""
    return (component_class, technology, subtype) in _MODE_GROUPS


def required_mode_input(component_class: str, technology: str, subtype: str) -> Optional[str]:
    """The mode-only input this triple requires ('package_type', 'ceramic_class',
    'nominal_voltage_v'), or None. 'environment' is excluded: it comes from the
    document, not the component."""
    entry = _MODE_GROUPS.get((component_class, technology, subtype))
    if entry is None:
        return None
    needed = _NEEDS_INPUT.get(entry[0])
    return None if needed == "environment" else needed


def tabulated_modes(
    *,
    component_class: str,
    technology: str,
    subtype: str,
    environment: Optional[Environment] = None,
    package_type: Optional[str] = None,
    ceramic_class: Optional[str] = None,
    nominal_voltage_v: Optional[float] = None,
    material: Optional[str] = None,
) -> list[dict]:
    """The Annex A failure modes tabulated for this component's RESOLVED table,
    as ``[{"mode", "label", "defaultPercent"}]`` in table order.

    This is the advertise-don't-compute counterpart of compute_failure_modes:
    it lists what modes the standard tabulates for a component (so the UI can
    offer them for Add-failure-mode), without apportioning lambda_op. It returns
    ``[]`` -- never raises -- in two cases the caller treats identically ("this
    part has no from-standard modes to offer"):
      - the taxonomy triple is not mapped (outcome 2: the standard is silent);
      - a discriminator the table splits on (environment for A.1, package for
        A.3/A.5, ceramic class or the 350 V boundary for A.6, si/gaas for the
        microwave-diode rows) is absent, so the SPECIFIC table cannot be pinned.
        Pass the discriminators from the component's stored request to resolve
        them; a computed component already carries every one it needs.

    `defaultPercent` is the table's own share for that mode. It is a suggestion
    the caller may keep or override -- adding a mode does not renormalise the
    component's split, so these need not sum to 100 once the user edits them.
    """
    entry = _MODE_GROUPS.get((component_class, technology, subtype))
    if entry is None:
        return []
    group, _flags = entry
    try:
        table_id = _resolve_table(
            group,
            environment=environment,
            package_type=package_type,
            ceramic_class=ceramic_class,
            nominal_voltage_v=nominal_voltage_v,
            material=material,
        )
    except MissingRequiredInput:
        return []
    rows = _TABLES.get(table_id) or []
    return [
        {"mode": mode, "label": label, "defaultPercent": percent}
        for mode, label, percent in rows
    ]


# ---------------------------------------------------------------------------
# IMPORT-TIME VALIDATION -- fail loud on a data defect, never at request time
# ---------------------------------------------------------------------------

def _validate() -> None:
    """Three invariants, all checked when this module is imported:

    1. Every table's percentages sum to 100 (a transcription slip is otherwise
       invisible -- it would just silently mis-split a failure rate).
    2. Every mode group resolves to a real table (directly, via an alias, or via
       a discriminator branch), so no mapping can point at nothing.
    3. Every mapped triple EXISTS in the live taxonomy. This is what keeps this
       module honest across taxonomy edits: rename or remove a leaf and the
       import fails here instead of that component silently losing its modes.
    """
    # 1. sums
    for table_id, rows in _TABLES.items():
        total = sum(p for _, _, p in rows)
        if abs(total - 100.0) > 1e-9:
            raise AssertionError(
                f"Annex A table {table_id!r} percentages sum to {total}, not 100."
            )
        keys = [m for m, _, _ in rows]
        if len(keys) != len(set(keys)):
            raise AssertionError(f"Annex A table {table_id!r} has duplicate mode keys.")

    # 2. every group resolves
    reachable = set(_TABLES)
    for group, _flags in _MODE_GROUPS.values():
        if group in _NEEDS_INPUT:
            continue  # resolved by a discriminator branch, exercised by tests
        target = _GROUP_ALIASES.get(group, group)
        if target not in reachable:
            raise AssertionError(
                f"mode group {group!r} does not resolve to a known Annex A table."
            )

    # 3. every mapped triple exists in the taxonomy
    from app.engine.taxonomy import _TAXONOMY

    missing = sorted(k for k in _MODE_GROUPS if k not in _TAXONOMY)
    if missing:
        raise AssertionError(
            f"failure-mode map references {len(missing)} taxonomy triple(s) that "
            f"do not exist: {missing[:5]}{'...' if len(missing) > 5 else ''}. "
            f"Either the taxonomy changed or the map is wrong."
        )


# Register the digital-IC classes now that the map helper exists, then validate.
def _register_digital_ics() -> None:
    """Map every IC leaf whose class is digital to A.1. Generated from the
    taxonomy so a new digital IC leaf is covered automatically; analog and
    analog_hf are excluded because Annex A tabulates no analog-IC modes."""
    from app.engine.taxonomy import _TAXONOMY

    for key, row in _TAXONOMY.items():
        if row.get("family") != "ic":
            continue
        if key[0] in _DIGITAL_IC_CLASSES:
            _MODE_GROUPS.setdefault(key, ("ic_digital", []))


_register_digital_ics()
_validate()