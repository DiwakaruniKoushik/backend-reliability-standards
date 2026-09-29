# app/api/v1/failure_modes.py
"""Feature 9: each row's failure modes, before and after lambda (D3, D5)."""
from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException

from app.deps import get_db, verify_supabase_token
from app.engine.stages.modes.iec61709_failuremode import required_mode_input
from app.models.failure_modes_view import ModeInputBody, ModesView
from app.models.part_data import apply_user_patch
from app.repositories.reliability_component_repo import ReliabilityComponentRepo
from app.repositories.reliability_document_repo import ReliabilityDocumentRepo
from app.services.failure_modes_service import FailureModesService, component_triple

router = APIRouter()
_SVC = FailureModesService()
#: D5's own, narrower mapping -- deliberately WITHOUT nominal_voltage_v (that
#: mode-only input has no partData counterpart on the write side).
_PART_KEY = {"ceramic_class": "ceramicClass", "package_type": "packageType", "material": "material"}
_ALLOWED = {"ceramic_class": {"class1", "class2_3"}, "package_type": {"window", "fibre"},
            "material": {"si", "gaas"}}


async def _doc(db, document_id: str) -> dict[str, Any]:
    doc = await ReliabilityDocumentRepo(db).get(document_id)
    if doc is None:
        raise HTTPException(404, f"reliability standards document {document_id} not found")
    return doc


@router.get("/reliability-standards/{document_id}/failure-modes")
async def list_failure_modes(document_id: str,
                             user: Annotated[dict, Depends(verify_supabase_token)],
                             db=Depends(get_db)) -> list[dict[str, Any]]:
    doc = await _doc(db, document_id)
    rows = await ReliabilityComponentRepo(db).list_by_document(document_id)
    return [_SVC.view(c, environment=doc.get("environment"),
                      modes_norm=doc.get("modesNorm", "Custom")).model_dump(by_alias=True)
            for c in rows]


@router.put("/components/{component_id}/mode-input")
async def set_mode_input(component_id: str, body: ModeInputBody,
                         user: Annotated[dict, Depends(verify_supabase_token)],
                         db=Depends(get_db)) -> dict[str, Any]:
    repo = ReliabilityComponentRepo(db)
    comp = await repo.get(component_id)
    if comp is None:
        raise HTTPException(404, "Component not found")
    doc = await _doc(db, str(comp["documentId"]))
    request = dict(comp.get("request") or {})
    triple = component_triple(request)
    needed = required_mode_input(*triple) if triple else None
    if needed != body.key:
        raise HTTPException(422, f"this component's type does not use {body.key!r}"
                                 + (f"; it needs {needed!r}" if needed else ""))
    v = body.value
    if v is not None:
        ok = (isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0
              if body.key == "nominal_voltage_v" else v in _ALLOWED[body.key])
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
        breakdown = _SVC.resplit(comp["breakdown"], fm, environment=doc.get("environment"),
                                 modes_norm=doc.get("modesNorm", "Custom"),
                                 component=triple, added=comp.get("addedModes") or [])
        updated = await repo.update(component_id, request=request, breakdown=breakdown,
                                    part_data=part_data)
    else:
        updated = await repo.update(component_id, request=request, part_data=part_data)
    return _SVC.view(updated, environment=doc.get("environment"),
                     modes_norm=doc.get("modesNorm", "Custom")).model_dump(by_alias=True)
