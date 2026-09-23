# app/models/standards.py
from __future__ import annotations

from typing import Optional

from pydantic import BaseModel


class StandardOut(BaseModel):
    id: str
    label: str
    edition: Optional[str]
    axes: list[str]
    vocabulary: Optional[str]
    fused: list[str]
    modes_requires_environment: bool
    operating_inputs: Optional[str]
    capabilities: list[str]
    axis_summaries: dict[str, str]


class StandardsCatalogueResponse(BaseModel):
    pivot_vocabulary: str
    standards: list[StandardOut]
