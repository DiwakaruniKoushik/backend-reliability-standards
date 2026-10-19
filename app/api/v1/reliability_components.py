# app/api/v1/reliability_components.py
"""
Reliability Standards COMPONENT routes (API v1).

Thin HTTP layer over ReliabilityComponentService. Every route requires a valid
Supabase token; project access is enforced upstream, so routes trust the ids in
the path (same posture as the document routes and HAZOP).

ENGINE-ON-WRITE + EXCEPTION MAPPING
    create / update-with-request compute via the engine before persisting. If
    the engine rejects the request, the SAME mapping as the /failure-rate
    endpoint applies (decision 1a -- nothing persists):
        TaxonomyMiss / MissingRequiredInput / ReferenceConditionMismatch -> 422
        UnsupportedNorm                                                   -> 501
    Pydantic body/enum/tagged-union errors are FastAPI's automatic 422.

NETLIST PROVENANCE
    A netlist import stores the SOURCE FILE (see models/netlist_import.py), not
    just the rows it produced. The hash is taken over the RAW BYTES before decode
    so it cannot vary with which decode path ran, and the record is written AFTER
    the component rows so it can carry their ids -- and so that a failure to
    record provenance can never cost an import that already succeeded.

PREFIX
    No internal prefix; main.py mounts at "/api/v1". Full paths:
        POST   /api/v1/reliability-standards/{document_id}/components
        POST   /api/v1/reliability-standards/{document_id}/components/draft
        POST   /api/v1/reliability-standards/{document_id}/components/parse-netlist
        POST   /api/v1/reliability-standards/{document_id}/components/import-bom
        POST   /api/v1/reliability-standards/{document_id}/components/import-gerber
        GET    /api/v1/reliability-standards/{document_id}/components
        GET    /api/v1/reliability-standards/{document_id}/netlist-imports
        GET    /api/v1/reliability-standards/{document_id}/netlist-imports/latest
        GET    /api/v1/netlist-imports/{import_id}
        GET    /api/v1/components/{component_id}
        PATCH  /api/v1/components/{component_id}
        DELETE /api/v1/components/{component_id}
    Mirrors HAZOP: create/list nest under the parent; get/update/delete key off
    the row id alone.

BOM IMPORT PROVENANCE (F1.2)
    import-bom mirrors parse-netlist's provenance posture exactly (see above),
    one level down: the upload is fingerprinted (sha256 of the raw bytes) and
    recorded as a BomImport AFTER the component rows exist, best-effort, so a
    provenance-write failure never turns a successful import into an error. The
    one behavioural difference from parse-netlist: a payload whose `name`
    (RefDes) already exists in the document -- including one created earlier in
    the SAME import -- is skipped rather than created, so a BOM import followed
    by a matching netlist import (or vice versa) never produces duplicate rows.
    See app/services/bom_parser.py and docs/planning/feature-01-bom-upload.md.

RESPONSES
    Return Component models directly; FastAPI serializes the envelope by alias
    (camelCase). The embedded request/breakdown carry no aliases, so they
    serialize snake_case. Missing/malformed component id -> 404.
"""

from __future__ import annotations

import hashlib
import json
import logging
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from pydantic import BaseModel, ConfigDict, Field

from app.deps import get_reliability_component_service, verify_supabase_token
from app.engine.exceptions import (
    MissingRequiredInput,
    ReferenceConditionMismatch,
    TaxonomyMiss,
    UnsupportedNorm,
)
from app.models.netlist_import import NetlistImport, NetlistImportListItem
from app.models.reliability_component import (
    Component,
    ComponentCreate,
    ComponentDraftCreate,
    ComponentUpdate,
)
from app.services.bom_enrichment.pipeline import enrich
from app.services.bom_enrichment.pipeline import skipped as prefill_skipped
from app.services.bom_parser import BomParseError, BomParser
from app.services.gerber_parser import GerberParseError, parse_gerber_content
from app.services.netlist_parser import NetlistParseError, parse_netlist_content
from app.services.reliability_component_service import ReliabilityComponentService
from app.services.simulators.registry import accepted_extensions

logger = logging.getLogger(__name__)

router = APIRouter(tags=["reliability-standards"])


def _map_engine_error(exc: Exception) -> HTTPException:
    """Engine domain exception -> HTTPException, identical to the /failure-rate
    endpoint's mapping."""
    if isinstance(exc, (TaxonomyMiss, MissingRequiredInput, ReferenceConditionMismatch)):
        return HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        )
    if isinstance(exc, UnsupportedNorm):
        return HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED, detail=str(exc)
        )
    raise exc  # unknown -> let it surface as 500


# -- create -------------------------------------------------------------------

