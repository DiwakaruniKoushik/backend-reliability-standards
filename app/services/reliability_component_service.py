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

ENVELOPE OVERLAYS (feature batch 13-17)
    Three user-owned envelope fields shape what a compute stores, and all of
    them are applied in ONE place, `_compute`, so the compute sites cannot
    drift apart:
      - `modeOverrides` (F13): edit / remove / add failure modes on top of the
        standard split (app/services/mode_overrides.py).
      - `rateOverrides` (F16): user-fixed lambda_ref / lambda_op / factors,
        handed to the engine as `request.rate_overrides` on IC rows only and
        never kept in the stored request.
      - `sourceScope` (F15): item / external for a V/I source row. Read by the
        planner and the FMEDA sheet; it does not change the stored breakdown.
    The reuse import copies all three verbatim. A change to any of them, and
    every recompute, re-syncs the component's FMEDA rows in place
    (app/services/fmeda_sync.py).

WHAT IT DOES NOT DO
    No Mongo mechanics (repo). No auth (routes). No physics (engine). It
    orchestrates: compute -> persist -> map to model.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from motor.motor_asyncio import AsyncIOMotorDatabase

from app.models.bom_import import BomImport
from app.models.failure_rate import FailureRateRequest, RateOverridesInput
from app.models.gerber_import import GerberImport
from app.models.netlist_import import NetlistImport, NetlistImportListItem
from app.models.operating_point import apply_op_patch
from app.models.part_data import apply_user_patch, preserve_user_fields
from app.models.reliability_component import Component
from app.repositories.bom_import_repo import BomImportRepo
from app.repositories.effects_repo import EffectsRepo
from app.repositories.gerber_import_repo import GerberImportRepo
from app.repositories.netlist_import_repo import NetlistImportRepo
from app.repositories.reliability_component_repo import ReliabilityComponentRepo
from app.repositories.reliability_document_repo import ReliabilityDocumentRepo
from app.services import fmeda_sync
from app.services.failure_modes_service import (
    FailureModesService, component_triple, effective_failure_mode,
)
from app.services.failure_rate_service import FailureRateService
from app.services.mode_overrides import (
    check_labels_unique, effective_overrides, normalise_overrides, overlay_breakdown,
)

_MODES = FailureModesService()


# -- rate overrides (feature batch 13-17, F16 / contract C7) --------------------
# The envelope's `rateOverrides` is the ONLY stored source of truth. At compute
# time it is converted to the engine's snake_case RateOverridesInput and put on
# the request handed to calculate(); the stored `request` never keeps it, so a
# full-replace `request` from the client can neither set nor clear an override.

_RATE_ENV_KEYS = (("lambda_ref", "lambdaRef"), ("lambda_op", "lambdaOp"))


