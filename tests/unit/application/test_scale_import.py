from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest

from src.application.use_cases.scale import import_records
from src.domain.models.scale_device import ScaleDevice
from src.domain.models.scale_device_record import (
    ScaleDeviceRecord,
    parse_scale_date,
    plausible_scale_day,
    scale_shift,
)
from src.infrastructure.db.session import SQLAlchemyUnitOfWork
from tests.unit.db_helpers import make_animal, make_production, sqlite_session_factory

TENANT = uuid4()
USER = uuid4()
DAY = date(2026, 12, 5)


RECEIVED = datetime(2026, 12, 5, 18, tzinfo=UTC)


def record(codigo, peso, *, fecha="05/12/2026", hora="06:10:00", turno="AM", rid=1, device=None):
    rec = ScaleDeviceRecord.create(
        tenant_id=TENANT,
        device_id=device or uuid4(),
        device_record_id=rid,
        codigo=codigo,
        peso=Decimal(peso),
        fecha=fecha,
        hora=hora,
        turno=turno,
        batch_id=uuid4(),
    )
    rec.created_at = RECEIVED  # when the server got it
    return rec


def test_scale_date_and_shift_parsing():
    assert parse_scale_date("05/12/2026") == DAY
    assert parse_scale_date("2026-12-05") is None
    assert scale_shift("pm", "06:00:00") == "PM"
    assert scale_shift("", "13:05:00") == "PM"
    assert scale_shift(None, "05:59:59") == "AM"


def test_match_groups_by_animal_day_and_shift_like_the_wizard():
    cow, other = uuid4(), uuid4()
    index = {"v-12": cow}
    a = record(" V-12 ", "5.5", rid=1)
    b = record("v-12", "4.5", rid=2)  # second bucket, same milking
    c = record("V-12", "7", hora="17:00:00", turno="", rid=3)  # PM from the time
    d = record("XX", "3", rid=4)
    e = record("XX", "3", rid=5)
    f = record("V-12", "2", fecha="31/02/2026", rid=6)
    groups, rejected = import_records.match_records([a, b, c, d, e, f], index, {e.id: other})

    assert {k: [r.device_record_id for r in v] for k, v in groups.items()} == {
        (cow, DAY, "AM"): [1, 2],
        (cow, DAY, "PM"): [3],
        (other, DAY, "AM"): [5],
    }
    reasons = {r.device_record_id: reason for r, reason in rejected}
    assert set(reasons) == {4, 6}
    assert "XX" in reasons[4] and "Fecha" in reasons[6]


def test_improbable_scale_clock_dates_are_rejected():
    assert parse_scale_date("00/01/2008") is None
    assert not plausible_scale_day(date(2000, 1, 1), None)
    assert plausible_scale_day(date(2026, 10, 6), DAY)  # 60 days before
    assert not plausible_scale_day(date(2026, 10, 5), DAY)  # 61 days before
    assert plausible_scale_day(date(2026, 12, 6), DAY)  # clock 1 day ahead
    assert not plausible_scale_day(date(2026, 12, 7), DAY)

    cow = uuid4()
    recs = [
        record("V-12", "5", fecha="01/01/2000", rid=1),
        record("V-12", "5", fecha="00/01/2008", rid=2),
        record("V-12", "5", fecha="15/01/2027", rid=3),
        record("V-12", "5", fecha="01/09/2026", rid=4),
        record("V-12", "5", rid=5),
    ]
    groups, rejected = import_records.match_records(recs, {"v-12": cow}, {})
    assert [r.device_record_id for r in groups[(cow, DAY, "AM")]] == [5]
    reasons = {r.device_record_id: reason for r, reason in rejected}
    assert reasons[2] == "Fecha inválida: 00/01/2008"
    assert all(reasons[i].startswith("Fecha del reloj de la balanza inválida") for i in (1, 3, 4))


@pytest.fixture()
async def scale_farm(tmp_path):
    async with sqlite_session_factory(tmp_path / "scale.db") as factory:
        async with SQLAlchemyUnitOfWork(factory) as uow:
            device = await uow.scale_devices.add(ScaleDevice.create(tenant_id=TENANT, name="B1"))
            cow = make_animal(TENANT, "V-12")
            bull = make_animal(TENANT, "T-1", sex="MALE")
            manual = make_animal(TENANT, "V-20")
            uow.session.add_all([cow, bull, manual])
            await uow.session.flush()
            # Recorded by hand already: the scale must not touch it.
            uow.session.add(make_production(TENANT, manual.id, DAY, "9"))
            await uow.commit()
        yield factory, device, cow, bull, manual