@router.post(
    "/reliability-standards/{document_id}/components",
    response_model=Component,
    status_code=status.HTTP_201_CREATED,
)
async def create_component(
    document_id: str,
    body: ComponentCreate,
    user: Annotated[dict, Depends(verify_supabase_token)],
    svc: Annotated[ReliabilityComponentService, Depends(get_reliability_component_service)],
) -> Component:
    logger.info(
        f"🔵 [RELIABILITY-STD] POST /reliability-standards/{document_id}/components "
        f"- User: {user['email']}, Name: {body.name}"
    )
    # projectId is inherited from the parent document by the service (the
    # authoritative owner), not supplied by the client. A missing parent -> 404;
    # an engine rejection -> 422/501 (decision 1a: nothing persists).
    try:
        comp = await svc.create_component(
            document_id=document_id,
            name=body.name,
            request=body.request,
            order=body.order,
            value_model=body.value_model,
            mapping_confirmed=bool(body.mapping_confirmed),
        )
    except (TaxonomyMiss, MissingRequiredInput, ReferenceConditionMismatch, UnsupportedNorm) as exc:
        raise _map_engine_error(exc)
    if comp is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Document not found"
        )
    return comp


@router.post(
    "/reliability-standards/{document_id}/components/draft",
    response_model=Component,
    status_code=status.HTTP_201_CREATED,
)
async def create_draft_component(
    document_id: str,
    body: ComponentDraftCreate,
    user: Annotated[dict, Depends(verify_supabase_token)],
    svc: Annotated[ReliabilityComponentService, Depends(get_reliability_component_service)],
) -> Component:
    """Phase 1: persist a DRAFT component (partial input, no compute). No engine
    call, so no 422/501 path here -- only a missing parent -> 404. The row is
    finalized later via PATCH with a full request."""
    logger.info(
        f"🔵 [RELIABILITY-STD] POST /reliability-standards/{document_id}/components/draft "
        f"- User: {user['email']}, Name: {body.name}"
    )
    comp = await svc.create_draft_component(
        document_id=document_id,
        name=body.name,
        draft_request=body.request,
        order=body.order,
        value_model=body.value_model,
        mapping_confirmed=bool(body.mapping_confirmed),
    )
    if comp is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Document not found"
        )
    return comp


