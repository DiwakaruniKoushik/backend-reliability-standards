# app/engine/taxonomy.py
"""
IEC 61709:2017 component taxonomy -- Tables 5-9 (ICs), Tables 16-19 (discrete
semiconductors), and Tables 25-29 (optoelectronic components) encoded as data.
Phase 1 source of truth; later moves to MongoDB behind the SAME lookup()
interface (see engine/ports.py), so nothing that reads a row changes.

WHAT A ROW CARRIES
    family           : the plugin that computes this row (see engine/registry.py).
                       "ic" / "discrete_semi" / "optoelectronic". No default: an
                       untagged row is a data defect and fails loudly at dispatch.
    theta_ref        : reference (junction) temperature in deg C, from the table.
                       Includes reference self-heating on a 40 C ambient basis.
                       None means the standard defers to the manufacturer (or the
                       leaf is passive and theta_ref is moot): a "table" theta_ref
                       choice on a None-theta_ref row is an error (guarded in
                       stages/operating/iec61709.py) unless the leaf is passive.
    constant_set     : names the (A, Ea1, Ea2) / Ea1 set. Value space is
                       FAMILY-LOCAL (the plugin decodes it); family dispatches
                       first so disjoint strings never collide:
                         IC (ic.py):        "general" / "special"
                         Discrete:          "transistor_hf_diode" / "diode_power"
                         Opto:              Ea1 keys (rx_si/rx_inp/rx_ge, led,
                                            ired_algaas/ired_inp, laser_gaas/
                                            laser_inp, optocoupler, waveguide,
                                            transceiver) OR None for passive Eq-20
                                            (no temperature dependence).
    voltage_spec     : the pi_U switch, tagged:
                         {"kind": "absolute", "u_ref": 5.0}        -> CMOS pi_U
                         {"kind": "ratio", "value": 0.7}           -> analog pi_U
                         {"kind": "ratio_transistor", "value": 0.5}-> transistor /
                                                                      phototransistor pi_U
                         None -> pi_U = 1.
    current_spec     : the pi_I switch (OPTO ONLY), tagged:
                         {"kind": "ratio_led", "value": 0.5} -> LED/IRED pi_I
                         None / absent -> pi_I = 1.
    flags            : OPTIONAL advisory notes surfaced in the breakdown.
    deprecated       : OPTIONAL. True = resolvable for STORED rows, but hidden
                       from the taxonomy dropdown so new components cannot
                       select it. Used where a leaf was split into more specific
                       ones (see other_passive).

KEYING
    Rows keyed on (component_class, technology, subtype). Slot 2 is the
    reference-conditions discriminator; slot 3 (subtype) captures leaf splits
    (IC memory types, discrete microwave leaves, opto MATERIAL). For opto,
    material lives in the subtype (Si/InP/Ge receivers; GaAs/InP lasers), so the
    user picks material via the existing subtype dropdown.

TRANSCRIPTION NOTE
    Every theta_ref / constant_set / voltage_spec / current_spec is transcribed
    by hand from the table images. Eyeball each against your copy of the standard.
"""

from __future__ import annotations

from typing import Optional, TypedDict


class VoltageAbsolute(TypedDict):
    kind: str      # "absolute"
    u_ref: float   # volts


class VoltageRatio(TypedDict):
    kind: str      # "ratio" | "ratio_transistor" | "ratio_led"
    value: float   # U_ref/U_rat or I_ref/I_rat


VoltageSpec = Optional[dict]


class TaxonomyRow(TypedDict, total=False):
    # required
    family: str                 # "ic" | "discrete_semi" | "optoelectronic"
    theta_ref: Optional[float]  # deg C; None = defer to manufacturer / passive
    constant_set: Optional[str]  # family-local; None = opto passive Eq-20
    voltage_spec: VoltageSpec
    # optional
    current_spec: VoltageSpec   # opto LED/IRED only
    flags: list[str]            # advisory notes surfaced in the breakdown
    deprecated: bool            # True = resolvable for STORED rows, but hidden
                                # from the taxonomy dropdown so new components
                                # cannot select it. Used where a leaf was split
                                # into more specific ones (see other_passive).


def _absolute(u_ref: float) -> VoltageAbsolute:
    return {"kind": "absolute", "u_ref": u_ref}


def _ratio(value: float) -> VoltageRatio:
    return {"kind": "ratio", "value": value}


def _ratio_transistor(value: float = 0.5) -> VoltageRatio:
    """Transistor / phototransistor pi_U ratio spec (Table 20 / Table 30:
    U_ref/U_rat = 0.5). Routes to pi_u_transistor."""
    return {"kind": "ratio_transistor", "value": value}


def _ratio_led(value: float = 0.5) -> VoltageRatio:
    """LED / IRED pi_I current ratio spec (Table 32: I_ref/I_rat = 0.5).
    Routes to optoelectronic.pi_i."""
    return {"kind": "ratio_led", "value": value}


# Shared IC voltage specs.
_ANALOG = _ratio(0.7)          # U_ref/U_rat = 0.7 (Table 8, Table 10).
_CMOS_5V = _absolute(5.0)      # U_ref = 5 V (Table 7).
# Shared discrete / opto specs.
_TRANSISTOR = _ratio_transistor(0.5)  # all transistor + phototransistor rows.
_LED_CURRENT = _ratio_led(0.5)        # all LED / IRED rows.
# Capacitor fixed-type pi_U: the ratio spec carries NO value -- the capacitor
# plugin looks up per-type (C2, C3, U_ref/U_rat) by constant_set (CAP_PI_U).
_RATIO_CAP = {"kind": "ratio_cap"}   # all fixed-capacitor rows; variable caps use None.

# Advisory flag text.
_ZENER_NOTE_A = (
    "Per Table 18 note-a (voltage-protection use), compute theta_op WITHOUT "
    "accounting for self-heating (theta_ref = 40 C basis)."
)
_EQ20_PASSIVE_NOTE = (
    "No temperature or stress dependence per IEC 61709 Eq (20) (passive optical "
    "component / no defensible activation energy); lambda_op = lambda_ref."
)


