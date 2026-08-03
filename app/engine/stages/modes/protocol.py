# app/engine/stages/modes/protocol.py
"""
The failure-modes interface (Stage 3): how lambda_op is split into named modes.

IMPLEMENTED as of the Annex A work -- see iec61709_failuremode.py in this
package, which is the IEC 61709 modes norm. Sibling norms (IEC 62380, SN 29500)
would be additional modules in this package with the SAME function signature,
and the service selects one by the request's modes_norm selector.

A MODULE, NOT A CLASS -- and why that differs from Stage 2
    The operating norm is a CLASS because it must be injected with a
    TaxonomyPort (it needs I/O: the row lookup). A modes norm needs NO injected
    dependency -- the Annex A tables are static data compiled into the module --
    so it is a module exposing a module-level function, exactly like the family
    plugins in engine/registry.py. Structural typing, no inheritance.

WHAT THE SIGNATURE MUST CARRY (and what an earlier stub got wrong)
    The component IDENTITY has to be a parameter. An earlier version of this
    protocol read `split(breakdown, **kwargs)`, which cannot work: Breakdown is
    family-blind and carries NO component identity, so nothing in it can select
    an Annex A mode group. The triple must come from the caller.

    Mode groups are keyed on the TAXONOMY TRIPLE rather than on `family`, because
    the Annex A tables cut across families: A.2 mixes discrete semiconductors
    (transistors, diodes, thyristors) with optoelectronics (optocouplers, laser
    diodes), and A.6's NTC / feed-through rows apply to parts whose operating
    family is `other_passive`.

THE THREE OUTCOMES an implementation must honour
    1. tabulated + resolvable -> return the split.
    2. NOT tabulated          -> return EMPTY modes plus an explanatory flag.
       NOT an exception: lambda_op is independently valid and must not be
       discarded because the standard is silent about this component type.
    3. a required discriminator input is missing, or the norm's own table data is
       inconsistent -> RAISE. Case 3 is either an unanswerable question or a
       defect in our data; silence would hide it.

ENVIRONMENT
    IEC 61709 Table 1 (E1/E2/E3) is a property of the MISSION, not of the part,
    so it is chosen per document and passed in. Under IEC 61709 only Table A.1
    (digital ICs) actually varies by it; an implementation should still record it
    in the audit detail for every component so the analysis states the
    environment it ran under.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Optional, Protocol

from app.engine.types import Environment

if TYPE_CHECKING:
    # Imported for typing only, to keep this protocol free of a runtime
    # dependency on any concrete norm. NOTE: when a SECOND modes norm arrives,
    # ModesResult should move into engine/types.py (next to FailureMode, which is
    # already there) so both norms share one result contract instead of one norm
    # owning the type the protocol refers to.
    from app.engine.stages.modes.iec61709_failuremode import ModesResult


class ModesNorm(Protocol):
    """Structural contract for a Stage 3 modes norm module."""

    def compute_failure_modes(
        self,
        *,
        component_class: str,
        technology: str,
        subtype: str,
        lambda_op: float,
        environment: Environment,
        package_type: Optional[str] = None,
        ceramic_class: Optional[str] = None,
        nominal_voltage_v: Optional[float] = None,
    ) -> "ModesResult":
        """Split lambda_op across the component's tabulated failure modes.

        The trailing keyword arguments are MODE-ONLY discriminators: attributes
        some tables split on that have no effect on lambda_op (package type,
        ceramic dielectric class, nominal voltage). They are optional in the
        signature and required only when the resolved component's table needs
        them -- the same post-resolution requirement pattern the family plugins
        use for their voltage/current inputs.
        """
        ...