def rate_overrides_input(env: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
    """Envelope `rateOverrides` -> the C7 RateOverridesInput dict, or None when
    nothing is overridden."""
    env = env or {}
    factors = env.get("factors") or {}
    if not factors and not any(env.get(k) for _, k in _RATE_ENV_KEYS):
        return None
    out: dict[str, Any] = {"factors": {k: float(v["value"]) for k, v in factors.items()},
                           "notes": {}}
    for key, env_key in _RATE_ENV_KEYS:
        item = env.get(env_key)
        if item:
            out[key] = float(item["value"])
            if item.get("note"):
                out["notes"][key] = item["note"]
    for k, v in factors.items():
        if v.get("note"):
            out["notes"][k] = v["note"]
    return out


def apply_rate_patch(stored: Optional[dict[str, Any]], patch: dict[str, Any], *,
                     user_id: str) -> dict[str, Any]:
    """Merge a C3 `rateOverrides` patch into the stored envelope value.

    `patch` is snake_case and three-way per key: present with {value, note?}
    sets it (stamped setAt / setBy), present as None resets it to the
    calculated value, absent leaves it alone. Same inside `factors`.
    """
    stored = stored or {}
    now = datetime.now(timezone.utc).isoformat()

    def stamp(v: dict[str, Any]) -> dict[str, Any]:
        return {"value": float(v["value"]), "note": v.get("note") or None,
                "setAt": now, "setBy": user_id}

    out: dict[str, Any] = {k: stored.get(k) for _, k in _RATE_ENV_KEYS}
    out["factors"] = dict(stored.get("factors") or {})
    for key, env_key in _RATE_ENV_KEYS:
        if key in patch:
            out[env_key] = None if patch[key] is None else stamp(patch[key])
    for k, v in (patch.get("factors") or {}).items():
        if v is None:
            out["factors"].pop(k, None)
        else:
            out["factors"][k] = stamp(v)
    return out


def _patch_sets_a_value(patch: dict[str, Any]) -> bool:
    return (any(patch.get(k) is not None for k, _ in _RATE_ENV_KEYS)
            or any(v is not None for v in (patch.get("factors") or {}).values()))


def _ic_scope():
    """app.standards.ic_scope (the IC rule, owned by the rate-engine task),
    imported at call time so this module never depends on it at import."""
    from app.standards import ic_scope
    return ic_scope


def _doc_norms(parent: Optional[dict], request: dict[str, Any]) -> tuple[str, str]:
    """(operating_norm, base_norm) as plain strings, the document's first."""
    p = parent or {}
    return (str(p.get("operatingNorm") or request.get("operating_norm") or ""),
            str(p.get("baseNorm") or request.get("base_norm") or ""))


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


def _norm_value(value: Any) -> str:
    """Normalize a component value/model for the MERGE trigger comparison:
    trimmed + lowercased, so '10K', '10k' and ' 10k ' compare equal and do not
    trip a needless replace. Deliberately shallow -- true unit equivalence
    ('10nF' == '0.01uF') is out of scope; only textual noise is folded away."""
    return str(value or "").strip().lower()


#: Classification hints an import writes before a row has a full triple.
_PARSED_HINTS = ("parsed_family", "parsed_base_class", "parsed_base_technology")


def _has_triple(request: dict) -> bool:
    return bool(request.get("base_component") or request.get("component"))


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
        # Gerber provenance -- same posture as BOM (fingerprint, not file body).
        self._gerber_imports = GerberImportRepo(db)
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

    def _prepare_request(self, request: FailureRateRequest, parent: Optional[dict],
                         part_data: Optional[dict]) -> FailureRateRequest:
        """Stamp the document context and fill a missing mode-only input from
        part data (feature 9, D6a): the shared front half of every compute."""
        if parent is not None:
            request = self._stamp_norms(request, parent)
        fm, _src = effective_failure_mode(request.model_dump(mode="json"), part_data)
        if fm:
            request = FailureRateRequest.model_validate(
                {**request.model_dump(), "failure_mode": fm})
        return request

    def _compute(self, request: FailureRateRequest, envelope: dict[str, Any],
                 parent: Optional[dict]) -> tuple[dict[str, Any], dict[str, Any]]:
        """Run the engine for a stored row and return (request, breakdown) to
        persist. The ONE place a stored row is computed, so every compute site
        (create, the update request path, a rate-override recompute) applies the
        envelope the same way:

          - rate overrides (F16 / C7): the envelope's `rateOverrides` go onto the
            request handed to calculate(), on an IC row only (D16-1). On any
            other row they are kept but inactive and listed in
            `overrides_inactive`, so a row switched away from an IC type and
            back gets them again (D16-3). Whatever `rate_overrides` the client
            put on the request is replaced, and the stored request never keeps
            one.
          - the failure-mode overlay (F13 D6): applied to the fresh standard
            split, with the removed standard modes in modes_detail["removed"].

        Engine rejections propagate (decision 1a).
        """
        ro = rate_overrides_input(envelope.get("rateOverrides"))
        inactive: list[dict[str, Any]] = []
        engine_ro = None
        if ro is not None:
            req_dict = request.model_dump(mode="json")
            op_norm, base_norm = _doc_norms(parent, req_dict)
            if _ic_scope().is_ic(req_dict, op_norm, base_norm):
                engine_ro = RateOverridesInput.model_validate(ro)
            else:
                keys = ([k for k, _ in _RATE_ENV_KEYS if k in ro] + sorted(ro["factors"]))
                inactive = [{"key": k, "reason": "overrides apply to integrated circuits "
                                                 "only; this row is not one (kept, inactive)"}
                            for k in keys]
        request = request.model_copy(update={"rate_overrides": engine_ro})
        response = self._calculator.calculate(request)
        bd = response.breakdown.model_dump(mode="json")
        if inactive:
            bd["overrides_inactive"] = list(bd.get("overrides_inactive") or []) + inactive
        bd = overlay_breakdown(bd, effective_overrides(envelope))
        stored = request.model_dump(mode="json")
        stored.pop("rate_overrides", None)
        return stored, bd

    def _check_rate_overrides(self, name: str, request: dict[str, Any],
                              parent: Optional[dict], env: dict[str, Any]) -> None:
        """D16-1: rate overrides are accepted on IC rows only. Raises ValueError
        naming the row (the route maps it to 422)."""
        ro = rate_overrides_input(env)
        if ro is None:
            return
        op_norm, base_norm = _doc_norms(parent, request)
        try:
            _ic_scope().validate_rate_overrides(request, op_norm, base_norm, ro)
        except ValueError as exc:
            raise ValueError(f"{name}: {exc}") from exc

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

        # Norms come from the document, not the client. Feature 9, D6a: fill a
        # missing mode-only discriminator (ceramic class, package type, ...)
        # from part data before computing. A brand-new row has no partData of
        # its own yet, so that is a no-op today; it runs anyway so every
        # compute site shares the same rule.
        request = self._prepare_request(request, parent, None)

        # Compute FIRST -- if this raises, we never touch the DB (decision 1a).
        # A new row has no envelope overrides yet, so the overlay is empty.
        stored_request, breakdown = self._compute(request, {}, parent)

        slot = order if order is not None else await self._components.next_order(document_id)

        created = await self._components.create(
            document_id=document_id,
            project_id=project_id,
            name=name,
            order=slot,
            request=stored_request,
            breakdown=breakdown,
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

    async def get_document_norms(self, document_id: str) -> Optional[dict[str, Any]]:
        """The document's four immutable context fields, or None if it does not
        exist. The BOM import reads baseNorm to pick the candidate leaves."""
        parent = await self._docs.get(document_id)
        if parent is None:
            return None
        return {k: parent.get(k) for k in _NORM_AXES}

    async def merge_components(
        self,
        *,
        document_id: str,
        incoming: list[dict[str, Any]],
    ) -> Optional[dict[str, Any]]:
        """Merge a set of imported rows into a document by RefDes, instead of
        blindly appending (netlist) or skipping existing rows (BOM / reuse). One
        shared upsert used by all three importers.

        The rule (see the merge-import spec):
          - name NOT in the document                -> CREATE it            (new)
          - name in the document, value UNCHANGED   -> keep the value, computed
                FIT and classification, but BACKFILL/OVERWRITE the metadata
                (MPN / manufacturer) the incoming carries; a null/blank incoming
                field keeps the existing value, so a metadata-less re-import (a
                netlist over a BOM row) never wipes an MPN. Reported as `updated`
                (and highlighted) only if a field actually changed, else
                `unchanged`.
          - name in the document, value CHANGED     -> REPLACE the row   (updated)
        `value` is the change trigger, compared via _norm_value (trim + case-
        insensitive); metadata is merged independently of it, per the rule above.
        A REPLACE overwrites the row with the incoming data: any import-owned
        field the incoming does not carry is dropped (that is the intended "old
        metadata is deleted"), and because the value -- hence the part -- changed,
        the old classification and any computed breakdown are discarded too, so
        the row reverts to a fresh draft (unless the incoming itself carries a
        breakdown, which only the reuse importer does when norm-compatible).

        A row already in the document but ABSENT from this import is NEVER touched
        or deleted; its name is returned in `notInFile` so the UI can flag it.

        Each `incoming` entry:
            {
              name,                       # RefDes, the match key (required)
              value,                      # value/model string -- the trigger
              request,                    # engine request / classification hints
              value_model?, quantity?, manufacturer?, mpn?, mapping_confirmed?,
              breakdown?,                 # only reuse carries one (else None)
              status?,                    # 'draft' (default) | 'computed' (reuse)
            }
        (`value` doubles as value_model when the latter is omitted.)

        Returns None if the parent document does not exist (route -> 404), else:
            {
              created:  [component], updated: [component],   # API-shaped dicts
              unchanged: int, computedCleared: int,
              importedNames: [str],   # every name this import carried
              notInFile:     [str],   # doc rows absent from this import
            }
        `computedCleared` counts replaced rows that HAD a computed breakdown before
        (so the UI can warn they must be recomputed). New rows and replaced rows
        are applied as ONE insert_many + ONE bulk_write, not per row."""
        parent = await self._docs.get(document_id)
        if parent is None:
            return None
        project_id = parent["projectId"]

        existing = await self._components.list_by_document(document_id)
        existing_by_name = {c["name"]: c for c in existing}
        order_cursor = max((int(c.get("order", 0)) for c in existing), default=-1) + 1

        to_create: list[dict[str, Any]] = []
        to_update: list[tuple[str, dict[str, Any]]] = []
        updated_ids: list[str] = []
        imported_names: list[str] = []
        unchanged = 0
        computed_cleared = 0

        for it in incoming:
            name = it["name"]
            imported_names.append(name)
            value = it.get("value")
            value_model = it.get("value_model", value)
            # Classification / engine hints, document-context-stamped so a merged
            # row records its container exactly like any other write. None-valued
            # keys are dropped (there is nothing to clear on a fresh request).
            req = {k: v for k, v in (it.get("request") or {}).items() if v is not None}
            self._stamp_document_context(req, parent)

            old = existing_by_name.get(name)
            if old is None:
                to_create.append({
                    "document_id": document_id,
                    "project_id": project_id,
                    "name": name,
                    "value_model": value_model,
                    "mapping_confirmed": bool(it.get("mapping_confirmed", False)),
                    "quantity": it.get("quantity", 1),
                    "manufacturer": it.get("manufacturer"),
                    "mpn": it.get("mpn"),
                    "order": order_cursor,
                    "status": it.get("status", "draft"),
                    "request": req,
                    "breakdown": it.get("breakdown"),
                    "part_data": it.get("part_data"),
                    # Only the reuse importer carries these (feature batch
                    # 13-17); netlist / BOM / Gerber rows start empty.
                    "mode_overrides": it.get("mode_overrides"),
                    "rate_overrides": it.get("rate_overrides"),
                    "source_scope": it.get("source_scope"),
                })
                order_cursor += 1
                continue

            # Name exists. The VALUE decides whether this is the same physical
            # part; metadata (MPN / manufacturer) is merged separately below.
            value_present = value is not None and str(value).strip() != ""
            value_changed = (
                value_present
                and _norm_value(value) != _norm_value(old.get("valueModel"))
            )

            if not value_changed:
                # SAME PART (value unchanged, or the import carries no value):
                # the part -- hence its computed FIT and classification -- is
                # left intact. But a later import may carry metadata this row
                # lacks: a netlist has no MPN/manufacturer; a BOM imported over
                # it afterwards does. OVERWRITE each metadata field the incoming
                # PROVIDES, and NEVER clear one it omits -- a null/blank incoming
                # field keeps the existing value, so a metadata-less re-import
                # (a netlist over a BOM row) cannot wipe an MPN. The value itself
                # is never touched here, so the existing value is always kept.
                # A row that actually gains/changes metadata is reported in
                # `updated` so the grid highlights it exactly like a value-change
                # merge; one that changes nothing stays `unchanged`.
                patch: dict[str, Any] = {}
                inc_mfr = it.get("manufacturer")
                if inc_mfr not in (None, "") and inc_mfr != old.get("manufacturer"):
                    patch["manufacturer"] = inc_mfr
                inc_mpn = it.get("mpn")
                if inc_mpn not in (None, "") and inc_mpn != old.get("mpn"):
                    patch["mpn"] = inc_mpn
                # FILL, NEVER OVERWRITE (feature 8). A draft that has no type
                # yet -- a netlist imported before this BOM -- takes the BOM
                # prefill's selections. A row that already has a triple keeps
                # its classification, as the merge rule says. Sources are not
                # parts and are never filled.
                old_req = old.get("request") or {}
                if (it.get("fill_unclassified") and _has_triple(req)
                        and old.get("status") != "computed"
                        and not _has_triple(old_req) and not old_req.get("source_kind")):
                    filled = {k: v for k, v in old_req.items() if k not in _PARSED_HINTS}
                    filled.update(req)
                    patch["request"] = filled
                    patch["mappingConfirmed"] = bool(it.get("mapping_confirmed", False))
                # partData refresh (D10): the new BOM's fields, the user's kept.
                # Derived data only -- on its own it does not make the row
                # "updated" (a re-upload would otherwise light up every row).
                pd_only = None
                if it.get("part_data") is not None:
                    new_pd = preserve_user_fields(old.get("partData"), it["part_data"])
                    if new_pd != (old.get("partData") or {}):
                        if patch:
                            patch["partData"] = new_pd
                        else:
                            pd_only = {"partData": new_pd}
                if patch:
                    to_update.append((old["id"], patch))
                    updated_ids.append(old["id"])
                else:
                    if pd_only:
                        to_update.append((old["id"], pd_only))
                    unchanged += 1
                continue

            # Value changed -> REPLACE this row wholesale with the incoming data.
            if old.get("breakdown") is not None or old.get("status") == "computed":
                computed_cleared += 1
            # Reuse carries the source row's overlays (feature batch 13-17): a
            # replaced row takes them with the rest of the source's data. The
            # other importers carry none, and leave the row's own alone.
            overlays = ({"modeOverrides": it.get("mode_overrides") or [],
                         "rateOverrides": it.get("rate_overrides") or {"factors": {}},
                         "sourceScope": it.get("source_scope")}
                        if "mode_overrides" in it else {})
            to_update.append((old["id"], {
                **overlays,
                # Import-owned fields set VERBATIM (bulk_set does no merge), so a
                # field the incoming lacks lands as None -> the old value is
                # dropped, which is the intended behaviour.
                "valueModel": value_model or None,
                "manufacturer": it.get("manufacturer") or None,
                "mpn": it.get("mpn") or None,
                "quantity": int(it.get("quantity") or 1),
                "mappingConfirmed": bool(it.get("mapping_confirmed", False)),
                "request": req,
                "breakdown": it.get("breakdown"),   # None clears (draft) for BOM/netlist
                "status": it.get("status", "draft"),
                # A changed value is a different part: its old part data goes
                # with the old request (only a BOM import carries new data).
                # Deliberate for a netlist/gerber re-import too (spec P2): it
                # never carries part_data, so a changed-value row there resets
                # to {} exactly like a BOM's -- the old part's provenance must
                # not survive onto what is now a different physical part.
                "partData": it.get("part_data") or {},
            }))
            updated_ids.append(old["id"])

        created = await self._components.create_many(to_create)
        if to_update:
            await self._components.bulk_set(to_update)
        updated = await self._components.get_many(updated_ids) if updated_ids else []

        imported_set = set(imported_names)
        not_in_file = [c["name"] for c in existing if c["name"] not in imported_set]

        return {
            "created": created,          # already API-shaped dicts
            "updated": updated,
            "unchanged": unchanged,
            "computedCleared": computed_cleared,
            "importedNames": imported_names,
            "notInFile": not_in_file,
        }

    async def batch_save_drafts(
        self,
        *,
        document_id: str,
        creates: list[dict[str, Any]],
        updates: list[dict[str, Any]],
    ) -> Optional[dict[str, Any]]:
        """Persist a whole grid's worth of Phase-1 edits in ONE request: the new
        rows as a single insert_many, the edited rows as a single bulk_write.
        This replaces the frontend firing one POST/PATCH per dirty row (which,
        on a bulk fill of hundreds of rows, meant hundreds of sequential round-
        trips). Returns None if the parent document does not exist (route -> 404).

        Scope is DRAFTS ONLY -- create draft + merge draft_request + envelope
        metadata (name / valueModel / mappingConfirmed). It deliberately does NOT
        handle the full-`request` recompute path (that stays on the single PATCH
        endpoint Phase 2 uses): batching is for the many-cheap-writes case, and
        an engine compute is neither cheap nor safe to fan out blindly.

        Shapes:
          creates[i] = {localKey, name, valueModel?, mappingConfirmed?, request}
          updates[i] = {id, name?, valueModel?, mappingConfirmed?, draftRequest}
        Result:
          {
            created: [{localKey, component}],   # localKey echoed so the grid can
                                                 # attach the new id to its row
            updated: [component, ...],
            errors:  [{localKey|id, error}],     # per-row; never aborts the batch
          }

        A create whose name ALREADY EXISTS in the document maps to that existing
        row (its component is returned under the create's localKey) rather than
        inserting a duplicate. That is what makes a retry idempotent: if a batch
        succeeded server-side but its response was lost, the retry finds the name
        present and the grid simply adopts the already-created row instead of
        creating a second one. A name repeated within THIS batch is reported as
        an error rather than silently collapsed."""
        parent = await self._docs.get(document_id)
        if parent is None:
            return None
        project_id = parent["projectId"]

        existing = await self._components.list_by_document(document_id)
        existing_by_name = {c["name"]: c for c in existing}
        order_cursor = max((int(c.get("order", 0)) for c in existing), default=-1) + 1

        created_out: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []

        # -- creates: validate/route, then one insert_many --------------------
        rows_to_insert: list[dict[str, Any]] = []
        insert_local_keys: list[str] = []
        reserved: set[str] = set()
        for c in creates:
            local_key = c.get("localKey")
            name = (c.get("name") or "").strip()
            if not name:
                errors.append({"localKey": local_key, "error": "name is required"})
                continue
            if name in existing_by_name:
                # Idempotent: adopt the row already stored under this name (a
                # lost-response retry, or a name a concurrent client just made).
                created_out.append({
                    "localKey": local_key,
                    "component": Component.model_validate(
                        existing_by_name[name]).model_dump(by_alias=True),
                })
                continue
            if name in reserved:
                errors.append({
                    "localKey": local_key,
                    "error": f"duplicate name '{name}' in this batch",
                })
                continue
            reserved.add(name)
            stamped = {k: v for k, v in (c.get("request") or {}).items() if v is not None}
            self._stamp_document_context(stamped, parent)
            rows_to_insert.append({
                "document_id": document_id,
                "project_id": project_id,
                "name": name,
                "value_model": c.get("valueModel"),
                "mapping_confirmed": bool(c.get("mappingConfirmed", False)),
                "order": order_cursor,
                "status": "draft",
                "request": stamped,
                "breakdown": None,
            })
            insert_local_keys.append(local_key)
            order_cursor += 1

        if rows_to_insert:
            inserted = await self._components.create_many(rows_to_insert)
            for local_key, comp in zip(insert_local_keys, inserted):
                created_out.append({"localKey": local_key, "component": comp})

        # -- updates: read all rows once, merge in memory, one bulk_write ------
        updated_out: list[dict[str, Any]] = []
        if updates:
            ids = [u["id"] for u in updates if u.get("id")]
            raw_by_id = {r["id"]: r for r in await self._components.get_many(ids)}
            set_ops: list[tuple[str, dict[str, Any]]] = []
            for u in updates:
                component_id = u.get("id")
                row = raw_by_id.get(component_id)
                if row is None:
                    errors.append({"id": component_id, "error": "component not found"})
                    continue
                # MERGE draft_request into the stored request (None deletes a
                # key), exactly as update_component's draft path does, so Phase 1
                # / Phase 2 / mapping each keep the fields they own.
                merged = dict(row.get("request") or {})
                for key, value in (u.get("draftRequest") or {}).items():
                    if value is None:
                        merged.pop(key, None)
                    else:
                        merged[key] = value
                self._stamp_document_context(merged, parent)
                set_fields: dict[str, Any] = {
                    "request": merged,
                    "breakdown": None,   # a draft edit reverts to draft
                    "status": "draft",
                }
                name = u.get("name")
                if name is not None and name.strip():
                    set_fields["name"] = name.strip()
                # valueModel three-way, resolved to the STORED shape here since
                # bulk_set writes verbatim: "" clears (-> None), a value sets it,
                # absent leaves alone.
                value_model = u.get("valueModel")
                if value_model is not None:
                    set_fields["valueModel"] = value_model or None
                mapping_confirmed = u.get("mappingConfirmed")
                if mapping_confirmed is not None:
                    set_fields["mappingConfirmed"] = bool(mapping_confirmed)
                set_ops.append((component_id, set_fields))

            if set_ops:
                touched = await self._components.bulk_set(set_ops)
                updated_out = [
                    Component.model_validate(c).model_dump(by_alias=True)
                    for c in await self._components.get_many(touched)
                ]

        return {
            "created": created_out,
            "updated": updated_out,
            "errors": errors,
        }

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

    async def record_gerber_import(
        self,
        *,
        document_id: str,
        filename: str,
        sha256: str,
        statistics: Optional[dict[str, Any]] = None,
        skipped: Optional[list[dict[str, Any]]] = None,
        warnings: Optional[list[str]] = None,
        created_component_ids: Optional[list[str]] = None,
    ) -> Optional[GerberImport]:
        """Persist the Gerber a set of component rows came from -- the Gerber-
        upload counterpart to record_bom_import above. Same reasoning throughout
        (not repeated here): called AFTER the rows are created so
        created_component_ids is complete; returns None if the parent document
        does not exist; duplicate detection (by sha256, scoped to this document)
        records `duplicate_of` rather than blocking; projectId is inherited from
        the parent document, never client-supplied.

        Like BomImport there is no file body stored -- only a byte-level sha256
        fingerprint -- and, unlike BomImport, no column mapping (a Gerber's
        component attributes are self-describing). See models/gerber_import.py.
        """
        parent = await self._docs.get(document_id)
        if parent is None:
            return None
        project_id = parent["projectId"]

        prior = await self._gerber_imports.find_by_hash(document_id, sha256)

        created = await self._gerber_imports.create(
            document_id=document_id,
            project_id=project_id,
            filename=filename,
            sha256=sha256,
            statistics=statistics,
            skipped=skipped,
            warnings=warnings,
            created_component_ids=created_component_ids,
            duplicate_of=prior["id"] if prior else None,
        )
        return GerberImport.model_validate(created)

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
            added_modes=source.get("addedModes") or [],
            # Feature 10 (D10): a reused row keeps the source's operating
            # point (golden AND user fields) exactly like partData above --
            # it was measured/entered against the same computed breakdown
            # this copy re-persists verbatim.
            operating_point=source.get("operatingPoint") or {},
            # Feature batch 13-17: the overlays travel with the breakdown they
            # were applied to.
            mode_overrides=source.get("modeOverrides") or [],
            rate_overrides=source.get("rateOverrides") or {"factors": {}},
            source_scope=source.get("sourceScope"),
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

        MERGE SEMANTICS. Only COMPUTED source rows import (a source draft has
        nothing computed to reuse). Components are MERGED by RefDes exactly like
        the netlist/BOM importers (see merge_components): a source RefDes not in
        the target is CREATED; one already present is UPDATED only if its value
        changed (old data replaced), else left alone; a target row absent from
        the source is reported in `notInFile`. Effects/measures are UNIONED into
        the target with fresh ids and source='imported', deduped case-
        insensitively by title/name so a measure already present is not doubled."""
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

        created_components: list[dict[str, Any]] = []
        updated_components: list[dict[str, Any]] = []
        merge_unchanged = 0
        computed_cleared = 0
        not_in_file: list[str] = []
        if include_components:
            # Build merge items from the source's COMPUTED rows. When the norms
            # match, each carries its source breakdown and stays computed
            # (verbatim reuse -- merge_components stamps the target's context,
            # which is a no-op since the norms are equal); otherwise it comes in
            # as a draft to recompute under the target's norms, keeping only the
            # classification hints from the source request.
            incoming = []
            for row in await self._components.list_by_document(source_id):
                if row.get("status") != "computed":
                    continue
                incoming.append({
                    "name": row.get("name"),
                    "value": row.get("valueModel"),
                    "request": dict(row.get("request") or {}),
                    "quantity": int(row.get("quantity") or 1),
                    "manufacturer": row.get("manufacturer"),
                    "mpn": row.get("mpn"),
                    "mapping_confirmed": bool(row.get("mappingConfirmed", False)),
                    "breakdown": row.get("breakdown") if norm_compatible else None,
                    "status": "computed" if norm_compatible else "draft",
                    # Feature 8: a reused row keeps whatever part data (rule/
                    # AI/user) the source found -- merge_components refreshes
                    # it the same way a re-import does (D10). list_by_document
                    # always returns partData as a dict ({} when the row never
                    # had any), so normalise to None: merge_components' same-
                    # value path treats "no incoming part data" as "nothing to
                    # refresh" only when this is None, else it would blank out
                    # an unchanged target row's own partData with {}.
                    "part_data": row.get("partData") or None,
                    # Feature batch 13-17 (F13 D6, F16 O6, F15 D15-1): the
                    # user's mode overlay (legacy addedModes folded in), rate
                    # overrides and source scope are copied verbatim.
                    "mode_overrides": effective_overrides(row),
                    "rate_overrides": row.get("rateOverrides") or {"factors": {}},
                    "source_scope": row.get("sourceScope"),
                })
            # target exists (checked above), so merge never returns None here.
            merged = await self.merge_components(
                document_id=target_id, incoming=incoming)
            created_components = merged["created"]
            updated_components = merged["updated"]
            merge_unchanged = merged["unchanged"]
            computed_cleared = merged["computedCleared"]
            not_in_file = merged["notInFile"]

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
            "createdComponents": created_components,   # API-shaped dicts
            "updatedComponents": updated_components,
            "unchanged": merge_unchanged,
            "computedCleared": computed_cleared,
            "notInFile": not_in_file,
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
        part_data: Optional[dict[str, Optional[dict[str, Any]]]] = None,
        operating_point: Optional[dict[str, Optional[dict[str, Any]]]] = None,
        rate_overrides: Optional[dict[str, Any]] = None,
        user_id: str = "",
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

        `rate_overrides` (feature batch 13-17, F16 / C3) is a key-level patch of
        the envelope's `rateOverrides` (see apply_rate_patch), orthogonal to the
        three modes like part_data. Setting a value is accepted on IC rows only
        (D16-1, ValueError -> 422 naming the row); a reset is always accepted.
        On a computed row with no `request` in the same PATCH, the stored request
        is recomputed with the new overrides, so the stored lambda follows them.

        Every recompute, and every rate-override patch, re-syncs the
        component's FMEDA rows in place (C6).
        """
        # Resolve the existing row and its parent document once. `existing` is
        # needed by the draft-edit path to merge into, and `parent` by both write
        # paths to stamp document context, so bind both up front.
        existing = None
        parent = None
        if (request is not None or draft_request is not None or rate_overrides is not None
                or part_data is not None or operating_point is not None):
            existing = await self._components.get(component_id)
            if existing is not None and (request is not None or draft_request is not None
                                         or rate_overrides is not None):
                parent = await self._docs.get(existing["documentId"])

        # rateOverrides (F16): merged here, validated against the request the
        # row will have AFTER this PATCH (in each branch below), written by the
        # repo verbatim.
        merged_ro = None
        if rate_overrides is not None:
            if existing is None:
                return None
            merged_ro = apply_rate_patch(existing.get("rateOverrides"), rate_overrides,
                                         user_id=user_id)
        check_ro = rate_overrides is not None and _patch_sets_a_value(rate_overrides)
        envelope = dict(existing or {})
        if merged_ro is not None:
            envelope["rateOverrides"] = merged_ro
        row_name = str((existing or {}).get("name") or component_id)
        sync_reason: Optional[str] = "rate_override" if rate_overrides is not None else None

        # partData (feature 8, D4) is orthogonal to the three modes below, like
        # value_model: a field-level merge in which the user's value becomes
        # source "user". Merged here; the repo writes the result verbatim.
        merged_part_data = None
        if part_data is not None:
            if existing is None:
                return None
            merged_part_data = apply_user_patch(existing.get("partData"), part_data)

        # operatingPoint (feature 10, D10) is likewise orthogonal to the three
        # modes below: a field-level patch of the stored envelope, where every
        # field set becomes source "user" -- the ambient/R_th/θ_br, and a
        # golden uOp/iOp/pOp the user corrected. apply_op_patch raises
        # ValueError on an unknown key, a malformed field or an out-of-range
        # value, which the route maps to 422 (the same posture as an engine
        # rejection). Source "golden" is written only by the backfill service,
        # via merge_golden.
        merged_op_point = None
        if operating_point is not None:
            if existing is None:
                return None
            merged_op_point = apply_op_patch(existing.get("operatingPoint"), operating_point)

        if request is not None:
            # Finalize / recompute path. REPLACE is correct here: `request` is a
            # complete, validated FailureRateRequest, so merging could only let a
            # stale key survive into a computed row.
            #
            # Feature 9, D6a: _prepare_request fills a missing mode-only
            # discriminator from the row's stored part data before computing,
            # so a BOM's ceramic class / package type / material / rated
            # voltage is used even though only the Acceleration form used to
            # read it.
            request = self._prepare_request(request, parent, (existing or {}).get("partData"))
            if check_ro:
                self._check_rate_overrides(row_name, request.model_dump(mode="json"),
                                           parent, merged_ro)
            # Compute FIRST; a rejection aborts the whole update. The envelope's
            # mode overlay (F13 D6, which replaced feature 9's addedModes merge)
            # and rate overrides are applied inside _compute, so a recompute
            # never drops either.
            stored_request, bd = self._compute(request, envelope, parent)
            updated = await self._components.update(
                component_id,
                name=name,
                order=order,
                request=stored_request,
                breakdown=bd,
                status="computed",
                value_model=value_model,
                mapping_confirmed=mapping_confirmed,
                part_data=merged_part_data,
                operating_point=merged_op_point,
                rate_overrides=merged_ro,
            )
            sync_reason = "recompute"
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
            if check_ro:
                self._check_rate_overrides(row_name, merged, parent, merged_ro)
            updated = await self._components.update(
                component_id,
                name=name,
                order=order,
                request=merged,
                breakdown=None,   # explicit clear (sentinel-aware repo)
                status="draft",
                value_model=value_model,
                mapping_confirmed=mapping_confirmed,
                part_data=merged_part_data,
                operating_point=merged_op_point,
                rate_overrides=merged_ro,
            )
        elif (merged_ro is not None and existing is not None
              and existing.get("status") == "computed" and existing.get("breakdown")):
            # A rate-override patch on its own, on a computed row: recompute the
            # STORED request with the new overrides, so the stored lambda (and
            # the mode split, the plan and the FMEDA rows after it) follows them
            # without the user having to re-save the Acceleration step.
            stored_req = dict(existing.get("request") or {})
            if check_ro:
                self._check_rate_overrides(row_name, stored_req, parent, merged_ro)
            request = self._prepare_request(
                FailureRateRequest.model_validate(stored_req), parent, existing.get("partData"))
            stored_request, bd = self._compute(request, envelope, parent)
            updated = await self._components.update(
                component_id,
                name=name,
                order=order,
                request=stored_request,
                breakdown=bd,
                value_model=value_model,
                mapping_confirmed=mapping_confirmed,
                part_data=merged_part_data,
                operating_point=merged_op_point,
                rate_overrides=merged_ro,
            )
        else:
            # Metadata-only update: leave breakdown/status/request untouched.
            # A rate-override patch on a draft is only stored; it applies when
            # the row is computed.
            if check_ro and existing is not None:
                self._check_rate_overrides(row_name, dict(existing.get("request") or {}),
                                           parent, merged_ro)
            updated = await self._components.update(
                component_id,
                name=name,
                order=order,
                value_model=value_model,
                mapping_confirmed=mapping_confirmed,
                part_data=merged_part_data,
                operating_point=merged_op_point,
                rate_overrides=merged_ro,
            )

        if updated and sync_reason is not None:
            await fmeda_sync.sync_component_rows(
                self._db, str(updated["documentId"]), component_id, reason=sync_reason)
        return Component.model_validate(updated) if updated else None

    # -- failure-mode overlay, source scope (feature batch 13-17) -------------

    async def set_mode_overrides(self, component_id: str,
                                 overrides: list[dict]) -> Optional[dict]:
        """Replace a component's mode overrides (F13 D12, contract C3).

        Validates the list (mode_overrides.normalise_overrides, plus unique
        labels over the resulting effective modes), stores it as
        `modeOverrides` and empties the legacy `addedModes` (its entries are
        part of `overrides` already when the caller started from the modes
        view; this is the read-time migration of D13 made permanent).

        A computed row's stored breakdown is re-split: the STORED lambda_op is
        split by the current standard split with the new overlay applied. No
        operating recompute, so nothing about lambda can change here.

        Returns the stored component dict (repo shape), or None when the
        component does not exist. Raises ValueError (-> 422) on a bad list.
        Does NOT sync the FMEDA sheet: the caller does, so the FMEDA "Add
        failure mode" endpoint can run its own row flow instead.
        """
        comp = await self._components.get(component_id)
        if comp is None:
            return None
        parent = await self._docs.get(comp["documentId"]) or {}
        normalised = normalise_overrides(overrides)
        environment, modes_norm = parent.get("environment"), parent.get("modesNorm", "Custom")
        request = comp.get("request") or {}
        if comp.get("status") == "computed" and comp.get("breakdown"):
            fm, _src = effective_failure_mode(request, comp.get("partData"))
            breakdown = _MODES.resplit(
                comp["breakdown"], fm, environment=environment, modes_norm=modes_norm,
                component=component_triple(request), overrides=normalised)
            check_labels_unique(breakdown["modes"])
            return await self._components.update(
                component_id, breakdown=breakdown, mode_overrides=normalised, added_modes=[])
        view = _MODES.view({**comp, "modeOverrides": normalised, "addedModes": []},
                           environment=environment, modes_norm=modes_norm)
        check_labels_unique([{"mode": m.mode, "label": m.label}
                             for m in view.modes if not m.removed])
        return await self._components.update(
            component_id, mode_overrides=normalised, added_modes=[])

    async def apply_modes_to_type(self, document_id: str,
                                  component_id: str) -> Optional[dict[str, Any]]:
        """Copy one component's mode overrides to every other component of the
        same type in its document (F13 D1): the same IEC 61709 triple, or, for
        a source, the same source kind.

        Each target goes through set_mode_overrides, so it is validated and
        re-split exactly like a single PUT; a target that fails validation is
        reported in `skipped` with the reason and the rest still apply. Returns
        None when the component is not in this document. Raises ValueError
        when the component has no type to match on.
        """
        src = await self._components.get(component_id)
        if src is None or str(src.get("documentId")) != str(document_id):
            return None
        request = src.get("request") or {}
        triple = component_triple(request)
        kind = request.get("source_kind")
        if triple is None and not kind:
            raise ValueError(f"{src.get('name') or component_id} has no component type, "
                             "so there are no parts of the same type to apply to")
        overrides = effective_overrides(src)
        updated: list[str] = []
        skipped: list[dict[str, str]] = []
        for c in await self._components.list_by_document(document_id):
            if c["id"] == component_id:
                continue
            r = c.get("request") or {}
            same = (r.get("source_kind") == kind if kind
                    else not r.get("source_kind") and component_triple(r) == triple)
            if not same:
                continue
            try:
                await self.set_mode_overrides(c["id"], overrides)
            except ValueError as exc:
                skipped.append({"componentId": c["id"], "reason": str(exc)})
                continue
            updated.append(c["id"])
        return {"updated": updated, "skipped": skipped}

    async def set_source_scope(self, component_id: str, scope: str) -> Optional[dict]:
        """Set a source row's scope (F15 D15-1): "item" (part of the item, its
        lambda counts) or "external" (simulated, lambda 0, outside every
        metric). The stored breakdown is unchanged: the planner and the FMEDA
        sheet read the scope. None when the component does not exist; ValueError
        (-> 422) when it is not a V/I source row."""
        comp = await self._components.get(component_id)
        if comp is None:
            return None
        if not (comp.get("request") or {}).get("source_kind"):
            raise ValueError(f"{comp.get('name') or component_id} is not a voltage or "
                             "current source row; only a source has a scope")
        return await self._components.update(component_id, source_scope=scope)

    # -- delete ---------------------------------------------------------------

    async def delete_component(self, component_id: str) -> bool:
        return await self._components.delete(component_id)