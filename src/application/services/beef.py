"""Carne: herd valuation and profitability per animal and per lot, computed live.

Valuation on a day: each animal in the herd is worth its weight x the price
per kg of its category (else its price per head). The weight is the last
weighing, carried forward to the day with its daily gain for a growing
animal (services/growth) gaining weight, weighed in the last 120 days
(counted in `projected`). The price of a category is the latest reference
price dated on or before the day for that category, else the latest one for
every category (category None), else the average price per kg of the farm's
own sales of the last 180 days (source "sales"). Without any of those the
animal stays unvalued.

Profitability of the animals sold in a range: the sale's net (after its
expenses) minus what the animal cost when it was bought (its purchase's net,
expenses included) minus its potreraje: the PER_HEAD pasture days of its
stays, from its purchase (or birth) to the sale. Animals born on the farm
have no purchase cost.

Per lot (the animal's current lot), over the range, for every animal that
was in the herd at some point of it:
- kg produced: per animal, the weight at the end (the sale weight, else the
  last weighing up to the end) minus the weight at the start (the purchase
  weight when bought in the range, else the last weighing up to the start,
  else its first weighing in the range). Summed, that is the plan's
  "weight gain + kg sold - kg bought". Animals without both ends count apart.
- daily gain: those kg over the days between the two weights.
- costs: the farm's costs recorded for the lot plus the potreraje of its
  animals, both in the range. Costs without a lot (and land leases) are not
  spread: the margin report has them.
- cost per kg produced: costs / kg produced.
- result: sales net - purchases net - costs, of the range (the cash the lot
  moved, without the animals still in it).
- value now: what the lot's animals still in the herd are worth on the last
  day of the range (or today), as in the herd valuation.
Only animals raised for meat (purpose CARNE or DOBLE, services/growth) count,
so the milking lots of a mixed farm stay out.

Sales by month and destination (`channel` of the trade): heads, kg, net and
the average price per kg.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from uuid import UUID

from src.application.services.grazing import accrue_contract
from src.application.services.growth import (
    GROWING,
    RECENT_WEIGHING_DAYS,
    castrated_ids,
    has_calved,
    live_category,
)
from src.application.services.herd_status import load_herd_status
from src.application.services.livestock_trades import trade_money
from src.application.services.weights import stats_by_animal
from src.domain.models.animal_status import INACTIVE_STATUS_CODES
from src.utils.datetime_tz import local_date

SALES_REFERENCE_DAYS = 180
Q2 = Decimal("0.01")


def _q(x: Decimal | None) -> Decimal | None:
    return x.quantize(Q2) if x is not None else None


def price_for(prices: list, category: str | None, on_date: date):
    """The reference price of `category` on `on_date` (prices newest first)."""
    valid = [p for p in prices if p.date <= on_date]
    own = next((p for p in valid if p.category == category and category is not None), None)
    return own or next((p for p in valid if p.category is None), None)


@dataclass(slots=True)
class ValuationRow:
    category: str | None
    heads: int = 0
    weighed: int = 0
    kg: Decimal = Decimal("0")
    #: Heads whose weight was carried forward with their daily gain
    projected: int = 0
    value: Decimal = Decimal("0")
    unvalued: int = 0
    price_per_kg: Decimal | None = None
    price_per_head: Decimal | None = None
    source: str | None = None  # price | sales | None


@dataclass(slots=True)
class Valuation:
    date: date
    heads: int
    value: Decimal
    unvalued: int
    projected: int
    rows: list[ValuationRow]
    sales_reference_per_kg: Decimal | None


async def _sales_reference(uow, tenant_id: UUID, on_date: date) -> Decimal | None:
    trades = await uow.livestock_trades.list(
        tenant_id,
        date_from=on_date - timedelta(days=SALES_REFERENCE_DAYS),
        date_to=on_date,
        kind="SALE",
    )
    if not trades:
        return None
    lines = await uow.livestock_trades.list_lines(tenant_id, trade_ids=[t.id for t in trades])
    by_trade = defaultdict(list)
    for x in lines:
        by_trade[x.trade_id].append(x)
    gross = kg = Decimal("0")
    for t in trades:
        m = trade_money(t, by_trade[t.id])
        for line in m.lines:
            if line.gross is not None and line.weight_kg:
                gross += line.gross
                kg += line.weight_kg
    return (gross / kg).quantize(Decimal("0.0001")) if kg > 0 else None


async def herd_animals(uow, tenant_id: UUID) -> list:
    statuses = await uow.animal_statuses.list_for_tenant(tenant_id)
    inactive = {s.id for s in statuses if s.code in INACTIVE_STATUS_CODES}
    animals = await uow.animals.list(tenant_id, is_active=True)
    return [a for a in animals if a.disposition_at is None and a.status_id not in inactive]


def weight_on(stats, category: str | None, on_date: date) -> tuple[Decimal | None, bool]:
    """(kg on `on_date`, whether it was carried forward with the daily gain)."""
    if stats is None or stats.last is None:
        return None, False
    kg = Decimal(str(stats.last_weight_kg))
    days = (on_date - stats.last.date).days
    adg = stats.adg_last
    if category in GROWING and adg and adg > 0 and 0 < days <= RECENT_WEIGHING_DAYS:
        return (kg + Decimal(str(adg)) * days).quantize(Decimal("0.1")), True
    return kg, False


async def value_herd(
    uow, tenant_id: UUID, on_date: date, *, animals: list | None = None
) -> Valuation:
    """The herd (or just `animals`) valued on `on_date`."""
    if animals is None:
        animals = await herd_animals(uow, tenant_id)
    prices = await uow.livestock_prices.list(tenant_id)
    reference = await _sales_reference(uow, tenant_id, on_date)
    herd = await load_herd_status(uow, tenant_id, animals, on_date)
    castrated = await castrated_ids(uow, tenant_id)
    stats = stats_by_animal(
        await uow.animal_weights.list(tenant_id, animal_ids=[a.id for a in animals]), on_date
    )
    rows: dict[str | None, ValuationRow] = {}
    for a in animals:
        cat = live_category(
            a.sex,
            a.birth_date,
            on_date,
            calved=has_calved(herd.get(a.id)),
            castrated=a.id in castrated,
        )
        row = rows.get(cat)
        if row is None:
            row = rows[cat] = ValuationRow(cat)
            p = price_for(prices, cat, on_date)
            if p is not None:
                row.price_per_kg, row.price_per_head, row.source = (
                    p.price_per_kg,
                    p.price_per_head,
                    "price",
                )
            elif reference is not None:
                row.price_per_kg, row.source = reference, "sales"
        row.heads += 1
        kg, projected = weight_on(stats.get(a.id), cat, on_date)
        if kg is not None:
            row.weighed += 1
            row.kg += kg
            row.projected += projected
        if kg is not None and row.price_per_kg is not None:
            row.value += kg * Decimal(str(row.price_per_kg))
        elif row.price_per_head is not None:
            row.value += Decimal(str(row.price_per_head))
        else:
            row.unvalued += 1
    order = ("TERNERO", "TERNERA", "TORETE", "NOVILLO", "TORO", "VACONA", "VACA", None)
    out = [rows[c] for c in order if c in rows]
    for r in out:
        r.value = _q(r.value)
    return Valuation(
        date=on_date,
        heads=sum(r.heads for r in out),
        value=_q(sum((r.value for r in out), Decimal("0"))),
        unvalued=sum(r.unvalued for r in out),
        projected=sum(r.projected for r in out),
        rows=out,
        sales_reference_per_kg=reference,
    )


@dataclass(slots=True)
class AnimalValue:
    """What one animal of the herd is worth on a day (as in value_herd)."""

    category: str | None
    kg: Decimal | None
    projected: bool
    price_per_kg: Decimal | None
    price_per_head: Decimal | None
    source: str | None
    value: Decimal | None


async def value_animal(uow, tenant_id: UUID, animal, on_date: date) -> AnimalValue | None:
    """None when the animal left the herd."""
    if animal is None or animal.disposition_at is not None:
        return None
    if animal.status_id is not None:
        status = await uow.animal_statuses.get_by_id(animal.status_id)
        if status is not None and status.code in INACTIVE_STATUS_CODES:
            return None
    (row,) = (await value_herd(uow, tenant_id, on_date, animals=[animal])).rows
    return AnimalValue(
        category=row.category,
        kg=row.kg if row.weighed else None,
        projected=bool(row.projected),
        price_per_kg=row.price_per_kg,
        price_per_head=row.price_per_head,
        source=row.source,
        value=None if row.unvalued else row.value,
    )


async def grazing_to_date(uow, tenant_id: UUID, animal_id: UUID, start: date, end: date):
    """Potreraje of one animal's PER_HEAD stays from `start` to `end`."""
    contracts = [c for c in await uow.grazing.list_contracts(tenant_id) if c.kind == "PER_HEAD"]
    if not contracts:
        return Decimal("0")
    stays = await uow.grazing.list_stays(tenant_id, [c.id for c in contracts])
    return grazing_of(contracts, stays, animal_id, start, end)


