# app/models/bom_import.py
"""
Pydantic contract for a BOM IMPORT record -- the source file a set of
Reliability Standards component rows was generated from, when they came from
an uploaded Bill of Materials (Excel/CSV) rather than a SPICE netlist.

WHY THIS EXISTS
    Mirrors app/models/netlist_import.py exactly in spirit: a BOM import is a
    pure transform (read the upload, derive draft components) unless something
    links a row back to the file and mapping that produced it, and records the
    parser's skipped/warnings/statistics instead of discarding them the moment
    the response is sent. See that module's docstring for the full rationale;
    it is not repeated here.

WHY NO `content` FIELD (the one deliberate difference from NetlistImport)
    NetlistImport stores the original file TEXT, because a netlist is a single
    reasonably-small text blob and re-displaying it (or re-deriving components
    from it) has a clear use. A BOM upload is a spreadsheet: storing the whole
    workbook/CSV verbatim on every import buys little (nobody re-renders a BOM
    from a stored blob) at a real storage cost. What actually matters for BOM
    provenance is HOW it was read, not the raw bytes -- so this record keeps
    `mapping` (the confirmed our-field -> their-column mapping the parse ran
    with) and `sha256` (a byte-level fingerprint of the upload, for duplicate
    detection) instead of the file body. Re-importing to inspect the original
    file is always possible; re-deriving today's rows from a stored mapping is
    not, which is exactly why the mapping -- not the bytes -- is what is kept.

WIRE SHAPE
    Envelope camelCase (documentId, createdAt, ...), matching the
    component/document/netlist-import envelopes.  `mapping` / `statistics` /
    `skipped` / `warnings` are stored verbatim as the parser emitted them and
    are treated as opaque here -- this model never introspects them, exactly as
    the component model treats `request` and NetlistImport treats `statistics`.
"""

from __future__ import annotations

from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field


class BomImport(BaseModel):
    """One persisted BOM import: which file, which column mapping, and what it
    produced.

    Unlike NetlistImport there is no heavy body to strip for a list view (no
    `content` field here at all -- see the module docstring), so a single
    shape serves both "get one" and "list a document's import history".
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
    sha256: str = Field(
        ...,
        description="SHA-256 of the RAW UPLOADED BYTES (computed before any "
                    "decode/parse, so it is stable across .xlsx and .csv alike). "
                    "Used to detect a re-upload of the same file into the same "
                    "document, the same way NetlistImport.content_sha256 does.",
    )
    mapping: dict[str, str] = Field(
        default_factory=dict,
        description="the CONFIRMED column mapping the parse ran with: our field "
                    "name (name / valueModel / partType / description / "
                    "manufacturer / mpn / quantity) -> the uploaded file's "
                    "actual column header. Stored verbatim so a later question "
                    "of 'which column did MPN come from' is answerable without "
                    "re-parsing the file.",
    )

    # Parser output, kept rather than discarded -- same reasoning as
    # NetlistImport: `skipped` is the record of WHY a row produced no
    # component (e.g. a blank RefDes), which is otherwise unanswerable once the
    # import response has been thrown away.
    statistics: dict[str, Any] = Field(default_factory=dict)
    skipped: list[dict[str, Any]] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)

    created_component_ids: list[str] = Field(
        default_factory=list,
        alias="createdComponentIds",
        description="ids of the component rows this import created. The "
                    "forward link (component -> import) is not stored on the "
                    "component itself, exactly as for NetlistImport; this list "
                    "is what makes the relationship recoverable meanwhile.",
    )

    duplicate_of: Optional[str] = Field(
        None,
        alias="duplicateOf",
        description="the id of an EARLIER import of the same file into the same "
                    "document, when this upload's sha256 already existed. "
                    "Recorded, never blocked -- re-importing after deleting rows "
                    "is legitimate, so the duplicate is surfaced as a warning "
                    "and the user decides, same as NetlistImport.duplicateOf.",
    )

    created_at: str = Field(..., alias="createdAt")
