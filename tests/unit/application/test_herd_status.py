from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

from src.application.services.herd_status import (
    ReproStatus,
    ServiceInfo,
    derive_herd_status,
    load_herd_status,
)
from src.application.use_cases.animals.list_animals import filter_and_sort_by_herd_status
from src.application.use_cases.reproduction.get_pending_pregnancy_checks import (
    execute as pending_checks,
)
from src.domain.models.animal import Animal
from src.domain.models.insemination import Insemination
from src.domain.models.lactation import Lactation
from src.infrastructure.db.session import SQLAlchemyUnitOfWork
from src.utils.datetime_tz import local_today
from tests.unit.db_helpers import make_animal, sqlite_session_factory

TENANT = uuid4()
D = date(2026, 12, 6)


def lac(start: date, end: date | None = None, number: int = 1) -> Lactation:
    lac = Lactation.create(TENANT, uuid4(), number, start)
    if end:
        lac.close(end)
    return lac


def svc(days_ago: int, status: str = "PENDING") -> ServiceInfo:
    return ServiceInfo(
        id=uuid4(), service_date=D - timedelta(days=days_ago), pregnancy_status=status
    )


def derive(**kw):
    kw.setdefault("sex", "FEMALE")
    kw.setdefault("status_code", None)
    return derive_herd_status(animal_id=uuid4(), on_date=D, **kw)


def test_heifer_never_calved_is_novilla_then_servida_then_prenada():
    assert derive(status_code="HEIFER").repro_status == ReproStatus.NOVILLA
    assert derive(status_code="CALF").repro_status == ReproStatus.NOVILLA
    served = derive(status_code="HEIFER", service=svc(10))
    assert served.repro_status == ReproStatus.SERVIDA
    assert served.next_heat_date == D + timedelta(days=11)
    assert served.days_since_service == 10
    pregnant = derive(status_code="HEIFER", service=svc(100, "CONFIRMED"))
    assert pregnant.repro_status == ReproStatus.PRENADA
    assert pregnant.expected_calving_date == D - timedelta(days=100) + timedelta(days=283)
    # Never milked: no dry-off date for a heifer.
    assert pregnant.dry_off_date is None
    # Bred by natural service: pregnant by status, no dates.
    by_status = derive(status_code="PREGNANT_HEIFER")
    assert by_status.repro_status == ReproStatus.PRENADA
    assert by_status.expected_calving_date is None


def test_cow_in_milk_fresca_vacia_servida_prenada():
    fresh = derive(lactations=[lac(D - timedelta(days=21), number=3)])
    assert fresh.repro_status == ReproStatus.FRESCA
    assert fresh.days_in_milk == 21
    assert fresh.lactation_number == 3
    open_cow = derive(lactations=[lac(D - timedelta(days=22))])
    assert open_cow.repro_status == ReproStatus.VACIA
    served = derive(lactations=[lac(D - timedelta(days=80))], service=svc(5))
    assert served.repro_status == ReproStatus.SERVIDA
    # A fresh cow already served is SERVIDA, not FRESCA.
    assert derive(lactations=[lac(D - timedelta(days=15))], service=svc(1)).repro_status == (
        ReproStatus.SERVIDA
    )
    failed = derive(lactations=[lac(D - timedelta(days=90))], service=svc(40, "OPEN"))
    assert failed.repro_status == ReproStatus.VACIA
    pregnant = derive(lactations=[lac(D - timedelta(days=200))], service=svc(100, "CONFIRMED"))
    assert pregnant.repro_status == ReproStatus.PRENADA
    assert pregnant.days_in_milk == 200


def test_service_before_last_calving_is_ignored():
    calved = derive(lactations=[lac(D - timedelta(days=30))], service=svc(300, "CONFIRMED"))
    assert calved.repro_status == ReproStatus.VACIA
    assert calved.last_service_id is None
    assert calved.expected_calving_date is None


def test_dry_cow_is_seca_even_when_pregnant():
    dry = derive(
        lactations=[lac(D - timedelta(days=330), D - timedelta(days=20))],
        service=svc(240, "CONFIRMED"),
    )
    assert dry.repro_status == ReproStatus.SECA
    assert dry.days_in_milk is None
    assert dry.expected_calving_date == D + timedelta(days=43)
    # Dried after D: on D she was still in milk.
    later = derive(lactations=[lac(D - timedelta(days=300), D + timedelta(days=5))])
    assert later.repro_status == ReproStatus.VACIA
    assert later.days_in_milk == 300
    # Status only (no lactation records).
    assert derive(status_code="DRY").repro_status == ReproStatus.SECA
    assert derive(status_code="PREGNANT_DRY").repro_status == ReproStatus.SECA
    assert derive(status_code="LACTATING").repro_status == ReproStatus.VACIA


