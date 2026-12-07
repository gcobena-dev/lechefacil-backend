from __future__ import annotations

from datetime import UTC, date, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest

from src.application.errors import NotFound, ValidationError
from src.application.services.milk_productions import (
    ensure_milkable_animal,
    shift_datetime,
    shift_of,
)
from src.domain.models.animal import Animal

TENANT = uuid4()
SOLD_STATUS = uuid4()
LACTATING_STATUS = uuid4()


class StubAnimals:
    def __init__(self, animals):
        self._animals = {a.id: a for a in animals}

    async def get(self, tenant_id, animal_id):
        a = self._animals.get(animal_id)
        return a if a and a.tenant_id == tenant_id else None


class StubStatuses:
    async def get_by_id(self, status_id):
        codes = {SOLD_STATUS: "SOLD", LACTATING_STATUS: "LACTATING"}
        return SimpleNamespace(code=codes[status_id]) if status_id in codes else None


def _uow(*animals):
    return SimpleNamespace(animals=StubAnimals(animals), animal_statuses=StubStatuses())


async def test_active_female_of_the_farm_is_accepted():
    cow = Animal.create(tenant_id=TENANT, tag="1", sex="FEMALE", status_id=LACTATING_STATUS)
    assert (await ensure_milkable_animal(_uow(cow), TENANT, cow.id)) is cow


async def test_animal_of_another_farm_is_not_found():
    cow = Animal.create(tenant_id=uuid4(), tag="1", sex="FEMALE")
    with pytest.raises(NotFound):
        await ensure_milkable_animal(_uow(cow), TENANT, cow.id)


async def test_male_is_rejected():
    bull = Animal.create(tenant_id=TENANT, tag="T", sex="MALE")
    with pytest.raises(ValidationError) as exc:
        await ensure_milkable_animal(_uow(bull), TENANT, bull.id)
    assert exc.value.details["reason"] == "male"


async def test_sold_or_disposed_animals_are_rejected():
    sold = Animal.create(tenant_id=TENANT, tag="S", sex="FEMALE", status_id=SOLD_STATUS)
    dead = Animal.create(tenant_id=TENANT, tag="D", sex="FEMALE")
    dead.disposition_at = datetime.now(UTC)
    for animal in (sold, dead):
        with pytest.raises(ValidationError) as exc:
            await ensure_milkable_animal(_uow(animal), TENANT, animal.id)
        assert exc.value.details["reason"] == "inactive"


def test_shift_datetime_round_trips():
    am = shift_datetime(date(2026, 12, 6), "AM")
    pm = shift_datetime(date(2026, 12, 6), "pm")
    assert (shift_of(am), shift_of(pm)) == ("AM", "PM")
    assert am.tzinfo is UTC


def test_shift_start_is_ecuador_local_time():
    from src.application.services.milk_productions import shift_start_local

    am = shift_start_local(date(2026, 12, 6), "AM")
    pm = shift_start_local(date(2026, 12, 6), "pm")
    assert am.isoformat() == "2026-12-06T06:00:00-05:00"
    assert pm.isoformat() == "2026-12-06T14:00:00-05:00"
