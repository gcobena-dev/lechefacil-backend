from __future__ import annotations

import logging
from collections import defaultdict
from datetime import timedelta
from uuid import uuid4

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from src.application.notifications.factory import build_notification
from src.application.notifications.types import NotificationType
from src.config.settings import get_settings
from src.infrastructure.db.orm.insemination import InseminationORM
from src.infrastructure.db.orm.scheduled_alert_log import ScheduledAlertLogORM
from src.infrastructure.push.fcm import FCMClient
from src.infrastructure.push.fcm_v1 import FCMv1Client
from src.infrastructure.repos.device_tokens_sqlalchemy import DeviceTokensSQLAlchemyRepository
from src.infrastructure.repos.health_records_sqlalchemy import day_end_utc, day_start_utc
from src.infrastructure.repos.notifications_sqlalchemy import NotificationsSQLAlchemyRepository
from src.infrastructure.repos.users_sqlalchemy import UsersSQLAlchemyRepository
from src.infrastructure.services.notification_service import NotificationService
from src.interfaces.http.routers.notifications import connection_manager
from src.utils.datetime_tz import local_date, local_today

logger = logging.getLogger(__name__)


def _build_notification_service(session: AsyncSession) -> NotificationService:
    settings = get_settings()
    notification_repo = NotificationsSQLAlchemyRepository(session)
    device_tokens_repo = DeviceTokensSQLAlchemyRepository(session)
    push_sender = None
    sa_json = settings.get_fcm_service_account_json()
    if settings.fcm_project_id and sa_json:
        push_sender = FCMv1Client(project_id=settings.fcm_project_id, service_account_json=sa_json)
    elif settings.fcm_server_key:
        push_sender = FCMClient(settings.fcm_server_key.get_secret_value())
    return NotificationService(
        notification_repo=notification_repo,
        connection_manager=connection_manager,
        device_tokens_repo=device_tokens_repo,
        push_sender=push_sender,
    )


async def _claim_new(session: AsyncSession, ntype: str, rows) -> dict:
    """Record (tenant, animal, ref_date) rows as notified; return the new ones.

    Returns {tenant_id: [animal_id, ...]} with only the rows not notified
    before. The unique key makes this safe even if two processes race.
    """
    dialect = session.bind.dialect.name if session.bind else ""
    if dialect == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    else:
        from sqlalchemy.dialects.sqlite import insert

    fresh: dict = defaultdict(list)
    for tenant_id, animal_id, ref_date in rows:
        stmt = (
            insert(ScheduledAlertLogORM)
            .values(
                id=uuid4(),
                tenant_id=tenant_id,
                type=ntype,
                animal_id=animal_id,
                ref_date=ref_date,
            )
            .on_conflict_do_nothing(index_elements=["tenant_id", "type", "animal_id", "ref_date"])
            .returning(ScheduledAlertLogORM.id)
        )
        if (await session.execute(stmt)).scalar_one_or_none() is not None:
            fresh[tenant_id].append(animal_id)
    await session.commit()
    return fresh


async def _notify_tenants(session: AsyncSession, ntype, fresh: dict, **kwargs) -> None:
    users = UsersSQLAlchemyRepository(session)
    notification_service = _build_notification_service(session)
    for tenant_id, animal_ids in fresh.items():
        built = build_notification(ntype, count=len(animal_ids), **kwargs)
        data = {**built.data, "animal_ids": [str(a) for a in animal_ids]}
        users_with_roles, _ = await users.list_by_tenant(tenant_id, page=1, limit=1000)
        for uwr in users_with_roles:
            try:
                await notification_service.send_notification(
                    tenant_id=tenant_id,
                    user_id=uwr.user.id,
                    type=built.type,
                    title=built.title,
                    message=built.message,
                    data=data,
                )
            except Exception as exc:
                logger.error("Failed sending %s to user %s: %s", ntype, uwr.user.id, exc)


