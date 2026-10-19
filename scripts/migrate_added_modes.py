"""Move feature-9 `addedModes` onto the feature batch 13-17 `modeOverrides`
(F13 D13).

WHY A SCRIPT WHEN READS ARE ALREADY COMPATIBLE
    Every reader converts a legacy `addedModes` entry to a `custom` override at
    read time (app/services/mode_overrides.py), and the first modes PUT on a
    component moves them for good. This script does the same move for every
    component at once, so the legacy field can eventually be retired. Each
    entry keeps its current `mode` key, so its FMEDA rows and simulation runs
    still link up; the stored breakdown is not touched (it already holds the
    modes, and their meaning does not change).

SAFE BY DEFAULT
    A dry run unless --apply is given. Idempotent: a migrated component has an
    empty `addedModes` and is skipped on the next run. The database is named
    explicitly on the command line and never read from .env, because the
    backend's .env points at a shared preview database.

    python scripts/migrate_added_modes.py --mongo-url mongodb://localhost:27017 \\
        --db slikworks_reliability            # dry run: prints what would change
    python scripts/migrate_added_modes.py ... --apply
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any, Optional

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.mode_overrides import effective_overrides  # noqa: E402

COLLECTION = "reliability_components"


def migrate_component(doc: dict[str, Any]) -> Optional[dict[str, Any]]:
    """The `$set` that migrates one stored component, or None when it has no
    legacy entries left."""
    if not doc.get("addedModes"):
        return None
    return {"modeOverrides": effective_overrides(doc), "addedModes": []}


def run(db: Any, *, apply: bool) -> dict[str, Any]:
    """Migrate every component in `db` (a pymongo Database). Returns a summary:
    {"scanned", "changed", "applied", "components": [{"id", "name", "entries"}]}."""
    col = db[COLLECTION]
    changed: list[dict[str, Any]] = []
    scanned = 0
    for doc in col.find({"addedModes": {"$exists": True, "$ne": []}}):
        scanned += 1
        update = migrate_component(doc)
        if update is None:
            continue
        changed.append({"id": str(doc["_id"]), "name": doc.get("name"),
                        "entries": len(doc.get("addedModes") or [])})
        if apply:
            col.update_one({"_id": doc["_id"], "addedModes": doc.get("addedModes")},
                           {"$set": update})
    return {"scanned": scanned, "changed": len(changed), "applied": apply,
            "components": changed}


def main(argv: Optional[list[str]] = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--mongo-url", required=True, help="MongoDB connection URL")
    p.add_argument("--db", required=True, help="database name")
    p.add_argument("--apply", action="store_true", help="write the changes (default: dry run)")
    args = p.parse_args(argv)

    import pymongo

    db = pymongo.MongoClient(args.mongo_url, serverSelectionTimeoutMS=5000)[args.db]
    summary = run(db, apply=args.apply)
    verb = "migrated" if args.apply else "would migrate"
    for c in summary["components"]:
        print(f"{verb} {c['name']} ({c['id']}): {c['entries']} added mode(s)")
    print(f"{summary['changed']} component(s) {verb}"
          + ("" if args.apply else "; dry run, re-run with --apply to write"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
