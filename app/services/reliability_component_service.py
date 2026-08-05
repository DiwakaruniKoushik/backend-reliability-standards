# app/services/reliability_component_service.py
"""
Reliability Standards COMPONENT service -- the single point where PERSISTENCE
meets the (stateless) ENGINE. It owns the component repo AND holds the
FailureRateService, and it is the only place a stored row is computed.

ENGINE-ON-WRITE (decision 1a)
    create / update-with-request call FailureRateService.calculate(request):
      - success -> persist BOTH request and breakdown; return the Component.
      - the engine raises (TaxonomyMiss / MissingRequiredInput / UnsupportedNorm)
        -> the exception PROPAGATES; the route maps it to 422/501 and NOTHING
        persists. So every stored row is guaranteed to carry a valid breakdown.
    Recompute happens on write only. Reads return the stored breakdown verbatim
    (no recompute on read).

TWO WRITE SEMANTICS ON `request`, AND WHY THEY DIFFER
    `request` (a complete FailureRateRequest) REPLACES the stored dict. It has
    been validated as a whole, so merging could only let a stale key survive into
    a computed row.

    `draft_request` (a partial dict) MERGES into the stored dict. It is written by
    SEVERAL phases, each of which knows only its own fields -- Phase 1 owns the
    base selection, Phase 2 owns the operating inputs, the mapping step owns an
    overridden `component`. Replacing on a partial write destroyed every field
    owned by the other phases, which is exactly the class of bug where a Phase 2
    save erased the IEC 62380 type and returning to Phase 1 erased the operating
    inputs. A partial PATCH must behave like a patch.

    Under merge semantics a key must be able to be REMOVED, so:
        key present with a value -> set it
        key present as None      -> DELETE it
        key absent               -> leave it untouched
    Three intents, not two. The middle one matters because changing a component's
    base type has to drop the IEC 61709 `component` derived from the old one, or a
    stale mapping silently survives.

STORAGE ENCODING (important)
    request/breakdown are stored as JSON-primitive dicts via
    model_dump(mode="json"): the norm selectors are str-Enums and BSON cannot
    encode a Python Enum, so mode="json" lowers them to their string values.
    On read, Component.model_validate re-inflates them (the request's
    discriminated unions -- theta_op/theta_ref -- reconstruct from the stored
    method discriminator).

DOCUMENT CONTEXT STAMPED ONTO EVERY REQUEST
    The three norm axes AND the environment come from the PARENT DOCUMENT, never
    from the client: they are chosen once at document creation and are immutable,
    so a component request cannot be allowed to disagree with its container. The
    environment (IEC 61709 Table 1, E1/E2/E3) selects the Annex A failure-mode
    column, which is why it belongs to the document -- the mission is a property
    of the BOM, not of a part.

    These four are stamped AFTER any merge, so a client can never clear or
    contradict them.

    Per-component MODE inputs (package type, ceramic class, nominal voltage) are
    the opposite: they describe the individual part, so they come from the client
    and are NOT stamped here.

VALUE / MODEL
    value_model is optional envelope metadata (the component value or model name,
    e.g. '10K' / 'OP2177'). It is NOT part of the engine request and never
    affects the breakdown; the service simply threads it through to the repo on
    create/draft/update. Absent -> None.

ORDER
    If a create omits `order`, the repo's next_order() assigns the next BOM slot
    for the document.

WHAT IT DOES NOT DO
    No Mongo mechanics (repo). No auth (routes). No physics (engine). It
    orchestrates: compute -> persist -> map to model.
"""

from __future__ import annotations

from typing import Optional

from motor.motor_asyncio import AsyncIOMotorDatabase

from app.models.failure_rate import FailureRateRequest
from app.models.reliability_component import Component
from app.repositories.reliability_component_repo import ReliabilityComponentRepo
from app.repositories.reliability_document_repo import ReliabilityDocumentRepo
from app.services.failure_rate_service import FailureRateService


