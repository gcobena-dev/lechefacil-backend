from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import pytest

from src.application.errors import ValidationError
from src.application.services.health_protocols import (
    age_in_months,
    compute_due,
    last_application_by_protocol,
    load_protocols_due,
)
from src.application.services.udder_health import count_by_classification, summarize_udder
from src.application.use_cases.health import bulk_create_health_records as bulk
from src.application.use_cases.health.create_health_record import CreateHealthRecordInput
from src.domain.models.animal import Animal
from src.domain.models.health_protocol import HealthProtocol
from src.domain.models.health_record import HealthRecord
from src.domain.models.lot import Lot
from src.domain.models.udder_test import UdderTest, classify_udder
from src.infrastructure.db.session import SQLAlchemyUnitOfWork
from tests.unit.db_helpers import make_animal, sqlite_session_factory

TENANT = uuid4()
D = date(2026, 12, 6)


def at(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, 15, tzinfo=UTC)


def animal(tag: str, **kw) -> Animal:
    a = Animal.create(TENANT, tag, sex=kw.pop("sex", "FEMALE"), **kw)
    return a


def protocol(**kw) -> HealthProtocol:
    kw.setdefault("name", "Aftosa")
    kw.setdefault("event_type", "VACCINATION")
    kw.setdefault("interval_days", 180)
    return HealthProtocol.create(TENANT, **kw)


def test_age_in_months():
    assert age_in_months(date(2025, 6, 6), D) == 18
    assert age_in_months(date(2025, 6, 7), D) == 17


def test_due_first_time_overdue_upcoming_and_scope():
    cow, bull, calf = animal("1"), animal("2", sex="MALE"), animal("3", birth_date=D)
    lot_id = uuid4()
    cow.current_lot_id = lot_id
    p = protocol(product="Aftosa")
    females = protocol(name="Brucelosis", scope="FEMALES", interval_days=365)
    in_lot = protocol(name="Lote", scope="LOT", lot_id=lot_id, interval_days=30)
    adults = protocol(name="Adultas", min_age_months=12, interval_days=30)
    last = {
        (p.id, cow.id): D - timedelta(days=190),  # overdue by 10 days
        (p.id, bull.id): D - timedelta(days=175),  # due in 5 days
        (in_lot.id, cow.id): D - timedelta(days=30),  # due today
    }
    due = compute_due([p, females, in_lot, adults], [cow, bull, calf], last, D, within_days=7)
    got = {(d.protocol.name, d.animal.tag): (d.status, d.days_until(D), d.first_time) for d in due}
    assert got[("Aftosa", "1")] == ("OVERDUE", -10, False)
    assert got[("Aftosa", "2")] == ("UPCOMING", 5, False)
    assert got[("Aftosa", "3")] == ("DUE", 0, True)  # never applied: due now
    assert ("Brucelosis", "2") not in got  # males are out of FEMALES
    assert got[("Brucelosis", "1")][2] is True
    assert got[("Lote", "1")] == ("DUE", 0, False)
    assert ("Lote", "3") not in got
    assert ("Adultas", "1") not in got  # no birth date with an age range
    assert ("Adultas", "3") not in got  # too young
    # Without the horizon the upcoming one is gone.
    assert ("Aftosa", "2") not in {
        (d.protocol.name, d.animal.tag) for d in compute_due([p], [cow, bull, calf], last, D)
    }


def test_last_application_matches_protocol_id_or_product_name():
    a1, a2 = uuid4(), uuid4()
    p = protocol(product="Aftosa")
    other = protocol(name="Otro")
    rows = [
        (a1, p.id, "VACCINATION", None, None, at(D - timedelta(days=50))),
        (a1, None, "VACCINATION", "aftosa", None, at(D - timedelta(days=20))),
        (a2, None, "TREATMENT", None, "aftosa", at(D - timedelta(days=5))),  # wrong type
        (a2, other.id, "VACCINATION", None, None, at(D - timedelta(days=3))),
    ]
    last = last_application_by_protocol([p, other], rows)
    assert last[(p.id, a1)] == D - timedelta(days=20)
    assert (p.id, a2) not in last
    assert last[(other.id, a2)] == D - timedelta(days=3)