async def _import(factory, device_id, **kw):
    async with SQLAlchemyUnitOfWork(factory) as uow:
        out = await import_records.execute(
            uow,
            TENANT,
            import_records.ImportScaleRecordsInput(device_id=device_id, recorded_by=USER, **kw),
        )
        await uow.commit()
        return out


async def test_import_creates_one_production_per_milking_and_is_idempotent(scale_farm):
    factory, device, cow, bull, manual = scale_farm
    records = [
        record("v-12", "6", rid=1, device=device.id),
        record("V-12", "4", rid=2, device=device.id),
        record("T-1", "3", rid=3, device=device.id),
        record("V-20", "8", rid=4, device=device.id),
        record("Z-9", "5", rid=5, device=device.id),
    ]
    async with SQLAlchemyUnitOfWork(factory) as uow:
        await uow.scale_device_records.add_batch(records)
        await uow.commit()

    out = await _import(factory, device.id)
    by_rid = {i.device_record_id: i for i in out.items}
    assert out.productions_created == 1
    assert by_rid[1].status == by_rid[2].status == "imported"
    assert by_rid[1].milk_production_id == by_rid[2].milk_production_id
    assert by_rid[3].status == "rejected" and "macho" in by_rid[3].reason
    assert by_rid[4].status == "rejected" and "Ya existe" in by_rid[4].reason
    assert by_rid[5].status == "rejected" and "Z-9" in by_rid[5].reason

    async with SQLAlchemyUnitOfWork(factory) as uow:
        production = await uow.milk_productions.get(TENANT, by_rid[1].milk_production_id)
        assert production.input_unit == "kg"
        assert production.input_quantity == Decimal("10")
        assert production.client_request_id == records[0].id
        assert production.recorded_by == USER
        assert (production.date, production.shift) == (DAY, "AM")

    # Nothing pending anymore: a second run does nothing.
    again = await _import(factory, device.id)
    assert again.items == [] and again.productions_created == 0

    # Map the unknown code by hand and retry it.
    retry = await _import(factory, device.id, mappings={records[4].id: manual.id})
    assert [i.status for i in retry.items] == ["rejected"]  # V-20 AM already exists by hand

    # A corrected weight resent by the scale updates the production.
    async with SQLAlchemyUnitOfWork(factory) as uow:
        updated = await uow.scale_device_records.update_from_device(
            records[1].id, peso=Decimal("5"), hora="06:12:00", turno="AM"
        )
        assert updated.status == "imported"
        await import_records.refresh_production_from_records(
            uow, TENANT, updated.milk_production_id
        )
        await uow.commit()
    async with SQLAlchemyUnitOfWork(factory) as uow:
        production = await uow.milk_productions.get(TENANT, by_rid[1].milk_production_id)
        assert production.input_quantity == Decimal("11")


async def test_a_later_weighing_joins_the_production_of_its_milking(scale_farm):
    factory, device, cow, _, _ = scale_farm
    first = record("V-12", "6", rid=1, device=device.id)
    async with SQLAlchemyUnitOfWork(factory) as uow:
        await uow.scale_device_records.add_batch([first])
        await uow.commit()
    out1 = await _import(factory, device.id)

    late = record("V-12", "3", rid=2, device=device.id)
    async with SQLAlchemyUnitOfWork(factory) as uow:
        await uow.scale_device_records.add_batch([late])
        await uow.commit()
    out2 = await _import(factory, device.id, date_from=DAY, date_to=DAY)

    assert out2.productions_created == 0 and out2.productions_updated == 1
    assert out2.items[0].milk_production_id == out1.items[0].milk_production_id
    async with SQLAlchemyUnitOfWork(factory) as uow:
        production = await uow.milk_productions.get(TENANT, out1.items[0].milk_production_id)
        assert production.input_quantity == Decimal("9")


