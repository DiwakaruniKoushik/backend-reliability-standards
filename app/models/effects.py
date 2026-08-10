# app/models/effects.py
"""
The two lists an FMEDA form sheet is judged against.

WHERE THEY COME FROM
    A system effect is a consequence at vehicle/system level -- "loss of
    braking assist", not "output goes low". A safety measure is a declared
    diagnostic: a comparator, a range check, a watchdog. Neither can be derived
    from a netlist, which is why they are supplied by the user rather than
    computed. They arrive from the project's FMEA, from a document the user
    photographs, or by hand.

WHY THEY LIVE ON THE DOCUMENT
    They are content, not configuration: two documents in one project can
    legitimately be judged against different effect sets, and a form sheet is
    meaningless without the exact list it was generated from.
"""

from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, ConfigDict, Field


class SystemEffect(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    id: str
    title: str
    description: str = ""
    #: "fmea" when imported, "image" when extracted, "manual" when typed.
    source: str = "manual"
    linked_fmea_effect_id: Optional[str] = Field(None, alias="linkedFmeaEffectId")


class SafetyMeasure(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    id: str
    name: str
    description: str = ""
    source: str = "manual"


class EffectsData(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    system_effects: list[SystemEffect] = Field(default_factory=list,
                                               alias="systemEffects")
    safety_measures: list[SafetyMeasure] = Field(default_factory=list,
                                                 alias="safetyMeasures")
