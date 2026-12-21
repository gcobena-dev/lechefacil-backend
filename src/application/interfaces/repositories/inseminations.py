from __future__ import annotations

from datetime import date, datetime
from typing import Protocol
from uuid import UUID

from src.domain.models.insemination import Insemination


class InseminationsRepository(Protocol):
    async def add(self, insemination: Insemination) -> Insemination: ...

    async def update(self, insemination: Insemination) -> Insemination: ...

    async def get(self, tenant_id: UUID, insemination_id: UUID) -> Insemination | None: ...

    async def list(
        self,
        tenant_id: UUID,
        animal_id: UUID | None = None,
        sire_catalog_id: UUID | None = None,
        pregnancy_status: str | None = None,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        limit: int | None = None,
        offset: int = 0,
        sort_by: str | None = None,
        sort_dir: str | None = None,
    ) -> list[Insemination]: ...

    async def count(
        self,
        tenant_id: UUID,
        animal_id: UUID | None = None,
        sire_catalog_id: UUID | None = None,
        pregnancy_status: str | None = None,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
    ) -> int: ...

    async def get_pending_checks(
        self,
        tenant_id: UUID,
        min_days: int = 35,
        max_days: int | None = None,
        on_date: date | None = None,
    ) -> list[Insemination]: ...

    async def get_latest_confirmed(
        self,
        tenant_id: UUID,
        animal_id: UUID,
    ) -> Insemination | None: ...

    async def list_confirmed_unlinked(
        self,
        tenant_id: UUID,
        animal_id: UUID,
    ) -> list[Insemination]: ...

    async def get_by_service_event_ids(
        self, tenant_id: UUID, event_ids: list[UUID]
    ) -> dict[UUID, Insemination]: ...

    async def get_latest_per_animal(self, tenant_id: UUID) -> dict[UUID, dict]: ...

    async def count_by_sire(
        self,
        tenant_id: UUID,
        sire_catalog_id: UUID,
    ) -> int: ...

    async def count_confirmed_by_sire(
        self,
        tenant_id: UUID,
        sire_catalog_id: UUID,
    ) -> int: ...

    async def aggregate_by_sire(
        self,
        tenant_id: UUID,
        date_from: datetime,
        date_to: datetime,
    ) -> dict[UUID, dict]: ...

    async def get_reproductive_stats(
        self, tenant_id: UUID, date_from: datetime, date_to: datetime
    ) -> dict: ...

    async def get_services_distribution(
        self, tenant_id: UUID, date_from: datetime, date_to: datetime
    ) -> dict: ...

    async def get_monthly_activity(
        self, tenant_id: UUID, date_from: datetime, date_to: datetime
    ) -> list[dict]: ...

    async def get_monthly_trends(
        self, tenant_id: UUID, date_from: datetime, date_to: datetime
    ) -> list[dict]: ...

    async def get_distinct_technicians(self, tenant_id: UUID, limit: int = 5) -> list[str]: ...

    async def delete(self, insemination: Insemination) -> None: ...
