"""Crecimiento: categoría, proyección al peso de venta, destete, pesaje masivo,
perfil de la finca y las secciones de Hoy."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest

from src.application.errors import PermissionDenied, ValidationError
from src.application.services import growth as svc
from src.application.services.today import build_today
from src.application.services.weights import weight_stats
from src.application.use_cases.animals import register_event, void_event
from src.domain.models.animal_event import AnimalEventType
from src.domain.models.animal_weight import AnimalWeight
from src.domain.models.tenant_config import TenantConfig
from src.domain.value_objects.role import Role
from src.infrastructure.auth.context import AuthContext
from src.infrastructure.db.orm.animal_status import AnimalStatusORM
from src.infrastructure.db.session import SQLAlchemyUnitOfWork
from src.interfaces.http.routers import settings as settings_api
from src.interfaces.http.routers import weights as weights_api
from src.interfaces.http.schemas.weights import (
    BulkWeightCreate,
    BulkWeightItem,
    FarmProfileUpdate,
)
from tests.unit.db_helpers import make_animal, sqlite_session_factory

T = uuid4()
USER = uuid4()
DAY = date(2026, 12, 10)


def w(day, kg):
    return SimpleNamespace(
        date=day, weight_kg=Decimal(kg), created_at=datetime(2026, 1, 1, tzinfo=UTC)
    )


# ----------------------------------------------------------------- pure


def test_live_category():
    cat = svc.live_category
    assert cat("MALE", date(2026, 6, 1), DAY) == "TERNERO"
    assert cat("FEMALE", date(2026, 6, 1), DAY) == "TERNERA"
    assert cat("FEMALE", date(2025, 1, 1), DAY) == "VACONA"
    assert cat("FEMALE", date(2025, 1, 1), DAY, calved=True) == "VACA"
    assert cat("FEMALE", None, DAY, calved=True) == "VACA"
    assert cat("MALE", date(2025, 6, 1), DAY) == "TORETE"
    assert cat("MALE", date(2025, 6, 1), DAY, castrated=True) == "NOVILLO"
    assert cat("MALE", date(2024, 6, 1), DAY) == "TORO"
    assert cat(None, date(2025, 6, 1), DAY) is None
    assert cat("MALE", None, DAY) is None


def test_projection_to_sale_weight_and_not_gaining():
    st = weight_stats([w(date(2026, 10, 1), "300"), w(date(2026, 11, 10), "340")])  # 1 kg/día
    p = svc.project(st, "TORETE", DAY, 400, 0.3)
    assert (p.days_to_target, p.projected_date, p.ready_for_sale, p.not_gaining) == (
        60,
        date(2027, 1, 9),
        False,
        False,
    )
    assert svc.project(st, "TORETE", DAY, 330, 0.3).ready_for_sale
    # Cows and bulls are not "growing": no projection, no alert
    assert svc.project(st, "VACA", DAY, 330, 0.3) == svc.Projection(None, None, False, False)
    slow = weight_stats([w(date(2026, 11, 1), "300"), w(date(2026, 12, 1), "303")])
    p = svc.project(slow, "NOVILLO", DAY, None, 0.3)
    assert p.not_gaining and p.days_to_target is None
    # An old weighing is not an alert any more
    old = weight_stats([w(date(2026, 1, 1), "300"), w(date(2026, 2, 1), "301")])
    assert not svc.project(old, "NOVILLO", DAY, None, 0.3).not_gaining


def test_weaning_adjusted_to_205_days():
    animal = SimpleNamespace(birth_date=date(2026, 3, 1))
    event = SimpleNamespace(
        occurred_at=datetime(2026, 9, 27, 17, tzinfo=UTC), data={"weight_kg": "215"}
    )
    info = svc.weaning_info(event, animal, [])
    assert info.age_days == 210 and info.birth_weight_estimated
    assert info.adjusted_205_kg == round(35 + (215 - 35) / 210 * 205, 1)
    info = svc.weaning_info(event, animal, [w(date(2026, 3, 2), "40")])
    assert info.birth_weight_kg == 40 and not info.birth_weight_estimated
    # Too young: no adjusted weight
    young = SimpleNamespace(
        occurred_at=datetime(2026, 5, 1, 17, tzinfo=UTC), data={"weight_kg": "90"}
    )
    assert svc.weaning_info(young, animal, []).adjusted_205_kg is None
    assert (
        svc.weaning_info(SimpleNamespace(occurred_at=event.occurred_at, data={}), animal, [])
        is None
    )


def test_slow_or_far_projection_is_not_shown():
    slow = weight_stats([w(date(2026, 11, 1), "300"), w(date(2026, 12, 1), "303")])
    p = svc.project(slow, "VACONA", DAY, 420, 0.3)
    assert p.not_gaining and p.projected_date is None
    far = weight_stats([w(date(2026, 11, 1), "100"), w(date(2026, 12, 1), "112")])  # 0.4 kg/día
    assert svc.project(far, "TORETE", DAY, 420, 0.3).projected_date is None  # 800 días


def test_purpose_of_an_animal():
    mixed = svc.FarmProfile(beef_enabled=True)
    male, female = SimpleNamespace(sex="MALE"), SimpleNamespace(sex="FEMALE")
    assert (mixed.purpose_of(male), mixed.purpose_of(female)) == ("CARNE", "LECHE")
    assert mixed.purpose_of(SimpleNamespace(sex="FEMALE", purpose="DOBLE")) == "DOBLE"
    assert svc.FarmProfile().purpose_of(male) == "LECHE"
    assert svc.FarmProfile(milk_enabled=False, beef_enabled=True).purpose_of(female) == "CARNE"


def test_default_purpose():
    assert svc.FarmProfile().default_purpose() == "LECHE"
    assert svc.FarmProfile(milk_enabled=False, beef_enabled=True).default_purpose() == "CARNE"
    assert svc.FarmProfile(beef_enabled=True).default_purpose() is None


# ----------------------------------------------------------------- on a database


@pytest.fixture()
async def farm(tmp_path):
    async with sqlite_session_factory(tmp_path / "growth.db") as factory:
        statuses = {c: uuid4() for c in ("CALF", "BULL", "HEIFER", "SOLD")}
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


async def test_farm_profile_needs_milk_or_beef(farm):
    factory, _ = farm
    async with SQLAlchemyUnitOfWork(factory) as uow:
        out = await settings_api.get_farm_profile(context=ctx(), uow=uow)
        assert (out.milk_enabled, out.beef_enabled, out.target_sale_weight_kg) == (
            True,
            False,
            None,
        )
        out = await settings_api.update_farm_profile(
            FarmProfileUpdate(beef_enabled=True, target_sale_weight_kg=Decimal("450")),
            context=ctx(),
            uow=uow,
        )
        assert out.beef_enabled and out.target_sale_weight_kg == 450
        with pytest.raises(ValidationError):
            await settings_api.update_farm_profile(
                FarmProfileUpdate(milk_enabled=False, beef_enabled=False), context=ctx(), uow=uow
            )
        with pytest.raises(PermissionDenied):
            await settings_api.update_farm_profile(
                FarmProfileUpdate(milk_enabled=False), context=ctx(Role.WORKER), uow=uow
            )
        out = await settings_api.update_farm_profile(
            FarmProfileUpdate(target_sale_weight_kg=None), context=ctx(), uow=uow
        )
        assert out.target_sale_weight_kg is None and out.beef_enabled


async def test_weaning_records_weight_and_void_removes_it(farm, monkeypatch):
    factory, statuses = farm
    monkeypatch.setattr(weights_api, "local_today", lambda: DAY)  # categories move with time
    calf = make_animal(
        T, "C-1", sex="MALE", status_id=statuses["CALF"], birth_date=date(2026, 4, 1)
    )
    async with SQLAlchemyUnitOfWork(factory) as uow:
        uow.session.add(calf)
        await uow.commit()
    async with SQLAlchemyUnitOfWork(factory) as uow:
        out = await register_event.execute(
            uow,
            T,
            Role.ADMIN,
            USER,
            register_event.RegisterEventInput(
                animal_id=calf.id,
                type=AnimalEventType.WEANING,
                occurred_at=datetime(2026, 10, 28, 17, tzinfo=UTC),
                data={"weight_kg": "200"},
            ),
        )
    async with SQLAlchemyUnitOfWork(factory) as uow:
        weights = await uow.animal_weights.list(T, animal_ids=[calf.id])
        assert [(x.date, x.weight_kg, x.notes) for x in weights] == [
            (date(2026, 10, 28), Decimal("200.00"), "Peso al destete")
        ]
        res = await weights_api.list_animal_weights(calf.id, context=ctx(), uow=uow)
        assert res.weaning.age_days == 210 and res.weaning.adjusted_205_kg is not None
        assert res.category == "TORETE"  # 8 months on DAY
    async with SQLAlchemyUnitOfWork(factory) as uow:
        await void_event.execute(
            uow,
            T,
            Role.ADMIN,
            USER,
            void_event.VoidEventInput(calf.id, out.event.id, "error"),
        )
    async with SQLAlchemyUnitOfWork(factory) as uow:
        assert await uow.animal_weights.list(T, animal_ids=[calf.id]) == []


async def test_bulk_weighing_growth_list_and_today(farm, monkeypatch):
    factory, statuses = farm
    monkeypatch.setattr(weights_api, "local_today", lambda: DAY)
    a = make_animal(T, "N-1", sex="MALE", status_id=statuses["BULL"], birth_date=date(2025, 8, 1))
    b = make_animal(T, "N-2", sex="MALE", status_id=statuses["BULL"], birth_date=date(2025, 8, 1))
    sold = make_animal(
        T,
        "N-3",
        sex="MALE",
        status_id=statuses["SOLD"],
        birth_date=date(2025, 8, 1),
        disposition_at=datetime(2026, 11, 1, tzinfo=UTC),
    )
    async with SQLAlchemyUnitOfWork(factory) as uow:
        uow.session.add_all([a, b, sold])
        await uow.tenant_config.upsert(
            TenantConfig(tenant_id=T, beef_enabled=True, target_sale_weight_kg=Decimal("420"))
        )
        for x, kg in ((a, "380"), (b, "300")):
            await uow.animal_weights.add(
                AnimalWeight.create(T, x.id, date(2026, 11, 1), Decimal(kg))
            )
        await uow.commit()

    async with SQLAlchemyUnitOfWork(factory) as uow:
        with pytest.raises(ValidationError):
            await weights_api.bulk_weights(
                BulkWeightCreate(
                    date=DAY,
                    items=[
                        BulkWeightItem(animal_id=a.id, weight_kg=Decimal("1")),
                        BulkWeightItem(animal_id=a.id, weight_kg=Decimal("2")),
                    ],
                ),
                context=ctx(),
                uow=uow,
            )
        res = await weights_api.bulk_weights(
            BulkWeightCreate(
                date=DAY,
                method="CINTA",
                items=[
                    BulkWeightItem(animal_id=a.id, weight_kg=Decimal("425")),  # +1.15 kg/día
                    BulkWeightItem(animal_id=b.id, weight_kg=Decimal("298")),  # pierde peso
                ],
            ),
            context=ctx(),
            uow=uow,
        )
        assert res.created == 2 and {i.method for i in res.items} == {"CINTA"}

    async with SQLAlchemyUnitOfWork(factory) as uow:
        growth = await weights_api.herd_growth(context=ctx(), uow=uow)
        by_tag = {i.animal.tag: i for i in growth.items}
        assert set(by_tag) == {"N-1", "N-2"}  # the sold one is out
        assert by_tag["N-1"].animal.category == "TORETE"
        assert by_tag["N-1"].projection.ready_for_sale
        assert by_tag["N-2"].projection.not_gaining
        assert by_tag["N-2"].animal.purpose == "CARNE"  # mixed farm: males for meat
        assert growth.settings.target_sale_weight_kg == 420

        today = await build_today(uow, T, DAY)
        assert [i.tag for i in today.section("ready_for_sale").items] == ["N-1"]
        slow = today.section("not_gaining").items
        assert [i.tag for i in slow] == ["N-2"] and slow[0].severity == "critical"


async def test_list_filters_by_live_category_and_purpose(farm):
    from datetime import timedelta

    from src.application.use_cases.animals import list_animals
    from src.utils.datetime_tz import local_today

    factory, statuses = farm
    today = local_today()
    calf = make_animal(
        T, "L-1", sex="MALE", status_id=statuses["CALF"], birth_date=today - timedelta(days=60)
    )
    torete = make_animal(
        T,
        "L-2",
        sex="MALE",
        status_id=statuses["BULL"],
        birth_date=today - timedelta(days=400),
        purpose="CARNE",
    )
    heifer = make_animal(
        T, "L-3", status_id=statuses["HEIFER"], birth_date=today - timedelta(days=400)
    )
    async with SQLAlchemyUnitOfWork(factory) as uow:
        uow.session.add_all([calf, torete, heifer])
        await uow.commit()

    async def tags(**kw):
        async with SQLAlchemyUnitOfWork(factory) as uow:
            res = await list_animals.execute(uow, T, limit=50, offset=0, **kw)
        return [a.tag for a in res.items], res.total

    assert await tags(categories=["TERNERO", "TORETE"]) == (["L-1", "L-2"], 2)
    # A milk farm: everything is LECHE unless the animal says otherwise
    assert await tags(purposes=["CARNE"]) == (["L-2"], 1)
    assert await tags(purposes=["LECHE"], categories=["VACONA"]) == (["L-3"], 1)
