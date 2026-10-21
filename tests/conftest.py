# tests/conftest.py
"""Keep every test off the database named in .env.

The backend .env points MONGODB_URL at the Railway PREVIEW database. Routes
under test use a get_db override, but any test that starts the app (a
TestClient context or a real uvicorn) runs its lifespan, and the lifespan
connects to settings.MONGODB_URL and creates indexes there. settings is built
once, at the first import of app.config, and environment variables win over
.env -- so setting them here, before pytest imports any test module (and so
before anything imports app), is what makes the local mongod the only
database a test run can reach.

TEST_MONGO_URL overrides the local default; it must still be local.
"""
from __future__ import annotations

import os

_URL = os.getenv("TEST_MONGO_URL", "mongodb://localhost:27017")
if not any(host in _URL for host in ("localhost", "127.0.0.1")):
    raise RuntimeError(f"TEST_MONGO_URL must be a local mongod, got {_URL!r}")

os.environ["MONGODB_URL"] = _URL
os.environ["MONGOURL"] = _URL
os.environ["DATABASE_NAME"] = "slikworks_reliability_test"
os.environ["MONGODB_DATABASE"] = "slikworks_reliability_test"
