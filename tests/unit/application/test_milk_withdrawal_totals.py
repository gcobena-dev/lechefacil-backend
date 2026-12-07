from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

from src.application.services.milk_withdrawal import in_withdrawal, milk_by_day, reconcile

D = date(2026, 12, 6)


def prod(animal, day, vol, amount="0"):
    return SimpleNamespace(
        animal_id=animal, date=day, volume_l=Decimal(vol), amount=Decimal(amount)
    )


def test_discarded_and_sellable_per_day_and_reconciliation():
    sick, ok = uuid4(), uuid4()
    spans = {sick: [(D - timedelta(days=1), D)]}
    assert in_withdrawal(spans, sick, D)
    assert not in_withdrawal(spans, sick, D + timedelta(days=1))
    assert not in_withdrawal(spans, sick, D - timedelta(days=2))
    assert not in_withdrawal(spans, None, D)
    productions = [
        prod(sick, D, "10", "5"),
        prod(ok, D, "20", "10"),
        prod(sick, D + timedelta(days=1), "12", "6"),
    ]
    milk = milk_by_day(productions, spans)
    assert milk[D].produced == Decimal("30")
    assert milk[D].discarded == Decimal("10")
    assert milk[D].sellable == Decimal("20")
    assert milk[D].sellable_amount == Decimal("10")
    assert milk[D + timedelta(days=1)].discarded == 0

    days = reconcile(
        D - timedelta(days=1),
        D + timedelta(days=1),
        milk,
        {D: Decimal("18"), D + timedelta(days=1): Decimal("13")},
    )
    assert [
        (r.produced, r.discarded_withdrawal, r.sellable, r.delivered, r.difference) for r in days
    ] == [
        (0, 0, 0, 0, 0),
        (Decimal("30"), Decimal("10"), Decimal("20"), Decimal("18"), Decimal("2")),
        (Decimal("12"), 0, Decimal("12"), Decimal("13"), Decimal("-1")),
    ]
