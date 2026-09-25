"""Feature 7 (D2): read-only factor-model descriptions, built from the engine's
own constant tables. Expected strings are the tables' values as _fmt renders
them (f"{v:g}")."""

from app.standards.factor_models import describe


def _keys(m):
    return [f["key"] for f in m["factors"]]


def _ref(factor, label):
    return next(r["value"] for r in factor["reference"] if r["label"] == label)


# --- SN 29500 ----------------------------------------------------------------

def test_sn_film_capacitor_model():
    m = describe("SN29500", ("capacitor", "metallized_film", "pet"))
    assert m["found"] is True
    assert _keys(m) == ["pi_T", "pi_U", "pi_Q", "pi_W"]
    assert m["equation"] == "λ_op = λ_ref · π_T · π_U · π_Q"
    t, u, q, w = m["factors"]
    assert t["title"] == "Temperature"
    assert t["subtitle"] == "Capacitor temperature against the reference θ₁ = 40 °C"
    assert _ref(t, "Reference θ₁") == "40 °C"
    assert _ref(t, "A · Ea₁ · Ea₂") == "0.999 · 0.5 eV · 1.59 eV"
    assert _ref(t, "Tabulated range") == "20 – 125 °C"
    assert _ref(t, "T_U,ref · 1/k") == "313 K · 11605 1/eV"
    assert _ref(u, "Reference U_ref / U_max") == "0.5"
    assert _ref(u, "C₂ · C₃") == "1.07 · 3.45"
    assert _ref(u, "Below 0.1") == "held at 0.1"
    assert _ref(q, "LL") == "π_Q = 1" and _ref(q, "GP") == "π_Q = 2"
    assert w["optional"] is True and _ref(w, "R (this type)") == "0.1"
    assert _ref(w, "λ (operating)") == "λ_ref · π_T · π_U · π_Q"
    assert _ref(w, "λ₀ (wait state, θ₀)") == "λ_ref · π_T(θ₀)"


def test_sn_resistor_holds_below_25():
    m = describe("SN29500", ("resistor", "metal_film", "standard"))
    t = m["factors"][0]
    assert t["subtitle"] == "Resistor element temperature against the reference θ₁ = 55 °C"
    assert _ref(t, "Below 25 °C") == "held at 25 °C"


def test_sn_cmos_b_absolute_voltage():
    m = describe("SN29500", ("logic", "cmos_b_logic", "ssi_msi"))
    t = m["factors"][0]
    assert _ref(t, "Reference θ_vj,1") == "45 °C"
    u = next(f for f in m["factors"] if f["key"] == "pi_U")
    assert u["title"] == "Supply voltage"
    assert _ref(u, "U_ref") == "5 V"
    assert _ref(u, "C₁ · C₂") == "0.1 · 1"
    assert _ref(u, "Below 3 V") == "held at 3 V"


def test_sn_diode_single_activation_energy_and_drift():
    m = describe("SN29500", ("diode", "universal", "standard"))
    assert _keys(m) == ["pi_T", "pi_D", "pi_W"]
    t, d, _w = m["factors"]
    assert _ref(t, "Model") == "one activation energy"
    assert _ref(t, "Ea") == "0.4 eV"
    assert t["formula"].startswith("π_T = e^(Ea·(z − z_ref))")
    assert _ref(d, "Drift-sensitive") == "π_D = 2"


def test_sn_fuse_has_no_stress_factors():
    m = describe("SN29500", ("other_passive", "fuse", "standard"))
    assert _keys(m) == ["pi_W"]
    assert m["equation"] == "λ_op = λ_ref"
    assert m["note"] == "SN 29500 gives this type no stress factors: λ_op = λ_ref."
    w = m["factors"][0]
    assert _ref(w, "λ (operating)") == "λ_ref"
    assert _ref(w, "λ₀ (wait state, θ₀)") == "λ_ref"


