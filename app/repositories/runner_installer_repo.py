# app/repositories/runner_installer_repo.py
"""
The runner installer, stored in the database.

WHY NOT IN THE REPOSITORY
    A frozen executable is a build artifact, not source. It embeds absolute
    paths from the machine that produced it, it is ~28 MB, and a new one is
    produced on every release -- committing it would grow the repository without
    bound and hand people a stale binary the moment anyone else pulled.

WHY NOT ON THE FILESYSTEM
    The service runs on Railway, whose filesystem is ephemeral and rebuilt from
    git on every deploy. Anything written there is gone at the next push, so a
    file that has to survive deploys cannot live there.

WHY GRIDFS
    It is the one durable store this service already has. Publishing an
    installer becomes a write to the same database everything else uses --
    no object storage to provision, no release-hosting credentials, and the
    deployed instance picks it up immediately without redeploying.

    28 MB comfortably exceeds the 16 MB document limit, which is exactly the
    problem GridFS exists to solve: it splits the payload into chunks and
    streams them back.
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from typing import Any, AsyncIterator, Optional

from motor.motor_asyncio import AsyncIOMotorDatabase, AsyncIOMotorGridFSBucket

BUCKET = "runner_installers"

#: Read back in chunks rather than into memory: the service should not hold a
#: 28 MB buffer per concurrent download.
STREAM_CHUNK = 256 * 1024


class RunnerInstallerRepo:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.bucket = AsyncIOMotorGridFSBucket(db, bucket_name=BUCKET)
        self.files = db[f"{BUCKET}.files"]

    async def latest(self) -> Optional[dict[str, Any]]:
        """The most recently published installer, or None."""
        return await self.files.find_one({}, sort=[("uploadDate", -1)])

    async def publish(self, *, filename: str, data: bytes, version: str,
                      platform: str = "windows",
                      published_by: str = "") -> dict[str, Any]:
        """Store a build. Older ones are removed.

        Only one installer is ever offered, so keeping previous uploads would
        accumulate tens of megabytes to no purpose -- and a download endpoint
        that picks "the newest" makes an older row invisible anyway.
        """
        digest = hashlib.sha256(data).hexdigest()
        file_id = await self.bucket.upload_from_stream(
            filename, data,
            metadata={
                "version": version,
                "platform": platform,
                "sha256": digest,
                "publishedBy": published_by,
                "publishedAt": datetime.now(timezone.utc).isoformat(),
            },
        )
        # Drop everything older AFTER the new one is safely in, so a failed
        # upload never leaves the deployment with nothing to hand out.
        async for old in self.files.find({"_id": {"$ne": file_id}}):
            await self.bucket.delete(old["_id"])
        return {"id": str(file_id), "filename": filename, "version": version,
                "sizeBytes": len(data), "sha256": digest}

    async def open_stream(self, file_id) -> AsyncIterator[bytes]:
        """Yield the installer's bytes in chunks."""
        stream = await self.bucket.open_download_stream(file_id)
        try:
            while True:
                chunk = await stream.readchunk()
                if not chunk:
                    break
                yield chunk
        finally:
            stream.close()
