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


class MilkDeliveryUpdate(BaseModel):
    version: int
    date_time: datetime | None = None
    volume_l: Decimal | None = Field(default=None, gt=0)
    buyer_id: UUID | None = None
    notes: str | None = None


class MilkDeliveryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    date: DtDate
    date_time: datetime
    volume_l: Decimal
    buyer_id: UUID
    price_snapshot: Decimal
    currency: str
    amount: Decimal
    notes: str | None
    client_request_id: UUID | None = None
    recorded_by: UUID | None = None
    version: int
    created_at: datetime
    updated_at: datetime


class DeliverySummaryItem(BaseModel):
    period: str
    total_liters: Decimal
    total_amount: Decimal


class ReconciliationRow(BaseModel):
    date: DtDate
    produced: Decimal
    discarded_withdrawal: Decimal
    sellable: Decimal
    delivered: Decimal
    #: sellable - delivered (> 0: sellable milk not delivered)
    difference: Decimal


class ReconciliationTotals(BaseModel):
    produced: Decimal
    discarded_withdrawal: Decimal
    sellable: Decimal
    delivered: Decimal
    difference: Decimal


class ReconciliationResponse(BaseModel):
    date_from: DtDate
    date_to: DtDate
    days: list[ReconciliationRow]
    totals: ReconciliationTotals
