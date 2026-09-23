import pytest

from app.engine.exceptions import MissingRequiredInput
from app.engine.stages.operating.sn29500 import SN29500OperatingNorm
from app.engine.types import ReferenceConditions

NORM = SN29500OperatingNorm()


def _compute(key, **kw):
    cc, tech, st = key
    return NORM.compute(component_class=cc, technology=tech, subtype=st, **kw)


MKT = ("capacitor", "metallized_film", "pet")
AL_NS = ("capacitor", "aluminium_electrolytic", "non_solid")
MF = ("resistor", "metal_film", "standard")
FUSE = ("other_passive", "fuse", "standard")


def test_capacitor_eq_4_1():
    b = _compute(MKT, lambda_ref=0.7, theta_op=70, u_op_over_u_max=0.6, quality_grade="GP")
    assert b.factors["pi_T"] == pytest.approx(5.22875044515297, rel=1e-12)
    assert b.factors["pi_U"] == pytest.approx(1.4247388850677398, rel=1e-12)
    assert b.factors["pi_Q"] == 2.0
    assert b.lambda_op == pytest.approx(10.429445711334568, rel=1e-12)
    assert b.theta_ref == 40.0 and b.theta_ref_method == "table"
    assert b.detail["model"] == "pi_U*pi_T*pi_Q" and b.detail["edition"] == "SN 29500-4:2004-03"
    assert b.detail["pi_T_steps"] and b.detail["pi_U_steps"]


def test_resistor_eq_4_2():
    b = _compute(MF, lambda_ref=0.2, theta_op=80)
    assert set(b.factors) == {"pi_T"}
    assert b.lambda_op == pytest.approx(0.35620598392531255, rel=1e-12)
    assert b.detail["model"] == "pi_T" and b.theta_ref == 55.0


def test_resistor_below_25_is_held_and_flagged():
    b = _compute(MF, lambda_ref=0.2, theta_op=10)
    assert b.lambda_op == pytest.approx(0.09958499072600652, rel=1e-12)
    assert b.detail["theta_2_used"] == 25
    assert any("held at 25" in f for f in b.warnings)


def test_network_rate_from_base_times_pi_t():
    b = _compute(("resistor", "network", "standard"), lambda_ref=0.8, theta_op=70)
    assert b.lambda_op == pytest.approx(1.1300405285887536, rel=1e-12)


def test_emc_inductor():
    b = _compute(("inductor", "emc", "le_3a"), lambda_ref=1.5, theta_op=100)
    assert b.lambda_op == pytest.approx(6.067093863946945, rel=1e-12)


def test_table4_eq_4_3_no_factors():
    b = _compute(FUSE, lambda_ref=25, theta_op=None)
    assert b.factors == {} and b.lambda_op == 25.0 and b.detail["model"] == ""


def test_theta_on_table4_is_flagged_unused():
    b = _compute(FUSE, lambda_ref=25, theta_op=70)
    assert any("not used" in f for f in b.warnings)


def test_ratio_floor_held_at_0_1():
    b = _compute(("capacitor", "ceramic", "mdc"), lambda_ref=2, theta_op=40,
                 u_op_over_u_max=0.05, quality_grade="GP")
    assert b.lambda_op == pytest.approx(0.8075860719786215, rel=1e-12)
    assert b.detail["ratio_used"] == 0.1
    assert any("held at U/U_max = 0.1" in f for f in b.warnings)


def test_ratio_above_one_flagged():
    b = _compute(MKT, lambda_ref=0.7, theta_op=40, u_op_over_u_max=1.2, quality_grade="LL")
    assert any("exceeds 1" in f for f in b.warnings)


def test_capacitor_below_20_computes_and_flags():
    b = _compute(MKT, lambda_ref=0.7, theta_op=10, u_op_over_u_max=0.5, quality_grade="LL")
    assert b.detail["theta_2_used"] == 10
    assert any("below the tabulated range" in f for f in b.warnings)


def test_glass_above_85_flagged():
    b = _compute(("capacitor", "glass", "standard"), lambda_ref=2, theta_op=90,
                 u_op_over_u_max=0.5, quality_grade="LL")
    assert any("above the highest tabulated temperature" in f for f in b.warnings)


