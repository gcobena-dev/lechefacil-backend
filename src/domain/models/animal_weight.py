"""A weighing of an animal (scale, tape or estimate)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID, uuid4

WEIGHT_METHODS = ("BALANZA", "CINTA", "ESTIMADO")


@dataclass(slots=True)
class AnimalWeight:
    id: UUID
    tenant_id: UUID
    animal_id: UUID
    date: date
    weight_kg: Decimal
    method: str = "BALANZA"
    notes: str | None = None
    recorded_by: UUID | None = None
    deleted_at: datetime | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    version: int = 1

    @classmethod
    def create(
        cls, tenant_id: UUID, animal_id: UUID, day: date, weight_kg: Decimal, **kw
    ) -> AnimalWeight:
        return cls(
            id=uuid4(),
            tenant_id=tenant_id,
            animal_id=animal_id,
            date=day,
            weight_kg=weight_kg,
            **kw,
        )

    def bump_version(self) -> None:
        self.version += 1
        self.updated_at = datetime.now(UTC)
