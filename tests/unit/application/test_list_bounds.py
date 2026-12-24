"""Lists stay bounded: report filters and the deliveries window."""

from __future__ import annotations

from datetime import date, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest

from src.application.errors import ValidationError
from src.domain.value_objects.role import Role
from src.infrastructure.reports.report_service import ReportService
from src.interfaces.http.routers import milk_deliveries
from src.interfaces.http.schemas.reports import ReportFilters, ReportRequest
from src.utils.datetime_tz import local_today

TENANT = uuid4()
CTX = SimpleNamespace(tenant_id=TENANT, role=Role.ADMIN)


def _uow(animals=(), deliveries=()):
    calls = {}

    async def list_animals(tenant_id, **kw):
        return list(animals)

    async def list_deliveries(tenant_id, **kw):
        calls.update(kw)
        return list(deliveries)

    async def list_buyers(tenant_id, **kw):
        return []

    uow = SimpleNamespace(
        animals=SimpleNamespace(list=list_animals),
        milk_deliveries=SimpleNamespace(list=list_deliveries),
        buyers=SimpleNamespace(list=list_buyers),
    )
    return uow, calls


def _request(**filters):
    return ReportRequest(
        date_from=date(2026, 11, 1), date_to=date(2026, 11, 30), filters=ReportFilters(**filters)
    )


async def test_filter_matching_no_animal_is_empty_not_the_whole_farm():
    cow = SimpleNamespace(id=uuid4(), labels=["ordeño"], breed_id=None, lot_id=None, status_id=None)
    uow, _ = _uow(animals=[cow])
    ids = await ReportService.__new__(ReportService)._get_filtered_animal_ids(
        TENANT, _request(labels=["no-existe"]), uow
    )
    assert ids == []


async def test_no_filter_means_every_animal():
    uow, _ = _uow()
    ids = await ReportService.__new__(ReportService)._get_filtered_animal_ids(
        TENANT, ReportRequest(date_from=date(2026, 11, 1), date_to=date(2026, 11, 30)), uow
    )
    assert ids is None


async def test_deliveries_without_dates_cover_the_last_month():
    uow, calls = _uow()
    await milk_deliveries.list_deliveries(None, None, None, CTX, uow)
    assert calls["date_to"] == local_today()
    assert calls["date_from"] == local_today() - timedelta(days=31)


async def test_deliveries_range_is_at_most_a_year():
    uow, _ = _uow()
    with pytest.raises(ValidationError):
        await milk_deliveries.list_deliveries("2024-01-01", "2026-01-01", None, CTX, uow)
