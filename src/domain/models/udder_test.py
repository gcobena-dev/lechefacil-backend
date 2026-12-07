"""Udder (mastitis) tests: California Mastitis Test per quarter and/or SCC.

Classification of a cow, computed live from her tests (newest first):

- SANA: the latest test is negative (and the one before too, or none).
- INFECTADA: the latest test is positive and the previous one is not.
- CRONICA: the latest two tests are positive.
- CURADA: the latest test is negative and the previous one was positive.

A test is positive when any quarter scores 1, 2 or 3 in the CMT ("T", trace,
counts as negative) or the somatic cell count is >= 200 (thousands/mL).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from uuid import UUID, uuid4

QUARTERS = ("AI", "AD", "PI", "PD")  # anterior/posterior, izquierdo/derecho
CMT_SCORES = ("N", "T", "1", "2", "3")
CMT_POSITIVE = frozenset({"1", "2", "3"})
SCC_POSITIVE_THOUSANDS = 200
UDDER_METHODS = ("CMT", "CCS")


class UdderStatus:
    SANA = "SANA"
    INFECTADA = "INFECTADA"
    CRONICA = "CRONICA"
    CURADA = "CURADA"


UDDER_STATUSES = (UdderStatus.SANA, UdderStatus.INFECTADA, UdderStatus.CRONICA, UdderStatus.CURADA)


@dataclass(slots=True)
class UdderTest:
    id: UUID
    tenant_id: UUID
    animal_id: UUID
    tested_on: date
    method: str = "CMT"  # CMT | CCS
    quarters: dict[str, str | None] = field(default_factory=dict)  # {"AI": "N", ...}
    scc: int | None = None  # thousands of cells/mL
    notes: str | None = None
    recorded_by: UUID | None = None
    deleted_at: datetime | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    version: int = 1

    @classmethod
    def create(cls, tenant_id: UUID, animal_id: UUID, tested_on: date, **kw) -> UdderTest:
        return cls(id=uuid4(), tenant_id=tenant_id, animal_id=animal_id, tested_on=tested_on, **kw)

    @property
    def positive_quarters(self) -> list[str]:
        return [q for q in QUARTERS if (self.quarters.get(q) or "") in CMT_POSITIVE]

    @property
    def is_positive(self) -> bool:
        if self.positive_quarters:
            return True
        return self.scc is not None and self.scc >= SCC_POSITIVE_THOUSANDS

    def bump_version(self) -> None:
        self.version += 1
        self.updated_at = datetime.now(UTC)


def _newest_first(tests: Iterable[UdderTest]) -> list[UdderTest]:
    return sorted(tests, key=lambda t: (t.tested_on, t.created_at), reverse=True)


def classify_udder(tests: Iterable[UdderTest]) -> str | None:
    """Live classification of one cow from her tests (None without tests)."""
    ordered = _newest_first(t for t in tests if t.deleted_at is None)
    if not ordered:
        return None
    latest = ordered[0].is_positive
    previous = ordered[1].is_positive if len(ordered) > 1 else None
    if latest:
        return UdderStatus.CRONICA if previous else UdderStatus.INFECTADA
    return UdderStatus.CURADA if previous else UdderStatus.SANA