def test_descarte_and_males():
    assert derive(status_code="SOLD").repro_status == ReproStatus.DESCARTE
    assert derive(status_code="CULLED").repro_status == ReproStatus.DESCARTE
    assert derive(disposition_at=datetime.now(UTC)).repro_status == ReproStatus.DESCARTE
    assert derive(labels=["Descarte"]).repro_status == ReproStatus.DESCARTE
    assert derive(sex="MALE", status_code="BULL").repro_status is None


def test_sex_not_recorded_follows_a_female_only_status():
    assert derive(sex=None, status_code="PREGNANT_HEIFER").repro_status == ReproStatus.PRENADA
    assert derive(sex=None, status_code="HEIFER").repro_status == ReproStatus.NOVILLA
    assert derive(sex=None, status_code="CALF").repro_status is None
    assert derive(sex=None, status_code="BULL").repro_status is None


def test_lactations_after_the_date_are_ignored():
    future = derive(lactations=[lac(D + timedelta(days=3))], status_code="PREGNANT_HEIFER")
    assert future.repro_status == ReproStatus.PRENADA
    assert future.lactation_number is None


def _animal(tag: str) -> Animal:
    return Animal.create(TENANT, tag, sex="FEMALE")


def test_filter_and_sort_by_days_in_milk():
    a, b, c = _animal("1"), _animal("2"), _animal("3")
    status = {
        a.id: derive_herd_status(
            animal_id=a.id,
            on_date=D,
            sex="FEMALE",
            status_code=None,
            lactations=[lac(D - timedelta(days=100))],
        ),
        b.id: derive_herd_status(
            animal_id=b.id,
            on_date=D,
            sex="FEMALE",
            status_code=None,
            lactations=[lac(D - timedelta(days=10))],
        ),
        c.id: derive_herd_status(animal_id=c.id, on_date=D, sex="FEMALE", status_code="HEIFER"),
    }
    out = filter_and_sort_by_herd_status(
        [a, b, c], status, repro_statuses=None, sort_by="days_in_milk", sort_dir="desc"
    )
    assert [x.tag for x in out] == ["1", "2", "3"]
    out = filter_and_sort_by_herd_status(
        [a, b, c], status, repro_statuses=None, sort_by="days_in_milk", sort_dir="asc"
    )
    assert [x.tag for x in out] == ["2", "1", "3"]
    out = filter_and_sort_by_herd_status(
        [a, b, c], status, repro_statuses=["vacia", "NOVILLA"], sort_by=None, sort_dir=None
    )
    assert [x.tag for x in out] == ["1", "3"]


def _at(days_ago: int) -> datetime:
    day = local_today() - timedelta(days=days_ago)
    return datetime(day.year, day.month, day.day, 15, tzinfo=UTC)


async def test_batch_loader_and_overdue_pending_checks(tmp_path):
    async with sqlite_session_factory(tmp_path / "herd.db") as factory:
        async with SQLAlchemyUnitOfWork(factory) as uow:
            overdue = make_animal(TENANT, "V-1")
            reserved = make_animal(TENANT, "V-2")
            calved = make_animal(TENANT, "V-3")
            young = make_animal(TENANT, "V-4")
            uow.session.add_all([overdue, reserved, calved, young])
            await uow.session.flush()
            ins = []
            for animal, days in [
                (overdue, 70),  # overdue: still listed
                (reserved, 60),  # superseded by a newer service
                (reserved, 10),
                (calved, 80),  # superseded by a calving
                (young, 20),  # too young
            ]:
                i = Insemination.create(
                    tenant_id=TENANT, animal_id=animal.id, service_date=_at(days), method="AI"
                )
                ins.append(await uow.inseminations.add(i))
            await uow.lactations.add(
                Lactation.create(TENANT, calved.id, 2, local_today() - timedelta(days=5))
            )
            await uow.commit()

        async with SQLAlchemyUnitOfWork(factory) as uow:
            pending = await pending_checks(uow, TENANT)
            assert [(p.insemination.id, p.days_since_service) for p in pending] == [(ins[0].id, 70)]
            animals = await uow.animals.get_many(
                TENANT, [overdue.id, reserved.id, calved.id, young.id]
            )
            status = await load_herd_status(uow, TENANT, animals.values(), local_today())
            assert status[overdue.id].repro_status == ReproStatus.SERVIDA
            assert status[reserved.id].last_service_id == ins[2].id
            assert status[calved.id].repro_status == ReproStatus.FRESCA
            assert status[calved.id].lactation_number == 2
            assert status[young.id].repro_status == ReproStatus.SERVIDA
