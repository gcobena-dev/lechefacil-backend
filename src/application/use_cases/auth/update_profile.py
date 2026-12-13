from __future__ import annotations

from dataclasses import dataclass, field
from uuid import UUID

from src.application.interfaces.unit_of_work import UnitOfWork

PROFILE_FIELDS = ("first_name", "last_name", "phone", "address")


@dataclass(slots=True)
class UpdateProfileInput:
    user_id: UUID
    #: Only the fields to change; a None value clears the field
    changes: dict[str, str | None] = field(default_factory=dict)


@dataclass(slots=True)
class UpdateProfileResult:
    first_name: str | None
    last_name: str | None
    phone: str | None
    address: str | None


def _clean(value: str | None) -> str | None:
    value = (value or "").strip()
    return value or None


async def execute(*, uow: UnitOfWork, payload: UpdateProfileInput) -> UpdateProfileResult:
    changes = {k: _clean(v) for k, v in payload.changes.items() if k in PROFILE_FIELDS}
    await uow.users.update_profile(payload.user_id, **changes)
    await uow.commit()
    user = await uow.users.get(payload.user_id)
    return UpdateProfileResult(
        first_name=user.first_name if user else None,
        last_name=user.last_name if user else None,
        phone=user.phone if user else None,
        address=user.address if user else None,
    )
