# app/api/v1/effects.py
"""
System effects and safety measures for a reliability-standards document.

These are the two lists the FMEDA form sheet is judged against, and neither can
be derived from a netlist. They arrive by one of three routes: imported from the
project's FMEA, extracted from an uploaded image, or typed in.
"""

from __future__ import annotations

import base64
import logging
import uuid
from typing import Annotated, Any

from bson import ObjectId
from bson.errors import InvalidId
from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile

from app.deps import get_db, verify_supabase_token
from app.models.effects import EffectsData
from app.repositories.effects_repo import EffectsRepo
from app.services.llm_client import LLMNotConfiguredError, complete_json_with_image
from app.services.reqif_import import ReqifParseError, parse_reqif_content

logger = logging.getLogger(__name__)
router = APIRouter()


@router.get("/reliability-standards/{document_id}/effects")
async def get_effects(
    document_id: str,
    user: Annotated[dict, Depends(verify_supabase_token)],
    db=Depends(get_db),
) -> dict[str, Any]:
    return await EffectsRepo(db).get(document_id)


@router.put("/reliability-standards/{document_id}/effects")
async def put_effects(
    document_id: str,
    data: EffectsData,
    user: Annotated[dict, Depends(verify_supabase_token)],
    db=Depends(get_db),
) -> dict[str, Any]:
    """Replace both lists. The editor owns them wholesale, so a merge would
    make deleting an entry impossible.

    EffectsRepo.replace() no longer upserts (Task 1 review): a write against a
    document_id that is malformed OR simply matches nothing comes back as the
    exact same {[], []} shape as a legitimate write of two empty lists, so the
    caller cannot tell "saved" from "silently discarded" apart. Check
    existence first so either case is a 404 instead of a 200 that lied.
    """
    try:
        oid = ObjectId(document_id)
    except (InvalidId, TypeError):
        raise HTTPException(404, "unknown document")

    exists = await db.reliability_documents.find_one({"_id": oid}, {"_id": 1})
    if exists is None:
        raise HTTPException(404, "unknown document")

    return await EffectsRepo(db).replace(document_id, data.model_dump(by_alias=True))


@router.get("/reliability-standards/{document_id}/effects/from-fmea")
async def effects_from_fmea(
    document_id: str,
    user: Annotated[dict, Depends(verify_supabase_token)],
    db=Depends(get_db),
) -> dict[str, Any]:
    """The project's FMEA system effects, offered for import.

    Reads the shared `analyses` collection directly. Every SLIKWORKS backend
    points at one database and slikworks-fmeda-backend sources its effects the
    same way; an HTTP hop would add a failure mode for data already local.

    Returns an empty list rather than an error when the project has no FMEA --
    that is a normal state, not a fault.
    """
    try:
        oid = ObjectId(document_id)
    except (InvalidId, TypeError):
        return {"systemEffects": []}

    doc = await db.reliability_documents.find_one({"_id": oid}, {"projectId": 1})
    project_id = (doc or {}).get("projectId")
    if not project_id:
        return {"systemEffects": []}

    # FMEA stores projectId as a string in some documents and an ObjectId in
    # others -- and reliability_documents' own projectId can be stored as
    # either type too, so which side is which cannot be assumed. Normalize to
    # the string form first (str() is a no-op if project_id already is one)
    # and derive the ObjectId form from THAT, so both candidates are produced
    # regardless of which type this document's projectId happens to be.
    project_id_str = str(project_id)
    candidates: list[Any] = [project_id_str]
    try:
        candidates.append(ObjectId(project_id_str))
    except (InvalidId, TypeError):
        pass

    # The FMEA backend keeps BOTH lists in an "effects" subdocument. There is
    # no top-level systemEffects and never has been: analysis_repo.create()
    # writes {"effects": None} and every reader in that service goes through
    # analysis["effects"]["systemEffects"] (fmea.py, fmea_service.py,
    # models/fmea.py EffectsData). slikworks-fmeda-backend reads its own copy
    # the same way (fmeda_generation_service.py). Verified against the shared
    # database: of 47 `analyses` documents ZERO have a top-level
    # systemEffects and 36 have effects.systemEffects -- so reading the top
    # level returned [] every single time and this import has never once
    # produced an effect.
    #
    # Requiring effects.systemEffects[0] in the query, rather than picking any
    # analysis for the project and hoping it is the populated one, closes the
    # second half of the same "import silently comes back empty" defect: one
    # project in the shared database has 12 analyses of which 5 carry no
    # effects at all, and an unqualified find_one is free to return one of
    # those five. Newest first, so a project that really does have several
    # offers the FMEA most recently worked on. When nothing matches the result
    # is {"systemEffects": []} -- the same answer an unqualified lookup would
    # have produced, since no analysis has anything to import.
    analysis = await db.analyses.find_one(
        {"projectId": {"$in": candidates},
         "effects.systemEffects.0": {"$exists": True}},
        sort=[("updatedAt", -1)],
    )
    effects = (analysis or {}).get("effects")
    raw = effects.get("systemEffects") or [] if isinstance(effects, dict) else []

    return {
        "systemEffects": [
            {
                "id": f"se_{uuid.uuid4().hex[:8]}",
                "title": str(e.get("title") or e.get("name") or "").strip(),
                "description": str(e.get("description") or "").strip(),
                "source": "fmea",
                "linkedFmeaEffectId": e.get("id"),
            }
            # Same filter as the image-extraction path below: an entry with no
            # title imports as a blank row the user then has to hunt down and
            # delete, which is worse than not offering it.
            for e in raw
            if isinstance(e, dict) and (e.get("title") or e.get("name"))
        ]
    }


