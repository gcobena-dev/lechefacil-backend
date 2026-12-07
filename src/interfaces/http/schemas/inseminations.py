from __future__ import annotations

from datetime import UTC, date, datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, field_validator


class InseminationCreate(BaseModel):
    animal_id: UUID
    service_date: datetime
    method: str  # AI, NATURAL, ET, IATF
    sire_catalog_id: UUID | None = None
    semen_inventory_id: UUID | None = None
    technician: str | None = None
    straw_count: int = 1
    heat_detected: bool = False
    protocol: str | None = None
    notes: str | None = None

    @field_validator("service_date")
    def ensure_aware_utc(cls, v: datetime) -> datetime:
        if v.tzinfo is None or v.tzinfo.utcoffset(v) is None:
            return v.replace(tzinfo=UTC)
        return v.astimezone(UTC)


class InseminationUpdate(BaseModel):
    service_date: datetime | None = None
    technician: str | None = None
    notes: str | None = None
    heat_detected: bool | None = None
    protocol: str | None = None
    sire_catalog_id: UUID | None = None

    @field_validator("service_date")
    def ensure_aware_utc(cls, v: datetime | None) -> datetime | None:
        if v is None:
            return v
        if v.tzinfo is None or v.tzinfo.utcoffset(v) is None:
            return v.replace(tzinfo=UTC)
        return v.astimezone(UTC)


class PregnancyCheckInput(BaseModel):
    result: str  # CONFIRMED, OPEN, LOST
    check_date: datetime
    checked_by: str | None = None

    @field_validator("check_date")
    def ensure_aware_utc(cls, v: datetime) -> datetime:
        if v.tzinfo is None or v.tzinfo.utcoffset(v) is None:
            return v.replace(tzinfo=UTC)
        return v.astimezone(UTC)


class InseminationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    animal_id: UUID
    animal_tag: str | None = None
    animal_name: str | None = None
    sire_catalog_id: UUID | None
    sire_name: str | None = None
    semen_inventory_id: UUID | None
    service_event_id: UUID | None
    service_date: datetime
    method: str
    technician: str | None
    straw_count: int
    heat_detected: bool
    protocol: str | None
    pregnancy_status: str
    pregnancy_check_date: datetime | None
    pregnancy_checked_by: str | None
    expected_calving_date: date | None
    calving_event_id: UUID | None
    notes: str | None
    #: Days since the service (only in /pending-checks).
    days_since_service: int | None = None
    created_at: datetime
    updated_at: datetime
    version: int


class InseminationListResponse(BaseModel):
    items: list[InseminationResponse]
    total: int
    limit: int
    offset: int
