from __future__ import annotations

from datetime import date as DtDate
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class MilkDeliveryCreate(BaseModel):
    date_time: datetime
    volume_l: Decimal = Field(gt=0)
    buyer_id: UUID | None = None
    notes: str | None = None
    # Deliveries have no natural key (same buyer, same day, several loads), so
    # this device-generated id is the only thing that keeps an offline retry
    # from silently creating a second delivery.
    client_request_id: UUID | None = None
    fat_pct: Decimal | None = Field(default=None, ge=0, le=20)
    protein_pct: Decimal | None = Field(default=None, ge=0, le=20)
    scc: int | None = Field(default=None, ge=0, le=100000)  # thousands/mL
    bacteria_ufc: int | None = Field(default=None, ge=0, le=100000)  # thousands/mL


class MilkDeliveryUpdate(BaseModel):
    version: int = Field(description="The delivery's current version; a stale one answers 409")
    date_time: datetime | None = Field(
        default=None,
        description="New date and time. Moving it to another day: ADMIN only, never a future day",
    )
    volume_l: Decimal | None = Field(default=None, gt=0)
    buyer_id: UUID | None = None
    notes: str | None = None
    fat_pct: Decimal | None = Field(default=None, ge=0, le=20)
    protein_pct: Decimal | None = Field(default=None, ge=0, le=20)
    scc: int | None = Field(default=None, ge=0, le=100000)  # thousands/mL
    bacteria_ufc: int | None = Field(default=None, ge=0, le=100000)  # thousands/mL


class QualityAdjustmentDetail(BaseModel):
    fat: Decimal
    protein: Decimal
    scc: Decimal
    ufc: Decimal


class MilkDeliveryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    date: DtDate
    date_time: datetime
    volume_l: Decimal
    buyer_id: UUID
    #: Money is None for the roles that cannot see it (interfaces/http/money.py).
    price_snapshot: Decimal | None
    currency: str
    amount: Decimal | None
    notes: str | None
    client_request_id: UUID | None = None
    recorded_by: UUID | None = None
    fat_pct: Decimal | None = None
    protein_pct: Decimal | None = None
    scc: int | None = None
    bacteria_ufc: int | None = None
    #: Computed live from the buyer's quality_rules (0 without rules or results).
    quality_adjustment_per_liter: Decimal | None = Decimal("0")
    quality_adjustment_total: Decimal | None = Decimal("0")
    amount_with_quality: Decimal | None = None
    quality_adjustment_detail: QualityAdjustmentDetail | None = None
    version: int
    created_at: datetime
    updated_at: datetime


class DeliverySummaryItem(BaseModel):
    period: str
    total_liters: Decimal
    total_amount: Decimal | None


class ReconciliationRow(BaseModel):
    date: DtDate
    produced: Decimal
    discarded_withdrawal: Decimal
    sellable: Decimal
    delivered: Decimal
    #: sellable - delivered (> 0: sellable milk not delivered)
    difference: Decimal
    delivered_amount: Decimal | None = Decimal("0")
    quality_adjustment: Decimal | None = Decimal("0")
    delivered_amount_with_quality: Decimal | None = Decimal("0")


class ReconciliationTotals(BaseModel):
    produced: Decimal
    discarded_withdrawal: Decimal
    sellable: Decimal
    delivered: Decimal
    difference: Decimal
    delivered_amount: Decimal | None = Decimal("0")
    quality_adjustment: Decimal | None = Decimal("0")
    delivered_amount_with_quality: Decimal | None = Decimal("0")


class ReconciliationResponse(BaseModel):
    date_from: DtDate
    date_to: DtDate
    days: list[ReconciliationRow]
    totals: ReconciliationTotals