@router.post(
    "/reliability-standards/{document_id}/components/parse-netlist",
    status_code=status.HTTP_201_CREATED,
)
async def parse_netlist(
    document_id: str,
    file: Annotated[UploadFile, File(description="SPICE / LTSpice .net netlist")],
    user: Annotated[dict, Depends(verify_supabase_token)],
    svc: Annotated[ReliabilityComponentService, Depends(get_reliability_component_service)],
) -> dict:
    """Parse an uploaded SPICE/.net file and AUTO-CREATE a draft component for
    every physical component found (name + value/model + resolved type hints in
    draft_request, so Phase 1 shows the component type before the full triple is
    chosen).

    THE SOURCE FILE IS STORED. The netlist is persisted as its own record (see
    models/netlist_import.py) carrying the original text, a byte-level hash, the
    parser's skipped/warnings/statistics, and the ids of the rows it produced.
    Without it, nothing linked a BOM row back to the file that generated it, and
    the parser's account of WHY an element produced no row was discarded with the
    response.

    TWO HINTS, ALWAYS BOTH. Phase 1's cascade is in the vocabulary of the
    document's BASE norm, and the two vocabularies differ: base = Custom selects
    an IEC 61709 family, base = IEC 62380 selects a 62380 class. The parser
    resolves both axes, and both are stored regardless of this document's norms
    -- a document's norms are fixed at creation, so the unused hint is inert
    rather than stale, and neither this route nor the parser has to read document
    configuration to decide what to persist. Only the CLASS level is hinted:
    62380's technology/subtype split on ratings a netlist does not state.

    Independent sources (V/I) and unresolved elements are created too, with no
    family, so the user can classify or delete them. Behavioural/coupling
    elements (E/F/G/H/B/K) are reported in `skipped`, never created.

    Returns the created rows plus the parser's `skipped` list, `warnings`, any
    per-row create `errors`, and the id of the stored import (`netlistImportId`,
    with `duplicateOf` set when this exact file was already imported into this
    document). A malformed/empty netlist -> 422; a missing parent document -> 404
    (before any row persists). A single bad row does not abort the import -- it is
    collected into `errors` and the rest proceed."""
    logger.info(
        f"🔵 [RELIABILITY-STD] POST /reliability-standards/{document_id}"
        f"/components/parse-netlist - User: {user['email']}, File: {file.filename}"
    )

    filename = file.filename or "netlist.net"
    supported = accepted_extensions()
    if not filename.lower().endswith(supported):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                f"Unsupported netlist file type '{filename}'. Accepted "
                f"extensions: {', '.join(supported)}."
            ),
        )

    raw = await file.read()
    if not raw:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Uploaded file is empty.",
        )

    # Hash the RAW BYTES, before decoding. Hashing the decoded string instead
    # would make the same file hash differently depending on which decode path
    # ran below, which defeats the point of hashing it at all.
    content_sha256 = hashlib.sha256(raw).hexdigest()
    size_bytes = len(raw)

    # Record WHICH decode succeeded, not just the resulting text: if stored
    # content ever looks wrong, this is the first thing worth knowing.
    try:
        content = raw.decode("utf-8")
        encoding = "utf-8"
    except UnicodeDecodeError:
        content = raw.decode("latin-1")  # tolerate non-UTF-8 netlists
        encoding = "latin-1"

    try:
        parsed = await parse_netlist_content(content, filename)
    except NetlistParseError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=exc.message
        )

    # Build merge items and MERGE by RefDes rather than blindly appending.
    # Re-importing an updated netlist now updates the rows whose value changed
    # (and leaves the rest alone) instead of creating duplicate-named rows.
    incoming: list = []
    for comp in parsed["components"]:
        draft_request: dict = {}
        # IEC 61709 family hint -- read by Phase 1 when base = Custom.
        family = comp.get("family")
        if family:
            draft_request["parsed_family"] = family
        # IEC 62380 class hint -- read by Phase 1 when base is a data-book norm.
        # Independent of the family above: the parser validates each axis against
        # its own taxonomy, so a row may carry one hint, both, or neither.
        base_class = comp.get("base_class")
        if base_class:
            draft_request["parsed_base_class"] = base_class
        # Mark independent sources (V/I) so Phase 1/2 render the manual
        # lambda_op = lambda_ref * k path instead of the taxonomy form.
        spice_type = comp.get("spice_type")
        if spice_type == "voltage_source":
            draft_request["source_kind"] = "voltage"
        elif spice_type == "current_source":
            draft_request["source_kind"] = "current"
        # The raw netlist card name (e.g. Altium's doubled "RR1"), only when it
        # differs from the schematic `name` above. Fault injection matches
        # against the STORED netlist text, which still has the undoubled card
        # spelling -- so this is kept for that lookup rather than discarded
        # once the row shows the human-recognisable designator.
        card_name = comp.get("card_name")
        if card_name and card_name != comp["name"]:
            draft_request["netlist_card_name"] = card_name
        incoming.append({
            "name": comp["name"],
            "value": comp.get("value_model"),
            "request": draft_request,
            "status": "draft",
        })

    merged = await svc.merge_components(document_id=document_id, incoming=incoming)
    if merged is None:
        # Parent missing -> nothing was created.
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Document not found"
        )
    created = merged["created"]   # API-shaped dicts
    updated = merged["updated"]
    errors: list = []

    # Record the source file, AFTER the rows exist so their ids can be carried.
    #
    # Best-effort on purpose: the component rows ARE the artifact and the caller
    # has already succeeded in creating them, so a provenance write that fails
    # must not turn a successful import into an error. It is logged and surfaced
    # as a warning instead, and the rows stand.
    netlist_import_id = None
    duplicate_of = None
    response_warnings = list(parsed["warnings"])
    try:
        record = await svc.record_netlist_import(
            document_id=document_id,
            filename=filename,
            content=content,
            content_sha256=content_sha256,
            encoding=encoding,
            size_bytes=size_bytes,
            imported_by=user["email"],
            statistics=parsed["statistics"],
            skipped=parsed["skipped"],
            # The parser's own warnings are stored verbatim; the duplicate notice
            # below is added to the RESPONSE only, since the record already states
            # the same fact structurally via duplicateOf.
            warnings=parsed["warnings"],
            created_component_ids=[c["id"] for c in created] + [c["id"] for c in updated],
        )
    except Exception as e:
        logger.error("parse-netlist: failed to record netlist import: %s", e)
        response_warnings.append(
            "The component rows were created, but the source netlist could not "
            "be saved for traceability."
        )
    else:
        if record is not None:
            netlist_import_id = record.id
            duplicate_of = record.duplicate_of
            if duplicate_of:
                # Warn, never block: re-importing the same netlist after deleting
                # its rows is legitimate, so the user decides what to do.
                response_warnings.append(
                    "This netlist has already been imported into this document. "
                    "The rows above are in addition to any created previously."
                )

    return {
        "created": created,
        "updated": merged["updated"],
        "unchanged": merged["unchanged"],
        "computedCleared": merged["computedCleared"],
        "importedNames": merged["importedNames"],
        "notInFile": merged["notInFile"],
        "skipped": parsed["skipped"],
        "warnings": response_warnings,
        "errors": errors,
        "netlistImportId": netlist_import_id,
        "duplicateOf": duplicate_of,
        "statistics": {
            **parsed["statistics"],
            "created": len(created),
            "updated": len(updated),
            "unchanged": merged["unchanged"],
            "not_in_file": len(merged["notInFile"]),
            "computed_cleared": merged["computedCleared"],
            "create_errors": len(errors),
        },
    }