def _test(day: date, quarters=None, scc=None) -> UdderTest:
    return UdderTest.create(TENANT, uuid4(), day, quarters=quarters or {}, scc=scc)


def test_udder_classification():
    neg = {"AI": "N", "AD": "T", "PI": "N", "PD": "N"}
    pos = {"AI": "2", "AD": "N", "PI": "N", "PD": "N"}
    assert classify_udder([]) is None
    assert classify_udder([_test(D, neg)]) == "SANA"
    assert classify_udder([_test(D, pos)]) == "INFECTADA"
    assert classify_udder([_test(D - timedelta(days=7), pos), _test(D, pos)]) == "CRONICA"
    assert classify_udder([_test(D - timedelta(days=7), pos), _test(D, neg)]) == "CURADA"
    assert classify_udder([_test(D - timedelta(days=7), neg), _test(D, neg)]) == "SANA"
    assert classify_udder([_test(D, scc=250)]) == "INFECTADA"
    assert classify_udder([_test(D, scc=150)]) == "SANA"
    t = _test(D, {"AI": "1", "PD": "3"})
    assert t.positive_quarters == ["AI", "PD"]
    cow = uuid4()
    tests = [_test(D, pos), _test(D - timedelta(days=7), pos)]
    for x in tests:
        x.animal_id = cow
    summary = summarize_udder(tests)
    assert summary[cow].classification == "CRONICA"
    assert summary[cow].last_test.tested_on == D
    assert count_by_classification(summary.values()) == {
        "SANA": 0,
        "INFECTADA": 0,
        "CRONICA": 1,
        "CURADA": 0,
    }


async def test_bulk_records_and_protocol_due_from_the_database(tmp_path):
    async with sqlite_session_factory(tmp_path / "prot.db") as factory:
        async with SQLAlchemyUnitOfWork(factory) as uow:
            lot = await uow.lots.add(Lot.create(TENANT, "Ordeño"))
            c1 = make_animal(TENANT, "V-1", current_lot_id=lot.id)
            c2 = make_animal(TENANT, "V-2", current_lot_id=lot.id)
            sold = make_animal(TENANT, "V-3", disposition_at=at(D))
            uow.session.add_all([c1, c2, sold])
            await uow.session.flush()
            p = await uow.health_protocols.add(protocol(product="Aftosa"))
            event = CreateHealthRecordInput(
                animal_id=None,
                event_type="VACCINATION",
                occurred_at=at(D - timedelta(days=200)),
                vaccine_name="Aftosa",
                protocol_id=p.id,
            )
            created = await bulk.execute(
                uow, TENANT, bulk.BulkHealthRecordsInput(event=event, lot_id=lot.id)
            )
            assert {r.animal_id for r in created} == {c1.id, c2.id}
            assert all(r.protocol_id == p.id for r in created)
            # By name, without the protocol: counts as an application too.
            await uow.health_records.add(
                HealthRecord.create(
                    tenant_id=TENANT,
                    animal_id=c2.id,
                    event_type="VACCINATION",
                    occurred_at=at(D - timedelta(days=10)),
                    vaccine_name=" AFTOSA",
                )
            )
            with pytest.raises(ValidationError) as err:
                await bulk.execute(
                    uow,
                    TENANT,
                    bulk.BulkHealthRecordsInput(event=event, animal_ids=[c1.id, sold.id]),
                )
            assert err.value.details["invalid_animals"] == [
                {"animal_id": str(sold.id), "message": "inactive"}
            ]
            await uow.commit()

        async with SQLAlchemyUnitOfWork(factory) as uow:
            due = await load_protocols_due(uow, TENANT, D)
            assert [(d.animal.tag, d.status, d.days_until(D)) for d in due] == [
                ("V-1", "OVERDUE", -20)
            ]
