# app/models/factor_model.py
"""Read-only factor-model descriptions for the acceleration step (feature 7, D2).
Static reference data: what each part type's acceleration-factor model is made
of. Nothing here is computed."""

from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field

from app.models.failure_rate import ComponentType


class FactorReferenceOut(BaseModel):
    label: str
    value: str


class FactorDescriptionOut(BaseModel):
    key: str = Field(..., description="factor key as in breakdown.factors, e.g. 'pi_T'")
    symbol: str
    title: str
    subtitle: str
    reference: list[FactorReferenceOut] = Field(default_factory=list)
    formula: str
    auto: bool = Field(False, description="nothing for the user to enter")
    optional: bool = Field(False, description="applies only when the user opts in (pi_W)")


class FactorModelOut(BaseModel):
    component_class: str
    technology: str
    subtype: str
    found: bool
    equation: str
    note: Optional[str] = None
    factors: list[FactorDescriptionOut] = Field(default_factory=list)


class FactorModelsRequest(BaseModel):
    operating_norm: str
    components: list[ComponentType] = Field(..., max_length=1000)


class FactorModelsResponse(BaseModel):
    operating_norm: str
    models: list[FactorModelOut]
