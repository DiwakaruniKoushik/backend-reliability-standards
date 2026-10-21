# app/services/reqif_export.py
"""
Export the FMEDA sheet's Failure Mode -> Safety Measure links as a ReqIF (.reqif)
file (Feature 4, Part B). See docs/planning/feature-04-reqif-import-export.md.

WHAT IT EMITS (the minimal FM->SM shape)
    * a SPEC-OBJECT per distinct Failure Mode (deduped by component + mode),
    * a SPEC-OBJECT per distinct Safety Measure referenced by a row,
    * a "mitigatedBy" SPEC-RELATION (SOURCE = Failure Mode, TARGET = Safety
      Measure) for each row's residual and latent measure link (on an IEC
      61508 sheet: the safety measure of each dangerous row, nothing else),
    * one SPECIFICATION whose SPEC-HIERARCHY lists every object -- objects not in
      a specification are silently dropped by some importers, so we always emit
      one.

STABLE, DIFF-FRIENDLY OUTPUT
    Every IDENTIFIER is a deterministic hash of the thing it names (component +
    mode for a Failure Mode, the measure id for a Safety Measure, and the pair +
    link-kind for a relation), and LAST-CHANGE / CREATION-TIME are a fixed
    constant. So re-exporting an unchanged sheet is byte-identical -- a real diff
    only appears when the analysis actually changed, which is the point of
    exporting to a requirements tool at all.

TOLERATES DELETED MEASURES
    A row can carry a *SafetyMeasureId whose measure has since been deleted from
    the Effects list. Rather than fail, we resolve the name/description from the
    Effects list when we can and fall back to the name stored on the row when we
    cannot; a link with neither a resolvable measure nor a stored name is simply
    skipped, never a crash and never a dangling *-REF (the #1 ReqIF corruption).

SCHEMA ORDER IS LOAD-BEARING
    Strict importers reject a file whose elements are out of order, so this
    builds REQ-IF-CONTENT children as DATATYPES -> SPEC-TYPES -> SPEC-OBJECTS ->
    SPEC-RELATIONS -> SPECIFICATIONS, and each SPEC-OBJECT as VALUES then TYPE.
    lxml (not string templating) so the namespace and ordering are exact; the
    output round-trips through the reqif library in tests/test_reqif_export.py.
"""

from __future__ import annotations

import hashlib
from typing import Any, Optional

from lxml import etree

from app.models.fmeda_sheet import FmedaRow
from app.services.fmeda_sheet_service import EXTERNAL_LABEL

_NS = "http://www.omg.org/spec/ReqIF/20110401/reqif.xsd"

#: A fixed timestamp for every Identifiable element. A wall-clock LAST-CHANGE
#: would make each export differ from the last even when nothing changed,
#: defeating the diff-stability the deterministic IDENTIFIERs give us.
_FIXED_TIME = "2024-01-01T00:00:00Z"

#: Structural IDENTIFIERs (fixed -- the schema, not the data). Data-derived ids
#: are hashed by _guid so they are stable and unique.
_DT_STRING = "_dt-string"
_SOT_FM = "_sot-fm"
_SOT_SM = "_sot-sm"
_SRT_MIT = "_srt-mitigatedby"
_SPT = "_spt-fmeda"
_SPEC = "_spec-fmeda"
_AD_FM_NAME = "_ad-fm-name"
_AD_FM_TEXT = "_ad-fm-text"
_AD_SM_NAME = "_ad-sm-name"
_AD_SM_TEXT = "_ad-sm-text"

_UNIT = "\x1f"  # unit separator: joins hash key parts so they cannot collide


def _q(tag: str) -> str:
    """A tag in the ReqIF default namespace, the way lxml wants it."""
    return f"{{{_NS}}}{tag}"


def _guid(prefix: str, *parts: str) -> str:
    """A stable IDENTIFIER for a data element: '_<prefix>_<hash of parts>'. The
    leading underscore satisfies ReqIF's rule that an IDENTIFIER start with a
    letter or '_'."""
    digest = hashlib.sha1(_UNIT.join(parts).encode("utf-8")).hexdigest()[:16]
    return f"_{prefix}_{digest}"


def _el(tag: str, *children: etree._Element, **attrs: str) -> etree._Element:
    node = etree.Element(_q(tag))
    for key, value in attrs.items():
        node.set(key, value)
    for child in children:
        node.append(child)
    return node


def _ref(tag: str, ref_id: str) -> etree._Element:
    """A *-REF element whose text is the referenced IDENTIFIER."""
    node = etree.Element(_q(tag))
    node.text = ref_id
    return node


def _string_attr_def(identifier: str, long_name: str) -> etree._Element:
    return _el(
        "ATTRIBUTE-DEFINITION-STRING",
        _el("TYPE", _ref("DATATYPE-DEFINITION-STRING-REF", _DT_STRING)),
        IDENTIFIER=identifier, **{"LAST-CHANGE": _FIXED_TIME, "LONG-NAME": long_name},
    )


