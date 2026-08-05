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
        GET    /api/v1/reliability-standards/{document_id}/components
        GET    /api/v1/reliability-standards/{document_id}/netlist-imports
        GET    /api/v1/reliability-standards/{document_id}/netlist-imports/latest
        GET    /api/v1/netlist-imports/{import_id}
        GET    /api/v1/components/{component_id}
        PATCH  /api/v1/components/{component_id}
        DELETE /api/v1/components/{component_id}
    Mirrors HAZOP: create/list nest under the parent; get/update/delete key off
    the row id alone.

RESPONSES
    Return Component models directly; FastAPI serializes the envelope by alias
    (camelCase). The embedded request/breakdown carry no aliases, so they
    serialize snake_case. Missing/malformed component id -> 404.
"""

from __future__ import annotations

import hashlib
import logging
from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status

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
from app.services.netlist_parser import NetlistParseError, parse_netlist_content
from app.services.reliability_component_service import ReliabilityComponentService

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

    filename = file.filename or "netlist.net"

    try:
        parsed = await parse_netlist_content(content, filename)
    except NetlistParseError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=exc.message
        )

    created: list = []
    errors: list = []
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
        try:
            row = await svc.create_draft_component(
                document_id=document_id,
                name=comp["name"],
                draft_request=draft_request,
                value_model=comp.get("value_model"),
            )
        except Exception as e:  # one bad row must not abort the whole import
            logger.warning(
                "parse-netlist: failed to create %s: %s", comp.get("name"), e
            )
            errors.append({"name": comp.get("name"), "error": str(e)})
            continue
        if row is None:
            # Parent missing -> every create would be None; abort before more.
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Document not found"
            )
        created.append(row)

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
            created_component_ids=[c.id for c in created],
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
        "created": [c.model_dump(by_alias=True) for c in created],
        "skipped": parsed["skipped"],
        "warnings": response_warnings,
        "errors": errors,
        "netlistImportId": netlist_import_id,
        "duplicateOf": duplicate_of,
        "statistics": {
            **parsed["statistics"],
            "created": len(created),
            "create_errors": len(errors),
        },
    }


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
        )
    except (TaxonomyMiss, MissingRequiredInput, ReferenceConditionMismatch, UnsupportedNorm) as exc:
        raise _map_engine_error(exc)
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