@dataclass(slots=True)
class AnimalResult:
    animal_id: UUID
    tag: str
    name: str | None
    lot: str | None
    sale_date: date
    sale_kg: Decimal | None
    sale_net: Decimal | None
    purchase_date: date | None = None
    purchase_kg: Decimal | None = None
    purchase_cost: Decimal | None = None
    grazing_cost: Decimal | None = None
    days: int | None = None
    kg_gained: Decimal | None = None
    adg_kg_day: float | None = None
    result: Decimal | None = None


@dataclass(slots=True)
class LotResult:
    lot: str | None
    #: Animals in the herd at some point of the range
    heads: int = 0
    sold_heads: int = 0
    sale_net: Decimal = Decimal("0")
    purchase_cost: Decimal = Decimal("0")
    #: The lot's farm costs plus the potreraje of its animals, in the range
    costs: Decimal = Decimal("0")
    kg_produced: Decimal = Decimal("0")
    #: Animals with a weight at both ends (the ones in kg_produced)
    weighed_heads: int = 0
    adg_kg_day: float | None = None
    cost_per_kg: Decimal | None = None
    #: Sales - purchases - costs of the range (cash, without the stock)
    result: Decimal = Decimal("0")
    #: Its animals still in the herd and what they are worth (value_herd)
    heads_now: int = 0
    value_now: Decimal | None = None
    unvalued_now: int = 0


