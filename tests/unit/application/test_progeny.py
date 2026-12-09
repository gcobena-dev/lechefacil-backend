from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest

from src.application.services.progeny import (
    MIN_DAUGHTER_DAYS,
    LactationSpan,
    compare,
    cow_days,
    stage_of,
)

START = date(2026, 1, 1)


def milk(animal, liters, days, start=START, offset=0):
    return [(animal, start + timedelta(days=offset + i), Decimal(str(liters))) for i in range(days)]


def test_stages():
    assert [stage_of(d) for d in (0, 60, 61, 150, 151, 250, 251, 400)] == [0, 0, 1, 1, 2, 2, 3, 3]


def test_days_outside_a_lactation_are_dropped_and_calving_day_goes_to_the_new_one():
    cow = uuid4()
    spans = [
        LactationSpan(cow, 1, date(2025, 3, 1), START),
        LactationSpan(cow, 2, START, None),
    ]
    daily = milk(cow, 10, 3) + [(cow, date(2024, 1, 1), Decimal("9"))]
    days = cow_days(daily, spans)
    assert [(d.dim, d.parity) for d in days] == [(0, 2), (1, 2), (2, 2)]


def test_a_daughter_is_compared_with_cows_at_her_same_stage_and_parity():
    # Herd: mature cows give 20 L early and 10 L late; first-calvers 14 L early.
    herd_early = [uuid4() for _ in range(2)]
    herd_late = [uuid4() for _ in range(2)]
    heifer = uuid4()
    daughter = uuid4()
    spans, daily = [], []
    for c in herd_early:
        spans.append(LactationSpan(c, 3, START, None))
        daily += milk(c, 20, 40)
    for c in herd_late:
        spans.append(LactationSpan(c, 3, START - timedelta(days=200), None))
        daily += milk(c, 10, 40)
    spans.append(LactationSpan(heifer, 1, START, None))
    daily += milk(heifer, 14, 40)
    # The daughter is a first-calver early in milk giving 16.8 L: 20 % over first-calvers
    spans.append(LactationSpan(daughter, 1, START, None))
    daily += milk(daughter, 16.8, 40)

    res = compare(cow_days(daily, spans), [daughter])
    assert res.daughters_with_data == 1
    d = res.daughters[0]
    # (parity 1, early) baseline is the other first-calver, not the daughter herself
    assert d.expected_liters == pytest.approx(14)
    assert d.index == pytest.approx(0.2)
    assert res.herd_avg_liters == pytest.approx((20 * 80 + 10 * 80 + 14 * 40) / 200)
    assert res.low_confidence is True


def test_daughters_with_too_few_days_are_left_out_and_each_daughter_weighs_the_same():
    a, b, c, herd = uuid4(), uuid4(), uuid4(), uuid4()
    spans = [LactationSpan(x, 2, START, None) for x in (a, b, c, herd)]
    daily = milk(a, 10, 100) + milk(b, 20, MIN_DAUGHTER_DAYS) + milk(c, 30, MIN_DAUGHTER_DAYS - 1)
    daily += milk(herd, 15, 100)
    res = compare(cow_days(daily, spans), [a, b, c])
    assert {d.animal_id for d in res.daughters} == {a, b}
    assert res.avg_liters == pytest.approx(15)  # (10 + 20) / 2, not weighted by days
