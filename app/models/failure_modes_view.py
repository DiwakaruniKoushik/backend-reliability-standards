# app/models/failure_modes_view.py
"""What the Failure-modes step shows for one row (feature 9, D2).

Derived on every read, never stored: a draft's modes come from its IEC 61709
type, its effective mode-only input and the document environment, and a
computed row's come from its stored breakdown. `lambda_mode` is None until the
row has a lambda_op.
"""
from __future__ import annotations

from typing import Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field

ModesStatus = Literal["split", "needs_input", "not_tabulated", "no_type", "no_split"]
ModeKey = Literal["package_type", "ceramic_class", "nominal_voltage_v", "material"]


class ModeRow(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    mode: str
    label: str
    percent: float
    lambda_mode: Optional[float] = Field(None, alias="lambdaMode")
    #: Added by the user (Add failure mode), not tabulated by the standard.
    added: bool = False


class ModeInputState(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    key: ModeKey
    value: Optional[Union[str, float]] = None
    #: "request" (stored on the row) or the part-data source: "rule" | "ai" | "user".
    source: Optional[str] = None


class ModesView(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    component_id: str = Field(..., alias="componentId")
    name: str
    value_model: Optional[str] = Field(None, alias="valueModel")
    order: int = 0
    computed: bool
    mapping_confirmed: bool = Field(False, alias="mappingConfirmed")
    status: ModesStatus
    lambda_op: Optional[float] = Field(None, alias="lambdaOp")
    modes: list[ModeRow] = Field(default_factory=list)
    mode_group: Optional[str] = Field(None, alias="modeGroup")
    mode_input: Optional[ModeInputState] = Field(None, alias="modeInput")
    reason: Optional[str] = None


class ModeInputBody(BaseModel):
    """PUT /components/{id}/mode-input (D5). value None clears the key."""
    model_config = ConfigDict(populate_by_name=True)

    key: ModeKey
    value: Optional[Union[str, float]] = None
