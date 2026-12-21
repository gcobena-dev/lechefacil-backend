from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest

from src.application.use_cases.animals.register_event import (
    _resolve_inseminations_on_calving,
    _sire_from_service,
)
from src.application.use_cases.reproduction.list_reproductive_animals import (
    _is_superseded_by_calving,
)
from src.domain.models.insemination import GESTATION_DAYS, Insemination, PregnancyStatus

TENANT_ID = uuid4()
ANIMAL_ID = uuid4()
CALVING_AT = datetime(2026, 6, 18, tzinfo=UTC)


def make_insemination(days_before_calving: int) -> Insemination:
    return Insemination.create(
        tenant_id=TENANT_ID,
        animal_id=ANIMAL_ID,
        service_date=CALVING_AT - timedelta(days=days_before_calving),
        method="NATURAL",
    )


class StubInseminationsRepo:
    def __init__(self, pending: list[Insemination], confirmed: Insemination | None = None):
        self._pending = pending
        self._confirmed = [confirmed] if confirmed else []
        self.updated: list[Insemination] = []

    async def list_confirmed_unlinked(self, tenant_id, animal_id):
        unlinked = [i for i in self._confirmed if i.calving_event_id is None]
        return sorted(unlinked, key=lambda i: i.service_date, reverse=True)

    async def list_pending_before(self, tenant_id, animal_id, before):
        return [i for i in self._pending if i.service_date <= before]

    async def update(self, insemination):
        self.updated.append(insemination)
        return insemination


def make_uow(repo: StubInseminationsRepo):
    return SimpleNamespace(inseminations=repo)


@pytest.mark.asyncio
async def test_pending_service_within_gestation_is_credited_with_the_calving():
    service = make_insemination(GESTATION_DAYS)
    repo = StubInseminationsRepo(pending=[service])
    event = SimpleNamespace(id=uuid4(), occurred_at=CALVING_AT)

    await _resolve_inseminations_on_calving(
        make_uow(repo), TENANT_ID, SimpleNamespace(id=ANIMAL_ID), event
    )

    assert service.pregnancy_status == PregnancyStatus.CONFIRMED.value
    assert service.calving_event_id == event.id
    assert repo.updated == [service]


@pytest.mark.asyncio
async def test_pending_service_too_close_to_the_calving_is_closed_as_open():
    # The reported case: a service 117 days before calving cannot have produced
    # it, so it must not keep the cow flagged as "Inseminada".
    service = make_insemination(117)
    repo = StubInseminationsRepo(pending=[service])
    event = SimpleNamespace(id=uuid4(), occurred_at=CALVING_AT)

    await _resolve_inseminations_on_calving(
        make_uow(repo), TENANT_ID, SimpleNamespace(id=ANIMAL_ID), event
    )

    assert service.pregnancy_status == PregnancyStatus.OPEN.value
    assert service.calving_event_id is None


@pytest.mark.asyncio
async def test_only_one_service_is_credited_and_earlier_ones_are_closed():
    winner = make_insemination(GESTATION_DAYS)
    earlier = make_insemination(GESTATION_DAYS + 60)
    repo = StubInseminationsRepo(pending=[winner, earlier])
    event = SimpleNamespace(id=uuid4(), occurred_at=CALVING_AT)

    await _resolve_inseminations_on_calving(
        make_uow(repo), TENANT_ID, SimpleNamespace(id=ANIMAL_ID), event
    )

    assert winner.pregnancy_status == PregnancyStatus.CONFIRMED.value
    assert earlier.pregnancy_status == PregnancyStatus.OPEN.value


@pytest.mark.asyncio
async def test_pending_service_is_closed_when_a_confirmed_one_already_claims_the_calving():
    confirmed = make_insemination(GESTATION_DAYS)
    confirmed.confirm_pregnancy(check_date=CALVING_AT - timedelta(days=240))
    pending = make_insemination(150)
    repo = StubInseminationsRepo(pending=[pending], confirmed=confirmed)
    event = SimpleNamespace(id=uuid4(), occurred_at=CALVING_AT)

    await _resolve_inseminations_on_calving(
        make_uow(repo), TENANT_ID, SimpleNamespace(id=ANIMAL_ID), event
    )

    assert confirmed.calving_event_id == event.id
    assert pending.pregnancy_status == PregnancyStatus.OPEN.value


