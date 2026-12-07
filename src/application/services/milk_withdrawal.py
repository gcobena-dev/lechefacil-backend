"""Milk produced while the cow is in withdrawal, computed live.

A production of animal A on day D is "in withdrawal" when A has a (not
deleted) health record that happened on or before D (Ecuador day) with
`withdrawal_until >= D` (see domain.models.health_record). That milk must be
discarded: it is reported apart (`discarded`) and left out of the sellable
totals. Nothing is stored on the production.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from uuid import UUID

from src.utils.datetime_tz import local_date

Spans = dict[UUID, list[tuple[date, date]]]


def in_withdrawal(spans: Spans, animal_id: UUID | None, day: date) -> bool:
    if animal_id is None:
        return False
    return any(start <= day <= until for start, until in spans.get(animal_id, ()))


async def load_withdrawal_spans(
    uow,
    tenant_id: UUID,
    date_from: date,
    date_to: date,
    animal_ids: Iterable[UUID] | None = None,
) -> Spans:
    """{animal_id: [(first day, last day)]} of withdrawals touching the range (one query)."""
    rows = await uow.health_records.withdrawal_spans(
        tenant_id, date_from, date_to, animal_ids=list(animal_ids) if animal_ids else None
    )
    spans: Spans = {}
    for animal_id, occurred_at, until in rows:
        spans.setdefault(animal_id, []).append((local_date(occurred_at), until))
    return spans


@dataclass(slots=True)
class DayMilk:
    produced: Decimal = Decimal("0")
    discarded: Decimal = Decimal("0")
    produced_amount: Decimal = Decimal("0")
    discarded_amount: Decimal = Decimal("0")

    @property
    def sellable(self) -> Decimal:
        return self.produced - self.discarded

    @property
    def sellable_amount(self) -> Decimal:
        return self.produced_amount - self.discarded_amount


def milk_by_day(productions: Iterable, spans: Spans) -> dict[date, DayMilk]:
    """Produced and discarded liters (and value) per business day."""
    out: dict[date, DayMilk] = {}
    for p in productions:
        day = out.setdefault(p.date, DayMilk())
        vol = Decimal(str(p.volume_l or 0))
        amount = Decimal(str(p.amount or 0))
        day.produced += vol
        day.produced_amount += amount
        if in_withdrawal(spans, p.animal_id, p.date):
            day.discarded += vol
            day.discarded_amount += amount
    return out


@dataclass(slots=True)
class ReconciliationDay:
    date: date
    produced: Decimal
    discarded_withdrawal: Decimal
    sellable: Decimal
    delivered: Decimal

    @property
    def difference(self) -> Decimal:
        """Sellable milk not delivered (> 0) or delivered beyond it (< 0)."""
        return self.sellable - self.delivered


def reconcile(
    date_from: date,
    date_to: date,
    milk: dict[date, DayMilk],
    delivered: dict[date, Decimal],
) -> list[ReconciliationDay]:
    """One row per day of the range (days without data included, all zeros)."""
    out = []
    day = date_from
    while day <= date_to:
        m = milk.get(day, DayMilk())
        out.append(
            ReconciliationDay(
                date=day,
                produced=m.produced,
                discarded_withdrawal=m.discarded,
                sellable=m.sellable,
                delivered=delivered.get(day, Decimal("0")),
            )
        )
        day += timedelta(days=1)
    return out
