from __future__ import annotations

from datetime import date as DtDate
from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

WeightMethod = Literal["BALANZA", "CINTA", "ESTIMADO"]


class WeightCreate(BaseModel):
    date: DtDate
    weight_kg: Decimal = Field(gt=0, le=2000)
    method: WeightMethod = "BALANZA"
    notes: str | None = Field(default=None, max_length=1000)


class WeightUpdate(BaseModel):
    date: DtDate | None = None
    weight_kg: Decimal | None = Field(default=None, gt=0, le=2000)
    method: WeightMethod | None = None
    notes: str | None = Field(default=None, max_length=1000)


class WeightResponse(BaseModel):
    id: UUID
    animal_id: UUID
    date: DtDate
    weight_kg: float
    method: str
    notes: str | None
    recorded_by: UUID | None
    created_at: datetime
    updated_at: datetime
    version: int


class WeightGain(BaseModel):
    count: int
    last_weight_kg: float | None
    last_weight_date: DtDate | None
    #: kg/day between the last two weighings
    adg_last_kg_day: float | None
    #: kg/day between the first and the last weighing
    adg_period_kg_day: float | None
    first_weight_date: DtDate | None


class AnimalWeightsResponse(BaseModel):
    animal_id: UUID
    gain: WeightGain
    items: list[WeightResponse]  # newest first


class WeightAnimal(BaseModel):
    id: UUID
    tag: str
    name: str | None


class HerdWeightItem(BaseModel):
    animal: WeightAnimal
    gain: WeightGain


class HerdWeightsResponse(BaseModel):
    total: int
    items: list[HerdWeightItem]


class BreedingSettings(BaseModel):
    min_breeding_age_months: int = Field(ge=1, le=60)
    min_breeding_weight_kg: Decimal = Field(gt=0, le=2000)


class BreedingSettingsUpdate(BaseModel):
    min_breeding_age_months: int | None = Field(default=None, ge=1, le=60)
    min_breeding_weight_kg: Decimal | None = Field(default=None, gt=0, le=2000)
