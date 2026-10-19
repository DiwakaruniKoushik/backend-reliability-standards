# app/api/v1/failure_modes.py
"""Feature 9: each row's failure modes, before and after lambda (D3, D5).

Feature batch 13-17 (F13 D12, F15 D15-1, contract C3) adds the mode editor's
writes beside the read they feed:
    PUT  /components/{id}/modes                       replace the overrides
    POST /reliability-standards/{doc}/components/{id}/modes/apply-to-type
    PUT  /components/{id}/source-scope                item | external
Each returns what the editor needs next (the row's ModesView, or the bulk
result) and re-syncs the affected FMEDA rows in place (C6), so no regenerate
is needed after an edit.
"""
from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException

from app.deps import get_db, get_reliability_component_service, verify_supabase_token
from app.engine.stages.modes.iec61709_failuremode import required_mode_input
from app.models.failure_modes_view import (
    ApplyToTypeResult, ModeInputBody, ModesPutBody, ModesView, SourceScopeBody,
)
from app.models.part_data import apply_user_patch
from app.repositories.reliability_component_repo import ReliabilityComponentRepo
from app.repositories.reliability_document_repo import ReliabilityDocumentRepo
from app.services import fmeda_sync
from app.services.failure_modes_service import (
    ALLOWED_MODE_VALUES, FailureModesService, component_triple,
)
from app.services.mode_overrides import effective_overrides
from app.services.reliability_component_service import ReliabilityComponentService

router = APIRouter()
_SVC = FailureModesService()
#: D5's own, narrower mapping -- deliberately WITHOUT nominal_voltage_v (that
#: mode-only input has no partData counterpart on the write side).
_PART_KEY = {"ceramic_class": "ceramicClass", "package_type": "packageType", "material": "material"}


async def _doc(db, document_id: str) -> dict[str, Any]:
    doc = await ReliabilityDocumentRepo(db).get(document_id)
    if doc is None:
        raise HTTPException(404, f"reliability standards document {document_id} not found")
    return doc


def _view(comp: dict[str, Any], doc: dict[str, Any]) -> dict[str, Any]:
    return _SVC.view(comp, environment=doc.get("environment"),
                     modes_norm=doc.get("modesNorm", "Custom"),
                     analysis_mode=doc.get("analysisMode", "simulation")).model_dump(by_alias=True)


@router.get("/reliability-standards/{document_id}/failure-modes")
async def list_failure_modes(document_id: str,
                             user: Annotated[dict, Depends(verify_supabase_token)],
                             db=Depends(get_db)) -> list[dict[str, Any]]:
    doc = await _doc(db, document_id)
    rows = await ReliabilityComponentRepo(db).list_by_document(document_id)
    return [_view(c, doc) for c in rows]


@router.put("/components/{component_id}/mode-input")
async def set_mode_input(component_id: str, body: ModeInputBody,
                         user: Annotated[dict, Depends(verify_supabase_token)],
                         db=Depends(get_db)) -> dict[str, Any]:
    repo = ReliabilityComponentRepo(db)
    comp = await repo.get(component_id)
    if comp is None:
        raise HTTPException(404, "Component not found")
    doc = await _doc(db, str(comp["documentId"]))
    modes_norm = doc.get("modesNorm", "Custom")
    request = dict(comp.get("request") or {})
    triple = component_triple(request)
    needed = required_mode_input(*triple) if triple else None
    if needed != body.key:
        raise HTTPException(422, f"this component's type does not use {body.key!r}"
                                 + (f"; it needs {needed!r}" if needed else ""))
    v = body.value
    if v is not None:
        ok = (isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0
              if body.key == "nominal_voltage_v" else v in ALLOWED_MODE_VALUES[body.key])
        if not ok:
            raise HTTPException(422, f"{v!r} is not a valid {body.key}")
    fm = {k: x for k, x in (request.get("failure_mode") or {}).items() if x is not None}
    if v is None:
        fm.pop(body.key, None)
    else:
        fm[body.key] = float(v) if body.key == "nominal_voltage_v" else v
    request["failure_mode"] = fm or None

    part_data = None
    pk = _PART_KEY.get(body.key)
    if pk is not None:
        part_data = apply_user_patch(comp.get("partData"), {pk: None if v is None else {"value": v}})

    if comp.get("status") == "computed" and comp.get("breakdown"):
        # The new split gets the user's overlay too (F13 D6), so an edit or a
        # custom mode survives a mode-input change.
        breakdown = _SVC.resplit(comp["breakdown"], fm, environment=doc.get("environment"),
                                 modes_norm=modes_norm, component=triple,
                                 overrides=effective_overrides(comp))
        updated = await repo.update(component_id, request=request, breakdown=breakdown,
                                    part_data=part_data)
        await fmeda_sync.sync_component_rows(db, str(comp["documentId"]), component_id,
                                             reason="mode_input")
    else:
        updated = await repo.update(component_id, request=request, part_data=part_data)
    return _view(updated, doc)


