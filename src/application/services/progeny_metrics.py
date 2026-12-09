"""How a bull's services and his (or a cow's) daughters do on this farm.

These are on-farm figures, the kind herd software reports by sire (DairyComp's
BREDSUM by sire, PCDART sire summaries): they show how a sire's daughters do
*under this farm's management*, not his genetic value, which only an official
proof (PTA) from many herds gives. Every figure is set against the rest of the
herd and comes only from what the farm already records: services and their
pregnancy checks, calvings (lactations), birth dates and departures.

Two separate things, as those tools keep them apart:
- The bull's services: conception of his semen and how his pregnancies ended.
- His daughters (also a cow's): heifer conception, cow conception, days open,
  age at first calving and how many are still in the herd. Milk is in
  services.progeny (same lactation-stage comparison).

A figure with no data is not returned. Fewer than MIN_N animals on either side
and it is only indicative (classic daughter comparisons ask for five).
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from uuid import UUID

from src.application.services.progeny import LactationSpan

MIN_N = 5
#: A pregnancy ended in a calving when the cow calved this many days after the service.
GESTATION_MIN, GESTATION_MAX = 240, 320
#: A confirmed pregnancy younger than this (days since service) is still on its way.
ONGOING_DAYS = 300
#: Females this old (or that have calved) count for "still in the herd".
ADULT_DAYS = 730

CONCEIVED = {"CONFIRMED", "LOST"}  # LOST: conceived, then lost (abortion)
RESOLVED = CONCEIVED | {"OPEN"}
GONE = {"SOLD": "sold", "CULLED": "culled", "DEAD": "dead"}


@dataclass(slots=True, frozen=True)
class Service:
    animal_id: UUID
    sire_catalog_id: UUID | None
    day: date
    status: str


def service_from_row(row: tuple) -> Service:
    animal_id, sire_catalog_id, when, status = row
    day = when.date() if isinstance(when, datetime) else when
    return Service(animal_id, sire_catalog_id, day, status)


@dataclass(slots=True)
class Facts:
    """Herd-wide records, loaded once."""

    today: date
    birth: dict[UUID, date]
    spans: list[LactationSpan]
    services: list[Service]
    #: SOLD / CULLED / DEAD, or None while in the herd.
    gone: dict[UUID, str | None] = field(default_factory=dict)
    _calvings: dict[UUID, list[date]] | None = None
    _first_lactation: dict[UUID, int] | None = None

    @property
    def calvings(self) -> dict[UUID, list[date]]:
        if self._calvings is None:
            c: dict[UUID, list[date]] = defaultdict(list)
            for x in self.spans:
                c[x.animal_id].append(x.start_date)
            self._calvings = {k: sorted(set(v)) for k, v in c.items()}
        return self._calvings

    def calved_before(self, animal_id: UUID, day: date) -> bool:
        """Whether a service on `day` was to a cow rather than a heifer."""
        if self.first_recorded_lactation(animal_id) > 1:
            return True  # she had calved before the farm started recording
        return any(c < day for c in self.calvings.get(animal_id, ()))

    def first_recorded_lactation(self, animal_id: UUID) -> int:
        if self._first_lactation is None:
            first: dict[UUID, tuple[date, int]] = {}
            for x in self.spans:
                if x.animal_id not in first or x.start_date < first[x.animal_id][0]:
                    first[x.animal_id] = (x.start_date, x.number)
            self._first_lactation = {k: v[1] for k, v in first.items()}
        return self._first_lactation.get(animal_id, 0)


@dataclass(slots=True)
class Metric:
    key: str
    group: str  # "services" | "daughters"
    better: str  # "lower" | "higher" | "neutral"
    value: float | None
    n: int  # animals (or services / pregnancies) behind `value`
    herd_value: float | None
    herd_n: int
    detail: dict | None = None

    @property
    def low_confidence(self) -> bool:
        return self.n < MIN_N or self.herd_n < MIN_N


def _mean(xs: list[float]) -> float | None:
    return sum(xs) / len(xs) if xs else None


# --- daughters -------------------------------------------------------------


def conception(facts: Facts, ids: set[UUID], *, as_cows: bool) -> tuple[float | None, int]:
    """Conceived / services with a result, for heifer or for cow services."""
    resolved = [
        s
        for s in facts.services
        if s.animal_id in ids
        and s.status in RESOLVED
        and facts.calved_before(s.animal_id, s.day) == as_cows
    ]
    conceived = sum(1 for s in resolved if s.status in CONCEIVED)
    cows = len({s.animal_id for s in resolved})
    return (conceived / len(resolved) if resolved else None), cows


def days_open(facts: Facts, ids: set[UUID]) -> tuple[float | None, int]:
    """Days from each calving to the service she conceived from (before the next calving)."""
    conceived: dict[UUID, list[date]] = defaultdict(list)
    for s in facts.services:
        if s.animal_id in ids and s.status in CONCEIVED:
            conceived[s.animal_id].append(s.day)
    values, cows = [], set()
    for animal_id in ids:
        calvings = facts.calvings.get(animal_id, [])
        for i, c in enumerate(calvings):
            nxt = calvings[i + 1] if i + 1 < len(calvings) else None
            hits = [d for d in conceived.get(animal_id, ()) if d > c and (nxt is None or d < nxt)]
            if hits:
                values.append((min(hits) - c).days)
                cows.add(animal_id)
    return _mean(values), len(cows)


def age_first_calving_months(facts: Facts, ids: set[UUID]) -> tuple[float | None, int]:
    ages = [
        (x.start_date - facts.birth[x.animal_id]).days / 30.4375
        for x in facts.spans
        if x.number == 1
        and x.animal_id in ids
        and facts.birth.get(x.animal_id)
        and x.start_date > facts.birth[x.animal_id]
    ]
    return _mean(ages), len(ages)


def still_in_herd(facts: Facts, ids: set[UUID]) -> tuple[float | None, int, dict]:
    """Share of adult females still in the herd, and how the others left."""
    limit = facts.today - timedelta(days=ADULT_DAYS)
    adults = [
        a for a in ids if a in facts.calvings or (facts.birth.get(a) and facts.birth[a] <= limit)
    ]
    left = {"sold": 0, "culled": 0, "dead": 0}
    for a in adults:
        code = facts.gone.get(a)
        if code:
            left[GONE.get(code, "sold")] += 1
    stayed = len(adults) - sum(left.values())
    return (stayed / len(adults) if adults else None), len(adults), left


def daughters_metrics(facts: Facts, daughters: set[UUID], others: set[UUID]) -> list[Metric]:
    out: list[Metric] = []
    for key, as_cows in (("heifer_conception", False), ("cow_conception", True)):
        v, n = conception(facts, daughters, as_cows=as_cows)
        if v is not None:
            hv, hn = conception(facts, others, as_cows=as_cows)
            out.append(Metric(key, "daughters", "higher", v, n, hv, hn))
    v, n = days_open(facts, daughters)
    if v is not None:
        hv, hn = days_open(facts, others)
        out.append(Metric("days_open", "daughters", "lower", v, n, hv, hn))
    v, n = age_first_calving_months(facts, daughters)
    if v is not None:
        hv, hn = age_first_calving_months(facts, others)
        out.append(Metric("age_first_calving_months", "daughters", "lower", v, n, hv, hn))
    v, n, left = still_in_herd(facts, daughters)
    if v is not None:
        hv, hn, _ = still_in_herd(facts, others)
        # Neutral: a sale can be a good heifer sold, not a failure
        out.append(Metric("still_in_herd", "daughters", "neutral", v, n, hv, hn, left))
    return out


# --- the bull's services ---------------------------------------------------


def _outcome(facts: Facts, s: Service) -> str:
    """calved | lost | ongoing | unknown, for a conceived service."""
    if s.status == "LOST":
        return "lost"
    for c in facts.calvings.get(s.animal_id, ()):
        if GESTATION_MIN <= (c - s.day).days <= GESTATION_MAX:
            return "calved"
    if (facts.today - s.day).days < ONGOING_DAYS:
        return "ongoing"
    return "unknown"


def service_metrics(facts: Facts, sire_ids: set[UUID]) -> list[Metric]:
    """Conception of this bull's services and how his pregnancies ended, against other bulls'."""
    mine = [s for s in facts.services if s.sire_catalog_id in sire_ids]
    rest = [s for s in facts.services if s.sire_catalog_id not in sire_ids]
    if not mine:
        return []
    out: list[Metric] = []

    def conception_of(services: list[Service]) -> tuple[float | None, int, int]:
        resolved = [s for s in services if s.status in RESOLVED]
        conceived = sum(1 for s in resolved if s.status in CONCEIVED)
        return (conceived / len(resolved) if resolved else None), len(resolved), conceived

    v, n, conceived = conception_of(mine)
    hv, hn, _ = conception_of(rest)
    pending = sum(1 for s in mine if s.status not in RESOLVED)
    if v is not None or pending:
        out.append(
            Metric(
                "semen_conception",
                "services",
                "higher",
                v,
                n,
                hv,
                hn,
                {"services": len(mine), "conceived": conceived, "pending": pending},
            )
        )

    def tally(services: list[Service]) -> dict[str, int]:
        counts = {"calved": 0, "lost": 0, "ongoing": 0, "unknown": 0}
        for s in services:
            if s.status in CONCEIVED:
                counts[_outcome(facts, s)] += 1
        return counts

    t_mine, t_rest = tally(mine), tally(rest)
    total = sum(t_mine.values())
    if total:
        decided = t_mine["calved"] + t_mine["lost"] + t_mine["unknown"]
        herd_decided = t_rest["calved"] + t_rest["lost"] + t_rest["unknown"]
        out.append(
            Metric(
                "pregnancy_loss",
                "services",
                "lower",
                t_mine["lost"] / decided if decided else None,
                decided,
                t_rest["lost"] / herd_decided if herd_decided else None,
                herd_decided,
                {"total": total, **t_mine},
            )
        )
    return out
