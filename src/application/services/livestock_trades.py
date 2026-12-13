"""Compras y ventas de animales: the money of each animal, computed live, and
the changes a trade makes to the herd.

Money of a trade (`trade_money`):

- PER_KG: each animal is its weight x the price per kg.
- PER_HEAD: each animal is the price per head.
- TOTAL: the total is split among the animals by weight when every one has a
  weight, otherwise in equal parts.
- An animal with its own `amount` keeps it; under TOTAL the rest of the total is
  split among the others.
- Expenses (transport, commission, other) are spread over the animals in
  proportion to their amount.
- A sale's net is gross - expenses; a purchase's cost is gross + expenses.

A PER_KG animal without weight has no amount: the trade says it is incomplete
(`missing_weight`), it is never guessed.

Effects on the herd:

- SALE: each animal gets its SALE event (status SOLD, out of the herd, its
  lactation closed) with `data.trade_id`, and its sale weight as a weighing.
- PURCHASE: each animal is created (or an existing one linked) with a PURCHASE
  event and its entry weight as a weighing.
- Voiding a trade undoes that: sold animals are active again; bought animals
  with nothing else recorded are removed, the others stay (their PURCHASE event
  voided).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time
from decimal import ROUND_HALF_UP, Decimal
from uuid import UUID

from src.application.errors import ConflictError, NotFound, ValidationError
from src.domain.models.animal import Animal
from src.domain.models.animal_event import AnimalEventType
from src.domain.models.animal_weight import WEIGHT_METHODS, AnimalWeight
from src.domain.models.livestock_trade import (
    TRADE_CHANNELS,
    TRADE_PRICINGS,
    LivestockTrade,
    LivestockTradeAnimal,
)
from src.domain.value_objects.owner_type import OwnerType
from src.utils.datetime_tz import DEFAULT_TZ, local_date

ZERO = Decimal("0")
CENT = Decimal("0.01")


def _d(x) -> Decimal | None:
    return None if x is None else Decimal(str(x))


def q(x: Decimal | None, places: Decimal = CENT) -> Decimal | None:
    return None if x is None else x.quantize(places, rounding=ROUND_HALF_UP)


# --------------------------------------------------------------------------- money


@dataclass(slots=True)
class LineMoney:
    line_id: UUID
    animal_id: UUID
    weight_kg: Decimal | None
    gross: Decimal | None
    expenses: Decimal
    #: SALE: gross - expenses; PURCHASE: gross + expenses (what the animal cost).
    net: Decimal | None
    own_amount: bool = False


@dataclass(slots=True)
class TradeMoney:
    heads: int
    kg: Decimal
    gross: Decimal
    expenses: Decimal
    net: Decimal
    #: Gross / kg of the animals with a weight; None without weights.
    price_per_kg: Decimal | None
    price_per_head: Decimal | None
    missing_weight: int
    lines: list[LineMoney] = field(default_factory=list)


def trade_money(trade: LivestockTrade, lines: list[LivestockTradeAnimal]) -> TradeMoney:
    sign = Decimal(-1) if trade.kind == "SALE" else Decimal(1)
    gross_by_line: dict[UUID, Decimal | None] = {}
    own = {x.id for x in lines if x.amount is not None}
    for x in lines:
        if x.amount is not None:
            gross_by_line[x.id] = _d(x.amount)
    rest = [x for x in lines if x.id not in own]
    if trade.pricing == "PER_KG":
        price = _d(trade.price_per_kg) or ZERO
        for x in rest:
            w = _d(x.weight_kg)
            gross_by_line[x.id] = w * price if w is not None else None
    elif trade.pricing == "PER_HEAD":
        for x in rest:
            gross_by_line[x.id] = _d(trade.price_per_head) or ZERO
    else:  # TOTAL
        remaining = max(
            (_d(trade.total_amount) or ZERO) - sum((gross_by_line[i] for i in own), ZERO), ZERO
        )
        weights = [_d(x.weight_kg) for x in rest]
        if rest and all(w is not None and w > 0 for w in weights):
            total_w = sum(weights, ZERO)
            for x, w in zip(rest, weights, strict=True):
                gross_by_line[x.id] = remaining * w / total_w
        elif rest:
            for x in rest:
                gross_by_line[x.id] = remaining / len(rest)

    known = [g for g in gross_by_line.values() if g is not None]
    gross_total = sum(known, ZERO)
    expenses = trade.expenses
    # By amount only when every line has one; otherwise equally, so the shares
    # always add up to the trade's expenses
    by_amount = gross_total > 0 and len(known) == len(lines)
    out_lines = []
    for x in lines:
        g = gross_by_line.get(x.id)
        if by_amount:
            share = expenses * g / gross_total
        else:
            share = expenses / len(lines) if lines else ZERO
        net = None if g is None else g + sign * share
        out_lines.append(
            LineMoney(
                line_id=x.id,
                animal_id=x.animal_id,
                weight_kg=_d(x.weight_kg),
                gross=q(g),
                expenses=q(share) or ZERO,
                net=q(net),
                own_amount=x.id in own,
            )
        )
    weighed = [(x, gross_by_line.get(x.id)) for x in lines if x.weight_kg]
    kg = sum((_d(x.weight_kg) for x, _ in weighed), ZERO)
    gross_weighed = sum((g for _, g in weighed if g is not None), ZERO)
    missing = sum(1 for x in lines if gross_by_line.get(x.id) is None)
    return TradeMoney(
        heads=len(lines),
        kg=kg,
        gross=q(gross_total) or ZERO,
        expenses=q(expenses) or ZERO,
        net=q(gross_total + sign * expenses) or ZERO,
        price_per_kg=q(gross_weighed / kg, Decimal("0.0001")) if kg > 0 else None,
        price_per_head=q(gross_total / len(lines)) if lines else None,
        missing_weight=missing,
        lines=out_lines,
    )


# --------------------------------------------------------------------------- inputs


@dataclass(slots=True)
class TradeTerms:
    """What a trade says about money and paperwork (shared by create and update)."""

    date: date
    pricing: str
    contact_id: UUID | None = None
    price_per_kg: Decimal | None = None
    price_per_head: Decimal | None = None
    total_amount: Decimal | None = None
    transport_cost: Decimal = ZERO
    commission_cost: Decimal = ZERO
    other_costs: Decimal = ZERO
    channel: str | None = None
    weight_method: str = "BALANZA"
    guide_number: str | None = None
    notes: str | None = None


@dataclass(slots=True)
class SaleLine:
    animal_id: UUID
    weight_kg: Decimal | None = None
    amount: Decimal | None = None


@dataclass(slots=True)
class PurchaseLine:
    """A bought animal: a new one (tag, sex...) or one already registered (animal_id)."""

    weight_kg: Decimal | None = None
    amount: Decimal | None = None
    animal_id: UUID | None = None
    tag: str | None = None
    sex: str | None = None
    name: str | None = None
    breed_id: UUID | None = None
    birth_date: date | None = None
    lot_id: UUID | None = None
    status_code: str | None = None


def validate_terms(t: TradeTerms) -> None:
    if t.pricing not in TRADE_PRICINGS:
        raise ValidationError("Forma de precio inválida")
    if t.pricing == "PER_KG" and not (t.price_per_kg and t.price_per_kg > 0):
        raise ValidationError("Falta el precio por kg")
    if t.pricing == "PER_HEAD" and not (t.price_per_head and t.price_per_head > 0):
        raise ValidationError("Falta el precio por cabeza")
    if t.pricing == "TOTAL" and not (t.total_amount and t.total_amount > 0):
        raise ValidationError("Falta el valor total")
    if t.channel is not None and t.channel not in TRADE_CHANNELS:
        raise ValidationError("Destino u origen inválido")
    if t.weight_method not in WEIGHT_METHODS:
        raise ValidationError("Método de peso inválido")
    for v in (t.transport_cost, t.commission_cost, t.other_costs):
        if v is not None and v < 0:
            raise ValidationError("Los gastos no pueden ser negativos")


def _apply_terms(trade: LivestockTrade, t: TradeTerms) -> None:
    per_kg, per_head, total = t.pricing == "PER_KG", t.pricing == "PER_HEAD", t.pricing == "TOTAL"
    trade.date = t.date
    trade.pricing = t.pricing
    trade.contact_id = t.contact_id
    trade.price_per_kg = q(t.price_per_kg, Decimal("0.0001")) if per_kg else None
    trade.price_per_head = q(t.price_per_head) if per_head else None
    trade.total_amount = q(t.total_amount) if total else None
    trade.transport_cost = q(t.transport_cost or ZERO)
    trade.commission_cost = q(t.commission_cost or ZERO)
    trade.other_costs = q(t.other_costs or ZERO)
    trade.channel = t.channel
    trade.weight_method = t.weight_method
    trade.guide_number = (t.guide_number or "").strip() or None
    trade.notes = (t.notes or "").strip() or None


def event_time(day: date) -> datetime:
    """A trade's events happen at noon of its day (Ecuador), stored in UTC."""
    return datetime.combine(day, time(12, 0), tzinfo=DEFAULT_TZ).astimezone(UTC)