@router.post(
    "/reliability-standards/{document_id}/components/import-bom",
    status_code=status.HTTP_201_CREATED,
)
async def import_bom(
    document_id: str,
    file: Annotated[UploadFile, File(description="Bill of Materials (.xlsx/.csv)")],
    mapping: Annotated[
        str,
        Form(
            description="JSON-encoded column mapping confirmed by the guided-"
                        "import modal: {our field -> the file's own column "
                        "header}. See app/services/bom_parser.py:MAPPABLE_FIELDS."
        ),
    ],
    user: Annotated[dict, Depends(verify_supabase_token)],
    svc: Annotated[ReliabilityComponentService, Depends(get_reliability_component_service)],
) -> dict:
    """Parse an uploaded BOM (.xlsx/.csv) and AUTO-CREATE a draft component for
    every resulting row -- the BOM-upload counterpart to parse-netlist above.
    Same shape (multipart upload -> parse -> create drafts -> record
    provenance -> respond), same "one bad row does not abort the import"
    contract. See app/services/bom_parser.py for the parsing/expansion/
    classification rules and docs/planning/feature-01-bom-upload.md for the
    feature this implements.

    THE SOURCE FILE IS FINGERPRINTED, NOT STORED. Unlike a netlist import,
    BomImport keeps the confirmed column MAPPING and a byte-level sha256 of the
    upload, not the file body (see models/bom_import.py for why) -- so a
    re-upload of the same bytes into this document is still detected
    (`duplicateOf`), just without the round-trip a stored blob would allow.

    COEXISTENCE WITH THE NETLIST IMPORTER (Feature-1 rule). A parsed row whose
    `name` (RefDes) ALREADY EXISTS in this document is never created; it is
    reported in `skipped` with reason "already exists" instead. This check
    also covers rows created EARLIER IN THIS SAME IMPORT, so a BOM that lists
    the same designator twice (or a designator range that happens to collide
    with one already expanded) cannot create two rows either. This is what
    lets a workflow import a BOM first (parts + classification + metadata) and
    a matching netlist afterwards (topology for Phase-4 injection) -- or the
    reverse order -- without ever producing a duplicate row; see the planning
    doc's "Coexistence" section.

    Returns the created rows, the COMBINED `skipped` list (the parser's own --
    missing RefDes -- plus the existing-name skips above), `warnings`, any
    per-row create `errors`, the ids of created rows still needing manual
    classification review (`needsReview`), and the id of the stored BomImport
    (`bomImportId`, with `duplicateOf` set when this exact file was already
    imported into this document). An unparseable file or malformed `mapping`
    -> 422; a missing parent document -> 404. A single bad row does not abort
    the import -- it is collected into `errors` and the rest proceed.
    """
    logger.info(
        f"🔵 [RELIABILITY-STD] POST /reliability-standards/{document_id}"
        f"/components/import-bom - User: {user['email']}, File: {file.filename}"
    )

    raw = await file.read()
    if not raw:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Uploaded file is empty.",
        )

    # Hash the RAW BYTES, before any parse -- same reasoning as parse-netlist:
    # stable regardless of which internal read path (openpyxl vs csv) runs.
    content_sha256 = hashlib.sha256(raw).hexdigest()
    filename = file.filename or "bom.xlsx"

    try:
        mapping_dict = json.loads(mapping)
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"`mapping` is not valid JSON: {exc}",
        )
    if not isinstance(mapping_dict, dict):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="`mapping` must be a JSON object of {our_field: their_column}.",
        )

    # The document's base norm decides which leaves a row may become (feature 8).
    norms = await svc.get_document_norms(document_id)
    if norms is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Document not found"
        )

    try:
        # classify_with_llm=False: the prefill's own AI call picks the full
        # leaf, so the class-level classifier would be a second call (D1).
        result = await BomParser().parse(raw, filename, mapping_dict, classify_with_llm=False)
    except BomParseError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=exc.message
        )

    # BOM PREFILL (feature 8): rules, one batched AI call, the per-row merge.
    # An AI problem degrades to rules only inside enrich(); anything else the
    # prefill trips over costs the prefill, never the import (D11).
    try:
        enrichment = await enrich(result.components, base_norm=norms.get("baseNorm") or "Custom")
    except Exception as e:  # noqa: BLE001
        logger.exception("import-bom: BOM prefill failed: %s", e)
        enrichment = prefill_skipped(len(result.components), str(e))
    parsed = result.to_dict()

    incoming = []
    for payload, pre in zip(parsed["components"], enrichment.rows):
        request = dict(payload["request"])
        for key in pre.request_drop:
            request.pop(key, None)
        request.update(pre.request_set)
        incoming.append({
            "name": payload["name"],
            "value": payload.get("valueModel"),
            "request": request,
            "quantity": payload.get("quantity", 1),
            "manufacturer": payload.get("manufacturer"),
            "mpn": payload.get("mpn"),
            "mapping_confirmed": pre.mapping_confirmed,
            # None when the prefill failed: an unchanged row keeps its part data.
            "part_data": pre.part_data if enrichment.ok else None,
            "fill_unclassified": enrichment.ok,
            "status": "draft",
        })

    # MERGE the parsed rows into the document by RefDes (one insert_many for new
    # rows + one bulk_write for value-changed rows). A row already present is no
    # longer silently skipped: if its value changed it is UPDATED (old data
    # replaced, computed rows revert to draft), and if it is unchanged it is left
    # alone (its part data refreshed, the user's fields kept -- D10). See
    # ReliabilityComponentService.merge_components.
    merged = await svc.merge_components(document_id=document_id, incoming=incoming)
    if merged is None:
        # Parent missing -> nothing was created.
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Document not found"
        )
    created: list = merged["created"]   # API-shaped dicts
    updated: list = merged["updated"]
    # A draft insert/update has no per-row engine call to fail, so there is no
    # per-row error path here.
    errors: list = []
    # Only the parser's own skips now (e.g. missing RefDes); an existing RefDes
    # is merged, not skipped.
    skipped: list = list(parsed["skipped"])

    # Ids of the created OR updated rows still needing manual classification
    # review -- a convenience list so the frontend can badge them without
    # scanning every row's nested request.needs_review (bom_parser.py always
    # sets that key). Both are dicts now (API-shaped), so read `request` by key.
    needs_review = [
        c["id"] for c in (created + updated)
        if (c.get("request") or {}).get("needs_review")
    ]

    # statistics merges the parser's own counters with what actually happened at
    # merge time. `skipped` is OVERRIDDEN (not just added to) so it counts the
    # parser's own skips, and the merge counters (updated/unchanged/not_in_file/
    # computed_cleared) are added alongside.
    statistics = {
        **parsed["statistics"],
        "created": len(created),
        "updated": len(updated),
        "unchanged": merged["unchanged"],
        "not_in_file": len(merged["notInFile"]),
        "computed_cleared": merged["computedCleared"],
        "create_errors": len(errors),
        "skipped": len(skipped),
        # The prefill's count, not the parser's pre-prefill one (feature 8).
        "needs_review": enrichment.summary["needsReview"],
    }

    # Record the source file's fingerprint, AFTER the rows exist so their ids
    # can be carried. Best-effort on purpose, same posture as parse-netlist:
    # the component rows ARE the artifact and the caller has already succeeded
    # in creating them, so a provenance write that fails must not turn a
    # successful import into an error.
    bom_import_id = None
    duplicate_of = None
    response_warnings = list(parsed["warnings"]) + enrichment.warnings
    reasons_by_name = {c.name: pre.review_reasons for c, pre in zip(result.components, enrichment.rows)}
    review_reasons = {
        c["id"]: reasons_by_name[c["name"]]
        for c in (created + updated) if reasons_by_name.get(c["name"])
    }
    try:
        record = await svc.record_bom_import(
            document_id=document_id,
            filename=filename,
            sha256=content_sha256,
            mapping=mapping_dict,
            statistics=statistics,
            skipped=skipped,
            warnings=parsed["warnings"],
            created_component_ids=[c["id"] for c in created] + [c["id"] for c in updated],
        )
    except Exception as e:
        logger.error("import-bom: failed to record BOM import: %s", e)
        response_warnings.append(
            "The component rows were created, but the source BOM could not be "
            "saved for traceability."
        )
    else:
        if record is not None:
            bom_import_id = record.id
            duplicate_of = record.duplicate_of
            if duplicate_of:
                # Warn, never block -- re-importing the same BOM after
                # deleting its rows is legitimate, so the user decides.
                response_warnings.append(
                    "This BOM has already been imported into this document. "
                    "The rows above are in addition to any created previously."
                )

    return {
        "filename": filename,
        "created": created,
        "updated": updated,
        "unchanged": merged["unchanged"],
        "computedCleared": merged["computedCleared"],
        "importedNames": merged["importedNames"],
        "notInFile": merged["notInFile"],
        "skipped": skipped,
        "needsReview": needs_review,
        "errors": errors,
        "warnings": response_warnings,
        "bomImportId": bom_import_id,
        "duplicateOf": duplicate_of,
        "statistics": statistics,
        # Feature 8 (D12): what the prefill did, and why rows need review.
        "prefill": enrichment.summary,
        "reviewReasons": review_reasons,
    }


