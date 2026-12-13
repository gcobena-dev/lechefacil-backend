from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from uuid import UUID, uuid4


class ProtocolScope:
    ALL = "ALL"  # every active animal of the herd
    FEMALES = "FEMALES"  # active females
    LOT = "LOT"  # active animals of `lot_id`


PROTOCOL_SCOPES = (ProtocolScope.ALL, ProtocolScope.FEMALES, ProtocolScope.LOT)


@dataclass(slots=True)
class HealthProtocol:
    """A recurring health task (vaccine, deworming, ...) every `interval_days`.

    Which animals it applies to: `scope` (ALL / FEMALES / LOT) narrowed by an
    optional age range in months. What is due is never stored: it is
    computed from the last application of each animal
    (see application.services.health_protocols).
    """

    id: UUID
    tenant_id: UUID
    name: str
    event_type: str  # HealthEventType of the records it creates
    interval_days: int
    product: str | None = None
    scope: str = ProtocolScope.ALL
    lot_id: UUID | None = None
    min_age_months: int | None = None
    max_age_months: int | None = None
    withdrawal_days: int | None = None
    meat_withdrawal_days: int | None = None
    active: bool = True
    notes: str | None = None
    deleted_at: datetime | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    version: int = 1

    @classmethod
    def create(cls, tenant_id: UUID, **kw) -> HealthProtocol:
        return cls(id=uuid4(), tenant_id=tenant_id, **kw)

    def bump_version(self) -> None:
        self.version += 1
        self.updated_at = datetime.now(UTC)