async def _check_contact(uow, tenant_id: UUID, contact_id: UUID | None, role: str) -> None:
    if contact_id is None:
        return
    contact = await uow.buyers.get(tenant_id, contact_id)
    if contact is None:
        raise NotFound("Contacto no encontrado")
    if role not in contact.roles:
        # Picking a milk buyer for a sale of animals makes it a livestock buyer too.
        await uow.buyers.update(tenant_id, contact_id, {"roles": [*contact.roles, role]})


# --------------------------------------------------------------------------- meat withdrawal


async def meat_withdrawals(uow, tenant_id: UUID, animal_ids, on_date: date) -> dict[UUID, date]:
    """{animal_id: last day it cannot go to slaughter} for animals in meat
    withdrawal on `on_date`. Computed live from the health records."""
    ids = list(set(animal_ids))
    if not ids:
        return {}
    records = await uow.health_records.list_meat_withdrawals(tenant_id, ids)
    out: dict[UUID, date] = {}
    for r in records:
        until = r.meat_withdrawal_until
        if until is None or not (local_date(r.occurred_at) <= on_date <= until):
            continue
        if r.animal_id not in out or until > out[r.animal_id]:
            out[r.animal_id] = until
    return out


# --------------------------------------------------------------------------- sale


async def _add_weight(uow, tenant_id, animal_id, day, weight_kg, method, note, user_id):
    if not weight_kg:
        return None
    w = AnimalWeight.create(
        tenant_id,
        animal_id,
        day,
        q(Decimal(str(weight_kg))),
        method=method,
        notes=note,
        recorded_by=user_id,
    )
    return (await uow.animal_weights.add(w)).id


