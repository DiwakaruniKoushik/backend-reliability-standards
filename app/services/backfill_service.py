# app/services/backfill_service.py
"""
Feature 10, D11: apply one finished run's golden operating point to every
component it matches, replacing golden `operatingPoint` fields and leaving
user fields alone.

MATCHING (controller notes)
    A run's `opPoint` map is keyed by the probe's `ref` (see
    app/services/simulators/op_point.py: `out[p.ref] = ...`), which on an
    LTspice deck can carry a subcircuit's leading `X` (e.g. `XU1`) while the
    BOM names the same part `U1`. Both sides are compared with
    `normalize_designator(...).lower()` (the same normalisation the fault
    plan uses to line a probe up with its netlist card), and a probe key that
    starts with `x` is ALSO indexed under itself with the leading `x`
    stripped -- so a BOM row's plain name matches the netlist's subcircuit
    call without the BOM having to know LTspice's `X` convention.

    LTspice also writes `D§LED1` when an instance name (LED1) does not start
    with its SPICE letter; spicelib's refdes drops the `§`, so the probe ref
    is `DLED1`. `with_instance_names` stamps the name after the `§` onto that
    result (`instName`) when the run finishes, and it is indexed as another
    alias. Aliases are registered only after EVERY exact key, so a probe
    literally named `C1` always owns `c1`, even next to an `XC1`.

    (Altium's own prefixing -- RR1, DLED1, XU1 -- never reaches this module:
    its probe refs are already schematic names, via `to_schematic`.)

WHAT COUNTS AS "MISSING FROM THE NETLIST"
    Only component rows that are actually PARTS the netlist could have probed:
    a row with no `component` triple yet (never classified) was never going to
    match anything and reporting it as "missing" would just be noise on every
    half-finished BOM, and a "source" row (`request.source_kind` set, e.g. an
    imported analysis) is not a physical part on THIS circuit at all. Anything
    else with a type but no matching probe result is reported.

ONE POLICY CALL PER MATCHED ROW
    `backfill_policy.golden_fields` decides which quantity fills which field
    for ONE component/result pair; this module's only job is finding that
    pair (the match) and writing the result (`merge_golden`, so a user field
    the operator already set is never overwritten) -- no physics or pivot-
    class knowledge lives here.
"""
from __future__ import annotations

from typing import Any

from motor.motor_asyncio import AsyncIOMotorDatabase

from app.engine.injection.netlist import normalize_designator
from app.models.operating_point import merge_golden
from app.repositories.reliability_component_repo import ReliabilityComponentRepo
from app.services.backfill_policy import golden_fields


def _match_key(name: str) -> str:
    return normalize_designator(name or "").lower()


def with_instance_names(op_point: dict[str, Any], probes) -> dict[str, Any]:
    """The run's `opPoint`, each result whose netlist card carries LTspice's
    `§` (`D§LED1`) stamped with the instance name after it (`instName:
    "LED1"`), for `_probe_index` to match a BOM row by. Results for any
    other card are returned untouched, so a run with no `§` card stores
    exactly what the simulator reported."""
    inst = {p.ref: p.card.split("§", 1)[1] for p in probes or []
            if "§" in p.card and p.card.split("§", 1)[1]}
    return {ref: ({**result, "instName": inst[ref]}
                  if ref in inst and isinstance(result, dict) else result)
            for ref, result in (op_point or {}).items()}


def _probe_index(op_point: dict[str, Any]) -> dict[str, tuple[str, dict]]:
    """probe match-key -> (ref, result), for every entry in a run's `opPoint`.

    Two passes: every ref's own key first, then the aliases -- a ref that
    starts with `x` (LTspice's subcircuit-card convention) with the `x`
    stripped, so `XU1` matches a BOM row named `U1`, and a result's
    `instName` (see `with_instance_names`). An alias never takes a key some
    ref already owns, whatever order the run lists them in: a part
    literally named `C1` still matches `C1` next to an `XC1`, and a genuine
    `XU1` still matches on its own name.
    """
    entries = list((op_point or {}).items())
    index: dict[str, tuple[str, dict]] = {}
    for ref, result in entries:
        index.setdefault(_match_key(ref), (ref, result))
    for ref, result in entries:
        key = _match_key(ref)
        if key.startswith("x"):
            index.setdefault(key[1:], (ref, result))
        inst = result.get("instName") if isinstance(result, dict) else None
        if inst:
            index.setdefault(_match_key(inst), (ref, result))
    return index


def _has_type(request: dict[str, Any]) -> bool:
    return bool(request.get("component"))


def _is_source(request: dict[str, Any]) -> bool:
    return bool(request.get("source_kind"))


async def apply_run(db: AsyncIOMotorDatabase, document_id: str, run: dict[str, Any]) -> dict[str, Any]:
    """Apply `run`'s golden operating point to every matched component of
    `document_id`. `run` is a run document/summary dict carrying at least
    `id` and `opPoint` (e.g. from FaultRunRepo.get()/list_by_document()).

    Returns `{applied, missingFromNetlist, notes}`:
      - `applied`: names of the rows a golden field was actually written to.
      - `missingFromNetlist`: names of BOM rows with a type but no matching
        probe result (sources excluded -- see the module docstring).
      - `notes`: backfill_policy's per-row class/kind-mismatch notes, one per
        row where a field could not be taken from the card it matched.
    """
    run_id = str(run.get("id") or run.get("_id") or "")
    index = _probe_index(run.get("opPoint") or {})

    repo = ReliabilityComponentRepo(db)
    components = await repo.list_by_document(document_id)

    applied: list[str] = []
    missing: list[str] = []
    notes: list[str] = []

    for component in components:
        request = component.get("request") or {}
        if _is_source(request):
            continue

        match = index.get(_match_key(component.get("name")))
        if match is None:
            if _has_type(request):
                missing.append(component.get("name") or "")
            continue

        _ref, result = match
        fields, field_notes = golden_fields(component, result, run_id)
        notes.extend(field_notes)
        if not fields:
            continue

        merged = merge_golden(component.get("operatingPoint"), fields)
        await repo.update(component["id"], operating_point=merged)
        applied.append(component.get("name") or "")

    return {"applied": applied, "missingFromNetlist": missing, "notes": notes}