def _spec_object_type(identifier: str, long_name: str,
                      name_ad: str, text_ad: str) -> etree._Element:
    return _el(
        "SPEC-OBJECT-TYPE",
        _el("SPEC-ATTRIBUTES",
            _string_attr_def(name_ad, "ReqIF.Name"),
            _string_attr_def(text_ad, "ReqIF.Text")),
        IDENTIFIER=identifier, **{"LAST-CHANGE": _FIXED_TIME, "LONG-NAME": long_name},
    )


def _value(the_value: str, attr_def_id: str) -> etree._Element:
    return _el(
        "ATTRIBUTE-VALUE-STRING",
        _el("DEFINITION", _ref("ATTRIBUTE-DEFINITION-STRING-REF", attr_def_id)),
        **{"THE-VALUE": the_value},
    )


def _spec_object(identifier: str, type_id: str, name_ad: str, text_ad: str,
                 name: str, text: str) -> etree._Element:
    # VALUES then TYPE -- the schema order a strict importer enforces.
    return _el(
        "SPEC-OBJECT",
        _el("VALUES", _value(name, name_ad), _value(text or "", text_ad)),
        _el("TYPE", _ref("SPEC-OBJECT-TYPE-REF", type_id)),
        IDENTIFIER=identifier, **{"LAST-CHANGE": _FIXED_TIME},
    )


def _spec_relation(identifier: str, source_id: str, target_id: str) -> etree._Element:
    return _el(
        "SPEC-RELATION",
        _el("TYPE", _ref("SPEC-RELATION-TYPE-REF", _SRT_MIT)),
        _el("SOURCE", _ref("SPEC-OBJECT-REF", source_id)),
        _el("TARGET", _ref("SPEC-OBJECT-REF", target_id)),
        IDENTIFIER=identifier, **{"LAST-CHANGE": _FIXED_TIME},
    )


def _hierarchy(object_id: str) -> etree._Element:
    return _el(
        "SPEC-HIERARCHY",
        _el("OBJECT", _ref("SPEC-OBJECT-REF", object_id)),
        IDENTIFIER=_guid("h", object_id), **{"LAST-CHANGE": _FIXED_TIME},
    )


def _measure_links(row: FmedaRow, standard: str) -> list[tuple[Optional[str], str]]:
    """The (measure id, stored name) links a row contributes. ISO 26262: the
    residual and the latent measure. IEC 61508 (feature 19): only the safety
    measure of a dangerous row. A safe or no-effect row's measure is N/A
    (D19-4, kept in storage only so a flip back restores it), and 61508 has
    no latent block, so neither may mint a "mitigatedBy" relation."""
    if standard == "IEC61508":
        # An unset class counts as dangerous, the same rule as the metrics
        # (iec61508.failure_class_of): an unassessed row keeps its link.
        if (row.failure_class or "dangerous") != "dangerous":
            return []
        return [(row.residual_safety_measure_id, row.residual_safety_measure_name)]
    return [(row.residual_safety_measure_id, row.residual_safety_measure_name),
            (row.latent_safety_measure_id, row.latent_safety_measure_name)]


