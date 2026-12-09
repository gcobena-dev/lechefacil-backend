"""How a cow's or a bull's daughters produce compared with the herd.

A daughter is compared with the herd *at the same point of the lactation*: each
of her milking days is set against the rest of the herd's average for that stage (days in
milk) and parity (first lactation or later), because a first-calver at 200 days
always gives less than a mature cow at 40. Summed over her days that gives what
she was "expected" to give; the index is actual / expected - 1.

Everything is computed live from the daily milk records and the lactations.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from uuid import UUID

#: Days-in-milk stages: early, peak/mid, mid-late, late.
STAGES = ((0, 60), (61, 150), (151, 250), (251, None))
#: A (parity, stage) average needs this many cow-days; otherwise the stage alone is used.
MIN_BUCKET_DAYS = 30
#: Milking days a daughter needs to be compared at all.
MIN_DAUGHTER_DAYS = 14
#: Fewer daughters than this and the comparison is only indicative.
MIN_DAUGHTERS = 5


def stage_of(dim: int) -> int:
    for i, (lo, hi) in enumerate(STAGES):
        if dim >= lo and (hi is None or dim <= hi):
            return i
    return 0


@dataclass(slots=True, frozen=True)
class LactationSpan:
    animal_id: UUID
    number: int
    start_date: date
    end_date: date | None


@dataclass(slots=True, frozen=True)
class CowDay:
    animal_id: UUID
    day: date
    liters: float
    dim: int
    parity: int  # 1 = first lactation, 2 = later


def cow_days(
    daily: list[tuple[UUID, date, Decimal]], lactations: list[LactationSpan]
) -> list[CowDay]:
    """Each day's liters with its days in milk; days outside any lactation are dropped."""
    by_animal: dict[UUID, list[LactationSpan]] = defaultdict(list)
    for lac in lactations:
        by_animal[lac.animal_id].append(lac)
    for spans in by_animal.values():
        spans.sort(key=lambda x: x.start_date, reverse=True)
    out = []
    for animal_id, day, liters in daily:
        # Latest lactation started by then and not ended before (calving day: the new one)
        lac = next(
            (
                x
                for x in by_animal.get(animal_id, ())
                if x.start_date <= day and (x.end_date is None or day <= x.end_date)
            ),
            None,
        )
        if lac is None or liters <= 0:
            continue
        out.append(
            CowDay(
                animal_id,
                day,
                float(liters),
                (day - lac.start_date).days,
                1 if lac.number <= 1 else 2,
            )
        )
    return out


@dataclass(slots=True)
class Baseline:
    by_parity_stage: dict[tuple[int, int], tuple[float, int]]
    by_stage: dict[int, tuple[float, int]]

    def expected(self, d: CowDay) -> float | None:
        st = stage_of(d.dim)
        avg, n = self.by_parity_stage.get((d.parity, st), (0.0, 0))
        if n >= MIN_BUCKET_DAYS:
            return avg
        avg, n = self.by_stage.get(st, (0.0, 0))
        return avg if n else None


def baseline(days: list[CowDay]) -> Baseline:
    ps: dict[tuple[int, int], list[float]] = defaultdict(list)
    s: dict[int, list[float]] = defaultdict(list)
    for d in days:
        st = stage_of(d.dim)
        ps[(d.parity, st)].append(d.liters)
        s[st].append(d.liters)
    return Baseline(
        {k: (sum(v) / len(v), len(v)) for k, v in ps.items()},
        {k: (sum(v) / len(v), len(v)) for k, v in s.items()},
    )


@dataclass(slots=True)
class DaughterPerformance:
    animal_id: UUID
    milking_days: int
    avg_liters: float
    expected_liters: float  # the rest of the herd at her same stages
    index: float  # actual / expected - 1
    last_dim: int
    lactation_number: int  # parity group of her latest day (1 or 2 = later)


@dataclass(slots=True)
class ProgenyComparison:
    daughters: list[DaughterPerformance]
    daughters_with_data: int
    avg_liters: float | None
    expected_liters: float | None
    index: float | None
    low_confidence: bool
    herd_avg_liters: float | None


def compare(days: list[CowDay], daughter_ids: list[UUID]) -> ProgenyComparison:
    wanted = set(daughter_ids)
    # Against the rest of the herd: with few cows, a daughter in her own
    # baseline would pull the comparison towards zero.
    base = baseline([d for d in days if d.animal_id not in wanted])
    per: dict[UUID, list[tuple[CowDay, float]]] = defaultdict(list)
    for d in days:
        if d.animal_id in wanted:
            exp = base.expected(d)
            if exp:
                per[d.animal_id].append((d, exp))
    daughters = []
    total_actual = total_expected = 0.0
    total_days = 0
    for animal_id, rows in per.items():
        if len(rows) < MIN_DAUGHTER_DAYS:
            continue
        actual = sum(d.liters for d, _ in rows)
        expected = sum(e for _, e in rows)
        last = max(rows, key=lambda r: r[0].day)[0]
        daughters.append(
            DaughterPerformance(
                animal_id,
                len(rows),
                actual / len(rows),
                expected / len(rows),
                actual / expected - 1,
                last.dim,
                last.parity,
            )
        )
        # Every daughter weighs the same, however many days she milked
        total_actual += actual / len(rows)
        total_expected += expected / len(rows)
        total_days += len(rows)
    daughters.sort(key=lambda x: x.index, reverse=True)
    n = len(daughters)
    others = [d.liters for d in days if d.animal_id not in wanted]
    herd = sum(others) / len(others) if others else None
    return ProgenyComparison(
        daughters,
        n,
        total_actual / n if n else None,
        total_expected / n if n else None,
        total_actual / total_expected - 1 if n and total_expected else None,
        n < MIN_DAUGHTERS,
        herd,
    )
