import numpy as np
import pytest

from app.models.operating_point import OpProbe
from app.services.simulators.op_point import parse_vectors, probe_vectors, reduce_op_point

T = np.linspace(0.0, 1.0, 2001)
TWO = OpProbe(ref="R1", card="R1", kind="two", nodes={"a": "n1", "b": "n2"}, currents={"a": "I(R1)"},
              requests=["I(R1)"])


def test_vectors_skip_ground_and_deduplicate():
    q1 = OpProbe(ref="Q1", card="Q1", kind="bjt", nodes={"c": "n1", "b": "b", "e": "0"},
                 currents={"c": "Ic(Q1)", "b": "Ib(Q1)"}, requests=["Ic(Q1)", "Ib(Q1)"])
    assert probe_vectors([TWO, q1]) == ["V(n1)", "V(n2)", "I(R1)", "V(b)", "Ic(Q1)", "Ib(Q1)"]


def test_probe_vectors_is_requests_only_parse_vectors_adds_the_waves():
    # Altium-style probe: the REQUEST (`{i(R1)}`, `{R1[p]}`) is spelled
    # differently from the WAVE that comes back (`i(r1)`, `p(r1)`).
    # probe_vectors feeds a deck's own output-request builder (`.save` here,
    # `.PLOT` on Altium, Task 4A) and must carry only requests, or a wave-only
    # name like `p(r1)` would be injected as a bogus request. parse_vectors is
    # the wider set `parse_raw` keeps, so it also has to include the waves.
    r1 = OpProbe(ref="R1", card="R1", kind="two", nodes={"a": "n1", "b": "n2"},
                requests=["{i(R1)}", "{R1[p]}"], currents={"a": "i(r1)"}, power="p(r1)")
    assert probe_vectors([r1]) == ["V(n1)", "V(n2)", "{i(R1)}", "{R1[p]}"]
    pv = parse_vectors([r1])
    assert pv[:4] == ["V(n1)", "V(n2)", "{i(R1)}", "{R1[p]}"]
    assert "i(r1)" in pv and "p(r1)" in pv


def test_two_terminal_avg_peak_rms_and_power_multiplied_before_averaging():
    u = 5.0 + np.sin(2 * np.pi * 10 * T)           # 5 V DC + 1 V ripple
    i = u / 1000.0
    data = {"time": T, "v(n1)": u, "v(n2)": np.zeros_like(T), "i(r1)": i}
    r = reduce_op_point(T, data, [TWO], 0.0)["R1"]
    assert r["q"]["u.avg"] == pytest.approx(5.0, abs=1e-3)
    assert r["q"]["u.peak"] == pytest.approx(6.0, abs=1e-3)
    assert r["q"]["p.avg"] == pytest.approx((25.0 + 0.5) / 1000.0, rel=1e-3)   # not 25/1000


def test_bjt_power_includes_the_base_term():
    q1 = OpProbe(ref="Q1", card="Q1", kind="bjt", nodes={"c": "c", "b": "b", "e": "0"},
                 currents={"c": "Ic(Q1)", "b": "Ib(Q1)"})
    data = {"time": T, "v(c)": np.full_like(T, 6.0), "v(b)": np.full_like(T, 0.7),
            "ic(q1)": np.full_like(T, 0.01), "ib(q1)": np.full_like(T, 1e-4)}
    r = reduce_op_point(T, data, [q1], 0.0)["Q1"]
    assert r["q"]["uce.peak"] == pytest.approx(6.0)
    assert r["q"]["p.avg"] == pytest.approx(6.0 * 0.01 + 0.7 * 1e-4)


def test_ic_supply_by_names_and_power_from_pin_currents():
    u1 = OpProbe(ref="XU1", card="XU1", kind="ic", nodes={"vcc": "vcc", "gnd": "0", "out": "a"},
                 currents={"vcc": "Ix(xu1:vcc)", "gnd": "Ix(xu1:gnd)", "out": "Ix(xu1:out)"},
                 supply=["vcc", "gnd"], pin_names_known=True)
    data = {"time": T, "v(vcc)": np.full_like(T, 12.0), "v(a)": np.full_like(T, 6.0),
            "ix(xu1:vcc)": np.full_like(T, 0.012), "ix(xu1:gnd)": np.full_like(T, -0.012),
            "ix(xu1:out)": np.zeros_like(T)}
    r = reduce_op_point(T, data, [u1], 0.0)["XU1"]
    assert r["q"]["supply.avg"] == pytest.approx(12.0) and r["pairBy"] == "names"
    assert r["q"]["p.avg"] == pytest.approx(0.144)


def test_ic_without_names_uses_the_extremes_and_says_so():
    u2 = OpProbe(ref="XU2", card="XU2", kind="ic", nodes={"p1": "a", "p2": "0", "p3": "b"})
    data = {"time": T, "v(a)": np.full_like(T, 5.0), "v(b)": np.full_like(T, 2.5)}
    r = reduce_op_point(T, data, [u2], 0.0)["XU2"]
    assert r["pair"] == ["p1", "p2"] and r["pairBy"] == "extremes"
    assert r["q"]["supply.avg"] == pytest.approx(5.0)
    assert "p.avg" not in r["q"] and any("power" in n for n in r["notes"])


def test_a_simulator_power_wave_is_used_when_present():
    """Altium writes p(r1) itself; it wins over v*i (deliberately different here)."""
    alt = OpProbe(ref="R1", card="RR1", kind="two", nodes={"a": "n1", "b": "0"},
                  currents={"a": "i(r1)"}, power="p(r1)", requests=["i(R1)", "R1[p]"])
    data = {"time": T, "v(n1)": np.full_like(T, 2.0), "i(r1)": np.full_like(T, 0.001),
            "p(r1)": np.full_like(T, 0.5)}
    assert reduce_op_point(T, data, [alt], 0.0)["R1"]["q"]["p.avg"] == pytest.approx(0.5)


def test_a_missing_power_wave_falls_back_to_v_times_i_with_a_note():
    alt = OpProbe(ref="R1", card="RR1", kind="two", nodes={"a": "n1", "b": "0"},
                  currents={"a": "i(r1)"}, power="p(r1)", requests=["i(R1)", "R1[p]"])
    data = {"time": T, "v(n1)": np.full_like(T, 2.0), "i(r1)": np.full_like(T, 0.001)}
    r = reduce_op_point(T, data, [alt], 0.0)["R1"]
    assert r["q"]["p.avg"] == pytest.approx(0.002) and any("p(r1)" in n for n in r["notes"])


def test_a_missing_vector_is_a_note_not_a_crash():
    data = {"time": T, "v(n1)": np.full_like(T, 3.0), "v(n2)": np.zeros_like(T)}   # no I(R1)
    r = reduce_op_point(T, data, [TWO], 0.0)["R1"]
    assert r["q"]["u.peak"] == pytest.approx(3.0)
    assert "p.avg" not in r["q"] and any("I(R1)" in n for n in r["notes"])


def test_tsettle_excludes_the_startup():
    u = np.where(T < 0.5, 100.0, 5.0)
    data = {"time": T, "v(n1)": u, "v(n2)": np.zeros_like(T), "i(r1)": u / 1e3}
    assert reduce_op_point(T, data, [TWO], 0.5)["R1"]["q"]["u.peak"] == pytest.approx(5.0)