@dataclass(slots=True)
class MonthChannelSales:
    month: str  # YYYY-MM
    channel: str | None
    heads: int = 0
    kg: Decimal = Decimal("0")
    net: Decimal = Decimal("0")
    avg_per_kg: Decimal | None = None


@dataclass(slots=True)
class Profitability:
    sold_heads: int
    sold_kg: Decimal
    sale_net: Decimal
    avg_sale_per_kg: Decimal | None
    bought_heads: int
    bought_kg: Decimal
    purchase_cost: Decimal
    avg_purchase_per_kg: Decimal | None
    grazing_cost: Decimal = Decimal("0")
    animals: list[AnimalResult] = field(default_factory=list)
    lots: list[LotResult] = field(default_factory=list)
    sales_by_month: list[MonthChannelSales] = field(default_factory=list)


def grazing_of(contracts: list, stays: list, animal_id: UUID, start: date, end: date) -> Decimal:
    """Potreraje of one animal's PER_HEAD stays between `start` and `end`."""
    mine = [x for x in stays if x.animal_id == animal_id]
    if not mine or end < start:
        return Decimal("0")
    total = Decimal("0")
    for c in contracts:
        if c.kind != "PER_HEAD":
            continue
        total += sum(accrue_contract(c, mine, start, end).values(), Decimal("0"))
    return total


def _weight_at(weights: list, day: date):
    """The last weighing on or before `day` (weights sorted by date)."""
    found = None
    for w in weights:
        if w.date <= day:
            found = w
        else:
            break
    return found


