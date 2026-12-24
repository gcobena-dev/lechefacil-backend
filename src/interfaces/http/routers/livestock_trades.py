"""Compras y ventas de animales (ADMIN: it is money)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status

from src.application.errors import PermissionDenied
from src.application.services import livestock_trades as svc
from src.domain.models.livestock_trade import LivestockTrade, LivestockTradeAnimal
from src.infrastructure.auth.context import AuthContext
from src.interfaces.http.deps import get_auth_context, get_uow
from src.interfaces.http.schemas.livestock_trades import (
    AnimalTradeOut,
    AnimalTradesOut,
    AnimalValueOut,
    LegacySaleOut,
    MeatWithdrawalOut,
    PurchaseCreate,
    SaleCreate,
    TradeAnimalsAdd,
    TradeDetailOut,
    TradeFromEvents,
    TradeLineOut,
    TradeLineUpdate,
    TradeListOut,
    TradeOut,
    TradeSummary,
    TradeTermsIn,
    TradeUndoOut,
    TradeVoid,
)
from src.utils.datetime_tz import local_date, local_today

router = APIRouter(prefix="/livestock-trades", tags=["livestock-trades"])


def _check(context: AuthContext) -> None:
    if not context.role.can_manage_costs():
        raise PermissionDenied("Role not allowed to manage purchases and sales of animals")


def _f(x) -> float | None:
    return None if x is None else float(x)


def _terms(p: TradeTermsIn) -> svc.TradeTerms:
    return svc.TradeTerms(
        date=p.date,
        pricing=p.pricing,
        contact_id=p.contact_id,
        price_per_kg=p.price_per_kg,
        price_per_head=p.price_per_head,
        total_amount=p.total_amount,
        transport_cost=p.transport_cost,
        commission_cost=p.commission_cost,
        other_costs=p.other_costs,
        channel=p.channel,
        weight_method=p.weight_method,
        guide_number=p.guide_number,
        notes=p.notes,
    )


def _sale_lines(items) -> list[svc.SaleLine]:
    return [svc.SaleLine(x.animal_id, x.weight_kg, x.amount) for x in items or []]


def _purchase_lines(items) -> list[svc.PurchaseLine]:
    return [svc.PurchaseLine(**x.model_dump()) for x in items or []]


def to_out(
    trade: LivestockTrade,
    lines: list[LivestockTradeAnimal],
    contacts: dict[UUID, str],
    animals: dict,
    *,
    detail: bool = False,
):
    money = svc.trade_money(trade, lines)
    base = dict(
        id=trade.id,
        kind=trade.kind,
        date=trade.date,
        contact_id=trade.contact_id,
        contact_name=contacts.get(trade.contact_id) if trade.contact_id else None,
        pricing=trade.pricing,
        price_per_kg=_f(trade.price_per_kg),
        price_per_head=_f(trade.price_per_head),
        total_amount=_f(trade.total_amount),
        transport_cost=float(trade.transport_cost or 0),
        commission_cost=float(trade.commission_cost or 0),
        other_costs=float(trade.other_costs or 0),
        channel=trade.channel,
        weight_method=trade.weight_method,
        guide_number=trade.guide_number,
        notes=trade.notes,
        heads=money.heads,
        kg=float(money.kg),
        gross=float(money.gross),
        expenses=float(money.expenses),
        net=float(money.net),
        avg_price_per_kg=_f(money.price_per_kg),
        avg_price_per_head=_f(money.price_per_head),
        missing_weight=money.missing_weight,
        tags=sorted(animals[x.animal_id].tag for x in lines if x.animal_id in animals),
        voided_at=trade.voided_at,
        void_reason=trade.void_reason,
        created_at=trade.created_at,
        updated_at=trade.updated_at,
        version=trade.version,
    )
    if not detail:
        return TradeOut(**base)
    out_lines = []
    for m in money.lines:
        a = animals.get(m.animal_id)
        out_lines.append(
            TradeLineOut(
                animal_id=m.animal_id,
                tag=a.tag if a else None,
                name=a.name if a else None,
                sex=a.sex if a else None,
                weight_kg=_f(m.weight_kg),
                gross=_f(m.gross),
                expenses=float(m.expenses),
                net=_f(m.net),
                own_amount=m.own_amount,
            )
        )
    out_lines.sort(key=lambda x: x.tag or "")
    return TradeDetailOut(**base, animals=out_lines)


async def _contacts(uow, tenant_id) -> dict[UUID, str]:
    return {b.id: b.name for b in await uow.buyers.list(tenant_id)}


async def _animals(uow, tenant_id, lines) -> dict:
    ids = {x.animal_id for x in lines}
    if not ids:
        return {}
    # Sold animals are still rows (out of the herd); a removed one is simply missing.
    return await uow.animals.get_many(tenant_id, ids)


async def _detail(uow, tenant_id, trade_id) -> TradeDetailOut:
    trade = await svc.get_trade(uow, tenant_id, trade_id)
    lines = await uow.livestock_trades.list_lines(tenant_id, trade_ids=[trade.id])
    return to_out(
        trade,
        lines,
        await _contacts(uow, tenant_id),
        await _animals(uow, tenant_id, lines),
        detail=True,
    )


@router.get("", response_model=None)
async def list_trades(
    date_from: date | None = Query(None),
    date_to: date | None = Query(None),
    kind: str | None = Query(None, pattern="^(PURCHASE|SALE)$"),
    include_voided: bool = Query(False),
    format: str | None = Query(None, pattern="^(json|xlsx)$"),
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Purchases and sales of animals, with their totals (ADMIN)."""
    _check(context)
    tid = context.tenant_id
    trades = await uow.livestock_trades.list(
        tid, date_from=date_from, date_to=date_to, kind=kind, include_voided=include_voided
    )
    lines = await uow.livestock_trades.list_lines(tid, trade_ids=[t.id for t in trades])
    by_trade: dict[UUID, list] = {}
    for x in lines:
        by_trade.setdefault(x.trade_id, []).append(x)
    legacy = [] if kind == "PURCHASE" else await svc.legacy_sales(uow, tid, date_from, date_to)
    animals = (
        await uow.animals.get_many(
            tid, {x.animal_id for x in lines} | {e.animal_id for e in legacy}
        )
        if (lines or legacy)
        else {}
    )
    contacts = await _contacts(uow, tid)
    items = [to_out(t, by_trade.get(t.id, []), contacts, animals) for t in trades]

    s = TradeSummary()
    sale_kg_gross = Decimal("0")
    buy_kg_gross = Decimal("0")
    for t in trades:
        if t.is_voided:
            continue
        m = svc.trade_money(t, by_trade.get(t.id, []))
        weighed_gross = sum(
            (x.gross for x in m.lines if x.weight_kg and x.gross is not None), Decimal("0")
        )
        if t.kind == "SALE":
            s.sold_heads += m.heads
            s.sold_kg += float(m.kg)
            s.sales_gross += float(m.gross)
            s.sales_expenses += float(m.expenses)
            s.sales_net += float(m.net)
            sale_kg_gross += weighed_gross
        else:
            s.bought_heads += m.heads
            s.bought_kg += float(m.kg)
            s.purchases_cost += float(m.net)
            buy_kg_gross += weighed_gross
    if s.sold_kg:
        s.avg_sale_price_per_kg = round(float(sale_kg_gross) / s.sold_kg, 4)
    if s.bought_kg:
        s.avg_purchase_price_per_kg = round(float(buy_kg_gross) / s.bought_kg, 4)
    legacy_out = []
    for e in legacy:
        a = animals.get(e.animal_id)
        price = svc.legacy_price(e)
        s.legacy_sales_heads += 1
        s.legacy_sales_amount += float(price or 0)
        legacy_out.append(
            LegacySaleOut(
                event_id=e.id,
                animal_id=e.animal_id,
                tag=a.tag if a else None,
                name=a.name if a else None,
                date=local_date(e.occurred_at),
                price=_f(price),
                buyer=(e.data or {}).get("buyer"),
            )
        )
    for f in (
        "sold_kg",
        "sales_gross",
        "sales_expenses",
        "sales_net",
        "bought_kg",
        "purchases_cost",
        "legacy_sales_amount",
    ):
        setattr(s, f, round(getattr(s, f), 2))
    legacy_out.sort(key=lambda x: x.date, reverse=True)
    if format == "xlsx":
        from src.infrastructure.export.xlsx import xlsx_response
        from src.interfaces.http.exports import livestock_trades_sheets

        per_animal = []
        for t in trades:
            if t.is_voided:
                continue
            d = to_out(t, by_trade.get(t.id, []), contacts, animals, detail=True)
            per_animal += [
                {**a.model_dump(), "date": t.date, "kind": t.kind, "contact_name": d.contact_name}
                for a in d.animals
            ]
        return xlsx_response(
            f"compras_ventas_{date_from or ''}_{date_to or ''}".rstrip("_"),
            livestock_trades_sheets(
                [i.model_dump() for i in items if i.voided_at is None],
                per_animal,
                [x.model_dump() for x in legacy_out],
            ),
        )
    return TradeListOut(items=items, legacy_sales=legacy_out, summary=s)


