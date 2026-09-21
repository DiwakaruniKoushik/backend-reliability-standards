# tests/test_simulator_availability_from_runner.py
"""Crediting a paired runner with the simulators it actually advertises.

WHAT BROKE
    `_entry_status` decided whether a runner could run a given simulator by
    looking for a `"<name>Version"` key in its stored capabilities --
    `"ltspiceVersion"`, `"altiumVersion"`. That key shape only ever existed for
    the ONE simulator the runner supported before the map: `RunnerCapabilities`
    stores a `simulators` name -> version map, and derives `ltspice` /
    `ltspiceVersion` from it for backward compatibility. It has never produced
    an `"altiumVersion"` key and never will.

    So Altium was reported unavailable no matter what the runner advertised.
    `_choose_runner` -- the code that actually DISPATCHES -- already read the
    map correctly, so the two disagreed: a job could be dispatched to a machine
    the capability badge said could not run it.

    Paired with the runner-side bug (pairing.py advertised only the default
    simulator), this is why a user with Altium installed, on a freshly
    installed and freshly re-paired runner, still saw "Altium -- unavailable".
"""
from __future__ import annotations

import asyncio

import pytest
from fastapi import HTTPException

from app.api.v1 import fault_simulation as fs
from app.services.simulators.registry import get


def _online(capabilities: dict):
    """A fake RunnerRepo whose one runner advertises `capabilities`."""

    class _Repo:
        def __init__(self, db):
            pass

        async def online_for_user(self, user_id):
            return [{
                "id": "r1",
                "hostname": "bench-01",
                "capabilities": capabilities,
            }]

    return _Repo


@pytest.fixture
def status(monkeypatch):
    """_entry_status with local discovery forced off, so only the runner counts."""

    def run(simulator_name: str, capabilities: dict):
        monkeypatch.setattr(fs, "_discover_locally", lambda spec: None)
        monkeypatch.setattr(fs, "RunnerRepo", _online(capabilities))
        return asyncio.run(_entry(simulator_name))

    async def _entry(name):
        return await fs._entry_status(db=None, user_id="u1", spec=get(name))

    return run


def test_a_runner_advertising_altium_makes_altium_available(status):
    """The headline bug."""
    entry = status("altium", {"simulators": {"altium": "26.10.1.6"}})
    assert entry["available"] is True
    assert entry["runsOn"] == "runner"
    assert entry["runner"]["version"] == "26.10.1.6"


def test_a_runner_advertising_both_covers_both(status):
    for name, version in (("ltspice", "26.0.1.1"), ("altium", "26.10.1.6")):
        entry = status(name, {"simulators": {"ltspice": "26.0.1.1",
                                             "altium": "26.10.1.6"}})
        assert entry["available"] is True, name
        assert entry["runner"]["version"] == version


def test_a_legacy_runner_still_credits_ltspice(status):
    """A machine paired before the map sends the old flag pair.

    The repo normalises it into the map on read, so this must keep working --
    those runners cannot be upgraded in lockstep with the service.
    """
    entry = status("ltspice", {"ltspice": True, "ltspiceVersion": "24.0.12",
                               "simulators": {"ltspice": "24.0.12"}})
    assert entry["available"] is True
    assert entry["runner"]["version"] == "24.0.12"


def test_one_simulator_is_never_credited_to_another(status):
    """A machine paired for one tool is not thereby known to have another."""
    entry = status("ltspice", {"simulators": {"altium": "26.10.1.6"}})
    assert entry["available"] is False
    assert entry["runsOn"] is None
    assert entry["runner"] is None


def test_the_badge_and_the_dispatcher_agree(status, monkeypatch):
    """_entry_status and _choose_runner must read capabilities the same way.

    They did not: the badge read "<name>Version", the dispatcher read the map.
    A disagreement here means a job dispatched to a machine the UI said could
    not run it -- or, as happened, a machine that could run it sitting idle
    while the UI reported the tool unavailable.
    """
    caps = {"simulators": {"altium": "26.10.1.6"}}
    monkeypatch.setattr(fs, "_discover_locally", lambda spec: None)
    monkeypatch.setattr(fs, "RunnerRepo", _online(caps))

    spec = get("altium")
    entry = asyncio.run(fs._entry_status(db=None, user_id="u1", spec=spec))

    # The dispatcher raises 503 when it finds no capable machine, so "it did
    # not raise" is its answer to the same question the badge answers.
    try:
        chosen = asyncio.run(
            fs._choose_runner(db=None, user={"id": "u1"}, spec=spec))
        dispatcher_would_run = bool(chosen)
    except HTTPException:
        dispatcher_would_run = False

    assert dispatcher_would_run == entry["available"], (
        f"dispatcher would_run={dispatcher_would_run} but the badge says "
        f"available={entry['available']}")