# -- feature batch 13-17: the mode editor's writes (C3) -----------------------

@router.put("/components/{component_id}/modes", response_model=ModesView)
async def put_modes(component_id: str, body: ModesPutBody,
                    user: Annotated[dict, Depends(verify_supabase_token)],
                    svc: Annotated[ReliabilityComponentService,
                                   Depends(get_reliability_component_service)],
                    db=Depends(get_db)) -> dict[str, Any]:
    """Replace the component's mode overrides (F13 D12). Validation failures
    (negative percent, duplicate labels, an unknown mechanism, bad params) are
    422 with the reason; nothing is written."""
    comp = await ReliabilityComponentRepo(db).get(component_id)
    if comp is None:
        raise HTTPException(404, "Component not found")
    doc = await _doc(db, str(comp["documentId"]))
    try:
        updated = await svc.set_mode_overrides(component_id, list(body.overrides))
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    if updated is None:
        raise HTTPException(404, "Component not found")
    await fmeda_sync.sync_component_rows(db, str(comp["documentId"]), component_id,
                                         reason="modes_put")
    return _view(updated, doc)


@router.post("/reliability-standards/{document_id}/components/{component_id}"
             "/modes/apply-to-type", response_model=ApplyToTypeResult)
async def apply_modes_to_type(document_id: str, component_id: str,
                              user: Annotated[dict, Depends(verify_supabase_token)],
                              svc: Annotated[ReliabilityComponentService,
                                             Depends(get_reliability_component_service)],
                              db=Depends(get_db)) -> dict[str, Any]:
    """Copy this component's overrides to every part of the same type in the
    document (F13 D1). Body {} (ignored)."""
    await _doc(db, document_id)
    try:
        result = await svc.apply_modes_to_type(document_id, component_id)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    if result is None:
        raise HTTPException(404, "Component not found in this document")
    for cid in result["updated"]:
        await fmeda_sync.sync_component_rows(db, document_id, cid, reason="apply_to_type")
    return ApplyToTypeResult.model_validate(result).model_dump(by_alias=True)


@router.put("/components/{component_id}/source-scope", response_model=ModesView)
async def put_source_scope(component_id: str, body: SourceScopeBody,
                           user: Annotated[dict, Depends(verify_supabase_token)],
                           svc: Annotated[ReliabilityComponentService,
                                          Depends(get_reliability_component_service)],
                           db=Depends(get_db)) -> dict[str, Any]:
    """Mark a V/I source row as part of the item or external to it (F15 D15-1)."""
    comp = await ReliabilityComponentRepo(db).get(component_id)
    if comp is None:
        raise HTTPException(404, "Component not found")
    doc = await _doc(db, str(comp["documentId"]))
    try:
        updated = await svc.set_source_scope(component_id, body.source_scope)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    if updated is None:
        raise HTTPException(404, "Component not found")
    await fmeda_sync.sync_component_rows(db, str(comp["documentId"]), component_id,
                                         reason="source_scope")
    return _view(updated, doc)
