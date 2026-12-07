from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from src.application.services.milk_quality import QualityRules


class BuyerCreate(BaseModel):
    name: str
    code: str | None = None
    contact: str | None = None
    is_active: bool = True
    quality_rules: QualityRules | None = None


class BuyerUpdate(BaseModel):
    """Partial update: only the fields sent are changed (`is_active` deactivates)."""

    name: str | None = Field(default=None, min_length=1, max_length=255)
    code: str | None = Field(default=None, max_length=64)
    contact: str | None = Field(default=None, max_length=255)
    is_active: bool | None = None
    #: Send null to remove the rules.
    quality_rules: QualityRules | None = None


class BuyerResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    code: str | None
    contact: str | None
    is_active: bool
    quality_rules: QualityRules | None = None
    created_at: datetime
    updated_at: datetime
    version: int = 1
