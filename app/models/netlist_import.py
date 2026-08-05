# app/models/netlist_import.py
"""
Pydantic contract for a NETLIST IMPORT record -- the source file a set of
Reliability Standards component rows was generated from.

WHY THIS EXISTS
    The parse-netlist route used to be a pure transform: it read the upload,
    derived draft components, and let the file go. Nothing linked a BOM row back
    to the netlist that produced it, the `skipped` / `warnings` / `statistics`
    the parser worked out were returned once and discarded, and re-uploading the
    same file silently produced a second set of rows. For a safety artifact the
    provenance of the parts list is part of the artifact.

WHY A SEPARATE COLLECTION, NOT A FIELD ON THE DOCUMENT
    Phase 1/2/3 refetch the document and its component list on essentially every
    render. Embedding the netlist text in either makes every one of those reads
    carry a payload nobody is looking at. An import record is fetched on demand
    only. It also lets one document accumulate SEVERAL imports over time, which a
    single embedded field cannot represent.

TRACEABILITY IS ONE-DIRECTIONAL, ON PURPOSE (for now)
    `created_component_ids` records what an import produced, so "which rows came
    from this file" is answerable. The reverse -- a `netlistImportId` stamped on
    each component -- would answer "which file did this row come from" without a
    scan, but it is a change to the component model and is deliberately deferred.
    Adding it later is purely additive; nothing here has to change.

WHAT IS STORED, AND WHAT IS NOT
    The ORIGINAL decoded text, exactly as uploaded. NOT the preprocessed form:
    `NetlistParser._preprocess` (array expansion + inline-comment stripping) is
    deterministic, so the cleaned text is re-derivable from the original at any
    time -- storing both would double the payload to buy nothing.

    `content_sha256` is the hash of the RAW BYTES, taken before decoding. Hashing
    the decoded string instead would make the same file hash differently
    depending on which decode path ran, which defeats the point.

WIRE SHAPE
    Envelope camelCase (documentId, contentSha256, createdAt, ...), matching the
    component/document envelopes. `statistics` / `skipped` / `warnings` are stored
    verbatim as the parser emitted them and are treated as opaque here -- this
    model never introspects them, exactly as the component model treats `request`.
"""

from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


class NetlistImport(BaseModel):
    """One persisted netlist import, INCLUDING the original file text.

    Returned when a caller explicitly asks for a single import (i.e. wants the
    content). Listing endpoints should use NetlistImportListItem instead, so a
    list of imports never drags every file body with it.
    """
    model_config = ConfigDict(populate_by_name=True)

    id: str
    document_id: str = Field(..., alias="documentId")
    project_id: str = Field(..., alias="projectId")

    filename: str = Field(
        ...,
        description="the uploaded file's name, as supplied by the client "
                    "(provenance only -- never used to locate anything)",
    )
    content: str = Field(
        ...,
        description="the original netlist text as uploaded, after decoding and "
                    "BEFORE the parser's preprocessing (which is deterministic "
                    "and therefore re-derivable from this)",
    )
    content_sha256: str = Field(
        ...,
        alias="contentSha256",
        description="SHA-256 of the RAW UPLOADED BYTES, computed before decoding. "
                    "Byte-level so it cannot vary with the decode path. Used to "
                    "detect a re-upload of the same file into the same document.",
    )
    encoding: Literal["utf-8", "latin-1"] = Field(
        ...,
        description="which decode actually succeeded. Recorded because the route "
                    "falls back to latin-1 for non-UTF-8 netlists, and if the "
                    "stored text ever looks wrong this is the first thing worth "
                    "knowing.",
    )
    size_bytes: int = Field(
        ..., alias="sizeBytes", ge=0,
        description="size of the raw upload in bytes",
    )

    imported_by: str = Field(
        ..., alias="importedBy",
        description="the identity that performed the import (audit trail)",
    )

    # Parser output, kept rather than discarded: `skipped` is the record of WHY
    # there is no component row for E1 / K1, which is otherwise an unanswerable
    # question once the response has been thrown away.
    statistics: dict[str, Any] = Field(default_factory=dict)
    skipped: list[dict[str, Any]] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)

    created_component_ids: list[str] = Field(
        default_factory=list,
        alias="createdComponentIds",
        description="ids of the component rows this import created. The forward "
                    "link (component -> import) is deliberately not stored yet; "
                    "this is what makes the relationship recoverable meanwhile.",
    )

    duplicate_of: Optional[str] = Field(
        None,
        alias="duplicateOf",
        description="the id of an EARLIER import of the same file into the same "
                    "document, when this upload's contentSha256 already existed. "
                    "Recorded, never blocked: re-importing after deleting rows is "
                    "legitimate, so the duplicate is surfaced as a warning and the "
                    "user decides.",
    )

    created_at: str = Field(..., alias="createdAt")


class NetlistImportListItem(BaseModel):
    """An import WITHOUT its file text, for listing a document's import history.

    Deliberately omits `content`: a document with a dozen imports would otherwise
    return a dozen full netlists to render a list of filenames and dates. Fetch
    the single import when the body is actually wanted.
    """
    model_config = ConfigDict(populate_by_name=True)

    id: str
    document_id: str = Field(..., alias="documentId")
    filename: str
    content_sha256: str = Field(..., alias="contentSha256")
    encoding: Literal["utf-8", "latin-1"]
    size_bytes: int = Field(..., alias="sizeBytes", ge=0)
    imported_by: str = Field(..., alias="importedBy")
    statistics: dict[str, Any] = Field(default_factory=dict)
    created_component_ids: list[str] = Field(
        default_factory=list, alias="createdComponentIds"
    )
    duplicate_of: Optional[str] = Field(None, alias="duplicateOf")
    created_at: str = Field(..., alias="createdAt")