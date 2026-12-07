from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID, uuid4

from src.utils.datetime_tz import local_date


@dataclass(slots=True)
class MilkDelivery:
    id: UUID
    tenant_id: UUID
    buyer_id: UUID
    date_time: datetime
    date: date
    volume_l: Decimal
    price_snapshot: Decimal
    currency: str
    amount: Decimal
    notes: str | None = None
    client_request_id: UUID | None = None
    recorded_by: UUID | None = None
    # Quality results (optional): fat / protein %, SCC and bacteria in thousands/mL
    fat_pct: Decimal | None = None
    protein_pct: Decimal | None = None
    scc: int | None = None
    bacteria_ufc: int | None = None
    deleted_at: datetime | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    version: int = 1

    @classmethod
    def create(
        cls,
        *,
        tenant_id: UUID,
        buyer_id: UUID,
        date_time: datetime,
        volume_l: Decimal,
        price_snapshot: Decimal,
        currency: str,
        amount: Decimal,
        notes: str | None = None,
        client_request_id: UUID | None = None,
        recorded_by: UUID | None = None,
        fat_pct: Decimal | None = None,
        protein_pct: Decimal | None = None,
        scc: int | None = None,
        bacteria_ufc: int | None = None,
    ) -> MilkDelivery:
        if date_time.tzinfo is None:
            date_time = date_time.replace(tzinfo=UTC)
        now = datetime.now(UTC)
        return cls(
            id=uuid4(),
            tenant_id=tenant_id,
            buyer_id=buyer_id,
            date_time=date_time,
            date=local_date(date_time),
            volume_l=volume_l,
            price_snapshot=price_snapshot,
            currency=currency,
            amount=amount,
            notes=notes,
            client_request_id=client_request_id,
            recorded_by=recorded_by,
            fat_pct=fat_pct,
            protein_pct=protein_pct,
            scc=scc,
            bacteria_ufc=bacteria_ufc,
            created_at=now,
            updated_at=now,
            version=1,
        )
