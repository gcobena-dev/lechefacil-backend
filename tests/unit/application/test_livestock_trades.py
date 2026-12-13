"""Compras y ventas de animales: money computed live, effects on the herd, undo."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest

from src.application.errors import ValidationError
from src.application.services import livestock_trades as svc
from src.application.services.margin import load_margin
from src.application.use_cases.animals import void_event
from src.domain.models.buyer import Buyer
from src.domain.models.health_record import HealthRecord
from src.domain.models.livestock_trade import LivestockTrade, LivestockTradeAnimal
from src.domain.value_objects.role import Role
from src.infrastructure.auth.context import AuthContext
from src.infrastructure.db.orm.animal_event import AnimalEventORM
from src.infrastructure.db.orm.animal_status import AnimalStatusORM
from src.infrastructure.db.session import SQLAlchemyUnitOfWork
from src.interfaces.http.routers import livestock_trades as api
from tests.unit.db_helpers import make_animal, sqlite_session_factory

T = uuid4()
USER = uuid4()
CODES = ["LACTATING", "DRY", "HEIFER", "CALF", "BULL", "SOLD"]
DAY = date(2026, 12, 10)


def trade(kind="SALE", pricing="PER_KG", **kw):
    return LivestockTrade.create(T, kind, DAY, pricing, **kw)


def line(t, weight=None, amount=None):
    return LivestockTradeAnimal.create(
        T,
        t.id,
        uuid4(),
        weight_kg=Decimal(weight) if weight else None,
        amount=Decimal(amount) if amount else None,
    )


# ----------------------------------------------------------------- money (pure)


def test_per_kg_with_expenses_spread_by_amount():
    t = trade(price_per_kg=Decimal("2"), transport_cost=Decimal("30"))
    lines = [line(t, "400"), line(t, "200")]
    m = svc.trade_money(t, lines)
    assert (m.heads, m.kg, m.gross, m.expenses, m.net) == (
        2,
        Decimal("600"),
        Decimal("1200.00"),
        Decimal("30.00"),
        Decimal("1170.00"),
    )
    assert m.price_per_kg == Decimal("2.0000")
    assert [x.net for x in m.lines] == [Decimal("780.00"), Decimal("390.00")]


def test_per_kg_without_weight_is_incomplete_not_guessed():
    t = trade(price_per_kg=Decimal("2"))
    m = svc.trade_money(t, [line(t, "400"), line(t)])
    assert m.missing_weight == 1
    assert m.gross == Decimal("800.00")
    assert m.lines[1].gross is None


def test_expenses_add_up_when_a_weight_is_missing():
    trade = LivestockTrade.create(
        T, "SALE", DAY, pricing="PER_KG", price_per_kg=Decimal("2"), transport_cost=Decimal("100")
    )
    lines = [
        LivestockTradeAnimal.create(T, trade.id, uuid4(), weight_kg=Decimal("400")),
        LivestockTradeAnimal.create(T, trade.id, uuid4()),
    ]
    m = svc.trade_money(trade, lines)
    assert sum(x.expenses for x in m.lines) == Decimal("100")


def test_total_split_by_weight_or_equally_and_own_amount():
    t = trade(pricing="TOTAL", total_amount=Decimal("1000"))
    m = svc.trade_money(t, [line(t, "300"), line(t, "100")])
    assert [x.gross for x in m.lines] == [Decimal("750.00"), Decimal("250.00")]
    m = svc.trade_money(t, [line(t, "300"), line(t)])
    assert [x.gross for x in m.lines] == [Decimal("500.00"), Decimal("500.00")]
    m = svc.trade_money(t, [line(t, amount="400"), line(t), line(t)])
    assert [x.gross for x in m.lines] == [Decimal("400.00"), Decimal("300.00"), Decimal("300.00")]
    assert m.gross == Decimal("1000.00")


def test_purchase_cost_adds_expenses_and_per_head():
    t = trade("PURCHASE", "PER_HEAD", price_per_head=Decimal("500"), commission_cost=Decimal("20"))
    m = svc.trade_money(t, [line(t), line(t)])
    assert (m.gross, m.net) == (Decimal("1000.00"), Decimal("1020.00"))
    assert m.lines[0].net == Decimal("510.00")


def test_validate_terms():
    with pytest.raises(ValidationError):
        svc.validate_terms(svc.TradeTerms(date=DAY, pricing="PER_KG"))
    with pytest.raises(ValidationError):
        svc.validate_terms(svc.TradeTerms(date=DAY, pricing="TOTAL", total_amount=Decimal("0")))
    svc.validate_terms(svc.TradeTerms(date=DAY, pricing="PER_HEAD", price_per_head=Decimal("1")))


def test_default_status_of_a_bought_animal():
    assert svc.default_status_code("MALE", date(2026, 6, 1), DAY) == "CALF"
    assert svc.default_status_code("MALE", date(2025, 6, 1), DAY) == "YOUNG_BULL"
    assert svc.default_status_code("FEMALE", None, DAY) == "HEIFER"


# ----------------------------------------------------------------- on a database


@pytest.fixture()
async def farm(tmp_path):
    async with sqlite_session_factory(tmp_path / "trades.db") as factory:
        statuses = {code: uuid4() for code in CODES}
        async with factory() as session:
            session.add_all(
                AnimalStatusORM(
                    id=sid,
                    tenant_id=None,
                    code=code,
                    translations={"es": {"name": code}},
                    is_system_default=True,
                )
                for code, sid in statuses.items()
            )
            await session.commit()
        yield factory, statuses


def ctx(role=Role.ADMIN):
    return AuthContext(user_id=USER, email="a@x", tenant_id=T, role=role, memberships=[], claims={})


async def _animals(factory, statuses, *tags):
    rows = [make_animal(T, tag, sex="MALE", status_id=statuses["BULL"]) for tag in tags]
    async with SQLAlchemyUnitOfWork(factory) as uow:
        uow.session.add_all(rows)
        await uow.commit()
    return rows


async def _sell(factory, animals, weights, **terms):
    async with SQLAlchemyUnitOfWork(factory) as uow:
        t = await svc.create_sale(
            uow,
            T,
            USER,
            svc.TradeTerms(
                date=DAY, **({"pricing": "PER_KG", "price_per_kg": Decimal("2")} | terms)
            ),
            [
                svc.SaleLine(a.id, Decimal(w) if w else None)
                for a, w in zip(animals, weights, strict=True)
            ],
        )
        await uow.commit()
        return t


async def test_sale_takes_animals_out_and_void_brings_them_back(farm):
    factory, statuses = farm
    a, b = await _animals(factory, statuses, "T-1", "T-2")
    t = await _sell(factory, [a, b], ["400", "350"], transport_cost=Decimal("50"))
    async with SQLAlchemyUnitOfWork(factory) as uow:
        for x in (a, b):
            animal = await uow.animals.get(T, x.id)
            assert animal.disposition_at is not None and animal.status_id == statuses["SOLD"]
        weights = await uow.animal_weights.list(T, animal_ids=[a.id])
        assert [(w.weight_kg, w.notes) for w in weights] == [(Decimal("400.00"), "Peso de venta")]
        detail = await api.get_trade(t.id, context=ctx(), uow=uow)
        assert (detail.heads, detail.kg, detail.gross, detail.net) == (2, 750, 1500, 1450)

    # Its SALE event cannot be voided alone: the money would stay
    async with SQLAlchemyUnitOfWork(factory) as uow:
        lines = await uow.livestock_trades.list_lines(T, trade_ids=[t.id])
        with pytest.raises(ValidationError):
            await void_event.execute(
                uow,
                T,
                Role.ADMIN,
                USER,
                void_event.VoidEventInput(a.id, lines[0].event_id, "error"),
            )

    async with SQLAlchemyUnitOfWork(factory) as uow:
        res = await api.void_trade(t.id, api.TradeVoid(reason="error"), context=ctx(), uow=uow)
        assert sorted(res.reactivated) == sorted([a.id, b.id])
    async with SQLAlchemyUnitOfWork(factory) as uow:
        animal = await uow.animals.get(T, a.id)
        assert animal.disposition_at is None and animal.status_id == statuses["BULL"]
        assert await uow.animal_weights.list(T, animal_ids=[a.id]) == []
        listed = await api.list_trades(
            date_from=None,
            date_to=None,
            kind=None,
            include_voided=False,
            format=None,
            context=ctx(),
            uow=uow,
        )
        assert listed.items == [] and listed.summary.sold_heads == 0


async def test_backdated_sale_can_still_be_voided(farm):
    """Sold on the 10th but recorded after a later event: the trade still voids."""
    from src.domain.models.animal_event import AnimalEvent

    factory, statuses = farm
    (a,) = await _animals(factory, statuses, "T-9")
    async with SQLAlchemyUnitOfWork(factory) as uow:
        await uow.animal_events.add(
            AnimalEvent.create(T, a.id, "CASTRATION", datetime(2026, 12, 12, 12, tzinfo=UTC))
        )
        await uow.commit()
    t = await _sell(factory, [a], ["400"])
    async with SQLAlchemyUnitOfWork(factory) as uow:
        res = await api.void_trade(t.id, api.TradeVoid(reason="error"), context=ctx(), uow=uow)
        assert res.reactivated == [a.id]
    async with SQLAlchemyUnitOfWork(factory) as uow:
        animal = await uow.animals.get(T, a.id)
        assert animal.disposition_at is None and animal.status_id == statuses["BULL"]


async def test_trade_weight_changes_only_in_the_trade(farm):
    from src.interfaces.http.routers import weights as wapi
    from src.interfaces.http.schemas.weights import WeightUpdate

    factory, statuses = farm
    (a,) = await _animals(factory, statuses, "T-8")
    await _sell(factory, [a], ["450"])
    async with SQLAlchemyUnitOfWork(factory) as uow:
        (w,) = await uow.animal_weights.list(T, animal_ids=[a.id])
        # Sending the same values back (a notes edit) is fine
        same = WeightUpdate(date=w.date, weight_kg=Decimal("450"), notes="báscula")
        await wapi.update_animal_weight(a.id, w.id, same, context=ctx(), uow=uow)
    async with SQLAlchemyUnitOfWork(factory) as uow:
        with pytest.raises(ValidationError):
            await wapi.update_animal_weight(
                a.id, w.id, WeightUpdate(weight_kg=Decimal("480")), context=ctx(), uow=uow
            )
        with pytest.raises(ValidationError):
            await wapi.delete_animal_weight(a.id, w.id, context=ctx(), uow=uow)


async def test_sale_refuses_disposed_animals_and_meat_withdrawal(farm):
    factory, statuses = farm
    (a,) = await _animals(factory, statuses, "T-9")
    async with SQLAlchemyUnitOfWork(factory) as uow:
        await uow.health_records.add(
            HealthRecord.create(
                T,
                a.id,
                "TREATMENT",
                datetime(2026, 12, 5, 15, tzinfo=UTC),
                medication="Oxitetraciclina",
                meat_withdrawal_days=28,
            )
        )
        await uow.commit()
    with pytest.raises(ValidationError) as exc:
        await _sell(factory, [a], ["300"])
    assert exc.value.details["reason"] == "meat_withdrawal"
    async with SQLAlchemyUnitOfWork(factory) as uow:
        t = await svc.create_sale(
            uow,
            T,
            USER,
            svc.TradeTerms(date=DAY, pricing="PER_HEAD", price_per_head=Decimal("700")),
            [svc.SaleLine(a.id)],
            accept_withdrawal=True,
        )
        await uow.commit()
    with pytest.raises(ValidationError):
        await _sell(factory, [a], ["300"])
    assert t.kind == "SALE"


async def test_purchase_creates_animals_and_void_removes_untouched_ones(farm):
    factory, statuses = farm
    async with SQLAlchemyUnitOfWork(factory) as uow:
        supplier = await uow.buyers.add(Buyer.create(tenant_id=T, name="Don Pepe", roles=["MILK"]))
        await uow.commit()
    async with SQLAlchemyUnitOfWork(factory) as uow:
        t = await svc.create_purchase(
            uow,
            T,
            USER,
            svc.TradeTerms(
                date=DAY, pricing="TOTAL", total_amount=Decimal("900"), contact_id=supplier.id
            ),
            [
                svc.PurchaseLine(
                    tag="C-1", sex="MALE", birth_date=date(2026, 5, 1), weight_kg=Decimal("180")
                ),
                svc.PurchaseLine(tag="C-2", sex="FEMALE", weight_kg=Decimal("120")),
            ],
        )
        await uow.commit()
    async with SQLAlchemyUnitOfWork(factory) as uow:
        detail = await api.get_trade(t.id, context=ctx(), uow=uow)
        assert [(x.tag, x.gross) for x in detail.animals] == [("C-1", 540), ("C-2", 360)]
        assert detail.contact_name == "Don Pepe"
        # The milk buyer picked as supplier became a supplier too
        assert (await uow.buyers.get(T, supplier.id)).roles == ["MILK", "SUPPLIER"]
        c1 = next(x for x in detail.animals if x.tag == "C-1")
        c2 = next(x for x in detail.animals if x.tag == "C-2")
        assert (await uow.animals.get(T, c1.animal_id)).status_id == statuses["CALF"]
        assert (await uow.animals.get(T, c2.animal_id)).status_id == statuses["HEIFER"]
        # C-2 gets a second weighing: it has records now, so it stays
        from src.domain.models.animal_weight import AnimalWeight

        await uow.animal_weights.add(AnimalWeight.create(T, c2.animal_id, DAY, Decimal("125")))
        await uow.commit()
    async with SQLAlchemyUnitOfWork(factory) as uow:
        res = await api.void_trade(t.id, api.TradeVoid(reason="no llegó"), context=ctx(), uow=uow)
        assert res.removed == [c1.animal_id] and res.kept == [c2.animal_id]
    async with SQLAlchemyUnitOfWork(factory) as uow:
        assert await uow.animals.get(T, c1.animal_id) is None
        assert await uow.animals.get(T, c2.animal_id) is not None


async def test_remove_one_animal_and_change_the_date(farm):
    factory, statuses = farm
    a, b = await _animals(factory, statuses, "R-1", "R-2")
    t = await _sell(factory, [a, b], ["400", "300"])
    async with SQLAlchemyUnitOfWork(factory) as uow:
        res = await api.remove_animal(
            t.id, b.id, api.TradeVoid(reason="no se vendió"), context=ctx(), uow=uow
        )
        assert res.reactivated == [b.id] and res.trade.heads == 1
    async with SQLAlchemyUnitOfWork(factory) as uow:
        assert (await uow.animals.get(T, b.id)).disposition_at is None
        with pytest.raises(ValidationError):
            await svc.remove_animal(uow, T, USER, t.id, a.id, "x")
    async with SQLAlchemyUnitOfWork(factory) as uow:
        await svc.update_terms(
            uow,
            T,
            t.id,
            svc.TradeTerms(date=date(2026, 12, 1), pricing="PER_KG", price_per_kg=Decimal("2.5")),
        )
        await uow.commit()
    async with SQLAlchemyUnitOfWork(factory) as uow:
        animal = await uow.animals.get(T, a.id)
        assert animal.disposition_at.date() == date(2026, 12, 1)
        w = await uow.animal_weights.list(T, animal_ids=[a.id])
        assert w[0].date == date(2026, 12, 1)
        detail = await api.get_trade(t.id, context=ctx(), uow=uow)
        assert detail.gross == 1000


async def test_margin_counts_trades_and_sales_recorded_one_by_one(farm):
    factory, statuses = farm
    a, b, c = await _animals(factory, statuses, "M-1", "M-2", "M-3")
    await _sell(factory, [a], ["500"], commission_cost=Decimal("40"))
    # An old-style sale: just the event with a price
    async with SQLAlchemyUnitOfWork(factory) as uow:
        now = datetime(2026, 12, 3, 17, tzinfo=UTC)
        uow.session.add(
            AnimalEventORM(
                id=uuid4(),
                tenant_id=T,
                animal_id=b.id,
                type="SALE",
                occurred_at=now,
                data={"price": 650, "buyer": "Vecino"},
                created_at=now,
                updated_at=now,
                version=1,
            )
        )
        await uow.commit()
    async with SQLAlchemyUnitOfWork(factory) as uow:
        t = await svc.create_purchase(
            uow,
            T,
            USER,
            svc.TradeTerms(date=DAY, pricing="PER_HEAD", price_per_head=Decimal("300")),
            [svc.PurchaseLine(animal_id=c.id)],
        )
        await uow.commit()
        data = await load_margin(uow, T, date(2026, 12, 1), date(2026, 12, 31))
    tot = data["totals"]
    assert tot["livestock_sales"] == 960 + 650
    assert tot["livestock_purchases"] == 300
    assert tot["margin"] == 960 + 650 - 300
    async with SQLAlchemyUnitOfWork(factory) as uow:
        listed = await api.list_trades(
            date_from=date(2026, 12, 1),
            date_to=date(2026, 12, 31),
            kind=None,
            include_voided=False,
            format=None,
            context=ctx(),
            uow=uow,
        )
        assert [x.tag for x in listed.legacy_sales] == ["M-2"]
        assert listed.summary.sales_net == 960 and listed.summary.bought_heads == 1
        # Group the old sale into a trade: it leaves the legacy list, the margin is the same
        legacy_id = listed.legacy_sales[0].event_id
        await svc.trade_from_sale_events(
            uow,
            T,
            USER,
            svc.TradeTerms(date=date(2026, 12, 3), pricing="PER_HEAD", price_per_head=Decimal("1")),
            [legacy_id],
        )
        await uow.commit()
        data = await load_margin(uow, T, date(2026, 12, 1), date(2026, 12, 31))
        assert data["totals"]["livestock_sales"] == 960 + 650
        listed = await api.list_trades(
            date_from=None,
            date_to=None,
            kind=None,
            include_voided=False,
            format=None,
            context=ctx(),
            uow=uow,
        )
        assert listed.legacy_sales == []
    assert t.kind == "PURCHASE"


async def test_contacts_filtered_by_role(farm):
    factory, _ = farm
    async with SQLAlchemyUnitOfWork(factory) as uow:
        await uow.buyers.add(Buyer.create(tenant_id=T, name="Lechera"))
        await uow.buyers.add(Buyer.create(tenant_id=T, name="Feria", roles=["LIVESTOCK"]))
        await uow.commit()
        assert [b.name for b in await uow.buyers.list(T, role="MILK")] == ["Lechera"]
        assert [b.name for b in await uow.buyers.list(T, role="LIVESTOCK")] == ["Feria"]
        assert len(await uow.buyers.list(T)) == 2


async def test_worker_cannot_see_trades(farm):
    factory, _ = farm
    from src.application.errors import PermissionDenied

    async with SQLAlchemyUnitOfWork(factory) as uow:
        with pytest.raises(PermissionDenied):
            await api.list_trades(
                date_from=None,
                date_to=None,
                kind=None,
                include_voided=False,
                format=None,
                context=ctx(Role.WORKER),
                uow=uow,
            )


async def test_purchase_into_a_lot_keeps_its_name(farm):
    from src.domain.models.lot import Lot

    factory, statuses = farm
    async with SQLAlchemyUnitOfWork(factory) as uow:
        lot = await uow.lots.add(Lot.create(T, "Engorde"))
        closed = await uow.lots.add(Lot.create(T, "Viejo", active=False))
        await uow.commit()
    async with SQLAlchemyUnitOfWork(factory) as uow:
        t = await svc.create_purchase(
            uow,
            T,
            USER,
            svc.TradeTerms(date=DAY, pricing="PER_HEAD", price_per_head=Decimal("500")),
            [svc.PurchaseLine(tag="L-1", sex="MALE", lot_id=lot.id)],
        )
        await uow.commit()
    async with SQLAlchemyUnitOfWork(factory) as uow:
        (line,) = await uow.livestock_trades.list_lines(T, trade_ids=[t.id])
        animal = await uow.animals.get(T, line.animal_id)
        assert (animal.lot, animal.current_lot_id) == ("Engorde", lot.id)
        with pytest.raises(ValidationError):
            await svc.create_purchase(
                uow,
                T,
                USER,
                svc.TradeTerms(date=DAY, pricing="PER_HEAD", price_per_head=Decimal("500")),
                [svc.PurchaseLine(tag="L-2", sex="MALE", lot_id=closed.id)],
            )