def _start_weight(weights: list, day: date) -> tuple[date, Decimal] | None:
    """Where an animal's weight stood at the start of a range.

    Weighed that day or later, its first weighing in the range. Weighed before,
    the weight is interpolated between the weighings around `day`, so the kg
    gained before the range are not counted; without a later weighing it is
    the earlier one, with its own date (kg and days stay consistent).
    """
    before = _weight_at(weights, day)
    after = next((w for w in weights if w.date > day), None)
    if before is None:
        return (after.date, Decimal(str(after.weight_kg))) if after else None
    kg0 = Decimal(str(before.weight_kg))
    if before.date == day or after is None:
        return before.date, kg0
    span = (after.date - before.date).days
    kg1 = Decimal(str(after.weight_kg))
    kg = kg0 + (kg1 - kg0) * Decimal((day - before.date).days) / Decimal(span)
    return day, kg.quantize(Decimal("0.01"))


async def profitability(uow, tenant_id: UUID, date_from: date, date_to: date) -> Profitability:
    sales = await uow.livestock_trades.list(
        tenant_id, date_from=date_from, date_to=date_to, kind="SALE"
    )
    # Every purchase (whenever it was): the cost of the animals sold now
    purchases = await uow.livestock_trades.list(tenant_id, kind="PURCHASE")
    trades = {t.id: t for t in [*sales, *purchases]}
    all_lines = (
        await uow.livestock_trades.list_lines(tenant_id, trade_ids=list(trades)) if trades else []
    )
    lines_of: dict[UUID, list] = defaultdict(list)
    for x in all_lines:
        lines_of[x.trade_id].append(x)
    money = {tid: trade_money(t, lines_of[tid]) for tid, t in trades.items()}
    line_money = {lm.line_id: lm for m in money.values() for lm in m.lines}

    # Potreraje: every PER_HEAD contract and its stays
    contracts = [c for c in await uow.grazing.list_contracts(tenant_id) if c.kind == "PER_HEAD"]
    stays = await uow.grazing.list_stays(tenant_id, [c.id for c in contracts]) if contracts else []

    sale_lines = [x for t in sales for x in lines_of[t.id]]
    all_animals = await uow.animals.list(tenant_id)
    animals = {a.id: a for a in all_animals}
    lots = await uow.lots.list_for_tenant(tenant_id)
    lot_names = {lot.id: lot.name for lot in lots}

    def lot_of(a) -> str | None:
        if a is None:
            return None
        return lot_names.get(a.current_lot_id) or a.lot

    purchase_of: dict[UUID, tuple] = {}
    for t in purchases:
        for x in lines_of[t.id]:
            prev = purchase_of.get(x.animal_id)
            if prev is None or t.date > prev[0].date:
                purchase_of[x.animal_id] = (t, x)

    results: list[AnimalResult] = []
    for x in sale_lines:
        t = trades[x.trade_id]
        a = animals.get(x.animal_id)
        lm = line_money.get(x.id)
        r = AnimalResult(
            animal_id=x.animal_id,
            tag=a.tag if a else "—",
            name=a.name if a else None,
            lot=lot_of(a),
            sale_date=t.date,
            sale_kg=lm.weight_kg if lm else None,
            sale_net=_q(lm.net) if lm and lm.net is not None else None,
        )
        start = None
        bought = purchase_of.get(x.animal_id)
        if bought is not None and bought[0].date <= t.date:
            pt, px = bought
            pm = line_money.get(px.id)
            r.purchase_date = pt.date
            r.purchase_kg = pm.weight_kg if pm else None
            r.purchase_cost = _q(pm.net) if pm and pm.net is not None else None
            start = pt.date
        elif a is not None and a.birth_date:
            start = a.birth_date
        if start is not None:
            r.days = (t.date - start).days
        grazing = grazing_of(contracts, stays, x.animal_id, start or date.min, t.date)
        r.grazing_cost = _q(grazing) if grazing else None
        if r.sale_kg is not None and r.purchase_kg is not None:
            r.kg_gained = r.sale_kg - r.purchase_kg
            if r.days and r.days > 0:
                r.adg_kg_day = round(float(r.kg_gained) / r.days, 3)
        # Bought without a known cost (per kg, no weight): no result, never a
        # guess; born on the farm it has no purchase cost at all
        cost_unknown = r.purchase_date is not None and r.purchase_cost is None
        if r.sale_net is not None and not cost_unknown:
            r.result = _q(r.sale_net - (r.purchase_cost or Decimal("0")) - grazing)
        results.append(r)
    results.sort(key=lambda r: (r.sale_date, r.tag), reverse=True)

    lot_results = await _lots(
        uow,
        tenant_id,
        date_from,
        date_to,
        all_animals,
        lot_of,
        sales=[(trades[x.trade_id], x, line_money.get(x.id)) for x in sale_lines],
        purchases=[
            (t, x, line_money.get(x.id))
            for t in purchases
            if date_from <= t.date <= date_to
            for x in lines_of[t.id]
        ],
        contracts=contracts,
        stays=stays,
        lot_ids={name: lid for lid, name in lot_names.items()},
    )

    def avg_per_kg(ts) -> Decimal | None:
        gross = kg = Decimal("0")
        for t in ts:
            for lm in money[t.id].lines:
                if lm.gross is not None and lm.weight_kg:
                    gross += lm.gross
                    kg += lm.weight_kg
        return _q(gross / kg) if kg else None

    by_month: dict[tuple[str, str | None], MonthChannelSales] = {}
    weighed: dict[tuple, list[Decimal]] = defaultdict(lambda: [Decimal("0"), Decimal("0")])
    for t in sales:
        key = (t.date.strftime("%Y-%m"), t.channel)
        row = by_month.setdefault(key, MonthChannelSales(*key))
        m = money[t.id]
        row.heads += m.heads
        row.kg += m.kg
        row.net += m.net
        for lm in m.lines:
            if lm.gross is not None and lm.weight_kg:
                weighed[key][0] += lm.gross
                weighed[key][1] += lm.weight_kg
    for key, row in by_month.items():
        row.net = _q(row.net)
        gross, kg = weighed[key]
        row.avg_per_kg = _q(gross / kg) if kg else None

    bought = [t for t in purchases if date_from <= t.date <= date_to]
    return Profitability(
        sold_heads=len(results),
        sold_kg=sum((r.sale_kg or Decimal("0") for r in results), Decimal("0")),
        sale_net=_q(sum((r.sale_net or Decimal("0") for r in results), Decimal("0"))),
        avg_sale_per_kg=avg_per_kg(sales),
        bought_heads=sum(money[t.id].heads for t in bought),
        bought_kg=sum((money[t.id].kg for t in bought), Decimal("0")),
        purchase_cost=_q(sum((money[t.id].net for t in bought), Decimal("0"))),
        avg_purchase_per_kg=avg_per_kg(bought),
        grazing_cost=_q(sum((r.grazing_cost or Decimal("0") for r in results), Decimal("0"))),
        animals=results,
        lots=lot_results,
        sales_by_month=sorted(by_month.values(), key=lambda r: (r.month, r.channel or "")),
    )


