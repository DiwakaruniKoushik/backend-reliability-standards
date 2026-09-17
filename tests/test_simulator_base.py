# tests/test_simulator_base.py
"""Capabilities are DATA, so generic code can refuse a signal without knowing
which engine it is holding. This is what keeps simulator names out of the
services (spec 5.4)."""
from __future__ import annotations

import pytest

from app.models.fault_simulation import MeasurementSignal
from app.services.simulators.base import EngineCapabilities, UnmeasurableSignal, check_signals


class _Engine:
    name = "stub"
    capabilities = EngineCapabilities(
        signal_kinds=frozenset({"v", "vdiff"}),
        analyses=frozenset({"tran"}),
        exclusive=False,
        headless=True,
        unsupported_reason={"i": "the stub engine cannot probe device currents"},
    )


def test_a_supported_kind_passes():
    check_signals(_Engine(), [MeasurementSignal(kind="v", a="out")])


def test_an_unsupported_kind_is_refused_with_the_engines_own_reason():
    with pytest.raises(UnmeasurableSignal) as exc:
        check_signals(_Engine(), [MeasurementSignal(kind="i", a="R1", device="R1")])
    assert "cannot probe device currents" in str(exc.value)


def test_the_refusal_names_the_signal_so_a_user_can_find_it():
    with pytest.raises(UnmeasurableSignal) as exc:
        check_signals(_Engine(), [MeasurementSignal(kind="i", a="R1", device="R1")])
    assert "i(R1)" in str(exc.value)