@router.post(
    "/reliability-standards/{document_id}/components/import-gerber",
    status_code=status.HTTP_201_CREATED,
)
async def import_gerber(
    document_id: str,
    file: Annotated[
        UploadFile,
        File(description="Gerber X2/X3 file with component (assembly) data, or "
                         "a .zip of Gerber files"),
    ],
    user: Annotated[dict, Depends(verify_supabase_token)],
    svc: Annotated[ReliabilityComponentService, Depends(get_reliability_component_service)],
) -> dict:
    """Parse an uploaded Gerber file (or .zip of Gerber files) and MERGE a draft
    component for every reference designator found in its X2/X3 component
    attributes (%TO.C / .CVal / .CMfr / .CMPN / ...) -- the Gerber-upload
    counterpart to parse-netlist and import-bom above.

    Same shape (multipart upload -> parse -> merge by RefDes -> record
    provenance -> respond) and the SAME merge semantics as the other importers:
    a RefDes already in the document whose value changed is UPDATED (old data
    replaced, computed rows revert to draft), an unchanged one is left alone, a
    new one is created, and a row absent from the file is reported in
    `notInFile`. Classification reuses the BOM importer's deterministic + LLM
    pipeline keyed off the RefDes prefix (see app/services/gerber_parser.py), so
    a Gerber row and a BOM row for the same part resolve identically.

    WHAT GERBER CAN AND CANNOT PROVIDE. Only X2/X3 ATTRIBUTE data is read, never
    stroked silkscreen text. A file that carries only %TO.C (RefDes + placement)
    yields rows with an empty value/mfr/mpn -- normal, not an error; a full X3
    assembly export additionally fills value/manufacturer/MPN. A file with no
    component attributes at all imports nothing and says so in `warnings`.

    THE SOURCE FILE IS FINGERPRINTED, NOT STORED (same posture as import-bom):
    GerberImport keeps a byte-level sha256 of the upload (for `duplicateOf`
    detection) plus the parser's statistics/skipped/warnings, not the file body
    -- a Gerber package is often a multi-megabyte .zip. Recorded AFTER the rows
    exist, best-effort, so a provenance-write failure never turns a successful
    import into an error. A malformed/empty upload -> 422; a missing parent
    document -> 404.
    """
    logger.info(
        f"🔵 [RELIABILITY-STD] POST /reliability-standards/{document_id}"
        f"/components/import-gerber - User: {user['email']}, File: {file.filename}"
    )

    raw = await file.read()
    if not raw:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Uploaded file is empty.",
        )

    # Hash the RAW BYTES, before any parse -- same reasoning as import-bom:
    # stable regardless of whether the upload is a single .gbr or a .zip.
    content_sha256 = hashlib.sha256(raw).hexdigest()
    filename = file.filename or "board.gbr"

    try:
        parsed = await parse_gerber_content(raw, filename)
    except GerberParseError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=exc.message
        )

    # MERGE the parsed rows into the document by RefDes -- the parser emits the
    # same draft-payload shape as bom_parser, so this maps identically.
    merged = await svc.merge_components(
        document_id=document_id,
        incoming=[
            {
                "name": p["name"],
                "value": p.get("valueModel"),
                "request": p["request"],
                "quantity": p.get("quantity", 1),
                "manufacturer": p.get("manufacturer"),
                "mpn": p.get("mpn"),
                "status": "draft",
            }
            for p in parsed["components"]
        ],
    )
    if merged is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Document not found"
        )
    created: list = merged["created"]   # API-shaped dicts
    updated: list = merged["updated"]
    errors: list = []
    skipped: list = list(parsed["skipped"])

    needs_review = [
        c["id"] for c in (created + updated)
        if (c.get("request") or {}).get("needs_review")
    ]

    statistics = {
        **parsed["statistics"],
        "created": len(created),
        "updated": len(updated),
        "unchanged": merged["unchanged"],
        "not_in_file": len(merged["notInFile"]),
        "computed_cleared": merged["computedCleared"],
        "create_errors": len(errors),
        "skipped": len(skipped),
    }

    # Record the source file's fingerprint, AFTER the rows exist. Best-effort on
    # purpose, same posture as parse-netlist / import-bom.
    gerber_import_id = None
    duplicate_of = None
    response_warnings = list(parsed["warnings"])
    try:
        record = await svc.record_gerber_import(
            document_id=document_id,
            filename=filename,
            sha256=content_sha256,
            statistics=statistics,
            skipped=skipped,
            warnings=parsed["warnings"],
            created_component_ids=[c["id"] for c in created] + [c["id"] for c in updated],
        )
    except Exception as e:
        logger.error("import-gerber: failed to record Gerber import: %s", e)
        response_warnings.append(
            "The component rows were created, but the source Gerber could not be "
            "saved for traceability."
        )
    else:
        if record is not None:
            gerber_import_id = record.id
            duplicate_of = record.duplicate_of
            if duplicate_of:
                response_warnings.append(
                    "This Gerber has already been imported into this document. "
                    "The rows above are in addition to any created previously."
                )

    return {
        "filename": filename,
        "created": created,
        "updated": updated,
        "unchanged": merged["unchanged"],
        "computedCleared": merged["computedCleared"],
        "importedNames": merged["importedNames"],
        "notInFile": merged["notInFile"],
        "skipped": skipped,
        "needsReview": needs_review,
        "errors": errors,
        "warnings": response_warnings,
        "gerberImportId": gerber_import_id,
        "duplicateOf": duplicate_of,
        "statistics": statistics,
    }