async def test_deleting_the_production_sends_its_records_back_to_pending(scale_farm):
    factory, device, cow, _, _ = scale_farm
    recs = [
        record("V-12", "6", rid=1, device=device.id),
        record("V-12", "2", rid=2, device=device.id),
    ]
    async with SQLAlchemyUnitOfWork(factory) as uow:
        await uow.scale_device_records.add_batch(recs)
        await uow.commit()
    first = await _import(factory, device.id)
    old_id = first.items[0].milk_production_id

    # What DELETE /milk-productions/{id} does.
    async with SQLAlchemyUnitOfWork(factory) as uow:
        assert await uow.milk_productions.delete(TENANT, old_id)
        assert await uow.scale_device_records.release_production(TENANT, old_id) == 2
        await uow.commit()
    async with SQLAlchemyUnitOfWork(factory) as uow:
        back = await uow.scale_device_records.get_many(TENANT, device.id, [r.id for r in recs])
        assert {(r.status, r.milk_production_id) for r in back} == {("pending", None)}

    # Re-imported: a new production, with a fresh client_request_id because
    # the deleted one still holds the first record's id (no IntegrityError).
    again = await _import(factory, device.id)
    assert again.productions_created == 1
    new_id = again.items[0].milk_production_id
    assert new_id != old_id
    async with SQLAlchemyUnitOfWork(factory) as uow:
        production = await uow.milk_productions.get(TENANT, new_id)
        assert production.input_quantity == Decimal("8")
        assert production.client_request_id not in (None, recs[0].id)


async def test_imported_records_of_a_deleted_production_are_pending_again(scale_farm):
    """Productions deleted before the release existed: their records are retried."""
    factory, device, cow, _, manual = scale_farm
    rec = record("V-12", "6", rid=1, device=device.id)
    async with SQLAlchemyUnitOfWork(factory) as uow:
        await uow.scale_device_records.add_batch([rec])
        await uow.commit()
    first = await _import(factory, device.id)
    async with SQLAlchemyUnitOfWork(factory) as uow:
        await uow.milk_productions.delete(TENANT, first.items[0].milk_production_id)
        await uow.commit()

    # Picked by the pending import of the range...
    again = await _import(factory, device.id, date_from=DAY, date_to=DAY)
    assert [i.status for i in again.items] == ["imported"]
    assert again.items[0].milk_production_id != first.items[0].milk_production_id
    # ...and an explicit record id re-maps it (here onto a cow with a manual
    # record that day, so it is rejected instead of skipped as already imported).
    async with SQLAlchemyUnitOfWork(factory) as uow:
        await uow.milk_productions.delete(TENANT, again.items[0].milk_production_id)
        await uow.commit()
    remap = await _import(factory, device.id, mappings={rec.id: manual.id})
    assert [(i.status, i.animal_id) for i in remap.items] == [("rejected", manual.id)]


async def test_resending_the_same_weight_keeps_manual_corrections(scale_farm):
    from src.interfaces.http.routers.scale_sync import sync_records
    from src.interfaces.http.schemas.scale_devices import ScaleSyncRequest

    factory, device, cow, _, _ = scale_farm
    rec = record("V-12", "6", rid=7, device=device.id)
    async with SQLAlchemyUnitOfWork(factory) as uow:
        await uow.scale_device_records.add_batch([rec])
        await uow.commit()
    out = await _import(factory, device.id)
    pid = out.items[0].milk_production_id
    # Corrected by hand afterwards.
    async with SQLAlchemyUnitOfWork(factory) as uow:
        await uow.milk_productions.update(TENANT, pid, {"input_quantity": Decimal("6.5")})
        await uow.commit()

    async def sync(peso, turno="AM"):
        body = ScaleSyncRequest(
            records=[
                {
                    "id": 7,
                    "codigo": "V-12",
                    "peso": peso,
                    "fecha": rec.fecha,
                    "hora": rec.hora,
                    "turno": turno,
                }
            ]
        )
        async with SQLAlchemyUnitOfWork(factory) as uow:
            await sync_records(body, x_device_key=device.api_key, uow=uow)
        async with SQLAlchemyUnitOfWork(factory) as uow:
            return (await uow.milk_productions.get(TENANT, pid)).input_quantity

    assert await sync("6") == Decimal("6.5")  # plain resend: untouched
    assert await sync("7") == Decimal("7")  # corrected weight: recomputed
