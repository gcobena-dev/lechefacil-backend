from __future__ import annotations

from datetime import date as DtDate
from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

CostCategory = Literal["ALIMENTO", "VETERINARIO", "MANO_DE_OBRA", "OTRO"]


class FarmCostCreate(BaseModel):
    date: DtDate
    category: CostCategory
    amount: Decimal = Field(ge=0, le=Decimal("9999999999"))
    lot_id: UUID | None = None
    description: str | None = Field(default=None, max_length=1000)


class FarmCostUpdate(BaseModel):
    """Partial update; `lot_id` / `description` accept null to clear them."""

    date: DtDate | None = None
    category: CostCategory | None = None
    amount: Decimal | None = Field(default=None, ge=0, le=Decimal("9999999999"))
    lot_id: UUID | None = None
    description: str | None = Field(default=None, max_length=1000)


class FarmCostResponse(BaseModel):
    id: UUID
    date: DtDate
    category: str
    amount: Decimal
    lot_id: UUID | None
    lot_name: str | None = None
    description: str | None
    recorded_by: UUID | None
    created_at: datetime
    updated_at: datetime
    version: int


class FarmCostListResponse(BaseModel):
    items: list[FarmCostResponse]
    total: int
    total_amount: Decimal
    limit: int
    offset: int
