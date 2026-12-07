from __future__ import annotations

from datetime import date
from decimal import Decimal
from uuid import uuid4

from src.application.services.margin import (
    DeliveredMilk,
    ProducedMilk,
    compute_margin,
    line_to_dict,
)
from src.domain.models.farm_cost import FarmCost

T = uuid4()
LOT = uuid4()
A, B = uuid4(), uuid4()


def prod(day, animal, liters, sellable=True, price="0.5"):
    v = Decimal(liters)
    return ProducedMilk(
        day,
        animal,
        v,
        v if sellable else Decimal(0),
        v * Decimal(price) if sellable else Decimal(0),
    )


def cost(day, cat, amount, lot=None):
    return FarmCost.create(T, day, cat, Decimal(amount), lot_id=lot)


def test_iofc_per_month_with_deliveries_and_fallback():
    produced = [
        prod(date(2026, 9, 1), A, "10"),
        prod(date(2026, 9, 1), B, "8"),
        prod(date(2026, 9, 2), A, "10"),
        prod(date(2026, 10, 1), A, "10"),
        prod(date(2026, 10, 1), B, "6", sellable=False),  # withdrawal
    ]
    delivered = [
        DeliveredMilk(date(2026, 9, 2), Decimal("27"), Decimal("14.00"), Decimal("0.50")),
    ]
    costs = [
        cost(date(2026, 9, 5), "ALIMENTO", "6"),
        cost(date(2026, 9, 5), "VETERINARIO", "2"),
        cost(date(2026, 10, 3), "ALIMENTO", "1", lot=LOT),
    ]
    months, total = compute_margin(
        date(2026, 9, 1),
        date(2026, 10, 31),
        produced=produced,
        delivered=delivered,
        costs=costs,
        lot_of_animal={A: LOT, B: None},
        lot_names={LOT: "Lote 1"},
    )
    sep, oct_ = months
    assert sep.label == "Septiembre 2026" and sep.income_source == "deliveries"
    assert sep.income == Decimal("14.00") and sep.liters == 27
    assert sep.iofc == Decimal("8.00") and sep.margin == Decimal("6.00")
    assert sep.milking_cow_days == 3
    assert sep.iofc_per_liter == Decimal("8") / 27
    assert sep.iofc_per_cow_day == Decimal("8") / 3
    # October: no deliveries -> sellable production value (5 L of A at 0.5)
    assert oct_.income_source == "production_estimate"
    assert oct_.income == Decimal("5.0") and oct_.liters == 10
    assert oct_.iofc == Decimal("4.0")
    assert oct_.milking_cow_days == 2
    # Lot line: only A is in the lot, at the month's income per liter
    (lot,) = oct_.lots
    assert lot.label == "Lote 1" and lot.liters == 10 and lot.income == Decimal("5.0")
    assert lot.feed_cost == 1 and lot.iofc == Decimal("4.0") and lot.milking_cow_days == 1
    assert not sep.lots
    assert total.income_source == "mixed"
    assert total.income == Decimal("19.00") and total.feed_cost == 7 and total.iofc == 12
    assert [lot.key for lot in total.lots] == [str(LOT)]
    d = line_to_dict(sep)
    assert d["iofc_per_liter"] == 0.2963 and d["costs_by_category"]["VETERINARIO"] == 2.0


def test_empty_month_has_no_ratios():
    months, total = compute_margin(
        date(2026, 1, 1),
        date(2026, 1, 31),
        produced=[],
        delivered=[],
        costs=[],
        lot_of_animal={},
        lot_names={},
    )
    assert months[0].iofc_per_liter is None and months[0].iofc_per_cow_day is None
