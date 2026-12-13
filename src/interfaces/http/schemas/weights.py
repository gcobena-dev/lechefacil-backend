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


class WeaningOut(BaseModel):
    date: DtDate
    weight_kg: float
    age_days: int | None
    birth_weight_kg: float | None
    #: True when the birth weight was not recorded (35 kg assumed)
    birth_weight_estimated: bool
    #: Weaning weight adjusted to 205 days (None outside 120-300 days of age)
    adjusted_205_kg: float | None


class ProjectionOut(BaseModel):
    target_kg: float | None
    days_to_target: int | None
    projected_date: DtDate | None
    ready_for_sale: bool
    not_gaining: bool


class AnimalWeightsResponse(BaseModel):
    animal_id: UUID
    gain: WeightGain
    items: list[WeightResponse]  # newest first
    category: str | None = None
    projection: ProjectionOut | None = None
    weaning: WeaningOut | None = None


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


class GrowthAnimal(BaseModel):
    id: UUID
    tag: str
    name: str | None
    sex: str | None
    birth_date: DtDate | None
    lot: str | None
    lot_id: UUID | None
    category: str | None
    purpose: str | None


class GrowthItem(BaseModel):
    animal: GrowthAnimal
    gain: WeightGain
    projection: ProjectionOut


class GrowthSettingsOut(BaseModel):
    target_sale_weight_kg: float | None
    min_adg_kg_day: float


class GrowthResponse(BaseModel):
    """Every animal in the herd, with its weights (weighed or not)."""

    settings: GrowthSettingsOut
    items: list[GrowthItem]


class BulkWeightItem(BaseModel):
    animal_id: UUID
    weight_kg: Decimal = Field(gt=0, le=2000)
    notes: str | None = Field(default=None, max_length=1000)


class BulkWeightCreate(BaseModel):
    date: DtDate
    method: WeightMethod = "BALANZA"
    items: list[BulkWeightItem] = Field(min_length=1, max_length=500)


class BulkWeightResponse(BaseModel):
    created: int
    items: list[WeightResponse]


class BreedingSettings(BaseModel):
    min_breeding_age_months: int = Field(ge=1, le=60)
    min_breeding_weight_kg: Decimal = Field(gt=0, le=2000)


class BreedingSettingsUpdate(BaseModel):
    min_breeding_age_months: int | None = Field(default=None, ge=1, le=60)
    min_breeding_weight_kg: Decimal | None = Field(default=None, gt=0, le=2000)


class FarmProfileOut(BaseModel):
    """What the farm produces and its growth targets."""

    milk_enabled: bool
    beef_enabled: bool
    target_sale_weight_kg: float | None
    min_adg_kg_day: float


class FarmProfileUpdate(BaseModel):
    milk_enabled: bool | None = None
    beef_enabled: bool | None = None
    #: null clears it (no sale-weight projection)
    target_sale_weight_kg: Decimal | None = Field(default=None, gt=0, le=2000)
    min_adg_kg_day: Decimal | None = Field(default=None, ge=0, le=5)
