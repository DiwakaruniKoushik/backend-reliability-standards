# tests/test_op_probes.py
from pathlib import Path

from app.services.operating_point.probes import build_probes
from app.services.simulators.registry import get

NET = (Path(__file__).parent / "fixtures" / "op_point_demo.net").read_text()


def _probes():
    return build_probes(NET, get("ltspice").dialect)


def test_every_part_gets_a_probe_by_its_card_letter():
    probes, save_all = _probes()
    by = {p.card: p for p in probes}
    assert by["R1"].kind == "two" and by["R1"].nodes == {"a": "vcc", "b": "c"}
    assert by["R1"].currents == {"a": "I(R1)"} and by["R1"].requests == ["I(R1)"] and by["R1"].power is None
    assert by["Q1"].kind == "bjt" and by["Q1"].nodes == {"c": "c", "b": "b", "e": "0"}
    assert by["Q1"].currents == {"c": "Ic(Q1)", "b": "Ib(Q1)"}
    assert by["M1"].kind == "fet" and by["M1"].currents == {"d": "Id(M1)"}
    assert "V1" not in by and "V2" not in by          # sources are not parts
    assert save_all is True                             # XU1 has an inline .subckt


def test_an_inline_subcircuit_gets_named_pins_currents_and_its_supply_pair():
    probes, _ = _probes()
    u1 = next(p for p in probes if p.card == "XU1")
    assert u1.kind == "ic" and u1.pin_names_known
    assert u1.nodes == {"vcc": "vcc", "gnd": "0", "out": "a"}
    assert u1.currents == {"vcc": "Ix(xu1:vcc)", "gnd": "Ix(xu1:gnd)", "out": "Ix(xu1:out)"}
    assert u1.supply == ["vcc", "gnd"]


def test_a_library_subcircuit_has_positional_pins_and_no_save_all():
    net = "* t\nV1 a 0 5\nXU2 a 0 b OPAMP\n.lib opamp.lib\n.tran 1m\n.end\n"
    probes, save_all = build_probes(net, get("ltspice").dialect)
    u2 = probes[0]
    assert u2.nodes == {"p1": "a", "p2": "0", "p3": "b"} and not u2.pin_names_known
    assert u2.currents == {} and u2.supply is None and save_all is False

def test_altium_probes_use_schematic_names_its_power_wave_and_skip_ic_currents():
    net = (Path(__file__).parent / "fixtures" / "altium" / "op_point_demo.nsx").read_text()
    probes, save_all = build_probes(net, get("altium").dialect)
    by = {p.ref: p for p in probes}
    assert by["R1"].card == "RR1" and by["R1"].currents == {"a": "i(r1)"}
    assert by["R1"].power == "p(r1)" and by["R1"].requests == ["i(R1)", "R1[p]"]
    assert by["Q1"].requests == ["Q1[ic]", "Q1[ib]", "Q1[p]"] and by["Q1"].power == "p(q1)"
    assert by["M1"].currents == {"d": "id(m1)"}
    assert by["D1"].requests == ["D1[id]", "D1[p]"] and by["D1"].currents == {"a": "id(d1)"}
    assert by["U1"].kind == "ic" and by["U1"].currents == {} and by["U1"].power is None
    assert by["U1"].supply == ["vcc", "gnd"]          # pin names still come from the inline .SUBCKT
    assert save_all is False


def test_altium_parts_whose_designator_lacks_the_spice_letter_are_probed_by_schematic_name():
    net = ("opspike\n.options MixedSimGenerated\nVV1 VCC 0 12\nRR1 VCC A 1K\n"
           "DLED1 A 0 DX\nQTR1 VCC B 0 QN\nRR2 VCC B 100K\n.MODEL DX D\n"
           ".MODEL QN NPN(BF=100)\n.TRAN 1E-5 1E-3\n.END\n")
    by = {p.ref: p for p in build_probes(net, get("altium").dialect)[0]}
    assert by["LED1"].card == "DLED1" and by["LED1"].requests == ["LED1[id]", "LED1[p]"]
    assert by["LED1"].currents == {"a": "id(led1)"}
    assert by["TR1"].card == "QTR1" and by["TR1"].requests == ["TR1[ic]", "TR1[ib]", "TR1[p]"]
