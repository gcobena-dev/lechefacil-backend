from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum
from uuid import UUID, uuid4


class AnimalEventType(str, Enum):
    BIRTH = "BIRTH"
    CALVING = "CALVING"
    DRY_OFF = "DRY_OFF"
    SALE = "SALE"
    DEATH = "DEATH"
    CULL = "CULL"
    SERVICE = "SERVICE"
    EMBRYO_TRANSFER = "EMBRYO_TRANSFER"
    ABORTION = "ABORTION"
    TRANSFER = "TRANSFER"
    #: Bought in: created by a purchase of animals (livestock_trades), never alone.
    PURCHASE = "PURCHASE"
    #: Calf weaned, optionally with its weight (kept as a weighing).
    WEANING = "WEANING"
    CASTRATION = "CASTRATION"


@dataclass(slots=True)
class AnimalEvent:
    id: UUID
    tenant_id: UUID
    animal_id: UUID
    type: str
    occurred_at: datetime
    data: dict | None = None
    parent_event_id: UUID | None = None
    new_status_id: UUID | None = None
    recorded_by: UUID | None = None
    effects: dict | None = None
    voided_at: datetime | None = None
    void_reason: str | None = None
    voided_by: UUID | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    version: int = 1

    @classmethod
    def create(
        cls,
        tenant_id: UUID,
        animal_id: UUID,
        type: str,
        occurred_at: datetime,
        data: dict | None = None,
        parent_event_id: UUID | None = None,
        new_status_id: UUID | None = None,
        recorded_by: UUID | None = None,
    ) -> AnimalEvent:
        now = datetime.now(UTC)
        # Ensure occurred_at is timezone-aware and in UTC
        if occurred_at.tzinfo is None or occurred_at.tzinfo.utcoffset(occurred_at) is None:
            occurred_at = occurred_at.replace(tzinfo=UTC)
        else:
            occurred_at = occurred_at.astimezone(UTC)

        return cls(
            id=uuid4(),
            tenant_id=tenant_id,
            animal_id=animal_id,
            type=type,
            occurred_at=occurred_at,
            data=data,
            parent_event_id=parent_event_id,
            new_status_id=new_status_id,
            recorded_by=recorded_by,
            created_at=now,
            updated_at=now,
            version=1,
        )

    @property
    def is_voided(self) -> bool:
        return self.voided_at is not None

    def void(self, reason: str, voided_by: UUID | None) -> None:
        self.voided_at = datetime.now(UTC)
        self.void_reason = reason
        self.voided_by = voided_by

    def bump_version(self) -> None:
        self.version += 1
        self.updated_at = datetime.now(UTC)