# The taxonomy. Key = (component_class, technology, subtype).
_TAXONOMY: dict[tuple[str, str, str], TaxonomyRow] = {

    # =====================================================================
    # ========================  INTEGRATED CIRCUITS  ======================
    # =====================================================================

    # === Table 5 -- Memory ===============================================
    ("memory", "bipolar", "ram_fifo_static"):
        {"family": "ic", "theta_ref": 75.0, "constant_set": "general", "voltage_spec": None},
    ("memory", "bipolar", "prom"):
        {"family": "ic", "theta_ref": 75.0, "constant_set": "general", "voltage_spec": None},
    ("memory", "mos_cmos_bicmos", "ram_dynamic"):
        {"family": "ic", "theta_ref": 55.0, "constant_set": "general", "voltage_spec": None},
    ("memory", "mos_cmos_bicmos", "ram_fifo_static_slow_ge_30ns"):
        {"family": "ic", "theta_ref": 55.0, "constant_set": "general", "voltage_spec": None},
    ("memory", "mos_cmos_bicmos", "ram_fifo_static_fast_lt_30ns"):
        {"family": "ic", "theta_ref": 55.0, "constant_set": "general", "voltage_spec": None},
    ("memory", "mos_cmos_bicmos", "rom_mask"):
        {"family": "ic", "theta_ref": 55.0, "constant_set": "general", "voltage_spec": None},
    ("memory", "mos_cmos_bicmos", "eprom_otprom"):
        {"family": "ic", "theta_ref": 55.0, "constant_set": "special", "voltage_spec": None},
    ("memory", "mos_cmos_bicmos", "flash"):
        {"family": "ic", "theta_ref": 55.0, "constant_set": "special", "voltage_spec": None},
    ("memory", "mos_cmos_bicmos", "eeprom_earom"):
        {"family": "ic", "theta_ref": 55.0, "constant_set": "special", "voltage_spec": None},

    # === Table 6 -- uP / peripherals / uC / signal processors ============
    ("microprocessor", "bipolar", "all"):
        {"family": "ic", "theta_ref": 70.0, "constant_set": "general", "voltage_spec": None},
    ("microprocessor", "nmos", "transistors_le_50000"):
        {"family": "ic", "theta_ref": 70.0, "constant_set": "general", "voltage_spec": None},
    ("microprocessor", "nmos", "transistors_gt_50000"):
        {"family": "ic", "theta_ref": 90.0, "constant_set": "general", "voltage_spec": None},
    ("microprocessor", "cmos", "transistors_le_5000"):
        {"family": "ic", "theta_ref": 50.0, "constant_set": "general", "voltage_spec": None},
    ("microprocessor", "cmos", "transistors_5000_to_50000"):
        {"family": "ic", "theta_ref": 60.0, "constant_set": "general", "voltage_spec": None},
    ("microprocessor", "cmos", "transistors_50000_to_500000"):
        {"family": "ic", "theta_ref": 80.0, "constant_set": "general", "voltage_spec": None},
    ("microprocessor", "cmos", "transistors_gt_500000"):
        {"family": "ic", "theta_ref": 90.0, "constant_set": "general", "voltage_spec": None},
    ("microprocessor", "bicmos", "all"):
        {"family": "ic", "theta_ref": 75.0, "constant_set": "general", "voltage_spec": None},

    # === Table 7 -- Digital logic families & bus interfaces ==============
    ("logic", "bipolar", "ttl_ls_als_s_f_logic"):
        {"family": "ic", "theta_ref": 45.0, "constant_set": "general", "voltage_spec": None},
    ("logic", "bipolar", "bus_interface"):
        {"family": "ic", "theta_ref": 55.0, "constant_set": "general", "voltage_spec": None},
    ("logic", "bipolar", "ttl_s_logic_plus_bus"):
        {"family": "ic", "theta_ref": 80.0, "constant_set": "general", "voltage_spec": None},
    ("logic", "bipolar", "ecl_10000"):
        {"family": "ic", "theta_ref": 65.0, "constant_set": "general", "voltage_spec": None},
    ("logic", "bipolar", "ecl_100000"):
        {"family": "ic", "theta_ref": 70.0, "constant_set": "general", "voltage_spec": None},
    ("logic", "bipolar", "ecl_10lv_e_l_100lv_e_i_p"):
        {"family": "ic", "theta_ref": 75.0, "constant_set": "general", "voltage_spec": None},
    ("logic", "cmos", "logic_analog_switch_bus"):
        {"family": "ic", "theta_ref": 45.0, "constant_set": "general", "voltage_spec": _CMOS_5V},
    ("logic", "cmos", "bus_interface_gtl"):
        {"family": "ic", "theta_ref": 50.0, "constant_set": "general", "voltage_spec": _CMOS_5V},
    ("logic", "cmos", "bus_driver_receiver"):
        {"family": "ic", "theta_ref": 55.0, "constant_set": "general", "voltage_spec": _CMOS_5V},
    ("logic", "bicmos", "logic"):
        {"family": "ic", "theta_ref": 45.0, "constant_set": "general", "voltage_spec": _CMOS_5V},
    ("logic", "bicmos", "bus_interface_abt_bct"):
        {"family": "ic", "theta_ref": 50.0, "constant_set": "general", "voltage_spec": None},
    ("logic", "bicmos", "bus_interface_lvt_alvt"):
        {"family": "ic", "theta_ref": 50.0, "constant_set": "general", "voltage_spec": None},
    ("logic", "bicmos", "bus_interface_gtl"):
        {"family": "ic", "theta_ref": 50.0, "constant_set": "general", "voltage_spec": None},
    ("logic", "bicmos", "bus_interface_btl_etl"):
        {"family": "ic", "theta_ref": 95.0, "constant_set": "general", "voltage_spec": None},
    ("logic", "bicmos", "bus_driver_receiver"):
        {"family": "ic", "theta_ref": 55.0, "constant_set": "general", "voltage_spec": None},

    # === Table 8 -- Analog ICs ===========================================
    ("analog", "bipolar_bifet", "opamp_comparator_voltage_monitor"):
        {"family": "ic", "theta_ref": 55.0, "constant_set": "general", "voltage_spec": _ANALOG},
    ("analog", "cmos", "opamp_comparator_voltage_monitor"):
        {"family": "ic", "theta_ref": 45.0, "constant_set": "general", "voltage_spec": _ANALOG},
    ("analog", "all_tech", "reference_element"):
        {"family": "ic", "theta_ref": 45.0, "constant_set": "general", "voltage_spec": _ANALOG},
    ("analog", "all_tech", "switch_regulator"):
        {"family": "ic", "theta_ref": 55.0, "constant_set": "general", "voltage_spec": _ANALOG},
    ("analog", "all_tech", "power_amp_regulator_le_1w"):
        {"family": "ic", "theta_ref": 70.0, "constant_set": "general", "voltage_spec": _ANALOG},
    ("analog", "all_tech", "power_amp_regulator_gt_1w"):
        {"family": "ic", "theta_ref": 90.0, "constant_set": "general", "voltage_spec": _ANALOG},
    ("analog_hf", "bipolar", "hf_modulator_demod_pll_vco"):
        {"family": "ic", "theta_ref": 65.0, "constant_set": "general", "voltage_spec": None},
    ("analog_hf", "cmos_bicmos", "hf_modulator_demod_pll_vco"):
        {"family": "ic", "theta_ref": 45.0, "constant_set": "general", "voltage_spec": None},
    ("analog_hf", "bipolar", "transmitter_receiver"):
        {"family": "ic", "theta_ref": 70.0, "constant_set": "general", "voltage_spec": None},
    ("analog_hf", "cmos_bicmos", "transmitter_receiver"):
        {"family": "ic", "theta_ref": 45.0, "constant_set": "general", "voltage_spec": None},
    ("analog_hf", "gaas", "power_amp_receiver"):
        {"family": "ic", "theta_ref": 80.0, "constant_set": "general", "voltage_spec": None},

    # === Table 9 -- Application-specific ICs (ASICs) =====================
    ("asic", "bipolar", "ttl"):
        {"family": "ic", "theta_ref": 55.0, "constant_set": "general", "voltage_spec": None},
    ("asic", "bipolar", "ecl"):
        {"family": "ic", "theta_ref": 70.0, "constant_set": "general", "voltage_spec": None},
    ("asic", "bipolar", "hv_gt_50v"):
        {"family": "ic", "theta_ref": 80.0, "constant_set": "general", "voltage_spec": None},
    ("asic", "nmos", "all"):
        {"family": "ic", "theta_ref": 55.0, "constant_set": "general", "voltage_spec": None},
    ("asic", "cmos_bicmos", "digital_analog_mixed_le_50m"):
        {"family": "ic", "theta_ref": 55.0, "constant_set": "general", "voltage_spec": None},
    ("asic", "cmos_bicmos", "digital_analog_mixed_50m_to_50e6"):
        {"family": "ic", "theta_ref": 70.0, "constant_set": "general", "voltage_spec": None},
    ("asic", "cmos_bicmos", "digital_analog_mixed_gt_50e6"):
        {"family": "ic", "theta_ref": 80.0, "constant_set": "general", "voltage_spec": None},
    ("asic", "cmos_bicmos", "hv_gt_50v"):
        {"family": "ic", "theta_ref": 75.0, "constant_set": "general", "voltage_spec": None},
    ("asic_pld_nonerasable", "bipolar", "ttl"):
        {"family": "ic", "theta_ref": 80.0, "constant_set": "general", "voltage_spec": None},
    ("asic_pld_nonerasable", "bipolar", "ecl"):
        {"family": "ic", "theta_ref": 85.0, "constant_set": "general", "voltage_spec": None},
    ("asic_pld_nonerasable", "cmos", "antifuses"):
        {"family": "ic", "theta_ref": 80.0, "constant_set": "general", "voltage_spec": None},
    ("asic_pld_erasable", "nmos_cmos", "ram_basis"):
        {"family": "ic", "theta_ref": 80.0, "constant_set": "general", "voltage_spec": None},
    ("asic_pld_erasable", "nmos_cmos", "eprom_basis_le_5000"):
        {"family": "ic", "theta_ref": 70.0, "constant_set": "special", "voltage_spec": None},
    ("asic_pld_erasable", "nmos_cmos", "eeprom_basis_gt_5000"):
        {"family": "ic", "theta_ref": 80.0, "constant_set": "special", "voltage_spec": None},
    ("asic_pld_erasable", "nmos_cmos", "flash_eprom"):
        {"family": "ic", "theta_ref": 80.0, "constant_set": "special", "voltage_spec": None},

    # =====================================================================
    # ====================  DISCRETE SEMICONDUCTORS  ======================
    # =====================================================================

    # === Table 16 -- Transistors, common, low frequency ==================
    ("transistor", "bipolar_universal", "standard"):
        {"family": "discrete_semi", "theta_ref": 55.0, "constant_set": "transistor_hf_diode", "voltage_spec": _TRANSISTOR},
    ("transistor", "bipolar_array", "standard"):
        {"family": "discrete_semi", "theta_ref": 55.0, "constant_set": "transistor_hf_diode", "voltage_spec": _TRANSISTOR},
    ("transistor", "bipolar_low_power", "standard"):
        {"family": "discrete_semi", "theta_ref": 85.0, "constant_set": "transistor_hf_diode", "voltage_spec": _TRANSISTOR},
    ("transistor", "bipolar_power", "standard"):
        {"family": "discrete_semi", "theta_ref": 100.0, "constant_set": "transistor_hf_diode", "voltage_spec": _TRANSISTOR},
    ("transistor", "fet", "junction"):
        {"family": "discrete_semi", "theta_ref": 55.0, "constant_set": "transistor_hf_diode", "voltage_spec": _TRANSISTOR},
    ("transistor", "fet", "mos"):
        {"family": "discrete_semi", "theta_ref": 55.0, "constant_set": "transistor_hf_diode", "voltage_spec": _TRANSISTOR},
    ("transistor", "mos_power", "standard"):
        {"family": "discrete_semi", "theta_ref": 100.0, "constant_set": "transistor_hf_diode", "voltage_spec": _TRANSISTOR},

    # === Table 17 -- Transistors, microwave (RF > 800 MHz) ===============
    ("transistor", "bipolar_microwave", "small_signal"):
        {"family": "discrete_semi", "theta_ref": 55.0, "constant_set": "transistor_hf_diode", "voltage_spec": _TRANSISTOR},
    ("transistor", "bipolar_microwave", "power"):
        {"family": "discrete_semi", "theta_ref": 125.0, "constant_set": "transistor_hf_diode", "voltage_spec": _TRANSISTOR},
    ("transistor", "gaas_fet", "low_power"):
        {"family": "discrete_semi", "theta_ref": 95.0, "constant_set": "transistor_hf_diode", "voltage_spec": _TRANSISTOR},
    ("transistor", "gaas_fet", "medium_power"):
        {"family": "discrete_semi", "theta_ref": 110.0, "constant_set": "transistor_hf_diode", "voltage_spec": _TRANSISTOR},
    ("transistor", "gaas_fet", "high_power"):
        {"family": "discrete_semi", "theta_ref": 145.0, "constant_set": "transistor_hf_diode", "voltage_spec": _TRANSISTOR},
    ("transistor", "mosfet_microwave", "small_signal"):
        {"family": "discrete_semi", "theta_ref": 55.0, "constant_set": "transistor_hf_diode", "voltage_spec": _TRANSISTOR},
    ("transistor", "mosfet_microwave", "power"):
        {"family": "discrete_semi", "theta_ref": 125.0, "constant_set": "transistor_hf_diode", "voltage_spec": _TRANSISTOR},

    # === Table 18 -- Diodes ==============================================
    ("diode", "universal", "standard"):
        {"family": "discrete_semi", "theta_ref": 55.0, "constant_set": "diode_power", "voltage_spec": None},
    ("diode", "schottky", "standard"):
        {"family": "discrete_semi", "theta_ref": 55.0, "constant_set": "diode_power", "voltage_spec": None},
    ("diode", "limiting_suppressor", "standard"):
        {"family": "discrete_semi", "theta_ref": 40.0, "constant_set": "diode_power", "voltage_spec": None},
    ("diode", "zener_signal", "voltage_protection"):
        {"family": "discrete_semi", "theta_ref": 40.0, "constant_set": "diode_power",
         "voltage_spec": None, "flags": [_ZENER_NOTE_A]},
    ("diode", "zener_power", "stabilization"):
        {"family": "discrete_semi", "theta_ref": 100.0, "constant_set": "diode_power", "voltage_spec": None},
    ("diode", "reference", "standard"):
        {"family": "discrete_semi", "theta_ref": 45.0, "constant_set": "transistor_hf_diode", "voltage_spec": None},
    ("diode", "microwave_signal", "detector"):
        {"family": "discrete_semi", "theta_ref": 45.0, "constant_set": "transistor_hf_diode", "voltage_spec": None},
    ("diode", "microwave_signal", "capacitance"):
        {"family": "discrete_semi", "theta_ref": 45.0, "constant_set": "transistor_hf_diode", "voltage_spec": None},
    ("diode", "microwave_signal", "mixer"):
        {"family": "discrete_semi", "theta_ref": 70.0, "constant_set": "transistor_hf_diode", "voltage_spec": None},
    ("diode", "microwave_signal", "pin"):
        {"family": "discrete_semi", "theta_ref": 55.0, "constant_set": "transistor_hf_diode", "voltage_spec": None},
    ("diode", "microwave_power", "storage_varactor"):
        {"family": "discrete_semi", "theta_ref": 100.0, "constant_set": "transistor_hf_diode", "voltage_spec": None},
    ("diode", "microwave_power", "gun"):
        {"family": "discrete_semi", "theta_ref": 160.0, "constant_set": "transistor_hf_diode", "voltage_spec": None},
    ("diode", "microwave_power", "impatt"):
        {"family": "discrete_semi", "theta_ref": 160.0, "constant_set": "transistor_hf_diode", "voltage_spec": None},
    ("diode", "microwave_power", "pin"):
        {"family": "discrete_semi", "theta_ref": 100.0, "constant_set": "transistor_hf_diode", "voltage_spec": None},
    ("diode", "hv_rectifier", "standard"):
        {"family": "discrete_semi", "theta_ref": 85.0, "constant_set": "diode_power", "voltage_spec": None},

    # === Table 19 -- Power semiconductors ================================
    ("power_semiconductor", "rectifier", "standard"):
        {"family": "discrete_semi", "theta_ref": 70.0, "constant_set": "diode_power", "voltage_spec": None},
    ("power_semiconductor", "bridge", "standard"):
        {"family": "discrete_semi", "theta_ref": 85.0, "constant_set": "diode_power", "voltage_spec": None},
    ("power_semiconductor", "schottky", "standard"):
        {"family": "discrete_semi", "theta_ref": 85.0, "constant_set": "diode_power", "voltage_spec": None},
    ("power_semiconductor", "thyristor", "standard"):
        {"family": "discrete_semi", "theta_ref": 85.0, "constant_set": "diode_power", "voltage_spec": None},
    ("power_semiconductor", "triac_diac", "standard"):
        {"family": "discrete_semi", "theta_ref": 85.0, "constant_set": "diode_power", "voltage_spec": None},
    ("power_semiconductor", "specialized", "standard"):
        {"family": "discrete_semi", "theta_ref": None, "constant_set": "diode_power", "voltage_spec": None},

    # =====================================================================
    # ====================  OPTOELECTRONIC COMPONENTS  ====================
    # family="optoelectronic". pi_T is SINGLE-energy (Table 34 gives Ea1 only;
    # A=1.0, Ea2=None implied). constant_set names the Ea1 key in
    # optoelectronic.OPTO_EA1, or None for passive Eq-20 (no pi_T).
    #   phototransistor -> voltage_spec (pi_U); led/ired -> current_spec (pi_I);
    #   everything else -> neither (pi_T only, or passive if constant_set None).
    # MATERIAL IS THE SUBTYPE (Si/InP/Ge receivers; GaAs/InP lasers).
    # =====================================================================

    # === Table 25 -- Optoelectronic signal receivers =====================
    # Only phototransistor gets pi_U (Flag A). Material split Ea1 Si/InP/Ge.
    ("opto_receiver", "phototransistor", "si"):
        {"family": "optoelectronic", "theta_ref": 45.0, "constant_set": "rx_si", "voltage_spec": _TRANSISTOR},
    ("opto_receiver", "phototransistor", "inp"):
        {"family": "optoelectronic", "theta_ref": 45.0, "constant_set": "rx_inp", "voltage_spec": _TRANSISTOR},
    ("opto_receiver", "phototransistor", "ge"):
        {"family": "optoelectronic", "theta_ref": 45.0, "constant_set": "rx_ge", "voltage_spec": _TRANSISTOR},
    ("opto_receiver", "photodiode", "si"):
        {"family": "optoelectronic", "theta_ref": 45.0, "constant_set": "rx_si", "voltage_spec": None},
    ("opto_receiver", "photodiode", "inp"):
        {"family": "optoelectronic", "theta_ref": 45.0, "constant_set": "rx_inp", "voltage_spec": None},
    ("opto_receiver", "photodiode", "ge"):
        {"family": "optoelectronic", "theta_ref": 45.0, "constant_set": "rx_ge", "voltage_spec": None},
    ("opto_receiver", "photo_element", "si"):
        {"family": "optoelectronic", "theta_ref": 45.0, "constant_set": "rx_si", "voltage_spec": None},
    ("opto_receiver", "photo_element", "inp"):
        {"family": "optoelectronic", "theta_ref": 45.0, "constant_set": "rx_inp", "voltage_spec": None},
    ("opto_receiver", "photo_element", "ge"):
        {"family": "optoelectronic", "theta_ref": 45.0, "constant_set": "rx_ge", "voltage_spec": None},
    ("opto_receiver", "detector_module", "si"):
        {"family": "optoelectronic", "theta_ref": 40.0, "constant_set": "rx_si", "voltage_spec": None},
    ("opto_receiver", "detector_module", "inp"):
        {"family": "optoelectronic", "theta_ref": 40.0, "constant_set": "rx_inp", "voltage_spec": None},
    ("opto_receiver", "detector_module", "ge"):
        {"family": "optoelectronic", "theta_ref": 40.0, "constant_set": "rx_ge", "voltage_spec": None},
    ("opto_receiver", "solar_component", "si"):
        {"family": "optoelectronic", "theta_ref": 40.0, "constant_set": "rx_si", "voltage_spec": None},
    ("opto_receiver", "solar_component", "inp"):
        {"family": "optoelectronic", "theta_ref": 40.0, "constant_set": "rx_inp", "voltage_spec": None},
    ("opto_receiver", "solar_component", "ge"):
        {"family": "optoelectronic", "theta_ref": 40.0, "constant_set": "rx_ge", "voltage_spec": None},

    # === Table 26 -- LEDs, IREDs, lasers, transmitters ===================
    # pi_I on LED + IRED ONLY (Flag B).
    ("opto_emitter", "led", "standard"):
        {"family": "optoelectronic", "theta_ref": 45.0, "constant_set": "led",
         "voltage_spec": None, "current_spec": _LED_CURRENT},
    ("opto_emitter", "ired", "algaas"):
        {"family": "optoelectronic", "theta_ref": 75.0, "constant_set": "ired_algaas",
         "voltage_spec": None, "current_spec": _LED_CURRENT},
    ("opto_emitter", "ired", "inp"):
        {"family": "optoelectronic", "theta_ref": 75.0, "constant_set": "ired_inp",
         "voltage_spec": None, "current_spec": _LED_CURRENT},
    ("opto_emitter", "laser_diode", "gaas"):
        {"family": "optoelectronic", "theta_ref": 75.0, "constant_set": "laser_gaas", "voltage_spec": None},
    ("opto_emitter", "laser_diode", "inp"):
        {"family": "optoelectronic", "theta_ref": 75.0, "constant_set": "laser_inp", "voltage_spec": None},
    ("opto_emitter", "laser_pump", "gaas"):
        {"family": "optoelectronic", "theta_ref": 45.0, "constant_set": "laser_gaas", "voltage_spec": None},
    ("opto_emitter", "laser_pump", "inp"):
        {"family": "optoelectronic", "theta_ref": 45.0, "constant_set": "laser_inp", "voltage_spec": None},
    ("opto_emitter", "transmitter_module", "gaas"):
        {"family": "optoelectronic", "theta_ref": None, "constant_set": "laser_gaas", "voltage_spec": None},
    ("opto_emitter", "transmitter_module", "inp"):
        {"family": "optoelectronic", "theta_ref": None, "constant_set": "laser_inp", "voltage_spec": None},
    ("opto_emitter", "display_led", "standard"):
        {"family": "optoelectronic", "theta_ref": 55.0, "constant_set": "led", "voltage_spec": None},
    ("opto_emitter", "display_lcd_vfd", "standard"):
        {"family": "optoelectronic", "theta_ref": None, "constant_set": None,
         "voltage_spec": None, "flags": [_EQ20_PASSIVE_NOTE]},
    ("opto_emitter", "soa", "gaas"):
        {"family": "optoelectronic", "theta_ref": 45.0, "constant_set": "laser_gaas", "voltage_spec": None},
    ("opto_emitter", "soa", "inp"):
        {"family": "optoelectronic", "theta_ref": 45.0, "constant_set": "laser_inp", "voltage_spec": None},
    ("opto_emitter", "fibre_edfa", "standard"):
        {"family": "optoelectronic", "theta_ref": None, "constant_set": None,
         "voltage_spec": None, "flags": [_EQ20_PASSIVE_NOTE]},
    ("opto_emitter", "modulator", "inp"):
        {"family": "optoelectronic", "theta_ref": 40.0, "constant_set": "laser_inp", "voltage_spec": None},
    ("opto_emitter", "modulator", "linbo3"):
        {"family": "optoelectronic", "theta_ref": 40.0, "constant_set": None,
         "voltage_spec": None, "flags": [_EQ20_PASSIVE_NOTE]},

    # === Table 27 -- Optocouplers and light barriers =====================
    ("opto_coupler", "optocoupler", "bipolar_output"):
        {"family": "optoelectronic", "theta_ref": 55.0, "constant_set": "optocoupler", "voltage_spec": None},
    ("opto_coupler", "optocoupler", "fet_output"):
        {"family": "optoelectronic", "theta_ref": 65.0, "constant_set": "optocoupler", "voltage_spec": None},
    ("opto_coupler", "optocoupler", "subsequent_electronics"):
        {"family": "optoelectronic", "theta_ref": 55.0, "constant_set": "optocoupler", "voltage_spec": None},
    ("opto_coupler", "optocoupler", "subsequent_power_electronics"):
        {"family": "optoelectronic", "theta_ref": 65.0, "constant_set": "optocoupler", "voltage_spec": None},
    ("opto_coupler", "light_barrier", "diode_transistor_output"):
        {"family": "optoelectronic", "theta_ref": 55.0, "constant_set": "optocoupler", "voltage_spec": None},
    ("opto_coupler", "light_barrier", "subsequent_electronics"):
        {"family": "optoelectronic", "theta_ref": 55.0, "constant_set": "optocoupler", "voltage_spec": None},

    # === Table 28 -- Passive optical components ==========================
    # Waveguide connector + fibre pigtail get pi_T (Ea1 0.3, Flag D). Rest passive.
    ("opto_passive", "waveguide_connector", "standard"):
        {"family": "optoelectronic", "theta_ref": 40.0, "constant_set": "waveguide", "voltage_spec": None},
    ("opto_passive", "fibre_pigtail", "standard"):
        {"family": "optoelectronic", "theta_ref": 40.0, "constant_set": "waveguide", "voltage_spec": None},
    ("opto_passive", "fibre", "standard"):
        {"family": "optoelectronic", "theta_ref": 40.0, "constant_set": None,
         "voltage_spec": None, "flags": [_EQ20_PASSIVE_NOTE]},
    ("opto_passive", "dcf", "standard"):
        {"family": "optoelectronic", "theta_ref": 40.0, "constant_set": None,
         "voltage_spec": None, "flags": [_EQ20_PASSIVE_NOTE]},
    ("opto_passive", "isolator", "standard"):
        {"family": "optoelectronic", "theta_ref": 40.0, "constant_set": None,
         "voltage_spec": None, "flags": [_EQ20_PASSIVE_NOTE]},
    ("opto_passive", "circulator", "standard"):
        {"family": "optoelectronic", "theta_ref": 40.0, "constant_set": None,
         "voltage_spec": None, "flags": [_EQ20_PASSIVE_NOTE]},
    ("opto_passive", "mux_demux_awg", "standard"):
        {"family": "optoelectronic", "theta_ref": 40.0, "constant_set": None,
         "voltage_spec": None, "flags": [_EQ20_PASSIVE_NOTE]},
    ("opto_passive", "attenuator", "standard"):
        {"family": "optoelectronic", "theta_ref": 40.0, "constant_set": None,
         "voltage_spec": None, "flags": [_EQ20_PASSIVE_NOTE]},
    ("opto_passive", "switch", "standard"):
        {"family": "optoelectronic", "theta_ref": 40.0, "constant_set": None,
         "voltage_spec": None, "flags": [_EQ20_PASSIVE_NOTE]},
    ("opto_passive", "coupler_splitter", "standard"):
        {"family": "optoelectronic", "theta_ref": 40.0, "constant_set": None,
         "voltage_spec": None, "flags": [_EQ20_PASSIVE_NOTE]},

    # === Table 29 -- Transceivers, transponders, optical sub-equipment ===
    ("opto_transceiver", "transceiver", "sff_sfp"):
        {"family": "optoelectronic", "theta_ref": 40.0, "constant_set": "transceiver", "voltage_spec": None},
    ("opto_transceiver", "transceiver", "xponder_long_haul"):
        {"family": "optoelectronic", "theta_ref": None, "constant_set": "transceiver", "voltage_spec": None},
    ("opto_transceiver", "osa", "standard"):
        {"family": "optoelectronic", "theta_ref": None, "constant_set": "transceiver", "voltage_spec": None},
    ("opto_transceiver", "dispersion_compensator", "standard"):
        {"family": "optoelectronic", "theta_ref": None, "constant_set": "transceiver", "voltage_spec": None},
    ("opto_transceiver", "wavelength_switch", "standard"):
        {"family": "optoelectronic", "theta_ref": None, "constant_set": "transceiver", "voltage_spec": None},
    ("opto_transceiver", "wavelength_blocker", "standard"):
        {"family": "optoelectronic", "theta_ref": None, "constant_set": "transceiver", "voltage_spec": None},
    ("opto_transceiver", "gtc_interrupter", "standard"):
        {"family": "optoelectronic", "theta_ref": 40.0, "constant_set": None,
         "voltage_spec": None, "flags": [_EQ20_PASSIVE_NOTE]},

    # =====================================================================
    # ==========================  CAPACITORS  =============================
    # family="capacitor". lambda = lambda_ref * pi_U * pi_T (Eq 23). theta_ref
    # is 40 C for EVERY capacitor (Table 36). Fixed caps carry voltage_spec
    # {"kind":"ratio_cap"} (plugin looks up C2/C3/U_ref by constant_set);
    # variable caps carry None (pi_U = 1). No current_spec (no pi_I). The
    # constant_set tag keys BOTH CAP_PI_U (Table 37) and CAP_PI_T (Table 39) in
    # capacitor.py. Glass/mica share pi_T but differ in pi_U -> separate leaves.
    # =====================================================================

    # --- Film dielectrics (Table 36/37/39) ---
    ("capacitor", "film", "paper_metallized"):
        {"family": "capacitor", "theta_ref": 40.0, "constant_set": "cap_paper_metallized_film", "voltage_spec": _RATIO_CAP},
    ("capacitor", "film", "polycarbonate"):
        {"family": "capacitor", "theta_ref": 40.0, "constant_set": "cap_polycarbonate", "voltage_spec": _RATIO_CAP},
    ("capacitor", "film", "polystyrene_pp_pet"):
        {"family": "capacitor", "theta_ref": 40.0, "constant_set": "cap_polystyrene_pp_pet", "voltage_spec": _RATIO_CAP},

    # --- Glass, mica (share pi_T, differ in pi_U) ---
    ("capacitor", "glass", "standard"):
        {"family": "capacitor", "theta_ref": 40.0, "constant_set": "cap_glass", "voltage_spec": _RATIO_CAP},
    ("capacitor", "mica", "standard"):
        {"family": "capacitor", "theta_ref": 40.0, "constant_set": "cap_mica", "voltage_spec": _RATIO_CAP},

    # --- Ceramic ---
    ("capacitor", "ceramic", "standard"):
        {"family": "capacitor", "theta_ref": 40.0, "constant_set": "cap_ceramic", "voltage_spec": _RATIO_CAP},

    # --- Deposited (hybrid circuits) ---
    ("capacitor", "hybrid", "deposited"):
        {"family": "capacitor", "theta_ref": 40.0, "constant_set": "cap_hybrid_deposited", "voltage_spec": _RATIO_CAP},

    # --- Aluminium electrolytic (U_ref/U_rat = 0.8) ---
    ("capacitor", "aluminium_electrolytic", "non_solid"):
        {"family": "capacitor", "theta_ref": 40.0, "constant_set": "cap_alu_nonsolid", "voltage_spec": _RATIO_CAP},
    ("capacitor", "aluminium_electrolytic", "solid"):
        {"family": "capacitor", "theta_ref": 40.0, "constant_set": "cap_alu_solid", "voltage_spec": _RATIO_CAP},
    # Polymer electrolyte IS a solid electrolyte (the other being manganese
    # dioxide), so it takes the SAME Table 37/39 constants as `solid` -- identical
    # pi_U, pi_T and theta_ref. This leaf therefore adds NO 61709 physics; it
    # exists solely so IEC 62380 can select its distinct BASE rate (0.6 FIT,
    # section 10.7, against 2.4 for solid). A base-rate discriminator, not a
    # stress-model one. Additive, so components stored against `solid` are
    # untouched.
    ("capacitor", "aluminium_electrolytic", "polymer"):
        {"family": "capacitor", "theta_ref": 40.0, "constant_set": "cap_alu_solid", "voltage_spec": _RATIO_CAP},

    # --- Tantalum electrolytic ---
    ("capacitor", "tantalum_electrolytic", "non_solid"):
        {"family": "capacitor", "theta_ref": 40.0, "constant_set": "cap_tantalum_nonsolid", "voltage_spec": _RATIO_CAP},
    ("capacitor", "tantalum_electrolytic", "solid"):
        {"family": "capacitor", "theta_ref": 40.0, "constant_set": "cap_tantalum_solid", "voltage_spec": _RATIO_CAP},

    # --- Variable (pi_U = 1) ---
    ("capacitor", "variable", "standard"):
        {"family": "capacitor", "theta_ref": 40.0, "constant_set": "cap_variable", "voltage_spec": None},

    # =====================================================================
    # ===========================  RESISTORS  =============================
    # family="resistor". lambda = lambda_ref * pi_T (Eq 26) -- pi_T ONLY, no
    # pi_U/pi_I. ONE constant set "resistor" (Table 42: A=0.873, Ea1=0.16,
    # Ea2=0.44) for all types; rows differ only in theta_ref (Table 41): 55 C
    # most types, 85 C metal-oxide + wire-wound. voltage_spec always None.
    # =====================================================================
    ("resistor", "carbon_film", "standard"):
        {"family": "resistor", "theta_ref": 55.0, "constant_set": "resistor", "voltage_spec": None},
    ("resistor", "metal_film", "standard"):
        {"family": "resistor", "theta_ref": 55.0, "constant_set": "resistor", "voltage_spec": None},
    ("resistor", "thin_film_hybrid", "standard"):
        {"family": "resistor", "theta_ref": 55.0, "constant_set": "resistor", "voltage_spec": None},
    ("resistor", "thick_film_hybrid", "standard"):
        {"family": "resistor", "theta_ref": 55.0, "constant_set": "resistor", "voltage_spec": None},
    ("resistor", "network_film", "standard"):
        {"family": "resistor", "theta_ref": 55.0, "constant_set": "resistor", "voltage_spec": None},
    ("resistor", "metal_oxide", "standard"):
        {"family": "resistor", "theta_ref": 85.0, "constant_set": "resistor", "voltage_spec": None},
    ("resistor", "wire_wound", "standard"):
        {"family": "resistor", "theta_ref": 85.0, "constant_set": "resistor", "voltage_spec": None},
    ("resistor", "variable", "standard"):
        {"family": "resistor", "theta_ref": 55.0, "constant_set": "resistor", "voltage_spec": None},

    # =====================================================================
    # ===============  INDUCTORS, TRANSFORMERS AND COILS  =================
    # family="inductor". lambda = lambda_ref * pi_T (Eq 29) -- pi_T ONLY, no
    # pi_U/pi_I. ONE constant set "inductor" (Table 45: A=0.996, Ea1=0.06,
    # Ea2=1.13) for all types; rows differ only in theta_ref (Table 44):
    # 55 (LF/HF inductors+transformers), 60 (EMC <=3A), 85 (EMC >3A;
    # mains + SMPS transformers). voltage_spec always None.
    # =====================================================================
    ("inductor", "emc", "le_3a"):
        {"family": "inductor", "theta_ref": 60.0, "constant_set": "inductor", "voltage_spec": None},
    ("inductor", "emc", "gt_3a"):
        {"family": "inductor", "theta_ref": 85.0, "constant_set": "inductor", "voltage_spec": None},
    ("inductor", "low_frequency", "standard"):
        {"family": "inductor", "theta_ref": 55.0, "constant_set": "inductor", "voltage_spec": None},
    ("inductor", "high_frequency", "standard"):
        {"family": "inductor", "theta_ref": 55.0, "constant_set": "inductor", "voltage_spec": None},
    ("inductor", "mains_smps_transformer", "standard"):
        {"family": "inductor", "theta_ref": 85.0, "constant_set": "inductor", "voltage_spec": None},

    # =====================================================================
    # ========================  MICROWAVE DEVICES  =======================
    # family="microwave". lambda = lambda_ref -- NO stress factors (Table 47 /
    # clause 12.2: temperature and electrical stress have no impact; no model
    # known). constant_set=None (no pi_T), voltage_spec=None. theta_ref=40 is
    # tabulated but UNUSED (no pi_T to reference). 20 individual leaves.
    # =====================================================================
    ("microwave", "microwave_element", "standard"):
        {"family": "microwave", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None},
    ("microwave", "coaxial_waveguide", "standard"):
        {"family": "microwave", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None},
    ("microwave", "load", "standard"):
        {"family": "microwave", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None},
    ("microwave", "attenuator_fixed", "standard"):
        {"family": "microwave", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None},
    ("microwave", "attenuator_variable", "standard"):
        {"family": "microwave", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None},
    ("microwave", "fixed_element", "standard"):
        {"family": "microwave", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None},
    ("microwave", "directional_coupler", "standard"):
        {"family": "microwave", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None},
    ("microwave", "fixed_stub", "standard"):
        {"family": "microwave", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None},
    ("microwave", "cavity", "standard"):
        {"family": "microwave", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None},
    ("microwave", "variable_element", "standard"):
        {"family": "microwave", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None},
    ("microwave", "tuned_stub", "standard"):
        {"family": "microwave", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None},
    ("microwave", "tuned_cavity", "standard"):
        {"family": "microwave", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None},
    ("microwave", "ferrite_transmitter", "standard"):
        {"family": "microwave", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None},
    ("microwave", "ferrite_receiver", "standard"):
        {"family": "microwave", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None},
    ("microwave", "rf_microwave_passive", "standard"):
        {"family": "microwave", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None},
    ("microwave", "filter", "standard"):
        {"family": "microwave", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None},
    ("microwave", "isolator", "standard"):
        {"family": "microwave", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None},
    ("microwave", "circulator", "standard"):
        {"family": "microwave", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None},
    ("microwave", "splitter_combiner", "standard"):
        {"family": "microwave", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None},
    ("microwave", "synthesizer", "standard"):
        {"family": "microwave", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None},

    # =====================================================================
    # ====================  OTHER PASSIVE COMPONENTS  ====================
    # family="other_passive". lambda = lambda_ref -- NO stress factors (Table 48
    # / clause 13.2: temperature and electrical stress have no impact; no model
    # known). Same shape as microwave. constant_set=None, voltage_spec=None,
    # theta_ref=40 (tabulated but UNUSED). Table 48 itself BUNDLES several rows
    # ("PTC thermistors, NTC thermistors"; "Feed-through capacitors, feed-through
    # filters"; saw_vco=SAW/SAW-osc/VCO; crystal_oscillator=XO/VCXO/TCXO/OCXO),
    # and these leaves mirror that bundling faithfully.
    #
    # FAILURE-MODE SPLIT (Annex A is more specific than Table 48)
    #   Annex A tabulates modes for only HALF of two bundled rows -- A.6 covers
    #   NTC thermistors but not PTC, and feed-through CAPACITORS but not
    #   feed-through filters. So those two leaves are split into specific
    #   subtypes. The split is ADDITIVE: the original "standard" leaf is KEPT
    #   (marked deprecated) so components already stored against it still
    #   resolve. Both halves are operationally IDENTICAL (theta_ref 40, no
    #   stress model), so the split carries ZERO physics risk -- it exists only
    #   so a PTC never inherits NTC's mode split, and a feed-through filter
    #   never inherits a feed-through capacitor's.
    # =====================================================================
    ("other_passive", "varistor", "standard"):
        {"family": "other_passive", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None},
    # Thermistors -- Table 48 bundles PTC+NTC; Annex A.6 tabulates NTC only.
    ("other_passive", "thermistor", "standard"):
        {"family": "other_passive", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None,
         "deprecated": True},
    ("other_passive", "thermistor", "ntc"):
        {"family": "other_passive", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None},
    ("other_passive", "thermistor", "ptc"):
        {"family": "other_passive", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None},
    ("other_passive", "surge_arrester", "standard"):
        {"family": "other_passive", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None},
    ("other_passive", "ceramic_resonator", "standard"):
        {"family": "other_passive", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None},
    ("other_passive", "filter", "standard"):
        {"family": "other_passive", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None},
    ("other_passive", "saw_vco", "standard"):
        {"family": "other_passive", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None},
    ("other_passive", "piezoelectric", "standard"):
        {"family": "other_passive", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None},
    ("other_passive", "crystal", "standard"):
        {"family": "other_passive", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None},
    ("other_passive", "crystal_oscillator", "standard"):
        {"family": "other_passive", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None},
    # Feed-through -- Table 48 bundles capacitors+filters; A.6 tabulates the
    # CAPACITOR only (and does so in the capacitors table, not a passives one).
    ("other_passive", "feedthrough", "standard"):
        {"family": "other_passive", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None,
         "deprecated": True},
    ("other_passive", "feedthrough", "capacitor"):
        {"family": "other_passive", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None},
    ("other_passive", "feedthrough", "filter"):
        {"family": "other_passive", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None},
    ("other_passive", "fuse", "standard"):
        {"family": "other_passive", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None},
    # =====================================================================
    # ======================  ELECTRICAL CONNECTIONS  ====================
    # family="electrical_connection". lambda = lambda_ref -- NO stress factors
    # (Table 49 / clause 14.2). constant_set=None, voltage_spec=None,
    # theta_ref=40 (unused). cross_section_mm2 is DESCRIPTIVE per-type metadata
    # (Table 49 conductor cross-section range) stored for potential future
    # failure-mode use; the plugin ignores it. Solder + wire bond: None.
    # =====================================================================
    ("electrical_connection", "solder", "standard"):
        {"family": "electrical_connection", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None, "cross_section_mm2": None},
    ("electrical_connection", "wire_bond", "standard"):
        {"family": "electrical_connection", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None, "cross_section_mm2": None},
    ("electrical_connection", "wire_wrap", "standard"):
        {"family": "electrical_connection", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None, "cross_section_mm2": {"min": 0.05, "max": 0.5}},
    ("electrical_connection", "crimp", "standard"):
        {"family": "electrical_connection", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None, "cross_section_mm2": {"min": 0.05, "max": 300}},
    ("electrical_connection", "termi_point", "standard"):
        {"family": "electrical_connection", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None, "cross_section_mm2": {"min": 0.1, "max": 0.5}},
    ("electrical_connection", "press_in", "standard"):
        {"family": "electrical_connection", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None, "cross_section_mm2": {"min": 0.3, "max": 2}},
    ("electrical_connection", "insulation_displacement", "standard"):
        {"family": "electrical_connection", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None, "cross_section_mm2": {"min": 0.05, "max": 1}},
    ("electrical_connection", "screw", "standard"):
        {"family": "electrical_connection", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None, "cross_section_mm2": {"min": 0.5, "max": 16}},
    ("electrical_connection", "clamp", "standard"):
        {"family": "electrical_connection", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None, "cross_section_mm2": {"min": 0.5, "max": 16}},
    # =====================================================================
    # ======================  CONNECTORS AND SOCKETS  ====================
    # family="connector". lambda = lambda_ref -- NO stress factors (Table 50 /
    # clause 15.2). constant_set=None, voltage_spec=None, theta_ref=40 (unused).
    # =====================================================================
    ("connector", "plugin_no_load", "standard"):
        {"family": "connector", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None},
    ("connector", "plugin_under_load", "standard"):
        {"family": "connector", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None},
    ("connector", "coaxial_plug", "standard"):
        {"family": "connector", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None},

    # =====================================================================
    # ==============================  RELAYS  ============================
    # family="relay". lambda = lambda_ref * pi_ES * pi_S * pi_T (Eq 32).
    # constant_set="relay" is a family marker (the plugin picks the pi_T
    # constants from the supporting_construction INPUT, not the row).
    # relay_class (== technology) is an explicit field the plugin reads to
    # select the pi_ES table (52 low_current / 53 general_purpose / 54
    # automotive). voltage_spec=None (relays use pi_ES, not pi_U). theta_ref=40.
    # =====================================================================
    ("relay", "low_current", "standard"):
        {"family": "relay", "theta_ref": 40.0, "constant_set": "relay", "voltage_spec": None, "relay_class": "low_current"},
    ("relay", "general_purpose", "standard"):
        {"family": "relay", "theta_ref": 40.0, "constant_set": "relay", "voltage_spec": None, "relay_class": "general_purpose"},
    ("relay", "automotive", "standard"):
        {"family": "relay", "theta_ref": 40.0, "constant_set": "relay", "voltage_spec": None, "relay_class": "automotive"},

    # =====================================================================
    # ====================  SWITCHES AND PUSH-BUTTONS  ==================
    # family="switch". lambda = lambda_ref * pi_ES (Eq 35) -- ONLY pi_ES (no
    # pi_S, no pi_T). constant_set="switch" is a family marker. switch_category
    # (== technology) is an explicit field the plugin reads: dip_fix_coding_foil
    # (pi_ES=1), light_current (Table 58), higher_load (Table 59). voltage_spec
    # =None. theta_ref=40 is a placeholder (Table 57 shows "---"; no pi_T uses
    # it, so it never enters a calculation).
    # =====================================================================
    ("switch", "dip_fix_coding_foil", "standard"):
        {"family": "switch", "theta_ref": 40.0, "constant_set": "switch", "voltage_spec": None, "switch_category": "dip_fix_coding_foil"},
    ("switch", "light_current", "standard"):
        {"family": "switch", "theta_ref": 40.0, "constant_set": "switch", "voltage_spec": None, "switch_category": "light_current"},
    ("switch", "higher_load", "standard"):
        {"family": "switch", "theta_ref": 40.0, "constant_set": "switch", "voltage_spec": None, "switch_category": "higher_load"},

    # =====================================================================
    # ====================  SIGNAL AND PILOT LAMPS  =====================
    # family="lamp". lambda = lambda_ref * pi_U (Eq 36) -- ONLY pi_U (no pi_T).
    # constant_set="lamp" is a family marker. lamp_type (== technology) is an
    # explicit field the plugin reads to select the Table 61 row. pi_U is a
    # TABLE lookup (interpolated), NOT Eq 3 (which is 13-33% off for signal/glow).
    # voltage_spec="ratio": lamps use U_op/U_rat. theta_ref=40 (Table 60), unused
    # (no pi_T). Four lamp types.
    # =====================================================================
    ("lamp", "incandescent_signal", "standard"):
        {"family": "lamp", "theta_ref": 40.0, "constant_set": "lamp", "voltage_spec": {"kind": "ratio"}, "lamp_type": "incandescent_signal"},
    ("lamp", "halogen", "standard"):
        {"family": "lamp", "theta_ref": 40.0, "constant_set": "lamp", "voltage_spec": {"kind": "ratio"}, "lamp_type": "halogen"},
    ("lamp", "incandescent_hv_traffic", "standard"):
        {"family": "lamp", "theta_ref": 40.0, "constant_set": "lamp", "voltage_spec": {"kind": "ratio"}, "lamp_type": "incandescent_hv_traffic"},
    ("lamp", "glow", "standard"):
        {"family": "lamp", "theta_ref": 40.0, "constant_set": "lamp", "voltage_spec": {"kind": "ratio"}, "lamp_type": "glow"},
        
    # =====================================================================
    # ================  ENERGY DEVICES, THERMAL MGMT, DISK  ==============
    # family="energy_device". lambda = lambda_ref -- NO stress factors. These
    # parts are NOT covered by IEC 61709 at all (no reference conditions, no
    # model); the base rate comes from IEC TR 62380 section 19 and is carried
    # through unchanged. Same pass-through shape as microwave / other_passive:
    # constant_set=None, voltage_spec=None, theta_ref=40 (carried, UNUSED -- no
    # pi_T to reference). See engine/energy_device.py for the flag that records
    # both the "61709 does not cover this" basis and the wear-out caveat.
    #
    # These leaves exist ONLY as 61709-side mapping targets for IEC TR 62380
    # section 19; nothing else selects them. Annex A tabulates no modes for any
    # of them, so Stage 3 returns no_table (correct: the standard is silent).
    # =====================================================================
    ("energy_device", "battery", "primary"):
        {"family": "energy_device", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None},
    ("energy_device", "battery", "nicd"):
        {"family": "energy_device", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None},
    ("energy_device", "battery", "liion"):
        {"family": "energy_device", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None},
    ("energy_device", "fan", "ic"):
        {"family": "energy_device", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None},
    ("energy_device", "fan", "ball_bearing"):
        {"family": "energy_device", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None},
    ("energy_device", "fan", "bearing"):
        {"family": "energy_device", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None},
    ("energy_device", "thermoelectric_cooler", "standard"):
        {"family": "energy_device", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None},
    ("energy_device", "disk_drive", "standard"):
        {"family": "energy_device", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None},
    ("energy_device", "converter", "lt_10w"):
        {"family": "energy_device", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None},
    ("energy_device", "converter", "10_30w"):
        {"family": "energy_device", "theta_ref": 40.0, "constant_set": None, "voltage_spec": None},
}


def lookup(
    component_class: str, technology: str, subtype: str
) -> Optional[TaxonomyRow]:
    """Resolve a typed triple to its taxonomy row, or None if unknown.

    Deprecated rows still resolve here on purpose: components already stored
    against a leaf that was later split must keep reading back. Hiding them from
    the SELECTION list is the taxonomy endpoint's job, not the lookup's.
    """
    return _TAXONOMY.get((component_class, technology, subtype))


def all_keys() -> list[tuple[str, str, str]]:
    """Every known triple -- for enumerating options and for test coverage."""
    return list(_TAXONOMY.keys())