def test_every_sn_leaf_is_described():
    from app.engine.data import sn29500 as sn
    for key in sn.all_keys():
        m = describe("SN29500", key)
        assert m is not None and m["found"], key


def test_unknown_sn_type_is_none():
    assert describe("SN29500", ("capacitor", "nope", "nope")) is None


def test_norm_without_a_factor_model_is_none():
    assert describe("Custom", ("capacitor", "film", "paper_metallized")) is None


# --- IEC 61709 -----------------------------------------------------------------

def test_iec_resistor_model():
    m = describe("IEC61709", ("resistor", "metal_oxide", "standard"))
    assert _keys(m) == ["pi_T"]
    assert m["equation"] == "λ_op = λ_ref · π_T"
    t = m["factors"][0]
    assert t["subtitle"] == "θ_op against θ_ref = 85 °C"
    assert _ref(t, "θ_ref (table)") == "85 °C"
    assert _ref(t, "A · Ea₁ · Ea₂") == "0.873 · 0.16 eV · 0.44 eV"
    assert _ref(t, "T₀ · k₀") == "313 K · 8.616e-05 eV/K"


def test_iec_cmos_logic_absolute_voltage():
    m = describe("IEC61709", ("logic", "cmos", "logic_analog_switch_bus"))
    u = next(f for f in m["factors"] if f["key"] == "pi_U")
    assert u["title"] == "Supply voltage"
    assert _ref(u, "U_ref") == "5 V"
    assert _ref(u, "Below 3 V") == "computed, with a warning"


def test_iec_capacitor_uses_its_constant_set():
    m = describe("IEC61709", ("capacitor", "film", "paper_metallized"))
    t, u = m["factors"]
    assert _ref(t, "A · Ea₁ · Ea₂") == "0.999 · 0.5 eV · 1.59 eV"
    assert _ref(u, "U_ref / U_rat") == "0.5"
    assert _ref(u, "C₂ · C₃") == "1.07 · 3.45"


def test_iec_led_has_a_current_factor():
    m = describe("IEC61709", ("opto_emitter", "led", "standard"))
    assert _keys(m) == ["pi_T", "pi_I"]
    assert _ref(m["factors"][1], "I_ref / I_rat") == "0.5"


def test_iec_relay_has_three_factors():
    m = describe("IEC61709", ("relay", "general_purpose", "standard"))
    assert _keys(m) == ["pi_T", "pi_ES", "pi_S"]
    assert m["equation"] == "λ_op = λ_ref · π_T · π_ES · π_S"
    t, es, _s = m["factors"]
    assert _ref(t, "Plastic construction") == "A 1 · Ea 0.175 eV"
    assert _ref(es, "Lookup") == "Table 53"


def test_iec_dip_fix_switch_is_automatic():
    m = describe("IEC61709", ("switch", "dip_fix_coding_foil", "standard"))
    (es,) = m["factors"]
    assert es["key"] == "pi_ES" and es["auto"] is True


def test_iec_lamp_lists_table_61_points():
    m = describe("IEC61709", ("lamp", "halogen", "standard"))
    (u,) = m["factors"]
    assert _ref(u, "Table 61") == "0.95→0.6 · 1→1 · 1.05→1.7 · 1.1→3"


def test_iec_family_without_a_stress_model_explains_itself():
    m = describe("IEC61709", ("other_passive", "varistor", "standard"))
    assert m["factors"] == []
    assert m["equation"] == "λ_op = λ_ref"
    assert m["note"].startswith("IEC 61709 §13.2")


def test_iec_passive_optical_component_has_no_factors():
    m = describe("IEC61709", ("opto_emitter", "display_lcd_vfd", "standard"))
    assert m["factors"] == [] and "Eq (20)" in m["note"]


def test_every_iec_leaf_is_described():
    from app.engine.taxonomy import all_keys
    for key in all_keys():
        m = describe("IEC61709", key)
        assert m is not None and m["found"], key
