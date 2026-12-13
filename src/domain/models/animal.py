from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from uuid import UUID, uuid4


@dataclass(slots=True)
class Animal:
    id: UUID
    tenant_id: UUID
    tag: str
    name: str | None = None
    breed: str | None = None
    breed_variant: str | None = None
    breed_id: UUID | None = None
    birth_date: date | None = None
    lot: str | None = None
    current_lot_id: UUID | None = None
    status_id: UUID | None = None
    photo_url: str | None = None
    labels: list[str] = field(default_factory=list)

    # Genealogy fields
    sex: str | None = None
    dam_id: UUID | None = None
    sire_id: UUID | None = None
    sire_catalog_id: UUID | None = None
    external_sire_code: str | None = None
    external_sire_registry: str | None = None
    #: LECHE | CARNE | DOBLE; None = the farm's default (see services/growth).
    purpose: str | None = None

    # Disposition fields
    disposition_at: datetime | None = None
    disposition_reason: str | None = None

    # Milk withdrawal is not stored here: it is computed live from the
    # health records (see HealthRecordsSQLAlchemyRepository.withdrawals_by_animal).

    deleted_at: datetime | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    version: int = 1

    @classmethod
    def create(
        cls,
        tenant_id: UUID,
        tag: str,
        name: str | None = None,
        breed: str | None = None,
        breed_variant: str | None = None,
        breed_id: UUID | None = None,
        birth_date: date | None = None,
        lot: str | None = None,
        current_lot_id: UUID | None = None,
        status_id: UUID | None = None,
        photo_url: str | None = None,
        labels: list[str] | None = None,
        sex: str | None = None,
        dam_id: UUID | None = None,
        sire_id: UUID | None = None,
        sire_catalog_id: UUID | None = None,
        external_sire_code: str | None = None,
        external_sire_registry: str | None = None,
        purpose: str | None = None,
    ) -> Animal:
        now = datetime.now(UTC)
        return cls(
            id=uuid4(),
            tenant_id=tenant_id,
            tag=tag,
            name=name,
            breed=breed,
            breed_variant=breed_variant,
            breed_id=breed_id,
            birth_date=birth_date,
            lot=lot,
            current_lot_id=current_lot_id,
            status_id=status_id,
            photo_url=photo_url,
            labels=labels or [],
            sex=sex,
            dam_id=dam_id,
            sire_id=sire_id,
            sire_catalog_id=sire_catalog_id,
            external_sire_code=external_sire_code,
            external_sire_registry=external_sire_registry,
            purpose=purpose,
            created_at=now,
            updated_at=now,
            version=1,
        )

    def bump_version(self) -> None:
        self.version += 1
        self.updated_at = datetime.now(UTC)
