from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from enum import Enum
from uuid import UUID, uuid4

from src.utils.datetime_tz import local_date


class HealthEventType(str, Enum):
    VACCINATION = "VACCINATION"
    TREATMENT = "TREATMENT"
    VET_OBSERVATION = "VET_OBSERVATION"
    EMERGENCY = "EMERGENCY"


def compute_withdrawal_until(
    occurred_at: datetime,
    duration_days: int | None,
    withdrawal_days: int | None,
) -> date | None:
    """Last day the milk of the treated animal must be discarded.

    The withdrawal runs from the event day (Ecuador), plus the treatment length
    when there is one, plus the withdrawal period. A record without withdrawal
    days (or with 0) carries no withdrawal at all.
    """
    if not withdrawal_days or withdrawal_days <= 0:
        return None
    start = local_date(occurred_at)
    return start + timedelta(days=(duration_days or 0) + withdrawal_days)


def is_in_withdrawal(
    on_date: date,
    occurred_at: datetime,
    withdrawal_until: date | None,
) -> bool:
    """Whether a record keeps its animal in milk withdrawal on `on_date`."""
    if withdrawal_until is None:
        return False
    return local_date(occurred_at) <= on_date <= withdrawal_until


@dataclass(slots=True)
class HealthRecord:
    id: UUID
    tenant_id: UUID
    animal_id: UUID
    event_type: str  # HealthEventType
    occurred_at: datetime

    # Common fields
    veterinarian: str | None = None
    cost: Decimal | None = None
    notes: str | None = None

    # Vaccination fields
    vaccine_name: str | None = None
    next_dose_date: date | None = None

    # Treatment fields
    medication: str | None = None
    duration_days: int | None = None
    withdrawal_days: int | None = None
    withdrawal_until: date | None = None
    #: Meat withdrawal: its end is computed live (meat_withdrawal_until).
    meat_withdrawal_days: int | None = None

    # Health protocol this record applies (optional)
    protocol_id: UUID | None = None

    # Audit fields
    # Note: Attachments are stored in the 'attachments' table with owner_type='HEALTH_EVENT'
    recorded_by: UUID | None = None
    deleted_at: datetime | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    version: int = 1

    @classmethod
    def create(
        cls,
        tenant_id: UUID,
        animal_id: UUID,
        event_type: str,
        occurred_at: datetime,
        veterinarian: str | None = None,
        cost: Decimal | None = None,
        notes: str | None = None,
        vaccine_name: str | None = None,
        next_dose_date: date | None = None,
        medication: str | None = None,
        duration_days: int | None = None,
        withdrawal_days: int | None = None,
        withdrawal_until: date | None = None,
        meat_withdrawal_days: int | None = None,
        recorded_by: UUID | None = None,
        protocol_id: UUID | None = None,
    ) -> HealthRecord:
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
            event_type=event_type,
            occurred_at=occurred_at,
            veterinarian=veterinarian,
            cost=cost,
            notes=notes,
            vaccine_name=vaccine_name,
            next_dose_date=next_dose_date,
            medication=medication,
            duration_days=duration_days,
            withdrawal_days=withdrawal_days,
            withdrawal_until=withdrawal_until,
            meat_withdrawal_days=meat_withdrawal_days,
            protocol_id=protocol_id,
            recorded_by=recorded_by,
            created_at=now,
            updated_at=now,
            version=1,
        )

    def recompute_withdrawal(self) -> None:
        """Derive `withdrawal_until` from this record's own fields."""
        self.withdrawal_until = compute_withdrawal_until(
            self.occurred_at, self.duration_days, self.withdrawal_days
        )

    @property
    def meat_withdrawal_until(self) -> date | None:
        """Last day the animal cannot go to slaughter for this record."""
        return compute_withdrawal_until(
            self.occurred_at, self.duration_days, self.meat_withdrawal_days
        )

    def bump_version(self) -> None:
        self.version += 1
        self.updated_at = datetime.now(UTC)