async def _sell_animals(uow, tenant_id, user_id, trade: LivestockTrade, lines: list[SaleLine]):
    from src.application.use_cases.animals import register_event

    ids = [x.animal_id for x in lines]
    if len(set(ids)) != len(ids):
        raise ValidationError("Un animal está repetido en la venta")
    animals = await uow.animals.get_many(tenant_id, ids)
    missing = [i for i in ids if i not in animals]
    if missing:
        raise NotFound("Animal no encontrado", details={"animal_ids": [str(i) for i in missing]})
    # Out of the herd by its date, or only by its status (old records: sold
    # or dead without a date)
    from src.domain.models.animal_status import INACTIVE_STATUS_CODES

    statuses = await uow.animal_statuses.list_for_tenant(tenant_id)
    inactive = {s.id for s in statuses if s.code in INACTIVE_STATUS_CODES}
    gone = [
        a.tag for a in animals.values() if a.disposition_at is not None or a.status_id in inactive
    ]
    if gone:
        raise ValidationError(
            f"Ya están dados de baja: {', '.join(sorted(gone))}", details={"tags": gone}
        )
    created = []
    for x in lines:
        out = await register_event.apply(
            uow,
            tenant_id,
            user_id,
            register_event.RegisterEventInput(
                animal_id=x.animal_id,
                type=AnimalEventType.SALE.value,
                occurred_at=event_time(trade.date),
                data={"trade_id": str(trade.id), "reason": "Venta"},
                recorded_by=user_id,
            ),
        )
        weight_id = await _add_weight(
            uow,
            tenant_id,
            x.animal_id,
            trade.date,
            x.weight_kg,
            trade.weight_method,
            "Peso de venta",
            user_id,
        )
        created.append(
            LivestockTradeAnimal.create(
                tenant_id,
                trade.id,
                x.animal_id,
                weight_kg=q(_d(x.weight_kg)),
                amount=q(_d(x.amount)),
                event_id=out.event.id,
                weight_id=weight_id,
            )
        )
    return await uow.livestock_trades.add_lines(created)


