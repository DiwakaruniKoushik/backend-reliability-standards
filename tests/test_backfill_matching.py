# tests/test_backfill_matching.py
"""Feature 10, D11: how a run's `opPoint` keys are lined up with BOM rows
(backfill_service's probe index) -- pure, no Mongo."""
from app.models.operating_point import OpProbe
from app.services.backfill_service import _probe_index, with_instance_names

TWO = {"kind": "two", "q": {"u.peak": 12.0}}
IC = {"kind": "ic", "q": {"supply.avg": 5.0}}


def test_an_exact_designator_wins_over_a_stripped_alias():
    """`XC1` is also indexed as `c1` (LTspice's subcircuit X), but a probe
    literally named `C1` must still own that key -- whatever order the run's
    map lists them in."""
    index = _probe_index({"XC1": IC, "C1": TWO})
    assert index["c1"] == ("C1", TWO)
    assert index["xc1"] == ("XC1", IC)
    assert _probe_index({"C1": TWO, "XC1": IC})["c1"] == ("C1", TWO)


def test_an_ltspice_instance_name_after_the_section_sign_matches_the_bom():
    """LTspice writes `D§LED1` when an instance name does not start with its
    SPICE letter. spicelib's refdes drops the `§` (the probe ref is `DLED1`);
    the BOM names the part `LED1`, the name after the `§`."""
    probe = OpProbe(ref="DLED1", card="D§LED1", kind="two", nodes={"a": "a", "b": "0"})
    plain = OpProbe(ref="R1", card="R1", kind="two", nodes={"a": "a", "b": "0"})
    op = with_instance_names({"DLED1": dict(TWO), "R1": dict(TWO)}, [probe, plain])
    assert op["DLED1"]["instName"] == "LED1"
    assert "instName" not in op["R1"]              # nothing added without a §
    index = _probe_index(op)
    assert index["led1"][0] == "DLED1" and index["dled1"][0] == "DLED1"