def test_rated_temperature_exceeded_flagged():
    b = _compute(MF, lambda_ref=0.2, theta_op=130, rated_temp=125)
    assert any("exceeds the rated component temperature" in f for f in b.warnings)


def test_variable_capacitor_needs_no_voltage():
    b = _compute(("capacitor", "variable", "standard"), lambda_ref=10, theta_op=40, quality_grade="LL")
    assert set(b.factors) == {"pi_T", "pi_Q"} and b.lambda_op == pytest.approx(10.0)


@pytest.mark.parametrize("key, kw, field", [
    (MKT, dict(theta_op=40, u_op_over_u_max=0.5), "quality_grade"),
    (MKT, dict(theta_op=40, quality_grade="LL"), "voltage.u_op_over_u_rat"),
    (MF, dict(theta_op=None), "theta_op"),
    (("capacitor", "nope", "nope"), dict(theta_op=40), "operating_component"),
])
def test_missing_inputs(key, kw, field):
    with pytest.raises(MissingRequiredInput) as e:
        _compute(key, lambda_ref=1, **kw)
    assert e.value.field_name == field


def test_quality_grade_on_resistor_is_flagged():
    b = _compute(MF, lambda_ref=0.2, theta_op=55, quality_grade="GP")
    assert any("quality_grade ignored" in f for f in b.warnings)


def test_intermittent_operation_capacitor():
    b = _compute(AL_NS, lambda_ref=5, theta_op=60, u_op_over_u_max=0.5, quality_grade="LL",
                 duty_cycle_w=0.25, theta_0=30)
    assert b.factors["pi_W"] == pytest.approx(0.32754468596466557, rel=1e-12)
    assert b.lambda_op == pytest.approx(4.05899204995947, rel=1e-12)
    dc = b.detail["duty_cycle"]
    assert dc["R"] == 0.5 and dc["W"] == 0.25 and dc["theta_0"] == 30


def test_intermittent_operation_table4():
    b = _compute(FUSE, lambda_ref=25, theta_op=None, duty_cycle_w=0.5)
    assert b.factors["pi_W"] == pytest.approx(0.54) and b.lambda_op == pytest.approx(13.5)


def test_intermittent_needs_theta_0_when_pi_t_applies():
    with pytest.raises(MissingRequiredInput) as e:
        _compute(MF, lambda_ref=0.2, theta_op=55, duty_cycle_w=0.5)
    assert e.value.field_name == "duty_cycle.theta_0"


def test_continuous_operation_is_a_no_op():
    b = _compute(MF, lambda_ref=0.2, theta_op=80, duty_cycle_w=1.0)
    assert "pi_W" not in b.factors
    assert b.lambda_op == pytest.approx(0.35620598392531255, rel=1e-12)


def test_pi_w_with_zero_lambda_ref():
    b = _compute(MF, lambda_ref=0.0, theta_op=80, duty_cycle_w=0.5, theta_0=30)
    assert b.lambda_op == 0.0 and b.factors["pi_W"] > 0   # no ZeroDivisionError


def test_reconciliation_from_another_base_standard():
    b = _compute(MF, lambda_ref=5, theta_op=55, base_is_same_standard=False,
                 base_reference=ReferenceConditions(theta_ref=85))
    assert b.lambda_ref == pytest.approx(2.4986430325884617, rel=1e-12)
    assert b.lambda_op == pytest.approx(2.4986430325884617, rel=1e-12)
    assert b.detail["reference_conversion"]["pi_T"] == pytest.approx(2.0010861634846115, rel=1e-12)


def test_reconciliation_same_theta_is_noted_not_converted():
    b = _compute(MF, lambda_ref=5, theta_op=55, base_is_same_standard=False,
                 base_reference=ReferenceConditions(theta_ref=55))
    assert b.lambda_ref == 5 and any("agree" in f for f in b.flags)


def test_reconciliation_temperature_independent_type():
    b = _compute(FUSE, lambda_ref=25, theta_op=None, base_is_same_standard=False,
                 base_reference=ReferenceConditions(theta_ref=40))
    assert b.lambda_ref == 25 and any("no temperature dependence" in f for f in b.flags)