async def create_sale(
    uow,
    tenant_id: UUID,
    user_id: UUID,
    terms: TradeTerms,
    lines: list[SaleLine],
    *,
    accept_withdrawal: bool = False,
) -> LivestockTrade:
    validate_terms(terms)
    if not lines:
        raise ValidationError("Agregue al menos un animal")
    await _check_contact(uow, tenant_id, terms.contact_id, "LIVESTOCK")
    if not accept_withdrawal:
        await _ensure_no_withdrawal(uow, tenant_id, [x.animal_id for x in lines], terms.date)
    trade = LivestockTrade.create(tenant_id, "SALE", terms.date, terms.pricing, recorded_by=user_id)
    _apply_terms(trade, terms)
    trade = await uow.livestock_trades.add(trade)
    await _sell_animals(uow, tenant_id, user_id, trade, lines)
    return trade


async def _ensure_no_withdrawal(uow, tenant_id, animal_ids, day: date) -> None:
    held = await meat_withdrawals(uow, tenant_id, animal_ids, day)
    if not held:
        return
    animals = await uow.animals.get_many(tenant_id, list(held))
    items = [
        {
            "animal_id": str(aid),
            "tag": animals[aid].tag if aid in animals else "",
            "until": d.isoformat(),
        }
        for aid, d in held.items()
    ]
    raise ValidationError(
        "Hay animales en retiro de carne: "
        + ", ".join(f"{i['tag']} (hasta {i['until']})" for i in items),
        details={"reason": "meat_withdrawal", "animals": items},
    )


# --------------------------------------------------------------------------- purchase


def default_status_code(sex: str | None, birth_date: date | None, on: date) -> str:
    """Status of a bought animal when none is given: the one its age gives
    (services/status_progression); without a birth date, heifer or bull."""
    from src.application.services.status_progression import next_status

    if birth_date is None:
        return "BULL" if sex == "MALE" else "HEIFER"
    return next_status("CALF", sex, birth_date, on) or "CALF"


async def _buy_animals(uow, tenant_id, user_id, trade: LivestockTrade, lines: list[PurchaseLine]):
    from src.application.use_cases.animals import register_event

    new_tags = [x.tag.strip() for x in lines if x.animal_id is None and x.tag]
    if len(set(t.lower() for t in new_tags)) != len(new_tags):
        raise ValidationError("Hay aretes repetidos en la compra")
    existing_ids = [x.animal_id for x in lines if x.animal_id]
    if len(set(existing_ids)) != len(existing_ids):
        raise ValidationError("Un animal está repetido en la compra")
    existing = await uow.animals.get_many(tenant_id, existing_ids) if existing_ids else {}
    if any(i not in existing for i in existing_ids):
        raise NotFound("Animal no encontrado")
    used = await uow.animals.taken_tags(tenant_id, list(new_tags))
    taken = [tag for tag in new_tags if tag.strip().lower() in used]
    if taken:
        raise ConflictError(f"Ya existen animales con arete {', '.join(taken)}")

    created = []
    for x in lines:
        if x.animal_id is not None:
            animal = existing[x.animal_id]
            is_new = False
        else:
            if not x.tag or not x.tag.strip():
                raise ValidationError("Cada animal comprado necesita su arete")
            if x.sex not in ("FEMALE", "MALE"):
                raise ValidationError(f"Indique el sexo del animal {x.tag}")
            code = x.status_code or default_status_code(x.sex, x.birth_date, trade.date)
            status = await uow.animal_statuses.get_by_code(tenant_id, code)
            breed_name = None
            if x.breed_id:
                breed = await uow.breeds.get(tenant_id, x.breed_id) or await uow.breeds.get_any(
                    x.breed_id
                )
                breed_name = getattr(breed, "name", None)
            lot = await uow.lots.get(tenant_id, x.lot_id) if x.lot_id else None
            if x.lot_id and (lot is None or not lot.active):
                raise ValidationError("El lote no existe")
            animal = await uow.animals.add(
                Animal.create(
                    tenant_id=tenant_id,
                    tag=x.tag.strip(),
                    name=(x.name or "").strip() or None,
                    sex=x.sex,
                    breed_id=x.breed_id,
                    breed=breed_name,
                    birth_date=x.birth_date,
                    lot=lot.name if lot else None,
                    current_lot_id=x.lot_id,
                    status_id=status.id if status else None,
                )
            )
            is_new = True
        out = await register_event.apply(
            uow,
            tenant_id,
            user_id,
            register_event.RegisterEventInput(
                animal_id=animal.id,
                type=AnimalEventType.PURCHASE.value,
                occurred_at=event_time(trade.date),
                data={"trade_id": str(trade.id), "created_animal": is_new},
                recorded_by=user_id,
            ),
        )
        weight_id = await _add_weight(
            uow,
            tenant_id,
            animal.id,
            trade.date,
            x.weight_kg,
            trade.weight_method,
            "Peso de compra",
            user_id,
        )
        created.append(
            LivestockTradeAnimal.create(
                tenant_id,
                trade.id,
                animal.id,
                weight_kg=q(_d(x.weight_kg)),
                amount=q(_d(x.amount)),
                event_id=out.event.id,
                weight_id=weight_id,
            )
        )
    return await uow.livestock_trades.add_lines(created)


