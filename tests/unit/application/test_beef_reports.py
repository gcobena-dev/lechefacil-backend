"""Reporte de hato y de carne: movements, mortality, herd value and results."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest

from src.application.errors import PermissionDenied
from src.application.services import livestock_trades as trades
from src.application.services.beef import price_for, profitability, value_herd
from src.application.services.herd_report import build_herd_report
from src.application.use_cases.animals import register_event
from src.domain.models.animal_event import AnimalEventType
from src.domain.models.animal_weight import AnimalWeight
from src.domain.models.livestock_price import LivestockPrice
from src.domain.value_objects.role import Role
from src.infrastructure.auth.context import AuthContext
from src.infrastructure.db.orm.animal_status import AnimalStatusORM
from src.infrastructure.db.session import SQLAlchemyUnitOfWork
from src.interfaces.http.routers import livestock_prices as prices_api
from src.interfaces.http.routers import reports as reports_api
from tests.unit.db_helpers import make_animal, sqlite_session_factory

T = uuid4()
USER = uuid4()
CODES = ["LACTATING", "DRY", "HEIFER", "CALF", "BULL", "SOLD", "DEAD", "CULLED"]


def ctx(role=Role.ADMIN):
    return AuthContext(user_id=USER, email="a@x", tenant_id=T, role=role, memberships=[], claims={})


def test_price_for_picks_category_then_general_by_date():
    general = LivestockPrice.create(T, date(2026, 1, 1), price_per_kg=Decimal("2"))
    novillo_old = LivestockPrice.create(
        T, date(2026, 1, 1), category="NOVILLO", price_per_kg=Decimal("2.1")
    )
    novillo_new = LivestockPrice.create(
        T, date(2026, 6, 1), category="NOVILLO", price_per_kg=Decimal("2.3")
    )
    prices = [novillo_new, novillo_old, general]  # newest first
    assert price_for(prices, "NOVILLO", date(2026, 7, 1)) is novillo_new
    assert price_for(prices, "NOVILLO", date(2026, 3, 1)) is novillo_old
    assert price_for(prices, "VACA", date(2026, 7, 1)) is general
    assert price_for(prices, "VACA", date(2025, 7, 1)) is None


@pytest.fixture()
async def farm(tmp_path):
    async with sqlite_session_factory(tmp_path / "beef.db") as factory:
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


async def test_herd_report_and_beef_results(farm):
    factory, statuses = farm
    old_bull = make_animal(
        T,
        "B-1",
        sex="MALE",
        status_id=statuses["BULL"],
        birth_date=date(2024, 1, 10),
        lot="Engorde",
    )
    calf = make_animal(
        T, "C-1", sex="FEMALE", status_id=statuses["CALF"], birth_date=date(2026, 3, 5)
    )
    weak = make_animal(
        T, "C-2", sex="MALE", status_id=statuses["CALF"], birth_date=date(2026, 4, 2)
    )
    async with SQLAlchemyUnitOfWork(factory) as uow:
        # An old record: sold status but no date for it
        legacy = make_animal(T, "S-0", sex="FEMALE", status_id=statuses["SOLD"])
        uow.session.add_all([old_bull, calf, weak, legacy])
        await uow.commit()

    # Bought in February with 250 kg at $2/kg; sold in November with 430 kg at $2.20/kg
    async with SQLAlchemyUnitOfWork(factory) as uow:
        bought = await trades.create_purchase(
            uow,
            T,
            USER,
            trades.TradeTerms(
                date=date(2026, 2, 10),
                pricing="PER_KG",
                price_per_kg=Decimal("2"),
                transport_cost=Decimal("20"),
            ),
            [trades.PurchaseLine(tag="N-1", sex="MALE", weight_kg=Decimal("250"))],
        )
        await uow.commit()
    async with SQLAlchemyUnitOfWork(factory) as uow:
        n1 = (await uow.livestock_trades.list_lines(T, trade_ids=[bought.id]))[0].animal_id
        await trades.create_sale(
            uow,
            T,
            USER,
            trades.TradeTerms(
                date=date(2026, 11, 10), pricing="PER_KG", price_per_kg=Decimal("2.2")
            ),
            [trades.SaleLine(n1, Decimal("430"))],
        )
        await uow.commit()
    # The weak calf dies in May
    async with SQLAlchemyUnitOfWork(factory) as uow:
        await register_event.execute(
            uow,
            T,
            Role.ADMIN,
            USER,
            register_event.RegisterEventInput(
                animal_id=weak.id,
                type=AnimalEventType.DEATH,
                occurred_at=datetime(2026, 5, 3, 17, tzinfo=UTC),
                data={"cause": "Diarrea"},
            ),
        )
    async with SQLAlchemyUnitOfWork(factory) as uow:
        await uow.animal_weights.add(
            AnimalWeight.create(T, old_bull.id, date(2026, 12, 1), Decimal("600"))
        )
        await uow.commit()

    async with SQLAlchemyUnitOfWork(factory) as uow:
        r = await build_herd_report(uow, T, date(2026, 1, 1), date(2026, 12, 31))
        assert (r.stock_start, r.stock_end) == (1, 2)  # B-1 · B-1 and C-1
        assert (r.totals.births, r.totals.purchases, r.totals.sales, r.totals.deaths) == (
            2,
            1,
            1,
            1,
        )
        months = {m.month: m for m in r.months}
        assert months["2026-02"].purchases == 1 and months["2026-02"].stock_end == 2
        assert months["2026-05"].deaths == 1 and months["2026-11"].sales == 1
        assert r.calf_deaths == 1 and r.death_causes == [("Diarrea", 1)]
        assert r.undated_exits == 1
        cats = {c.category: c for c in r.by_category}
        assert cats["TORO"].avg_kg == 600 and cats["VACONA"].heads == 1  # 9 months

        prof = await profitability(uow, T, date(2026, 1, 1), date(2026, 12, 31))
        (a,) = prof.animals
        assert (a.sale_net, a.purchase_cost, a.result) == (
            Decimal("946.00"),
            Decimal("520.00"),
            Decimal("426.00"),
        )
        assert a.kg_gained == Decimal("180") and a.days == 273
        assert prof.avg_sale_per_kg == Decimal("2.20") and prof.avg_purchase_per_kg == Decimal(
            "2.00"
        )
        assert prof.bought_heads == 1 and prof.purchase_cost == Decimal("520.00")

        # Herd value: without prices, the farm's own sales give $2.20/kg
        val = await value_herd(uow, T, date(2026, 12, 11))
        toro = next(x for x in val.rows if x.category == "TORO")
        assert (toro.source, toro.value) == ("sales", Decimal("1320.00"))
        assert val.unvalued == 1  # the calf: no weight, no price per head

    async with SQLAlchemyUnitOfWork(factory) as uow:
        await prices_api.create_price(
            prices_api.PriceIn(
                date=date(2026, 12, 1), category="VACONA", price_per_head=Decimal("300")
            ),
            context=ctx(),
            uow=uow,
        )
        with pytest.raises(PermissionDenied):
            await prices_api.list_prices(context=ctx(Role.WORKER), uow=uow)
    async with SQLAlchemyUnitOfWork(factory) as uow:
        data = await reports_api.get_beef_report(
            date(2026, 1, 1), date(2026, 12, 31), format="json", context=ctx(), uow=uow
        )
        assert data["valuation"]["unvalued"] == 0
        assert data["valuation"]["value"] == Decimal("1620.00")
        herd = await reports_api.get_herd_report(
            date(2026, 1, 1), date(2026, 12, 31), format="xlsx", context=ctx(Role.WORKER), uow=uow
        )
        assert herd.media_type.endswith("sheet")
        with pytest.raises(PermissionDenied):
            await reports_api.get_beef_report(
                date(2026, 1, 1),
                date(2026, 12, 31),
                format="json",
                context=ctx(Role.WORKER),
                uow=uow,
            )


def test_weight_on_carries_a_growing_animal_forward():
    from types import SimpleNamespace

    from src.application.services.beef import weight_on
    from src.application.services.weights import weight_stats

    def w(day, kg):
        return SimpleNamespace(
            date=day, weight_kg=Decimal(kg), created_at=datetime(2026, 1, 1, tzinfo=UTC)
        )

    st = weight_stats([w(date(2026, 10, 1), "300"), w(date(2026, 11, 1), "331")])  # 1 kg/día
    assert weight_on(st, "TORETE", date(2026, 12, 1)) == (Decimal("361.0"), True)
    assert weight_on(st, "VACA", date(2026, 12, 1)) == (Decimal("331"), False)
    # Too old a weighing: the last weight as it is
    assert weight_on(st, "TORETE", date(2027, 6, 1)) == (Decimal("331"), False)
    assert weight_on(None, "TORETE", date(2026, 12, 1)) == (None, False)


async def test_lots_grazing_and_sales_by_month(farm, monkeypatch):
    from src.domain.models.farm_cost import FarmCost
    from src.domain.models.grazing import GrazingContract, GrazingStay
    from src.domain.models.lot import Lot
    from src.domain.models.tenant_config import TenantConfig

    factory, statuses = farm
    async with SQLAlchemyUnitOfWork(factory) as uow:
        lot = await uow.lots.add(Lot.create(T, "Engorde"))
        # Lots only count animals raised for meat: a mixed farm (males CARNE)
        await uow.tenant_config.upsert(TenantConfig(tenant_id=T, beef_enabled=True))
        born = make_animal(
            T,
            "B-2",
            sex="MALE",
            status_id=statuses["BULL"],
            birth_date=date(2025, 6, 1),
            current_lot_id=lot.id,
            lot="Engorde",
        )
        uow.session.add(born)
        await uow.commit()
    async with SQLAlchemyUnitOfWork(factory) as uow:
        bought = await trades.create_purchase(
            uow,
            T,
            USER,
            trades.TradeTerms(date=date(2026, 1, 1), pricing="PER_KG", price_per_kg=Decimal("2")),
            [trades.PurchaseLine(tag="N-9", sex="MALE", weight_kg=Decimal("200"), lot_id=lot.id)],
        )
        await uow.commit()
    async with SQLAlchemyUnitOfWork(factory) as uow:
        n9 = (await uow.livestock_trades.list_lines(T, trade_ids=[bought.id]))[0].animal_id
        contract = await uow.grazing.add_contract(
            GrazingContract.create(
                T, "PER_HEAD", "Potrero", date(2026, 1, 1), rate_per_head=Decimal("10")
            )
        )
        await uow.grazing.add_stays(
            [GrazingStay.create(T, contract.id, n9, date(2026, 1, 1), end_date=date(2026, 8, 31))]
        )
        await uow.farm_costs.add(
            FarmCost.create(T, date(2026, 3, 1), "OTHER", Decimal("50"), lot_id=lot.id)
        )
        for aid, day, kg in [
            (n9, date(2026, 6, 1), "300"),
            (born.id, date(2026, 1, 1), "150"),
            (born.id, date(2026, 12, 1), "330"),
        ]:
            await uow.animal_weights.add(AnimalWeight.create(T, aid, day, Decimal(kg)))
        await uow.commit()
    async with SQLAlchemyUnitOfWork(factory) as uow:
        await trades.create_sale(
            uow,
            T,
            USER,
            trades.TradeTerms(
                date=date(2026, 9, 1),
                pricing="PER_KG",
                price_per_kg=Decimal("2.5"),
                channel="MATADERO",
            ),
            [trades.SaleLine(n9, Decimal("380"))],
        )
        await uow.commit()

    async with SQLAlchemyUnitOfWork(factory) as uow:
        prof = await profitability(uow, T, date(2026, 1, 1), date(2026, 12, 31))
        (a,) = prof.animals
        # 950 sale - 400 purchase - 8 months of pasture at $10
        assert (a.sale_net, a.purchase_cost, a.grazing_cost, a.result) == (
            Decimal("950.00"),
            Decimal("400.00"),
            Decimal("80.00"),
            Decimal("470.00"),
        )
        assert a.lot == "Engorde" and prof.grazing_cost == Decimal("80.00")
        (engorde,) = [x for x in prof.lots if x.lot == "Engorde"]
        # 180 kg each (380-200 and 330-150), over 243 + 334 days
        assert (engorde.heads, engorde.sold_heads, engorde.weighed_heads) == (2, 1, 2)
        assert engorde.kg_produced == Decimal("360")
        assert engorde.adg_kg_day == round(360 / 577, 3)
        assert engorde.costs == Decimal("130.00")  # pasture 80 + the lot's cost 50
        assert engorde.cost_per_kg == Decimal("0.36")
        assert engorde.result == Decimal("420.00")  # 950 - 400 - 130
        assert engorde.heads_now == 1 and engorde.value_now is not None  # B-2, still there
        (sold,) = prof.sales_by_month
        assert (sold.month, sold.channel, sold.heads, sold.kg, sold.net, sold.avg_per_kg) == (
            "2026-09",
            "MATADERO",
            1,
            Decimal("380"),
            Decimal("950.00"),
            Decimal("2.50"),
        )
        data = await reports_api.get_beef_report(
            date(2026, 1, 1), date(2026, 12, 31), format="xlsx", context=ctx(), uow=uow
        )
        assert data.media_type.endswith("sheet")

    # The animal's Negocio tab: result with its pasture, and today's value
    from src.interfaces.http.routers import livestock_trades as trades_api

    monkeypatch.setattr(trades_api, "local_today", lambda: date(2026, 12, 13))
    async with SQLAlchemyUnitOfWork(factory) as uow:
        sold = await trades_api.animal_trades(n9, context=ctx(), uow=uow)
        assert (sold.result, sold.grazing_cost, sold.estimated_value) == (470.0, 80.0, None)
        kept = await trades_api.animal_trades(born.id, context=ctx(), uow=uow)
        v = kept.estimated_value
        # 330 kg on 1/12 + 12 days at 539 g/day, at the $2.50/kg of the farm's sales
        assert (v.category, v.projected, v.source, v.price_per_kg) == ("TORETE", True, "sales", 2.5)
        assert v.kg == 336.5 and v.value == 841.25
        assert kept.result is None and kept.grazing_cost is None


async def test_herd_report_counts_category_changes(farm):
    factory, statuses = farm
    async with SQLAlchemyUnitOfWork(factory) as uow:
        uow.session.add_all(
            [
                # Turns 24 months in January: torete -> toro
                make_animal(
                    T, "T-1", sex="MALE", status_id=statuses["BULL"], birth_date=date(2024, 1, 10)
                ),
                # Turns 8 months in November: ternera -> vacona
                make_animal(T, "C-9", status_id=statuses["CALF"], birth_date=date(2026, 3, 5)),
            ]
        )
        await uow.commit()
    async with SQLAlchemyUnitOfWork(factory) as uow:
        r = await build_herd_report(uow, T, date(2026, 1, 1), date(2026, 12, 31))
    months = {m.month: m.category_changes for m in r.months}
    assert months["2026-01"] == 1 and months["2026-11"] == 1
    assert r.totals.category_changes == 2


def test_lot_start_weight_is_interpolated_at_the_range_start():
    from types import SimpleNamespace as W

    from src.application.services.beef import _start_weight

    ws = [W(date=date(2026, 1, 1), weight_kg=200), W(date=date(2026, 6, 30), weight_kg=330)]
    # Range from 1 Jun: not the 130 kg gained since January over 29 days
    day, kg = _start_weight(ws, date(2026, 6, 1))
    assert day == date(2026, 6, 1) and Decimal("305") < kg < Decimal("310")
    # Only an earlier weighing: its own date, so kg and days match
    assert _start_weight(ws[:1], date(2026, 6, 1)) == (date(2026, 1, 1), Decimal("200"))
    # First weighed inside the range
    assert _start_weight(ws[1:], date(2026, 6, 1)) == (date(2026, 6, 30), Decimal("330"))
