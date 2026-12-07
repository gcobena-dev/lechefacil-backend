"""Cows whose milk dropped, from their daily production (live).

For day D, per cow:
- recent average = mean liters/day over the days with records in [D-2, D];
- baseline average = mean liters/day over the days with records in
  [D-16, D-3] (the 14 days before the recent window);
- a drop is reported when recent < 80 % of baseline, with at least 2 recent
  days, 7 baseline days and a baseline of at least 2 L/day (enough data and
  a cow really in milk).
Liters/day is the sum of every shift of that day.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from uuid import UUID

RECENT_DAYS = 3
BASELINE_DAYS = 14
THRESHOLD = Decimal("0.8")
MIN_RECENT_DAYS = 2
MIN_BASELINE_DAYS = 7
MIN_BASELINE_AVG = Decimal("2")


@dataclass(slots=True)
class ProductionDrop:
    animal_id: UUID
    recent_avg: Decimal
    baseline_avg: Decimal

    @property
    def ratio(self) -> Decimal:
        return self.recent_avg / self.baseline_avg

    @property
    def change_pct(self) -> int:
        """Negative percentage change, e.g. -34."""
        return int(((self.ratio - 1) * 100).to_integral_value())


def daily_liters(productions: Iterable) -> dict[UUID, dict[date, Decimal]]:
    out: dict[UUID, dict[date, Decimal]] = {}
    for p in productions:
        if p.animal_id is None:
            continue
        days = out.setdefault(p.animal_id, {})
        days[p.date] = days.get(p.date, Decimal("0")) + Decimal(str(p.volume_l))
    return out


def window(on_date: date) -> tuple[date, date]:
    """First and last day of data the detection needs."""
    return on_date - timedelta(days=RECENT_DAYS + BASELINE_DAYS - 1), on_date


def detect_production_drops(
    daily: dict[UUID, dict[date, Decimal]], on_date: date
) -> list[ProductionDrop]:
    recent_from = on_date - timedelta(days=RECENT_DAYS - 1)
    base_from = recent_from - timedelta(days=BASELINE_DAYS)
    drops: list[ProductionDrop] = []
    for animal_id, days in daily.items():
        recent = [v for d, v in days.items() if recent_from <= d <= on_date]
        base = [v for d, v in days.items() if base_from <= d < recent_from]
        if len(recent) < MIN_RECENT_DAYS or len(base) < MIN_BASELINE_DAYS:
            continue
        recent_avg = sum(recent, Decimal("0")) / len(recent)
        base_avg = sum(base, Decimal("0")) / len(base)
        if base_avg < MIN_BASELINE_AVG:
            continue
        if recent_avg < base_avg * THRESHOLD:
            drops.append(ProductionDrop(animal_id, recent_avg, base_avg))
    drops.sort(key=lambda d: d.ratio)
    return drops
