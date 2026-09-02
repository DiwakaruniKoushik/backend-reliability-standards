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

NETLIST IMPORT PROVENANCE
    A netlist import is recorded as its own row in `netlist_imports` (see
    record_netlist_import). It lives here rather than in the route because it
    needs the same parent-document resolution every other write does -- projectId
    is inherited from the document, never client-supplied -- and because the route
    should not be talking to a repo directly.

    The record is written AFTER the component rows, so it can carry their ids.
    That direction is deliberate: the components are the artifact and must persist
    even if provenance recording fails, never the reverse. The forward link
    (component -> import) is not stored yet; the reverse link on the record is
    what makes the relationship recoverable meanwhile.

    BOM import provenance (record_bom_import, F1.2) mirrors this exactly, one
    level down: same parent resolution, same after-the-rows write order, same
    duplicate-detection-not-prevention posture, its own repo/collection
    (bom_imports via BomImportRepo). See that method's docstring for the one
    real difference -- what is stored instead of a file body.

ORDER
    If a create omits `order`, the repo's next_order() assigns the next BOM slot
    for the document.

WHAT IT DOES NOT DO
    No Mongo mechanics (repo). No auth (routes). No physics (engine). It
    orchestrates: compute -> persist -> map to model.
"""

from __future__ import annotations

import uuid
from typing import Any, Optional

from motor.motor_asyncio import AsyncIOMotorDatabase

from app.models.bom_import import BomImport
from app.models.failure_rate import FailureRateRequest
from app.models.netlist_import import NetlistImport, NetlistImportListItem
from app.models.reliability_component import Component
from app.repositories.bom_import_repo import BomImportRepo
from app.repositories.effects_repo import EffectsRepo
from app.repositories.netlist_import_repo import NetlistImportRepo
from app.repositories.reliability_component_repo import ReliabilityComponentRepo
from app.repositories.reliability_document_repo import ReliabilityDocumentRepo
from app.services.failure_rate_service import FailureRateService


#: The four immutable axes a stored breakdown is computed under. Two documents
#: can only share COMPUTED components verbatim when all four agree: the three
#: norms are embedded in the breakdown, and the environment -- though NOT
#: embedded -- selects the Annex A failure-mode column the mode split came from,
#: so a difference there silently invalidates the split even when the norms
#: match. See docs/planning/feature-05-reuse-and-standards-path.md.
_NORM_AXES = ("baseNorm", "operatingNorm", "modesNorm", "environment")


def _norms_match(a: dict, b: dict) -> bool:
    """True when two documents share all four norm axes (base/operating/modes +
    environment) -- the gate for copying a computed breakdown verbatim."""
    return all(a.get(k) == b.get(k) for k in _NORM_AXES)


def _dedupe_key(value: Any) -> str:
    """Case- and whitespace-insensitive key for deduping effects/measures by
    their human title/name -- '' for a missing one, which the caller skips."""
    return str(value or "").strip().lower()


class ReliabilityComponentService:
    def __init__(self, db: AsyncIOMotorDatabase, calculator: FailureRateService):
        self._db = db
        self._components = ReliabilityComponentRepo(db)
        # Read-only use: resolve a component's parent document (existence +
        # projectId inheritance). A component's projectId is NOT client-supplied;
        # it is inherited from its document, which is the authoritative owner.
        self._docs = ReliabilityDocumentRepo(db)
        # Netlist provenance. Owned here, not by the route, so the route never
        # talks to a repo and projectId inheritance stays in one place.
        self._imports = NetlistImportRepo(db)
        # BOM provenance (F1.2) -- same reasoning as _imports above, one repo
        # per import source.
        self._bom_imports = BomImportRepo(db)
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
        quantity: int = 1,
        manufacturer: Optional[str] = None,
        mpn: Optional[str] = None,
    ) -> Optional[Component]:
        """Compute then persist. Returns None if the parent document does not
        exist (route -> 404). If the engine rejects `request`, the raised
        exception propagates (route -> 422/501) and nothing is written.

        projectId, the three norm axes AND the environment are inherited from the
        parent document (authoritative owner), never taken from the client.
        value_model/quantity/manufacturer/mpn are optional display metadata,
        threaded through unchanged -- none of them are engine inputs.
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
            quantity=quantity,
            manufacturer=manufacturer,
            mpn=mpn,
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
        quantity: int = 1,
        manufacturer: Optional[str] = None,
        mpn: Optional[str] = None,
    ) -> Optional[Component]:
        """Persist a DRAFT component (Phase 1): capture partial input WITHOUT
        computing. No engine call, no breakdown -- status='draft'. Returns None
        if the parent document does not exist (route -> 404).

        The three norm axes and the environment are stamped from the parent
        document into the stored draft_request (so even a draft records its
        document context), but the
        rest of the request may be incomplete. projectId is inherited from the
        document, never client-supplied. value_model/quantity/manufacturer/mpn
        are optional display metadata, threaded through unchanged -- the BOM
        importer (app/services/bom_parser.py) is the first caller to populate
        quantity/manufacturer/mpn; a manual or netlist-derived draft simply
        leaves them at their defaults (quantity=1, manufacturer/mpn=None).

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
            quantity=quantity,
            manufacturer=manufacturer,
            mpn=mpn,
        )
        return Component.model_validate(created)

    # -- read -----------------------------------------------------------------

    async def list_components(self, document_id: str) -> list[Component]:
        rows = await self._components.list_by_document(document_id)
        return [Component.model_validate(r) for r in rows]

    async def get_component(self, component_id: str) -> Optional[Component]:
        row = await self._components.get(component_id)
        return Component.model_validate(row) if row else None

    # -- netlist import provenance -------------------------------------------

    async def record_netlist_import(
        self,
        *,
        document_id: str,
        filename: str,
        content: str,
        content_sha256: str,
        encoding: str,
        size_bytes: int,
        imported_by: str,
        statistics: Optional[dict[str, Any]] = None,
        skipped: Optional[list[dict[str, Any]]] = None,
        warnings: Optional[list[str]] = None,
        created_component_ids: Optional[list[str]] = None,
    ) -> Optional[NetlistImport]:
        """Persist the netlist a set of component rows came from.

        Called AFTER the rows are created, so created_component_ids is complete
        and the record never needs updating. Returns None if the parent document
        does not exist -- though in practice the route has already created rows
        against it by then, so that path is defensive rather than expected.

        DUPLICATE DETECTION, NOT PREVENTION. If an import with the same
        contentSha256 already exists for this document, its id is recorded as
        `duplicateOf` and the record is still written. Blocking would be wrong:
        re-importing the same netlist after deleting its rows is a legitimate
        thing to do, and a hard block would leave the user unable to proceed with
        a perfectly valid file. Surfacing it lets the UI warn and the user decide.

        projectId is inherited from the parent document, exactly as for a
        component -- never taken from the client.
        """
        parent = await self._docs.get(document_id)
        if parent is None:
            return None
        project_id = parent["projectId"]

        prior = await self._imports.find_by_hash(document_id, content_sha256)

        created = await self._imports.create(
            document_id=document_id,
            project_id=project_id,
            filename=filename,
            content=content,
            content_sha256=content_sha256,
            encoding=encoding,
            size_bytes=size_bytes,
            imported_by=imported_by,
            statistics=statistics,
            skipped=skipped,
            warnings=warnings,
            created_component_ids=created_component_ids,
            duplicate_of=prior["id"] if prior else None,
        )
        return NetlistImport.model_validate(created)

    async def list_netlist_imports(
        self, document_id: str
    ) -> list[NetlistImportListItem]:
        """A document's import history, newest first, WITHOUT file bodies (the
        repo projects `content` out at the database)."""
        rows = await self._imports.list_by_document(document_id)
        return [NetlistImportListItem.model_validate(r) for r in rows]

    async def get_netlist_import(self, import_id: str) -> Optional[NetlistImport]:
        """One import, WITH its original file text. None if malformed/missing."""
        row = await self._imports.get(import_id)
        return NetlistImport.model_validate(row) if row else None

    async def get_latest_netlist_import(
        self, document_id: str
    ) -> Optional[NetlistImport]:
        """The most recent import for a document, WITH its file text. None if the
        document has never had one.

        For consumers that hold a documentId and want the netlist in one call --
        another backend fetching the source file, rather than a UI rendering an
        import history (which wants list_netlist_imports, bodies omitted).

        CORRESPONDENCE IS NOT GUARANTEED. A document may have several imports, and
        the newest is not necessarily the one the current component rows came from:
        rows can be added, deleted and edited after an import, and a later import
        adds rows rather than replacing earlier ones. So this answers "the last
        netlist uploaded here", NOT "the netlist these failure rates were computed
        from" -- the latter needs the forward link from the component, which is not
        stored yet. A caller that treats the two as the same thing will be wrong
        exactly when it matters (a document imported twice).
        """
        row = await self._imports.get_latest_by_document(document_id)
        return NetlistImport.model_validate(row) if row else None

    # -- BOM import provenance -------------------------------------------------

    async def record_bom_import(
        self,
        *,
        document_id: str,
        filename: str,
        sha256: str,
        mapping: Optional[dict[str, str]] = None,
        statistics: Optional[dict[str, Any]] = None,
        skipped: Optional[list[dict[str, Any]]] = None,
        warnings: Optional[list[str]] = None,
        created_component_ids: Optional[list[str]] = None,
    ) -> Optional[BomImport]:
        """Persist the BOM a set of component rows came from -- the BOM-upload
        counterpart to record_netlist_import above. Same reasoning throughout
        (not repeated here): called AFTER the rows are created so
        created_component_ids is complete and the record never needs updating;
        returns None if the parent document does not exist; duplicate detection
        (by sha256, scoped to this document) records `duplicate_of` rather than
        blocking, since re-importing the same BOM after deleting its rows is
        legitimate; projectId is inherited from the parent document, never
        client-supplied.

        UNLIKE record_netlist_import, there is no file body, encoding or
        size_bytes to carry -- BomImport stores the confirmed column MAPPING
        and a byte-level sha256 instead of the raw bytes (see
        models/bom_import.py for why), and it has no `imported_by` field.
        """
        parent = await self._docs.get(document_id)
        if parent is None:
            return None
        project_id = parent["projectId"]

        prior = await self._bom_imports.find_by_hash(document_id, sha256)

        created = await self._bom_imports.create(
            document_id=document_id,
            project_id=project_id,
            filename=filename,
            sha256=sha256,
            mapping=mapping,
            statistics=statistics,
            skipped=skipped,
            warnings=warnings,
            created_component_ids=created_component_ids,
            duplicate_of=prior["id"] if prior else None,
        )
        return BomImport.model_validate(created)

    # -- reuse / import from another analysis (Feature 5A) --------------------

    async def create_computed_component_verbatim(
        self, *, target_id: str, project_id: str, source: dict[str, Any],
    ) -> Component:
        """Copy a COMPUTED source row into the target document byte-for-byte:
        its stored `request` and `breakdown` are re-persisted VERBATIM,
        status stays 'computed', and the engine is NOT re-run.

        NO _stamp_norms, DELIBERATELY. Every other create stamps the parent
        document's norms onto the request; this one must not, because the whole
        point is to preserve the breakdown exactly as the SOURCE computed it.
        The caller (import_from_analysis) has already asserted the two documents
        share all four norm axes, so the source's baked-in norms already equal
        the target's -- re-stamping would be a no-op at best and, if the gate
        were ever bypassed, would silently relabel a breakdown as computed under
        norms it was not. mappingConfirmed carries over too: it was human-
        reviewed in the source and that review does not expire on copy.

        `order` is a fresh next slot in the TARGET; the source's order is never
        copied (the plan: fresh append)."""
        order = await self._components.next_order(target_id)
        created = await self._components.create(
            document_id=target_id,
            project_id=project_id,
            name=source["name"],
            order=order,
            request=source.get("request") or {},
            breakdown=source.get("breakdown"),
            status="computed",
            value_model=source.get("valueModel"),
            mapping_confirmed=bool(source.get("mappingConfirmed", False)),
            quantity=int(source.get("quantity") or 1),
            manufacturer=source.get("manufacturer"),
            mpn=source.get("mpn"),
        )
        return Component.model_validate(created)

    async def import_from_analysis(
        self,
        *,
        target_id: str,
        source_id: str,
        include_components: bool = True,
        include_system_effects: bool = True,
        include_safety_measures: bool = True,
    ) -> Optional[dict[str, Any]]:
        """Layer another SB-FMEDA's analyzed component set (+ its system effects
        and safety measures) onto this document as an ADD-ON source, without
        recomputing FIT. See docs/planning/feature-05-reuse-and-standards-path.md.

        Returns None if either document does not exist (route -> 404). Raises
        ValueError for target==source and PermissionError for a cross-project
        pair (route -> 400 / 403): reuse is same-project only, because project
        membership is enforced per-project upstream and this backend performs no
        access check of its own.

        NORM GATE. Computed rows are copied verbatim ONLY when the two documents
        share all four norm axes. On any mismatch the components + their
        classification still carry over, but as DRAFTS to be recomputed under
        the target's norms (their source breakdown was computed under norms the
        target does not share, so it cannot be trusted). `normCompatible` in the
        result says which path ran.

        NEVER TOUCHES the sheet, simulation runs, metrics or netlist imports:
        the target's circuit differs, so those are redone there.

        ADD-ON SEMANTICS. Only COMPUTED source rows import (a source draft has
        nothing computed to reuse); a row whose RefDes (`name`) already exists in
        the target is skipped (Feature-1 coexistence rule), reported in
        `skippedRefDes`. Effects/measures are UNIONED into the target with fresh
        ids and source='imported', deduped case-insensitively by title/name so a
        measure already present is not doubled."""
        target = await self._docs.get(target_id)
        source = await self._docs.get(source_id)
        if target is None or source is None:
            return None
        if target_id == source_id:
            raise ValueError("Cannot import a document into itself")
        if str(target.get("projectId")) != str(source.get("projectId")):
            raise PermissionError(
                "Reuse is limited to documents in the same project")

        norm_compatible = _norms_match(target, source)
        project_id = target["projectId"]

        created_components: list[Component] = []
        skipped_refdes: list[str] = []
        if include_components:
            existing = await self._components.list_by_document(target_id)
            existing_names = {c["name"] for c in existing}
            for row in await self._components.list_by_document(source_id):
                # Only computed rows carry a breakdown worth reusing; a source
                # draft is skipped rather than imported half-formed.
                if row.get("status") != "computed":
                    continue
                name = row.get("name")
                if name in existing_names:
                    skipped_refdes.append(name)
                    continue
                # Reserve the name locally too, so two source rows with the same
                # RefDes cannot both land (the second is reported skipped).
                existing_names.add(name)
                if norm_compatible:
                    comp = await self.create_computed_component_verbatim(
                        target_id=target_id, project_id=project_id, source=row)
                else:
                    # Norm mismatch: re-enter as a draft under the target's
                    # norms. The stored request holds the classification hints
                    # (base/component/parsed_family, source_kind, ...), which
                    # create_draft_component keeps while re-stamping the four
                    # document-context fields to the target's.
                    comp = await self.create_draft_component(
                        document_id=target_id,
                        name=name,
                        draft_request=dict(row.get("request") or {}),
                        value_model=row.get("valueModel"),
                        mapping_confirmed=bool(row.get("mappingConfirmed", False)),
                        quantity=int(row.get("quantity") or 1),
                        manufacturer=row.get("manufacturer"),
                        mpn=row.get("mpn"),
                    )
                if comp is not None:
                    created_components.append(comp)

        merged_system_effects = 0
        merged_safety_measures = 0
        if include_system_effects or include_safety_measures:
            effects_repo = EffectsRepo(self._db)
            target_effects = await effects_repo.get(target_id)
            source_effects = await effects_repo.get(source_id)
            system_effects = list(target_effects.get("systemEffects") or [])
            safety_measures = list(target_effects.get("safetyMeasures") or [])

            if include_system_effects:
                seen = {_dedupe_key(e.get("title")) for e in system_effects}
                for e in source_effects.get("systemEffects") or []:
                    key = _dedupe_key(e.get("title"))
                    if not key or key in seen:
                        continue
                    seen.add(key)
                    system_effects.append({
                        "id": f"se_{uuid.uuid4().hex[:8]}",
                        "title": e.get("title") or "",
                        "description": e.get("description") or "",
                        "source": "imported",
                        # Preserve the FMEA link so a re-imported effect still
                        # traces back to the FMEA it originally came from.
                        "linkedFmeaEffectId": e.get("linkedFmeaEffectId"),
                    })
                    merged_system_effects += 1

            if include_safety_measures:
                seen = {_dedupe_key(m.get("name")) for m in safety_measures}
                for m in source_effects.get("safetyMeasures") or []:
                    key = _dedupe_key(m.get("name"))
                    if not key or key in seen:
                        continue
                    seen.add(key)
                    safety_measures.append({
                        "id": f"sm_{uuid.uuid4().hex[:8]}",
                        "name": m.get("name") or "",
                        "description": m.get("description") or "",
                        "source": "imported",
                    })
                    merged_safety_measures += 1

            # Only rewrite the subdocument when something actually merged --
            # an empty union must not bump updatedAt or churn the effects list.
            if merged_system_effects or merged_safety_measures:
                await effects_repo.replace(target_id, {
                    "systemEffects": system_effects,
                    "safetyMeasures": safety_measures,
                })

        return {
            "normCompatible": norm_compatible,
            "importedAs": "computed" if norm_compatible else "drafts",
            "createdComponents": [
                c.model_dump(by_alias=True) for c in created_components],
            "skippedRefDes": skipped_refdes,
            "mergedSystemEffects": merged_system_effects,
            "mergedSafetyMeasures": merged_safety_measures,
        }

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