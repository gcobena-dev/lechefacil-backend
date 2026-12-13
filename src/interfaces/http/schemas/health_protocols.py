from __future__ import annotations

from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from src.interfaces.http.schemas.health_records import HealthEventTypeLiteral

ProtocolScopeLiteral = Literal["ALL", "FEMALES", "LOT"]


class _ProtocolFields(BaseModel):
    @model_validator(mode="after")
    def _check(self):
        scope = getattr(self, "scope", None)
        if scope == "LOT" and getattr(self, "lot_id", None) is None:
            raise ValueError("lot_id is required when scope is LOT")
        lo, hi = getattr(self, "min_age_months", None), getattr(self, "max_age_months", None)
        if lo is not None and hi is not None and lo > hi:
            raise ValueError("min_age_months must be <= max_age_months")
        return self


class HealthProtocolCreate(_ProtocolFields):
    name: str = Field(min_length=1, max_length=120)
    event_type: HealthEventTypeLiteral = "VACCINATION"
    product: str | None = Field(default=None, max_length=255)
    interval_days: int = Field(gt=0, le=3650)
    scope: ProtocolScopeLiteral = "ALL"
    lot_id: UUID | None = None
    min_age_months: int | None = Field(default=None, ge=0)
    max_age_months: int | None = Field(default=None, ge=0)
    withdrawal_days: int | None = Field(default=None, ge=0)
    meat_withdrawal_days: int | None = Field(default=None, ge=0)
    active: bool = True
    notes: str | None = None


class HealthProtocolUpdate(_ProtocolFields):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    event_type: HealthEventTypeLiteral | None = None
    product: str | None = Field(default=None, max_length=255)
    interval_days: int | None = Field(default=None, gt=0, le=3650)
    scope: ProtocolScopeLiteral | None = None
    lot_id: UUID | None = None
    min_age_months: int | None = Field(default=None, ge=0)
    max_age_months: int | None = Field(default=None, ge=0)
    withdrawal_days: int | None = Field(default=None, ge=0)
    meat_withdrawal_days: int | None = Field(default=None, ge=0)
    active: bool | None = None
    notes: str | None = None


class HealthProtocolResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    event_type: str
    product: str | None
    interval_days: int
    scope: str
    lot_id: UUID | None
    min_age_months: int | None
    max_age_months: int | None
    withdrawal_days: int | None
    meat_withdrawal_days: int | None = None
    active: bool
    notes: str | None
    created_at: datetime
    updated_at: datetime
    version: int


class ProtocolDueAnimal(BaseModel):
    id: UUID
    tag: str
    name: str | None = None


class ProtocolDueItem(BaseModel):
    protocol_id: UUID
    protocol_name: str
    event_type: str
    product: str | None
    animal: ProtocolDueAnimal
    due_date: date
    days_until: int  # negative = overdue
    last_applied_on: date | None
    first_time: bool
    status: Literal["OVERDUE", "DUE", "UPCOMING"]


class ProtocolDueResponse(BaseModel):
    date: date
    within_days: int
    total: int
    items: list[ProtocolDueItem]
