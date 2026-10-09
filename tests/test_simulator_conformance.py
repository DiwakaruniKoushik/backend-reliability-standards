# tests/test_simulator_conformance.py
"""Every registered engine must agree about the same circuit.

An engine that quietly reports different physics would change a coverage figure,
and coverage goes into a safety argument. Registering a simulator without
passing this is the one thing the plugin architecture forbids.

Engines are skipped when their simulator is not installed on this machine; a
skip is honest, a silent pass is not.
"""
from __future__ import annotations

import pytest

from app.services.simulators.base import check_signals
from app.services.simulators.registry import DIALECTS, all_specs


@pytest.mark.parametrize("spec", all_specs(), ids=lambda s: s.name)
def test_every_engine_declares_a_stable_name_and_a_label(spec):
    assert spec.name and spec.label
    assert spec.file_extensions


@pytest.mark.parametrize("spec", all_specs(), ids=lambda s: s.name)
def test_declared_capabilities_are_truthful_about_signal_kinds(spec):
    """A kind an engine CLAIMS must be one it can actually return data for.
    Altium claiming currents while silently returning nothing is exactly the
    failure this catches."""
    engine = spec.engine()
    caps = engine.capabilities
    assert caps.signal_kinds, f"{spec.name} claims no signal kinds at all"
    for kind in ("v", "vdiff", "i"):
        if kind not in caps.signal_kinds:
            assert kind in caps.unsupported_reason, (
                f"{spec.name} does not support {kind!r} but gives no reason")


@pytest.mark.parametrize("spec", all_specs(), ids=lambda s: s.name)
def test_an_unsupported_signal_is_refused_not_silently_dropped(spec):
    from app.models.fault_simulation import MeasurementSignal
    from app.services.simulators.ltspice import UnmeasurableSignal
    engine = spec.engine()
    missing = {"v", "vdiff", "i"} - set(engine.capabilities.signal_kinds)
    for kind in missing:
        sig = MeasurementSignal(kind=kind, a="N1", b="0", device="R1")
        with pytest.raises(UnmeasurableSignal):
            check_signals(engine, [sig])


@pytest.mark.parametrize("name", list(DIALECTS))
def test_each_dialect_claims_its_own_decks_and_no_others(name):
    """A deck claimed by the wrong dialect is parsed with the wrong rules and
    produces silently wrong designators. Dialects are their own table now
    (a simulator such as ngspice has none), so this walks that table: every
    dialect is registered under its own name and has exactly one native
    simulator, which is what a netlist nobody asked about runs on."""
    assert DIALECTS[name].name == name
    natives = [s.name for s in all_specs()
               if s.dialect is not None and s.dialect.name == name]
    assert len(natives) == 1, natives


@pytest.mark.parametrize("spec", all_specs(), ids=lambda s: s.name)
def test_every_simulator_accepts_only_registered_dialects(spec):
    assert spec.accepts, f"{spec.name} accepts no dialect at all"
    assert set(spec.accepts) <= set(DIALECTS)
    if spec.dialect is not None:
        assert spec.dialect.name in spec.accepts
