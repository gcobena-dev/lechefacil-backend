"""Udder classification of the herd, computed live from the udder tests."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from uuid import UUID

from src.domain.models.udder_test import UDDER_STATUSES, UdderTest, classify_udder


@dataclass(slots=True)
class AnimalUdderStatus:
    animal_id: UUID
    classification: str | None
    last_test: UdderTest | None
    tests_count: int
    tests: list[UdderTest] = field(default_factory=list)  # newest first


def summarize_udder(tests: list[UdderTest]) -> dict[UUID, AnimalUdderStatus]:
    by_animal: dict[UUID, list[UdderTest]] = {}
    for t in tests:
        by_animal.setdefault(t.animal_id, []).append(t)
    out: dict[UUID, AnimalUdderStatus] = {}
    for animal_id, items in by_animal.items():
        items.sort(key=lambda t: (t.tested_on, t.created_at), reverse=True)
        out[animal_id] = AnimalUdderStatus(
            animal_id=animal_id,
            classification=classify_udder(items),
            last_test=items[0],
            tests_count=len(items),
            tests=items,
        )
    return out


def count_by_classification(statuses) -> dict[str, int]:
    counts = Counter(s.classification for s in statuses if s.classification)
    return {k: counts.get(k, 0) for k in UDDER_STATUSES}


async def load_udder_status(
    uow,
    tenant_id: UUID,
    *,
    animal_ids: list[UUID] | None = None,
    on_date: date | None = None,
) -> dict[UUID, AnimalUdderStatus]:
    """Classification per animal with tests on or before `on_date` (one query)."""
    tests = await uow.udder_tests.list(tenant_id, animal_ids=animal_ids, date_to=on_date)
    return summarize_udder(tests)
