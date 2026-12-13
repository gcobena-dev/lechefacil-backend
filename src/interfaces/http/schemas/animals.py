from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

AnimalPurpose = Literal["LECHE", "CARNE", "DOBLE"]


class AnimalBase(BaseModel):
    tag: str
    name: str | None = None
    breed: str | None = None
    breed_variant: str | None = None
    breed_id: UUID | None = None  # optional FK
    birth_date: date | None = None
    lot: str | None = None
    lot_id: UUID | None = None  # optional FK
    status_id: UUID | None = None
    photo_url: str | None = None
    labels: list[str] = Field(default_factory=list, max_length=6)

    # Genealogy fields
    sex: str | None = None
    dam_id: UUID | None = None
    sire_id: UUID | None = None
    sire_catalog_id: UUID | None = None
    external_sire_code: str | None = None
    external_sire_registry: str | None = None
    purpose: AnimalPurpose | None = None

    @field_validator("labels")
    @classmethod
    def validate_labels(cls, v: list[str]) -> list[str]:
        if len(v) > 6:
            raise ValueError("Maximum 6 labels allowed")

        # Normalize and validate each label
        normalized = []
        for label in v:
            # Remove special characters, keep only alphanumeric
            clean_label = "".join(c for c in label if c.isalnum() or c.isspace()).strip()
            if not clean_label:
                continue
            # Max 30 characters per label
            if len(clean_label) > 30:
                raise ValueError("Each label must be 30 characters or less")
            normalized.append(clean_label)

        # Remove duplicates while preserving order
        seen = set()
        unique = []
        for label in normalized:
            label_lower = label.lower()
            if label_lower not in seen:
                seen.add(label_lower)
                unique.append(label)

        return unique


class AnimalCreate(AnimalBase):
    # Legacy support: allow status code string
    status: str | None = None


class AnimalUpdate(BaseModel):
    version: int
    name: str | None = None
    breed: str | None = None
    breed_variant: str | None = None
    breed_id: UUID | None = None
    birth_date: date | None = None
    lot: str | None = None
    lot_id: UUID | None = None
    status_id: UUID | None = None
    # Legacy support: allow status code string
    status: str | None = None
    photo_url: str | None = None
    labels: list[str] | None = None

    # Genealogy fields
    sex: str | None = None
    dam_id: UUID | None = None
    sire_id: UUID | None = None
    sire_catalog_id: UUID | None = None
    external_sire_code: str | None = None
    external_sire_registry: str | None = None
    purpose: AnimalPurpose | None = None

    @field_validator("labels")
    @classmethod
    def validate_labels(cls, v: list[str] | None) -> list[str] | None:
        if v is None:
            return v
        if len(v) > 6:
            raise ValueError("Maximum 6 labels allowed")

        # Normalize and validate each label
        normalized = []
        for label in v:
            # Remove special characters, keep only alphanumeric
            clean_label = "".join(c for c in label if c.isalnum() or c.isspace()).strip()
            if not clean_label:
                continue
            # Max 30 characters per label
            if len(clean_label) > 30:
                raise ValueError("Each label must be 30 characters or less")
            normalized.append(clean_label)

        # Remove duplicates while preserving order
        seen = set()
        unique = []
        for label in normalized:
            label_lower = label.lower()
            if label_lower not in seen:
                seen.add(label_lower)
                unique.append(label)

        return unique


class AnimalResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    tag: str
    name: str | None
    breed: str | None
    breed_variant: str | None = None
    breed_id: UUID | None = None
    birth_date: date | None
    lot: str | None
    lot_id: UUID | None = None
    status_id: UUID | None
    # Derived fields
    status_code: str | None = None
    status: str | None = None
    status_desc: str | None = None
    photo_url: str | None
    labels: list[str]

    # Genealogy fields
    sex: str | None = None
    dam_id: UUID | None = None
    sire_id: UUID | None = None
    sire_catalog_id: UUID | None = None
    external_sire_code: str | None = None
    external_sire_registry: str | None = None
    purpose: AnimalPurpose | None = None
    # Derived: tag/name of the parent animals, so the UI can show and link them
    dam_tag: str | None = None
    dam_name: str | None = None
    sire_tag: str | None = None
    sire_name: str | None = None
    sire_catalog_name: str | None = None

    # Disposition fields (read-only, set by events)
    disposition_at: datetime | None = None
    disposition_reason: str | None = None

    # Milk withdrawal, computed live from the health records (today, Ecuador).
    in_milk_withdrawal: bool = False
    withdrawal_until: date | None = None

    # Reproduction, computed live (today, Ecuador) from lactations and services.
    # repro_status: NOVILLA | VACIA | SERVIDA | PRENADA | SECA | FRESCA | DESCARTE
    repro_status: str | None = None
    days_in_milk: int | None = None
    lactation_number: int | None = None
    # Growth, computed live (today, Ecuador) from sex, age, calvings and the
    # CASTRATION event: TERNERO | TERNERA | TORETE | NOVILLO | TORO | VACONA | VACA.
    category: str | None = None
    last_weight_kg: float | None = None
    last_weight_date: date | None = None
    #: kg/day between the last two weighings
    adg_kg_day: float | None = None

    created_at: datetime
    updated_at: datetime
    version: int
    # Derived fields for attachments (optional in responses)
    primary_photo_url: str | None = None
    primary_photo_signed_url: str | None = None
    photos_count: int | None = None


class AnimalSummaryResponse(BaseModel):
    """Live reproductive and health status of one animal on `date`."""

    animal_id: UUID
    date: date
    # NOVILLA | VACIA | SERVIDA | PRENADA | SECA | FRESCA | DESCARTE (None for males)
    repro_status: str | None
    days_in_milk: int | None
    lactation_number: int | None
    lactation_id: UUID | None
    last_calving_date: date | None
    last_service_id: UUID | None
    last_service_date: date | None
    last_service_status: str | None  # PENDING | CONFIRMED | OPEN | LOST
    days_since_service: int | None
    pregnant: bool
    expected_calving_date: date | None
    dry_off_date: date | None
    next_heat_date: date | None
    in_milk_withdrawal: bool
    withdrawal_until: date | None
    udder_status: str | None  # SANA | INFECTADA | CRONICA | CURADA
    last_udder_test_on: date | None
    last_weight: float | None = None  # kg, latest weighing on or before `date`
    last_weight_date: date | None = None
    adg_last_kg_day: float | None = None  # kg/day between the last two weighings


class AnimalsListResponse(BaseModel):
    items: list[AnimalResponse]
    next_cursor: str | None = None
    total: int | None = None
    summary: AnimalsSummary | None = None


class AnimalValueResponse(BaseModel):
    animal_id: UUID
    date: date
    total_volume_l: Decimal
    price_per_l: Decimal
    currency: str
    amount: Decimal
    source: str  # deliveries_average | price_daily | tenant_default


class AnimalsSummary(BaseModel):
    production: int = 0
    withdrawn: int = 0
    other: int = 0
    total: int = 0
