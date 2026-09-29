# app/api/v1/backfill.py
"""
Feature 10, D11/D17: re-apply a finished run's golden operating point to a
document's components on demand -- the same step `_execute` in
fault_simulation.py runs automatically when a campaign finishes with
`opPointStatus == "ok"`, exposed here so a user can re-apply the CURRENT
golden run after editing a user field (D10's PATCH), or pick an older run
explicitly.

ONE GOLDEN RUN PER DOCUMENT (D17)
    `runId` is optional. Omitted, this endpoint picks the latest run for the
    document whose `opPointStatus` is `"ok"` -- the same "latest applied run
    wins" rule the spec states, and the reason a document with no run in that
    state gets 409 rather than silently doing nothing: there is nothing to
    apply, and the caller should be told rather than getting a 200 with empty
    results.

    An explicit `runId` is trusted to name a run of THIS document and is
    applied whatever its status -- letting a caller re-apply a specific past
    run is the whole point of accepting one at all; if it has no measured
    operating point, `apply_run` naturally returns empty results.

PREFIX
    No internal prefix; main.py mounts at "/api/v1".
        POST /api/v1/reliability-standards/{document_id}/backfill
"""
from __future__ import annotations

from typing import Annotated, Any, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app.deps import get_db, verify_supabase_token
from app.repositories.fault_run_repo import FaultRunRepo
from app.repositories.reliability_document_repo import ReliabilityDocumentRepo
from app.services.backfill_service import apply_run

router = APIRouter()


class BackfillRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    run_id: Optional[str] = Field(None, alias="runId")


async def _latest_ok_run(repo: FaultRunRepo, document_id: str) -> Optional[dict]:
    """The most recent run with a usable golden operating point, or None.
    `list_by_document` already sorts newest-first, so the first `"ok"` row
    found is the one D17 calls "the latest applied run"."""
    for run in await repo.list_by_document(document_id):
        if run.get("opPointStatus") == "ok":
            return run
    return None


@router.post("/reliability-standards/{document_id}/backfill")
async def backfill(
    document_id: str,
    body: BackfillRequest,
    user: Annotated[dict, Depends(verify_supabase_token)],
    db=Depends(get_db),
) -> dict[str, Any]:
    if await ReliabilityDocumentRepo(db).get(document_id) is None:
        raise HTTPException(404, f"reliability standards document {document_id} not found")

    run_repo = FaultRunRepo(db)
    if body.run_id:
        run = await run_repo.get(body.run_id)
        if run is None or run.get("documentId") != document_id:
            raise HTTPException(404, f"run {body.run_id} not found for this document")
    else:
        run = await _latest_ok_run(run_repo, document_id)
        if run is None:
            raise HTTPException(
                409,
                "no golden run has a usable operating point yet. Run a fault "
                "simulation (or a golden-run-only campaign) first, then "
                "backfill.",
            )

    result = await apply_run(db, document_id, run)
    return {"runId": run.get("id"), **result}
