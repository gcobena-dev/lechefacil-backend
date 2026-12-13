from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

HealthEventTypeLiteral = Literal["VACCINATION", "TREATMENT", "VET_OBSERVATION", "EMERGENCY"]


class HealthRecordCreate(BaseModel):
    """Schema for creating health records.

    Event types:
    - VACCINATION: { vaccine_name, next_dose_date?, veterinarian?, cost?, notes? }
    - TREATMENT: { medication, duration_days?, withdrawal_days?, veterinarian?, cost?, notes? }
    - VET_OBSERVATION: { veterinarian?, cost?, notes? }
    - EMERGENCY: { veterinarian?, cost?, notes? }
    """

    event_type: HealthEventTypeLiteral = Field(
        ...,
        description="Event type: VACCINATION, TREATMENT, VET_OBSERVATION, EMERGENCY",
    )
    occurred_at: datetime

    # Common fields
    veterinarian: str | None = None
    cost: Decimal | None = Field(default=None, ge=0)
    notes: str | None = None

    # Vaccination fields
    vaccine_name: str | None = None
    next_dose_date: date | None = None

    # Treatment fields
    medication: str | None = None
    duration_days: int | None = Field(default=None, ge=0)
    # Days the milk must be discarded. Any event type may carry one; the
    # withdrawal ends on event day (+ duration_days) + withdrawal_days.
    withdrawal_days: int | None = Field(default=None, ge=0)
    #: Days before the animal can go to slaughter (meat withdrawal).
    meat_withdrawal_days: int | None = Field(default=None, ge=0)
    # Health protocol this record applies (optional)
    protocol_id: UUID | None = None

    @field_validator("occurred_at")
    def ensure_aware_utc(cls, v: datetime) -> datetime:
        """Ensure `occurred_at` is timezone-aware and in UTC."""
        if v.tzinfo is None or v.tzinfo.utcoffset(v) is None:
            return v.replace(tzinfo=UTC)
        return v.astimezone(UTC)


class HealthRecordBulkCreate(HealthRecordCreate):
    """The same event for many animals: `animal_ids` and/or every active animal of `lot_id`."""

    animal_ids: list[UUID] = Field(default_factory=list, max_length=1000)
    lot_id: UUID | None = None


class HealthRecordBulkResponse(BaseModel):
    created: int
    items: list[HealthRecordResponse]


class HealthRecordUpdate(BaseModel):
    """Schema for updating health records."""

    occurred_at: datetime | None = None
    veterinarian: str | None = None
    cost: Decimal | None = Field(default=None, ge=0)
    notes: str | None = None
    vaccine_name: str | None = None
    next_dose_date: date | None = None
    medication: str | None = None
    duration_days: int | None = Field(default=None, ge=0)
    withdrawal_days: int | None = Field(default=None, ge=0)
    #: Days before the animal can go to slaughter (meat withdrawal).
    meat_withdrawal_days: int | None = Field(default=None, ge=0)
    protocol_id: UUID | None = None

    @field_validator("occurred_at")
    def ensure_aware_utc(cls, v: datetime | None) -> datetime | None:
        """Ensure `occurred_at` is timezone-aware and in UTC."""
        if v is None:
            return None
        if v.tzinfo is None or v.tzinfo.utcoffset(v) is None:
            return v.replace(tzinfo=UTC)
        return v.astimezone(UTC)


class HealthRecordResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    animal_id: UUID
    event_type: str
    occurred_at: datetime

    # Common fields
    veterinarian: str | None
    cost: Decimal | None
    notes: str | None

    # Vaccination fields
    vaccine_name: str | None
    next_dose_date: date | None

    # Treatment fields
    medication: str | None
    duration_days: int | None
    withdrawal_days: int | None
    withdrawal_until: date | None
    meat_withdrawal_days: int | None = None
    meat_withdrawal_until: date | None = None
    protocol_id: UUID | None = None

    # Audit
    recorded_by: UUID | None = None
    created_at: datetime
    updated_at: datetime
    version: int


class HealthRecordListResponse(BaseModel):
    items: list[HealthRecordResponse]
    total: int
    limit: int
    offset: int


class HealthRecordAnimal(BaseModel):
    id: UUID
    tag: str
    name: str | None = None


class HerdHealthRecordResponse(HealthRecordResponse):
    """A record of the herd-wide list, with its animal and live withdrawal flag."""

    animal: HealthRecordAnimal | None = None
    #: Whether this record keeps the animal in milk withdrawal today.
    in_withdrawal: bool = False


class HerdHealthRecordListResponse(BaseModel):
    items: list[HerdHealthRecordResponse]
    total: int
    limit: int
    offset: int


class AttachmentInfo(BaseModel):
    """Simplified attachment info for frontend."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    filename: str
    url: str
    mime_type: str
    size_bytes: int | None
    is_image: bool = False


class HealthRecordWithAttachments(HealthRecordResponse):
    """Health record with attached files."""

    attachments: list[AttachmentInfo] = []
