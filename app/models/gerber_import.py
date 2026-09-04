# app/models/gerber_import.py
"""
Pydantic contract for a GERBER IMPORT record -- the source file a set of
Reliability Standards component rows was generated from, when they came from an
uploaded Gerber package (X2/X3 assembly data) rather than a SPICE netlist or a
spreadsheet BOM.

WHY THIS EXISTS
    Mirrors app/models/bom_import.py exactly in spirit: a Gerber import is a
    pure transform (read the upload, derive draft components from the %TO.C*
    attributes) unless something links a row back to the file that produced it,
    and records the parser's skipped/warnings/statistics instead of discarding
    them the moment the response is sent. See that module's docstring for the
    full rationale; it is not repeated here.

WHY NO `content` AND NO `mapping` (the two deliberate differences)
    Like BomImport and unlike NetlistImport, the file body is NOT stored: a
    Gerber upload is often a multi-file .zip weighing megabytes, and re-deriving
    today's rows from a stored blob has no use that justifies the storage cost.
    What matters for provenance is the byte-level `sha256` fingerprint (for
    duplicate detection) plus the parser's own account of what it produced.
    Unlike BomImport there is also no `mapping`: a Gerber carries its component
    attributes in a fixed, self-describing form (%TO.C / .CVal / .CMfr / ...),
    so there is no user-confirmed column mapping to remember.

WIRE SHAPE
    Envelope camelCase (documentId, createdAt, ...), matching the
    component/document/netlist-import/bom-import envelopes. `statistics` /
    `skipped` / `warnings` are stored verbatim as the parser emitted them and
    are treated as opaque here -- this model never introspects them.
"""

from __future__ import annotations

from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field


class GerberImport(BaseModel):
    """One persisted Gerber import: which file, and what it produced.

    Like BomImport there is no heavy body to strip for a list view, so a single
    shape serves both "get one" and "list a document's import history"."""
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
                    "decode/parse, so it is stable across a single .gbr and a "
                    ".zip alike). Used to detect a re-upload of the same file "
                    "into the same document, the same way BomImport.sha256 does.",
    )

    # Parser output, kept rather than discarded -- same reasoning as
    # BomImport/NetlistImport.
    statistics: dict[str, Any] = Field(default_factory=dict)
    skipped: list[dict[str, Any]] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)

    created_component_ids: list[str] = Field(
        default_factory=list,
        alias="createdComponentIds",
        description="ids of the component rows this import created or updated. "
                    "The forward link (component -> import) is not stored on the "
                    "component itself, exactly as for BomImport/NetlistImport.",
    )

    duplicate_of: Optional[str] = Field(
        None,
        alias="duplicateOf",
        description="the id of an EARLIER import of the same file into the same "
                    "document, when this upload's sha256 already existed. "
                    "Recorded, never blocked -- re-importing after deleting rows "
                    "is legitimate, so the duplicate is surfaced as a warning "
                    "and the user decides, same as BomImport.duplicateOf.",
    )

    created_at: str = Field(..., alias="createdAt")
