# app/db.py
"""
MongoDB wiring.

Mongo is LIVE: the project-scoped "Reliability Standards" document app persists
documents, components and netlist imports, and auth's get_mongo_user_id needs
the shared `users` collection. connect_to_mongo / close_mongo_connection are
called from main.py's lifespan. The failure-rate ENGINE itself still reads no
database -- only the document/component layer and auth do -- so the taxonomy
remains the in-module Python one (see deps.py's ModuleTaxonomyAdapter).

INDEXES ARE DECLARED HERE, NOT IN THE REPOS
    Every repo stays single-collection and does no schema management, so index
    creation would otherwise be scattered across constructors and re-run on every
    request. Declaring them as data in one place means the full set is readable at
    a glance, and ensure_indexes() runs once per process at startup.

    create_index is IDEMPOTENT: an index that already exists with the same
    definition is a no-op, so this is safe to run on every boot and a fresh
    environment is correct without anyone remembering a shell command.
"""

import logging
from typing import Any

from motor.motor_asyncio import AsyncIOMotorClient

from app.config import settings

logger = logging.getLogger(__name__)


class Database:
    client: AsyncIOMotorClient = None


db = Database()


# Indexes to ensure at startup: collection -> list of (keys, name).
#
# Named EXPLICITLY rather than letting Mongo auto-generate names, so an index can
# be identified and dropped by name later without reconstructing its key spec.
#
# netlist_imports:
#   (documentId, contentSha256) -- duplicate detection. find_by_hash runs on
#       EVERY netlist import, so without this each import scans the collection.
#   (documentId, createdAt desc) -- serves both list_by_document (history, newest
#       first) and get_latest_by_document (the single newest), which would
#       otherwise scan and sort in memory.
#
# NOT added here, but worth considering: `reliability_components` is queried by
# documentId in list_by_document / next_order / delete_by_document, and
# `reliability_standards` documents by projectId. Both are scans today. They are
# left out only to keep this change scoped to the netlist work -- adding them is
# two more lines each and no risk.
#
# The third element is extra create_index kwargs. Two of these indexes are not
# purely a performance property -- the unique one rejects a duplicate pairing
# code, and the TTL one is the only thing that ever deletes an expired code --
# so a failure to create them is more than a slow query. ensure_indexes still
# fails soft for the reasons in its docstring, but the log is the signal.
_INDEXES: dict[str, list[tuple[list[tuple[str, int]], str, dict[str, Any]]]] = {
    "netlist_imports": [
        ([("documentId", 1), ("contentSha256", 1)], "documentId_contentSha256", {}),
        ([("documentId", 1), ("createdAt", -1)], "documentId_createdAt_desc", {}),
    ],
    # Every visit to the simulation step lists a document's runs newest-first,
    # so this one is on the page-load path rather than an occasional query.
    "fault_simulation_runs": [
        ([("documentId", 1), ("createdAt", -1)], "documentId_createdAt_desc", {}),
    ],
    # Waveforms are fetched one (run, fault, signal) at a time when a user picks
    # from the dropdowns, and deleted per run.
    "fault_simulation_waves": [
        ([("runId", 1), ("faultId", 1), ("signal", 1)], "runId_faultId_signal", {}),
    ],
    # One sheet per document, fetched on every visit to the FMEDA step.
    "fmeda_sheets": [
        ([("documentId", 1)], "documentId_unique", {"unique": True}),
    ],
    # A runner authenticates by presenting a token on every poll, so this lookup
    # is the hottest one in the runner path.
    "runners": [
        ([("tokenHash", 1)], "tokenHash", {}),
        ([("userId", 1), ("lastSeen", -1)], "userId_lastSeen_desc", {}),
    ],
    # Codes are redeemed by value and clean themselves up. The TTL runs off
    # purgeAt (expiry + 1 day), NOT expiresAt: deleting a code the moment it
    # stops working makes "expired" and "never existed" look identical, and the
    # user gets told to check for a typo when they simply took too long.
    # expireAfterSeconds=0 means "delete once the date passes", not "at once".
    "runner_pairing_codes": [
        ([("code", 1)], "code_unique", {"unique": True}),
        ([("purgeAt", 1)], "purgeAt_ttl", {"expireAfterSeconds": 0}),
    ],
    # claim_next filters on (runnerId, state) and takes the oldest.
    "runner_jobs": [
        ([("runnerId", 1), ("state", 1), ("createdAt", 1)], "runnerId_state_createdAt", {}),
        ([("state", 1), ("updatedAt", 1)], "state_updatedAt", {}),
    ],
}


async def get_database():
    return db.client[settings.DATABASE_NAME]


async def ensure_indexes() -> None:
    """Create every declared index, idempotently.

    FAIL-SOFT, DELIBERATELY. An index is a performance property, not a
    correctness one: every query here returns the same rows with or without it.
    So a failure to create one is logged loudly and startup continues, rather
    than a boot loop that takes the whole service down over a scan that would
    merely be slow.

    The loud log matters, though -- a silently missing index is a scan that never
    gets noticed, so this must never be swallowed quietly.

    STOPS AT THE FIRST FAILURE, and that is the important part. These are the
    FIRST operations in the process that actually touch the server: Motor connects
    lazily, so AsyncIOMotorClient(...) does no I/O and every earlier startup step
    succeeds whether or not Mongo is reachable. If it is NOT reachable, each
    create_index blocks for the full server-selection timeout (30 s by default)
    before raising -- so looping over N indexes would add N x 30 s to boot and
    could trip a platform healthcheck, turning a late failure into a failed
    deploy. One connection-level failure means every subsequent index would fail
    the same way, so there is nothing to gain by waiting for them.
    """
    database = db.client[settings.DATABASE_NAME]
    for collection, specs in _INDEXES.items():
        for keys, name, options in specs:
            try:
                await database[collection].create_index(keys, name=name, **options)
                logger.info("Index ensured: %s.%s", collection, name)
            except Exception as e:
                # Two distinct causes, and neither is worth retrying here:
                #   - the server is unreachable/misconfigured -> every remaining
                #     index would block for the same timeout, so stop now.
                #   - an index with this NAME exists with a different key spec
                #     (Mongo rejects the redefinition) -> needs a human to drop
                #     the old one.
                logger.error(
                    "Failed to ensure index %s.%s: %s -- skipping the remaining "
                    "indexes; affected queries will fall back to a collection "
                    "scan",
                    collection,
                    name,
                    e,
                )
                return


async def connect_to_mongo():
    db.client = AsyncIOMotorClient(settings.MONGODB_URL)
    print("Connected to MongoDB")
    # Ensure indexes AFTER the client exists. Runs once per process; idempotent.
    await ensure_indexes()


async def close_mongo_connection():
    db.client.close()
    print("Closed MongoDB connection")