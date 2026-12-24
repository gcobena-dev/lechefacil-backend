from __future__ import annotations

from datetime import UTC
from datetime import date as DtDate
from decimal import ROUND_HALF_UP, Decimal

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request, Response, status

from src.application.errors import ConflictError, NotFound, PermissionDenied, ValidationError
from src.application.events.dispatcher import dispatch_events
from src.application.events.models import DeliveryRecordedEvent
from src.application.patching import resolve_patch
from src.application.services.milk_pricing import (
    get_or_create_tenant_config,
    resolve_milk_price,
)
from src.application.services.milk_quality import delivery_quality, rules_by_buyer
from src.domain.models.milk_delivery import MilkDelivery
from src.domain.value_objects.role import Role
from src.infrastructure.auth.context import AuthContext
from src.interfaces.http.deps import (
    get_auth_context,
    get_uow,
)
from src.interfaces.http.money import hide_money
from src.interfaces.http.schemas.milk_deliveries import (
    DeliverySummaryItem,
    MilkDeliveryCreate,
    MilkDeliveryResponse,
    MilkDeliveryUpdate,
    QualityAdjustmentDetail,
    ReconciliationResponse,
    ReconciliationRow,
    ReconciliationTotals,
)
from src.utils.datetime_tz import local_date, local_today

router = APIRouter(prefix="/milk-deliveries", tags=["milk-deliveries"])


def _round2(x: Decimal) -> Decimal:
    return x.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


QUALITY_FIELDS = ("fat_pct", "protein_pct", "scc", "bacteria_ufc")


def to_response(delivery, rules, role: Role) -> MilkDeliveryResponse:
    """Delivery + its quality adjustment, computed live from the buyer's rules."""
    q = delivery_quality(delivery, rules)
    resp = MilkDeliveryResponse.model_validate(delivery)
    resp.quality_adjustment_per_liter = q.per_liter
    resp.quality_adjustment_total = q.total
    resp.amount_with_quality = q.amount_with_quality
    resp.quality_adjustment_detail = QualityAdjustmentDetail(
        fat=q.detail.fat, protein=q.detail.protein, scc=q.detail.scc, ufc=q.detail.ufc
    )
    return hide_money(resp, role)


async def _active_buyer(uow, tenant_id, buyer_id):
    """The delivery's buyer: of this farm (404) and active (422)."""
    buyer = await uow.buyers.get(tenant_id, buyer_id)
    if buyer is None:
        raise NotFound("Buyer not found")
    if not buyer.is_active:
        raise ValidationError("El comprador está desactivado")
    return buyer


async def _buyer_rules(uow, tenant_id, buyer_id):
    buyer = await uow.buyers.get(tenant_id, buyer_id)
    return rules_by_buyer([buyer]).get(buyer_id) if buyer else None