@pytest.mark.asyncio
async def test_past_calving_registered_late_does_not_take_the_current_pregnancy():
    # The reported case (cow 016): her service of 2026-02-01 was already
    # confirmed when her calving of 2025-07-15 was loaded into the history. That
    # calving took the service, and her real calving of 2026-11-18 then found
    # none, so the calf got no sire.
    sire_id = uuid4()
    service = Insemination.create(
        tenant_id=TENANT_ID,
        animal_id=ANIMAL_ID,
        service_date=datetime(2026, 2, 1, 14, tzinfo=UTC),
        method="AI",
        sire_catalog_id=sire_id,
    )
    service.confirm_pregnancy(check_date=datetime(2026, 3, 1, 14, tzinfo=UTC))
    repo = StubInseminationsRepo(pending=[], confirmed=service)
    cow = SimpleNamespace(id=ANIMAL_ID)

    old_calving = SimpleNamespace(id=uuid4(), occurred_at=datetime(2025, 7, 15, 14, tzinfo=UTC))
    credited = await _resolve_inseminations_on_calving(make_uow(repo), TENANT_ID, cow, old_calving)

    assert credited is None
    assert service.calving_event_id is None
    assert service.pregnancy_status == PregnancyStatus.CONFIRMED.value
    assert repo.updated == []

    real_calving = SimpleNamespace(id=uuid4(), occurred_at=datetime(2026, 11, 18, 14, tzinfo=UTC))
    credited = await _resolve_inseminations_on_calving(make_uow(repo), TENANT_ID, cow, real_calving)

    assert credited is service
    assert service.calving_event_id == real_calving.id

    # The calf registered with that calving gets the bull of the service
    sire = SimpleNamespace(id=sire_id, animal_id=None)

    async def get_sire(tenant_id, sid):
        return sire if sid == sire_id else None

    uow = SimpleNamespace(sire_catalog=SimpleNamespace(get=get_sire))
    assert await _sire_from_service(uow, TENANT_ID, credited) == {
        "sire_catalog_id": sire_id,
        "sire_id": None,
    }


@pytest.mark.asyncio
async def test_confirmed_service_after_the_calving_is_not_linked():
    later = make_insemination(-30)  # served a month after this calving
    later.confirm_pregnancy(check_date=CALVING_AT + timedelta(days=60))
    repo = StubInseminationsRepo(pending=[], confirmed=later)
    event = SimpleNamespace(id=uuid4(), occurred_at=CALVING_AT)

    credited = await _resolve_inseminations_on_calving(
        make_uow(repo), TENANT_ID, SimpleNamespace(id=ANIMAL_ID), event
    )

    assert credited is None
    assert later.calving_event_id is None


@pytest.mark.asyncio
async def test_pending_service_is_credited_when_the_confirmed_one_does_not_fit():
    # A confirmed service that cannot be this calving's must not block a pending
    # one that can.
    later = make_insemination(-30)
    later.confirm_pregnancy(check_date=CALVING_AT + timedelta(days=60))
    pending = make_insemination(GESTATION_DAYS)
    repo = StubInseminationsRepo(pending=[pending], confirmed=later)
    event = SimpleNamespace(id=uuid4(), occurred_at=CALVING_AT)

    credited = await _resolve_inseminations_on_calving(
        make_uow(repo), TENANT_ID, SimpleNamespace(id=ANIMAL_ID), event
    )

    assert credited is pending
    assert pending.calving_event_id == event.id
    assert later.calving_event_id is None


def test_service_before_the_last_calving_is_superseded():
    ins = {"service_date": datetime(2026, 2, 21, tzinfo=UTC)}
    assert _is_superseded_by_calving(ins, CALVING_AT.date()) is True


def test_service_after_the_last_calving_is_still_the_active_cycle():
    ins = {"service_date": datetime(2026, 7, 20, tzinfo=UTC)}
    assert _is_superseded_by_calving(ins, CALVING_AT.date()) is False


def test_service_is_not_superseded_when_the_cow_never_calved():
    ins = {"service_date": datetime(2026, 2, 21, tzinfo=UTC)}
    assert _is_superseded_by_calving(ins, None) is False
