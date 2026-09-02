# tests/test_reqif_import.py
"""Feature 4, Part A -- the ReqIF import parser (app/services/reqif_import.py).

Pure: parse_reqif_content() takes XML text and returns candidate lists, so these
run with no app and no database. Uses the export builder to produce a realistic
file and asserts classification, field extraction and the error path.
"""
from __future__ import annotations

import pytest

from app.services.reqif_import import ReqifParseError, parse_reqif_content

pytest.importorskip("reqif")


def _reqif_with(types_and_objects: str) -> str:
    """A minimal but schema-valid ReqIF wrapping the given SPEC-TYPES /
    SPEC-OBJECTS body."""
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<REQ-IF xmlns="http://www.omg.org/spec/ReqIF/20110401/reqif.xsd">'
        '<THE-HEADER><REQ-IF-HEADER IDENTIFIER="_h">'
        '<CREATION-TIME>2024-01-01T00:00:00Z</CREATION-TIME>'
        '<REQ-IF-VERSION>1.0</REQ-IF-VERSION><SOURCE-TOOL-ID>x</SOURCE-TOOL-ID>'
        '<TITLE>t</TITLE></REQ-IF-HEADER></THE-HEADER>'
        '<CORE-CONTENT><REQ-IF-CONTENT>'
        '<DATATYPES><DATATYPE-DEFINITION-STRING IDENTIFIER="_dt" '
        'LAST-CHANGE="2024-01-01T00:00:00Z" LONG-NAME="s" MAX-LENGTH="1000"/></DATATYPES>'
        + types_and_objects +
        '</REQ-IF-CONTENT></CORE-CONTENT></REQ-IF>'
    )


_SAMPLE = _reqif_with(
    '<SPEC-TYPES>'
    '<SPEC-OBJECT-TYPE IDENTIFIER="_se" LAST-CHANGE="2024-01-01T00:00:00Z" LONG-NAME="System Effect">'
    '<SPEC-ATTRIBUTES>'
    '<ATTRIBUTE-DEFINITION-STRING IDENTIFIER="_n" LAST-CHANGE="2024-01-01T00:00:00Z" LONG-NAME="ReqIF.Name">'
    '<TYPE><DATATYPE-DEFINITION-STRING-REF>_dt</DATATYPE-DEFINITION-STRING-REF></TYPE></ATTRIBUTE-DEFINITION-STRING>'
    '<ATTRIBUTE-DEFINITION-STRING IDENTIFIER="_d" LAST-CHANGE="2024-01-01T00:00:00Z" LONG-NAME="ReqIF.Text">'
    '<TYPE><DATATYPE-DEFINITION-STRING-REF>_dt</DATATYPE-DEFINITION-STRING-REF></TYPE></ATTRIBUTE-DEFINITION-STRING>'
    '</SPEC-ATTRIBUTES></SPEC-OBJECT-TYPE>'
    '<SPEC-OBJECT-TYPE IDENTIFIER="_sm" LAST-CHANGE="2024-01-01T00:00:00Z" LONG-NAME="Safety Measure">'
    '<SPEC-ATTRIBUTES>'
    '<ATTRIBUTE-DEFINITION-STRING IDENTIFIER="_n2" LAST-CHANGE="2024-01-01T00:00:00Z" LONG-NAME="ReqIF.Name">'
    '<TYPE><DATATYPE-DEFINITION-STRING-REF>_dt</DATATYPE-DEFINITION-STRING-REF></TYPE></ATTRIBUTE-DEFINITION-STRING>'
    '</SPEC-ATTRIBUTES></SPEC-OBJECT-TYPE>'
    '</SPEC-TYPES>'
    '<SPEC-OBJECTS>'
    '<SPEC-OBJECT IDENTIFIER="_o1" LAST-CHANGE="2024-01-01T00:00:00Z"><VALUES>'
    '<ATTRIBUTE-VALUE-STRING THE-VALUE="Loss of steering"><DEFINITION>'
    '<ATTRIBUTE-DEFINITION-STRING-REF>_n</ATTRIBUTE-DEFINITION-STRING-REF></DEFINITION></ATTRIBUTE-VALUE-STRING>'
    '<ATTRIBUTE-VALUE-STRING THE-VALUE="vehicle level"><DEFINITION>'
    '<ATTRIBUTE-DEFINITION-STRING-REF>_d</ATTRIBUTE-DEFINITION-STRING-REF></DEFINITION></ATTRIBUTE-VALUE-STRING>'
    '</VALUES><TYPE><SPEC-OBJECT-TYPE-REF>_se</SPEC-OBJECT-TYPE-REF></TYPE></SPEC-OBJECT>'
    '<SPEC-OBJECT IDENTIFIER="_o2" LAST-CHANGE="2024-01-01T00:00:00Z"><VALUES>'
    '<ATTRIBUTE-VALUE-STRING THE-VALUE="Watchdog"><DEFINITION>'
    '<ATTRIBUTE-DEFINITION-STRING-REF>_n2</ATTRIBUTE-DEFINITION-STRING-REF></DEFINITION></ATTRIBUTE-VALUE-STRING>'
    '</VALUES><TYPE><SPEC-OBJECT-TYPE-REF>_sm</SPEC-OBJECT-TYPE-REF></TYPE></SPEC-OBJECT>'
    '</SPEC-OBJECTS>'
)


