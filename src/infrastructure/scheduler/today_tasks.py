"""Scheduled notifications derived from the "Hoy" sections (services/today.py).

Each job looks at one section of today's dashboard for every farm and
notifies the farm's users once per subject and reference date, using the
`scheduled_alert_log` table to remember what was sent (its `animal_id`
column holds the *subject*: the animal, a device, or a per-protocol /
per-shift key). Times are Ecuador's.

- withdrawal_ending (withdrawals): the withdrawal ends today; ref = last day.
- health_protocol_due (protocols_due): due today or overdue; ref = due date
  (subject = protocol/record + animal).
- dry_off_due (dry_off): dry-off date reached; ref = dry-off date.
- heat_expected (heat_expected): 18-24 days after the service; ref = service + 21.
- open_too_long (open_too_long): > 60 DIM, again > 120 DIM; ref = calving + 61 / + 121.
- scale_unsynced (scale_unsynced): not seen for > 24 h; ref = last seen day
  (subject = device).
- milking_not_recorded (milking_pending): 20:00 run, one per shift; ref = the day.

Every notification carries `data.animal_ids`, `data.count`, `data.section`
(the key in /dashboard/today) and `data.route` (a frontend path to open).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.application.notifications.factory import build_notification
from src.application.notifications.types import NotificationType
from src.application.services.today import TodayItem, build_today
from src.domain.value_objects.role import Role
from src.infrastructure.db.orm.animal import AnimalORM
from src.infrastructure.db.orm.scheduled_alert_log import ScheduledAlertLogORM
from src.infrastructure.db.session import SQLAlchemyUnitOfWork
from src.utils.datetime_tz import DEFAULT_TZ, local_today

logger = logging.getLogger(__name__)


def _subject(*parts) -> UUID:
    return uuid5(NAMESPACE_URL, "lechefacil:" + ":".join(str(p) for p in parts))


# Each rule: (notification type, section key, route, selector) where the
# selector returns (subject_id, ref_date) for the items to notify, or None.
Selector = Callable[[TodayItem, date], tuple[UUID, date] | None]


def _withdrawal(item: TodayItem, today: date):
    return (item.animal_id, item.due_date) if item.days == 0 else None


def _protocol(item: TodayItem, today: date):
    if item.days is None or item.days > 0:
        return None
    key = item.protocol_id or item.record_id
    return (_subject("protocol", key, item.animal_id), item.due_date)


def _dry_off(item: TodayItem, today: date):
    return (item.animal_id, item.due_date) if item.days is not None and item.days <= 0 else None


def _heat(item: TodayItem, today: date):
    return (item.animal_id, item.due_date)


def _open(item: TodayItem, today: date):
    calving = today - timedelta(days=item.days)
    threshold = 121 if item.days > 120 else 61
    return (item.animal_id, calving + timedelta(days=threshold))


def _scale(item: TodayItem, today: date):
    return (item.device_id, item.due_date)


MORNING_RULES: list[tuple[str, str, str, Selector]] = [
    (NotificationType.WITHDRAWAL_ENDING, "withdrawals", "/health", _withdrawal),
    (NotificationType.HEALTH_PROTOCOL_DUE, "protocols_due", "/health", _protocol),
    (NotificationType.DRY_OFF_DUE, "dry_off", "/reproduction", _dry_off),
    (NotificationType.HEAT_EXPECTED, "heat_expected", "/reproduction", _heat),
    (NotificationType.OPEN_TOO_LONG, "open_too_long", "/reproduction", _open),
    (NotificationType.SCALE_UNSYNCED, "scale_unsynced", "/settings", _scale),
]


async def _tenants(session: AsyncSession) -> list[UUID]:
    rows = await session.execute(
        select(AnimalORM.tenant_id).where(AnimalORM.deleted_at.is_(None)).distinct()
    )
    return [r[0] for r in rows.all()]


async def _claim(session: AsyncSession, ntype: str, tenant_id: UUID, keys) -> set:
    """Record (subject, ref_date) keys as notified; return the ones not sent before."""
    dialect = session.bind.dialect.name if session.bind else ""
    if dialect == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    else:
        from sqlalchemy.dialects.sqlite import insert
    fresh = set()
    for subject, ref_date in keys:
        stmt = (
            insert(ScheduledAlertLogORM)
            .values(
                id=uuid4(),
                tenant_id=tenant_id,
                type=ntype,
                animal_id=subject,
                ref_date=ref_date,
            )
            .on_conflict_do_nothing(index_elements=["tenant_id", "type", "animal_id", "ref_date"])
            .returning(ScheduledAlertLogORM.id)
        )
        if (await session.execute(stmt)).scalar_one_or_none() is not None:
            fresh.add((subject, ref_date))
    await session.commit()
    return fresh


#: Alerts that are not for every role: milkings do not concern the vet, and
#: only admins manage the scales.
ALERT_ROLES = {
    NotificationType.MILKING_NOT_RECORDED: Role.can_see_farm_reports,
    NotificationType.SCALE_UNSYNCED: Role.can_manage_devices,
}


async def _send(session: AsyncSession, tenant_id: UUID, ntype: str, data: dict) -> None:
    """Notify the users of the tenant the alert is for (patched in tests)."""
    from src.infrastructure.repos.users_sqlalchemy import UsersSQLAlchemyRepository
    from src.infrastructure.scheduler.reproduction_tasks import _build_notification_service

    built = build_notification(ntype, **data)
    payload = {**built.data, **data}
    users, _ = await UsersSQLAlchemyRepository(session).list_by_tenant(
        tenant_id, page=1, limit=1000
    )
    service = _build_notification_service(session)
    allow = ALERT_ROLES.get(ntype, Role.can_read)
    for uwr in users:
        if not allow(Role(uwr.role)):
            continue
        try:
            await service.send_notification(
                tenant_id=tenant_id,
                user_id=uwr.user.id,
                type=built.type,
                title=built.title,
                message=built.message,
                data=payload,
            )
        except Exception as exc:
            logger.error("Failed sending %s to user %s: %s", ntype, uwr.user.id, exc)


def _payload(section: str, route: str, items: list[TodayItem], **extra) -> dict:
    animal_ids = list(dict.fromkeys(str(i.animal_id) for i in items if i.animal_id))
    if len(animal_ids) == 1 and section not in ("scale_unsynced", "milking_pending"):
        route = f"/animals/{animal_ids[0]}"
    data = {
        "count": len(items),
        "animal_ids": animal_ids,
        "section": section,
        "route": route,
        **extra,
    }
    devices = [str(i.device_id) for i in items if i.device_id]
    if devices:
        data["device_ids"] = devices
        data["names"] = [i.name for i in items if i.device_id]
    return data


async def run_morning_alerts(session_factory, on_date: date | None = None) -> int:
    """Morning notifications for every farm. Returns how many were sent."""
    today = on_date or local_today()
    sent = 0
    async with session_factory() as session:
        tenants = await _tenants(session)
    for tenant_id in tenants:
        try:
            async with SQLAlchemyUnitOfWork(session_factory) as uow:
                result = await build_today(uow, tenant_id, today)
            async with session_factory() as session:
                for ntype, key, route, select_fn in MORNING_RULES:
                    chosen: dict[tuple, TodayItem] = {}
                    for item in result.section(key).items:
                        k = select_fn(item, today)
                        if k is not None and k[0] is not None:
                            chosen[k] = item
                    if not chosen:
                        continue
                    fresh = await _claim(session, ntype, tenant_id, chosen.keys())
                    items = [chosen[k] for k in chosen if k in fresh]
                    if items:
                        await _send(session, tenant_id, ntype, _payload(key, route, items))
                        sent += 1
        except Exception as exc:
            logger.error("Morning alerts failed for %s: %s", tenant_id, exc, exc_info=True)
    return sent


async def run_evening_alerts(session_factory, now: datetime | None = None) -> int:
    """20:00: shifts of today with cows not yet recorded. Returns how many were sent."""
    now = now or datetime.now(UTC)
    today = now.astimezone(DEFAULT_TZ).date()
    sent = 0
    async with session_factory() as session:
        tenants = await _tenants(session)
    for tenant_id in tenants:
        try:
            async with SQLAlchemyUnitOfWork(session_factory) as uow:
                result = await build_today(uow, tenant_id, today, now=now)
            by_shift: dict[str, list[TodayItem]] = {}
            for item in result.section("milking_pending").items:
                by_shift.setdefault(item.shift or "", []).append(item)
            async with session_factory() as session:
                for shift, items in sorted(by_shift.items()):
                    key = (_subject("milking", tenant_id, shift), today)
                    if not await _claim(
                        session, NotificationType.MILKING_NOT_RECORDED, tenant_id, [key]
                    ):
                        continue
                    await _send(
                        session,
                        tenant_id,
                        NotificationType.MILKING_NOT_RECORDED,
                        _payload("milking_pending", "/milk/collect", items, shift=shift),
                    )
                    sent += 1
        except Exception as exc:
            logger.error("Evening alerts failed for %s: %s", tenant_id, exc, exc_info=True)
    return sent
