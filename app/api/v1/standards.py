# app/api/v1/standards.py
"""GET /standards -- the catalogue the frontend builds every norm choice from
(spec D21). Static reference data; no auth, like the taxonomy endpoints."""

from __future__ import annotations

from fastapi import APIRouter

from app.models.standards import StandardOut, StandardsCatalogueResponse
from app.standards import catalogue

router = APIRouter(tags=["standards"])


def _ordered(axes) -> list[str]:
    return [a for a in catalogue.AXES if a in axes]


@router.get("/standards", response_model=StandardsCatalogueResponse)
def list_standards() -> StandardsCatalogueResponse:
    return StandardsCatalogueResponse(
        pivot_vocabulary=catalogue.PIVOT_VOCABULARY,
        standards=[
            StandardOut(
                id=s.id, label=s.label, edition=s.edition, axes=_ordered(s.axes),
                vocabulary=s.vocabulary, fused=_ordered(s.fused),
                modes_requires_environment=s.modes_requires_environment,
                operating_inputs=s.operating_inputs,
                capabilities=sorted(s.capabilities), axis_summaries=dict(s.axis_summaries),
            )
            for s in catalogue.all_standards()
        ],
    )
