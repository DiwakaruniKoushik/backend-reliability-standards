# tests/test_bom_parser.py
"""
Unit tests for app/services/bom_parser.py -- no Mongo, no live Anthropic key.

Builds sample .csv and .xlsx BOMs in-memory (openpyxl Workbook -> BytesIO / csv
-> StringIO -> bytes) and drives BomParser.parse() directly. Covers:
  - the caller-confirmed column mapping is applied to every field
  - grouped designators ("R1,R2,R3") expand to one payload per designator
  - range designators ("R1-R3") expand the same way
  - a quantity WITHOUT designators becomes a multiplier on one payload
  - a blank RefDes/name is skipped (never raises) and is reported
  - the deterministic Part-Type synonym table sets parsed_family/
    parsed_base_class without ever calling the LLM
  - the LLM classification path, with app.services.bom_parser.complete_json
    monkeypatched (same pattern as tests/test_fmeda_ai.py) -- never touches a
    real Anthropic key
"""
from __future__ import annotations

import asyncio
import csv as csv_module
import io

import pytest
from openpyxl import Workbook

import app.services.bom_parser as bom_module
from app.services.bom_parser import BomParseError, BomParser
from app.services.llm_client import LLMNotConfiguredError

# Our fields -> the sample file's own column headers (deliberately NOT the
# same text as our field names, so a passing test proves the mapping is doing
# real work rather than a lucky identity match).
MAPPING = {
    "name": "RefDes",
    "valueModel": "Value",
    "partType": "Part Type",
    "description": "Description",
    "manufacturer": "Manufacturer",
    "mpn": "MPN",
    "quantity": "Qty",
}
HEADERS = ["RefDes", "Value", "Part Type", "Description", "Manufacturer", "MPN", "Qty"]


def _row(name="R1", value="10K", part_type="Resistor", desc="", mfr="", mpn="", qty=""):
    return [name, value, part_type, desc, mfr, mpn, qty]


def _csv_bytes(rows: list[list[str]]) -> bytes:
    buf = io.StringIO()
    writer = csv_module.writer(buf)
    writer.writerow(HEADERS)
    writer.writerows(rows)
    return buf.getvalue().encode("utf-8")


def _xlsx_bytes(rows: list[list]) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.append(HEADERS)
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def stub_llm(monkeypatch, payload):
    """Same shape as tests/test_fmeda_ai.py's stub(): replace complete_json in
    THIS module's namespace (where bom_parser imported it), so no real
    Anthropic call is ever made and no API key is required."""

    async def fake(prompt, *, system=None, max_tokens=1024):
        fake.prompt = prompt
        fake.system = system
        return payload

    monkeypatch.setattr(bom_module, "complete_json", fake)
    return fake


def _parse(content: bytes, filename: str, mapping: dict = MAPPING):
    return asyncio.run(BomParser().parse(content, filename, mapping))


# --- column mapping ------------------------------------------------------

def test_column_mapping_is_applied_csv():
    content = _csv_bytes([
        _row(name="R1", value="10K", part_type="Resistor", desc="film resistor",
             mfr="Yageo", mpn="RC0603FR-0710KL", qty="1"),
    ])
    result = _parse(content, "bom.csv")
    assert len(result.components) == 1
    c = result.components[0]
    assert c.name == "R1"
    assert c.value_model == "10K"
    assert c.part_type == "Resistor"
    assert c.description == "film resistor"
    assert c.manufacturer == "Yageo"
    assert c.mpn == "RC0603FR-0710KL"
    assert c.quantity == 1


def test_column_mapping_is_applied_xlsx():
    content = _xlsx_bytes([
        _row(name="C1", value="100nF", part_type="Capacitor", mfr="Murata",
             mpn="GRM188R71H104KA93D"),
    ])
    result = _parse(content, "bom.xlsx")
    assert len(result.components) == 1
    c = result.components[0]
    assert c.name == "C1"
    assert c.value_model == "100nF"
    assert c.manufacturer == "Murata"
    assert c.mpn == "GRM188R71H104KA93D"


def test_a_field_left_unmapped_is_simply_absent():
    partial_mapping = {"name": "RefDes", "partType": "Part Type"}
    content = _csv_bytes([_row(name="R1", mfr="Yageo")])
    result = _parse(content, "bom.csv", partial_mapping)
    c = result.components[0]
    assert c.name == "R1"
    assert c.manufacturer is None  # mapping never pointed at the Manufacturer column


# --- expansion -------------------------------------------------------------

def test_multi_refdes_expansion_produces_one_payload_per_designator():
    content = _csv_bytes([_row(name="R1,R2,R3", part_type="Resistor", qty="9")])
    result = _parse(content, "bom.csv")
    names = sorted(c.name for c in result.components)
    assert names == ["R1", "R2", "R3"]
    # Qty is NOT applied as a multiplier when designators are explicit --
    # each expanded row already represents exactly one physical part.
    assert all(c.quantity == 1 for c in result.components)


