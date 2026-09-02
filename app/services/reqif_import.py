# app/services/reqif_import.py
"""
Parse a ReqIF file into System Effect and Safety Measure CANDIDATES for the
Effects phase (Feature 4, Part A). See
docs/planning/feature-04-reqif-import-export.md.

WHAT THIS IS (AND IS NOT)
    A tolerant reader for the small, well-formed ReqIF we ourselves emit
    (reqif_export.py) and dummy files shaped like it -- NOT a general importer
    for arbitrarily complex foreign ReqIF. It classifies each SPEC-OBJECT as a
    System Effect or a Safety Measure by its SPEC-OBJECT-TYPE's LONG-NAME, and
    lifts a Title/Description off the ReqIF.Name / ReqIF.Text attributes. Objects
    it cannot place default to System Effects (the lenient fallback the plan
    calls for) -- the user reviews and de-selects in the same review modal the
    image/FMEA imports use, so a misroute costs a click, never a bad write.

NOTHING IS SAVED HERE
    Like extract_from_image, this returns candidates with source="reqif" and
    fresh se_/sm_ ids. They persist only when the user confirms and the Effects
    autosave fires -- an import written straight into the document would be
    indistinguishable from something a person entered.

LIBRARY
    Parsing is delegated to the `reqif` library (strictdoc, Apache-2.0), whose
    ReqIFParser is tolerant and records issues on bundle.exceptions rather than
    throwing. We surface a hard failure (unparseable XML) as ReqifParseError ->
    422; soft issues are logged and we still return whatever parsed.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Optional

logger = logging.getLogger(__name__)


class ReqifParseError(Exception):
    """The upload could not be read as ReqIF at all (route -> 422). Mirrors
    BomParseError / NetlistParseError."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


#: LONG-NAMEs we interpret. Matched case-insensitively by substring so
#: "System Effect", "SystemEffect" and "system-effect" all land -- and so our
#: own exporter's exact "System Effect" / "Safety Measure" always do.
_MEASURE_MARKER = "measure"
_EFFECT_MARKER = "effect"

#: Well-known attribute LONG-NAMEs (the interop convention -- see the plan's
#: format primer). Title prefers ReqIF.Name; description prefers ReqIF.Text.
_NAME_ATTR = "reqif.name"
_TEXT_ATTR = "reqif.text"


def _attr_value(attr: Any) -> str:
    """The best plain-text value of a SPEC-OBJECT attribute: the stripped XHTML
    when present (ReqIF.Text is often XHTML), else the raw string value."""
    value = getattr(attr, "value_stripped_xhtml", None) or getattr(attr, "value", None)
    return str(value).strip() if value else ""


def _extract_fields(spec_object: Any, attrdef_longname: dict[str, str]) -> tuple[str, str]:
    """(title, description) for one SPEC-OBJECT, keyed off each attribute's
    ATTRIBUTE-DEFINITION LONG-NAME. Falls back to the object's own LONG-NAME,
    then to the first non-empty attribute, so an object that used some other
    attribute name for its title is not dropped as blank."""
    title = ""
    description = ""
    first_value = ""
    for attr in getattr(spec_object, "attributes", None) or []:
        value = _attr_value(attr)
        if not value:
            continue
        if not first_value:
            first_value = value
        long_name = (attrdef_longname.get(getattr(attr, "definition_ref", "")) or "").lower()
        if long_name == _NAME_ATTR and not title:
            title = value
        elif long_name == _TEXT_ATTR and not description:
            description = value

    if not title:
        title = str(getattr(spec_object, "long_name", "") or "").strip() or first_value
    return title, description


def parse_reqif_content(content: str) -> dict[str, list[dict[str, Any]]]:
    """Parse ReqIF XML text into candidate System Effects and Safety Measures.

    Returns {"systemEffects": [...], "safetyMeasures": [...]} with each entry
    carrying a fresh id, source="reqif", and (for effects) linkedFmeaEffectId
    None. Raises ReqifParseError if the text is not parseable as ReqIF.

    Objects with no usable title are dropped -- importing a blank row the user
    then has to hunt down and delete is worse than not offering it (same filter
    as the image/FMEA import paths)."""
    # Imported lazily so a backend without the (optional) reqif dependency
    # installed still boots -- the failure surfaces only when this route is hit.
    try:
        from reqif.parser import ReqIFParser
    except ImportError as exc:  # pragma: no cover - dependency wiring
        raise ReqifParseError(
            "ReqIF support is not installed on this server") from exc

    try:
        bundle = ReqIFParser.parse_from_string(content)
    except Exception as exc:
        logger.warning("ReqIF parse failed: %s", exc)
        raise ReqifParseError("The file could not be read as ReqIF") from exc

    # Soft issues (a dangling ref, an unexpected element) do not abort the
    # import; they are logged and we return whatever objects did parse.
    for issue in getattr(bundle, "exceptions", None) or []:
        logger.info("ReqIF parse issue (tolerated): %s", issue)

    content_obj = getattr(getattr(bundle, "core_content", None), "req_if_content", None)
    if content_obj is None:
        raise ReqifParseError("The ReqIF file has no content section")

    spec_types = getattr(content_obj, "spec_types", None) or []
    spec_objects = getattr(content_obj, "spec_objects", None) or []

    # type id -> LONG-NAME (for classification) and attr-def id -> LONG-NAME
    # (for field extraction), built once across every spec type.
    type_longname: dict[str, str] = {}
    attrdef_longname: dict[str, str] = {}
    for spec_type in spec_types:
        type_longname[getattr(spec_type, "identifier", "")] = \
            str(getattr(spec_type, "long_name", "") or "")
        for ad_id, ad in (getattr(spec_type, "attribute_map", None) or {}).items():
            attrdef_longname[ad_id] = str(getattr(ad, "long_name", "") or "")

    system_effects: list[dict[str, Any]] = []
    safety_measures: list[dict[str, Any]] = []
    for spec_object in spec_objects:
        type_ln = (type_longname.get(
            getattr(spec_object, "spec_object_type", ""), "") or "").lower()
        title, description = _extract_fields(spec_object, attrdef_longname)
        if not title:
            continue
        # A measure ONLY when its type says so; everything else (including a
        # type we could not resolve) defaults to a system effect -- the lenient
        # fallback the plan specifies.
        if _MEASURE_MARKER in type_ln and _EFFECT_MARKER not in type_ln:
            safety_measures.append({
                "id": f"sm_{uuid.uuid4().hex[:8]}",
                "name": title,
                "description": description,
                "source": "reqif",
            })
        else:
            system_effects.append({
                "id": f"se_{uuid.uuid4().hex[:8]}",
                "title": title,
                "description": description,
                "source": "reqif",
                "linkedFmeaEffectId": None,
            })

    return {"systemEffects": system_effects, "safetyMeasures": safety_measures}