# -- batch draft save (Phase 1 grid autosave) ---------------------------------

class BatchCreateItem(BaseModel):
    """One new draft row in a batch save. `localKey` is the grid's stable
    client-side row key; it is ECHOED BACK untouched in the response so the grid
    can attach the freshly-assigned server id to the right row without guessing
    by name or order."""
    model_config = ConfigDict(populate_by_name=True)

    local_key: str = Field(alias="localKey")
    name: str
    value_model: Optional[str] = Field(None, alias="valueModel")
    mapping_confirmed: Optional[bool] = Field(None, alias="mappingConfirmed")
    request: dict = Field(default_factory=dict)


class BatchUpdateItem(BaseModel):
    """One edited draft row in a batch save. `draftRequest` MERGES into the
    stored request (None deletes a key) exactly as the single PATCH's
    draft_request does. This endpoint is drafts-only -- it never carries a full
    FailureRateRequest / recompute."""
    model_config = ConfigDict(populate_by_name=True)

    id: str
    name: Optional[str] = None
    value_model: Optional[str] = Field(None, alias="valueModel")
    mapping_confirmed: Optional[bool] = Field(None, alias="mappingConfirmed")
    draft_request: dict = Field(default_factory=dict, alias="draftRequest")


class BatchSaveBody(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    creates: list[BatchCreateItem] = Field(default_factory=list)
    updates: list[BatchUpdateItem] = Field(default_factory=list)


@router.post("/reliability-standards/{document_id}/components/batch")
async def batch_save_components(
    document_id: str,
    body: BatchSaveBody,
    user: Annotated[dict, Depends(verify_supabase_token)],
    svc: Annotated[ReliabilityComponentService, Depends(get_reliability_component_service)],
) -> dict:
    """Persist a whole grid of Phase-1 edits at once: the new rows as a single
    insert_many, the edited rows as a single bulk_write. This is what the Phase-1
    autosave calls instead of firing one POST/PATCH per dirty row -- a bulk fill
    of hundreds of rows used to mean hundreds of sequential round-trips; now it
    is one request.

    DRAFTS ONLY. `creates` add draft rows; `updates` merge a partial
    `draftRequest` (plus envelope name/valueModel/mappingConfirmed) into existing
    rows and keep them drafts. The full-`request` recompute path stays on the
    single PATCH endpoint (Phase 2) -- see ReliabilityComponentService.
    batch_save_drafts for why compute is not fanned out here.

    Returns {created:[{localKey, component}], updated:[component], errors:[...]}.
    A create whose name already exists adopts that row (idempotent retry); a name
    repeated within the batch, or a blank name, is reported per-row in `errors`
    without aborting the rest. A missing parent document -> 404."""
    logger.info(
        f"🔵 [RELIABILITY-STD] POST /reliability-standards/{document_id}"
        f"/components/batch - User: {user['email']}, "
        f"+{len(body.creates)} ~{len(body.updates)}"
    )
    result = await svc.batch_save_drafts(
        document_id=document_id,
        creates=[c.model_dump(by_alias=True) for c in body.creates],
        updates=[u.model_dump(by_alias=True) for u in body.updates],
    )
    if result is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Document not found"
        )
    return result


