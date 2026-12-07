"""Event notifications: one per recipient user (never per device or twice)."""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

from src.application.events import dispatcher


def _uow(user_ids):
    rows = [SimpleNamespace(user=SimpleNamespace(id=uid)) for uid in user_ids]

    async def list_by_tenant(tenant_id, page=1, limit=10):
        return rows, len(rows)

    return SimpleNamespace(users=SimpleNamespace(list_by_tenant=list_by_tenant))


async def test_one_notification_per_other_user():
    actor, a, b = uuid4(), uuid4(), uuid4()
    sent = []

    async def send(user_id):
        sent.append(user_id)

    # A user listed twice (e.g. a repeated row) still gets a single one.
    await dispatcher._send_to_all_users_except_actor(_uow([actor, a, b, a]), uuid4(), actor, send)
    assert sent == [a, b]

    sent.clear()
    await dispatcher._send_to_all_users(_uow([actor, a, a]), uuid4(), send)
    assert sent == [actor, a]
