"""Cows whose milk dropped, from their daily production (live).

For day D, per cow:
- D itself is left out: during the day its afternoon milking is usually not
  recorded yet, and a half day looks like a drop;
- recent average = mean liters/day over the days with records in [D-3, D-1];
- baseline average = mean liters/day over the days with records in
  [D-17, D-4] (the 14 days before the recent window);
- days with fewer shifts than the cow usually has (the most common number of
  shifts per day in her baseline) are incomplete and are not counted;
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


def daily_shift_counts(productions: Iterable) -> dict[UUID, dict[date, int]]:
    """Number of distinct shifts recorded per cow and day."""
    shifts: dict[UUID, dict[date, set]] = {}
    for p in productions:
        if p.animal_id is None:
            continue
        shifts.setdefault(p.animal_id, {}).setdefault(p.date, set()).add(
            (getattr(p, "shift", None) or "").upper()
        )
    return {aid: {d: len(s) for d, s in days.items()} for aid, days in shifts.items()}


def window(on_date: date) -> tuple[date, date]:
    """First and last day of data the detection needs (D is not used)."""
    last = on_date - timedelta(days=1)
    return last - timedelta(days=RECENT_DAYS + BASELINE_DAYS - 1), last


def _typical_shifts(counts: list[int]) -> int:
    """Most common number of shifts per day (the larger one on a tie)."""
    if not counts:
        return 0
    return max(set(counts), key=lambda n: (counts.count(n), n))


def detect_production_drops(
    daily: dict[UUID, dict[date, Decimal]],
    on_date: date,
    shifts: dict[UUID, dict[date, int]] | None = None,
) -> list[ProductionDrop]:
    first_day, last_day = window(on_date)
    recent_from = last_day - timedelta(days=RECENT_DAYS - 1)
    drops: list[ProductionDrop] = []
    for animal_id, days in daily.items():
        cow_shifts = (shifts or {}).get(animal_id, {})
        base_days = [d for d in days if first_day <= d < recent_from]
        typical = _typical_shifts([cow_shifts.get(d, 0) for d in base_days])

        def complete(d: date, cow_shifts=cow_shifts, typical=typical) -> bool:
            return not cow_shifts or cow_shifts.get(d, 0) >= typical

        recent = [v for d, v in days.items() if recent_from <= d <= last_day and complete(d)]
        base = [days[d] for d in base_days if complete(d)]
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