async def check_pending_pregnancy_checks(session_factory) -> None:
    """Notify services that reached 35-50 days still PENDING, each one only once."""
    today = local_today()
    min_date = day_start_utc(today - timedelta(days=50))
    max_date = day_end_utc(today - timedelta(days=35))

    try:
        async with session_factory() as session:
            stmt = (
                select(
                    InseminationORM.tenant_id,
                    InseminationORM.animal_id,
                    InseminationORM.service_date,
                )
                .where(InseminationORM.pregnancy_status == "PENDING")
                .where(InseminationORM.service_date >= min_date)
                .where(InseminationORM.service_date < max_date)
                .where(InseminationORM.deleted_at.is_(None))
            )
            rows = [(t, a, local_date(d)) for t, a, d in (await session.execute(stmt)).all()]
            fresh = await _claim_new(session, NotificationType.PREGNANCY_CHECK_DUE, rows)
            if fresh:
                await _notify_tenants(session, NotificationType.PREGNANCY_CHECK_DUE, fresh)
            logger.info("Pregnancy check due: notified %d tenants", len(fresh))
    except Exception as exc:
        logger.error("check_pending_pregnancy_checks failed: %s", exc, exc_info=True)


async def check_expected_calvings(session_factory, days_ahead: int = 7) -> None:
    """Notify calvings expected within N days, each one only once."""
    today = local_today()
    cutoff = today + timedelta(days=days_ahead)

    try:
        async with session_factory() as session:
            stmt = (
                select(
                    InseminationORM.tenant_id,
                    InseminationORM.animal_id,
                    InseminationORM.expected_calving_date,
                )
                .where(InseminationORM.pregnancy_status == "CONFIRMED")
                .where(InseminationORM.expected_calving_date.isnot(None))
                .where(InseminationORM.expected_calving_date >= today)
                .where(InseminationORM.expected_calving_date <= cutoff)
                .where(InseminationORM.calving_event_id.is_(None))
                .where(InseminationORM.deleted_at.is_(None))
            )
            rows = (await session.execute(stmt)).all()
            fresh = await _claim_new(session, NotificationType.CALVING_EXPECTED_SOON, rows)
            if fresh:
                await _notify_tenants(
                    session, NotificationType.CALVING_EXPECTED_SOON, fresh, days=days_ahead
                )
            logger.info("Calving expected soon: notified %d tenants", len(fresh))
    except Exception as exc:
        logger.error("check_expected_calvings failed: %s", exc, exc_info=True)


#: pg advisory lock id of the daily scheduled tasks ("lfsched").
SCHEDULER_LOCK_ID = 0x6C66736368656400


async def _morning_jobs(session_factory) -> None:
    from src.infrastructure.scheduler.status_tasks import run_status_progression
    from src.infrastructure.scheduler.today_tasks import run_morning_alerts

    # First, so the morning alerts see today's statuses
    await run_status_progression(session_factory)
    await check_pending_pregnancy_checks(session_factory)
    await check_expected_calvings(session_factory)
    await run_morning_alerts(session_factory)


async def _evening_jobs(session_factory) -> None:
    from src.infrastructure.scheduler.today_tasks import run_evening_alerts

    await run_evening_alerts(session_factory)


async def _run_locked(engine, session_factory, jobs) -> bool:
    """Run `jobs` if no other process is running scheduled tasks.

    On PostgreSQL a session-level `pg_try_advisory_lock` held on its own
    connection makes only one process (of several workers or replicas) run
    them; the others skip. Returns whether this process ran them.
    """
    if engine is None or engine.dialect.name != "postgresql":
        await jobs(session_factory)
        return True
    async with engine.connect() as conn:
        got = await conn.scalar(text("SELECT pg_try_advisory_lock(:id)"), {"id": SCHEDULER_LOCK_ID})
        await conn.commit()
        if not got:
            logger.info("Scheduled tasks already running in another process; skipping")
            return False
        try:
            await jobs(session_factory)
            return True
        finally:
            await conn.execute(text("SELECT pg_advisory_unlock(:id)"), {"id": SCHEDULER_LOCK_ID})
            await conn.commit()


async def run_daily_tasks(engine, session_factory) -> bool:
    """06:00 Ecuador: statuses that grew, reproduction reminders and the "Hoy" alerts."""
    return await _run_locked(engine, session_factory, _morning_jobs)


async def run_evening_tasks(engine, session_factory) -> bool:
    """20:00 Ecuador: shifts with cows still without a milk record."""
    return await _run_locked(engine, session_factory, _evening_jobs)
