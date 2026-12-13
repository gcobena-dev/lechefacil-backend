"""06:00: move the growing animals of every farm to their next status
(services/status_progression)."""

from __future__ import annotations

import logging
from datetime import date

from sqlalchemy import select

from src.application.services.status_progression import advance_herd
from src.infrastructure.db.orm.animal import AnimalORM
from src.infrastructure.db.session import SQLAlchemyUnitOfWork
from src.utils.datetime_tz import local_today

logger = logging.getLogger(__name__)


async def run_status_progression(session_factory, on_date: date | None = None) -> int:
    """Every farm, each in its own transaction. Returns how many animals moved."""
    today = on_date or local_today()
    async with session_factory() as session:
        rows = await session.execute(
            select(AnimalORM.tenant_id).where(AnimalORM.deleted_at.is_(None)).distinct()
        )
        tenants = [r[0] for r in rows.all()]
    total = 0
    for tenant_id in tenants:
        try:
            async with SQLAlchemyUnitOfWork(session_factory) as uow:
                moved = await advance_herd(uow, tenant_id, today)
                await uow.commit()
            total += moved
            if moved:
                logger.info("Status progression: %s animals moved in %s", moved, tenant_id)
        except Exception as exc:
            logger.error("Status progression failed for %s: %s", tenant_id, exc, exc_info=True)
    return total