# -- reuse / import from another analysis (Feature 5A) ------------------------

class ImportInclude(BaseModel):
    """Which parts of the source analysis to layer onto the target. All default
    on -- the common case is "import everything reusable"."""
    model_config = ConfigDict(populate_by_name=True)

    components: bool = True
    system_effects: bool = Field(True, alias="systemEffects")
    safety_measures: bool = Field(True, alias="safetyMeasures")


class ImportFromBody(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    include: ImportInclude = Field(default_factory=ImportInclude)


@router.post("/reliability-standards/{target_id}/import-from/{source_id}")
async def import_from_analysis(
    target_id: str,
    source_id: str,
    user: Annotated[dict, Depends(verify_supabase_token)],
    svc: Annotated[ReliabilityComponentService, Depends(get_reliability_component_service)],
    body: ImportFromBody = ImportFromBody(),
) -> dict:
    """Reuse an already-analyzed SB-FMEDA: layer its computed components (+ its
    system effects and safety measures) onto THIS document without recomputing
    FIT. See docs/planning/feature-05-reuse-and-standards-path.md.

    Same-project only (403 across projects); a document cannot import itself
    (400). When the two documents share all four norm axes the components copy
    over verbatim as `computed`; otherwise they come in as `drafts` to recompute
    under the target's norms -- `normCompatible` in the response says which. The
    target's sheet/simulation/metrics are never touched. Components are MERGED by
    RefDes: a source RefDes not in the target is created, one already present is
    updated only if its value changed (else left alone), and a target row absent
    from the source is reported in `notInFile`."""
    logger.info(
        f"🔵 [RELIABILITY-STD] POST /reliability-standards/{target_id}"
        f"/import-from/{source_id} - User: {user['email']}"
    )
    try:
        result = await svc.import_from_analysis(
            target_id=target_id,
            source_id=source_id,
            include_components=body.include.components,
            include_system_effects=body.include.system_effects,
            include_safety_measures=body.include.safety_measures,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    if result is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
    return result


# -- list ---------------------------------------------------------------------

@router.get(
    "/reliability-standards/{document_id}/components",
    response_model=list[Component],
)
async def list_components(
    document_id: str,
    user: Annotated[dict, Depends(verify_supabase_token)],
    svc: Annotated[ReliabilityComponentService, Depends(get_reliability_component_service)],
) -> list[Component]:
    logger.info(
        f"📋 [RELIABILITY-STD] GET /reliability-standards/{document_id}/components "
        f"- User: {user['email']}"
    )
    return await svc.list_components(document_id)


@router.get(
    "/reliability-standards/{document_id}/netlist-imports",
    response_model=list[NetlistImportListItem],
)
async def list_netlist_imports(
    document_id: str,
    user: Annotated[dict, Depends(verify_supabase_token)],
    svc: Annotated[ReliabilityComponentService, Depends(get_reliability_component_service)],
) -> list[NetlistImportListItem]:
    """A document's netlist import history, newest first, WITHOUT the file bodies.

    The text is deliberately absent: a document with a dozen imports would
    otherwise return a dozen full netlists to render a list of filenames and
    dates. Fetch a single import when the content is actually wanted."""
    logger.info(
        f"📋 [RELIABILITY-STD] GET /reliability-standards/{document_id}"
        f"/netlist-imports - User: {user['email']}"
    )
    return await svc.list_netlist_imports(document_id)


@router.get(
    "/reliability-standards/{document_id}/netlist-imports/latest",
    response_model=NetlistImport,
)
async def get_latest_netlist_import(
    document_id: str,
    user: Annotated[dict, Depends(verify_supabase_token)],
    svc: Annotated[ReliabilityComponentService, Depends(get_reliability_component_service)],
) -> NetlistImport:
    """The most recent netlist imported into a document, INCLUDING its file text.

    For a consumer that holds a documentId and wants the source file in ONE call
    (another backend fetching the netlist), rather than the import history the
    list route serves with bodies omitted.

    CORRESPONDENCE IS NOT GUARANTEED, and a caller must not assume it. A document
    may have several imports, and rows can be added, deleted and edited after any
    of them, so this returns THE LAST FILE UPLOADED HERE -- not "the netlist the
    current component rows were computed from". Those two diverge as soon as a
    document is imported twice, which is precisely when the difference matters.

    404 when the document has no imports (or does not exist): both mean there is
    no netlist to return, and distinguishing them would leak whether a document id
    exists to a caller that cannot read it anyway."""
    logger.info(
        f"📋 [RELIABILITY-STD] GET /reliability-standards/{document_id}"
        f"/netlist-imports/latest - User: {user['email']}"
    )
    record = await svc.get_latest_netlist_import(document_id)
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No netlist has been imported into this document",
        )
    return record


# -- get ----------------------------------------------------------------------

@router.get("/components/{component_id}", response_model=Component)
async def get_component(
    component_id: str,
    user: Annotated[dict, Depends(verify_supabase_token)],
    svc: Annotated[ReliabilityComponentService, Depends(get_reliability_component_service)],
) -> Component:
    logger.info(
        f"📋 [RELIABILITY-STD] GET /components/{component_id} - User: {user['email']}"
    )
    comp = await svc.get_component(component_id)
    if comp is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Component not found"
        )
    return comp


