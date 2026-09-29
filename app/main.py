# app/main.py
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1 import (
    backfill,
    effects,
    failure_modes,
    failure_rate,
    fault_simulation,
    fmeda_sheet,
    reliability_documents,
    reliability_components,
    runners,
    standards,
)
from app.config import settings
# Mongo is now LIVE: the project-scoped "Reliability Standards" document app
# persists documents/components, and auth's get_mongo_user_id needs the shared
# `users` collection. The stateless failure-rate engine itself still reads no
# DB -- only the document/component layer and auth do.
from app.db import connect_to_mongo, close_mongo_connection


@asynccontextmanager
async def lifespan(app: FastAPI):
    await connect_to_mongo()
    yield
    await close_mongo_connection()


app = FastAPI(
    title="SLIKWORKS Failure Rate Engine",
    description="IEC 61709 operating failure-rate calculation (Phase 1: ICs).",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(failure_rate.router, prefix="/api/v1", tags=["failure-rate"])
app.include_router(standards.router, prefix="/api/v1", tags=["standards"])
app.include_router(reliability_documents.router, prefix="/api/v1", tags=["reliability-standards"])
app.include_router(reliability_components.router, prefix="/api/v1", tags=["reliability-standards"])
# Stage 4: inject a computed failure mode into the stored netlist and simulate
# it. Reads the modes the engine produced; writes no failure-rate number.
app.include_router(fault_simulation.router, prefix="/api/v1", tags=["fault-simulation"])
# Runners: the machines that actually execute LTspice. This service is a Linux
# container in production and cannot run it, and cannot reach a laptop either,
# so laptops connect out and poll for work here.
app.include_router(runners.router, prefix="/api/v1", tags=["runners"])
# System effects and safety measures: the two lists the FMEDA form sheet is
# judged against. Neither can be derived from a netlist.
app.include_router(effects.router, prefix="/api/v1", tags=["reliability-standards"])
# The FMEDA form sheet: failure modes judged against system effects.
app.include_router(fmeda_sheet.router, prefix="/api/v1",
                   tags=["reliability-standards"])
# Feature 9: the Failure-modes step -- every row's modes before lambda, and
# setting a mode-only input (a draft merge, or a computed row's re-split).
app.include_router(failure_modes.router, prefix="/api/v1", tags=["reliability-standards"])
# Feature 10: re-apply a finished golden run's operating point to a
# document's components on demand (the automatic apply lives in
# fault_simulation._execute; this is the manual re-apply, D11/D17).
app.include_router(backfill.router, prefix="/api/v1", tags=["reliability-standards"])


@app.get("/")
async def root():
    return {"message": "Failure Rate Engine API is running"}


@app.get("/health")
async def health_check():
    return {"status": "healthy", "service": "failure-rate-engine"}