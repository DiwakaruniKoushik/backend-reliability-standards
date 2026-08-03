# app/engine/ports.py
"""
The taxonomy lookup seam.

The engine must NOT import the concrete taxonomy module (or, later, the Mongo
repo). It depends only on this Protocol. deps.py wires the concrete adapter:
  - Phase 1: an adapter over engine/taxonomy.py (the Python module).
  - Later:   an adapter over repos/taxonomy_repo.py (MongoDB).
Neither swap touches any engine code -- the engine only ever sees TaxonomyPort.

WHY A PROTOCOL, NOT AN ABSTRACT BASE
    Structural typing: any object with a matching `lookup` satisfies the port,
    no inheritance required. The Phase 1 adapter is a thin object wrapping the
    module-level lookup(); a Mongo repo satisfies the same shape. Tests inject
    a trivial in-memory fake.

DATA SHAPE vs I/O
    The port abstracts the LOOKUP (the I/O boundary). The ROW shape
    (TaxonomyRow) is pure data, so importing its type here is fine -- it
    couples the engine to a data structure, not to a data source. (If we later
    want zero coupling even to the TypedDict, the row shape can move into
    engine/types.py and taxonomy.py can import it from there. Noted, not done.)
"""

from __future__ import annotations

from typing import Optional, Protocol

from app.engine.taxonomy import TaxonomyRow


class TaxonomyPort(Protocol):
    """Resolve a typed triple to its taxonomy row, or None if unknown.

    Returning None (not raising) is intentional: the "unresolved triple is a
    hard error" policy is applied by the caller (the operating stage), which
    raises TaxonomyMiss. The port stays a pure lookup with no exception
    coupling, so every implementation -- module, Mongo, fake -- behaves the
    same on a miss.
    """

    def lookup(
        self, component_class: str, technology: str, subtype: str
    ) -> Optional[TaxonomyRow]:
        ...


class ModuleTaxonomyAdapter:
    """
    Phase 1 concrete adapter: satisfies TaxonomyPort by delegating to the
    engine/taxonomy.py module-level lookup(). This is what deps.py injects now.
    Swapping to Mongo later means writing a MongoTaxonomyAdapter with the same
    single method and changing one line in deps.py.
    """

    def lookup(
        self, component_class: str, technology: str, subtype: str
    ) -> Optional[TaxonomyRow]:
        from app.engine.taxonomy import lookup as _lookup
        return _lookup(component_class, technology, subtype)