# tests/test_standards_endpoints.py
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def _leaves(body):
    for c in body["classes"]:
        for t in c["technologies"]:
            for s in t["subtypes"]:
                yield (c["component_class"], t["technology"], s["subtype"]), s


def test_standards_catalogue():
    r = client.get("/api/v1/standards")
    assert r.status_code == 200
    body = r.json()
    assert body["pivot_vocabulary"] == "IEC61709"
    by_id = {s["id"]: s for s in body["standards"]}
    assert by_id["SN29500"]["axes"] == ["base", "operating"]
    assert by_id["SN29500"]["operating_inputs"] == "spec"
    assert by_id["SN29500"]["edition"] == "SN 29500-2:2010-09 / -3:2009-06 / -4:2004-03"
    assert by_id["IEC61709"]["modes_requires_environment"] is True
    assert by_id["Custom"]["axes"] == ["base", "operating", "modes"]


def test_sn_base_taxonomy():
    r = client.get("/api/v1/failure-rate/base-taxonomy/SN29500")
    assert r.status_code == 200, r.text
    body = r.json()
    leaves = dict(_leaves(body))
    assert len(leaves) == 247  # 51 Part 4 + 39 Part 3 + 157 Part 2 (149 cells, D34 split)
    mkt = leaves[("capacitor", "metallized_film", "pet")]
    assert mkt["lambda_base"] == 0.7 and mkt["section"] == "SN 29500-4:2004-03"
    assert mkt["default_mapping"]["subtype"] == "paper_metallized"
    assert mkt["theta_ref"] == 40 and mkt["theta_basis"] == "capacitor_temperature"
    assert mkt["codes"] == ["MKT"]
    net = leaves[("resistor", "network", "standard")]
    assert net["per_element"] is True
    band = leaves[("resistor", "carbon_film", "le_100k")]["band"]
    assert band == {"parameter": "resistance", "op": "le", "threshold": 100000.0, "unit": "Ω"}
    assert leaves[("capacitor", "ceramic", "ldc")]["derives"] == {"ceramic_class": "class1"}
    saw = leaves[("other_passive", "saw", "filter")]
    assert saw["ambiguous"] is True and saw["alternatives"][0]["subtype"] == "standard"
    assert "capacitor" in body["override_candidates"]
    assert leaves[("diode", "microwave_power", "impatt")]["bracketed"] is True


def test_62380_base_taxonomy_still_served_with_defaults():
    r = client.get("/api/v1/failure-rate/base-taxonomy/IEC62380")
    assert r.status_code == 200
    _, leaf = next(_leaves(r.json()))
    assert leaf["per_element"] is False and leaf["codes"] == [] and leaf["band"] is None


def test_sn_operating_taxonomy_inputs():
    r = client.get("/api/v1/failure-rate/operating-taxonomy/SN29500")
    assert r.status_code == 200, r.text
    leaves = dict(_leaves(r.json()))
    assert len(leaves) == 247  # 51 Part 4 + 39 Part 3 + 157 Part 2 (149 cells, D34 split)
    mkt = leaves[("capacitor", "metallized_film", "pet")]
    assert [i["key"] for i in mkt["inputs"]] == ["theta_op", "u_op_over_u_max", "quality_grade"]
    assert mkt["inputs"][0]["label"] == "Capacitor temperature θ₂ (°C)"
    assert mkt["inputs"][2]["options"] == ["LL", "GP"]
    assert mkt["factors"] == ["pi_T", "pi_U", "pi_Q"] and mkt["duty_cycle_r"] == 0.1
    assert mkt["pivot"]["subtype"] == "paper_metallized"
    res = leaves[("resistor", "metal_film", "standard")]
    assert [i["key"] for i in res["inputs"]] == ["theta_op"]
    assert res["inputs"][0]["label"] == "Resistor element temperature θ₂ (°C)"
    fuse = leaves[("other_passive", "fuse", "standard")]
    assert fuse["inputs"] == [] and fuse["factors"] == []


def test_operating_taxonomy_404_for_non_spec_norms():
    for norm in ("IEC61709", "Custom", "NOPE"):
        assert client.get(f"/api/v1/failure-rate/operating-taxonomy/{norm}").status_code == 404