async def create_purchase(
    uow, tenant_id: UUID, user_id: UUID, terms: TradeTerms, lines: list[PurchaseLine]
) -> LivestockTrade:
    validate_terms(terms)
    if not lines:
        raise ValidationError("Agregue al menos un animal")
    await _check_contact(uow, tenant_id, terms.contact_id, "SUPPLIER")
    trade = LivestockTrade.create(
        tenant_id, "PURCHASE", terms.date, terms.pricing, recorded_by=user_id
    )
    _apply_terms(trade, terms)
    trade = await uow.livestock_trades.add(trade)
    await _buy_animals(uow, tenant_id, user_id, trade, lines)
    return trade


# --------------------------------------------------------------------------- edit / void


async def get_trade(uow, tenant_id: UUID, trade_id: UUID, *, for_update=False) -> LivestockTrade:
    trade = await uow.livestock_trades.get(tenant_id, trade_id, for_update=for_update)
    if trade is None:
        raise NotFound("Compra o venta no encontrada")
    return trade


async def update_terms(uow, tenant_id: UUID, trade_id: UUID, terms: TradeTerms) -> LivestockTrade:
    """Change the money and paperwork of a trade; a new date moves its events,
    weighings and (for a sale) the day the animals left."""
    trade = await get_trade(uow, tenant_id, trade_id, for_update=True)
    if trade.is_voided:
        raise ValidationError("La compra o venta está anulada")
    validate_terms(terms)
    await _check_contact(
        uow, tenant_id, terms.contact_id, "LIVESTOCK" if trade.kind == "SALE" else "SUPPLIER"
    )
    old_date, old_method = trade.date, trade.weight_method
    _apply_terms(trade, terms)
    trade.bump_version()
    trade = await uow.livestock_trades.update(trade)
    if trade.date != old_date or trade.weight_method != old_method:
        lines = await uow.livestock_trades.list_lines(tenant_id, trade_ids=[trade.id])
        for x in lines:
            await _move_line(uow, tenant_id, trade, x)
    return trade


async def _move_line(uow, tenant_id, trade: LivestockTrade, line: LivestockTradeAnimal) -> None:
    when = event_time(trade.date)
    if line.event_id:
        event = await uow.animal_events.get(tenant_id, line.event_id)
        if event is not None and not event.is_voided:
            event.occurred_at = when
            await uow.animal_events.update(event)
            # The lactation the sale closed ends on the new day too
            lac_id = (event.effects or {}).get("lactation_closed_id")
            lac = await uow.lactations.get(tenant_id, UUID(lac_id)) if lac_id else None
            if lac is not None and lac.end_date != trade.date:
                if trade.date < lac.start_date:
                    raise ValidationError(
                        "La fecha es anterior al inicio de la lactancia que la venta cerró"
                    )
                lac.end_date = trade.date
                await uow.lactations.update(lac)
    if line.weight_id:
        w = await uow.animal_weights.get(tenant_id, line.weight_id)
        if w is not None:
            w.date = trade.date
            w.method = trade.weight_method
            w.bump_version()
            await uow.animal_weights.update(w)
    if trade.kind == "SALE":
        animal = await uow.animals.get(tenant_id, line.animal_id)
        if animal is not None and animal.disposition_at is not None:
            await uow.animals.update(tenant_id, animal.id, {"disposition_at": when}, animal.version)


