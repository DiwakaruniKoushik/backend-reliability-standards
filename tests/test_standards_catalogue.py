"""The standards catalogue is the single source of truth for which standard
provides which axis. These tests pin the v1 catalogue (spec D4, D22, D23)."""

import subprocess
import sys

import pytest

from app.standards import catalogue
from app.standards.catalogue import StandardInfo


def _ids(axis):
    return [s.id for s in catalogue.providers_for(axis)]


def test_axis_providers():
    assert _ids("base") == ["Custom", "IEC62380", "SN29500"]
    assert _ids("operating") == ["Custom", "IEC61709", "SN29500"]
    assert _ids("modes") == ["Custom", "IEC61709"]


def test_sn29500_is_never_a_modes_provider():
    assert not catalogue.implements("SN29500", "modes")
    assert catalogue.implements("SN29500", "base")
    assert catalogue.implements("SN29500", "operating")


def test_vocabularies_and_pivot():
    assert catalogue.PIVOT_VOCABULARY == "IEC61709"
    assert catalogue.vocabulary_of("SN29500") == "SN29500"
    assert catalogue.vocabulary_of("IEC62380") == "IEC62380"
    assert catalogue.vocabulary_of("IEC61709") == "IEC61709"
    assert catalogue.vocabulary_of("Custom") is None
    assert catalogue.vocabulary_of("MILHDBK") is None


def test_environment_requirement():
    assert catalogue.modes_requires_environment("IEC61709") is True
    assert catalogue.modes_requires_environment("Custom") is False
    assert catalogue.modes_requires_environment("MILHDBK") is False


def test_sn_metadata():
    sn = catalogue.get("SN29500")
    assert sn.edition == "SN 29500-2:2010-09 / -3:2009-06 / -4:2004-03"
    assert sn.operating_inputs == "spec"
    assert sn.capabilities == frozenset(
        {"element_count", "quality_grade", "duty_cycle", "drift_sensitive"}
    )
    assert catalogue.get("IEC61709").operating_inputs == "iec61709"
    assert catalogue.get("IEC61709").theta_op_always_required is True
    assert catalogue.get("SN29500").theta_op_always_required is False


def test_unknown_standard():
    assert catalogue.get("NOPE") is None
    assert catalogue.implements("NOPE", "base") is False


def test_fused_standard_must_fill_all_its_axes(monkeypatch):
    fake = StandardInfo(
        id="FAKE", label="Fake", edition=None,
        axes=frozenset({"base", "operating"}), vocabulary="FAKE",
        fused=frozenset({"base", "operating"}),
    )
    monkeypatch.setitem(catalogue._CATALOGUE, "FAKE", fake)
    catalogue.validate_combination("FAKE", "FAKE", "Custom")  # ok
    with pytest.raises(ValueError, match="FAKE.*together"):
        catalogue.validate_combination("FAKE", "IEC61709", "Custom")
    with pytest.raises(ValueError, match="FAKE.*together"):
        catalogue.validate_combination("SN29500", "FAKE", "Custom")


def test_real_combinations_are_free():
    for base in _ids("base"):
        for op in _ids("operating"):
            for modes in _ids("modes"):
                catalogue.validate_combination(base, op, modes)


def test_catalogue_imports_no_engine_code():
    code = (
        "import sys, app.standards.catalogue; "
        "print(any(m.startswith('app.engine') for m in sys.modules))"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "False"
