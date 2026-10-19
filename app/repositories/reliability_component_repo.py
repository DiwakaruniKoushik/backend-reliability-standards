# app/repositories/reliability_component_repo.py
"""
Mongo CRUD for the `reliability_components` collection -- the BOM rows inside a
Reliability Standards document. Pure persistence: no engine, no Pydantic, no
HTTP. Stores/returns plain dicts already API-shaped (camelCase envelope keys,
string `id`, ISO timestamps). The embedded `request` and `breakdown` are stored
verbatim as the sub-dicts the service hands in (snake_case engine contract);
this repo treats them as opaque blobs -- it never introspects them.

STORAGE SHAPE
    {
      _id:        ObjectId,        # exposed as str `id`
      documentId: str,            # parent document id (string form)
      projectId:  str,            # trusted from path (access checked upstream)
      name:       str,
      valueModel: str | None,     # optional value (R/C/L) or model (IC/diode)
      mappingConfirmed: bool,     # human confirmed the base-norm -> 61709 mapping
      quantity:   int,            # BOM display/aggregation multiplier, >=1
      manufacturer: str | None,   # BOM passthrough traceability metadata
      mpn:        str | None,     # BOM passthrough traceability metadata
      order:      int,            # BOM display order
      request:    dict,           # FailureRateRequest.model_dump() (snake_case)
      breakdown:  dict,           # FailureRateBreakdown.model_dump() (snake_case)
      partData / addedModes / operatingPoint,       # features 8, 9, 10
      modeOverrides: list,        # failure-mode overlay (batch 13-17, C2)
      rateOverrides: dict,        # {lambdaRef?, lambdaOp?, factors} (C2)
      sourceScope: str | None,    # "item" | "external" on a source row (C2)
      createdAt:  datetime,       # returned as .isoformat()
      updatedAt:  datetime,
    }
    request/breakdown are VALUES (nested docs), not keys, so the dot-in-key
    ObjectId-splitting trap does not apply. Component identity is a Mongo
    ObjectId; documentId is the string id of the parent.

    quantity/manufacturer/mpn are populated by the BOM importer
    (app/services/bom_parser.py) but are ordinary optional envelope fields like
    valueModel -- never engine input, never touched by request/breakdown.

THREE-WAY OPTIONAL FIELDS ON UPDATE
    A partial update has to express three intents, not two: SET a value, CLEAR a
    value, and LEAVE IT ALONE. Collapsing clear and leave-alone into a single
    `None` makes a field unclearable.
      breakdown  : sentinel `_UNSET` = leave alone; None = clear.
      valueModel : "" = clear (stored as None); None = leave alone.
                   The blank -> None conversion happens HERE, at the write
                   boundary, and deliberately not in the request model: doing it
                   during validation destroyed the distinction before any layer
                   could act on it, so clearing a Value/Model silently did
                   nothing and the old text came back on the next read. The
                   STORED shape is unchanged either way -- an empty string is
                   never persisted.
      manufacturer / mpn : same three-way convention as valueModel ("" clears,
                   None leaves alone), for the same reason.
      name       : cannot be cleared (it is required), so None = leave alone.
      order      : has no empty state, so None = leave alone.
      quantity   : has no empty state either (a row is always >=1 physical
                   part), so None = leave alone; any other value sets it,
                   floored at 1.
      mappingConfirmed : already three-way safe, because False is not None.

CASCADE
    delete_by_document() lets the SERVICE purge all rows when a document is
    deleted. This repo still owns exactly one collection; the service (which
    owns both repos) sequences the cascade.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from bson import ObjectId
from bson.errors import InvalidId
from motor.motor_asyncio import AsyncIOMotorDatabase
from pymongo import UpdateOne

COLLECTION = "reliability_components"


class ReliabilityComponentRepo:
    def __init__(self, db: AsyncIOMotorDatabase):
        self._db = db
        self._col = db[COLLECTION]

    # -- helpers --------------------------------------------------------------

    @staticmethod
    def _oid(component_id: str) -> Optional[ObjectId]:
        """Parse a string id into an ObjectId, or None if malformed (callers
        map None -> 404, matching the document repo's convention)."""
        try:
            return ObjectId(component_id)
        except (InvalidId, TypeError):
            return None

    @staticmethod
    def _to_api(doc: dict[str, Any]) -> dict[str, Any]:
        """Mongo document -> API-shaped dict (string id, ISO timestamps).
        request/breakdown pass through untouched (opaque snake_case blobs).

        `status` and a nullable `breakdown` support the draft workflow:
          - status defaults for rows written before the draft change: if a
            breakdown is present the row is `computed`, else `draft`.
          - breakdown is None for a draft (no recompute-on-read invention).

        valueModel is optional and back-compatible: rows written before the
        field existed have no `valueModel` key -> returned as None."""
        def _iso(v: Any) -> Any:
            return v.isoformat() if isinstance(v, datetime) else v

        breakdown = doc.get("breakdown")
        stored_status = doc.get("status")
        if stored_status is None:
            # Back-compat: infer from presence of a breakdown.
            stored_status = "computed" if breakdown else "draft"

        return {
            "id": str(doc["_id"]),
            "documentId": doc.get("documentId", ""),
            "projectId": doc.get("projectId", ""),
            "name": doc.get("name", ""),
            "valueModel": doc.get("valueModel"),  # may be None (optional/legacy)
            # Defaults FALSE for rows written before this field existed: an absent
            # confirmation means "not reviewed", never "approved". Silence must not
            # read as sign-off in a safety artifact.
            "mappingConfirmed": bool(doc.get("mappingConfirmed", False)),
            # BOM display/aggregation metadata (see reliability_component.py's
            # docstring). quantity defaults to 1 -- a row predating this field is
            # exactly one physical part, same as any manual/netlist row.
            "quantity": int(doc.get("quantity") or 1),
            "manufacturer": doc.get("manufacturer"),
            "mpn": doc.get("mpn"),
            "order": doc.get("order", 0),
            "status": stored_status,
            "request": doc.get("request", {}),
            "breakdown": breakdown,  # may be None (draft)
            # BOM prefill part data (feature 8); {} for rows that never had any.
            "partData": doc.get("partData") or {},
            # User-added failure modes (feature 9, D7); [] for rows that never had any.
            "addedModes": doc.get("addedModes") or [],
            # Operating-point envelope (feature 10, D10); {} for rows never
            # backfilled or edited.
            "operatingPoint": doc.get("operatingPoint") or {},
            # Feature batch 13-17 envelope overlays (C2): the user's failure-mode
            # overrides, rate overrides and a source row's scope. Defaults for
            # rows written before the batch.
            "modeOverrides": doc.get("modeOverrides") or [],
            "rateOverrides": doc.get("rateOverrides") or {"factors": {}},
            "sourceScope": doc.get("sourceScope"),
            "createdAt": _iso(doc.get("createdAt")),
            "updatedAt": _iso(doc.get("updatedAt")),
        }

    # -- create ---------------------------------------------------------------

    async def next_order(self, document_id: str) -> int:
        """The next BOM slot for a document: max(order)+1, or 0 if empty.
        Used when a create omits an explicit order."""
        cursor = self._col.find(
            {"documentId": document_id}, {"order": 1}
        ).sort("order", -1).limit(1)
        rows = await cursor.to_list(length=1)
        if not rows:
            return 0
        return int(rows[0].get("order", 0)) + 1

    async def create(
        self,
        *,
        document_id: str,
        project_id: str,
        name: str,
        order: int,
        request: dict[str, Any],
        breakdown: Optional[dict[str, Any]] = None,
        status: str = "computed",
        value_model: Optional[str] = None,
        mapping_confirmed: bool = False,
        quantity: int = 1,
        manufacturer: Optional[str] = None,
        mpn: Optional[str] = None,
        part_data: Optional[dict[str, Any]] = None,
        added_modes: Optional[list[dict[str, Any]]] = None,
        operating_point: Optional[dict[str, Any]] = None,
        mode_overrides: Optional[list[dict[str, Any]]] = None,
        rate_overrides: Optional[dict[str, Any]] = None,
        source_scope: Optional[str] = None,
    ) -> dict[str, Any]:
        """Insert a component row. request/breakdown are stored verbatim.
        A draft passes breakdown=None, status='draft'; a computed row passes the
        engine result and status='computed'. value_model is optional envelope
        metadata (stored camelCase as valueModel).

        A blank value_model is normalised to None: there is nothing to clear on a
        create, so "" and absent mean the same thing, and an empty string must
        never reach storage.

        quantity/manufacturer/mpn are the same kind of optional envelope
        metadata as value_model (display/aggregation only, never engine input).
        quantity is normalised to at least 1 -- a component row always
        represents at least one physical part; manufacturer/mpn blank ->
        None, same reasoning as value_model.

        added_modes carries over the user-added failure modes (feature 9, D7)
        when a row is copied (reuse); a fresh row has none, so absent -> [].
        mode_overrides / rate_overrides / source_scope (feature batch 13-17,
        C2) likewise carry over on a copy and default to empty."""
        now = datetime.now(timezone.utc)
        to_insert = {
            "documentId": document_id,
            "projectId": project_id,
            "name": name,
            "valueModel": (value_model or None),
            "mappingConfirmed": bool(mapping_confirmed),
            "quantity": int(quantity) if quantity and int(quantity) > 0 else 1,
            "manufacturer": (manufacturer or None),
            "mpn": (mpn or None),
            "order": order,
            "status": status,
            "request": request,
            "breakdown": breakdown,
            "partData": part_data or {},
            "addedModes": added_modes or [],
            "operatingPoint": operating_point or {},
            "modeOverrides": mode_overrides or [],
            "rateOverrides": rate_overrides or {"factors": {}},
            "sourceScope": source_scope,
            "createdAt": now,
            "updatedAt": now,
        }
        result = await self._col.insert_one(to_insert)
        to_insert["_id"] = result.inserted_id
        return self._to_api(to_insert)

    async def create_many(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Bulk-insert many component rows in ONE round-trip (insert_many).

        Each entry in `rows` carries the same snake_case kwargs `create()` takes
        (document_id, project_id, name, order, request, ...); this builds the
        stored documents with a shared `createdAt`/`updatedAt` and inserts them
        together. Returns the API-shaped dicts in the SAME ORDER as `rows`, each
        carrying its freshly-assigned id -- so a caller that reserved an `order`
        per row can zip the results straight back onto whatever it is tracking
        (e.g. a BOM payload, or a grid's localKey).

        This is the batch counterpart to create(): the importer and the grid's
        batch-save both create dozens-to-hundreds of drafts at once, and doing
        that as N separate insert_one round-trips against a remote database was
        the dominant source of import/save lag. Empty input -> [] (no DB call).
        """
        if not rows:
            return []
        now = datetime.now(timezone.utc)
        to_insert: list[dict[str, Any]] = []
        for d in rows:
            qty = d.get("quantity", 1)
            to_insert.append({
                "documentId": d["document_id"],
                "projectId": d["project_id"],
                "name": d["name"],
                "valueModel": (d.get("value_model") or None),
                "mappingConfirmed": bool(d.get("mapping_confirmed", False)),
                "quantity": int(qty) if qty and int(qty) > 0 else 1,
                "manufacturer": (d.get("manufacturer") or None),
                "mpn": (d.get("mpn") or None),
                "order": d["order"],
                "status": d.get("status", "draft"),
                "request": d.get("request") or {},
                "breakdown": d.get("breakdown"),
                "partData": d.get("part_data") or {},
                "addedModes": d.get("added_modes") or [],
                "operatingPoint": d.get("operating_point") or {},
                "modeOverrides": d.get("mode_overrides") or [],
                "rateOverrides": d.get("rate_overrides") or {"factors": {}},
                "sourceScope": d.get("source_scope"),
                "createdAt": now,
                "updatedAt": now,
            })
        result = await self._col.insert_many(to_insert)
        for doc, oid in zip(to_insert, result.inserted_ids):
            doc["_id"] = oid
        return [self._to_api(d) for d in to_insert]

    # -- read -----------------------------------------------------------------

    async def list_by_document(self, document_id: str) -> list[dict[str, Any]]:
        """All rows for a document, in BOM order (ascending `order`)."""
        cursor = self._col.find({"documentId": document_id}).sort("order", 1)
        docs = await cursor.to_list(length=None)
        return [self._to_api(d) for d in docs]

    async def get(self, component_id: str) -> Optional[dict[str, Any]]:
        oid = self._oid(component_id)
        if oid is None:
            return None
        doc = await self._col.find_one({"_id": oid})
        return self._to_api(doc) if doc else None

    async def get_many(self, component_ids: list[str]) -> list[dict[str, Any]]:
        """Fetch many rows by id in ONE query ($in). Malformed ids are dropped
        (they cannot match anything); a missing id simply has no result. Order
        is NOT guaranteed to match the input -- callers that need to correlate
        results should key by the returned `id`. Empty/all-malformed -> []
        (no DB call). The batch-save path uses this to read the rows it is about
        to merge into, instead of one get() per row."""
        oids = [oid for oid in (self._oid(i) for i in component_ids) if oid is not None]
        if not oids:
            return []
        cursor = self._col.find({"_id": {"$in": oids}})
        docs = await cursor.to_list(length=None)
        return [self._to_api(d) for d in docs]

    # -- update ---------------------------------------------------------------

    # Sentinel so callers can explicitly clear the breakdown (set it to None),
    # distinct from "don't touch it" (the default). Needed when a computed row
    # is edited back to a draft.
    _UNSET = object()

    async def update(
        self,
        component_id: str,
        *,
        name: Optional[str] = None,
        order: Optional[int] = None,
        request: Optional[dict[str, Any]] = None,
        breakdown: Any = _UNSET,
        status: Optional[str] = None,
        value_model: Optional[str] = None,
        mapping_confirmed: Optional[bool] = None,
        quantity: Optional[int] = None,
        manufacturer: Optional[str] = None,
        mpn: Optional[str] = None,
        part_data: Optional[dict[str, Any]] = None,
        added_modes: Optional[list[dict[str, Any]]] = None,
        operating_point: Optional[dict[str, Any]] = None,
        mode_overrides: Optional[list[dict[str, Any]]] = None,
        rate_overrides: Optional[dict[str, Any]] = None,
        source_scope: Optional[str] = None,
    ) -> Optional[dict[str, Any]]:
        """Partial update. When the service recomputes (request changed), it
        passes BOTH request and the fresh breakdown (and status='computed') so
        they stay consistent. When a draft's partial input is edited, the
        service passes request + breakdown=None + status='draft'. Pass breakdown
        explicitly (including None) to change it; omit it to leave it untouched.
        Bumps updatedAt. Returns the updated API dict, or None if id is
        malformed / missing.

        value_model / manufacturer / mpn are THREE-WAY (see the module
        docstring):
            "some text" -> set it
            ""          -> CLEAR it (written as None)
            None        -> leave whatever is stored alone
        The empty-string case is what makes these fields clearable at all. It
        used to be normalised to None during request validation, so "the user
        emptied the field" and "the caller is not touching this field" arrived
        here identical and the clear was silently dropped.

        quantity has no empty state (a row is always at least one physical
        part), so it follows order's simpler convention: None = leave alone,
        any other value sets it (floored at 1).

        added_modes (feature 9, D7): None = leave alone; any other value
        (including []) REPLACES the stored list -- the service always hands
        down the full merged/updated list, never a delta.

        mode_overrides / rate_overrides (feature batch 13-17): the same, None =
        leave alone, any other value replaces the stored value whole.
        source_scope: None = leave alone ("item" / "external" set it; nothing
        clears it, a null scope only exists on rows never toggled)."""
        oid = self._oid(component_id)
        if oid is None:
            return None

        set_fields: dict[str, Any] = {"updatedAt": datetime.now(timezone.utc)}
        if name is not None:
            set_fields["name"] = name
        # None = leave untouched. "" = clear, stored as None so an empty string is
        # never persisted (readers only ever see a value or null).
        if value_model is not None:
            set_fields["valueModel"] = value_model or None
        # None = leave untouched; False is a REAL value here (un-confirming a
        # mapping after an override), so this cannot use a truthiness test.
        if mapping_confirmed is not None:
            set_fields["mappingConfirmed"] = bool(mapping_confirmed)
        if quantity is not None:
            set_fields["quantity"] = int(quantity) if int(quantity) > 0 else 1
        if manufacturer is not None:
            set_fields["manufacturer"] = manufacturer or None
        if mpn is not None:
            set_fields["mpn"] = mpn or None
        if order is not None:
            set_fields["order"] = order
        if request is not None:
            set_fields["request"] = request
        if status is not None:
            set_fields["status"] = status
        if breakdown is not self._UNSET:
            set_fields["breakdown"] = breakdown  # may be None (draft)
        # The service has already merged the patch; this writes the result.
        if part_data is not None:
            set_fields["partData"] = part_data
        if added_modes is not None:
            set_fields["addedModes"] = added_modes
        # The service has already applied the patch or merged the golden
        # fields (apply_op_patch / merge_golden); this writes the result
        # verbatim, exactly like partData above.
        if operating_point is not None:
            set_fields["operatingPoint"] = operating_point
        if mode_overrides is not None:
            set_fields["modeOverrides"] = mode_overrides
        if rate_overrides is not None:
            set_fields["rateOverrides"] = rate_overrides
        if source_scope is not None:
            set_fields["sourceScope"] = source_scope

        result = await self._col.update_one({"_id": oid}, {"$set": set_fields})
        if result.matched_count == 0:
            return None
        return await self.get(component_id)

    async def bulk_set(
        self, updates: list[tuple[str, dict[str, Any]]]
    ) -> list[str]:
        """Apply many `$set` updates in ONE round-trip (bulk_write / UpdateOne).

        `updates` is a list of (component_id, set_fields). Each set_fields is the
        ALREADY-RESOLVED patch to write verbatim -- unlike update(), this does NO
        three-way normalisation or merge; the SERVICE owns that (it has already
        merged draft_request and stamped document context) and hands down the
        final fields. `updatedAt` is stamped here so every touched row bumps
        together. Malformed ids are skipped. Returns the ids that were actually
        issued an operation (so the caller can re-read exactly those), NOT the
        ones that matched -- a bulk_write does not report per-op matches, and an
        id with no matching row simply yields no re-read result downstream.
        `ordered=False` so one bad op never blocks the rest. Empty -> [] (no DB
        call)."""
        if not updates:
            return []
        now = datetime.now(timezone.utc)
        ops: list[UpdateOne] = []
        issued: list[str] = []
        for component_id, set_fields in updates:
            oid = self._oid(component_id)
            if oid is None:
                continue
            fields = dict(set_fields)
            fields["updatedAt"] = now
            ops.append(UpdateOne({"_id": oid}, {"$set": fields}))
            issued.append(component_id)
        if ops:
            await self._col.bulk_write(ops, ordered=False)
        return issued

    # -- delete ---------------------------------------------------------------

    async def delete(self, component_id: str) -> bool:
        oid = self._oid(component_id)
        if oid is None:
            return False
        result = await self._col.delete_one({"_id": oid})
        return result.deleted_count > 0

    async def delete_by_document(self, document_id: str) -> int:
        """Purge all rows for a document (cascade from document delete).
        Returns the number of rows removed."""
        result = await self._col.delete_many({"documentId": document_id})
        return result.deleted_count