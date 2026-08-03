# app/db.py
"""
MongoDB wiring -- DORMANT in Phase 1.

The failure-rate calculation is stateless: it reads no database and writes
nothing, so connect_to_mongo / close_mongo_connection are NOT called by
main.py yet (the lifespan lines are commented out). This module is here, in
the house shape, so that when the taxonomy (or stored parts/lambda_ref data)
moves to Mongo you: (1) uncomment the two lifespan lines in main.py, and
(2) swap ModuleTaxonomyAdapter for a Mongo-backed TaxonomyPort in deps.py.
"""

from motor.motor_asyncio import AsyncIOMotorClient

from app.config import settings


class Database:
    client: AsyncIOMotorClient = None


db = Database()


async def get_database():
    return db.client[settings.DATABASE_NAME]


async def connect_to_mongo():
    db.client = AsyncIOMotorClient(settings.MONGODB_URL)
    print("Connected to MongoDB")


async def close_mongo_connection():
    db.client.close()
    print("Closed MongoDB connection")