@router.get("/netlist-imports/{import_id}", response_model=NetlistImport)
async def get_netlist_import(
    import_id: str,
    user: Annotated[dict, Depends(verify_supabase_token)],
    svc: Annotated[ReliabilityComponentService, Depends(get_reliability_component_service)],
) -> NetlistImport:
    """One netlist import, INCLUDING the original file text. Keyed off the row id
    alone, like the component get."""
    logger.info(
        f"📋 [RELIABILITY-STD] GET /netlist-imports/{import_id} "
        f"- User: {user['email']}"
    )
    record = await svc.get_netlist_import(import_id)
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Netlist import not found"
        )
    return record


# -- update -------------------------------------------------------------------

def _rate_patch(body: ComponentUpdate) -> Optional[dict]:
    """The `rateOverrides` patch as a plain three-way dict for the service:
    a key present with {value, note} sets it, present as None resets it, absent
    leaves it alone. Pydantic fills an absent key with None too, so presence is
    read from model_fields_set."""
    p = body.rate_overrides
    if p is None:
        return None
    out: dict = {}
    for key in ("lambda_ref", "lambda_op"):
        if key in p.model_fields_set:
            v = getattr(p, key)
            out[key] = v.model_dump() if v is not None else None
    if p.factors is not None:
        out["factors"] = {k: (v.model_dump() if v is not None else None)
                          for k, v in p.factors.items()}
    return out


@router.patch("/components/{component_id}", response_model=Component)
async def update_component(
    component_id: str,
    body: ComponentUpdate,
    user: Annotated[dict, Depends(verify_supabase_token)],
    svc: Annotated[ReliabilityComponentService, Depends(get_reliability_component_service)],
) -> Component:
    logger.info(
        f"🔵 [RELIABILITY-STD] PATCH /components/{component_id} - User: {user['email']}"
    )
    try:
        comp = await svc.update_component(
            component_id,
            name=body.name,
            order=body.order,
            request=body.request,
            draft_request=body.draft_request,
            value_model=body.value_model,
            # Passed as Optional: None leaves the stored confirmation alone, while
            # False actively UN-confirms (which is what an override must do).
            mapping_confirmed=body.mapping_confirmed,
            # Feature 8 (D4): a field-level patch of the BOM part data.
            part_data=(
                {k: (p.model_dump() if p is not None else None) for k, p in body.part_data.items()}
                if body.part_data is not None else None
            ),
            # Feature 10 (D10, D14): a field-level patch of the operating-point
            # envelope. Every field it sets becomes source "user" -- the
            # ambient/R_th/θ_br, and a golden uOp/iOp/pOp the user corrected
            # (which a later golden run then leaves alone). Only the backfill
            # (backfill.py) writes source "golden".
            operating_point=body.operating_point,
            # Feature batch 13-17 (F16, C3): a key-level patch of the rate
            # overrides; null on a key resets it to the calculated value.
            rate_overrides=_rate_patch(body),
            user_id=str(user.get("id") or user.get("email") or ""),
        )
    except (TaxonomyMiss, MissingRequiredInput, ReferenceConditionMismatch, UnsupportedNorm) as exc:
        raise _map_engine_error(exc)
    except ValueError as exc:
        # apply_op_patch's rejection of an unknown operatingPoint field or an
        # out-of-range value (feature 10, D10), or a rate override on a row
        # that is not an IC (F16 D16-1) -- same posture as an engine
        # rejection: nothing persisted, 422 with the reason.
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        )
    if comp is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Component not found"
        )
    return comp


# -- delete -------------------------------------------------------------------

@router.delete("/components/{component_id}")
async def delete_component(
    component_id: str,
    user: Annotated[dict, Depends(verify_supabase_token)],
    svc: Annotated[ReliabilityComponentService, Depends(get_reliability_component_service)],
) -> dict:
    logger.info(
        f"🔴 [RELIABILITY-STD] DELETE /components/{component_id} - User: {user['email']}"
    )
    deleted = await svc.delete_component(component_id)
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Component not found"
        )
    return {"success": True, "message": "Component deleted"}