def test_range_designators_expand_the_same_way():
    content = _csv_bytes([_row(name="R1-R3", part_type="Resistor")])
    result = _parse(content, "bom.csv")
    names = sorted(c.name for c in result.components)
    assert names == ["R1", "R2", "R3"]
    assert all(c.quantity == 1 for c in result.components)


def test_mixed_comma_and_range_tokens_all_expand():
    content = _csv_bytes([_row(name="R1, R3-R4", part_type="Resistor")])
    result = _parse(content, "bom.csv")
    names = sorted(c.name for c in result.components)
    assert names == ["R1", "R3", "R4"]


def test_quantity_without_designators_becomes_a_multiplier():
    content = _csv_bytes([_row(name="U7", part_type="IC", qty="5")])
    result = _parse(content, "bom.csv")
    assert len(result.components) == 1
    assert result.components[0].name == "U7"
    assert result.components[0].quantity == 5


def test_quantity_multiplier_also_works_from_an_xlsx_numeric_cell():
    # openpyxl round-trips a bare number as int/float, not the string "5" the
    # CSV path produces -- exercise that path explicitly.
    wb = Workbook()
    ws = wb.active
    ws.append(HEADERS)
    ws.append(["U9", "", "IC", "", "", "", 5])
    buf = io.BytesIO()
    wb.save(buf)
    result = _parse(buf.getvalue(), "bom.xlsx")
    assert result.components[0].quantity == 5


def test_quantity_defaults_to_one_when_blank_or_missing():
    content = _csv_bytes([_row(name="U8", part_type="IC", qty="")])
    result = _parse(content, "bom.csv")
    assert result.components[0].quantity == 1


# --- required name -----------------------------------------------------------

def test_blank_refdes_is_skipped_not_raised():
    content = _csv_bytes([
        _row(name="", part_type="Resistor"),
        _row(name="R9", part_type="Resistor"),
    ])
    result = _parse(content, "bom.csv")
    assert len(result.components) == 1
    assert result.components[0].name == "R9"
    assert len(result.skipped) == 1
    assert result.skipped[0]["reason"] == "missing RefDes/name"
    assert any("skipped" in w.lower() for w in result.warnings)


def test_a_bom_with_only_blank_names_yields_no_components_and_no_crash():
    content = _csv_bytes([_row(name=""), _row(name="   ")])
    result = _parse(content, "bom.csv")
    assert result.components == []
    assert len(result.skipped) == 2


# --- deterministic classification ---------------------------------------------

def test_deterministic_classification_sets_family_and_base_class():
    content = _csv_bytes([_row(name="R1", part_type="Resistor")])
    result = _parse(content, "bom.csv")
    c = result.components[0]
    assert c.family == "resistor"
    assert c.base_class == "resistor"
    assert c.family_source == "deterministic"
    assert c.base_class_source == "deterministic"
    assert c.needs_review is False

    payload = c.to_draft_payload()
    assert payload["request"]["parsed_family"] == "resistor"
    assert payload["request"]["parsed_base_class"] == "resistor"
    assert payload["request"]["needs_review"] is False
    # Envelope fields the future import route reads straight off the payload.
    assert payload["name"] == "R1"
    assert payload["quantity"] == 1


def test_deterministic_lookup_is_case_and_whitespace_insensitive():
    content = _csv_bytes([_row(name="C1", part_type="  CAPACITOR  ")])
    result = _parse(content, "bom.csv")
    c = result.components[0]
    assert c.family == "capacitor"
    assert c.base_class == "capacitor"


def test_deterministic_rows_never_call_the_llm(monkeypatch):
    def boom(*_a, **_kw):
        raise AssertionError("the LLM must not be called when every row is deterministic")

    monkeypatch.setattr(bom_module, "complete_json", boom)
    content = _csv_bytes([_row(name="R1", part_type="Resistor"),
                           _row(name="C1", part_type="Capacitor")])
    result = _parse(content, "bom.csv")
    assert {c.family_source for c in result.components} == {"deterministic"}


def test_a_part_type_resolved_on_only_one_axis_still_needs_review():
    # "lamp" is family-only in the synonym table (62380 has no lamp class).
    content = _csv_bytes([_row(name="DS1", part_type="Lamp")])
    result = _parse(content, "bom.csv")
    c = result.components[0]
    assert c.family == "lamp"
    assert c.base_class is None
    assert c.needs_review is True


# --- LLM classification (mocked -- no live API key required) -----------------