def build_reqif(rows: list[FmedaRow],
                safety_measures: list[dict[str, Any]],
                standard: str = "ISO26262") -> bytes:
    """Build the FM->SM ReqIF document as UTF-8 XML bytes. `rows` are the stored
    FmedaRows; `safety_measures` is EffectsRepo.get()['safetyMeasures'] (used to
    resolve a link's measure name/description by id). `standard` is the
    document's safetyStandard; it only changes which measure links a row
    contributes (see _measure_links). Every Failure Mode object is emitted
    either way."""
    sm_by_id = {m.get("id"): m for m in safety_measures if m.get("id")}

    fm_objects: dict[str, dict[str, str]] = {}     # fm_key -> {id, name}
    sm_objects: dict[str, dict[str, str]] = {}     # measure id -> {id, name, text}
    relations: list[dict[str, str]] = []           # {id, source, target}
    seen_relations: set[str] = set()

    for row in rows:
        component = (row.component_name or "").strip()
        # Identity and title are separate (feature batch 13-17): the
        # IDENTIFIER hashes the mode's identity key, so renaming a mode does
        # not mint a new requirement in the target tool, while the title shows
        # the current label. A row stored before the batch has its key
        # backfilled from failureMode, which was the key then, so its
        # IDENTIFIER is exactly what earlier exports produced.
        key = (row.failure_mode_key or row.failure_mode or "").strip()
        label = (row.failure_mode or key).strip()
        if not component and not key:
            continue
        # A pin row (feature 11) is a DIFFERENT failure mode from its
        # siblings on the same part -- two pins of one mode must not dedupe
        # into a single Failure Mode object -- so the pin joins the dedup key
        # and the title whenever the row carries one.
        pin_suffix = _UNIT + str(row.pin) if row.pin is not None else ""
        fm_key = component + _UNIT + key + pin_suffix
        fm_id = (_guid("fm", component, key, str(row.pin))
                 if row.pin is not None else _guid("fm", component, key))
        if fm_key not in fm_objects:
            title = f"{component}: {label}" if component and label else (component or label)
            if row.pin is not None:
                title += f" · pin {row.pin} ({row.pin_net})"
            fm_objects[fm_key] = {"id": fm_id, "name": title,
                                  "text": _fm_text(row)}

        for measure_id, stored_name in _measure_links(row, standard):
            if not measure_id:
                continue
            resolved = sm_by_id.get(measure_id)
            if resolved:
                name = (resolved.get("name") or stored_name or "").strip()
                text = (resolved.get("description") or "").strip()
            else:
                # Deleted measure: fall back to the name frozen on the row.
                name = (stored_name or "").strip()
                text = ""
            if not name:
                # No resolvable measure and no stored name -- skip rather than
                # emit a relation to a nameless object.
                continue
            object_id = _guid("sm", measure_id)
            if measure_id not in sm_objects:
                sm_objects[measure_id] = {"id": object_id, "name": name, "text": text}
            # Dedupe the same FM->SM pair reached from multiple rows/effects.
            relation_id = _guid("rel", fm_key, measure_id)
            if relation_id in seen_relations:
                continue
            seen_relations.add(relation_id)
            relations.append({"id": relation_id, "source": fm_id, "target": object_id})

    # -- assemble the document, in strict schema order -----------------------
    datatypes = _el(
        "DATATYPES",
        _el("DATATYPE-DEFINITION-STRING",
            IDENTIFIER=_DT_STRING,
            **{"LAST-CHANGE": _FIXED_TIME, "LONG-NAME": "String",
               "MAX-LENGTH": "100000"}),
    )

    spec_types = _el(
        "SPEC-TYPES",
        _spec_object_type(_SOT_FM, "Failure Mode", _AD_FM_NAME, _AD_FM_TEXT),
        _spec_object_type(_SOT_SM, "Safety Measure", _AD_SM_NAME, _AD_SM_TEXT),
        _el("SPEC-RELATION-TYPE", IDENTIFIER=_SRT_MIT,
            **{"LAST-CHANGE": _FIXED_TIME, "LONG-NAME": "mitigatedBy"}),
        _el("SPECIFICATION-TYPE", IDENTIFIER=_SPT,
            **{"LAST-CHANGE": _FIXED_TIME, "LONG-NAME": "FMEDA Module"}),
    )

    spec_objects = _el("SPEC-OBJECTS")
    for fm in fm_objects.values():
        spec_objects.append(_spec_object(
            fm["id"], _SOT_FM, _AD_FM_NAME, _AD_FM_TEXT, fm["name"], fm["text"]))
    for sm in sm_objects.values():
        spec_objects.append(_spec_object(
            sm["id"], _SOT_SM, _AD_SM_NAME, _AD_SM_TEXT, sm["name"], sm["text"]))

    spec_relations = _el("SPEC-RELATIONS")
    for rel in relations:
        spec_relations.append(_spec_relation(rel["id"], rel["source"], rel["target"]))

    children = _el("CHILDREN")
    for fm in fm_objects.values():
        children.append(_hierarchy(fm["id"]))
    for sm in sm_objects.values():
        children.append(_hierarchy(sm["id"]))
    specification = _el(
        "SPECIFICATION",
        _el("TYPE", _ref("SPECIFICATION-TYPE-REF", _SPT)),
        children,
        IDENTIFIER=_SPEC,
        **{"LAST-CHANGE": _FIXED_TIME, "LONG-NAME": "FMEDA Module"},
    )
    specifications = _el("SPECIFICATIONS", specification)

    content = _el("REQ-IF-CONTENT", datatypes, spec_types, spec_objects,
                  spec_relations, specifications)

    header = _el(
        "REQ-IF-HEADER",
        _el_text("CREATION-TIME", _FIXED_TIME),
        _el_text("REQ-IF-TOOL-ID", "SLIKWORKS SB-FMEDA"),
        _el_text("REQ-IF-VERSION", "1.0"),
        _el_text("SOURCE-TOOL-ID", "SLIKWORKS SB-FMEDA"),
        _el_text("TITLE", "FMEDA Failure Mode to Safety Measure links"),
        IDENTIFIER="_reqif-header",
    )

    root = etree.Element(_q("REQ-IF"), nsmap={None: _NS})
    root.append(_el("THE-HEADER", header))
    root.append(_el("CORE-CONTENT", content))

    return etree.tostring(root, xml_declaration=True, encoding="UTF-8",
                          pretty_print=True)


def _fm_text(row: FmedaRow) -> str:
    """A Failure Mode object's ReqIF.Text: the mode's description, where it
    came from when the user changed it, and the user's note (F13 D3). Empty
    for an untouched standard mode, so an unchanged sheet exports exactly as
    before."""
    lines: list[str] = []
    if row.mode_description:
        lines.append(row.mode_description.strip())
    if row.mode_source != "standard":
        lines.append(f"Source: {row.mode_source}")
    if row.mode_note:
        lines.append(f"Note: {row.mode_note.strip()}")
    if row.external:
        lines.append(f"Scope: {EXTERNAL_LABEL}")
    return "\n".join(line for line in lines if line)


def _el_text(tag: str, text: str) -> etree._Element:
    node = etree.Element(_q(tag))
    node.text = text
    return node