async def update_line(
    uow,
    tenant_id: UUID,
    user_id: UUID,
    trade_id: UUID,
    animal_id: UUID,
    *,
    weight_kg: Decimal | None,
    amount: Decimal | None,
) -> LivestockTradeAnimal:
    """Set an animal's weight (kept as its weighing) and its own price (None:
    computed from the trade)."""
    trade = await get_trade(uow, tenant_id, trade_id, for_update=True)
    if trade.is_voided:
        raise ValidationError("La compra o venta está anulada")
    line = await _line(uow, tenant_id, trade, animal_id)
    line.weight_kg = q(_d(weight_kg))
    line.amount = q(_d(amount))
    if line.weight_id:
        w = await uow.animal_weights.get(tenant_id, line.weight_id)
        if w is not None and line.weight_kg:
            w.weight_kg = line.weight_kg
            w.bump_version()
            await uow.animal_weights.update(w)
        elif w is not None:
            w.deleted_at = datetime.now(UTC)
            w.bump_version()
            await uow.animal_weights.update(w)
            line.weight_id = None
    elif line.weight_kg:
        line.weight_id = await _add_weight(
            uow,
            tenant_id,
            animal_id,
            trade.date,
            line.weight_kg,
            trade.weight_method,
            "Peso de venta" if trade.kind == "SALE" else "Peso de compra",
            user_id,
        )
    trade.bump_version()
    await uow.livestock_trades.update(trade)
    return await uow.livestock_trades.update_line(line)


async def _line(uow, tenant_id, trade, animal_id) -> LivestockTradeAnimal:
    lines = await uow.livestock_trades.list_lines(tenant_id, trade_ids=[trade.id])
    line = next((x for x in lines if x.animal_id == animal_id), None)
    if line is None:
        raise NotFound("El animal no es parte de esta compra o venta")
    return line


async def add_animals(uow, tenant_id, user_id, trade_id, sale_lines=None, purchase_lines=None):
    trade = await get_trade(uow, tenant_id, trade_id, for_update=True)
    if trade.is_voided:
        raise ValidationError("La compra o venta está anulada")
    if trade.kind == "SALE":
        await _sell_animals(uow, tenant_id, user_id, trade, sale_lines or [])
    else:
        await _buy_animals(uow, tenant_id, user_id, trade, purchase_lines or [])
    trade.bump_version()
    return await uow.livestock_trades.update(trade)


@dataclass(slots=True)
class UndoResult:
    reactivated: list[UUID] = field(default_factory=list)
    removed: list[UUID] = field(default_factory=list)
    kept: list[UUID] = field(default_factory=list)


async def _bought_animal_has_records(uow, tenant_id, line: LivestockTradeAnimal) -> bool:
    aid = line.animal_id
    if await uow.animal_events.count_by_animal(tenant_id, aid) > 1:
        return True
    if await uow.livestock_trades.count_lines_for_animal(tenant_id, aid) > 1:
        return True
    if await uow.milk_productions.count_for_animal(tenant_id, aid):
        return True
    if await uow.health_records.count_by_animal(tenant_id, aid):
        return True
    if await uow.inseminations.list(tenant_id, animal_id=aid, limit=1):
        return True
    if await uow.lactations.list_by_animal(tenant_id, aid):
        return True
    if await uow.animals.count_offspring(tenant_id, aid):
        return True
    if await uow.attachments.count_for_owner(tenant_id, OwnerType.ANIMAL, aid):
        return True
    weights = await uow.animal_weights.list(tenant_id, animal_ids=[aid])
    if any(w.id != line.weight_id for w in weights):
        return True
    return bool(await uow.grazing.list_stays(tenant_id, animal_ids=[aid]))


async def _undo_line(uow, tenant_id, user_id, trade, line, reason, out: UndoResult) -> None:
    from src.application.use_cases.animals import void_event

    event = await uow.animal_events.get(tenant_id, line.event_id) if line.event_id else None
    if trade.kind == "SALE":
        if event is not None and not event.is_voided:
            await void_event.void(
                uow,
                tenant_id,
                user_id,
                void_event.VoidEventInput(
                    animal_id=line.animal_id, event_id=event.id, reason=reason
                ),
                from_trade=True,
            )
        if line.weight_id:
            w = await uow.animal_weights.get(tenant_id, line.weight_id)
            if w is not None:
                w.deleted_at = datetime.now(UTC)
                w.bump_version()
                await uow.animal_weights.update(w)
        out.reactivated.append(line.animal_id)
        return
    created = bool(event and (event.data or {}).get("created_animal"))
    if created and not await _bought_animal_has_records(uow, tenant_id, line):
        if await uow.livestock_trades.remove_bought_animal(line):
            out.removed.append(line.animal_id)
            return
    if event is not None and not event.is_voided:
        event.void(reason, user_id)
        await uow.animal_events.update(event)
    out.kept.append(line.animal_id)