async def _lots(
    uow,
    tenant_id: UUID,
    date_from: date,
    date_to: date,
    animals: list,
    lot_of,
    *,
    sales: list,
    purchases: list,
    contracts: list,
    stays: list,
    lot_ids: dict,
) -> list[LotResult]:
    """Per lot: kg produced, daily gain, costs, cost per kg and result."""
    sold_on = {x.animal_id: (t.date, lm) for t, x, lm in sales}
    bought_on = {x.animal_id: (t.date, lm) for t, x, lm in purchases}

    def exit_day(a) -> date | None:
        if a.id in sold_on:
            return sold_on[a.id][0]
        return local_date(a.disposition_at) if a.disposition_at else None

    def entry_day(a) -> date:
        if a.id in bought_on:
            return bought_on[a.id][0]
        return a.birth_date or local_date(a.created_at)

    from src.application.services.growth import MEAT_PURPOSES, farm_profile
    from src.utils.datetime_tz import local_today

    profile = await farm_profile(uow, tenant_id)
    herd = [
        a
        for a in animals
        if entry_day(a) <= date_to
        and (exit_day(a) is None or exit_day(a) >= date_from)
        and profile.purpose_of(a) in MEAT_PURPOSES
    ]
    if not herd:
        return []
    weights_by: dict[UUID, list] = defaultdict(list)
    for w in await uow.animal_weights.list(tenant_id, animal_ids=[a.id for a in herd]):
        weights_by[w.animal_id].append(w)
    for ws in weights_by.values():
        ws.sort(key=lambda w: (w.date, w.created_at))

    out: dict[str | None, LotResult] = {}
    days: dict[str | None, int] = defaultdict(int)
    for a in herd:
        name = lot_of(a)
        lot = out.setdefault(name, LotResult(name))
        lot.heads += 1
        ws = weights_by.get(a.id, [])
        # Start of the range for this animal
        if a.id in bought_on and bought_on[a.id][1] and bought_on[a.id][1].weight_kg:
            start_day, start_kg = bought_on[a.id][0], bought_on[a.id][1].weight_kg
        else:
            start = _start_weight(ws, date_from)
            start_day, start_kg = start if start else (None, None)
        # End of the range
        if a.id in sold_on:
            day, lm = sold_on[a.id]
            lot.sold_heads += 1
            lot.sale_net += lm.net if lm and lm.net is not None else Decimal("0")
            end_day, end_kg = day, (lm.weight_kg if lm else None)
        else:
            w1 = _weight_at(ws, date_to)
            end_day = w1.date if w1 else None
            end_kg = Decimal(str(w1.weight_kg)) if w1 else None
        if a.id in bought_on:
            lm = bought_on[a.id][1]
            lot.purchase_cost += lm.net if lm and lm.net is not None else Decimal("0")
        if (
            start_kg is not None
            and end_kg is not None
            and start_day is not None
            and end_day is not None
            and end_day > start_day
        ):
            lot.weighed_heads += 1
            lot.kg_produced += end_kg - start_kg
            days[name] += (end_day - start_day).days
        stay_end = min(exit_day(a) or date_to, date_to)
        lot.costs += grazing_of(contracts, stays, a.id, date_from, stay_end)

    costs, _, _ = await uow.farm_costs.list(tenant_id, date_from=date_from, date_to=date_to)
    names = {lid: name for name, lid in lot_ids.items()}
    for c in costs:
        if c.lot_id is None or c.deleted_at is not None:
            continue
        lot = out.get(names.get(c.lot_id))
        if lot is not None:  # a lot with animals for meat
            lot.costs += Decimal(str(c.amount))

    # What the animals still in each lot are worth at the end of the range
    on = min(date_to, local_today())
    inactive = {
        s.id
        for s in await uow.animal_statuses.list_for_tenant(tenant_id)
        if s.code in INACTIVE_STATUS_CODES
    }
    still: dict[str | None, list] = defaultdict(list)
    for a in herd:
        if exit_day(a) is None and a.status_id not in inactive and entry_day(a) <= on:
            still[lot_of(a)].append(a)
    for name, members in still.items():
        val = await value_herd(uow, tenant_id, on, animals=members)
        lot = out[name]
        lot.heads_now, lot.value_now, lot.unvalued_now = val.heads, val.value, val.unvalued

    for lot in out.values():
        lot.costs = _q(lot.costs)
        lot.sale_net = _q(lot.sale_net)
        lot.purchase_cost = _q(lot.purchase_cost)
        lot.result = _q(lot.sale_net - lot.purchase_cost - lot.costs)
        if days[lot.lot] > 0:
            lot.adg_kg_day = round(float(lot.kg_produced) / days[lot.lot], 3)
        if lot.kg_produced > 0 and lot.costs:
            lot.cost_per_kg = _q(lot.costs / lot.kg_produced)
    return sorted(out.values(), key=lambda lot: (lot.lot is None, lot.lot or ""))
