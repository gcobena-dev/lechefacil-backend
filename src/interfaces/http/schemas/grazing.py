from __future__ import annotations

from datetime import date as DtDate
from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

GrazingKind = Literal["PER_HEAD", "LEASE"]
MAX_MONEY = Decimal("9999999999")


class GrazingContractCreate(BaseModel):
    kind: GrazingKind
    name: str = Field(min_length=1, max_length=120)
    start_date: DtDate
    end_date: DtDate | None = None
    rate_per_head: Decimal | None = Field(default=None, gt=0, le=MAX_MONEY)
    total_amount: Decimal | None = Field(default=None, gt=0, le=MAX_MONEY)
    notes: str | None = Field(default=None, max_length=1000)


class GrazingContractUpdate(BaseModel):
    """Partial update; `end_date` / `notes` accept null to clear them."""

    name: str | None = Field(default=None, min_length=1, max_length=120)
    start_date: DtDate | None = None
    end_date: DtDate | None = None
    rate_per_head: Decimal | None = Field(default=None, gt=0, le=MAX_MONEY)
    total_amount: Decimal | None = Field(default=None, gt=0, le=MAX_MONEY)
    notes: str | None = Field(default=None, max_length=1000)


class GrazingContractResponse(BaseModel):
    id: UUID
    kind: GrazingKind
    name: str
    start_date: DtDate
    end_date: DtDate | None
    rate_per_head: Decimal | None
    total_amount: Decimal | None
    notes: str | None
    active: bool
    heads_today: int = Field(description="PER_HEAD: animals on the pasture today")
    cost_this_month: Decimal = Field(description="Accrued for the whole current month")
    monthly_lease: Decimal | None = Field(
        default=None, description="LEASE: total / months of the period"
    )
    created_at: datetime
    updated_at: datetime
    version: int


class GrazingStayResponse(BaseModel):
    id: UUID
    animal_id: UUID
    tag: str | None
    name: str | None
    start_date: DtDate
    end_date: DtDate | None


class GrazingStaysAdd(BaseModel):
    """Put animals on the pasture: picked one by one and/or every active animal of a lot."""

    animal_ids: list[UUID] = Field(default_factory=list, max_length=1000)
    lot_id: UUID | None = None
    start_date: DtDate


class GrazingStaysAddResponse(BaseModel):
    added: int
    already_there: int


class GrazingStaysExit(BaseModel):
    stay_ids: list[UUID] = Field(min_length=1, max_length=1000)
    end_date: DtDate
