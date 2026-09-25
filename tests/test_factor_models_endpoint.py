"""Feature 7 (D2): POST /failure-rate/factor-models."""

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)
URL = "/api/v1/failure-rate/factor-models"


def T(cc, tech, st):
    return {"component_class": cc, "technology": tech, "subtype": st}


def test_one_model_per_triple_in_request_order():
    r = client.post(URL, json={"operating_norm": "SN29500", "components": [
        T("other_passive", "fuse", "standard"), T("capacitor", "metallized_film", "pet")]})
    assert r.status_code == 200, r.text
    models = r.json()["models"]
    assert [m["technology"] for m in models] == ["fuse", "metallized_film"]
    assert models[1]["factors"][0]["symbol"] == "π_T"
    assert models[1]["factors"][0]["reference"][0] == {"label": "Reference θ₁", "value": "40 °C"}


def test_unknown_triple_comes_back_not_found():
    r = client.post(URL, json={"operating_norm": "IEC61709",
                               "components": [T("capacitor", "nope", "nope")]})
    assert r.status_code == 200, r.text
    (m,) = r.json()["models"]
    assert m["found"] is False and m["factors"] == []


def test_norm_without_a_factor_model_is_404():
    r = client.post(URL, json={"operating_norm": "Custom", "components": []})
    assert r.status_code == 404