@router.get("/meat-withdrawals", response_model=list[MeatWithdrawalOut])
async def meat_withdrawals(
    animal_ids: list[UUID] = Query(default_factory=list),
    on: date | None = Query(None),
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Animals of the list that cannot go to slaughter on `on` (default today)."""
    held = await svc.meat_withdrawals(uow, context.tenant_id, animal_ids, on or local_today())
    animals = await uow.animals.get_many(context.tenant_id, list(held)) if held else {}
    return [
        MeatWithdrawalOut(animal_id=a, tag=animals[a].tag if a in animals else None, until=d)
        for a, d in held.items()
    ]


@router.get("/by-animal/{animal_id}", response_model=AnimalTradesOut)
async def animal_trades(
    animal_id: UUID,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """What this animal cost and brought (Negocio tab of the animal)."""
    _check(context)
    tid = context.tenant_id
    mine = await uow.livestock_trades.list_lines(tid, animal_ids=[animal_id])
    trade_ids = list({x.trade_id for x in mine})
    trades = {
        t.id: t
        for t in await uow.livestock_trades.list(tid, include_voided=True)
        if t.id in trade_ids
    }
    all_lines = await uow.livestock_trades.list_lines(tid, trade_ids=trade_ids)
    contacts = await _contacts(uow, tid)
    items = []
    sale_net = purchase_cost = None
    for tid_, trade in trades.items():
        lines = [x for x in all_lines if x.trade_id == tid_]
        m = svc.trade_money(trade, lines)
        lm = next((x for x in m.lines if x.animal_id == animal_id), None)
        if lm is None:
            continue
        items.append(
            AnimalTradeOut(
                trade_id=trade.id,
                kind=trade.kind,
                date=trade.date,
                contact_name=contacts.get(trade.contact_id) if trade.contact_id else None,
                channel=trade.channel,
                weight_kg=_f(lm.weight_kg),
                gross=_f(lm.gross),
                expenses=float(lm.expenses),
                net=_f(lm.net),
                price_per_kg=(
                    round(float(lm.gross / lm.weight_kg), 4)
                    if lm.gross is not None and lm.weight_kg
                    else None
                ),
                voided=trade.is_voided,
            )
        )
        if not trade.is_voided and lm.net is not None:
            if trade.kind == "SALE":
                sale_net = lm.net
            else:
                purchase_cost = lm.net
    items.sort(key=lambda x: x.date)
    legacy_price = None
    for e in await uow.animal_events.list_by_animal(tid, animal_id):
        if e.type == "SALE" and not e.is_voided and not (e.data or {}).get("trade_id"):
            legacy_price = svc.legacy_price(e)
            if sale_net is None and legacy_price is not None:
                sale_net = legacy_price
    from datetime import date as _date

    from src.application.services import beef

    animal = await uow.animals.get(tid, animal_id)
    active = [x for x in items if not x.voided]
    bought = next((x.date for x in reversed(active) if x.kind == "PURCHASE"), None)
    sold = next((x.date for x in reversed(active) if x.kind == "SALE"), None)
    start = bought or (animal.birth_date if animal else None) or _date.min
    end = sold or (
        local_date(animal.disposition_at) if animal and animal.disposition_at else local_today()
    )
    grazing = await beef.grazing_to_date(uow, tid, animal_id, start, end)
    # Same rule as the beef report: born on the farm it has no purchase cost;
    # bought without a known cost it has no result
    result = (
        float(sale_net - (purchase_cost or 0) - grazing)
        if sale_net is not None and (purchase_cost is not None or bought is None)
        else None
    )
    value = await beef.value_animal(uow, tid, animal, local_today())
    return AnimalTradesOut(
        items=items,
        result=result,
        legacy_sale_price=_f(legacy_price),
        grazing_cost=float(grazing) if grazing else None,
        estimated_value=(
            AnimalValueOut(
                category=value.category,
                kg=_f(value.kg),
                projected=value.projected,
                price_per_kg=_f(value.price_per_kg),
                price_per_head=_f(value.price_per_head),
                source=value.source,
                value=_f(value.value),
            )
            if value is not None
            else None
        ),
    )


@router.get("/{trade_id}", response_model=TradeDetailOut)
async def get_trade(
    trade_id: UUID, context: AuthContext = Depends(get_auth_context), uow=Depends(get_uow)
):
    """A purchase or sale with its animals (ADMIN)."""
    _check(context)
    return await _detail(uow, context.tenant_id, trade_id)


@router.post("/sales", response_model=TradeDetailOut, status_code=status.HTTP_201_CREATED)
async def create_sale(
    payload: SaleCreate, context: AuthContext = Depends(get_auth_context), uow=Depends(get_uow)
):
    """Sell one or more animals (ADMIN)."""
    _check(context)
    trade = await svc.create_sale(
        uow,
        context.tenant_id,
        context.user_id,
        _terms(payload),
        _sale_lines(payload.animals),
        accept_withdrawal=payload.accept_withdrawal,
    )
    await uow.commit()
    return await _detail(uow, context.tenant_id, trade.id)


@router.post("/purchases", response_model=TradeDetailOut, status_code=status.HTTP_201_CREATED)
async def create_purchase(
    payload: PurchaseCreate,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Buy one or more animals (ADMIN)."""
    _check(context)
    trade = await svc.create_purchase(
        uow, context.tenant_id, context.user_id, _terms(payload), _purchase_lines(payload.animals)
    )
    await uow.commit()
    return await _detail(uow, context.tenant_id, trade.id)


@router.post("/from-sale-events", response_model=TradeDetailOut, status_code=201)
async def from_sale_events(
    payload: TradeFromEvents,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Group sales recorded one by one (before trades) into one trade."""
    _check(context)
    trade = await svc.trade_from_sale_events(
        uow, context.tenant_id, context.user_id, _terms(payload), payload.event_ids
    )
    await uow.commit()
    return await _detail(uow, context.tenant_id, trade.id)


@router.put("/{trade_id}", response_model=TradeDetailOut)
async def update_trade(
    trade_id: UUID,
    payload: TradeTermsIn,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Edit the terms of a trade (ADMIN)."""
    _check(context)
    await svc.update_terms(uow, context.tenant_id, trade_id, _terms(payload))
    await uow.commit()
    return await _detail(uow, context.tenant_id, trade_id)


@router.post("/{trade_id}/animals", response_model=TradeDetailOut)
async def add_animals(
    trade_id: UUID,
    payload: TradeAnimalsAdd,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Add animals to a trade (ADMIN)."""
    _check(context)
    trade = await svc.get_trade(uow, context.tenant_id, trade_id)
    if trade.kind == "SALE" and not payload.accept_withdrawal:
        await svc._ensure_no_withdrawal(
            uow, context.tenant_id, [x.animal_id for x in payload.sale or []], trade.date
        )
    await svc.add_animals(
        uow,
        context.tenant_id,
        context.user_id,
        trade_id,
        sale_lines=_sale_lines(payload.sale),
        purchase_lines=_purchase_lines(payload.purchase),
    )
    await uow.commit()
    return await _detail(uow, context.tenant_id, trade_id)


@router.put("/{trade_id}/animals/{animal_id}", response_model=TradeDetailOut)
async def update_line(
    trade_id: UUID,
    animal_id: UUID,
    payload: TradeLineUpdate,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Edit one animal's line in a trade (ADMIN)."""
    _check(context)
    await svc.update_line(
        uow,
        context.tenant_id,
        context.user_id,
        trade_id,
        animal_id,
        weight_kg=payload.weight_kg,
        amount=payload.amount,
    )
    await uow.commit()
    return await _detail(uow, context.tenant_id, trade_id)


@router.post("/{trade_id}/animals/{animal_id}/remove", response_model=TradeUndoOut)
async def remove_animal(
    trade_id: UUID,
    animal_id: UUID,
    payload: TradeVoid,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Take an animal out of a trade and undo its effects (ADMIN)."""
    _check(context)
    out = await svc.remove_animal(
        uow, context.tenant_id, context.user_id, trade_id, animal_id, payload.reason
    )
    await uow.commit()
    detail = await _detail(uow, context.tenant_id, trade_id)
    return TradeUndoOut(
        trade=detail, reactivated=out.reactivated, removed=out.removed, kept=out.kept
    )


@router.post("/{trade_id}/void", response_model=TradeUndoOut)
async def void_trade(
    trade_id: UUID,
    payload: TradeVoid,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Void a trade and undo its effects (ADMIN)."""
    _check(context)
    _, out = await svc.void_trade(uow, context.tenant_id, context.user_id, trade_id, payload.reason)
    await uow.commit()
    detail = await _detail(uow, context.tenant_id, trade_id)
    return TradeUndoOut(
        trade=detail, reactivated=out.reactivated, removed=out.removed, kept=out.kept
    )
