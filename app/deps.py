# app/deps.py
"""
Dependency wiring.

Two concerns live here:

1. Failure-rate service wiring (Phase 1, stateless engine).
   This is the single place the concrete taxonomy source is chosen. Phase 1
   uses the in-module Python taxonomy via ModuleTaxonomyAdapter. When the
   taxonomy moves to MongoDB, swap that ONE construction for a
   MongoTaxonomyAdapter (same TaxonomyPort shape) and nothing else changes.

2. Auth + database dependencies (project-scoped "Reliability Standards" app).
   Copied verbatim from the HAZOP backend so a user recognised by any
   SLIKWORKS backend is recognised here. Supabase SDK variant: verify the
   bearer token via supabase.auth.get_user, return a plain dict {id, email},
   then map to the shared MongoDB `users` collection (auto-creating / migrating
   as needed). Project membership is NOT re-checked here -- access is enforced
   upstream (the Next.js /api/projects layer + collaboration backend); feature
   backends verify the token and trust the projectId in the path, exactly like
   HAZOP.
"""

from __future__ import annotations

from functools import lru_cache
from datetime import datetime
import logging

from motor.motor_asyncio import AsyncIOMotorDatabase
from fastapi import Depends, Header, HTTPException

from app.db import get_database
from app.config import settings
from app.engine.ports import ModuleTaxonomyAdapter
from app.services.failure_rate_service import FailureRateService

logger = logging.getLogger(__name__)


# ============================================================================
# FAILURE-RATE SERVICE (stateless engine)
# ============================================================================

@lru_cache(maxsize=1)
def get_failure_rate_service() -> FailureRateService:
    """FastAPI dependency: the wired failure-rate service.

    Swap point for Mongo later:
        return FailureRateService(taxonomy=MongoTaxonomyAdapter(...))
    """
    return FailureRateService(taxonomy=ModuleTaxonomyAdapter())


# ============================================================================
# DATABASE DEPENDENCY
# ============================================================================
# Defined BEFORE the DB-backed service deps below: `Depends(get_db)` is a
# default argument, evaluated when those functions are DEFINED (import time),
# so get_db must already exist at that point.

async def get_db() -> AsyncIOMotorDatabase:
    """Get database connection."""
    return await get_database()


# ============================================================================
# RELIABILITY STANDARDS DOCUMENT SERVICE (per-request, DB-backed)
# ============================================================================

async def get_reliability_document_service(
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    """FastAPI dependency: the document service, built per request from the
    shared Motor client. NOT cached like get_failure_rate_service -- it needs
    the live db handle. Construction is cheap (wraps collection handles off the
    already-connected client; opens no new connection)."""
    # Imported here (not at module top) to keep the import graph shallow: deps
    # is imported very early, and the service pulls in the models/repo chain.
    from app.services.reliability_document_service import ReliabilityDocumentService
    return ReliabilityDocumentService(db)


async def get_reliability_component_service(
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    """FastAPI dependency: the component service, built per request. It needs
    both the live db handle AND the (cached, stateless) failure-rate engine to
    compute on write. get_failure_rate_service() is the same cached singleton
    the /failure-rate endpoint uses -- one engine instance across the app."""
    from app.services.reliability_component_service import ReliabilityComponentService
    return ReliabilityComponentService(db, get_failure_rate_service())


# ============================================================================
# SUPABASE AUTHENTICATION (SAME AS HAZOP / FMEDA BACKEND)
# ============================================================================

async def verify_supabase_token(
    authorization: str = Header(None),
) -> dict:
    """
    Verify Supabase JWT token using Supabase Python SDK.

    Production-ready with proper signature verification.

    Args:
        authorization: Bearer token from request header

    Returns:
        dict: {"id": "supabase_user_id", "email": "user@example.com"}

    Raises:
        HTTPException: 401 if token is invalid, expired, or missing
    """
    if not authorization:
        raise HTTPException(status_code=401, detail="Authorization header missing")

    try:
        scheme, token = authorization.split()
        if scheme.lower() != "bearer":
            raise HTTPException(status_code=401, detail="Invalid auth scheme")
    except ValueError:
        raise HTTPException(status_code=401, detail="Invalid auth header")

    try:
        from supabase import create_client, Client

        supabase: Client = create_client(
            settings.SUPABASE_URL,
            settings.SUPABASE_ANON_KEY
        )

        response = supabase.auth.get_user(token)

        if not response or not response.user:
            raise HTTPException(status_code=401, detail="Invalid or expired token")

        return {
            "id": response.user.id,
            "email": response.user.email,
        }

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=401, detail=f"Token verification failed: {str(e)}")


async def get_mongo_user_id(
    user: dict = Depends(verify_supabase_token),
) -> str:
    """
    Get MongoDB ObjectId for Supabase user.

    Automatically creates MongoDB user if doesn't exist.
    Shares the same users collection with FMEA/FMEDA/HAZOP backends.

    Returns:
        str: MongoDB ObjectId as string
    """
    supabase_user_id = user["id"]
    email = user["email"]

    # Get database using the get_database function
    db = await get_database()

    # Check if user already exists with Supabase ID
    mongo_user = await db.users.find_one({"supabaseId": supabase_user_id})

    if mongo_user:
        return str(mongo_user["_id"])

    # Check for old user by email (migration)
    old_user = await db.users.find_one({
        "email": email,
        "supabaseId": {"$exists": False}
    })

    if old_user:
        # Link old user to Supabase
        await db.users.update_one(
            {"_id": old_user["_id"]},
            {"$set": {
                "supabaseId": supabase_user_id,
                "migratedAt": datetime.utcnow()
            }}
        )

        old_user_id = str(old_user["_id"])
        logger.info(f"✅ [RELIABILITY-STD] Linked old user {old_user_id} to Supabase {supabase_user_id}")
        return old_user_id

    # Create new MongoDB user (usually created by FMEA backend first)
    new_user = {
        "supabaseId": supabase_user_id,
        "email": email,
        "name": email.split("@")[0],
        "createdAt": datetime.utcnow(),
        "lastLoginAt": datetime.utcnow(),
    }

    result = await db.users.insert_one(new_user)
    mongo_id = str(result.inserted_id)

    logger.info(f"✅ [RELIABILITY-STD] Created MongoDB user {mongo_id} for Supabase {supabase_user_id}")

    return mongo_id