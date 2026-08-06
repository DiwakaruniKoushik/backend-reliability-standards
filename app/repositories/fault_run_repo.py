# app/repositories/fault_run_repo.py
"""
Persistence for simulation runs. Single collection, no schema management --
indexes are ensured at startup in db.py, matching every other repo here.

WHY THE NETLIST IMPORT ID IS STORED, NOT LOOKED UP
    A document can accumulate several netlist imports. A completed run pins the
    import it actually ran against, so a later re-upload cannot silently
    reinterpret stored results as though they described the new circuit.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from bson import ObjectId
from bson.errors import InvalidId
from motor.motor_asyncio import AsyncIOMotorDatabase

COLLECTION = "fault_simulation_runs"

#: Waveforms live in their OWN collection, not on the run document.
#:
#: A results table refetches its run constantly and never looks at the traces;
#: embedding them would make every one of those reads carry a payload nobody
#: asked for. Same reasoning the netlist import applies to netlist text. It also
#: keeps the run document clear of the 16 MB limit on a large campaign.
WAVE_COLLECTION = "fault_simulation_waves"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class FaultRunRepo:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.col = db[COLLECTION]
        self.waves = db[WAVE_COLLECTION]

    @staticmethod
    def _oid(run_id: str) -> Optional[ObjectId]:
        try:
            return ObjectId(run_id)
        except (InvalidId, TypeError):
            return None

    @staticmethod
    def _to_api(doc: dict[str, Any]) -> dict[str, Any]:
        out = dict(doc)
        out["id"] = str(out.pop("_id"))
        return out

    async def create(self, *, document_id: str, project_id: str,
                     netlist_import_id: str, state: str,
                     total_lambda: float, excluded_lambda: float,
                     excluded: list[dict[str, Any]],
                     run_count: int,
                     settings: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        doc = {
            "documentId": document_id,
            "projectId": project_id,
            "netlistImportId": netlist_import_id,
            # What produced this result: which signals were watched, over what
            # time window, with which faults selected. Stored because a coverage
            # figure is not interpretable without it -- "77.6%" means nothing
            # unless you know it was measured on v(a1) and i(D1) and not on the
            # other three nodes.
            "settings": settings or {},
            "state": state,
            "error": None,
            "goldenStatus": "ok",
            "goldenMeasures": {},
            "goldenWarnings": [],
            "runs": [],
            "excluded": excluded,
            "totalLambda": total_lambda,
            "detectedLambda": 0.0,
            "excludedLambda": excluded_lambda,
            "runCount": run_count,
            "progress": {"done": 0, "total": run_count + 1},
            "createdAt": _now(),
            "updatedAt": _now(),
        }
        res = await self.col.insert_one(doc)
        doc["_id"] = res.inserted_id
        return self._to_api(doc)

    async def get(self, run_id: str) -> Optional[dict[str, Any]]:
        oid = self._oid(run_id)
        if oid is None:
            return None
        doc = await self.col.find_one({"_id": oid})
        return self._to_api(doc) if doc else None

    async def list_by_document(self, document_id: str) -> list[dict[str, Any]]:
        """Summaries only -- never drags every run's measurements into a list."""
        cur = self.col.find(
            {"documentId": document_id},
            {"runs": 0, "excluded": 0, "goldenMeasures": 0},
        ).sort("createdAt", -1)
        return [self._to_api(d) async for d in cur]

    async def set_progress(self, run_id: str, done: int, total: int) -> None:
        oid = self._oid(run_id)
        if oid is not None:
            await self.col.update_one(
                {"_id": oid},
                {"$set": {"progress": {"done": done, "total": total},
                          "updatedAt": _now()}})

    async def finish(self, run_id: str, **fields: Any) -> None:
        oid = self._oid(run_id)
        if oid is not None:
            await self.col.update_one(
                {"_id": oid}, {"$set": {**fields, "updatedAt": _now()}})

    async def fail(self, run_id: str, error: str) -> None:
        await self.finish(run_id, state="error", error=error)

    async def save_waves(self, run_id: str,
                         waves: dict[tuple[int, str], tuple[list, list]]) -> int:
        """Persist downsampled traces, one document per (fault, signal).

        fault_id 0 is the golden run, so an overlay is two lookups against the
        same index rather than a special case.
        """
        if not waves:
            return 0
        docs = [
            {"runId": run_id, "faultId": fid, "signal": sig, "t": t, "y": y}
            for (fid, sig), (t, y) in waves.items()
        ]
        await self.waves.insert_many(docs)
        return len(docs)

    async def get_wave(self, run_id: str, fault_id: int,
                       signal: str) -> Optional[dict[str, Any]]:
        doc = await self.waves.find_one(
            {"runId": run_id, "faultId": fault_id, "signal": signal},
            {"_id": 0, "t": 1, "y": 1})
        return doc

    async def list_wave_signals(self, run_id: str) -> list[str]:
        return sorted(await self.waves.distinct("signal", {"runId": run_id}))

    async def delete_by_document(self, document_id: str) -> int:
        ids = [str(d["_id"]) async for d in
               self.col.find({"documentId": document_id}, {"_id": 1})]
        if ids:
            await self.waves.delete_many({"runId": {"$in": ids}})
        res = await self.col.delete_many({"documentId": document_id})
        return res.deleted_count
