"""Potreraje: paying for pasture away from the farm.

Two kinds of agreement:

- PER_HEAD: a price per animal per month (e.g. $12-15). Which animals are out on
  that pasture, and from when to when, are the contract's *stays*.
- LEASE: a plot rented for a total amount over a period (e.g. 2-3 years).

Neither is stored as a monthly expense: the margin report accrues each month's
share live from these records (see services/grazing.py).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID, uuid4

GRAZING_CATEGORY = "POTRERAJE"
GRAZING_KINDS = ("PER_HEAD", "LEASE")


@dataclass(slots=True)
class GrazingContract:
    id: UUID
    tenant_id: UUID
    kind: str
    name: str
    start_date: date
    end_date: date | None = None
    rate_per_head: Decimal | None = None  # PER_HEAD: per animal per month
    total_amount: Decimal | None = None  # LEASE: for the whole period
    notes: str | None = None
    recorded_by: UUID | None = None
    deleted_at: datetime | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    version: int = 1

    @classmethod
    def create(cls, tenant_id: UUID, kind: str, name: str, start_date: date, **kw):
        return cls(
            id=uuid4(), tenant_id=tenant_id, kind=kind, name=name, start_date=start_date, **kw
        )

    def bump_version(self) -> None:
        self.version += 1
        self.updated_at = datetime.now(UTC)


@dataclass(slots=True)
class GrazingStay:
    """One animal on a PER_HEAD pasture, from `start_date` to `end_date` (open: still there)."""

    id: UUID
    tenant_id: UUID
    contract_id: UUID
    animal_id: UUID
    start_date: date
    end_date: date | None = None
    deleted_at: datetime | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    @classmethod
    def create(cls, tenant_id: UUID, contract_id: UUID, animal_id: UUID, start_date: date, **kw):
        return cls(
            id=uuid4(),
            tenant_id=tenant_id,
            contract_id=contract_id,
            animal_id=animal_id,
            start_date=start_date,
            **kw,
        )
