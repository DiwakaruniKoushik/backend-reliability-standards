from app.services.effective_components import effective_components
from app.services.fault_plan_service import FaultPlanService

RES = {"component_class": "resistor", "technology": "metal_film", "subtype": "standard"}
NET = "* t\nV1 in 0 5\nR1 in out 1k\nR2 out 0 1k\n.tran 0 1m 0 1u\n.end\n"


def test_a_confirmed_draft_is_planned_from_its_type_with_zero_lambda():
    comps = [{"id": "c1", "name": "R1", "status": "draft", "mappingConfirmed": True,
              "request": {"component": RES}, "breakdown": None, "partData": {}, "addedModes": []}]
    eff, pending = effective_components(comps, environment="E2", modes_norm="IEC61709")
    assert pending == 2
    plan = FaultPlanService().build(document_id="d", components=eff, netlist_text=NET,
                                    netlist_import_id="n", supply_net=None, require_confirmed=True)
    assert {f.mode for f in plan.faults} >= {"open_circuit"}
    assert all(f.lambda_mode == 0.0 for f in plan.faults)


def test_a_draft_needing_input_stays_unplanned():
    CER = {"component_class": "capacitor", "technology": "ceramic", "subtype": "standard"}
    comps = [{"id": "c1", "name": "C1", "status": "draft", "mappingConfirmed": True,
              "request": {"component": CER}, "breakdown": None, "partData": {}, "addedModes": []}]
    eff, pending = effective_components(comps, environment="E2", modes_norm="IEC61709")
    assert pending == 0 and not eff[0].get("breakdown")


def test_computed_rows_pass_through_untouched():
    c = {"id": "c1", "name": "R1", "status": "computed", "breakdown": {"lambda_op": 3.0, "modes": []}}
    eff, pending = effective_components([c], environment="E2", modes_norm="IEC61709")
    assert eff[0] is c and pending == 0
