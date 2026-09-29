# app/engine/types.py
"""
Pure-domain contract for the failure-rate engine -- FAMILY-BLIND.

Plain dataclasses. NO Pydantic, NO I/O, NO family specifics. This file defines
the contract EVERY component family plugs into; it must never mention ICs,
capacitors, resistors, or any family's physics. Family-specific types (each
family's own Conditions, its constant tables, its pi-form rules) live in that
family's plugin module (ic.py, later capacitor.py, resistor.py, ...).

THE CONTRACT (what makes new families additive, not entangled)
    - Each family defines its OWN Conditions dataclass in its own module
      (choice b). An IC plugin literally cannot receive a current or switching
      field, because such fields are not in ICConditions. No shared superset.
    - Each family's evaluate() returns a FamilyResult: a dict of NAMED factors
      it computed, plus an opaque family-specific `detail`, plus flags.
    - core.py multiplies whatever factors it is handed (lambda_ref * prod) and
      assembles the generic Breakdown. It never knows which pi's a family uses.
    Adding a family = add one plugin module implementing FamilyPlugin. Nothing
    above the plugin (service, stage, core) changes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Optional, Protocol, TypeVar


# --- Generic result every family produces ------------------------------------

@dataclass
class FamilyResult:
    """
    The family-blind output of a plugin's evaluate().

    factors : the NAMED stress factors this family actually computed, e.g.
              {"pi_T": 5.21, "pi_U": 1.6} for a CMOS-logic IC, or
              {"pi_T": ...} for a memory IC (pi_U omitted -> treated as 1).
              core.py computes lambda_op = lambda_ref * product(factors.values()).
              A family only puts in the factors it uses; absent == not applied.
    detail  : family-specific breakdown fields, opaque to core. For an IC this
              carries {pi_u_form, constant_set, A, ea1, ea2}. A capacitor would
              carry its own. core copies this through untouched.
    flags   : audit / method notes -- how the value was obtained, the same for
              every component of a type (e.g. "no temperature dependence per
              Eq (20)"). Kept for the record; the UI does not render them.
    warnings: findings about THIS component's inputs that the user must see
              (rated temp exceeded, an input below the pi table floor, ...).
              A message goes in exactly one of flags / warnings.
    """
    factors: dict[str, float]
    detail: dict
    flags: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


# --- The plugin contract -----------------------------------------------------
# Contravariant in the conditions type: each family implements
# FamilyPlugin[ITsOwnConditions]. evaluate() is a PURE function of that family's
# conditions -> FamilyResult, so the golden suite can exercise it with a
# hand-built conditions object and no framework, no port, no I/O.

ConditionsT = TypeVar("ConditionsT", contravariant=True)


class FamilyPlugin(Protocol[ConditionsT]):
    def evaluate(self, conditions: ConditionsT) -> FamilyResult:
        ...


# --- Generic final breakdown (family-blind) ----------------------------------

ThetaOpMethod = Literal["direct", "computed", "delta_t", "resistor_computed", "derating"]


@dataclass(frozen=True)
class OperatingInputs:
    """Resolved operating inputs passed to every plugin's build_conditions as a
    single typed context object (ctx). Replaces the per-family kwarg list so that
    adding a new family's inputs never changes any plugin signature -- the
    dispatch stays family-blind and signatures stop growing per family.

    theta_op / theta_ref are always present (resolved by the operating norm).
    The rest are optional operating inputs; each plugin reads only what it needs
    and ignores the rest:
      u_op, u_op_over_u_rat  -- voltage (IC absolute / ratio families)
      i_op_over_i_rat        -- current (opto LED/IRED)
      rated_junction_temp    -- optional rated-temp check
      relay                  -- relay-specific compound block (dict) or None
    """
    theta_op: float
    theta_ref: float
    u_op: "Optional[float]" = None
    u_op_over_u_rat: "Optional[float]" = None
    i_op_over_i_rat: "Optional[float]" = None
    rated_junction_temp: "Optional[float]" = None
    relay: "Optional[dict]" = None
    switch: "Optional[dict]" = None


@dataclass(frozen=True)
class ReferenceConditions:
    """Where a base rate is defined (spec D19). All None means "not stated":
    the rate is taken to be defined at whatever reference the operating
    standard resolves (Custom; IEC 62380 by its recorded assumption)."""
    theta_ref: Optional[float] = None
    theta_basis: Optional[str] = None      # which temperature theta_ref is
    u_ref_ratio: Optional[float] = None    # U_ref / U_max (or U_rat)


@dataclass
class BaseRate:
    """The BASE axis output, standard-agnostic: the rate, where it is defined,
    audit flags, per-component warnings (as FamilyResult), and a base-specific
    detail copied into Breakdown.detail['base']."""
    lambda_ref: float
    reference: ReferenceConditions = field(default_factory=ReferenceConditions)
    flags: list[str] = field(default_factory=list)
    detail: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


ThetaRefMethod = Literal["table", "custom", "inductor_ref"]


# --- Failure modes (the MODES axis, IEC 61709 Annex A) -----------------------
# The modes axis is INDEPENDENT of the operating axis: it splits an already
# computed lambda_op into named modes by tabulated percentages. It is therefore
# family-blind in exactly the same way `factors` is -- the mode NAMES and
# percentages come from the Annex A table selected by a row's `mode_group`, and
# nothing here knows what an IC or a resistor is.

# Basic environments, Table 1. E1 weather-protected stationary; E2 partially /
# non-weather-protected stationary; E3 portable + ground-vehicle installation.
# A property of the MISSION, not of the part -- so it is chosen once per
# document and applies to every component in it.
Environment = Literal["E1", "E2", "E3"]


@dataclass(frozen=True)
class FailureMode:
    """
    One tabulated failure mode of a component and its share of lambda_op.

    mode       : stable machine key, e.g. "fixed_to_1" / "open_circuit".
    label      : human-readable name as the standard words it.
    percent    : share of the TOTAL failure rate, per cent (Annex A tables).
    lambda_mode: percent/100 * lambda_op, in FIT -- the whole point of the axis.

    A mode the standard leaves as "-" for a given environment is NOT emitted at
    all (rather than emitted as 0), so the output never asserts a number the
    table declines to give. The percentages of the modes that ARE emitted still
    sum to 100.
    """
    mode: str
    label: str
    percent: float
    lambda_mode: float


@dataclass
class Breakdown:
    """
    Full audit trail, family-blind. Mirrors the Pydantic response field-for-
    field; the service copies it across.

    The temperature fields and norms are universal (every family has an
    operating point, a reference point, and runs under the three norm axes).
    The per-family physics lives in `factors` (named pi values) and `detail`
    (family-specific fields). This is what lets the SAME Breakdown serve ICs
    today and capacitors tomorrow without a schema change.

    modes / modes_detail are the MODES axis output. They stay EMPTY when
    modes_norm == "Custom" (no split performed), so an empty `modes` means "not
    computed", never "no modes exist".
    """
    lambda_op: float
    lambda_ref: float

    factors: dict[str, float]          # generic, e.g. {"pi_T": .., "pi_U": ..}

    theta_op: float
    theta_op_method: ThetaOpMethod
    theta_ref: float
    theta_ref_method: ThetaRefMethod

    base_norm: str
    operating_norm: str
    modes_norm: str

    detail: dict = field(default_factory=dict)      # family-specific
    flags: list[str] = field(default_factory=list)     # method notes (see FamilyResult)
    warnings: list[str] = field(default_factory=list)  # per-component findings

    # MODES axis (empty unless a modes norm actually ran)
    modes: list[FailureMode] = field(default_factory=list)
    modes_detail: dict = field(default_factory=dict)  # e.g. {environment, mode_group, table}