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
    "phototransistor is a silicon transistor. A.2 tabulates Si and GaAs only, so "
    "InP and Ge phototransistors have no tabulated modes."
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

# --- A.2: zener (+ reference diode by interpretation) ----------------------
_map([
    ("diode", "zener_signal", "voltage_protection"),
    ("diode", "zener_power", "stabilization"),
], "a2_zener")
_map([("diode", "reference", "standard")], "a2_zener", [_INTERP_REFERENCE_DIODE])

# --- A.2: thyristors (+ triac/diac by interpretation) ---------------------
_map([("power_semiconductor", "thyristor", "standard")], "a2_thyristor")
_map([("power_semiconductor", "triac_diac", "standard")], "a2_thyristor", [_INTERP_TRIAC])

# --- A.2: optocouplers -----------------------------------------------------
# Light barriers are NOT mapped: although the construction is the same
# emitter+detector pair, a light barrier has an OPEN optical path with failure
# modes (obstruction, contamination, misalignment) that A.2 does not cover.
_map([
    ("opto_coupler", "optocoupler", "bipolar_output"),
    ("opto_coupler", "optocoupler", "fet_output"),
    ("opto_coupler", "optocoupler", "subsequent_electronics"),
    ("opto_coupler", "optocoupler", "subsequent_power_electronics"),
], "a2_optocoupler")

# --- A.2: bare laser diodes ------------------------------------------------
_map([
    ("opto_emitter", "laser_diode", "gaas"),
    ("opto_emitter", "laser_diode", "inp"),
], "a2_laser_diode")

# --- A.2: silicon phototransistor -----------------------------------------
_map([("opto_receiver", "phototransistor", "si")], "a2_transistor_si",
     [_INTERP_PHOTOTRANSISTOR_SI])

# --- A.3: LEDs / IREDs (package-dependent) --------------------------------
_map([
    ("opto_emitter", "led", "standard"),
    ("opto_emitter", "ired", "algaas"),
    ("opto_emitter", "ired", "inp"),
], "a3_led")
# A display LED is viewed directly -> pinned to the "with window" column.
_map([("opto_emitter", "display_led", "standard")], "a3_led_window_fixed",
     [_INTERP_DISPLAY_LED_WINDOW])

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

# --- A.6: rows whose operating family is other_passive --------------------
# Table 48 BUNDLES PTC+NTC and feed-through capacitors+filters; A.6 tabulates
# only the NTC and only the feed-through CAPACITOR. Hence the specific subtypes
# (the deprecated "standard" leaves stay unmapped -- an old row's true type is
# unknowable, so it correctly reports "no table").
_map([("other_passive", "thermistor", "ntc")], "a6_ntc_thermistor")
_map([("other_passive", "feedthrough", "capacitor")], "a6_feedthrough_capacitor")

# --- A.7: resistors -------------------------------------------------------
# thin_film_hybrid / thick_film_hybrid are NOT mapped: A.7 has no hybrid row and
# the candidates (metal film vs high dissipation vs cermet) disagree materially.
_map([("resistor", "carbon_film", "standard")], "a7_resistor_carbon_film")
_map([("resistor", "metal_film", "standard")], "a7_resistor_metal_film")
_map([("resistor", "metal_oxide", "standard")], "a7_resistor_high_dissipation_film",
     [_INTERP_METAL_OXIDE])
_map([("resistor", "wire_wound", "standard")], "a7_resistor_wire_wound")
_map([("resistor", "network_film", "standard")], "a7_resistor_network")
_map([("resistor", "variable", "standard")], "a7_resistor_variable_cermet",
     [_INTERP_VARIABLE_RES])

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