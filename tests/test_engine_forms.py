"""The standard-agnostic forms. arrhenius_2ea_steps with IEC 61709's constants
must reproduce stress_factors.pi_t exactly -- proof it is the same equation."""

import pytest

from app.engine.constants import BOLTZMANN_EV, KELVIN_OFFSET
from app.engine.exceptions import MissingRequiredInput, StressFactorDomainError
from app.engine.forms import arrhenius_2ea_steps, categorical, voltage_ratio
from app.engine.stress_factors import pi_t, pi_u_ratio


@pytest.mark.parametrize("t2, t1, A, e1, e2", [
    (80, 55, 0.873, 0.16, 0.44), (125, 40, 0.998, 0.57, 1.63),
    (60, 40, 1.0, 0.35, None), (80, 40, 0.4, 0.14, 0.0),
])
def test_same_equation_as_iec61709(t2, t1, A, e1, e2):
    got = arrhenius_2ea_steps(t2, t1, A=A, ea1=e1, ea2=e2, inv_k=1 / BOLTZMANN_EV,
                              theta_u_ref=40, kelvin_offset=KELVIN_OFFSET)["pi_T"]
    assert got == pytest.approx(pi_t(t2, t1, A, e1, e2), rel=1e-12)


def test_pi_t_is_one_on_the_diagonal():
    s = arrhenius_2ea_steps(55, 55, A=0.873, ea1=0.16, ea2=0.44, inv_k=11605,
                            theta_u_ref=40, kelvin_offset=273)
    assert s["pi_T"] == pytest.approx(1.0) and s["z"] == pytest.approx(s["z_ref"])


def test_absolute_zero_is_a_domain_error():
    with pytest.raises(StressFactorDomainError):
        arrhenius_2ea_steps(-273, 40, A=1, ea1=0.3, ea2=None, inv_k=11605,
                            theta_u_ref=40, kelvin_offset=273)


def test_voltage_ratio_matches_pi_u_ratio():
    assert voltage_ratio(0.6, c2=1.07, c3=3.45, u_ref_ratio=0.5, label="t") == pytest.approx(
        pi_u_ratio(0.6, 1.07, 3.45, 0.5), rel=1e-12)


def test_voltage_ratio_rejects_negative():
    with pytest.raises(StressFactorDomainError):
        voltage_ratio(-0.1, c2=1, c3=4, u_ref_ratio=0.5, label="t")


def test_categorical():
    assert categorical("GP", values={"LL": 1.0, "GP": 2.0}, input_name="quality_grade", label="t") == 2.0
    with pytest.raises(MissingRequiredInput) as e:
        categorical(None, values={"LL": 1.0}, input_name="quality_grade", label="t")
    assert e.value.field_name == "quality_grade"
    with pytest.raises(MissingRequiredInput):
        categorical("XX", values={"LL": 1.0}, input_name="quality_grade", label="t")
