from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

Pricing = Literal["PER_KG", "PER_HEAD", "TOTAL"]
Channel = Literal["FERIA", "MATADERO", "INTERMEDIARIO", "FINCA", "OTRO"]
WeightMethod = Literal["BALANZA", "CINTA", "ESTIMADO"]


class TradeTermsIn(BaseModel):
    """Money and paperwork of a purchase or sale."""

    date: date
    pricing: Pricing
    contact_id: UUID | None = None
    price_per_kg: Decimal | None = Field(default=None, gt=0)
    price_per_head: Decimal | None = Field(default=None, gt=0)
    total_amount: Decimal | None = Field(default=None, gt=0)
    transport_cost: Decimal = Field(default=Decimal("0"), ge=0)
    commission_cost: Decimal = Field(default=Decimal("0"), ge=0)
    other_costs: Decimal = Field(default=Decimal("0"), ge=0)
    channel: Channel | None = None
    weight_method: WeightMethod = "BALANZA"
    guide_number: str | None = Field(default=None, max_length=64)
    notes: str | None = None


class SaleLineIn(BaseModel):
    animal_id: UUID
    weight_kg: Decimal | None = Field(default=None, gt=0, le=3000)
    #: This animal's own price; leave it out to compute it from the trade.
    amount: Decimal | None = Field(default=None, ge=0)


class PurchaseLineIn(BaseModel):
    """A bought animal: a new one (tag and sex at least) or one already
    registered (`animal_id`)."""

    animal_id: UUID | None = None
    tag: str | None = Field(default=None, max_length=64)
    sex: Literal["FEMALE", "MALE"] | None = None
    name: str | None = Field(default=None, max_length=120)
    breed_id: UUID | None = None
    birth_date: date | None = None
    lot_id: UUID | None = None
    status_code: str | None = None
    weight_kg: Decimal | None = Field(default=None, gt=0, le=3000)
    amount: Decimal | None = Field(default=None, ge=0)


class SaleCreate(TradeTermsIn):
    animals: list[SaleLineIn] = Field(min_length=1, max_length=500)
    #: Sell even if some animal is in meat withdrawal (the user saw the warning).
    accept_withdrawal: bool = False


class PurchaseCreate(TradeTermsIn):
    animals: list[PurchaseLineIn] = Field(min_length=1, max_length=500)


class TradeAnimalsAdd(BaseModel):
    sale: list[SaleLineIn] | None = None
    purchase: list[PurchaseLineIn] | None = None
    accept_withdrawal: bool = False


class TradeLineUpdate(BaseModel):
    weight_kg: Decimal | None = Field(default=None, gt=0, le=3000)
    amount: Decimal | None = Field(default=None, ge=0)


class TradeVoid(BaseModel):
    reason: str = Field(min_length=1)


class TradeFromEvents(TradeTermsIn):
    event_ids: list[UUID] = Field(min_length=1, max_length=500)


class TradeLineOut(BaseModel):
    animal_id: UUID
    tag: str | None = None
    name: str | None = None
    sex: str | None = None
    weight_kg: float | None = None
    gross: float | None = None
    expenses: float = 0
    net: float | None = None
    own_amount: bool = False
    #: The animal is still in the herd (for a sale: the sale was voided).
    removed: bool = False


class TradeOut(BaseModel):
    id: UUID
    kind: str
    date: date
    contact_id: UUID | None = None
    contact_name: str | None = None
    pricing: str
    price_per_kg: float | None = None
    price_per_head: float | None = None
    total_amount: float | None = None
    transport_cost: float = 0
    commission_cost: float = 0
    other_costs: float = 0
    channel: str | None = None
    weight_method: str
    guide_number: str | None = None
    notes: str | None = None
    heads: int
    kg: float
    gross: float
    expenses: float
    net: float
    avg_price_per_kg: float | None = None
    avg_price_per_head: float | None = None
    missing_weight: int = 0
    tags: list[str] = Field(default_factory=list)
    voided_at: datetime | None = None
    void_reason: str | None = None
    created_at: datetime
    updated_at: datetime
    version: int


class TradeDetailOut(TradeOut):
    animals: list[TradeLineOut] = Field(default_factory=list)


class LegacySaleOut(BaseModel):
    """A sale recorded one by one (SALE event), not yet part of a trade."""

    event_id: UUID
    animal_id: UUID
    tag: str | None = None
    name: str | None = None
    date: date
    price: float | None = None
    buyer: str | None = None


class TradeSummary(BaseModel):
    sold_heads: int = 0
    sold_kg: float = 0
    sales_gross: float = 0
    sales_expenses: float = 0
    sales_net: float = 0
    avg_sale_price_per_kg: float | None = None
    bought_heads: int = 0
    bought_kg: float = 0
    purchases_cost: float = 0
    avg_purchase_price_per_kg: float | None = None
    legacy_sales_heads: int = 0
    legacy_sales_amount: float = 0


class TradeListOut(BaseModel):
    items: list[TradeOut]
    legacy_sales: list[LegacySaleOut]
    summary: TradeSummary


class TradeUndoOut(BaseModel):
    trade: TradeOut | None = None
    reactivated: list[UUID] = Field(default_factory=list)
    removed: list[UUID] = Field(default_factory=list)
    kept: list[UUID] = Field(default_factory=list)


class AnimalTradeOut(BaseModel):
    """One trade of an animal, with what that animal brought or cost."""

    trade_id: UUID
    kind: str
    date: date
    contact_name: str | None = None
    channel: str | None = None
    weight_kg: float | None = None
    gross: float | None = None
    expenses: float = 0
    net: float | None = None
    price_per_kg: float | None = None
    voided: bool = False


class AnimalValueOut(BaseModel):
    """What the animal is worth today (services/beef.value_animal)."""

    category: str | None = None
    kg: float | None = None
    #: The weight was carried forward with its daily gain
    projected: bool = False
    price_per_kg: float | None = None
    price_per_head: float | None = None
    source: str | None = None  # price | sales
    #: None: no weight or price to value it
    value: float | None = None


class AnimalTradesOut(BaseModel):
    items: list[AnimalTradeOut]
    #: Sale net - purchase cost - potreraje, when the sale and purchase are known.
    result: float | None = None
    legacy_sale_price: float | None = None
    #: Potreraje of its stays, from its purchase (or birth) to its sale (or today)
    grazing_cost: float | None = None
    #: Only while it is in the herd
    estimated_value: AnimalValueOut | None = None


class MeatWithdrawalOut(BaseModel):
    animal_id: UUID
    tag: str | None = None
    until: date
