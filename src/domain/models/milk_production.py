from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID, uuid4

from src.utils.datetime_tz import local_date


@dataclass(slots=True)
class MilkProduction:
    id: UUID
    tenant_id: UUID
    animal_id: UUID | None
    buyer_id: UUID | None
    date_time: datetime
    date: date
    shift: str
    input_unit: str  # 'kg' | 'lb' | 'l'
    input_quantity: Decimal
    density: Decimal  # e.g., 1.03
    volume_l: Decimal
    lactation_id: UUID | None = None
    price_snapshot: Decimal | None = None
    currency: str = "USD"
    amount: Decimal | None = None
    notes: str | None = None
    client_request_id: UUID | None = None
    recorded_by: UUID | None = None
    deleted_at: datetime | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    version: int = 1

    @classmethod
    def create(
        cls,
        *,
        tenant_id: UUID,
        animal_id: UUID | None,
        buyer_id: UUID | None,
        lactation_id: UUID | None = None,
        date_time: datetime,
        shift: str,
        input_unit: str,
        input_quantity: Decimal,
        density: Decimal,
        volume_l: Decimal,
        price_snapshot: Decimal | None = None,
        currency: str = "USD",
        amount: Decimal | None = None,
        notes: str | None = None,
        client_request_id: UUID | None = None,
        recorded_by: UUID | None = None,
    ) -> MilkProduction:
        if date_time.tzinfo is None:
            date_time = date_time.replace(tzinfo=UTC)
        now = datetime.now(UTC)
        return cls(
            id=uuid4(),
            tenant_id=tenant_id,
            animal_id=animal_id,
            buyer_id=buyer_id,
            lactation_id=lactation_id,
            date_time=date_time,
            date=local_date(date_time),
            shift=shift,
            input_unit=input_unit,
            input_quantity=input_quantity,
            density=density,
            volume_l=volume_l,
            price_snapshot=price_snapshot,
            currency=currency,
            amount=amount,
            notes=notes,
            client_request_id=client_request_id,
            recorded_by=recorded_by,
            created_at=now,
            updated_at=now,
            version=1,
        )