@router.get("/", response_model=list[MilkDeliveryResponse])
async def list_deliveries(
    date_from: str | None = Query(None),
    date_to: str | None = Query(None),
    buyer_id: str | None = Query(None),
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Deliveries of a window (not for vets): the last 31 days by default, 366 days at most.

    Prices and amounts are null except for ADMIN.
    """
    if not context.role.can_see_farm_reports():
        raise PermissionDenied("Role not allowed to see milk deliveries")
    from datetime import timedelta
    from uuid import UUID as _UUID

    # Always a bounded window: without dates the last 31 days, and at most a
    # year, so a farm's whole delivery history is never sent in one answer
    dt = DtDate.fromisoformat(date_to) if date_to else local_today()
    df = DtDate.fromisoformat(date_from) if date_from else dt - timedelta(days=31)
    if df > dt:
        raise ValidationError("date_from must be before or equal to date_to")
    if (dt - df).days > 366:
        raise ValidationError("Date range cannot exceed 366 days")
    bid = _UUID(buyer_id) if buyer_id else None
    items = await uow.milk_deliveries.list(
        context.tenant_id,
        date_from=df,
        date_to=dt,
        buyer_id=bid,
    )
    rules = rules_by_buyer(await uow.buyers.list(context.tenant_id))
    return [to_response(item, rules.get(item.buyer_id), context.role) for item in items]


@router.post("/", response_model=MilkDeliveryResponse, status_code=status.HTTP_201_CREATED)
async def create_delivery(
    payload: MilkDeliveryCreate,
    background_tasks: BackgroundTasks,
    request: Request,
    response: Response,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Record a delivery (ADMIN, MANAGER, WORKER), priced with its day's price.

    The price and amount are stored for every role, but only ADMIN gets them back.
    """
    if not context.role.can_record_milk():
        raise PermissionDenied("Role not allowed to create deliveries")

    # Idempotent replay: a delivery queued offline may already have landed and
    # only the acknowledgement got lost. Return the original rather than a twin.
    if payload.client_request_id is not None:
        prior = await uow.milk_deliveries.get_by_client_request_id(
            context.tenant_id, payload.client_request_id
        )
        if prior is not None:
            response.status_code = status.HTTP_200_OK
            return to_response(
                prior, await _buyer_rules(uow, context.tenant_id, prior.buyer_id), context.role
            )
    cfg = await get_or_create_tenant_config(uow, context.tenant_id)
    buyer_id = payload.buyer_id or cfg.default_buyer_id
    if buyer_id is None:
        raise ValidationError("buyer_id is required (no default buyer configured)")
    buyer = await _active_buyer(uow, context.tenant_id, buyer_id)
    dt = payload.date_time
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    # Several loads per buyer and day are allowed: a delivery has no natural
    # key, `client_request_id` is what keeps an offline retry from doubling it.
    resolved = await resolve_milk_price(uow, context.tenant_id, local_date(dt), buyer_id, cfg)
    if resolved.price_per_l is None:
        raise ValidationError("No price configured for this date and no default price set")
    price = resolved.price_per_l
    currency = resolved.currency
    amount = _round2(payload.volume_l * price)
    delivery = MilkDelivery.create(
        tenant_id=context.tenant_id,
        buyer_id=buyer_id,
        date_time=dt,
        volume_l=payload.volume_l,
        price_snapshot=price,
        currency=currency,
        amount=amount,
        notes=payload.notes,
        client_request_id=payload.client_request_id,
        recorded_by=context.user_id,
        **{f: getattr(payload, f) for f in QUALITY_FIELDS},
    )
    created = await uow.milk_deliveries.add(delivery)

    # Emit domain event
    uow.add_event(
        DeliveryRecordedEvent(
            tenant_id=context.tenant_id,
            actor_user_id=context.user_id,
            delivery_id=created.id,
            buyer_id=buyer_id,
            volume_l=payload.volume_l,
            amount=amount,
            currency=currency,
            date_time=dt,
        )
    )

    events = uow.drain_events()
    await uow.commit()

    # Dispatch events post-commit in background (non-blocking)
    if request is not None:
        session_factory = getattr(request.app.state, "session_factory", None)
        if session_factory is not None:
            background_tasks.add_task(dispatch_events, session_factory, events)

    return to_response(created, rules_by_buyer([buyer]).get(buyer.id), context.role)


@router.put("/{delivery_id}", response_model=MilkDeliveryResponse)
async def update_delivery(
    delivery_id: str,
    payload: MilkDeliveryUpdate,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Edit a delivery (ADMIN, MANAGER).

    - `version` must be the delivery's current version, or **409** (someone
      else edited it first); each edit bumps it.
    - `date_time` moving the delivery to **another day**: ADMIN only (**403**
      otherwise) and never a future day (**422**). The time can stay the same.
    - Changing the day, buyer or volume re-prices the delivery with the price
      configured for its day (`price_snapshot`, `amount`).
    - `notes` or a quality result sent as `null` clears it.
    """
    if not context.role.can_update():
        raise PermissionDenied("Role not allowed to update deliveries")
    from uuid import UUID as _UUID

    existing = await uow.milk_deliveries.get(context.tenant_id, _UUID(delivery_id))
    if not existing:
        raise NotFound("Delivery not found")
    if payload.version != existing.version:
        raise ConflictError(
            "La entrega fue modificada por otra persona. Vuelve a abrirla para ver los cambios.",
            details={"reason": "stale_version", "current_version": existing.version},
        )

    updates: dict = {}
    if payload.date_time is not None:
        dt = payload.date_time
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        new_day = local_date(dt)
        if new_day != existing.date:
            # Moving a delivery to another day changes the day's reconciliation
            # and, across months, the monthly reports: only the farm's admin.
            if context.role is not Role.ADMIN:
                raise PermissionDenied(
                    "Solo un administrador puede cambiar la fecha de una entrega"
                )
            if new_day > local_today():
                raise ValidationError("La fecha de la entrega no puede ser futura")
        if dt != existing.date_time:
            updates["date_time"] = dt
            updates["date"] = new_day
    # `notes` reached the schema but never the update, so the note typed in the
    # edit dialog was silently dropped. `buyer_id` is NOT NULL here.
    updates.update(
        resolve_patch(
            payload,
            ("volume_l", "buyer_id", "notes", *QUALITY_FIELDS),
            sent=payload.model_fields_set,
            nullable={"notes", *QUALITY_FIELDS},
        )
    )
    # If buyer/date/volume changed, recompute snapshot/amount with the price
    # configured for the (new) day.
    if {"date_time", "buyer_id", "volume_l"} & updates.keys():
        if updates.get("buyer_id", existing.buyer_id) != existing.buyer_id:
            # Same rule as create: a buyer of this farm that is still active.
            await _active_buyer(uow, context.tenant_id, updates["buyer_id"])
        dt = updates.get("date_time", existing.date_time)
        bid = updates.get("buyer_id", existing.buyer_id)
        vol = updates.get("volume_l", existing.volume_l)

        cfg = await uow.tenant_config.get(context.tenant_id)
        resolved = await resolve_milk_price(
            uow, context.tenant_id, local_date(dt), bid, cfg, default_currency=existing.currency
        )
        if resolved.price_per_l is None:
            raise ValidationError("No price configured for this date and no default price set")
        price = resolved.price_per_l
        currency = resolved.currency
        updates["price_snapshot"] = price
        updates["currency"] = currency
        updates["amount"] = _round2(vol * price)
    updated = await uow.milk_deliveries.update(
        context.tenant_id, _UUID(delivery_id), updates, expected_version=payload.version
    )
    if not updated:
        # Gone, or edited by someone else between the read above and this write.
        current = await uow.milk_deliveries.get(context.tenant_id, _UUID(delivery_id))
        if current is None:
            raise NotFound("Delivery not found")
        raise ConflictError(
            "La entrega fue modificada por otra persona. Vuelve a abrirla para ver los cambios.",
            details={"reason": "stale_version", "current_version": current.version},
        )
    await uow.commit()
    return to_response(
        updated, await _buyer_rules(uow, context.tenant_id, updated.buyer_id), context.role
    )


@router.delete("/{delivery_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_delivery(
    delivery_id: str, context: AuthContext = Depends(get_auth_context), uow=Depends(get_uow)
):
    """Delete a delivery (ADMIN, MANAGER)."""
    if not context.role.can_delete_milk():
        raise PermissionDenied("Role not allowed to delete deliveries")
    from uuid import UUID as _UUID

    ok = await uow.milk_deliveries.delete(context.tenant_id, _UUID(delivery_id))
    if not ok:
        raise NotFound("Delivery not found")
    await uow.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/summary", response_model=list[DeliverySummaryItem])
async def summary(
    date_from: str,
    date_to: str,
    buyer_id: str | None = Query(None),
    period: str = Query("daily", pattern="^(daily|weekly|monthly)$"),
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Liters and amount delivered per period (not for vets; the amount only for ADMIN)."""
    if not context.role.can_see_farm_reports():
        raise PermissionDenied("Role not allowed to see milk deliveries")
    from uuid import UUID as _UUID

    df = DtDate.fromisoformat(date_from)
    dt = DtDate.fromisoformat(date_to)
    bid = _UUID(buyer_id) if buyer_id else None
    rows = await uow.milk_deliveries.summarize(
        context.tenant_id, date_from=df, date_to=dt, buyer_id=bid, period=period
    )
    return [hide_money(DeliverySummaryItem(**r), context.role) for r in rows]


@router.get("/reconciliation", response_model=ReconciliationResponse)
async def reconciliation(
    date_from: DtDate = Query(...),
    date_to: DtDate = Query(...),
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Produced vs discarded (withdrawal) vs sellable vs delivered, per day and in total
    (not for vets; amounts only for ADMIN)."""
    if not context.role.can_see_farm_reports():
        raise PermissionDenied("Role not allowed to see milk deliveries")
    from src.application.services.milk_withdrawal import (
        load_withdrawal_spans,
        milk_by_day,
        reconcile,
    )

    if date_from > date_to:
        raise ValidationError("date_from must be before or equal to date_to")
    if (date_to - date_from).days > 366:
        raise ValidationError("Date range cannot exceed 366 days")
    productions = await uow.milk_productions.list(
        context.tenant_id, date_from=date_from, date_to=date_to, animal_id=None
    )
    spans = await load_withdrawal_spans(
        uow,
        context.tenant_id,
        date_from,
        date_to,
        {p.animal_id for p in productions if p.animal_id},
    )
    deliveries = await uow.milk_deliveries.list(
        context.tenant_id, date_from=date_from, date_to=date_to, buyer_id=None
    )
    delivered: dict[DtDate, Decimal] = {}
    money: dict[DtDate, list[Decimal]] = {}
    rules = rules_by_buyer(await uow.buyers.list(context.tenant_id))
    for d in deliveries:
        delivered[d.date] = delivered.get(d.date, Decimal("0")) + Decimal(str(d.volume_l))
        q = delivery_quality(d, rules.get(d.buyer_id))
        amount, adj = money.setdefault(d.date, [Decimal("0"), Decimal("0")])
        money[d.date] = [amount + Decimal(str(d.amount)), adj + q.total]
    days = reconcile(date_from, date_to, milk_by_day(productions, spans), delivered)
    rows = [
        ReconciliationRow(
            date=d.date,
            produced=_round2(d.produced),
            discarded_withdrawal=_round2(d.discarded_withdrawal),
            sellable=_round2(d.sellable),
            delivered=_round2(d.delivered),
            difference=_round2(d.difference),
            delivered_amount=_round2(money.get(d.date, [Decimal("0")] * 2)[0]),
            quality_adjustment=_round2(money.get(d.date, [Decimal("0")] * 2)[1]),
            delivered_amount_with_quality=_round2(sum(money.get(d.date, []), Decimal("0"))),
        )
        for d in days
    ]

    def total(attr: str) -> Decimal:
        return _round2(sum((getattr(d, attr) for d in days), Decimal("0")))

    result = ReconciliationResponse(
        date_from=date_from,
        date_to=date_to,
        days=rows,
        totals=ReconciliationTotals(
            produced=total("produced"),
            discarded_withdrawal=total("discarded_withdrawal"),
            sellable=total("sellable"),
            delivered=total("delivered"),
            difference=total("difference"),
            delivered_amount=_round2(sum((r.delivered_amount for r in rows), Decimal("0"))),
            quality_adjustment=_round2(sum((r.quality_adjustment for r in rows), Decimal("0"))),
            delivered_amount_with_quality=_round2(
                sum((r.delivered_amount_with_quality for r in rows), Decimal("0"))
            ),
        ),
    )
    for row in (*result.days, result.totals):
        hide_money(row, context.role)
    return result