class ReliabilityComponentService:
    def __init__(self, db: AsyncIOMotorDatabase, calculator: FailureRateService):
        self._db = db
        self._components = ReliabilityComponentRepo(db)
        # Read-only use: resolve a component's parent document (existence +
        # projectId inheritance). A component's projectId is NOT client-supplied;
        # it is inherited from its document, which is the authoritative owner.
        self._docs = ReliabilityDocumentRepo(db)
        self._calculator = calculator

    # -- create ---------------------------------------------------------------

    @staticmethod
    def _stamp_norms(request: FailureRateRequest, parent: dict) -> FailureRateRequest:
        """Override the request's three norm axes AND its environment with the
        PARENT DOCUMENT's values. The document is the authoritative source (all
        four are chosen at document creation and are immutable); whatever the
        client puts on the component request is ignored in favour of the
        document's.

        NOTE ON THE NAME: this now stamps the environment as well as the norms.
        The name is kept as-is so existing tests that reference it keep working;
        read it as "stamp the document's context".

        Environment is stamped even when absent (None) -- the document is
        authoritative about that too. A document with no environment and a
        non-splitting modes norm needs none; a document whose modes norm DOES
        split cannot exist without one (DocumentCreate's validator enforces it),
        so a None here can only mean "no split requested".

        Rebuilds via model_validate rather than model_copy so the norm strings
        coerce to their enum types (model_copy(update=...) assigns raw values
        without coercion, leaving str where the field expects the enum -- which
        triggers Pydantic serialization warnings and a subtly inconsistent
        object). Re-validation also re-runs the request's shape validator, so a
        document norm that would make the request invalid is caught here.
        """
        data = request.model_dump()
        data["base_norm"] = parent.get("baseNorm", "Custom")
        data["operating_norm"] = parent.get("operatingNorm", "IEC61709")
        data["modes_norm"] = parent.get("modesNorm", "Custom")
        data["environment"] = parent.get("environment")
        return FailureRateRequest.model_validate(data)

    @staticmethod
    def _stamp_document_context(target: dict, parent: Optional[dict]) -> dict:
        """Stamp the parent document's four immutable context fields onto a
        plain-dict (draft) request, in place, and return it.

        Applied AFTER any merge so a client cannot clear or contradict them by
        sending None: the document owns these, not the component.
        """
        if parent is not None:
            target["base_norm"] = parent.get("baseNorm", "Custom")
            target["operating_norm"] = parent.get("operatingNorm", "IEC61709")
            target["modes_norm"] = parent.get("modesNorm", "Custom")
            target["environment"] = parent.get("environment")
        return target

    async def create_component(
        self,
        *,
        document_id: str,
        name: str,
        request: FailureRateRequest,
        order: Optional[int] = None,
        value_model: Optional[str] = None,
        mapping_confirmed: bool = False,
    ) -> Optional[Component]:
        """Compute then persist. Returns None if the parent document does not
        exist (route -> 404). If the engine rejects `request`, the raised
        exception propagates (route -> 422/501) and nothing is written.

        projectId, the three norm axes AND the environment are inherited from the
        parent document (authoritative owner), never taken from the client.
        value_model is
        optional display metadata, threaded through unchanged.
        """
        parent = await self._docs.get(document_id)
        if parent is None:
            return None
        project_id = parent["projectId"]

        # Norms come from the document, not the client.
        request = self._stamp_norms(request, parent)

        # Compute FIRST -- if this raises, we never touch the DB (decision 1a).
        response = self._calculator.calculate(request)

        slot = order if order is not None else await self._components.next_order(document_id)

        created = await self._components.create(
            document_id=document_id,
            project_id=project_id,
            name=name,
            order=slot,
            request=request.model_dump(mode="json"),
            breakdown=response.breakdown.model_dump(mode="json"),
            status="computed",
            value_model=value_model,
            mapping_confirmed=mapping_confirmed,
        )
        return Component.model_validate(created)

    async def create_draft_component(
        self,
        *,
        document_id: str,
        name: str,
        draft_request: dict,
        order: Optional[int] = None,
        value_model: Optional[str] = None,
        mapping_confirmed: bool = False,
    ) -> Optional[Component]:
        """Persist a DRAFT component (Phase 1): capture partial input WITHOUT
        computing. No engine call, no breakdown -- status='draft'. Returns None
        if the parent document does not exist (route -> 404).

        The three norm axes and the environment are stamped from the parent
        document into the stored draft_request (so even a draft records its
        document context), but the
        rest of the request may be incomplete. projectId is inherited from the
        document, never client-supplied. value_model is optional display
        metadata, threaded through unchanged.

        A None-valued key is dropped rather than stored: on CREATE there is
        nothing to delete, and storing an explicit null would leave a key that
        every reader then has to treat as absent anyway. This keeps a created row
        byte-identical to the same row reached by create-then-patch.
        """
        parent = await self._docs.get(document_id)
        if parent is None:
            return None
        project_id = parent["projectId"]

        # Stamp document norms onto the partial input (plain-dict merge -- this
        # is NOT a FailureRateRequest yet; it may be missing operating fields).
        stamped = {k: v for k, v in draft_request.items() if v is not None}
        self._stamp_document_context(stamped, parent)

        slot = order if order is not None else await self._components.next_order(document_id)

        created = await self._components.create(
            document_id=document_id,
            project_id=project_id,
            name=name,
            order=slot,
            request=stamped,
            breakdown=None,
            status="draft",
            value_model=value_model,
            mapping_confirmed=mapping_confirmed,
        )
        return Component.model_validate(created)

    # -- read -----------------------------------------------------------------

    async def list_components(self, document_id: str) -> list[Component]:
        rows = await self._components.list_by_document(document_id)
        return [Component.model_validate(r) for r in rows]

    async def get_component(self, component_id: str) -> Optional[Component]:
        row = await self._components.get(component_id)
        return Component.model_validate(row) if row else None

    # -- update ---------------------------------------------------------------

    async def update_component(
        self,
        component_id: str,
        *,
        name: Optional[str] = None,
        order: Optional[int] = None,
        request: Optional[FailureRateRequest] = None,
        draft_request: Optional[dict] = None,
        value_model: Optional[str] = None,
        mapping_confirmed: Optional[bool] = None,
    ) -> Optional[Component]:
        """Partial update with three input modes (at most one of request /
        draft_request):

          - `request` (full FailureRateRequest): REPLACE the stored request,
            recompute, and persist BOTH it and the fresh breakdown,
            status -> 'computed'. This finalizes a draft (Phase 2 completes its
            inputs). Engine rejection propagates and nothing is written.
          - `draft_request` (partial dict): MERGE the given keys into the stored
            partial input and KEEP it a draft -- breakdown cleared to None,
            status -> 'draft'. No engine call. A key whose value is None is
            DELETED; a key that is absent is left untouched. Merging rather than
            replacing is what lets Phase 1, Phase 2 and the mapping step each
            write only the fields they own without destroying the others'.
          - neither: name/order-only update; breakdown and status untouched.

        value_model and mapping_confirmed are orthogonal to the compute path: both
        are threaded to the repo in every branch, so either can be updated
        alongside a recompute, a draft edit, or on its own (metadata-only). That
        matters for the mapping step, which confirms a mapping WITHOUT touching
        inputs -- and for an override, which changes `component` (a draft edit)
        and re-confirms in the same call.
        """
        # Resolve the existing row and its parent document once. `existing` is
        # needed by the draft-edit path to merge into, and `parent` by both write
        # paths to stamp document context, so bind both up front.
        existing = None
        parent = None
        if request is not None or draft_request is not None:
            existing = await self._components.get(component_id)
            if existing is not None:
                parent = await self._docs.get(existing["documentId"])

        if request is not None:
            # Finalize / recompute path. REPLACE is correct here: `request` is a
            # complete, validated FailureRateRequest, so merging could only let a
            # stale key survive into a computed row.
            if parent is not None:
                request = self._stamp_norms(request, parent)
            # Compute FIRST; a rejection aborts the whole update.
            response = self._calculator.calculate(request)
            updated = await self._components.update(
                component_id,
                name=name,
                order=order,
                request=request.model_dump(mode="json"),
                breakdown=response.breakdown.model_dump(mode="json"),
                status="computed",
                value_model=value_model,
                mapping_confirmed=mapping_confirmed,
            )
        elif draft_request is not None:
            # Draft-edit path: MERGE partial input into the stored request, stay a
            # draft, clear the breakdown.
            #
            # WHY MERGE AND NOT REPLACE. `draft_request` is written by SEVERAL
            # phases, each knowing only its own fields: Phase 1 owns the base
            # selection (base_component / component / source_kind / the IC lambda
            # terms), Phase 2 owns the operating inputs (theta_op, U_op, ...), the
            # mapping step owns an overridden `component`. Replacing the stored
            # request with whatever one phase happened to send therefore DESTROYED
            # every field owned by the others -- a Phase 2 save erased the IEC
            # 62380 type and the source marker, and going back to Phase 1 erased
            # the operating inputs.
            #
            # CLEARING IS EXPLICIT. Merging alone could never REMOVE a field, which
            # matters: changing a component's base type must drop the IEC 61709
            # `component` derived from the old one, or a stale mapping survives a
            # type change. So None means DELETE and absent means LEAVE ALONE.
            #
            # Callers must therefore only send None where they POSITIVELY know the
            # field should be empty -- never merely because they could not resolve
            # it (a taxonomy still loading, say). Omission is the safe default.
            stored = (existing or {}).get("request") or {}
            merged = dict(stored)
            for key, value in draft_request.items():
                if value is None:
                    merged.pop(key, None)
                else:
                    merged[key] = value
            # Stamped AFTER the merge: the document owns these four, so a client
            # can neither clear nor contradict them.
            self._stamp_document_context(merged, parent)
            updated = await self._components.update(
                component_id,
                name=name,
                order=order,
                request=merged,
                breakdown=None,   # explicit clear (sentinel-aware repo)
                status="draft",
                value_model=value_model,
                mapping_confirmed=mapping_confirmed,
            )
        else:
            # Metadata-only update: leave breakdown/status/request untouched.
            updated = await self._components.update(
                component_id,
                name=name,
                order=order,
                value_model=value_model,
                mapping_confirmed=mapping_confirmed,
            )

        return Component.model_validate(updated) if updated else None

    # -- delete ---------------------------------------------------------------

    async def delete_component(self, component_id: str) -> bool:
        return await self._components.delete(component_id)