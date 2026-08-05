# app/engine/stages/base/iec62380.py
"""
IEC TR 62380 base-failure-rate norm (Stage 1) -- section 10: capacitors and
thermistors.

WHAT THIS SUPPLIES, AND WHAT IT DOES NOT
    IEC 61709 provides reference conditions and stress models but NO failure-rate
    data -- which is why the Custom base norm exists (the user types lambda_ref).
    62380 supplies the missing number. Annex A of 61709 itself cites IEC TR 62380
    as a data source, so this pairing is 61709 used as intended.

    This module supplies lambda_ref ONLY. Everything downstream -- pi_T, pi_U,
    Annex A modes -- keys off the MAPPED 61709 triple and is untouched. The
    operating stage never learns that 62380 exists.

EXTRACTING A BASE RATE FROM A FULL 62380 MODEL
    62380's section-10 models are a SUM of two mechanisms, not lambda_ref x pi:

        lambda = lambda_base x [SUM(pi_t)i x Ti / (Ton+Toff)]      <- temperature
                 + cycling_coeff x [SUM(pi_n)i x (dTi)^0.68]        <- thermal cycling

    Collapse the model to a single mission phase at the reference temperature
    with Ton=1, Toff=0, and the temperature bracket becomes pi_t = 1, leaving the
    leading constant. So lambda_base IS the base failure rate, and for section 10
    it is a plain per-type constant -- no part-specific arithmetic (unlike the IC
    models, which need transistor count and year of manufacture).

    The CYCLING term is deliberately NOT part of lambda_ref. It is driven by
    thermal cycling, which IEC 61709 does not model at all, so folding it into
    lambda_ref would let pi_T multiply a mechanism that has no temperature-ratio
    dependence. It is dropped here; see the flag emitted by the service.

    Likewise pi_A (section 10.5 aluminium non-solid self-heating / ripple) is a
    STRESS factor sitting inside the model's bracket, not part of the leading
    constant -- so it is not in lambda_base either, and 61709 has no equivalent.

REFERENCE TEMPERATURE -- THE HANDSHAKE, AND WHAT WE ASSUME
    reference_rate() returns (lambda_base, None). None means "this rate is taken
    to be defined at whatever theta_ref the operating stage resolves for the
    mapped 61709 leaf" -- i.e. 40 C for every capacitor (Table 36).

    That is an ASSUMPTION, not a transcribed fact: it holds only if 62380's pi_t
    is normalised at the same temperature 61709 uses for the part. We have not
    encoded 62380's pi_t table, so we cannot verify it here. Returning a
    DIFFERENT temperature without the table would be worse -- it would silently
    renormalise by a number we made up. The assumption is therefore explicit and
    flagged, rather than hidden. When the pi_t table is encoded, this returns the
    real value and ReferenceConditionMismatch becomes reachable.

MAPPING TO 61709 (user-verified, overridable)
    Each 62380 leaf carries a DEFAULT 61709 triple. The mapping is not 1:1:
      - section 10.1 is ONE 62380 type covering THREE 61709 film leaves, which
        share lambda_base = 0.1 but have DIFFERENT Table 37 pi_U constants. The
        default is therefore arbitrary and the row is marked ambiguous=True so
        the UI can demand attention rather than quietly picking one.
      - sections 10.2 and 10.3 map onto ONE 61709 leaf, separated by the
        ceramic_class discriminator (which already exists for Annex A.6, so the
        62380 choice now derives it).
    The user may override to any non-deprecated leaf of the same FAMILY; that
    candidate list is DERIVED from the taxonomy (see override_candidates), so it
    cannot drift from it.

SCOPE
    Sections 10 (capacitors + NTC thermistors, 9 types), 11 (resistors +
    potentiometers, 7 types), 12 (inductors + transformers, 5 types) and 13
    (microwave passive, piezoelectric, SAW filters, 8 types) 14 (relays, 4 types) 15
    (switches + keyboards, 4 types) 16 (connectors, 4 types) and 17
    (displays, 3 types -- section number provisional), plus sections 7 (integrated
    circuits, 33 types) and 8 (diodes, thyristors, transistors, optocouplers, 18
    types), whose base rates are USER-SUPPLIED rather than tabulated -- see those
    section headers -- and section 9 (optoelectronics, 41 types, tabulated). Also
    section 18 (protection devices, 5 types) and section 19 (energy devices,
    thermal management, disk drive, 10 types): both are tabulated pass-through
    sections whose parts have no stress model -- 18 maps onto EXISTING
    other_passive leaves (already no-stress), and 19 maps onto the dedicated
    energy_device family (added to the taxonomy for exactly this purpose, because
    IEC 61709 does not cover those parts at all). In both, lambda_op = lambda_ref.
    Further 62380 sections are additive: more rows here plus their mappings,
    nothing else changes.

    61709 leaves with no 62380 rate are simply absent and not selectable under
    this base norm: capacitor glass / mica / hybrid-deposited / tantalum
    non-solid, and the two hybrid-circuit resistor leaves (see the section-11
    header for why those are deliberate rather than an omission).

TRANSCRIPTION NOTE
    Every lambda_base is hand-transcribed from the section-10 model images.
    Eyeball each against your copy of IEC TR 62380.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Tuple, TypedDict

from app.engine.exceptions import MissingRequiredInput


class IEC62380Row(TypedDict, total=False):
    # required
    section: str                    # e.g. "10.4" -- provenance for the audit trail
    label: str                      # the type as 62380 words it
    lambda_base: float              # FIT; the leading constant of the model
    maps_to: tuple[str, str, str]   # DEFAULT 61709 (class, technology, subtype)
    # optional
    ambiguous: bool                 # True -> the default is one of several equally
                                    # valid 61709 leaves; demand user attention
    alternatives: list[tuple[str, str, str]]   # the other equally valid leaves
    derives: dict                   # 61709 mode-input this choice determines,
                                    # e.g. {"ceramic_class": "class1"}
    notes: list[str]                # advisory notes surfaced in the breakdown
    cycling_coeff: float            # the model's thermal-cycling coefficient.
                                    # RECORDED, not applied -- kept so the omitted
                                    # term is documented rather than invisible.
    base_rate_source: str           # "user_die_package" -> lambda_base is NOT a
                                    # tabulated constant; the user supplies
                                    # lambda_die and lambda_package and the base
                                    # rate is their sum. Only integrated circuits
                                    # work this way (see the section-7 header).
    lambda_1: float                 # IC only, Table 16: per-transistor base rate.
    lambda_2: float                 # IC only, Table 16: technology-mastering rate.
    n_basis: str                    # IC only, Table 16: what N counts for this
                                    # family ("4 per gate", "1 per bit", ...).
                                    # lambda_1 / lambda_2 / n_basis are REFERENCE
                                    # DATA ONLY -- transcribed so the table is not
                                    # lost, never used in a computation and never
                                    # surfaced in the UI.


_LIFE_EXPECTANCY_NOTE = (
    "IEC 62380 section 10.5: the failure rate of non-solid electrolyte aluminium "
    "capacitors is constant ONLY within the life-expectancy limits. Beyond them "
    "the part is in wear-out and a constant rate does not apply."
)
_RES_FILM_AMBIGUOUS_NOTE = (
    "IEC 62380 section 11.1 covers low-dissipation film resistors as ONE type "
    "(high stability 'rs', general purpose 'rc', minimelf), while IEC 61709 "
    "Table 41 splits film resistors by MATERIAL. Every candidate shares "
    "theta_ref = 55 C and the same pi_T constants, so the choice does NOT change "
    "lambda_op -- but it does change the Annex A.7 failure-mode split (carbon "
    "film is 100 % open circuit; metal film is 40 % open / 60 % drift). Confirm "
    "the material of the actual part."
)
_RES_HIGH_DISSIPATION_NOTE = (
    "Mapped to IEC 61709's metal-oxide film row: metal oxide is the film "
    "technology used above ~1 W, it carries the high-power reference temperature "
    "(theta_ref = 85 C rather than 55 C), and it is the leaf Annex A.7 tabulates "
    "as 'High dissipation film resistors'."
)
_RES_CARBON_COMPOSITION_NOTE = (
    "Mapped to IEC 61709's carbon-film row by interpretation: a hot-moulded "
    "carbon composition resistor is a bulk carbon body rather than a film, and "
    "Table 41 has no carbon-composition entry -- carbon film is its only carbon "
    "row, and shares the same reference temperature (55 C)."
)
_RES_LOW_DISS_WIREWOUND_NOTE = (
    "IEC 61709 Table 41 has a SINGLE wirewound row, tabulated at theta_ref = 85 C "
    "(a high-power basis), so a LOW-dissipation wirewound resistor is referenced "
    "against it too. Because pi_T is a ratio anchored at theta_ref, a higher "
    "anchor yields a smaller pi_T, so lambda_op for this type is slightly "
    "OPTIMISTIC. No lower-power wirewound row exists to map to."
)
_IND_LOW_CURRENT_NOTE = (
    "IEC 62380 splits magnetic components by CURRENT (low current vs power), and "
    "IEC 61709's only current-based split is the EMC pair (<=3 A vs >3 A) -- so the "
    "low-current types map onto its <=3 A row to keep both halves of one axis on "
    "the same axis. That row is nominally for EMC suppression components, but the "
    "distinction is immaterial here: every 61709 inductor leaf shares one constant "
    "set and the same Annex A.7 row, so only theta_ref differs (60 C here)."
)
_IND_VARIABLE_NOTE = (
    "IEC 61709 Table 44 has no variable-inductor row, so a variable low-current "
    "inductor is referenced against the same leaf as the fixed one. IEC 62380 "
    "carries the distinction in its base rate instead (0.4 against 0.2)."
)
_IND_POWER_NOTE = (
    "Mapped to the 'high frequency inductors and transformers' row: a power "
    "inductor used for chopping/filtering is a switching-frequency component, not "
    "an EMC suppressor. Note this row is tabulated at theta_ref = 55 C rather than "
    "the 85 C of the high-current EMC row; because pi_T is a ratio anchored at "
    "theta_ref, the lower anchor yields a LARGER pi_T, so lambda_op for this type "
    "is conservative rather than optimistic."
)
_TRANSFORMER_CLASS_NOTE = (
    "IEC 62380 section 12 covers inductors AND transformers, and its failure-rate "
    "table lists them as separate groups; the class mirrors that rather than "
    "folding transformers under 'inductor'. In IEC 61709 both live in the inductor "
    "family (Table 44), which is why the mapping targets are inductor leaves."
)

_S13_NO_STRESS_NOTE = (
    "Neither standard applies a stress model here, and they agree: the IEC 62380 "
    "section-13 model has NO pi_t term at all (only a duty-cycle ratio), and "
    "IEC 61709 gives microwave devices (clause 12.2) and other passive components "
    "(clause 13.2) no stress model either. So lambda_op = lambda_ref exactly, and "
    "no mapping choice within this section can change a computed value."
)
_S13_RESONATOR_NOTE = (
    "Mapped to IEC 61709's crystal row. The alternative reading is its "
    "'piezoelectric components' row -- a quartz resonator IS piezoelectric -- but "
    "that row is parenthesised '(transducers and sensors)', while Table 48 carries "
    "dedicated crystal and ceramic-resonator rows that match this type by name. "
    "The choice affects no computed value (see the section note); it is a "
    "description of what the part IS, recorded in the artifact."
)
_S13_OSCILLATOR_NOTE = (
    "IEC 61709 Table 48 BUNDLES crystal oscillators as one row "
    "(XO / VCXO / TCXO / OCXO), so all three IEC 62380 oscillator types map to it. "
    "62380 carries the distinction in its base rate instead (10 / 15 / 30 FIT)."
)
_S13_FERRITE_NOTE = (
    "IEC 61709 splits ferrite devices by direction (transmitter / receiver) while "
    "IEC 62380 does not state one, so the transmitter row is used. Neither family "
    "has a stress model or Annex A modes, so the direction affects no value."
)

_S14_STRESS_NOTE = (
    "Relays are the one family so far where the mapping changes a NUMBER. "
    "IEC 61709 clause 16 gives relays a real stress model "
    "(lambda = lambda_ref * pi_ES * pi_S * pi_T), and the mapped leaf's relay "
    "class selects WHICH pi_ES table applies -- Table 52 (low current), 53 "
    "(general purpose) or 54 (automotive). It also decides which inputs the "
    "operating step asks for: general-purpose relays add current type and gold "
    "coating, automotive relays add a tungsten pre-contact. So unlike sections "
    "12-13, an override here materially changes lambda_op."
)
_S14_DRY_REED_NOTE = (
    "Mapped to the low-current relay class: a dry reed relay is the archetypal "
    "low-current switching device. But 'up to 150 W' is well above dry-circuit "
    "levels, so the general-purpose class is defensible -- and it selects a "
    "DIFFERENT pi_ES table, so the choice changes lambda_op. Confirm against the "
    "actual switching load."
)
_S14_INDUSTRIAL_NOTE = (
    "IEC 61709 has NO power/industrial relay class -- Table 51 offers low current, "
    "general purpose and automotive only -- so the general-purpose class is the "
    "least-poor fit rather than a match, for a row that itself bundles industrial, "
    "high-voltage vacuum and power mercury-wetted relays. Its pi_ES table (53) is "
    "not derived from industrial-relay populations; treat the result accordingly."
)
_S14_NO_AUTOMOTIVE_NOTE = (
    "IEC 62380 section 14 never mentions automotive relays, so IEC 61709's "
    "automotive class (Table 54) is never a default here -- it exists because "
    "automotive relays are a distinct population. It stays available as an "
    "override."
)

_S15_N_NOTE = (
    "IEC 62380's section-15 model multiplies lambda_0 by N (the number of "
    "switching elements) OUTSIDE the stress bracket, so N is arithmetically part "
    "of the base rate rather than a stress factor. It is deliberately NOT carried "
    "here: lambda_base is lambda_0 alone, which is the rate for a SINGLE switching "
    "element. That is correct when each switch is its own component row. A "
    "multi-element part entered as one component -- a keyboard above all -- is "
    "understated by a factor of N, so enter such parts per element, or per key."
)
_S15_CATEGORY_NOTE = (
    "IEC 61709 Table 57 splits switches by ELECTRICAL CONTACT STRESS (light "
    "current: 0,5 < U <= U_ref V AC; higher load: 0,5 < U <= 13 V), not by "
    "mechanism -- while IEC 62380 splits by mechanism (toggle / push-button / "
    "rotary). Nothing in the 62380 type therefore determines the 61709 category, "
    "and the category selects which pi_ES table applies (Table 58 against 59), so "
    "the choice CHANGES lambda_op. Confirm it against the switch's actual load."
)
_S15_KEYBOARD_NOTE = (
    "Exact match: IEC 61709's 'dip fix and encoding switches, foil push-buttons' "
    "row covers foil keyboards, is defined 'within the limits of the data sheet', "
    "and carries pi_ES = 1 -- so lambda_op = lambda_ref and the operating step asks "
    "for no electrical-stress inputs."
)

_S16_CONTACT_PAIR_NOTE = (
    "IEC 62380 states these base rates PER CONTACT PAIR (and gives the model for a "
    "mated pair of connectors). The model carries no explicit contact count -- it "
    "sits inside pi_C, which is a stress factor and is not carried -- so "
    "lambda_base here is the rate for ONE contact pair. A multi-way connector "
    "modelled as a single component is therefore understated by roughly its "
    "contact count: a 40-way PCB connector is 40 contact pairs, not one. Model "
    "such parts per contact pair, or treat this rate as a per-contact figure."
)
_S16_NO_STRESS_NOTE = (
    "IEC 61709 gives connectors and sockets no stress model (Table 50 / clause "
    "15.2), so lambda_op = lambda_ref, and the family has no Annex A failure-mode "
    "table. No mapping choice in this section therefore changes a computed value -- "
    "the 61709 leaf is a description recorded in the artifact."
)
_S16_LOAD_NOTE = (
    "IEC 61709 splits connectors by whether they are plugged UNDER LOAD, while "
    "IEC 62380 splits by shape and application. Nothing in the 62380 type "
    "determines the load condition, so the no-load leaf is used as the default; "
    "switch to the under-load leaf for a connector that is mated or unmated live. "
    "Neither carries a stress model, so this affects the description, not a number."
)
_S16_SOCKET_NOTE = (
    "IEC 61709 has no dedicated socket row -- Table 50 covers 'connectors and "
    "sockets' with plug-in (no load / under load) and coaxial rows -- so a socket "
    "maps to the no-load plug-in leaf, which is what a socket is."
)

_S17_NO_STRESS_NOTE = (
    "The IEC 62380 display model has NO pi_t term -- its only necessary "
    "information is the display type -- and IEC 61709 treats LCD/VFD displays "
    "under Eq (20) with no temperature or stress dependence either. So "
    "lambda_op = lambda_ref exactly, and the family has no Annex A failure-mode "
    "table: displays produce no mode split."
)
_S17_ONE_LEAF_NOTE = (
    "All three IEC 62380 display types map to the single IEC 61709 display row. "
    "62380 carries the type and size distinctions in its base rate (50 / 2 500 / "
    "1 900 FIT); 61709 does not model them. Same pattern as the two wirewound "
    "resistor types sharing one leaf."
)
_S17_CRT_NOTE = (
    "MAPPED BY DECISION, NOT BY MATCH: a cathode-ray tube is neither an LCD nor a "
    "VFD, and IEC 61709 has no CRT row -- Table 26 covers LCD/VFD displays and LED "
    "displays only. The 61709 leaf therefore MISDESCRIBES this component, which "
    "matters because that leaf name appears in the analysis record. The rate itself "
    "is unaffected (both standards apply no stress model here), so the consequence "
    "is to the description, not the number."
)
_S17_SECTION_PROVISIONAL_NOTE = (
    "The section number for these rows is PROVISIONAL: the heading was not legible "
    "on the transcribed page, and 17 was inferred from the sequence. Verify it "
    "against IEC TR 62380 before this citation is relied upon in a report."
)

_S7_USER_BASE_NOTE = (
    "The IEC 62380 integrated-circuit model does not reduce to a tabulated "
    "constant: its base term is (lambda_1 * N * e^(-0.35a) + lambda_2), which needs "
    "the transistor count and the year of manufacture, and it adds a separate "
    "package term driven by thermal cycling. Rather than derive those, the base rate "
    "for an IC is supplied BY THE USER as lambda_die + lambda_package. This is the "
    "only family where lambda_base is not read from a table."
)
_S7_PARAMETRIC_NOTE = (
    "IEC 61709 subdivides integrated circuits by PARAMETER -- transistor count, "
    "access speed, voltage, frequency -- while IEC 62380's Table 16 lists TYPES. "
    "Those parameters are not derivable from the 62380 type, and the choice is "
    "consequential here: theta_ref ranges from 45 C to 95 C across IC leaves, and "
    "the voltage requirement differs between them (some need U_op, some U_op/U_rat, "
    "some neither), so it changes both lambda_op and which inputs the operating step "
    "asks for. Confirm against the actual part."
)
_S7_GAAS_MMIC_NOTE = (
    "IEC 61709 has ONE GaAs integrated-circuit row, and it is a power amplifier / "
    "receiver row -- so a low-noise or low-power GaAs MMIC is referenced against a "
    "power-amplifier basis (theta_ref 80 C). The nearest available match rather "
    "than a like-for-like one."
)

_S8_USER_BASE_NOTE = (
    "As for integrated circuits, IEC 62380 gives semiconductors a die term and a "
    "separate package term, so the base rate here is USER-SUPPLIED as "
    "lambda_die + lambda_package rather than read from a table."
)
_S8_ZENER_NOTE = (
    "IEC 61709 splits zener diodes by FUNCTION -- voltage protection (theta_ref "
    "40 C, and per Table 18 note-a computed WITHOUT self-heating) against "
    "stabilization (theta_ref 100 C) -- while IEC 62380 splits by POWER. The two "
    "axes do not align, and the theta_ref gap is large, so this choice moves "
    "lambda_op substantially. The low-power type defaults to the 40 C leaf to match "
    "its power class; switch to stabilization if the part is a regulator in the "
    "61709 sense."
)
_S8_SUPPRESSOR_NOTE = (
    "IEC 61709 has ONE transient-suppressor row (theta_ref 40 C), so BOTH the "
    "low-power and the above-1,5 W IEC 62380 suppressor types reference it. For the "
    "higher-power type that is a low-power basis: pi_T is anchored at 40 C, which is "
    "the only anchor available."
)
_S8_GAAS_DIODE_NOTE = (
    "IEC 61709 HAS NO GALLIUM-ARSENIDE DIODE ROW. Its only GaAs leaves are FET "
    "transistors and one analog-HF integrated circuit. This type is therefore mapped "
    "onto a MICROWAVE diode leaf -- a family whose material the standard never "
    "states -- as the nearest available construction, not a material match. Consider "
    "base = Custom if that is not defensible for the part in hand."
)
_S8_TRANSISTOR_BUNDLE_NOTE = (
    "One IEC 62380 type covers bipolar npn/pnp, MOS p/n and FET together, while "
    "IEC 61709 gives each its own leaf with a different theta_ref. Any default is "
    "arbitrary, and the choice changes lambda_op -- confirm against the actual "
    "device."
)
_S8_CYCLIC_LIFE_NOTE = (
    "IEC 62380 carries an explicit caution for this type: under cyclic operation "
    "the lifetime is limited. A constant failure rate does not describe a part in "
    "wear-out."
)
_S8_OPTO_LIFE_NOTE = (
    "IEC 62380 carries an explicit caution for optocouplers: life expectancy is "
    "limited. A constant failure rate does not describe a part in wear-out."
)

_S9_ENVIRONMENT_NOTE = (
    "APPLICABILITY IS NARROWER THAN ANY OTHER SECTION. IEC 62380 clause 9 states "
    "these optical rates for the GROUND FIXED environment only, with a permanent "
    "working mission profile and day-night thermal cycling below 3 C; clauses 9.4 "
    "and 9.5 add a constant temperature between 20 C and 40 C. Outside those "
    "conditions the base rate does not apply, and no factor here corrects for it."
)
_S9_MODULE_NOTE = (
    "Mapped to a MODULE-level IEC 61709 leaf, not a bare-device one. IEC 62380 "
    "clause 9.1/9.2 rate assembled modules (fibred emitter, driver, electronics), "
    "whereas 61709's laser_diode and led leaves are bare devices -- so the "
    "transmitter-module and transceiver leaves are the correct counterparts."
)
_S9_PIN_APD_NOTE = (
    "IEC 61709 does not distinguish PIN from APD photodiodes: it splits by MATERIAL "
    "(Si / InP / Ge). IEC 62380 carries the distinction in its own rate instead "
    "(silicon PIN 5 FIT against silicon APD 20 FIT), so both map to the same leaf."
)
_S9_STARTING_PRODUCTION_NOTE = (
    "IEC 62380 marks this value as given for a STARTING PRODUCTION -- an early-life "
    "figure rather than a mature-process one."
)
_S9_LED_LIFE_NOTE = (
    "IEC 62380 carries an explicit caution for these modules: life expectancy is "
    "limited. A constant failure rate does not describe a part in wear-out."
)
_S9_DOPED_FIBRE_NOTE = (
    "Doped optical fibre in a silicon matrix is the gain medium of an erbium-doped "
    "fibre amplifier, hence the EDFA leaf. If the part is a dispersion-compensating "
    "fibre instead, override to the DCF leaf -- both are Eq-20 passive rows, so the "
    "choice affects the description rather than the number."
)
_S9_THERMISTOR_NOTE = (
    "IEC 62380 lists this simply as 'thermistor' without stating a coefficient, "
    "while IEC 61709's tabulated modes exist only for the NTC type. Mapped to NTC "
    "because a thermistor packaged with an optical module is a temperature sensor, "
    "which is an NTC role -- but confirm, because a PTC would have no tabulated "
    "failure modes."
)

_POT_CERMET_NOTE = (
    "IEC 62380 section 11 covers resistors AND potentiometers; the class mirrors "
    "that rather than forcing a potentiometer under 'resistor'. Its 61709 home is "
    "the variable-resistor row, which Annex A.7 tabulates as 'Variable (non "
    "wirewound cermet potentiometer)' -- an exact match of this type."
)

_FILM_AMBIGUOUS_NOTE = (
    "IEC 62380 section 10.1 covers plastic, paper and RFI-suppression capacitors "
    "as ONE type, but IEC 61709 splits them into three leaves with different "
    "Table 37 pi_U constants. The base rate (0.1 FIT) is the same for all three; "
    "the acceleration behaviour is not. Confirm the leaf that matches the part."
)

# --- Section 18 (protection devices) notes ----------------------------------
# Section 18 is an ADDITIVE model, lambda = (lambda_0 + pi_I * lambda_EOS) * 1e-9/h,
# not lambda_ref * pi. lambda_ref = lambda_0; the electrical-overstress (EOS) term
# is dropped, and pi_I (0 or 1) only gated that dropped term. All five rows map
# onto EXISTING other_passive leaves, which already carry no stress model, so
# lambda_op = lambda_ref with no new family and no new leaf.
_S18_EOS_DROPPED_NOTE = (
    "IEC 62380 section 18 models protection devices as lambda = (lambda_0 + "
    "pi_I * lambda_EOS) * 1e-9/h -- an ADDITIVE electrical-overstress term, not a "
    "multiplicative stress factor. Only lambda_0 is carried as lambda_ref; the "
    "lambda_EOS term is dropped, because IEC 61709 has no equivalent and folding "
    "an additive term into lambda_ref would let a stress factor (were there one) "
    "multiply a mechanism with no temperature-ratio dependence. The mapped 61709 "
    "leaf is an other_passive type with no stress model, so lambda_op = lambda_ref "
    "exactly."
)
_S18_EOS_DOMINANT_NOTE = (
    "CAUTION: for this type IEC 62380 sets pi_I = 1, so the dropped lambda_EOS "
    "term is active in the full model and is LARGE relative to lambda_0 -- "
    "lambda_EOS ranges from 10 to 100 FIT by electrical environment (Computer to "
    "Railways/payphone), against a lambda_0 of only 1 to 5 FIT. Carrying "
    "lambda_ref = lambda_0 therefore UNDERSTATES the 62380 failure rate by up to "
    "roughly two orders of magnitude, for the very overstress this device exists "
    "to absorb. Treat lambda_op as a lower bound; if electrical-overstress "
    "exposure matters, model it outside this tool."
)
_S18_PI_I_ZERO_NOTE = (
    "IEC 62380 sets pi_I = 0 for this type, so the electrical-overstress term "
    "contributes nothing even in the full 62380 model: lambda = lambda_0. Nothing "
    "is lost by dropping it, and lambda_op = lambda_ref is exact against 62380 as "
    "well as against 61709."
)
_S18_TVS_DIODE_NOTE = (
    "IEC 62380 section 18 lists transient and trigger-transient voltage "
    "SUPPRESSOR DIODES under 'Diodes', with base rates given by reference to "
    "sections 8.2 and 8.3. Those parts are therefore selected under SECTION 8 "
    "(the low/power suppressor-diode rows), not here -- section 18 covers only "
    "the non-diode protection parts (thermistors, varistors, fuses, arrestors). "
    "This note exists so the omission is explicit rather than an apparent gap."
)

# --- Section 19 (energy devices) notes --------------------------------------
# Section 19 is the ONE section with no IEC 61709 footing at all: 61709 does not
# cover these parts, so they map onto the dedicated energy_device pass-through
# family (added to the taxonomy for exactly this). lambda_op = lambda_ref, no pi.
_S19_NO_61709_NOTE = (
    "IEC 61709 does NOT cover energy devices, thermal management devices or disk "
    "drives -- it has no reference conditions and no stress model for them. The "
    "base rate is taken from IEC TR 62380 section 19 and carried through "
    "unchanged onto a pass-through 61709 leaf: lambda_op = lambda_ref, no "
    "acceleration factors. This is a weaker footing than the other sections, "
    "where 61709 at least provides a reference against which 62380's number is "
    "interpreted; here there is none."
)
_S19_WEAROUT_NOTE = (
    "IEC 62380 marks this type with a life-expectancy caution: it is wear-out "
    "limited, and a constant failure rate does not describe a part in wear-out. "
    "lambda_op is valid only within the part's rated life."
)
_S19_SECONDARY_BATTERY_ODDITY_NOTE = (
    "TRANSCRIPTION CHECK: in the IEC 62380 section-19 table the life-expectancy "
    "caution (asterisk) is printed on PRIMARY cells, the fans and the disk drive "
    "-- but NOT on the secondary (Ni-Cd / Li-Ion) batteries, which is "
    "counter-intuitive, since rechargeable cells are the obvious wear-out case. "
    "Transcribed as printed. Verify the asterisk placement against the standard "
    "before relying on the presence or absence of the wear-out flag here."
)
_S19_CONVERTER_CYCLING_NOTE = (
    "IEC 62380 section 19.6 gives converters a thermal-cycling bracket "
    "(3e-3 * SUM (pi_n)_i * (dT_i)^0.68). As everywhere, the cycling term is NOT "
    "carried -- IEC 61709 has no thermal-cycling model -- so lambda_ref = "
    "lambda_0 and the coefficient is recorded (cycling_coeff) but never applied."
)


# The 62380 section-10 taxonomy. Key = (component_class, technology, subtype),
# using 62380's OWN vocabulary -- deliberately not 61709's, because the user
# selects in 62380 terms and the mapping is the thing being verified.
_IEC62380: dict[tuple[str, str, str], IEC62380Row] = {

    # === 10.1 -- fixed plastic / paper / RFI suppression =================
    ("capacitor", "film_paper", "rfi_suppression"): {
        "section": "10.1",
        "label": "Fixed plastic, paper, dielectric - RFI suppression (plastic, paper)",
        "lambda_base": 0.1,
        "cycling_coeff": 1.4e-3,
        "maps_to": ("capacitor", "film", "paper_metallized"),
        "ambiguous": True,
        "alternatives": [
            ("capacitor", "film", "polycarbonate"),
            ("capacitor", "film", "polystyrene_pp_pet"),
        ],
        "notes": [_FILM_AMBIGUOUS_NOTE],
    },

    # === 10.2 / 10.3 -- fixed ceramic ====================================
    # Both map onto ONE 61709 leaf; the ceramic_class discriminator (already used
    # by Annex A.6) separates them, and the 62380 choice DERIVES it.
    ("capacitor", "ceramic", "class1_defined_tc"): {
        "section": "10.2",
        "label": "Fixed ceramic dielectric - defined temperature coefficient - Class I",
        "lambda_base": 0.05,
        "cycling_coeff": 3.3e-3,
        "maps_to": ("capacitor", "ceramic", "standard"),
        "derives": {"ceramic_class": "class1"},
    },
    ("capacitor", "ceramic", "class2_non_defined_tc"): {
        "section": "10.3",
        "label": "Fixed ceramic dielectric - non defined temperature coefficient - Class II",
        "lambda_base": 0.15,
        "cycling_coeff": 3.3e-3,
        "maps_to": ("capacitor", "ceramic", "standard"),
        "derives": {"ceramic_class": "class2_3"},
    },

    # === 10.4 -- tantalum, solid electrolyte =============================
    ("capacitor", "tantalum", "solid"): {
        "section": "10.4",
        "label": "Tantalum capacitors, solid electrolyte",
        "lambda_base": 0.4,
        "cycling_coeff": 3.8e-3,
        "maps_to": ("capacitor", "tantalum_electrolytic", "solid"),
    },

    # === 10.5 / 10.6 / 10.7 -- aluminium electrolytic ====================
    ("capacitor", "aluminium", "non_solid"): {
        "section": "10.5",
        "label": "Aluminium, non-solid electrolyte capacitors",
        "lambda_base": 1.3,
        "cycling_coeff": 1.4e-3,
        "maps_to": ("capacitor", "aluminium_electrolytic", "non_solid"),
        "notes": [_LIFE_EXPECTANCY_NOTE],
    },
    ("capacitor", "aluminium", "solid"): {
        "section": "10.6",
        "label": "Aluminium electrolytic capacitor, solid electrolyte",
        "lambda_base": 2.4,
        "cycling_coeff": 1.4e-3,
        "maps_to": ("capacitor", "aluminium_electrolytic", "solid"),
    },
    ("capacitor", "aluminium", "polymer"): {
        "section": "10.7",
        "label": "Aluminium electrolytic capacitor, polymer electrolyte",
        "lambda_base": 0.6,
        "cycling_coeff": 1.4e-3,
        # Polymer IS a solid electrolyte, so the 61709 leaf carries the SAME
        # Table 37/39 constants as `solid`; it exists only to keep this distinct
        # base rate (0.6 vs 2.4) selectable.
        "maps_to": ("capacitor", "aluminium_electrolytic", "polymer"),
    },

    # === 10.8 -- variable ceramic ========================================
    ("capacitor", "variable_ceramic", "disks"): {
        "section": "10.8",
        "label": "Variable ceramic capacitors, disks (dielectric ceramic)",
        "lambda_base": 0.16,
        "cycling_coeff": 3.3e-3,
        "maps_to": ("capacitor", "variable", "standard"),
    },

    # =====================================================================
    # =============  SECTION 11 -- RESISTORS AND POTENTIOMETERS  ==========
    # (IEC 60115 fixed resistors, IEC 60393 potentiometers -- the component
    # specification standards IEC 62380 cites for these types. They used to be
    # appended to each `label`, which put them in every dropdown option; the
    # reference belongs with the section, not repeated on six UI strings.)
    # KEY PROPERTY OF THIS FAMILY: every IEC 61709 resistor leaf shares ONE
    # constant set ("resistor"), so the ONLY field that varies between them is
    # theta_ref -- 55 C for the low-power types, 85 C for metal oxide and
    # wirewound. lambda_op therefore depends purely on the DISSIPATION class,
    # which is exactly the axis IEC 62380 splits on. The mappings below line those
    # two up: 62380 low-dissipation -> a 55 C leaf, high-dissipation -> an 85 C
    # leaf. Choices among the 55 C leaves are invisible to lambda_op and matter
    # only for the Annex A.7 mode split.
    #
    # NOT MAPPED, deliberately: thin_film_hybrid and thick_film_hybrid. Those are
    # resistors DEPOSITED INSIDE a hybrid circuit, not discrete parts, and
    # section 11 is about discrete resistors -- mapping a discrete type onto a
    # hybrid leaf would be a category error. They remain available as overrides
    # for anyone analysing a hybrid module.
    # =====================================================================

    # === 11.1 / 11.3 -- fixed film, low vs high dissipation ==============
    ("resistor", "film", "low_dissipation"): {
        "section": "11.1",
        "label": "Fixed, low dissipation film resistors - high stability (rs), general purpose (rc), minimelf",
        "lambda_base": 0.1,
        "cycling_coeff": 1.4e-3,
        # Default is metal film: "high stability (rs)" is the metal-film role and
        # is named first in the section title, and metal film is the predominant
        # modern low-power film type. Same lambda_base and theta_ref for every
        # candidate, so only the mode split turns on this choice.
        "maps_to": ("resistor", "metal_film", "standard"),
        "ambiguous": True,
        "alternatives": [
            ("resistor", "carbon_film", "standard"),
            ("resistor", "thin_film_hybrid", "standard"),
            ("resistor", "thick_film_hybrid", "standard"),
        ],
        "notes": [_RES_FILM_AMBIGUOUS_NOTE],
    },
    ("resistor", "film", "high_dissipation"): {
        "section": "11.3",
        "label": "Fixed, high dissipation film resistors",
        "lambda_base": 0.4,
        "cycling_coeff": 1.4e-3,
        "maps_to": ("resistor", "metal_oxide", "standard"),
        "notes": [_RES_HIGH_DISSIPATION_NOTE],
    },

    # === 11.2 -- hot moulded carbon composition ==========================
    ("resistor", "carbon_composition", "hot_moulded"): {
        "section": "11.2",
        "label": "Hot molded carbon composition, fixed resistors",
        "lambda_base": 0.5,
        "cycling_coeff": 1.4e-3,
        "maps_to": ("resistor", "carbon_film", "standard"),
        "notes": [_RES_CARBON_COMPOSITION_NOTE],
    },

    # === 11.4 / 11.5 -- wirewound, low vs high dissipation ===============
    # Both map to the SAME 61709 leaf: 62380 carries the dissipation distinction
    # in its base rate (0.3 vs 0.4) while 61709 has one wirewound row, so the two
    # correctly share a stress model. The mirror image of the ceramic capacitors,
    # where one 61709 leaf was disambiguated by an extra input.
    ("resistor", "wirewound", "low_dissipation"): {
        "section": "11.4",
        "label": "Low dissipation wirewound resistors",
        "lambda_base": 0.3,
        "cycling_coeff": 1.4e-3,
        "maps_to": ("resistor", "wire_wound", "standard"),
        "notes": [_RES_LOW_DISS_WIREWOUND_NOTE],
    },
    ("resistor", "wirewound", "high_dissipation"): {
        "section": "11.5",
        "label": "High dissipation wirewound resistors",
        "lambda_base": 0.4,
        "cycling_coeff": 1.4e-3,
        "maps_to": ("resistor", "wire_wound", "standard"),
    },

    # === 11.6 -- SMD film + resistive array ==============================
    # The model multiplies the temperature term by sqrt(N) (N = resistors in the
    # array). That sits INSIDE the bracket, so like pi_A in 10.5 it is a scaling
    # factor on the stress term, not part of the leading constant: lambda_base is
    # 0.01. IEC 61709 has no equivalent, so the array count does not enter the
    # calculation -- recorded here so the omission is documented, not invisible.
    ("resistor", "surface_mount_film", "low_dissipation_array"): {
        "section": "11.6",
        "label": "Fixed, low dissipation surface mounting resistors and resistive array",
        "lambda_base": 0.01,
        "cycling_coeff": 3.3e-3,
        "maps_to": ("resistor", "network_film", "standard"),
    },

    # === 11.7 -- non-wirewound cermet potentiometer ======================
    # pi_Y (annual shaft-rotation count) multiplies the temperature term inside
    # the bracket -- a stress factor, not part of lambda_base, and 61709 has no
    # equivalent for it.
    ("potentiometer", "cermet_non_wirewound", "one_or_several_turn"): {
        "section": "11.7",
        "label": "Non wirewound cermet potentiometer (one or several turn)",
        "lambda_base": 0.3,
        "cycling_coeff": 1.2e-3,
        "maps_to": ("resistor", "variable", "standard"),
        "notes": [_POT_CERMET_NOTE],
    },

    # =====================================================================
    # =========  SECTION 12 -- INDUCTORS, TRANSFORMERS AND COILS  =========
    # ONE mathematical model with a per-type lambda_0 table (unlike sections 10
    # and 11, which give a model per subsection), so all five types share section
    # "12" and differ only in lambda_base.
    #
    # LOWEST-RISK FAMILY SO FAR: every IEC 61709 inductor leaf shares one constant
    # set (Table 45) AND maps to the same Annex A.7 row ("Inductive devices",
    # 80 % open / 20 % short), so the mode split is identical whichever leaf is
    # chosen and only theta_ref varies (55 / 60 / 85). No mapping choice in this
    # section changes the failure modes -- which is why NONE of these rows is
    # marked ambiguous: an ambiguity flag should mean "this decision has
    # consequences", and here only the power class does.
    #
    # emc/gt_3a becomes override-only: reachable, never a default.
    # =====================================================================

    # === 12 -- inductors =================================================
    ("inductor", "low_current", "fixed"): {
        "section": "12",
        "label": "Low current inductors, fixed",
        "lambda_base": 0.2,
        "cycling_coeff": 7.0e-3,
        "maps_to": ("inductor", "emc", "le_3a"),
        "notes": [_IND_LOW_CURRENT_NOTE],
    },
    ("inductor", "low_current", "variable"): {
        "section": "12",
        "label": "Low current inductors, variable",
        "lambda_base": 0.4,
        "cycling_coeff": 7.0e-3,
        "maps_to": ("inductor", "emc", "le_3a"),
        "notes": [_IND_LOW_CURRENT_NOTE, _IND_VARIABLE_NOTE],
    },
    ("inductor", "power", "standard"): {
        "section": "12",
        "label": "Power inductors (50 Hz, chopping, filtering)",
        "lambda_base": 0.6,
        "cycling_coeff": 7.0e-3,
        "maps_to": ("inductor", "high_frequency", "standard"),
        "notes": [_IND_POWER_NOTE],
    },

    # === 12 -- transformers ==============================================
    ("transformer", "signal", "standard"): {
        "section": "12",
        "label": "Signal transformers",
        "lambda_base": 1.5,
        "cycling_coeff": 7.0e-3,
        "maps_to": ("inductor", "low_frequency", "standard"),
        "notes": [_TRANSFORMER_CLASS_NOTE],
    },
    ("transformer", "power", "standard"): {
        "section": "12",
        "label": "Power transformers",
        "lambda_base": 3.0,
        "cycling_coeff": 7.0e-3,
        "maps_to": ("inductor", "mains_smps_transformer", "standard"),
        "notes": [_TRANSFORMER_CLASS_NOTE],
    },

    # =====================================================================
    # ====  SECTION 13 -- MICROWAVE PASSIVE, PIEZOELECTRIC, SAW FILTERS  ==
    # (IEC 61261, IEC 61019, IEC 60368)
    #
    # THE SECTION WHERE BOTH STANDARDS AGREE THERE IS NOTHING TO MODEL. The 62380
    # model's first bracket is a bare duty-cycle ratio tau_on/(tau_on+tau_off) --
    # no pi_t -- and IEC 61709 likewise gives microwave (12.2) and other-passive
    # (13.2) components no stress model. So lambda_op = lambda_ref, and since
    # neither family appears in Annex A, none of these types produces a mode split.
    #
    # Consequently NO row here is marked ambiguous: no mapping choice in this
    # section can change a computed number. The 61709 leaf still matters as a
    # DESCRIPTION recorded in the artifact, which is why each interpreted mapping
    # carries a note saying what was chosen and why.
    #
    # One structural difference from sections 10-12: the cycling coefficient
    # multiplies lambda_0 here rather than standing as an independent term. Moot,
    # since the cycling term is not carried either way.
    # =====================================================================

    # === 13.1 -- microwave passive components ============================
    ("microwave_passive", "fixed", "standard"): {
        "section": "13.1",
        "label": "Microwave passive components, fixed",
        "lambda_base": 2.0,
        "cycling_coeff": 3.0e-3,
        "maps_to": ("microwave", "fixed_element", "standard"),
        "notes": [_S13_NO_STRESS_NOTE],
    },
    ("microwave_passive", "variable", "standard"): {
        "section": "13.1",
        "label": "Microwave passive components, variables",
        "lambda_base": 4.0,
        "cycling_coeff": 3.0e-3,
        "maps_to": ("microwave", "variable_element", "standard"),
        "notes": [_S13_NO_STRESS_NOTE],
    },
    ("microwave_passive", "ferrite", "standard"): {
        "section": "13.1",
        "label": "Microwave passive components, with ferrite",
        "lambda_base": 4.0,
        "cycling_coeff": 3.0e-3,
        "maps_to": ("microwave", "ferrite_transmitter", "standard"),
        "notes": [_S13_NO_STRESS_NOTE, _S13_FERRITE_NOTE],
    },

    # === 13.2 -- piezoelectric components ================================
    ("piezoelectric", "resonator", "quartz_or_ceramic"): {
        "section": "13.2",
        "label": "Resonators quartz or ceramic filters",
        "lambda_base": 5.0,
        "cycling_coeff": 3.0e-3,
        "maps_to": ("other_passive", "crystal", "standard"),
        "notes": [_S13_NO_STRESS_NOTE, _S13_RESONATOR_NOTE],
    },
    ("piezoelectric", "oscillator", "xo_pxo"): {
        "section": "13.2",
        "label": "Oscillators: XO, PXO",
        "lambda_base": 10.0,
        "cycling_coeff": 3.0e-3,
        "maps_to": ("other_passive", "crystal_oscillator", "standard"),
        "notes": [_S13_NO_STRESS_NOTE, _S13_OSCILLATOR_NOTE],
    },
    ("piezoelectric", "oscillator", "vcxo_tcxo"): {
        "section": "13.2",
        "label": "Oscillators: VCXO, TCXO",
        "lambda_base": 15.0,
        "cycling_coeff": 3.0e-3,
        "maps_to": ("other_passive", "crystal_oscillator", "standard"),
        "notes": [_S13_NO_STRESS_NOTE, _S13_OSCILLATOR_NOTE],
    },
    ("piezoelectric", "oscillator", "ocxo"): {
        "section": "13.2",
        "label": "Oscillators: OCXO",
        "lambda_base": 30.0,
        "cycling_coeff": 3.0e-3,
        "maps_to": ("other_passive", "crystal_oscillator", "standard"),
        "notes": [_S13_NO_STRESS_NOTE, _S13_OSCILLATOR_NOTE],
    },

    # === 13.3 -- surface acoustic wave filters ===========================
    ("acoustic_wave_filter", "saw", "standard"): {
        "section": "13.3",
        "label": "Acoustic wave filters",
        "lambda_base": 15.0,
        "cycling_coeff": 3.0e-3,
        # Table 48 bundles SAW filters with SAW oscillators and VCOs in one row.
        "maps_to": ("other_passive", "saw_vco", "standard"),
        "notes": [_S13_NO_STRESS_NOTE],
    },

    # =====================================================================
    # ======================  SECTION 14 -- RELAYS  =======================
    # (IEC 60255)
    #
    # THE FAMILY WHERE THE MAPPING CHANGES A NUMBER. Every earlier section mapped
    # onto 61709 leaves that either shared one constant set (resistors, inductors)
    # or had no stress model at all (microwave, other passive). Relays are
    # different: clause 16 gives them lambda_ref * pi_ES * pi_S * pi_T, and the
    # relay CLASS on the mapped leaf selects which pi_ES table is used. So an
    # override here is a change to the computed result, not just to a description
    # -- which is why two of these four rows are marked ambiguous.
    #
    # 14.1 is prose in the standard (no failure-rate row), so there is no entry
    # for it. Four types map onto three leaves; automotive is never a default.
    #
    # Dropped stress factors, as everywhere: pi_t, pi_T, pi_Y, pi_C (= pi_C1 or
    # pi_C2) and -- on 14.3-14.5 only -- pi_p. IEC 61709 has its own pi_ES/pi_S/
    # pi_T, so these are not carried across.
    # =====================================================================

    # === 14.2 -- mercury wetted reed relays, low power ===================
    ("relay", "reed_mercury_wetted", "low_power"): {
        "section": "14.2",
        "label": "Mercury wetted reed relays, low power - balanced / latching balanced (power up to 250 W)",
        "lambda_base": 0.3,
        "cycling_coeff": 2.7e-3,
        "maps_to": ("relay", "low_current", "standard"),
        "notes": [_S14_STRESS_NOTE, _S14_NO_AUTOMOTIVE_NOTE],
    },

    # === 14.3 -- dry reed relays =========================================
    ("relay", "reed_dry", "standard"): {
        "section": "14.3",
        "label": "Dry reed relays - balanced / latching balanced (power up to 150 W)",
        "lambda_base": 0.75,
        "cycling_coeff": 2.7e-3,
        "maps_to": ("relay", "low_current", "standard"),
        "ambiguous": True,
        "alternatives": [("relay", "general_purpose", "standard")],
        "notes": [_S14_STRESS_NOTE, _S14_DRY_REED_NOTE],
    },

    # === 14.4 -- electromechanical, miniature or card ====================
    ("relay", "electromechanical", "miniature_or_card"): {
        "section": "14.4",
        "label": "Electromechanical relays, miniature or card - European type, thermal relays (power up to 500 W)",
        "lambda_base": 1.5,
        "cycling_coeff": 2.7e-3,
        "maps_to": ("relay", "general_purpose", "standard"),
        "notes": [_S14_STRESS_NOTE, _S14_NO_AUTOMOTIVE_NOTE],
    },

    # === 14.5 -- industrial / HV vacuum / power mercury wetted ===========
    # NOTE the inversion against 14.4: this row's base rate (0.5) is LOWER than
    # the miniature relay's (1.5). Transcribed as printed; industrial relays are
    # built more robustly, so it is plausible rather than a typo -- but it is the
    # kind of value worth re-checking against the standard.
    ("relay", "industrial", "standard"): {
        "section": "14.5",
        "label": "Industrial relays, high voltage vacuum relays, power mercury wetted relays",
        "lambda_base": 0.5,
        "cycling_coeff": 2.7e-3,
        "maps_to": ("relay", "general_purpose", "standard"),
        "ambiguous": True,
        "alternatives": [("relay", "low_current", "standard")],
        "notes": [_S14_STRESS_NOTE, _S14_INDUSTRIAL_NOTE],
    },

    # =====================================================================
    # ================  SECTION 15 -- SWITCHES AND KEYBOARDS  =============
    # (IEC 60948)
    #
    # TWO THINGS SET THIS SECTION APART.
    #
    # 1. N IS PART OF THE BASE RATE, and is not carried. The model reads
    #    lambda = lambda_0 * N * (1 + cycling...), so unlike section 11.6's sqrt(N)
    #    or 10.5's pi_A -- both INSIDE the stress bracket -- N multiplies the base
    #    rate directly. lambda_base below is lambda_0, i.e. per switching element.
    #    See _S15_N_NOTE: enter multi-element parts per element.
    #
    # 2. THE 62380 TYPE CANNOT DETERMINE THE 61709 CATEGORY. 61709 Table 57 splits
    #    on contact stress, 62380 on mechanism, and the categories select different
    #    pi_ES tables -- so three of these four rows are ambiguous, and the choice
    #    changes lambda_op. Only the keyboard has an exact counterpart.
    #
    # The 1,5 FIT table row lists toggle switches, push-button switches and
    # keyboards as three separate lines sharing one rate. They are kept as three
    # KEYS here rather than one, because 61709 treats them differently -- a
    # keyboard maps exactly, the other two do not -- and one key would force the
    # wrong pi_ES onto two of the three.
    #
    # There is no pi_t term in this model at all.
    # =====================================================================

    ("switch", "toggle", "standard"): {
        "section": "15",
        "label": "Toggle switches",
        "lambda_base": 1.5,
        "cycling_coeff": 2.7e-3,
        "maps_to": ("switch", "light_current", "standard"),
        "ambiguous": True,
        "alternatives": [("switch", "higher_load", "standard")],
        "notes": [_S15_CATEGORY_NOTE, _S15_N_NOTE],
    },
    ("switch", "push_button", "standard"): {
        "section": "15",
        "label": "Push button switches",
        "lambda_base": 1.5,
        "cycling_coeff": 2.7e-3,
        "maps_to": ("switch", "light_current", "standard"),
        "ambiguous": True,
        "alternatives": [("switch", "higher_load", "standard")],
        "notes": [_S15_CATEGORY_NOTE, _S15_N_NOTE],
    },
    ("switch", "rotary", "standard"): {
        "section": "15",
        "label": "Rotary switches",
        "lambda_base": 2.5,
        "cycling_coeff": 2.7e-3,
        "maps_to": ("switch", "light_current", "standard"),
        "ambiguous": True,
        "alternatives": [("switch", "higher_load", "standard")],
        "notes": [_S15_CATEGORY_NOTE, _S15_N_NOTE],
    },
    # A keyboard is not a switch in 62380's own heading ("Switches AND
    # keyboards"), and it is the one type here with an exact 61709 counterpart --
    # hence its own class, and no ambiguity flag.
    ("keyboard", "standard", "standard"): {
        "section": "15",
        "label": "Keyboards",
        "lambda_base": 1.5,
        "cycling_coeff": 2.7e-3,
        "maps_to": ("switch", "dip_fix_coding_foil", "standard"),
        "notes": [_S15_KEYBOARD_NOTE, _S15_N_NOTE],
    },

    # =====================================================================
    # ====================  SECTION 16 -- CONNECTORS  =====================
    #
    # PER CONTACT PAIR, NOT PER CONNECTOR. That is the thing to know about this
    # section: 62380 states these rates for a contact pair, and the contact count
    # lives inside pi_C, a stress factor we do not carry. So lambda_base is the
    # rate for one contact pair -- see _S16_CONTACT_PAIR_NOTE, which is attached to
    # every row so it reaches the breakdown's flags.
    #
    # Like section 13, IEC 61709 gives this family no stress model and no Annex A
    # modes, so no mapping choice here changes a number and no row is marked
    # ambiguous -- even though 61709 splits by load condition while 62380 splits by
    # shape, which is genuinely undecidable from the 62380 type alone.
    #
    # ONE CLASS, unlike thermistors / potentiometers / keyboards which each got
    # their own: those were named in their section headings ("Capacitors AND
    # thermistors"), whereas section 16 is headed simply "Connectors" and names
    # sockets inside 16.3.
    # =====================================================================

    ("connector", "circular_rectangular", "standard"): {
        "section": "16.1",
        "label": "Circular and rectangular connectors",
        "lambda_base": 0.5,
        "cycling_coeff": 2.7e-3,
        "maps_to": ("connector", "plugin_no_load", "standard"),
        "notes": [_S16_NO_STRESS_NOTE, _S16_LOAD_NOTE, _S16_CONTACT_PAIR_NOTE],
    },
    ("connector", "coaxial", "standard"): {
        "section": "16.2",
        "label": "Coaxial connectors",
        "lambda_base": 0.7,
        "cycling_coeff": 2.7e-3,
        # The one exact counterpart in this section.
        "maps_to": ("connector", "coaxial_plug", "standard"),
        "notes": [_S16_NO_STRESS_NOTE, _S16_CONTACT_PAIR_NOTE],
    },
    ("connector", "pcb", "standard"): {
        "section": "16.3",
        "label": "Printed circuit board connectors (and comparable)",
        "lambda_base": 1.0,
        "cycling_coeff": 2.7e-3,
        "maps_to": ("connector", "plugin_no_load", "standard"),
        "notes": [_S16_NO_STRESS_NOTE, _S16_LOAD_NOTE, _S16_CONTACT_PAIR_NOTE],
    },
    ("connector", "socket", "standard"): {
        "section": "16.3",
        "label": "Sockets",
        "lambda_base": 1.0,
        "cycling_coeff": 2.7e-3,
        "maps_to": ("connector", "plugin_no_load", "standard"),
        "notes": [_S16_NO_STRESS_NOTE, _S16_SOCKET_NOTE, _S16_CONTACT_PAIR_NOTE],
    },

    # =====================================================================
    # =====================  SECTION 17 -- DISPLAYS  ======================
    #
    # !! SECTION NUMBER IS PROVISIONAL !! The heading was cropped on the page this
    # was transcribed from; "17" is inferred from the sequence and is cited in the
    # UI and in every breakdown flag. Verify against the standard and correct the
    # three "section" values below if it differs. Nothing else depends on it.
    #
    # No pi_t in the model (necessary information is the display type alone), and
    # 61709 treats displays under Eq (20) with no stress dependence -- so
    # lambda_op = lambda_ref and there are no Annex A modes. As in sections 13 and
    # 16, no mapping choice changes a number, so nothing is flagged ambiguous.
    #
    # The cycling coefficient here is 2,5e-2 -- an ORDER OF MAGNITUDE larger than
    # every other section's 2,7e-3. Transcribed as printed. Not carried, so it does
    # not affect a result, but it is recorded and worth re-checking.
    # =====================================================================

    ("display", "lcd", "le_10_characters"): {
        "section": "17",
        "label": "LCD <= 10 characters",
        "lambda_base": 50.0,
        "cycling_coeff": 2.5e-2,
        "maps_to": ("opto_emitter", "display_lcd_vfd", "standard"),
        "notes": [_S17_NO_STRESS_NOTE, _S17_ONE_LEAF_NOTE, _S17_SECTION_PROVISIONAL_NOTE],
    },
    ("display", "crt", "ten_inch_with_electronics"): {
        "section": "17",
        "label": "CRT display (10 inches with control electronic)",
        "lambda_base": 2500.0,
        "cycling_coeff": 2.5e-2,
        "maps_to": ("opto_emitter", "display_lcd_vfd", "standard"),
        "notes": [_S17_NO_STRESS_NOTE, _S17_CRT_NOTE, _S17_SECTION_PROVISIONAL_NOTE],
    },
    ("display", "lcd", "ten_inch_with_electronics"): {
        "section": "17",
        "label": "LCD display (10 inches with control electronic)",
        "lambda_base": 1900.0,
        "cycling_coeff": 2.5e-2,
        "maps_to": ("opto_emitter", "display_lcd_vfd", "standard"),
        "notes": [_S17_NO_STRESS_NOTE, _S17_ONE_LEAF_NOTE, _S17_SECTION_PROVISIONAL_NOTE],
    },

    # =====================================================================
    # ================  SECTION 18 -- PROTECTION DEVICES  ================
    # (IEC 60099, IEC 60269, IEC 60738, IEC 61051)
    #
    # ADDITIVE MODEL, NOT MULTIPLICATIVE. Section 18 is lambda = (lambda_0 +
    # pi_I * lambda_EOS) * 1e-9/h: an electrical-overstress term ADDED to the base
    # rate, not a stress factor multiplying it. lambda_ref = lambda_0; the
    # lambda_EOS term (the whole "Electrical environment" table) is dropped, and
    # pi_I -- which only gates that dropped term -- is provenance, not carried.
    #
    # ALL FIVE MAP TO EXISTING other_passive LEAVES, which already have no stress
    # model (Table 48 / clause 13.2), so lambda_op = lambda_ref with no new family
    # and no new leaf. Annex A tabulates no modes for any of them -> Stage 3
    # returns no_table.
    #
    # THE TWO SUPPRESSOR-DIODE ROWS ARE NOT HERE: section 18 gives their rates by
    # reference to 8.2/8.3, so a TVS is selected under section 8. See
    # _S18_TVS_DIODE_NOTE.
    #
    # pi_I BY TYPE (from the section-18 device-type table): thermistor PTC = 1,
    # varistor = 1, fuse = 0, both arrestors = 0. The two pi_I = 1 rows carry the
    # dominant-EOS caution; the pi_I = 0 rows carry the exact-drop note.
    # =====================================================================

    ("protection_device", "thermistor_ptc", "standard"): {
        "section": "18.1",
        "label": "Thermistors (PTC)",
        "lambda_base": 5.0,
        "maps_to": ("other_passive", "thermistor", "ptc"),
        "notes": [_S18_EOS_DROPPED_NOTE, _S18_EOS_DOMINANT_NOTE, _S18_TVS_DIODE_NOTE],
    },
    ("protection_device", "varistor", "standard"): {
        "section": "18",
        "label": "Varistors",
        "lambda_base": 1.0,
        "maps_to": ("other_passive", "varistor", "standard"),
        "notes": [_S18_EOS_DROPPED_NOTE, _S18_EOS_DOMINANT_NOTE],
    },
    ("protection_device", "fuse", "standard"): {
        "section": "18",
        "label": "Fuses",
        "lambda_base": 10.0,
        "maps_to": ("other_passive", "fuse", "standard"),
        "notes": [_S18_EOS_DROPPED_NOTE, _S18_PI_I_ZERO_NOTE],
    },
    ("protection_device", "arrestor", "solid_state"): {
        "section": "18",
        "label": "Arrestors: solid state (100 A - 10/1000 us wave)",
        "lambda_base": 100.0,
        "maps_to": ("other_passive", "surge_arrester", "standard"),
        "notes": [_S18_EOS_DROPPED_NOTE, _S18_PI_I_ZERO_NOTE],
    },
    ("protection_device", "arrestor", "gas_tube"): {
        "section": "18",
        "label": "Arrestors: gas tube (>= 5 kA - 8/20 us wave)",
        "lambda_base": 6000.0,
        "maps_to": ("other_passive", "surge_arrester", "standard"),
        "notes": [_S18_EOS_DROPPED_NOTE, _S18_PI_I_ZERO_NOTE],
    },

    # =====================================================================
    # =====  SECTION 19 -- ENERGY DEVICES, THERMAL MGMT, DISK DRIVE  =====
    # (IEC 60086, IEC 60285, IEC 60535, IEC 60879, IEC 61436, IEC 61440,
    #  and IEC 60146 for converters)
    #
    # THE SECTION WITH NO 61709 FOOTING AT ALL. Unlike every other section --
    # which maps onto a 61709 leaf that at least provides reference conditions --
    # IEC 61709 does not cover these parts. They map onto the dedicated
    # energy_device pass-through family (added to the taxonomy for exactly this
    # purpose), which applies no factors: lambda_op = lambda_ref. See
    # engine/energy_device.py and _S19_NO_61709_NOTE.
    #
    # 19.1-19.5: bare constant, lambda = lambda_0 (no cycling term), so no
    # cycling_coeff. 19.6 converters carry a thermal-cycling bracket, dropped as
    # everywhere -- lambda_ref = lambda_0, coefficient recorded.
    #
    # WEAR-OUT: the standard stars primary batteries, all fans and the disk drive
    # as life-expectancy limited; those carry _S19_WEAROUT_NOTE. The secondary
    # batteries are NOT starred in the source, which is odd -- see
    # _S19_SECONDARY_BATTERY_ODDITY_NOTE, attached to both.
    #
    # Annex A tabulates no modes for any of these -> Stage 3 returns no_table.
    # =====================================================================

    ("energy_device", "battery", "primary"): {
        "section": "19.1",
        "label": "Batteries: primary cells",
        "lambda_base": 20.0,
        "maps_to": ("energy_device", "battery", "primary"),
        "notes": [_S19_NO_61709_NOTE, _S19_WEAROUT_NOTE],
    },
    ("energy_device", "battery", "nicd"): {
        "section": "19.2",
        "label": "Batteries: secondary cells, Ni-Cd",
        "lambda_base": 100.0,
        "maps_to": ("energy_device", "battery", "nicd"),
        "notes": [_S19_NO_61709_NOTE, _S19_SECONDARY_BATTERY_ODDITY_NOTE],
    },
    ("energy_device", "battery", "liion"): {
        "section": "19.2",
        "label": "Batteries: secondary cells, Li-Ion",
        "lambda_base": 150.0,
        "maps_to": ("energy_device", "battery", "liion"),
        "notes": [_S19_NO_61709_NOTE, _S19_SECONDARY_BATTERY_ODDITY_NOTE],
    },
    ("energy_device", "fan", "ic"): {
        "section": "19.3",
        "label": "Fans for integrated circuits (CPU)",
        "lambda_base": 500.0,
        "maps_to": ("energy_device", "fan", "ic"),
        "notes": [_S19_NO_61709_NOTE, _S19_WEAROUT_NOTE],
    },
    ("energy_device", "fan", "ball_bearing"): {
        "section": "19.3",
        "label": "Ball bearing fans",
        "lambda_base": 1500.0,
        "maps_to": ("energy_device", "fan", "ball_bearing"),
        "notes": [_S19_NO_61709_NOTE, _S19_WEAROUT_NOTE],
    },
    ("energy_device", "fan", "bearing"): {
        "section": "19.3",
        "label": "Bearing fans",
        "lambda_base": 2500.0,
        "maps_to": ("energy_device", "fan", "bearing"),
        "notes": [_S19_NO_61709_NOTE, _S19_WEAROUT_NOTE],
    },
    ("energy_device", "thermoelectric_cooler", "standard"): {
        "section": "19.4",
        "label": "Thermo-electric cooler",
        "lambda_base": 20.0,
        "maps_to": ("energy_device", "thermoelectric_cooler", "standard"),
        "notes": [_S19_NO_61709_NOTE],
    },
    ("energy_device", "disk_drive", "standard"): {
        "section": "19.5",
        "label": "Long duration disk drive",
        "lambda_base": 2800.0,
        "maps_to": ("energy_device", "disk_drive", "standard"),
        "notes": [_S19_NO_61709_NOTE, _S19_WEAROUT_NOTE],
    },
    ("energy_device", "converter", "lt_10w"): {
        "section": "19.6",
        "label": "Converters < 10 W",
        "lambda_base": 100.0,
        "cycling_coeff": 3.0e-3,
        "maps_to": ("energy_device", "converter", "lt_10w"),
        "notes": [_S19_NO_61709_NOTE, _S19_CONVERTER_CYCLING_NOTE],
    },
    ("energy_device", "converter", "10_30w"): {
        "section": "19.6",
        "label": "Converters between 10 W and 30 W",
        "lambda_base": 130.0,
        "cycling_coeff": 3.0e-3,
        "maps_to": ("energy_device", "converter", "10_30w"),
        "notes": [_S19_NO_61709_NOTE, _S19_CONVERTER_CYCLING_NOTE],
    },

    # =====================================================================
    # ================  SECTION 7 -- INTEGRATED CIRCUITS  =================
    # (Table 16 -- values of lambda_1 and lambda_2 for IC families)
    #
    # THE ONE FAMILY WHERE lambda_base IS NOT A TABULATED CONSTANT.
    #   Every other section reduces to a leading constant once the stress terms are
    #   set aside. The IC model does not: its die term is
    #   (lambda_1 * N * e^(-0.35a) + lambda_2) -- needing the transistor count N and
    #   a = (year of manufacture - 1998) -- and it adds a separate PACKAGE term
    #   driven by thermal cycling, plus an electrical-overstress term. By decision,
    #   the user supplies the base rate directly as lambda_die + lambda_package, so
    #   every row here carries base_rate_source="user_die_package" and NO
    #   lambda_base.
    #
    #   lambda_1 / lambda_2 / n_basis are transcribed from Table 16 as REFERENCE
    #   DATA so the table is preserved, but they are never computed with and never
    #   shown in the UI.
    #
    # THE MAPPING IS PARAMETRIC ON ONE SIDE AND TYPED ON THE OTHER.
    #   61709 splits ICs by transistor count / speed / voltage / frequency; Table 16
    #   lists types. Those parameters cannot be read off a 62380 type, and unlike
    #   sections 13/16/17 the choice MATTERS: theta_ref spans 45-95 C across IC
    #   leaves and the voltage requirement differs. Hence many ambiguous rows.
    # =====================================================================

    # === Silicon MOS: standard circuits ==================================
    ("ic", "mos_standard", "digital_micro_dsp"): {
        "section": "7", "label": "MOS standard: digital circuits, micros, DSP",
        "base_rate_source": "user_die_package",
        "lambda_1": 3.4e-6, "lambda_2": 1.7, "n_basis": "4 per gate",
        "cycling_coeff": 2.75e-3,
        "maps_to": ("microprocessor", "cmos", "transistors_50000_to_500000"),
        "ambiguous": True,
        "alternatives": [
            ("microprocessor", "cmos", "transistors_le_5000"),
            ("microprocessor", "cmos", "transistors_5000_to_50000"),
            ("microprocessor", "cmos", "transistors_gt_500000"),
            ("logic", "cmos", "logic_analog_switch_bus"),
        ],
        "notes": [_S7_USER_BASE_NOTE, _S7_PARAMETRIC_NOTE],
    },
    ("ic", "mos_standard", "linear"): {
        "section": "7", "label": "MOS standard: linear circuits",
        "base_rate_source": "user_die_package",
        "lambda_1": 1.0e-2, "lambda_2": 4.2, "n_basis": "actual number",
        "cycling_coeff": 2.75e-3,
        "maps_to": ("analog", "cmos", "opamp_comparator_voltage_monitor"),
        "notes": [_S7_USER_BASE_NOTE],
    },
    ("ic", "mos_standard", "digital_linear_mixed"): {
        "section": "7", "label": "MOS standard: digital / linear circuits (Telecom, CAN, CNA, RAMDAC)",
        "base_rate_source": "user_die_package",
        "lambda_1": 2.7e-4, "lambda_2": 20.0, "n_basis": "actual number",
        "cycling_coeff": 2.75e-3,
        "maps_to": ("asic", "cmos_bicmos", "digital_analog_mixed_50m_to_50e6"),
        "ambiguous": True,
        "alternatives": [
            ("asic", "cmos_bicmos", "digital_analog_mixed_le_50m"),
            ("asic", "cmos_bicmos", "digital_analog_mixed_gt_50e6"),
        ],
        "notes": [_S7_USER_BASE_NOTE, _S7_PARAMETRIC_NOTE],
    },
    ("ic", "mos_standard", "rom"): {
        "section": "7", "label": "MOS standard: ROM (read only memory)",
        "base_rate_source": "user_die_package",
        "lambda_1": 1.7e-7, "lambda_2": 8.8, "n_basis": "1 per bit",
        "cycling_coeff": 2.75e-3,
        "maps_to": ("memory", "mos_cmos_bicmos", "rom_mask"),
        "notes": [_S7_USER_BASE_NOTE],
    },
    ("ic", "mos_standard", "dram_video_audio"): {
        "section": "7", "label": "MOS standard: DRAM / VideoRAM / AudioRAM (dynamic RAM)",
        "base_rate_source": "user_die_package",
        "lambda_1": 1.0e-7, "lambda_2": 5.6, "n_basis": "1 per bit",
        "cycling_coeff": 2.75e-3,
        "maps_to": ("memory", "mos_cmos_bicmos", "ram_dynamic"),
        "notes": [_S7_USER_BASE_NOTE],
    },
    ("ic", "mos_standard", "sram_high_speed_fifo"): {
        "section": "7", "label": "MOS standard: high speed SRAM, FIFO",
        "base_rate_source": "user_die_package",
        "lambda_1": 1.7e-7, "lambda_2": 8.8, "n_basis": "4 per bit",
        "cycling_coeff": 2.75e-3,
        "maps_to": ("memory", "mos_cmos_bicmos", "ram_fifo_static_fast_lt_30ns"),
        "notes": [_S7_USER_BASE_NOTE],
    },
    ("ic", "mos_standard", "sram_low_consumption"): {
        "section": "7", "label": "MOS standard: low consumption SRAM (CMOS)",
        "base_rate_source": "user_die_package",
        "lambda_1": 1.7e-7, "lambda_2": 8.8, "n_basis": "6 per bit",
        "cycling_coeff": 2.75e-3,
        "maps_to": ("memory", "mos_cmos_bicmos", "ram_fifo_static_slow_ge_30ns"),
        "notes": [_S7_USER_BASE_NOTE],
    },
    ("ic", "mos_standard", "sram_double_access"): {
        "section": "7", "label": "MOS standard: double access SRAM",
        "base_rate_source": "user_die_package",
        "lambda_1": 1.7e-7, "lambda_2": 8.8, "n_basis": "8 per bit",
        "cycling_coeff": 2.75e-3,
        # 61709 splits static RAM by ACCESS SPEED, which this type does not state.
        # Both candidates carry theta_ref 55 C and the same constants, so the choice
        # does not change lambda_op -- only the description.
        "maps_to": ("memory", "mos_cmos_bicmos", "ram_fifo_static_slow_ge_30ns"),
        "alternatives": [("memory", "mos_cmos_bicmos", "ram_fifo_static_fast_lt_30ns")],
        "notes": [_S7_USER_BASE_NOTE],
    },
    ("ic", "mos_standard", "eprom_uvprom_reprom"): {
        "section": "7", "label": "MOS standard: EPROM, UVPROM, REPROM (UV erasable)",
        "base_rate_source": "user_die_package",
        "lambda_1": 2.6e-7, "lambda_2": 34.0, "n_basis": "1 per programmable point",
        "cycling_coeff": 2.75e-3,
        "maps_to": ("memory", "mos_cmos_bicmos", "eprom_otprom"),
        "notes": [_S7_USER_BASE_NOTE],
    },
    ("ic", "mos_standard", "otp"): {
        "section": "7", "label": "MOS standard: OTP (one time programmable EPROM)",
        "base_rate_source": "user_die_package",
        "lambda_1": 2.6e-7, "lambda_2": 34.0, "n_basis": "1 per programmable point",
        "cycling_coeff": 2.75e-3,
        # 61709 bundles EPROM and OTPROM in one row, so both 62380 types land there.
        "maps_to": ("memory", "mos_cmos_bicmos", "eprom_otprom"),
        "notes": [_S7_USER_BASE_NOTE],
    },
    ("ic", "mos_standard", "flash"): {
        "section": "7", "label": "MOS standard: FLASH (electrically erasable, block)",
        "base_rate_source": "user_die_package",
        "lambda_1": 6.5e-7, "lambda_2": 16.0, "n_basis": "2 per programmable point",
        "cycling_coeff": 2.75e-3,
        "maps_to": ("memory", "mos_cmos_bicmos", "flash"),
        "notes": [_S7_USER_BASE_NOTE],
    },
    ("ic", "mos_standard", "eeprom_flash_eeprom"): {
        "section": "7", "label": "MOS standard: EEPROM, flash EEPROM (erasable by word)",
        "base_rate_source": "user_die_package",
        "lambda_1": 6.5e-7, "lambda_2": 16.0, "n_basis": "2 per programmable point",
        "cycling_coeff": 2.75e-3,
        "maps_to": ("memory", "mos_cmos_bicmos", "eeprom_earom"),
        "notes": [_S7_USER_BASE_NOTE],
    },

    # === Silicon MOS: ASIC circuits ======================================
    # 61709 has no PURE-DIGITAL CMOS ASIC leaf: its asic/cmos_bicmos rows are all
    # digital-analog MIXED (split by frequency) or high-voltage. A digital gate
    # array therefore has no exact counterpart, hence the ambiguity on both rows.
    ("ic", "mos_asic", "standard_cell_full_custom"): {
        "section": "7", "label": "MOS ASIC: standard cell, full custom",
        "base_rate_source": "user_die_package",
        "lambda_1": 1.2e-5, "lambda_2": 10.0, "n_basis": "4 per gate",
        "cycling_coeff": 2.75e-3,
        "maps_to": ("asic", "cmos_bicmos", "digital_analog_mixed_le_50m"),
        "ambiguous": True,
        "alternatives": [
            ("asic", "cmos_bicmos", "digital_analog_mixed_50m_to_50e6"),
            ("asic", "cmos_bicmos", "digital_analog_mixed_gt_50e6"),
            ("asic", "nmos", "all"),
        ],
        "notes": [_S7_USER_BASE_NOTE, _S7_PARAMETRIC_NOTE],
    },
    ("ic", "mos_asic", "gate_arrays"): {
        "section": "7", "label": "MOS ASIC: gate arrays",
        "base_rate_source": "user_die_package",
        "lambda_1": 2.0e-5, "lambda_2": 10.0, "n_basis": "4 per gate",
        "cycling_coeff": 2.75e-3,
        "maps_to": ("asic", "cmos_bicmos", "digital_analog_mixed_le_50m"),
        "ambiguous": True,
        "alternatives": [
            ("asic", "cmos_bicmos", "digital_analog_mixed_50m_to_50e6"),
            ("asic", "cmos_bicmos", "digital_analog_mixed_gt_50e6"),
        ],
        "notes": [_S7_USER_BASE_NOTE, _S7_PARAMETRIC_NOTE],
    },
    ("ic", "mos_asic", "lca_ram_based"): {
        "section": "7", "label": "MOS ASIC: LCA (RAM based) - logic cell array",
        "base_rate_source": "user_die_package",
        "lambda_1": 4.0e-5, "lambda_2": 8.8, "n_basis": "40 per gate",
        "cycling_coeff": 2.75e-3,
        "maps_to": ("asic_pld_erasable", "nmos_cmos", "ram_basis"),
        "notes": [_S7_USER_BASE_NOTE],
    },
    ("ic", "mos_asic", "pld_gal_pal"): {
        "section": "7", "label": "MOS ASIC: PLD (GAL, PAL) - electrically programmable and erasable",
        "base_rate_source": "user_die_package",
        "lambda_1": 1.2e-3, "lambda_2": 16.0, "n_basis": "3 per grid point",
        "cycling_coeff": 2.75e-3,
        # 61709 splits erasable PLDs by GATE COUNT (<=5000 / >5000), which the type
        # does not state -- and the two carry theta_ref 70 C and 80 C, so this one
        # does change lambda_op.
        "maps_to": ("asic_pld_erasable", "nmos_cmos", "eeprom_basis_gt_5000"),
        "ambiguous": True,
        "alternatives": [("asic_pld_erasable", "nmos_cmos", "eprom_basis_le_5000")],
        "notes": [_S7_USER_BASE_NOTE, _S7_PARAMETRIC_NOTE],
    },
    ("ic", "mos_asic", "cpld_epld_max_flex_fpga"): {
        "section": "7", "label": "MOS ASIC: CPLD (EPLD, MAX, FLEX, FPGA) - interconnected macrocells",
        "base_rate_source": "user_die_package",
        "lambda_1": 2.0e-5, "lambda_2": 34.0, "n_basis": "100 per macrocell",
        "cycling_coeff": 2.75e-3,
        "maps_to": ("asic_pld_erasable", "nmos_cmos", "flash_eprom"),
        "ambiguous": True,
        "alternatives": [
            ("asic_pld_erasable", "nmos_cmos", "ram_basis"),
            ("asic_pld_erasable", "nmos_cmos", "eeprom_basis_gt_5000"),
        ],
        "notes": [_S7_USER_BASE_NOTE, _S7_PARAMETRIC_NOTE],
    },

    # === Silicon bipolar circuits ========================================
    ("ic", "bipolar", "digital"): {
        "section": "7", "label": "Bipolar: digital circuits (TTL, MTTL, LSTTL, FET, JFET, ECL, ...)",
        "base_rate_source": "user_die_package",
        "lambda_1": 6.0e-4, "lambda_2": 1.7, "n_basis": "3 per gate",
        "cycling_coeff": 2.75e-3,
        # 61709 splits bipolar logic into six leaves by LOGIC FAMILY, spanning
        # theta_ref 45-80 C -- so this choice moves lambda_op materially.
        "maps_to": ("logic", "bipolar", "ttl_ls_als_s_f_logic"),
        "ambiguous": True,
        "alternatives": [
            ("logic", "bipolar", "ttl_s_logic_plus_bus"),
            ("logic", "bipolar", "bus_interface"),
            ("logic", "bipolar", "ecl_10000"),
            ("logic", "bipolar", "ecl_100000"),
            ("logic", "bipolar", "ecl_10lv_e_l_100lv_e_i_p"),
        ],
        "notes": [_S7_USER_BASE_NOTE, _S7_PARAMETRIC_NOTE],
    },
    ("ic", "bipolar", "linear_fet_others"): {
        "section": "7", "label": "Bipolar: linear circuits (FET, others)",
        "base_rate_source": "user_die_package",
        "lambda_1": 2.2e-2, "lambda_2": 3.3, "n_basis": "actual number",
        "cycling_coeff": 2.75e-3,
        "maps_to": ("analog", "bipolar_bifet", "opamp_comparator_voltage_monitor"),
        "notes": [_S7_USER_BASE_NOTE],
    },
    ("ic", "bipolar", "mmic"): {
        "section": "7", "label": "Bipolar: MMIC",
        "base_rate_source": "user_die_package",
        "lambda_1": 1.0, "lambda_2": 3.3, "n_basis": "actual number",
        "cycling_coeff": 2.75e-3,
        "maps_to": ("analog_hf", "bipolar", "transmitter_receiver"),
        "ambiguous": True,
        "alternatives": [("analog_hf", "bipolar", "hf_modulator_demod_pll_vco")],
        "notes": [_S7_USER_BASE_NOTE, _S7_PARAMETRIC_NOTE],
    },
    ("ic", "bipolar", "linear_digital_lv_lt_30v"): {
        "section": "7", "label": "Bipolar: linear / digital circuits, low voltage (< 30 V)",
        "base_rate_source": "user_die_package",
        "lambda_1": 2.7e-3, "lambda_2": 20.0, "n_basis": "actual number",
        "cycling_coeff": 2.75e-3,
        # 61709 has no bipolar MIXED-SIGNAL leaf; its asic/bipolar rows are ttl, ecl
        # and hv_gt_50v. None is a match for a low-voltage linear/digital part.
        "maps_to": ("asic", "bipolar", "ttl"),
        "ambiguous": True,
        "alternatives": [
            ("asic", "bipolar", "ecl"),
            ("analog", "bipolar_bifet", "opamp_comparator_voltage_monitor"),
        ],
        "notes": [_S7_USER_BASE_NOTE, _S7_PARAMETRIC_NOTE],
    },
    ("ic", "bipolar", "linear_digital_hv_ge_30v"): {
        "section": "7", "label": "Bipolar: linear / digital circuits, high voltage (>= 30 V)",
        "base_rate_source": "user_die_package",
        "lambda_1": 2.7e-2, "lambda_2": 20.0, "n_basis": "actual number",
        "cycling_coeff": 2.75e-3,
        # NOTE THE THRESHOLD MISMATCH: 62380 says >= 30 V, 61709's high-voltage row
        # says > 50 V. A part between 30 V and 50 V is high voltage to one standard
        # and not to the other.
        "maps_to": ("asic", "bipolar", "hv_gt_50v"),
        "ambiguous": True,
        "alternatives": [("asic", "bipolar", "ttl")],
        "notes": [_S7_USER_BASE_NOTE, _S7_PARAMETRIC_NOTE],
    },
    ("ic", "bipolar", "sram"): {
        "section": "7", "label": "Bipolar: SRAM (static read access memories)",
        "base_rate_source": "user_die_package",
        "lambda_1": 3.0e-4, "lambda_2": 1.7, "n_basis": "2.5 per bit",
        "cycling_coeff": 2.75e-3,
        "maps_to": ("memory", "bipolar", "ram_fifo_static"),
        "notes": [_S7_USER_BASE_NOTE],
    },
    ("ic", "bipolar", "prom"): {
        "section": "7", "label": "Bipolar: PROM (programmable read only memory)",
        "base_rate_source": "user_die_package",
        "lambda_1": 1.5e-4, "lambda_2": 32.0, "n_basis": "1.2 per programmable point",
        "cycling_coeff": 2.75e-3,
        "maps_to": ("memory", "bipolar", "prom"),
        "notes": [_S7_USER_BASE_NOTE],
    },
    ("ic", "bipolar", "pld_pal_otp"): {
        "section": "7", "label": "Bipolar: PLD (PAL), one time electrically programmable logic array",
        "base_rate_source": "user_die_package",
        "lambda_1": 1.5e-4, "lambda_2": 32.0, "n_basis": "1.6 per grid point",
        "cycling_coeff": 2.75e-3,
        "maps_to": ("asic_pld_nonerasable", "bipolar", "ttl"),
        "ambiguous": True,
        "alternatives": [("asic_pld_nonerasable", "bipolar", "ecl")],
        "notes": [_S7_USER_BASE_NOTE, _S7_PARAMETRIC_NOTE],
    },
    ("ic", "bipolar", "gate_arrays"): {
        "section": "7", "label": "Bipolar: gate arrays",
        "base_rate_source": "user_die_package",
        "lambda_1": 1.0e-3, "lambda_2": 10.0, "n_basis": "3 per gate",
        "cycling_coeff": 2.75e-3,
        "maps_to": ("asic", "bipolar", "ttl"),
        "ambiguous": True,
        "alternatives": [("asic", "bipolar", "ecl")],
        "notes": [_S7_USER_BASE_NOTE, _S7_PARAMETRIC_NOTE],
    },

    # === Silicon BICMOS circuits =========================================
    ("ic", "bicmos", "digital"): {
        "section": "7", "label": "BICMOS: digital circuits",
        "base_rate_source": "user_die_package",
        "lambda_1": 1.0e-6, "lambda_2": 1.7, "n_basis": "4 per gate",
        "cycling_coeff": 2.75e-3,
        "maps_to": ("logic", "bicmos", "logic"),
        "ambiguous": True,
        "alternatives": [
            ("microprocessor", "bicmos", "all"),
            ("logic", "bicmos", "bus_interface_abt_bct"),
            ("logic", "bicmos", "bus_driver_receiver"),
        ],
        "notes": [_S7_USER_BASE_NOTE, _S7_PARAMETRIC_NOTE],
    },
    ("ic", "bicmos", "linear_digital_lv_lt_6v"): {
        "section": "7", "label": "BICMOS: linear / digital circuits, low voltage (< 6 V)",
        "base_rate_source": "user_die_package",
        "lambda_1": 2.7e-4, "lambda_2": 20.0, "n_basis": "actual number",
        "cycling_coeff": 2.75e-3,
        "maps_to": ("asic", "cmos_bicmos", "digital_analog_mixed_le_50m"),
        "ambiguous": True,
        "alternatives": [
            ("asic", "cmos_bicmos", "digital_analog_mixed_50m_to_50e6"),
            ("asic", "cmos_bicmos", "digital_analog_mixed_gt_50e6"),
        ],
        "notes": [_S7_USER_BASE_NOTE, _S7_PARAMETRIC_NOTE],
    },
    ("ic", "bicmos", "linear_digital_hv_ge_6v_smart_power"): {
        "section": "7", "label": "BICMOS: linear / digital circuits, high voltage (>= 6 V) and smart power",
        "base_rate_source": "user_die_package",
        "lambda_1": 2.7e-5, "lambda_2": 20.0, "n_basis": "actual number",
        "cycling_coeff": 2.75e-3,
        # Threshold mismatch again: >= 6 V here, > 50 V for the 61709 leaf.
        "maps_to": ("asic", "cmos_bicmos", "hv_gt_50v"),
        "notes": [_S7_USER_BASE_NOTE],
    },
    ("ic", "bicmos", "sram"): {
        "section": "7", "label": "BICMOS: SRAM (static read access memory)",
        "base_rate_source": "user_die_package",
        "lambda_1": 6.8e-5, "lambda_2": 8.8, "n_basis": "4 per bit",
        "cycling_coeff": 2.75e-3,
        "maps_to": ("memory", "mos_cmos_bicmos", "ram_fifo_static_slow_ge_30ns"),
        "alternatives": [("memory", "mos_cmos_bicmos", "ram_fifo_static_fast_lt_30ns")],
        "notes": [_S7_USER_BASE_NOTE],
    },
    ("ic", "bicmos", "gate_arrays"): {
        "section": "7", "label": "BICMOS: gate arrays",
        "base_rate_source": "user_die_package",
        "lambda_1": 6.4e-5, "lambda_2": 10.0, "n_basis": "4 per gate",
        "cycling_coeff": 2.75e-3,
        "maps_to": ("asic", "cmos_bicmos", "digital_analog_mixed_le_50m"),
        "ambiguous": True,
        "alternatives": [
            ("asic", "cmos_bicmos", "digital_analog_mixed_50m_to_50e6"),
            ("asic", "cmos_bicmos", "digital_analog_mixed_gt_50e6"),
        ],
        "notes": [_S7_USER_BASE_NOTE, _S7_PARAMETRIC_NOTE],
    },

    # === Gallium arsenide ================================================
    # TODO -- AWAITING A TEAM DECISION. IEC 61709 has exactly ONE GaAs integrated
    # circuit row (analog_hf/gaas/power_amp_receiver), and it is ANALOG. The two
    # GaAs DIGITAL types below therefore have no mapping target at all, so they are
    # transcribed here complete but left commented out: a live row with no target
    # would be selectable in the UI and then fail at compute time, because the
    # IEC 61709 operating norm requires a component triple. Decide whether to add
    # 61709 leaves for GaAs digital ICs, or to leave these parts to base = Custom,
    # then uncomment with the agreed mapping.
    #
    # ("ic", "gaas", "digital_normally_on"): {
    #     "section": "7", "label": "Gallium arsenide: digital, with only normally on transistors",
    #     "base_rate_source": "user_die_package",
    #     "lambda_1": 2.5, "lambda_2": 25.0, "n_basis": "5 per gate",
    #     "cycling_coeff": 2.75e-3,
    #     "maps_to": (?, ?, ?),   # no IEC 61709 GaAs digital leaf exists
    # },
    # ("ic", "gaas", "digital_normally_off_and_on"): {
    #     "section": "7", "label": "Gallium arsenide: digital, with normally off and normally on transistors",
    #     "base_rate_source": "user_die_package",
    #     "lambda_1": 4.5e-4, "lambda_2": 16.0, "n_basis": "3 per gate",
    #     "cycling_coeff": 2.75e-3,
    #     "maps_to": (?, ?, ?),   # no IEC 61709 GaAs digital leaf exists
    # },
    ("ic", "gaas", "mmic_low_noise_lt_100mw"): {
        "section": "7", "label": "Gallium arsenide: MMIC, low noise or low power (< 100 mW) microwave circuits",
        "base_rate_source": "user_die_package",
        "lambda_1": 2.0, "lambda_2": 20.0, "n_basis": "actual number",
        "cycling_coeff": 2.75e-3,
        "maps_to": ("analog_hf", "gaas", "power_amp_receiver"),
        "notes": [_S7_USER_BASE_NOTE, _S7_GAAS_MMIC_NOTE],
    },
    ("ic", "gaas", "mmic_power_gt_100mw"): {
        "section": "7", "label": "Gallium arsenide: MMIC, power (> 100 mW) microwave circuits",
        "base_rate_source": "user_die_package",
        "lambda_1": 4.0, "lambda_2": 40.0, "n_basis": "actual number",
        "cycling_coeff": 2.75e-3,
        "maps_to": ("analog_hf", "gaas", "power_amp_receiver"),
        "notes": [_S7_USER_BASE_NOTE],
    },

    # =====================================================================
    # ===  SECTION 8 -- DIODES AND THYRISTORS, TRANSISTORS, OPTOCOUPLERS ==
    # (IEC 60747-xx)
    #
    # Base rate is USER-SUPPLIED (lambda_die + lambda_package), as for integrated
    # circuits: 62380 models these with a die term plus a separate package term.
    # No tabulated rate is carried, so no lambda_base appears below.
    #
    # THE DENSEST MISMATCH SO FAR. 62380 splits semiconductors by POWER CLASS
    # (low power / power) while 61709 splits by DEVICE FAMILY and, for zeners, by
    # FUNCTION. The axes cross, so most rows are ambiguous -- and unlike sections
    # 13/16/17 these choices move lambda_op, because theta_ref across the mapped
    # leaves ranges from 40 C to 110 C.
    #
    # Thyristors get their own class: the section heading names them separately
    # ("Diodes AND thyristors"), the same precedent used for thermistors,
    # potentiometers, transformers and keyboards.
    #
    # NOTE ON THE STANDARD'S OWN TABLES (not carried, recorded here for context):
    # the lambda_0 tables for 8.2/8.3/8.4 are stated at tj = 40 C, while 8.5's is at
    # tj = 100 C. That matters when entering lambda_die by hand -- the same figure
    # means different things across those tables.
    # =====================================================================

    # === 8.2 -- low power diodes ==========================================
    # Silicon signal / PIN / recovery / Schottky up to 3 A; zener up to 1,5 W;
    # transient voltage suppressors; GaAs up to 0,1 W.
    ("diode", "low_power", "signal_lt_1a"): {
        "section": "8.2", "label": "Low power diodes: signal (< 1 A)",
        "base_rate_source": "user_die_package", "cycling_coeff": 2.75e-3,
        "maps_to": ("diode", "universal", "standard"),
        "notes": [_S8_USER_BASE_NOTE],
    },
    ("diode", "low_power", "recovery_rectifier_1a_to_3a"): {
        "section": "8.2", "label": "Low power diodes: recovery, rectifier 1 A to 3 A",
        "base_rate_source": "user_die_package", "cycling_coeff": 2.75e-3,
        "maps_to": ("diode", "universal", "standard"),
        "ambiguous": True,
        "alternatives": [
            ("diode", "schottky", "standard"),
            ("power_semiconductor", "rectifier", "standard"),
        ],
        "notes": [_S8_USER_BASE_NOTE],
    },
    ("diode", "low_power", "zener_regulator_le_1_5w"): {
        "section": "8.2", "label": "Low power diodes: zener (regulator) <= 1,5 W",
        "base_rate_source": "user_die_package", "cycling_coeff": 2.75e-3,
        "maps_to": ("diode", "zener_signal", "voltage_protection"),
        "ambiguous": True,
        "alternatives": [("diode", "zener_power", "stabilization")],
        "notes": [_S8_USER_BASE_NOTE, _S8_ZENER_NOTE],
    },
    ("diode", "low_power", "suppressor_transient_voltage"): {
        "section": "8.2", "label": "Low power diodes: suppressor, transient voltage",
        "base_rate_source": "user_die_package", "cycling_coeff": 2.75e-3,
        "maps_to": ("diode", "limiting_suppressor", "standard"),
        "notes": [_S8_USER_BASE_NOTE],
    },
    ("diode", "low_power", "suppressor_trigger_transient"): {
        "section": "8.2", "label": "Low power diodes: suppressor, trigger transient voltage",
        "base_rate_source": "user_die_package", "cycling_coeff": 2.75e-3,
        # 61709 has one suppressor leaf, so both suppressor types share it.
        "maps_to": ("diode", "limiting_suppressor", "standard"),
        "notes": [_S8_USER_BASE_NOTE],
    },
    ("diode", "low_power", "gaas_le_0_1w"): {
        "section": "8.2", "label": "Low power diodes: gallium arsenide (<= 0,1 W)",
        "base_rate_source": "user_die_package", "cycling_coeff": 2.75e-3,
        "maps_to": ("diode", "microwave_signal", "detector"),
        "ambiguous": True,
        "alternatives": [
            ("diode", "microwave_signal", "capacitance"),
            ("diode", "microwave_signal", "mixer"),
            ("diode", "microwave_signal", "pin"),
        ],
        "notes": [_S8_USER_BASE_NOTE, _S8_GAAS_DIODE_NOTE],
    },

    # === 8.3 -- power diodes ==============================================
    # Silicon rectifier / fast recovery / Schottky above 3 A; zener above 1,5 W;
    # transient suppressors; GaAs above 0,1 W. Modules excepted.
    ("diode", "power", "recovery_rectifier_gt_3a"): {
        "section": "8.3", "label": "Power diodes: recovery, rectifier (> 3 A)",
        "base_rate_source": "user_die_package", "cycling_coeff": 2.75e-3,
        "maps_to": ("power_semiconductor", "rectifier", "standard"),
        "ambiguous": True,
        "alternatives": [
            ("power_semiconductor", "schottky", "standard"),
            ("power_semiconductor", "bridge", "standard"),
            ("diode", "hv_rectifier", "standard"),
        ],
        "notes": [_S8_USER_BASE_NOTE],
    },
    ("diode", "power", "zener_regulator_gt_1_5w"): {
        "section": "8.3", "label": "Power diodes: zener (regulator) > 1,5 W",
        "base_rate_source": "user_die_package", "cycling_coeff": 2.75e-3,
        "maps_to": ("diode", "zener_power", "stabilization"),
        "notes": [_S8_USER_BASE_NOTE, _S8_ZENER_NOTE],
    },
    ("diode", "power", "suppressor_transient_voltage"): {
        "section": "8.3", "label": "Power diodes: suppressor, transient voltage",
        "base_rate_source": "user_die_package", "cycling_coeff": 2.75e-3,
        "maps_to": ("diode", "limiting_suppressor", "standard"),
        "notes": [_S8_USER_BASE_NOTE, _S8_SUPPRESSOR_NOTE],
    },
    ("diode", "power", "suppressor_trigger_transient"): {
        "section": "8.3", "label": "Power diodes: suppressor, trigger transient voltage",
        "base_rate_source": "user_die_package", "cycling_coeff": 2.75e-3,
        "maps_to": ("diode", "limiting_suppressor", "standard"),
        "notes": [_S8_USER_BASE_NOTE, _S8_SUPPRESSOR_NOTE],
    },
    ("diode", "power", "gaas_gt_0_1w"): {
        "section": "8.3", "label": "Power diodes: gallium arsenide (> 0,1 W)",
        "base_rate_source": "user_die_package", "cycling_coeff": 2.75e-3,
        "maps_to": ("diode", "microwave_power", "storage_varactor"),
        "ambiguous": True,
        "alternatives": [
            ("diode", "microwave_power", "gun"),
            ("diode", "microwave_power", "impatt"),
            ("diode", "microwave_power", "pin"),
        ],
        "notes": [_S8_USER_BASE_NOTE, _S8_GAAS_DIODE_NOTE],
    },

    # === 8.2 / 8.3 -- thyristors and triacs ===============================
    # 61709 tabulates thyristors without a power split, so both 62380 power classes
    # share the leaf; 62380 carries the distinction in its own rate.
    ("thyristor", "low_power", "standard"): {
        "section": "8.2", "label": "Thyristors, triacs (<= 3 A)",
        "base_rate_source": "user_die_package", "cycling_coeff": 2.75e-3,
        "maps_to": ("power_semiconductor", "thyristor", "standard"),
        "alternatives": [("power_semiconductor", "triac_diac", "standard")],
        "notes": [_S8_USER_BASE_NOTE],
    },
    ("thyristor", "power", "standard"): {
        "section": "8.3", "label": "Thyristors, triacs (> 3 A)",
        "base_rate_source": "user_die_package", "cycling_coeff": 2.75e-3,
        "maps_to": ("power_semiconductor", "thyristor", "standard"),
        "alternatives": [("power_semiconductor", "triac_diac", "standard")],
        "notes": [_S8_USER_BASE_NOTE],
    },

    # === 8.4 -- low power transistors =====================================
    # Silicon junction / FET / MOS up to 5 W; GaAs up to 1 W.
    ("transistor", "low_power", "silicon"): {
        "section": "8.4", "label": "Low power transistors: silicon (bipolar npn/pnp, MOS p/n, FET)",
        "base_rate_source": "user_die_package", "cycling_coeff": 2.75e-3,
        "maps_to": ("transistor", "bipolar_universal", "standard"),
        "ambiguous": True,
        "alternatives": [
            ("transistor", "bipolar_low_power", "standard"),
            ("transistor", "bipolar_array", "standard"),
            ("transistor", "fet", "junction"),
            ("transistor", "fet", "mos"),
        ],
        "notes": [_S8_USER_BASE_NOTE, _S8_TRANSISTOR_BUNDLE_NOTE],
    },
    ("transistor", "low_power", "gaas"): {
        "section": "8.4", "label": "Low power transistors: gallium arsenide",
        "base_rate_source": "user_die_package", "cycling_coeff": 2.75e-3,
        "maps_to": ("transistor", "gaas_fet", "low_power"),
        "notes": [_S8_USER_BASE_NOTE],
    },

    # === 8.5 -- power transistors =========================================
    # Silicon 5 W or more; GaAs 1 W or more. Modules excepted.
    ("transistor", "power", "silicon"): {
        "section": "8.5", "label": "Power transistors: silicon (bipolar npn/pnp, MOS p/n, FET)",
        "base_rate_source": "user_die_package", "cycling_coeff": 2.75e-3,
        "maps_to": ("transistor", "bipolar_power", "standard"),
        "ambiguous": True,
        "alternatives": [("transistor", "mos_power", "standard")],
        "notes": [_S8_USER_BASE_NOTE, _S8_TRANSISTOR_BUNDLE_NOTE, _S8_CYCLIC_LIFE_NOTE],
    },
    ("transistor", "power", "gaas"): {
        "section": "8.5", "label": "Power transistors: gallium arsenide",
        "base_rate_source": "user_die_package", "cycling_coeff": 2.75e-3,
        "maps_to": ("transistor", "gaas_fet", "medium_power"),
        "ambiguous": True,
        "alternatives": [("transistor", "gaas_fet", "high_power")],
        "notes": [_S8_USER_BASE_NOTE, _S8_CYCLIC_LIFE_NOTE],
    },

    # === 8.6 -- optocouplers ==============================================
    ("optocoupler", "standard", "standard"): {
        "section": "8.6", "label": "Optocouplers",
        "base_rate_source": "user_die_package", "cycling_coeff": 2.75e-3,
        "maps_to": ("opto_coupler", "optocoupler", "bipolar_output"),
        "ambiguous": True,
        "alternatives": [
            ("opto_coupler", "optocoupler", "fet_output"),
            ("opto_coupler", "optocoupler", "subsequent_electronics"),
            ("opto_coupler", "optocoupler", "subsequent_power_electronics"),
        ],
        "notes": [_S8_USER_BASE_NOTE, _S8_OPTO_LIFE_NOTE],
    },

    # =====================================================================
    # ==================  SECTION 9 -- OPTOELECTRONICS  ===================
    # (IEC 60747-12, IEC 60747-12-2, IEC 62007)
    #
    # Base rates ARE tabulated here (unlike sections 7 and 8), and the models are
    # the simplest in the standard: lambda = lambda_0 * pi_t for 9.1-9.3, and
    # lambda = lambda_0 alone for 9.4-9.5. No cycling term at all, so no
    # cycling_coeff is recorded for this section.
    #
    # APPLICABILITY IS RESTRICTED -- see _S9_ENVIRONMENT_NOTE, attached to every
    # row. Ground fixed environment, permanent working profile, day-night cycling
    # under 3 C; 9.4/9.5 additionally assume a constant 20-40 C.
    #
    # MODULES MAP TO MODULE LEAVES. 62380 rates assembled modules; 61709's
    # laser_diode / led leaves are bare devices. The transmitter-module and
    # transceiver leaves are the counterparts.
    # =====================================================================

    # === 9.1.2 -- LED (DEL) modules, datacom =============================
    # "DEL" is the French acronym for LED.
    ("optoelectronic", "led_module", "elementary_fibered_no_electronics"): {
        "section": "9.1.2", "label": "LED modules: elementary emitter module with fibered DEL, without electronic",
        "lambda_base": 100,
        "maps_to": ('opto_emitter', 'transmitter_module', 'gaas'),
        "ambiguous": True,
        "alternatives": [
            ('opto_emitter', 'transmitter_module', 'inp'),
        ],
        "notes": [_S9_ENVIRONMENT_NOTE, _S9_MODULE_NOTE, _S9_LED_LIFE_NOTE],
    },
    ("optoelectronic", "led_module", "fibered_with_driver"): {
        "section": "9.1.2", "label": "LED modules: emitter module with fibered DEL and DEL driver",
        "lambda_base": 130,
        "maps_to": ('opto_emitter', 'transmitter_module', 'gaas'),
        "ambiguous": True,
        "alternatives": [
            ('opto_emitter', 'transmitter_module', 'inp'),
        ],
        "notes": [_S9_ENVIRONMENT_NOTE, _S9_MODULE_NOTE, _S9_LED_LIFE_NOTE],
    },
    ("optoelectronic", "led_module", "emitter_receiver_pin"): {
        "section": "9.1.2", "label": "LED modules: emitter / receiver module with fibered DEL + PIN + electronics, with or without clock recovery",
        "lambda_base": 180,
        "maps_to": ('opto_transceiver', 'transceiver', 'sff_sfp'),
        "notes": [_S9_ENVIRONMENT_NOTE, _S9_MODULE_NOTE, _S9_LED_LIFE_NOTE],
    },
    ("optoelectronic", "led_module", "emitter_receiver_apd"): {
        "section": "9.1.2", "label": "LED modules: emitter / receiver module with fibered DEL + APD + electronics, with or without clock recovery",
        "lambda_base": 200,
        "maps_to": ('opto_transceiver', 'transceiver', 'sff_sfp'),
        "notes": [_S9_ENVIRONMENT_NOTE, _S9_MODULE_NOTE, _S9_LED_LIFE_NOTE],
    },

    # === 9.2 -- laser diode modules ======================================
    # Material is carried in the 61709 SUBTYPE (gaas / inp), matching how the
    # optoelectronic family already encodes material.
    ("optoelectronic", "laser_module", "elementary_gaalas_gaas_0_8um"): {
        "section": "9.2", "label": "Laser modules: elementary emitter module, GaAlAs/GaAs, 0,8 um window",
        "lambda_base": 3000,
        "maps_to": ('opto_emitter', 'transmitter_module', 'gaas'),
        "notes": [_S9_ENVIRONMENT_NOTE, _S9_MODULE_NOTE],
    },
    ("optoelectronic", "laser_module", "elementary_ingaas_inp_no_electronics"): {
        "section": "9.2", "label": "Laser modules: elementary emitter module, InGaAs/InP, 1,2-1,6 um, without electronics",
        "lambda_base": 40,
        "maps_to": ('opto_emitter', 'transmitter_module', 'inp'),
        "notes": [_S9_ENVIRONMENT_NOTE, _S9_MODULE_NOTE],
    },
    ("optoelectronic", "laser_module", "with_electronics_ingaas_inp"): {
        "section": "9.2", "label": "Laser modules: emitter module with electronics, InGaAs/InP, 1,2-1,6 um",
        "lambda_base": 60,
        "maps_to": ('opto_emitter', 'transmitter_module', 'inp'),
        "notes": [_S9_ENVIRONMENT_NOTE, _S9_MODULE_NOTE],
    },
    ("optoelectronic", "laser_module", "emitter_receiver_pin_ingaas_inp"): {
        "section": "9.2", "label": "Laser modules: emitter/receiver module, laser PIN and electronics, with or without clock recovery",
        "lambda_base": 80,
        "maps_to": ('opto_transceiver', 'transceiver', 'sff_sfp'),
        "notes": [_S9_ENVIRONMENT_NOTE, _S9_MODULE_NOTE],
    },
    ("optoelectronic", "laser_module", "integrated_modulator_ingaas_inp"): {
        "section": "9.2", "label": "Laser modules: integrated modulator laser module, InGaAs/InP, 1,2-1,6 um",
        "lambda_base": 100,
        "maps_to": ('opto_emitter', 'modulator', 'inp'),
        "notes": [_S9_ENVIRONMENT_NOTE],
    },
    ("optoelectronic", "laser_module", "pump_1_48um_le_250mw"): {
        "section": "9.2", "label": "Laser modules: pump laser module, 1,48 um, power <= 250 mW",
        "lambda_base": 200,
        "maps_to": ('opto_emitter', 'laser_pump', 'inp'),
        "notes": [_S9_ENVIRONMENT_NOTE],
    },
    ("optoelectronic", "laser_module", "pump_1_48um_gt_250mw"): {
        "section": "9.2", "label": "Laser modules: pump laser module, 1,48 um, power > 250 mW",
        "lambda_base": 350,
        "maps_to": ('opto_emitter', 'laser_pump', 'inp'),
        "notes": [_S9_ENVIRONMENT_NOTE],
    },
    ("optoelectronic", "laser_module", "pump_0_98um"): {
        "section": "9.2", "label": "Laser modules: pump laser module, InGaAs/GaAs, 0,98 um",
        "lambda_base": 300,
        "maps_to": ('opto_emitter', 'laser_pump', 'gaas'),
        "notes": [_S9_ENVIRONMENT_NOTE],
    },

    # === 9.3 -- photodiodes and receiver modules =========================
    # 61709 splits by MATERIAL, not by PIN/APD -- see _S9_PIN_APD_NOTE.
    ("optoelectronic", "photodiode", "pin_silicon"): {
        "section": "9.3", "label": "Photodiodes: PIN, silicon (0,7-1,1 um window)",
        "lambda_base": 5,
        "maps_to": ('opto_receiver', 'photodiode', 'si'),
        "notes": [_S9_ENVIRONMENT_NOTE, _S9_PIN_APD_NOTE],
    },
    ("optoelectronic", "photodiode", "pin_ingaas"): {
        "section": "9.3", "label": "Photodiodes: PIN, InGaAs (1,2-1,6 um window)",
        "lambda_base": 10,
        "maps_to": ('opto_receiver', 'photodiode', 'inp'),
        "notes": [_S9_ENVIRONMENT_NOTE, _S9_PIN_APD_NOTE],
    },
    ("optoelectronic", "photodiode", "apd_silicon"): {
        "section": "9.3", "label": "Photodiodes: APD (avalanche), silicon",
        "lambda_base": 20,
        "maps_to": ('opto_receiver', 'photodiode', 'si'),
        "notes": [_S9_ENVIRONMENT_NOTE, _S9_PIN_APD_NOTE],
    },
    ("optoelectronic", "photodiode", "apd_germanium"): {
        "section": "9.3", "label": "Photodiodes: APD (avalanche), germanium",
        "lambda_base": 40,
        "maps_to": ('opto_receiver', 'photodiode', 'ge'),
        "notes": [_S9_ENVIRONMENT_NOTE, _S9_PIN_APD_NOTE],
    },
    ("optoelectronic", "photodiode", "apd_ingaas"): {
        "section": "9.3", "label": "Photodiodes: APD (avalanche), InGaAs",
        "lambda_base": 80,
        "maps_to": ('opto_receiver', 'photodiode', 'inp'),
        "notes": [_S9_ENVIRONMENT_NOTE, _S9_PIN_APD_NOTE],
    },
    ("optoelectronic", "photodiode", "pin_module_electronics"): {
        "section": "9.3", "label": "Photodiodes: PIN module + electronics, with or without clock recovery",
        "lambda_base": 30,
        "maps_to": ('opto_receiver', 'detector_module', 'si'),
        "ambiguous": True,
        "alternatives": [
            ('opto_receiver', 'detector_module', 'inp'),
            ('opto_receiver', 'detector_module', 'ge'),
        ],
        "notes": [_S9_ENVIRONMENT_NOTE, _S9_PIN_APD_NOTE],
    },
    ("optoelectronic", "photodiode", "apd_module_electronics"): {
        "section": "9.3", "label": "Photodiodes: APD module + electronics, with or without clock recovery",
        "lambda_base": 100,
        "maps_to": ('opto_receiver', 'detector_module', 'inp'),
        "ambiguous": True,
        "alternatives": [
            ('opto_receiver', 'detector_module', 'si'),
            ('opto_receiver', 'detector_module', 'ge'),
        ],
        "notes": [_S9_ENVIRONMENT_NOTE, _S9_PIN_APD_NOTE],
    },

    # === 9.4 -- passive optic components =================================
    # lambda = lambda_0, no temperature term. 61709 treats most of these under
    # Eq (20) with no stress dependence either, so the two standards agree.
    ("optoelectronic", "passive", "attenuator_bulk"): {
        "section": "9.4", "label": "Passive optic: attenuator, bulk",
        "lambda_base": 2,
        "maps_to": ('opto_passive', 'attenuator', 'standard'),
        "notes": [_S9_ENVIRONMENT_NOTE],
    },
    ("optoelectronic", "passive", "attenuator_fusion_splice_le_10db"): {
        "section": "9.4", "label": "Passive optic: attenuator, fusion splice (attenuation <= 10 dB)",
        "lambda_base": 2,
        "maps_to": ('opto_passive', 'attenuator', 'standard'),
        "notes": [_S9_ENVIRONMENT_NOTE],
    },
    ("optoelectronic", "passive", "attenuator_fusion_splice_gt_10db"): {
        "section": "9.4", "label": "Passive optic: attenuator, fusion splice (attenuation > 10 dB)",
        "lambda_base": 10,
        "maps_to": ('opto_passive', 'attenuator', 'standard'),
        "notes": [_S9_ENVIRONMENT_NOTE],
    },
    ("optoelectronic", "passive", "attenuator_pasted_splice"): {
        "section": "9.4", "label": "Passive optic: attenuator, pasted splice",
        "lambda_base": 10,
        "maps_to": ('opto_passive', 'attenuator', 'standard'),
        "notes": [_S9_ENVIRONMENT_NOTE],
    },
    ("optoelectronic", "passive", "coupler_fusing_stretching_1_to_2"): {
        "section": "9.4", "label": "Passive optic: fusing-stretching coupler, 1 to 2",
        "lambda_base": 25,
        "maps_to": ('opto_passive', 'coupler_splitter', 'standard'),
        "notes": [_S9_ENVIRONMENT_NOTE],
    },
    ("optoelectronic", "passive", "coupler_fusing_stretching_1_to_n"): {
        "section": "9.4", "label": "Passive optic: fusing-stretching coupler, 1 to n (n <= 5)",
        "lambda_base": 50,
        "maps_to": ('opto_passive', 'coupler_splitter', 'standard'),
        "notes": [_S9_ENVIRONMENT_NOTE],
    },
    ("optoelectronic", "passive", "coupler_integrated_1_to_n"): {
        "section": "9.4", "label": "Passive optic: integrated optical coupler, 1 to n",
        "lambda_base": 60,
        "maps_to": ('opto_passive', 'coupler_splitter', 'standard'),
        "notes": [_S9_ENVIRONMENT_NOTE],
    },
    ("optoelectronic", "passive", "mux_demux_fusing_1_to_2"): {
        "section": "9.4", "label": "Passive optic: multiplexer/demultiplexer, fusing-stretching 1 to 2",
        "lambda_base": 25,
        "maps_to": ('opto_passive', 'mux_demux_awg', 'standard'),
        "notes": [_S9_ENVIRONMENT_NOTE],
    },
    ("optoelectronic", "passive", "mux_demux_fusing_1_to_n"): {
        "section": "9.4", "label": "Passive optic: multiplexer/demultiplexer, fusing-stretching 1 to n",
        "lambda_base": 50,
        "maps_to": ('opto_passive', 'mux_demux_awg', 'standard'),
        "notes": [_S9_ENVIRONMENT_NOTE],
    },
    ("optoelectronic", "passive", "mux_demux_micro_optic"): {
        "section": "9.4", "label": "Passive optic: multiplexer/demultiplexer, micro-optic",
        "lambda_base": 60,
        "maps_to": ('opto_passive', 'mux_demux_awg', 'standard'),
        "notes": [_S9_ENVIRONMENT_NOTE],
    },
    ("optoelectronic", "passive", "connector_one_optical_contact"): {
        "section": "9.4", "label": "Passive optic: connector, 1 optical contact",
        "lambda_base": 5,
        "maps_to": ('opto_passive', 'waveguide_connector', 'standard'),
        "notes": [_S9_ENVIRONMENT_NOTE],
    },
    ("optoelectronic", "passive", "jumper_optical_cord"): {
        "section": "9.4", "label": "Passive optic: jumper or optical cord, 2 optical contacts and fibre",
        "lambda_base": 10,
        "maps_to": ('opto_passive', 'fibre_pigtail', 'standard'),
        "notes": [_S9_ENVIRONMENT_NOTE],
    },
    ("optoelectronic", "passive", "optical_fibre_cable"): {
        "section": "9.4", "label": "Passive optic: optical fibre (cable), for 100 km or per section (any length)",
        "lambda_base": 500,
        "maps_to": ('opto_passive', 'fibre', 'standard'),
        "notes": [_S9_ENVIRONMENT_NOTE],
    },
    ("optoelectronic", "passive", "doped_optical_fibre_si_matrix"): {
        "section": "9.4", "label": "Passive optic: doped optical fibre, Si matrix (5 m to 30 m), per section",
        "lambda_base": 1,
        "maps_to": ('opto_emitter', 'fibre_edfa', 'standard'),
        "ambiguous": True,
        "alternatives": [
            ('opto_passive', 'dcf', 'standard'),
        ],
        "notes": [_S9_ENVIRONMENT_NOTE, _S9_DOPED_FIBRE_NOTE],
    },

    # === 9.5 -- miscellaneous optic components ===========================
    ("optoelectronic", "misc", "linbo3_modulator"): {
        "section": "9.5", "label": "Miscellaneous optic: LiNbO3 modulator",
        "lambda_base": 1000,
        "maps_to": ('opto_emitter', 'modulator', 'linbo3'),
        "notes": [_S9_ENVIRONMENT_NOTE],
    },
    ("optoelectronic", "misc", "isolator"): {
        "section": "9.5", "label": "Miscellaneous optic: isolator",
        "lambda_base": 10,
        "maps_to": ('opto_passive', 'isolator', 'standard'),
        "notes": [_S9_ENVIRONMENT_NOTE],
    },
    ("optoelectronic", "misc", "accordable_filter"): {
        "section": "9.5", "label": "Miscellaneous optic: accordable (tunable) filter",
        "lambda_base": 330,
        "maps_to": ('opto_passive', 'mux_demux_awg', 'standard'),
        "ambiguous": True,
        "alternatives": [
            ('opto_passive', 'attenuator', 'standard'),
            ('opto_passive', 'switch', 'standard'),
        ],
        "notes": [_S9_ENVIRONMENT_NOTE, _S9_STARTING_PRODUCTION_NOTE],
    },
    ("optoelectronic", "misc", "bragg_array_filter"): {
        "section": "9.5", "label": "Miscellaneous optic: Bragg array filter",
        "lambda_base": 15,
        "maps_to": ('opto_passive', 'mux_demux_awg', 'standard'),
        "ambiguous": True,
        "alternatives": [
            ('opto_passive', 'fibre', 'standard'),
        ],
        "notes": [_S9_ENVIRONMENT_NOTE],
    },
    ("optoelectronic", "misc", "optical_commutator_electromechanical"): {
        "section": "9.5", "label": "Miscellaneous optic: optical commutator, electromechanical with mirror",
        "lambda_base": 200,
        "maps_to": ('opto_passive', 'switch', 'standard'),
        "notes": [_S9_ENVIRONMENT_NOTE],
    },
    ("optoelectronic", "misc", "optical_commutator_integrated_prism"): {
        "section": "9.5", "label": "Miscellaneous optic: optical commutator, integrated with prism",
        "lambda_base": 200,
        "maps_to": ('opto_passive', 'switch', 'standard'),
        "notes": [_S9_ENVIRONMENT_NOTE],
    },
    ("optoelectronic", "misc", "vcsel_840nm"): {
        "section": "9.5", "label": "Miscellaneous optic: VCSEL 840 nm",
        "lambda_base": 300,
        "maps_to": ('opto_emitter', 'laser_diode', 'gaas'),
        "notes": [_S9_ENVIRONMENT_NOTE, _S9_STARTING_PRODUCTION_NOTE],
    },
    ("optoelectronic", "misc", "thermistor"): {
        "section": "9.5", "label": "Miscellaneous optic: thermistor",
        "lambda_base": 0.34,
        "maps_to": ('other_passive', 'thermistor', 'ntc'),
        "ambiguous": True,
        "alternatives": [
            ('other_passive', 'thermistor', 'ptc'),
        ],
        "notes": [_S9_ENVIRONMENT_NOTE, _S9_THERMISTOR_NOTE],
    },

    # === 9.5 -- NOT MAPPED ===============================================
    # Four rows are deliberately absent.
    #
    # THREE HAVE NO RATE IN THE STANDARD ITSELF -- IEC 62380 prints "tbd" for
    # them, so there is nothing to transcribe. Recorded here so a later edition can
    # fill them in:
    #     Trench reception photodiode      tbd
    #     Phasor                            tbd
    #     Monolithic duplexor               tbd
    #
    # ONE HAS NO IEC 61709 TARGET: the thermoelectric cooler (20 FIT). 61709 covers
    # electronic components and has no thermoelectric-cooler row -- the same problem
    # as section 19's fans and batteries. A live row with no mapping target would be
    # selectable and then fail at compute time, so it is omitted; such a part needs
    # base = Custom until either a 61709 leaf is added or an operating-axis
    # pass-through exists.
    #     Thermoelectric cooler             20 FIT

    # === 10.9 -- NTC thermistor ==========================================
    # A thermistor is NOT a capacitor; 62380 section 10 covers both, and its own
    # heading says so, so the class mirrors that rather than forcing it under
    # "capacitor". Its 61709 home is other_passive (Table 48).
    ("thermistor", "ntc", "standard"): {
        "section": "10.9",
        "label": "Thermistors with negative temperature coefficient (NTC)",
        "lambda_base": 3.0,
        "cycling_coeff": 2.7e-3,
        "maps_to": ("other_passive", "thermistor", "ntc"),
    },
}


# --- lookup surface (mirrors engine/taxonomy.py) -----------------------------

def lookup(
    component_class: str, technology: str, subtype: str
) -> Optional[IEC62380Row]:
    """Resolve a 62380 triple to its row, or None if unknown."""
    return _IEC62380.get((component_class, technology, subtype))


def all_keys() -> list[tuple[str, str, str]]:
    """Every known 62380 triple -- for the selection cascade and test coverage."""
    return list(_IEC62380.keys())


def default_mapping(
    component_class: str, technology: str, subtype: str
) -> Optional[tuple[str, str, str]]:
    """The DEFAULT 61709 triple for a 62380 type, or None if unknown."""
    row = lookup(component_class, technology, subtype)
    return row["maps_to"] if row else None


def override_candidates(
    component_class: str, technology: str, subtype: str
) -> list[tuple[str, str, str]]:
    """Every 61709 leaf the user may override this mapping to.

    DERIVED from the live taxonomy: all non-deprecated leaves whose `family`
    matches the default mapping's family. Nothing to curate, so it cannot drift
    from the taxonomy -- and a capacitor can never be mapped onto, say, a relay.

    Deprecated leaves are excluded: they resolve for stored components but must
    not be selectable for new ones (same rule the taxonomy endpoint applies).
    """
    from app.engine.taxonomy import _TAXONOMY

    default = default_mapping(component_class, technology, subtype)
    if default is None:
        return []
    family = _TAXONOMY[default]["family"]
    return [
        key
        for key, row in _TAXONOMY.items()
        if row.get("family") == family and not row.get("deprecated")
    ]


# --- the base norm ----------------------------------------------------------

@dataclass(frozen=True)
class IEC62380BaseNorm:
    """Stage-1 base norm satisfying stages/base/protocol.BaseNorm.

    Structurally identical to CustomBaseNorm, differing only in where the number
    comes from: Custom takes it off the request, this looks it up by 62380 type.
    """

    def reference_rate(
        self,
        *,
        component_class: str,
        technology: str,
        subtype: str,
        lambda_die: Optional[float] = None,
        lambda_package: Optional[float] = None,
    ) -> Tuple[float, Optional[float]]:
        """(lambda_base in FIT, reference temperature).

        The temperature is None -- see the module docstring: the rate is TAKEN to
        be defined at the mapped 61709 leaf's theta_ref, because 62380's pi_t
        normalisation temperature is not encoded here and inventing one would
        silently renormalise the rate.

        An unknown triple raises rather than defaulting: a base rate is never
        guessed.
        """
        row = lookup(component_class, technology, subtype)
        if row is None:
            raise MissingRequiredInput(
                "component",
                f"no IEC 62380 base failure rate for "
                f"(class={component_class!r}, technology={technology!r}, "
                f"subtype={subtype!r}). Base rates are never inferred.",
            )

        # Integrated circuits: the base rate is not tabulated. The IC model needs a
        # transistor count and a year of manufacture, and adds a separate package
        # term, so the user supplies lambda_die and lambda_package and the base rate
        # is their sum. Both are REQUIRED -- defaulting either to zero would quietly
        # halve (or erase) the rate.
        if row.get("base_rate_source") == "user_die_package":
            missing = [
                name
                for name, value in (("lambda_die", lambda_die),
                                    ("lambda_package", lambda_package))
                if value is None
            ]
            if missing:
                raise MissingRequiredInput(
                    ", ".join(missing),
                    f"IEC 62380 section {row['section']} does not tabulate a base "
                    f"failure rate for integrated circuits: it is supplied as "
                    f"lambda_die + lambda_package. Both are required; neither is "
                    f"defaulted, because a missing term would silently reduce the "
                    f"rate.",
                )
            return float(lambda_die) + float(lambda_package), None

        return float(row["lambda_base"]), None


# --- import-time validation -------------------------------------------------

def _validate() -> None:
    """Invariants checked when this module is imported.

    1. Every lambda_base is a positive number. A zero or negative base rate would
       silently zero out (or invert) every downstream result.
    2. Every mapping target -- default AND alternative -- EXISTS in the live 61709
       taxonomy, and is not deprecated. This is what keeps the two modules honest
       across taxonomy edits: rename a leaf and the import fails here instead of
       a component silently losing its base rate or mapping to nothing.
    3. Every row's alternatives share the default's family, so an override list
       can never cross families.
    """
    from app.engine.taxonomy import _TAXONOMY

    for key, row in _IEC62380.items():
        # A row either TABULATES a base rate or declares that the user supplies it.
        # Exactly one, and never neither: a row with no rate and no source marker
        # would compute as zero.
        source = row.get("base_rate_source")
        if source == "user_die_package":
            if "lambda_base" in row:
                raise AssertionError(
                    f"IEC 62380 row {key} declares a user-supplied base rate but "
                    f"also carries a tabulated lambda_base; that is ambiguous."
                )
        elif source is not None:
            raise AssertionError(
                f"IEC 62380 row {key} has unknown base_rate_source {source!r}."
            )
        else:
            lb = row.get("lambda_base")
            if not isinstance(lb, (int, float)) or lb <= 0:
                raise AssertionError(
                    f"IEC 62380 row {key} has a non-positive lambda_base ({lb!r})."
                )

        targets = [row["maps_to"], *row.get("alternatives", [])]
        for t in targets:
            if t not in _TAXONOMY:
                raise AssertionError(
                    f"IEC 62380 row {key} maps to 61709 triple {t}, which does "
                    f"not exist in the taxonomy. Either the taxonomy changed or "
                    f"the mapping is wrong."
                )
            if _TAXONOMY[t].get("deprecated"):
                raise AssertionError(
                    f"IEC 62380 row {key} maps to DEPRECATED 61709 triple {t}; "
                    f"deprecated leaves must not be mapping targets."
                )

        fam = _TAXONOMY[row["maps_to"]]["family"]
        for alt in row.get("alternatives", []):
            if _TAXONOMY[alt]["family"] != fam:
                raise AssertionError(
                    f"IEC 62380 row {key} lists alternative {alt} from a "
                    f"different family than its default mapping."
                )


_validate()