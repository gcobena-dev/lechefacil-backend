from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from uuid import UUID, uuid4

#: What a contact is to the farm: buys its milk, buys its animals, sells it animals.
CONTACT_ROLES = ("MILK", "LIVESTOCK", "SUPPLIER")


@dataclass(slots=True)
class Buyer:
    id: UUID
    tenant_id: UUID
    name: str
    code: str | None = None
    contact: str | None = None
    is_active: bool = True
    #: Quality payment rules (see application.services.milk_quality.QualityRules)
    quality_rules: dict | None = None
    roles: list[str] = field(default_factory=lambda: ["MILK"])
    deleted_at: datetime | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    version: int = 1

    @classmethod
    def create(
        cls,
        *,
        tenant_id: UUID,
        name: str,
        code: str | None = None,
        contact: str | None = None,
        is_active: bool = True,
        quality_rules: dict | None = None,
        roles: list[str] | None = None,
    ) -> Buyer:
        now = datetime.now(UTC)
        return cls(
            id=uuid4(),
            tenant_id=tenant_id,
            name=name,
            code=code,
            contact=contact,
            is_active=is_active,
            quality_rules=quality_rules,
            roles=list(roles) if roles else ["MILK"],
            created_at=now,
            updated_at=now,
            version=1,
        )
