# tests/test_runner_pairing_capabilities.py
"""What a runner ADVERTISES when it pairs through the pairing dialog.

WHY THIS EXISTS
    A frozen runner is windowless, so `_can_prompt()` is False and pairing
    never goes through runner/__main__.py's console path. Every INSTALLED
    runner pairs through pairdialog -> runner.pairing.pair(). That function
    was left on the pre-multi-simulator payload:

        exe = discovery.resolve(probe)          # resolves "ltspice" only
        caps = {"ltspice": True, "ltspiceVersion": ...}

    so a machine with Altium installed advertised LTspice and nothing else,
    and the web app reported Altium unavailable no matter how new the runner
    was or how many times it was re-paired. A machine with Altium but NO
    LTspice was refused pairing outright.

    tests/test_runner_e2e.py posts a capabilities payload of its own straight
    to the API, so it exercises the server's half and never this one. That is
    precisely how the gap survived: both halves were tested, the seam between
    them was not.
"""
from __future__ import annotations

import pytest

from runner import pairing


class _FakeClient:
    """Captures the payload instead of talking to a server."""

    sent: dict = {}

    def __init__(self, server_url: str):
        self.server_url = server_url

    def pair(self, code, hostname, capabilities):
        _FakeClient.sent = {
            "code": code, "hostname": hostname, "capabilities": capabilities,
        }
        return {"runnerId": "r1", "runnerToken": "t1"}


@pytest.fixture
def paired(tmp_path, monkeypatch):
    """pair() against a fake server; returns (result, sent_capabilities)."""

    def run(found: dict, ltspice_path="C:/LTspice/LTspice.exe"):
        _FakeClient.sent = {}
        monkeypatch.setattr(pairing, "RunnerClient", _FakeClient)
        monkeypatch.setattr(pairing.discovery, "discover", lambda cfg=None: found)

        def fake_resolve(cfg, name=pairing.discovery.DEFAULT_SIMULATOR):
            if name in found:
                return ltspice_path
            raise pairing.discovery.SimulatorMissing(f"{name} was not found")

        monkeypatch.setattr(pairing.discovery, "resolve", fake_resolve)
        monkeypatch.setattr(pairing.discovery, "version", lambda exe: "1.2.3")
        monkeypatch.setattr(pairing.startup, "install", lambda: None)

        result = pairing.pair(
            "https://example.test", "ABC123", tmp_path / "cfg.json", False)
        return result, _FakeClient.sent.get("capabilities", {})

    return run


def test_every_discovered_simulator_is_advertised(paired):
    """The headline bug: Altium was installed and never advertised."""
    result, caps = paired({"ltspice": "26.0.1.1", "altium": "26.10.1.6"})
    assert result.ok, result.message
    assert caps["simulators"] == {"ltspice": "26.0.1.1", "altium": "26.10.1.6"}


def test_a_machine_with_only_altium_can_pair(paired):
    """Previously refused: resolve() defaulted to LTspice and raised.

    An Altium-only machine is a legitimate runner -- refusing it means the
    user cannot use the tool they actually have.
    """
    result, caps = paired({"altium": "26.10.1.6"})
    assert result.ok, result.message
    assert caps["simulators"] == {"altium": "26.10.1.6"}


def test_a_machine_with_no_simulator_is_refused(paired):
    """A runner that can never take a job must fail loudly at pairing."""
    result, _ = paired({})
    assert not result.ok
    assert "simulator" in result.message.lower()


def test_legacy_ltspice_keys_are_still_sent_when_ltspice_is_present(paired):
    """A runner may be pointed at a server older than the simulator map.

    Sending both shapes costs two keys and keeps such a pairing working;
    sending only the new one would silently register no simulator at all.
    """
    _, caps = paired({"ltspice": "26.0.1.1", "altium": "26.10.1.6"})
    assert caps["ltspice"] is True
    assert caps["ltspiceVersion"] == "26.0.1.1"


def test_legacy_keys_are_absent_when_ltspice_is_not_installed(paired):
    """Never claim LTspice on a machine that does not have it."""
    _, caps = paired({"altium": "26.10.1.6"})
    assert "ltspice" not in caps
    assert "ltspiceVersion" not in caps


# --- the seam: what the runner sends must survive what the server stores ----

def test_the_payload_the_runner_sends_survives_the_server_model(paired):
    """Feed the REAL pairing payload through the server's own model.

    Both halves of this were tested and the seam between them was not: the
    runner's payload was asserted nowhere, and the server's tests posted a
    payload of their own invention. A machine with Altium advertised LTspice
    for a whole release without a single test going red.
    """
    from app.models.runner import RunnerCapabilities

    _, caps = paired({"ltspice": "26.0.1.1", "altium": "26.10.1.6"})
    stored = RunnerCapabilities.model_validate(caps).model_dump(by_alias=True)

    assert stored["simulators"] == {"ltspice": "26.0.1.1", "altium": "26.10.1.6"}


def test_an_altium_only_machine_is_not_flattened_into_ltspice(paired):
    """The legacy reconciliation must not invent LTspice on an Altium box."""
    from app.models.runner import RunnerCapabilities

    _, caps = paired({"altium": "26.10.1.6"})
    stored = RunnerCapabilities.model_validate(caps).model_dump(by_alias=True)

    assert stored["simulators"] == {"altium": "26.10.1.6"}
    assert stored["ltspice"] is False
