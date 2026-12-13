"""Monthly margin: income over feed cost (IOFC), computed live.

Per calendar month of [date_from, date_to]:

- milk income = the deliveries' amounts with their quality adjustment
  (`income_source = "deliveries"`); a month without deliveries uses the value
  of the sellable milk produced (`"production_estimate"`, milk in withdrawal
  left out).
- liters = delivered liters, or sellable liters produced for the fallback.
- feed cost = costs of category ALIMENTO; other costs = the rest (by category),
  potreraje included: its share of each month is accrued live from the grazing
  contracts (services/grazing.py), never stored as an expense.
- IOFC = income - feed cost (milk only).
- livestock sales = net of the sales of animals that month (after transport,
  commission...), sales recorded one by one with a price included; livestock
  purchases = what the animals bought cost, expenses included. Both are live
  from the trades (services/livestock_trades.py).
- margin = income + livestock sales - all costs - livestock purchases.
- IOFC per liter = IOFC / liters.
- milking cow-days = sum over the days of the month of the cows with milk
  recorded that day; IOFC per cow per day = IOFC / milking cow-days.

Per lot (only lots with costs assigned in the month): liters = sellable milk
of the cows currently in that lot (lot membership has no history), income =
those liters x the month's income per liter, feed / other costs = the costs
assigned to the lot, and the same ratios. Costs without lot are not split.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from uuid import UUID

from src.domain.models.farm_cost import COST_CATEGORIES, FEED_CATEGORY
from src.domain.models.grazing import GRAZING_CATEGORY
from src.utils.datetime_tz import local_date

# Expenses recorded one by one, plus potreraje accrued from its contracts.
MARGIN_CATEGORIES = (*COST_CATEGORIES, GRAZING_CATEGORY)

ZERO = Decimal("0")


@dataclass(slots=True)
class ProducedMilk:
    day: date
    animal_id: UUID | None
    liters: Decimal
    sellable_liters: Decimal
    sellable_amount: Decimal


@dataclass(slots=True)
class DeliveredMilk:
    day: date
    liters: Decimal
    amount_with_quality: Decimal
    quality_adjustment: Decimal = ZERO


@dataclass(slots=True)
class MarginLine:
    key: str  # "2026-10" for a month, lot id for a lot, "total"
    label: str
    income: Decimal = ZERO
    income_source: str = "deliveries"
    quality_adjustment: Decimal = ZERO
    liters: Decimal = ZERO
    costs_by_category: dict[str, Decimal] = field(
        default_factory=lambda: {c: ZERO for c in MARGIN_CATEGORIES}
    )
    milking_cow_days: int = 0
    livestock_sales: Decimal = ZERO
    livestock_purchases: Decimal = ZERO
    lots: list[MarginLine] = field(default_factory=list)

    @property
    def feed_cost(self) -> Decimal:
        return self.costs_by_category[FEED_CATEGORY]

    @property
    def other_costs(self) -> Decimal:
        return sum((v for k, v in self.costs_by_category.items() if k != FEED_CATEGORY), ZERO)

    @property
    def total_costs(self) -> Decimal:
        return self.feed_cost + self.other_costs

    @property
    def iofc(self) -> Decimal:
        return self.income - self.feed_cost

    @property
    def margin(self) -> Decimal:
        return self.income + self.livestock_sales - self.total_costs - self.livestock_purchases

    @property
    def iofc_per_liter(self) -> Decimal | None:
        return self.iofc / self.liters if self.liters > 0 else None

    @property
    def iofc_per_cow_day(self) -> Decimal | None:
        return self.iofc / self.milking_cow_days if self.milking_cow_days else None

    @property
    def income_per_liter(self) -> Decimal | None:
        return self.income / self.liters if self.liters > 0 else None


MONTHS_ES = (
    "Enero",
    "Febrero",
    "Marzo",
    "Abril",
    "Mayo",
    "Junio",
    "Julio",
    "Agosto",
    "Septiembre",
    "Octubre",
    "Noviembre",
    "Diciembre",
)


def month_key(d: date) -> str:
    return f"{d.year:04d}-{d.month:02d}"


def month_label(key: str) -> str:
    year, month = key.split("-")
    return f"{MONTHS_ES[int(month) - 1]} {year}"


def _months(date_from: date, date_to: date) -> list[str]:
    out = []
    y, m = date_from.year, date_from.month
    while (y, m) <= (date_to.year, date_to.month):
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def compute_margin(
    date_from: date,
    date_to: date,
    *,
    produced: Iterable[ProducedMilk],
    delivered: Iterable[DeliveredMilk],
    costs: Iterable,
    lot_of_animal: dict[UUID, UUID | None],
    lot_names: dict[UUID, str],
    livestock: Iterable[tuple[date, str, Decimal]] = (),
) -> tuple[list[MarginLine], MarginLine]:
    """`livestock`: (day, "SALE" | "PURCHASE", net) of each trade."""
    months = {k: MarginLine(key=k, label=month_label(k)) for k in _months(date_from, date_to)}
    produced = [p for p in produced if date_from <= p.day <= date_to]
    delivered = [d for d in delivered if date_from <= d.day <= date_to]

    delivered_by_month: dict[str, list[DeliveredMilk]] = {}
    for d in delivered:
        delivered_by_month.setdefault(month_key(d.day), []).append(d)
    produced_by_month: dict[str, list[ProducedMilk]] = {}
    for p in produced:
        produced_by_month.setdefault(month_key(p.day), []).append(p)

    for key, line in months.items():
        dels = delivered_by_month.get(key, [])
        prods = produced_by_month.get(key, [])
        if dels:
            line.income = sum((d.amount_with_quality for d in dels), ZERO)
            line.quality_adjustment = sum((d.quality_adjustment for d in dels), ZERO)
            line.liters = sum((d.liters for d in dels), ZERO)
        else:
            line.income_source = "production_estimate"
            line.income = sum((p.sellable_amount for p in prods), ZERO)
            line.liters = sum((p.sellable_liters for p in prods), ZERO)
        line.milking_cow_days = len({(p.day, p.animal_id) for p in prods if p.liters > 0})

    for day, kind, net in livestock:
        if not (date_from <= day <= date_to):
            continue
        line = months[month_key(day)]
        if kind == "SALE":
            line.livestock_sales += net
        else:
            line.livestock_purchases += net

    lot_lines: dict[tuple[str, UUID], MarginLine] = {}
    for c in costs:
        if c.deleted_at is not None or not (date_from <= c.date <= date_to):
            continue
        key = month_key(c.date)
        amount = Decimal(str(c.amount))
        months[key].costs_by_category[c.category] += amount
        if c.lot_id is not None:
            lot = lot_lines.setdefault(
                (key, c.lot_id),
                MarginLine(key=str(c.lot_id), label=lot_names.get(c.lot_id, "Lote")),
            )
            lot.costs_by_category[c.category] += amount

    for (key, lot_id), lot in lot_lines.items():
        month = months[key]
        cows = [
            p for p in produced_by_month.get(key, []) if lot_of_animal.get(p.animal_id) == lot_id
        ]
        lot.liters = sum((p.sellable_liters for p in cows), ZERO)
        lot.income_source = month.income_source
        lot.income = lot.liters * (month.income_per_liter or ZERO)
        lot.milking_cow_days = len({(p.day, p.animal_id) for p in cows if p.liters > 0})
        month.lots.append(lot)
    for month in months.values():
        month.lots.sort(key=lambda lot: lot.label.lower())

    total = MarginLine(key="total", label="Total")
    sources = {m.income_source for m in months.values()}
    total.income_source = sources.pop() if len(sources) == 1 else "mixed"
    for m in months.values():
        total.income += m.income
        total.quality_adjustment += m.quality_adjustment
        total.liters += m.liters
        total.milking_cow_days += m.milking_cow_days
        total.livestock_sales += m.livestock_sales
        total.livestock_purchases += m.livestock_purchases
        for cat, v in m.costs_by_category.items():
            total.costs_by_category[cat] += v
    by_lot: dict[str, MarginLine] = {}
    for m in months.values():
        for lot in m.lots:
            agg = by_lot.setdefault(lot.key, MarginLine(key=lot.key, label=lot.label))
            agg.income += lot.income
            agg.liters += lot.liters
            agg.milking_cow_days += lot.milking_cow_days
            for cat, v in lot.costs_by_category.items():
                agg.costs_by_category[cat] += v
    total.lots = sorted(by_lot.values(), key=lambda lot: lot.label.lower())
    return list(months.values()), total


def money(x: Decimal | None, places: str = "0.01") -> float | None:
    if x is None:
        return None
    return float(Decimal(x).quantize(Decimal(places), rounding=ROUND_HALF_UP))


def line_to_dict(line: MarginLine, *, with_lots: bool = True) -> dict:
    out = {
        "key": line.key,
        "label": line.label,
        "income": money(line.income),
        "income_source": line.income_source,
        "quality_adjustment": money(line.quality_adjustment),
        "liters": money(line.liters),
        "feed_cost": money(line.feed_cost),
        "other_costs": money(line.other_costs),
        "total_costs": money(line.total_costs),
        "costs_by_category": {k: money(v) for k, v in line.costs_by_category.items()},
        "iofc": money(line.iofc),
        "margin": money(line.margin),
        "iofc_per_liter": money(line.iofc_per_liter, "0.0001"),
        "milking_cow_days": line.milking_cow_days,
        "iofc_per_cow_day": money(line.iofc_per_cow_day, "0.0001"),
        "livestock_sales": money(line.livestock_sales),
        "livestock_purchases": money(line.livestock_purchases),
    }
    if with_lots:
        out["lots"] = [line_to_dict(lot, with_lots=False) for lot in line.lots]
    return out


async def load_margin(uow, tenant_id: UUID, date_from: date, date_to: date) -> dict:
    """Margin report data (JSON-ready)."""
    from src.application.services.milk_quality import delivery_quality, rules_by_buyer
    from src.application.services.milk_withdrawal import in_withdrawal, load_withdrawal_spans

    productions = await uow.milk_productions.list(
        tenant_id, date_from=date_from, date_to=date_to, animal_id=None
    )
    spans = await load_withdrawal_spans(
        uow, tenant_id, date_from, date_to, {p.animal_id for p in productions if p.animal_id}
    )
    produced = []
    for p in productions:
        vol = Decimal(str(p.volume_l or 0))
        discarded = in_withdrawal(spans, p.animal_id, p.date)
        produced.append(
            ProducedMilk(
                day=p.date,
                animal_id=p.animal_id,
                liters=vol,
                sellable_liters=ZERO if discarded else vol,
                sellable_amount=ZERO if discarded else Decimal(str(p.amount or 0)),
            )
        )
    deliveries = await uow.milk_deliveries.list(
        tenant_id, date_from=date_from, date_to=date_to, buyer_id=None
    )
    rules = rules_by_buyer(await uow.buyers.list(tenant_id))
    delivered = []
    for d in deliveries:
        q = delivery_quality(d, rules.get(d.buyer_id))
        delivered.append(
            DeliveredMilk(
                day=d.date,
                liters=Decimal(str(d.volume_l)),
                amount_with_quality=q.amount_with_quality,
                quality_adjustment=q.total,
            )
        )
    from src.application.services.grazing import accrued_costs

    costs, _, _ = await uow.farm_costs.list(tenant_id, date_from=date_from, date_to=date_to)
    contracts = await uow.grazing.list_contracts(tenant_id, date_from=date_from, date_to=date_to)
    stays = await uow.grazing.list_stays(tenant_id, [c.id for c in contracts])
    costs = [*costs, *accrued_costs(contracts, stays, date_from, date_to)]
    lots = await uow.lots.list_for_tenant(tenant_id)
    animal_ids = {p.animal_id for p in productions if p.animal_id}
    animals = await uow.animals.get_many(tenant_id, animal_ids) if animal_ids else {}
    from src.application.services import livestock_trades as lt

    trades = await uow.livestock_trades.list(tenant_id, date_from=date_from, date_to=date_to)
    trade_lines = await uow.livestock_trades.list_lines(tenant_id, trade_ids=[t.id for t in trades])
    livestock = []
    for t in trades:
        mine = [x for x in trade_lines if x.trade_id == t.id]
        livestock.append((t.date, t.kind, lt.trade_money(t, mine).net))
    for e in await lt.legacy_sales(uow, tenant_id, date_from, date_to):
        price = lt.legacy_price(e)
        if price:
            livestock.append((local_date(e.occurred_at), "SALE", price))
    months, total = compute_margin(
        date_from,
        date_to,
        produced=produced,
        delivered=delivered,
        costs=costs,
        lot_of_animal={aid: a.current_lot_id for aid, a in animals.items()},
        lot_names={lot.id: lot.name for lot in lots},
        livestock=livestock,
    )
    return {
        "period_from": date_from.isoformat(),
        "period_to": date_to.isoformat(),
        "months": [line_to_dict(m) for m in months],
        "totals": line_to_dict(total),
    }
