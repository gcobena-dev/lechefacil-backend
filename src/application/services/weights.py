"""Weights: average daily gain and breeding readiness, computed live.

- ADG (average daily gain, kg/day) between the last two weighings:
  (last - previous) / days between them; over the period: (last - first) /
  days between the first and the last weighing. None with fewer than two
  weighings or when they share the date.
- Weighings dated after the reference day are ignored.
- Ready to breed (heifers): age >= `min_breeding_age_months` and the last
  weight >= `min_breeding_weight_kg` (farm settings, default 15 months and
  350 kg). Without any weighing the age alone decides and the result says
  so (`basis = "age_only"`); with a weighing below the minimum she is not
  ready yet.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from uuid import UUID

DEFAULT_MIN_BREEDING_AGE_MONTHS = 15
DEFAULT_MIN_BREEDING_WEIGHT_KG = Decimal("350")


@dataclass(slots=True)
class WeightStats:
    count: int
    first: object | None  # AnimalWeight
    previous: object | None
    last: object | None

    @staticmethod
    def _adg(a, b) -> float | None:
        if a is None or b is None:
            return None
        days = (b.date - a.date).days
        if days <= 0:
            return None
        return round(float(Decimal(str(b.weight_kg)) - Decimal(str(a.weight_kg))) / days, 3)

    @property
    def adg_last(self) -> float | None:
        return self._adg(self.previous, self.last)

    @property
    def adg_period(self) -> float | None:
        return self._adg(self.first, self.last) if self.count >= 2 else None

    @property
    def last_weight_kg(self) -> float | None:
        return float(self.last.weight_kg) if self.last is not None else None


def weight_stats(weights: Iterable, on_date: date | None = None) -> WeightStats:
    ordered = sorted(
        (w for w in weights if on_date is None or w.date <= on_date),
        key=lambda w: (w.date, w.created_at),
    )
    return WeightStats(
        count=len(ordered),
        first=ordered[0] if ordered else None,
        previous=ordered[-2] if len(ordered) >= 2 else None,
        last=ordered[-1] if ordered else None,
    )


def stats_by_animal(weights: Iterable, on_date: date | None = None) -> dict[UUID, WeightStats]:
    by: dict[UUID, list] = {}
    for w in weights:
        by.setdefault(w.animal_id, []).append(w)
    return {aid: weight_stats(ws, on_date) for aid, ws in by.items()}


@dataclass(slots=True)
class Readiness:
    ready: bool
    basis: str  # age_weight | age_only
    months: int
    weight_kg: float | None
    note: str | None = None


def breeding_readiness(
    months: int,
    last_weight_kg: float | None,
    min_months: int = DEFAULT_MIN_BREEDING_AGE_MONTHS,
    min_weight_kg: Decimal | float = DEFAULT_MIN_BREEDING_WEIGHT_KG,
) -> Readiness:
    if months < min_months:
        basis = "age_only" if last_weight_kg is None else "age_weight"
        return Readiness(False, basis, months, last_weight_kg)
    if last_weight_kg is None:
        return Readiness(True, "age_only", months, None, "sin peso registrado")
    ok = last_weight_kg >= float(min_weight_kg)
    return Readiness(ok, "age_weight", months, last_weight_kg)


async def breeding_settings(uow, tenant_id: UUID) -> tuple[int, Decimal]:
    cfg = await uow.tenant_config.get(tenant_id)
    if cfg is None:
        return DEFAULT_MIN_BREEDING_AGE_MONTHS, DEFAULT_MIN_BREEDING_WEIGHT_KG
    return (
        cfg.min_breeding_age_months or DEFAULT_MIN_BREEDING_AGE_MONTHS,
        Decimal(str(cfg.min_breeding_weight_kg or DEFAULT_MIN_BREEDING_WEIGHT_KG)),
    )
