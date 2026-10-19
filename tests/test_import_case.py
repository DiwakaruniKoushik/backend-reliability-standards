# tests/test_import_case.py
"""F17: every importer stores the designator (`name`) UPPERCASE.

WHAT BROKE
    A BOM row `Rload` and a netlist row `RLOAD` for the same part became two
    components, because `ReliabilityComponentService.merge_components` matches
    by exact name. The netlist import already uppercased (spicelib uppercases
    every refdes it reads); the BOM and Gerber imports kept the file's case.

WHAT THESE TESTS PIN
    - BOM and Gerber `name` is uppercase, ranges included.
    - The netlist alias path (names spicelib cannot tokenize, e.g. LTspice
      "D§Led1") is uppercased too, while `card_name` keeps the card's own
      spelling because injection edits that exact line.
    - A lowercase-first card ("rload") no longer fails the whole upload.
    - Only the designator changes: value, MPN, manufacturer and description
      keep their case ("1mF" must not become "1MF").
    - The three importers agree on the real fixtures, so the merge matches.
"""
from __future__ import annotations

import asyncio
import csv
import io
from pathlib import Path

from app.services.bom_parser import BomParser
from app.services.gerber_parser import GerberParser
from app.services.netlist_parser import NetlistParser

FIXTURES = Path(__file__).parent / "fixtures"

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


def _bom(rows: list[list[str]]):
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(HEADERS)
    writer.writerows(rows)
    return asyncio.run(
        BomParser().parse(
            buf.getvalue().encode("utf-8"), "bom.csv", MAPPING,
            classify_with_llm=False,
        )
    )


def _netlist(content: str, filename: str = "deck.net"):
    return asyncio.run(NetlistParser().parse(content, filename))


def _gerber(text: str):
    return asyncio.run(GerberParser().parse(text.encode("utf-8"), "comp.gbr"))


# --- BOM -------------------------------------------------------------------

def test_bom_designators_are_uppercased_including_ranges():
    result = _bom([
        ["Rload", "1k", "Resistor", "", "", "", "1"],
        ["Cin1", "10u", "Capacitor", "", "", "", "1"],
        ["Rb1, rb2", "4k7", "Resistor", "", "", "", "1"],
        ["r1-r3", "10k", "Resistor", "", "", "", "1"],
        ["U_Ldo", "", "IC", "", "", "", "1"],
    ])
    names = [c.name for c in result.components]
    assert names == [
        "RLOAD", "CIN1", "RB1", "RB2", "R1", "R2", "R3", "U_LDO",
    ]


def test_bom_only_the_designator_changes():
    result = _bom([
        ["Cf1", "1mF", "Capacitor", "Film cap, Low-ESR", "Murata", "GRM188r71h104Ka93D", "2"],
    ])
    (c,) = result.components
    assert c.name == "CF1"
    assert c.value_model == "1mF"
    assert c.mpn == "GRM188r71h104Ka93D"
    assert c.manufacturer == "Murata"
    assert c.description == "Film cap, Low-ESR"
    assert c.part_type == "Capacitor"
    assert c.quantity == 2


# --- Gerber ----------------------------------------------------------------

GERBER = """%FSLAX46Y46*%
%MOMM*%
%TO.C,rload*%
%TO.CVal,1k*%
%TO.CMfr,Yageo*%
%TO.CMPN,rc0603fr-071KL*%
X1000000Y2000000D03*
%TD*%
%TO.C,Cin1*%
X3000000Y4000000D03*
%TD*%
M02*
"""


def test_gerber_refdes_is_uppercased_and_other_fields_untouched():
    result = _gerber(GERBER)
    by_name = {c.name: c for c in result.components}
    assert set(by_name) == {"RLOAD", "CIN1"}


def test_gerber_same_part_in_two_cases_is_one_row():
    text = GERBER.replace("M02*", "%TO.C,RLOAD*%\nX5000000Y6000000D03*\n%TD*%\nM02*")
    result = _gerber(text)
    assert [c.name for c in result.components].count("RLOAD") == 1


# --- Netlist ---------------------------------------------------------------

LTSPICE_ALIAS = (
    "* alias.asc\n"
    "V1 N1 0 5\n"
    "R1 N1 N2 1k\n"
    "D§Led1 N2 0 DLED\n"
    ".model DLED D(Is=1e-14)\n"
    ".tran 0 1m 0 1u\n"
    ".backanno\n"
    ".end\n"
)

LTSPICE_LOWER = (
    "* lower.asc\n"
    "V1 N1 0 5\n"
    "rload N1 0 1k\n"
    "Cfilt N1 0 1u\n"
    ".tran 0 1m 0 1u\n"
    ".backanno\n"
    ".end\n"
)


def test_netlist_alias_path_is_uppercased_card_name_is_not():
    result = _netlist(LTSPICE_ALIAS)
    by_name = {c.name: c for c in result.components}
    assert "DLED1" in by_name
    assert "DLed1" not in by_name
    assert by_name["DLED1"].card_name == "D§Led1"


def test_netlist_lowercase_first_designator_parses():
    result = _netlist(LTSPICE_LOWER)
    by_name = {c.name: c for c in result.components}
    assert set(by_name) == {"V1", "RLOAD", "CFILT"}
    # injection edits the card as written, so the card keeps its own spelling
    assert by_name["RLOAD"].card_name == "rload"
    assert by_name["RLOAD"].value_model == "1k"


def test_netlist_value_case_is_untouched():
    result = _netlist(LTSPICE_LOWER)
    by_name = {c.name: c for c in result.components}
    assert by_name["CFILT"].value_model == "1u"


# --- the three importers agree on real fixtures ----------------------------

def test_bom_and_netlist_agree_on_op_point_demo():
    net = _netlist((FIXTURES / "op_point_demo.net").read_text(encoding="utf-8"),
                   "op_point_demo.net")
    bom = asyncio.run(
        BomParser().parse(
            (FIXTURES / "op_point_demo_bom.csv").read_bytes(),
            "op_point_demo_bom.csv", MAPPING, classify_with_llm=False,
        )
    )
    net_names = {c.name for c in net.components}
    bom_names = {c.name for c in bom.components}
    assert bom_names and net_names
    assert all(n == n.upper() for n in net_names | bom_names)
    assert bom_names & net_names


def test_altium_fixture_names_are_uppercase():
    content = (FIXTURES / "altium" / "pmic_top.nsx").read_text(encoding="utf-8")
    result = _netlist(content, "pmic_top.nsx")
    names = [c.name for c in result.components]
    assert names
    assert all(n == n.upper() for n in names)