_EFFECTS_PROMPT = (
    "Extract every SYSTEM EFFECT listed in this image. A system effect is a "
    "consequence at vehicle or system level, such as 'loss of steering assist' "
    "-- not a component-level symptom. Return a JSON array of objects with "
    '"title" and "description". Return [] if the image contains none. '
    "Return only the JSON array."
)

_MEASURES_PROMPT = (
    "Extract every SAFETY MEASURE listed in this image. A safety measure is a "
    "diagnostic or protective mechanism, such as a window comparator, a range "
    'check or a watchdog. Return a JSON array of objects with "name" and '
    '"description". Return [] if the image contains none. '
    "Return only the JSON array."
)

# Anthropic's practical per-image ceiling. Enforced on the RAW bytes, before
# base64 (which inflates size by ~4/3), and before the model is ever called --
# there is no point spending a network round trip to reject a file the SDK
# would refuse anyway.
_MAX_IMAGE_BYTES = 5 * 1024 * 1024


@router.post("/reliability-standards/{document_id}/effects/extract")
async def extract_from_image(
    document_id: str,
    user: Annotated[dict, Depends(verify_supabase_token)],
    kind: str = Query(..., pattern="^(effects|measures)$"),
    file: UploadFile = File(...),
) -> dict[str, Any]:
    """Read a photographed list into structured entries.

    Extraction only -- nothing is saved. The user reviews what came back and
    saves it with PUT /effects, because an OCR guess written straight into the
    document would be indistinguishable from something they entered.
    """
    raw = await file.read()
    if len(raw) > _MAX_IMAGE_BYTES:
        raise HTTPException(
            413, "the image is larger than the "
                 f"{_MAX_IMAGE_BYTES // (1024 * 1024)} MB limit")

    # An image content block needs a real image/* media type or Anthropic
    # rejects the request outright -- fall back rather than forward whatever
    # the browser claimed (some send application/octet-stream, some send
    # nothing at all).
    content_type = file.content_type or ""
    media_type = content_type if content_type.startswith("image/") else "image/png"

    encoded = base64.b64encode(raw).decode("utf-8")
    prompt = _EFFECTS_PROMPT if kind == "effects" else _MEASURES_PROMPT
    unusable = ("the image could not be read as a list of "
                f"{'system effects' if kind == 'effects' else 'safety measures'}")

    try:
        parsed = await complete_json_with_image(
            prompt, image_base64=encoded, media_type=media_type, max_tokens=2048)
    except LLMNotConfiguredError:
        raise HTTPException(503, "the AI assistant is not configured on this server")
    # Network, rate limit, truncation, bad JSON -- same catch-all
    # netlist_parser.py uses around complete_json, for the same reason: none
    # of these are worth a distinct branch, they are all "the call failed."
    except Exception as exc:
        logger.error("Effects extraction from image failed: %s", exc)
        raise HTTPException(422, unusable)

    if not isinstance(parsed, list):
        raise HTTPException(422, unusable)

    if kind == "effects":
        return {"systemEffects": [
            {"id": f"se_{uuid.uuid4().hex[:8]}",
             "title": str(e.get("title", "")).strip(),
             "description": str(e.get("description", "")).strip(),
             "source": "image", "linkedFmeaEffectId": None}
            for e in parsed if isinstance(e, dict) and e.get("title")
        ]}

    return {"safetyMeasures": [
        {"id": f"sm_{uuid.uuid4().hex[:8]}",
         "name": str(m.get("name", "")).strip(),
         "description": str(m.get("description", "")).strip(),
         "source": "image"}
        for m in parsed if isinstance(m, dict) and m.get("name")
    ]}


# Same practical upload ceiling as the image extractor, enforced on the raw
# bytes before parsing -- a plain .reqif is XML text and comfortably under this;
# anything larger is almost certainly not the dummy-level file this reads.
_MAX_REQIF_BYTES = 5 * 1024 * 1024


@router.post("/reliability-standards/{document_id}/effects/import-reqif")
async def import_reqif(
    document_id: str,
    user: Annotated[dict, Depends(verify_supabase_token)],
    file: UploadFile = File(...),
) -> dict[str, Any]:
    """Parse a ReqIF file into System Effect and Safety Measure CANDIDATES
    (Feature 4, Part A). Both lists come back from ONE file, classified by each
    SPEC-OBJECT's type long-name, with source="reqif".

    Import only -- nothing is saved. The user reviews the candidates in the same
    modal the image/FMEA imports use and saves the chosen ones with PUT /effects,
    for exactly the reason extract_from_image gives: a parsed row written
    straight into the document would be indistinguishable from a typed one.

    422 when the upload is not readable as ReqIF; 413 when it is over the size
    limit. A well-formed file with no recognisable objects returns empty lists,
    not an error -- that is a normal (if unhelpful) file, not a fault."""
    raw = await file.read()
    if len(raw) > _MAX_REQIF_BYTES:
        raise HTTPException(
            413, "the file is larger than the "
                 f"{_MAX_REQIF_BYTES // (1024 * 1024)} MB limit")

    # ReqIF is UTF-8 XML; tolerate a UTF-8 BOM and fall back to latin-1 for a
    # mis-encoded file rather than 500 on decode.
    try:
        content = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        content = raw.decode("latin-1")

    try:
        return parse_reqif_content(content)
    except ReqifParseError as exc:
        raise HTTPException(422, exc.message)
