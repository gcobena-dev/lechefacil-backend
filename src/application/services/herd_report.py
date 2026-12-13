"""Reporte del hato (Hato), computed live: stock, movements and mortality.

Each animal enters the herd on its purchase date (a PURCHASE event) or else on
its birth date (else the day it was registered), and leaves on its
disposition date (else the date of its SALE, DEATH or CULL event). The stock of
a day counts the animals inside on that day; voided events do not count. An
animal with a sold, dead or culled status but no date for it (old records) is
left out and counted in `undated_exits`.

- stock by category: the animals in the herd on `date_to`, by their live
  category (services/growth) with heads, weighed heads and average weight.
- months: for each month of the range, births, purchases, sales, deaths and
  culls, the stock at the end of the month, and the category changes: the
  animals in the herd at both ends of the month whose live category moved
  (a calf that became a torete, a heifer that calved...). The category on a
  past day uses the first calving (lactations) and the castration date.
- mortality: deaths / average stock of the range (start and end), as a
  percentage; calf mortality counts deaths before 12 months of age over the
  births of the range plus the calves at the start.
- weaning: WEANING events of the range over the births of the range.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date
from uuid import UUID

from src.application.services.growth import castrated_ids, has_calved, live_category
from src.application.services.health_protocols import age_in_months
from src.application.services.herd_status import load_herd_status
from src.application.services.weights import stats_by_animal
from src.domain.models.animal_status import INACTIVE_STATUS_CODES
from src.utils.datetime_tz import local_date

EXIT_TYPES = {"SALE": "sales", "DEATH": "deaths", "CULL": "culls"}
CATEGORY_ORDER = ("TERNERO", "TERNERA", "TORETE", "NOVILLO", "TORO", "VACONA", "VACA", None)


@dataclass(slots=True)
class CategoryStock:
    category: str | None
    heads: int = 0
    weighed: int = 0
    total_kg: float = 0.0

    @property
    def avg_kg(self) -> float | None:
        return round(self.total_kg / self.weighed, 1) if self.weighed else None


@dataclass(slots=True)
class MonthMovements:
    month: str  # YYYY-MM
    births: int = 0
    purchases: int = 0
    sales: int = 0
    deaths: int = 0
    culls: int = 0
    category_changes: int = 0
    stock_end: int = 0


@dataclass(slots=True)
class HerdReport:
    date_from: date
    date_to: date
    stock_start: int
    stock_end: int
    by_category: list[CategoryStock]
    months: list[MonthMovements]
    totals: MonthMovements
    mortality_pct: float | None
    calf_deaths: int
    calf_mortality_pct: float | None
    weanings: int
    weaning_pct: float | None
    #: Deaths of the range by cause (data.cause or reason), most frequent first
    death_causes: list[tuple[str, int]] = field(default_factory=list)
    #: Sold, dead or culled animals without the date they left (left out)
    undated_exits: int = 0


def _months(date_from: date, date_to: date) -> list[str]:
    out, y, m = [], date_from.year, date_from.month
    while (y, m) <= (date_to.year, date_to.month):
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def _month_end(month: str, date_to: date) -> date:
    y, m = int(month[:4]), int(month[5:])
    nxt = date(y + 1, 1, 1) if m == 12 else date(y, m + 1, 1)
    return min(date.fromordinal(nxt.toordinal() - 1), date_to)


def _pct(n: int, d: float) -> float | None:
    return round(n * 100 / d, 1) if d > 0 else None


async def build_herd_report(uow, tenant_id: UUID, date_from: date, date_to: date) -> HerdReport:
    animals = await uow.animals.list(tenant_id)
    statuses = await uow.animal_statuses.list_for_tenant(tenant_id)
    inactive = {st.id for st in statuses if st.code in INACTIVE_STATUS_CODES}
    events_by_type = {
        t: [e for e in await uow.animal_events.list_by_type(tenant_id, t) if e.voided_at is None]
        for t in ("PURCHASE", "SALE", "DEATH", "CULL", "WEANING")
    }
    purchased_on: dict[UUID, date] = {}
    for e in events_by_type["PURCHASE"]:
        purchased_on.setdefault(e.animal_id, local_date(e.occurred_at))
    exit_event: dict[UUID, object] = {}
    for t in EXIT_TYPES:
        for e in events_by_type[t]:
            exit_event[e.animal_id] = e

    def entry(a) -> date:
        if a.id in purchased_on:
            return purchased_on[a.id]
        return a.birth_date or local_date(a.created_at)

    def exit_day(a) -> date | None:
        if a.disposition_at:
            return local_date(a.disposition_at)
        e = exit_event.get(a.id)
        return local_date(e.occurred_at) if e else None

    undated = [a for a in animals if a.status_id in inactive and exit_day(a) is None]
    undated_ids = {a.id for a in undated}
    animals = [a for a in animals if a.id not in undated_ids]

    def inside(a, day: date) -> bool:
        x = exit_day(a)
        return entry(a) <= day and (x is None or x > day)

    months = [MonthMovements(m) for m in _months(date_from, date_to)]
    by_month = {m.month: m for m in months}
    totals = MonthMovements("total")

    def in_range(d: date | None) -> bool:
        return d is not None and date_from <= d <= date_to

    calf_deaths = 0
    causes: Counter[str] = Counter()
    for a in animals:
        if a.id in purchased_on:
            d = purchased_on[a.id]
            if in_range(d):
                by_month[d.strftime("%Y-%m")].purchases += 1
                totals.purchases += 1
        elif in_range(a.birth_date):
            by_month[a.birth_date.strftime("%Y-%m")].births += 1
            totals.births += 1
        x = exit_day(a)
        if in_range(x):
            e = exit_event.get(a.id)
            kind = EXIT_TYPES.get(e.type if e else "", "culls")
            month = by_month[x.strftime("%Y-%m")]
            setattr(month, kind, getattr(month, kind) + 1)
            setattr(totals, kind, getattr(totals, kind) + 1)
            if kind == "deaths":
                if a.birth_date and age_in_months(a.birth_date, x) < 12:
                    calf_deaths += 1
                data = (e.data or {}) if e else {}
                causes[(data.get("cause") or data.get("reason") or "Sin causa").strip()] += 1

    start_day = date.fromordinal(date_from.toordinal() - 1)
    stock_start = sum(1 for a in animals if inside(a, start_day))
    for m in months:
        m.stock_end = sum(1 for a in animals if inside(a, _month_end(m.month, date_to)))
    stock_end = sum(1 for a in animals if inside(a, date_to))
    totals.stock_end = stock_end

    # Stock by category on date_to (category as of that day)
    herd = [a for a in animals if inside(a, date_to)]
    herd_status = await load_herd_status(uow, tenant_id, herd, date_to)
    castrated = await castrated_ids(uow, tenant_id)

    # Category changes of each month
    present = [a for a in animals if entry(a) <= date_to]
    first_calving: dict[UUID, date] = {}
    for lac in await uow.lactations.list_started_by(
        tenant_id, date_to, animal_ids=[a.id for a in present]
    ):
        prev = first_calving.get(lac.animal_id)
        if prev is None or lac.start_date < prev:
            first_calving[lac.animal_id] = lac.start_date
    castrated_on: dict[UUID, date] = {}
    for e in await uow.animal_events.list_by_type(tenant_id, "CASTRATION"):
        if e.voided_at is None:
            d = local_date(e.occurred_at)
            castrated_on[e.animal_id] = min(d, castrated_on.get(e.animal_id, d))
    # A cow marked as calved without lactation records was a cow all along
    calved_always = {
        a.id for a in herd if a.id not in first_calving and has_calved(herd_status.get(a.id))
    }

    def category_on(a, day: date) -> str | None:
        calved = a.id in calved_always or (a.id in first_calving and first_calving[a.id] <= day)
        castr = a.id in castrated_on and castrated_on[a.id] <= day
        return live_category(a.sex, a.birth_date, day, calved=calved, castrated=castr)

    for m in months:
        y, mo = int(m.month[:4]), int(m.month[5:])
        before = max(date(y, mo, 1), date_from)
        before = date.fromordinal(before.toordinal() - 1)
        end = _month_end(m.month, date_to)
        m.category_changes = sum(
            1
            for a in present
            if inside(a, before)
            and inside(a, end)
            and category_on(a, before) is not None
            and category_on(a, before) != category_on(a, end)
        )
        totals.category_changes += m.category_changes
    stats = stats_by_animal(
        await uow.animal_weights.list(tenant_id, animal_ids=[a.id for a in herd]), date_to
    )
    cats: dict[str | None, CategoryStock] = defaultdict(lambda: CategoryStock(None))
    for a in herd:
        c = live_category(
            a.sex,
            a.birth_date,
            date_to,
            calved=has_calved(herd_status.get(a.id)),
            castrated=a.id in castrated,
        )
        row = cats[c]
        row.category = c
        row.heads += 1
        st = stats.get(a.id)
        if st is not None and st.last is not None:
            row.weighed += 1
            row.total_kg += st.last_weight_kg
    by_category = [cats[c] for c in CATEGORY_ORDER if c in cats]

    avg_stock = (stock_start + stock_end) / 2
    calves_start = sum(
        1
        for a in animals
        if inside(a, start_day) and a.birth_date and age_in_months(a.birth_date, start_day) < 12
    )
    weanings = sum(1 for e in events_by_type["WEANING"] if in_range(local_date(e.occurred_at)))
    return HerdReport(
        date_from=date_from,
        date_to=date_to,
        stock_start=stock_start,
        stock_end=stock_end,
        by_category=by_category,
        months=months,
        totals=totals,
        mortality_pct=_pct(totals.deaths, avg_stock),
        calf_deaths=calf_deaths,
        calf_mortality_pct=_pct(calf_deaths, totals.births + calves_start),
        weanings=weanings,
        weaning_pct=_pct(weanings, totals.births),
        death_causes=causes.most_common(),
        undated_exits=len(undated),
    )
