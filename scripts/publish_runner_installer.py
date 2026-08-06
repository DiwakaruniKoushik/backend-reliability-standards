"""Publish a built runner installer so the deployed service can hand it out.

    python scripts/publish_runner_installer.py
    python scripts/publish_runner_installer.py packaging/Output/SlikworksRunner-Setup-1.0.0.exe

WHY A SCRIPT AND NOT AN UPLOAD ENDPOINT
    Publishing is something an operator does at release time, not something a
    user does. An HTTP upload would need its own authorisation story -- this
    service has no admin role -- and would add a route that accepts a 28 MB
    executable from the internet. Writing straight to the database needs the
    database credentials, which is exactly the right bar.

WHY IT WRITES TO THE DATABASE
    Railway's filesystem is rebuilt from git on every deploy, and the installer
    is deliberately not in git. The database is the only durable store this
    service already has, and writing there means the deployed instance serves
    the new build immediately, without a redeploy.

VERIFY WHAT YOU ARE PUBLISHING FIRST
    This uploads whatever file you point it at, and every user of the
    deployment will download and run it. Check that it is the build you meant,
    from a machine you trust. The script prints the SHA-256 so it can be
    compared against the one the download serves.
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dotenv import load_dotenv                                   # noqa: E402
from motor.motor_asyncio import AsyncIOMotorClient               # noqa: E402

from app.repositories.runner_installer_repo import RunnerInstallerRepo  # noqa: E402


def newest_local_build() -> Path | None:
    out = Path(__file__).resolve().parents[1] / "packaging" / "Output"
    builds = sorted(out.glob("SlikworksRunner-Setup-*.exe"),
                    key=lambda p: p.stat().st_mtime, reverse=True)
    return builds[0] if builds else None


def version_of(path: Path) -> str:
    stem = path.stem
    return stem.rsplit("-", 1)[-1] if "-" in stem else "0.0.0"


async def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("installer", nargs="?", default=None,
                    help="path to the .exe (default: newest in packaging/Output)")
    ap.add_argument("--by", default=os.getenv("USERNAME", ""),
                    help="who published it, recorded alongside the build")
    args = ap.parse_args()

    load_dotenv()
    path = Path(args.installer) if args.installer else newest_local_build()
    if path is None or not path.is_file():
        print("no installer found. Build one first:\n"
              "  powershell -ExecutionPolicy Bypass -File packaging\\build_runner.ps1 "
              "-ServerUrl https://your-host", file=sys.stderr)
        return 2

    data = path.read_bytes()
    url = os.getenv("MONGODB_URL") or os.getenv("MONGOURL")
    dbname = os.getenv("MONGODB_DATABASE") or os.getenv("DATABASE_NAME")
    if not url or not dbname:
        print("MONGODB_URL / MONGODB_DATABASE are not set", file=sys.stderr)
        return 2

    print(f"publishing {path.name} ({len(data) / 1024 / 1024:.1f} MB)")
    print(f"        to {url.split('@')[-1][:48]} / {dbname}")

    db = AsyncIOMotorClient(url)[dbname]
    got = await RunnerInstallerRepo(db).publish(
        filename=path.name, data=data, version=version_of(path),
        published_by=args.by)
    print(f"    version {got['version']}")
    print(f"    sha256  {got['sha256']}")
    print("done -- the deployed service will serve this immediately, no redeploy.")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