def test_llm_classification_used_for_an_unmatched_part_type(monkeypatch):
    fake = stub_llm(monkeypatch, [{"name": "X1", "family": "ic", "base_class": "ic"}])
    content = _csv_bytes([_row(name="X1", part_type="Frobnicator Module",
                                desc="programmable frobnicator", mpn="FRB-1")])
    result = _parse(content, "bom.csv")
    c = result.components[0]
    assert c.family == "ic"
    assert c.base_class == "ic"
    assert c.family_source == "llm"
    assert c.base_class_source == "llm"
    assert c.needs_review is False
    # Fed Part Type + Description + MPN + Value, per feature-01-bom-upload.md.
    assert "Frobnicator Module" in fake.prompt
    assert "programmable frobnicator" in fake.prompt
    assert "FRB-1" in fake.prompt


def test_llm_unknown_response_leaves_the_row_needing_review(monkeypatch):
    stub_llm(monkeypatch, [{"name": "X2", "family": "unknown", "base_class": "unknown"}])
    content = _csv_bytes([_row(name="X2", part_type="Mystery Part")])
    result = _parse(content, "bom.csv")
    c = result.components[0]
    assert c.family is None
    assert c.base_class is None
    assert c.needs_review is True
    assert c.review_reason is not None


def test_llm_partial_answer_is_kept_on_the_axis_it_resolved(monkeypatch):
    # Mirrors netlist_parser's own half-hinted-row behaviour: the model may
    # answer one axis confidently and not the other.
    stub_llm(monkeypatch, [{"name": "X4", "family": "ic", "base_class": "unknown"}])
    content = _csv_bytes([_row(name="X4", part_type="Mystery IC-ish Thing")])
    result = _parse(content, "bom.csv")
    c = result.components[0]
    assert c.family == "ic"
    assert c.base_class is None
    assert c.needs_review is True


def test_llm_not_configured_flags_rows_without_raising(monkeypatch):
    async def boom(prompt, *, system=None, max_tokens=1024):
        raise LLMNotConfiguredError("ANTHROPIC_API_KEY is not set")

    monkeypatch.setattr(bom_module, "complete_json", boom)
    content = _csv_bytes([_row(name="X3", part_type="Mystery Part")])
    result = _parse(content, "bom.csv")
    c = result.components[0]
    assert c.needs_review is True
    assert "ANTHROPIC_API_KEY" in (c.review_reason or "")
    assert any("ANTHROPIC_API_KEY" in w for w in result.warnings)


def test_a_failed_llm_call_flags_rather_than_raises(monkeypatch):
    async def boom(prompt, *, system=None, max_tokens=1024):
        raise RuntimeError("rate limited")

    monkeypatch.setattr(bom_module, "complete_json", boom)
    content = _csv_bytes([_row(name="X5", part_type="Mystery Part")])
    result = _parse(content, "bom.csv")
    c = result.components[0]
    assert c.needs_review is True
    assert any("classification failed" in w.lower() for w in result.warnings)


# --- file type handling --------------------------------------------------

def test_unsupported_file_extension_raises_bom_parse_error():
    with pytest.raises(BomParseError):
        _parse(b"whatever bytes", "bom.txt")


def test_empty_csv_raises_bom_parse_error():
    with pytest.raises(BomParseError):
        _parse(_csv_bytes([]), "bom.csv")  # header only, no data rows


# --- description hint (feature 7, D10) -----------------------------------------

def test_description_travels_as_a_draft_request_hint():
    content = _csv_bytes([_row(name="C1", value="100nF", part_type="Capacitor",
                               desc="Film capacitor MKT 63V")])
    payload = _parse(content, "bom.csv").components[0].to_draft_payload()
    assert payload["request"]["bom_description"] == "Film capacitor MKT 63V"


def test_blank_description_adds_no_hint():
    content = _csv_bytes([_row(name="R1")])
    payload = _parse(content, "bom.csv").components[0].to_draft_payload()
    assert "bom_description" not in payload["request"]

# --- rating columns + classify_with_llm (feature 8) ----------------------------

def test_rating_columns_are_read_when_mapped():
    buf = io.StringIO()
    writer = csv_module.writer(buf)
    writer.writerow(HEADERS + ["Voltage", "Dielectric"])
    writer.writerow(_row(name="C1", value="100nF", part_type="Capacitor") + ["50V", "X7R"])
    mapping = {**MAPPING, "ratedVoltage": "Voltage", "dielectric": "Dielectric"}
    [c] = _parse(buf.getvalue().encode("utf-8"), "bom.csv", mapping).components
    assert (c.rated_voltage, c.dielectric, c.rated_power) == ("50V", "X7R", None)
    assert "rated_voltage" not in c.to_draft_payload()["request"]   # never stored as such


def test_classify_with_llm_false_never_calls_the_classifier(monkeypatch):
    fake = stub_llm(monkeypatch, [])
    fake.prompt = None
    content = _csv_bytes([_row(name="U9", value="X", part_type="Widget")])
    result = asyncio.run(BomParser().parse(content, "bom.csv", MAPPING, classify_with_llm=False))
    assert fake.prompt is None
    assert result.components[0].needs_review is True
    assert not any("need a component type" in w for w in result.warnings)