async def void_trade(
    uow, tenant_id, user_id, trade_id, reason: str
) -> tuple[LivestockTrade, UndoResult]:
    reason = (reason or "").strip()
    if not reason:
        raise ValidationError("Indica el motivo de la anulación")
    trade = await get_trade(uow, tenant_id, trade_id, for_update=True)
    if trade.is_voided:
        raise ValidationError("La compra o venta ya está anulada")
    out = UndoResult()
    for line in await uow.livestock_trades.list_lines(tenant_id, trade_ids=[trade.id]):
        await _undo_line(uow, tenant_id, user_id, trade, line, reason, out)
    trade.void(reason, user_id)
    return await uow.livestock_trades.update(trade), out


async def remove_animal(uow, tenant_id, user_id, trade_id, animal_id, reason: str) -> UndoResult:
    """Take one animal out of a trade (sold by mistake, bought by mistake)."""
    trade = await get_trade(uow, tenant_id, trade_id, for_update=True)
    if trade.is_voided:
        raise ValidationError("La compra o venta está anulada")
    lines = await uow.livestock_trades.list_lines(tenant_id, trade_ids=[trade.id])
    if len(lines) == 1:
        raise ValidationError("Es el único animal: anule la compra o venta completa")
    line = await _line(uow, tenant_id, trade, animal_id)
    out = UndoResult()
    await _undo_line(uow, tenant_id, user_id, trade, line, reason or "Quitado del negocio", out)
    if animal_id not in out.removed:
        await uow.livestock_trades.delete_line(line.id)
    trade.bump_version()
    await uow.livestock_trades.update(trade)
    return out


# --------------------------------------------------------------------------- legacy sales


async def legacy_sales(uow, tenant_id: UUID, date_from: date | None, date_to: date | None):
    """SALE events recorded one by one, before trades existed (or by old apps):
    not voided, not part of a trade. Their `data.price` is the animal's price."""
    events = await uow.animal_events.list_by_type(
        tenant_id, AnimalEventType.SALE.value, date_from=date_from, date_to=date_to
    )
    return [e for e in events if not e.is_voided and not (e.data or {}).get("trade_id")]


def legacy_price(event) -> Decimal | None:
    raw = (event.data or {}).get("price")
    try:
        v = Decimal(str(raw)) if raw not in (None, "") else None
    except Exception:
        return None
    return v if v is not None and v > 0 else None


async def trade_from_sale_events(
    uow, tenant_id: UUID, user_id: UUID, terms: TradeTerms, event_ids: list[UUID]
) -> LivestockTrade:
    """Group sales recorded one by one into one trade (no new events: each
    event gets the trade id, its price becomes the animal's amount)."""
    validate_terms(terms)
    if not event_ids:
        raise ValidationError("Seleccione al menos una venta")
    events = []
    for eid in dict.fromkeys(event_ids):
        e = await uow.animal_events.get(tenant_id, eid, for_update=True)
        if e is None or e.type != AnimalEventType.SALE.value or e.is_voided:
            raise NotFound("Venta no encontrada")
        if (e.data or {}).get("trade_id"):
            raise ValidationError("Esa venta ya es parte de un negocio")
        events.append(e)
    await _check_contact(uow, tenant_id, terms.contact_id, "LIVESTOCK")
    trade = LivestockTrade.create(tenant_id, "SALE", terms.date, terms.pricing, recorded_by=user_id)
    _apply_terms(trade, terms)
    trade = await uow.livestock_trades.add(trade)
    lines = []
    for e in events:
        e.data = {**(e.data or {}), "trade_id": str(trade.id)}
        await uow.animal_events.update(e)
        # Each old sale keeps its own price; a TOTAL is split among the rest.
        price = legacy_price(e)
        lines.append(
            LivestockTradeAnimal.create(
                tenant_id, trade.id, e.animal_id, amount=q(price), event_id=e.id
            )
        )
    await uow.livestock_trades.add_lines(lines)
    return trade