def test_classifies_system_effect_and_safety_measure():
    result = parse_reqif_content(_SAMPLE)
    assert len(result["systemEffects"]) == 1
    assert len(result["safetyMeasures"]) == 1

    se = result["systemEffects"][0]
    assert se["title"] == "Loss of steering"
    assert se["description"] == "vehicle level"
    assert se["source"] == "reqif"
    assert se["id"].startswith("se_")
    assert se["linkedFmeaEffectId"] is None

    sm = result["safetyMeasures"][0]
    assert sm["name"] == "Watchdog"
    assert sm["source"] == "reqif"
    assert sm["id"].startswith("sm_")


def test_unrecognised_type_defaults_to_system_effect():
    # An object whose type is neither "measure" nor "effect" falls back to a
    # system effect (the lenient default the user reviews).
    doc = _reqif_with(
        '<SPEC-TYPES>'
        '<SPEC-OBJECT-TYPE IDENTIFIER="_t" LAST-CHANGE="2024-01-01T00:00:00Z" LONG-NAME="Widget">'
        '<SPEC-ATTRIBUTES>'
        '<ATTRIBUTE-DEFINITION-STRING IDENTIFIER="_n" LAST-CHANGE="2024-01-01T00:00:00Z" LONG-NAME="ReqIF.Name">'
        '<TYPE><DATATYPE-DEFINITION-STRING-REF>_dt</DATATYPE-DEFINITION-STRING-REF></TYPE></ATTRIBUTE-DEFINITION-STRING>'
        '</SPEC-ATTRIBUTES></SPEC-OBJECT-TYPE>'
        '</SPEC-TYPES>'
        '<SPEC-OBJECTS>'
        '<SPEC-OBJECT IDENTIFIER="_o" LAST-CHANGE="2024-01-01T00:00:00Z"><VALUES>'
        '<ATTRIBUTE-VALUE-STRING THE-VALUE="Mystery"><DEFINITION>'
        '<ATTRIBUTE-DEFINITION-STRING-REF>_n</ATTRIBUTE-DEFINITION-STRING-REF></DEFINITION></ATTRIBUTE-VALUE-STRING>'
        '</VALUES><TYPE><SPEC-OBJECT-TYPE-REF>_t</SPEC-OBJECT-TYPE-REF></TYPE></SPEC-OBJECT>'
        '</SPEC-OBJECTS>'
    )
    result = parse_reqif_content(doc)
    assert [e["title"] for e in result["systemEffects"]] == ["Mystery"]
    assert result["safetyMeasures"] == []


def test_bad_input_raises_reqif_parse_error():
    with pytest.raises(ReqifParseError):
        parse_reqif_content("this is not reqif at all")
