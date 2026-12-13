from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from src.application.services.milk_quality import QualityRules

ContactRole = Literal["MILK", "LIVESTOCK", "SUPPLIER"]


class BuyerCreate(BaseModel):
    name: str
    code: str | None = None
    contact: str | None = None
    is_active: bool = True
    quality_rules: QualityRules | None = None
    #: Milk buyer (default), buyer of animals, supplier of animals.
    roles: list[ContactRole] = Field(default_factory=lambda: ["MILK"], min_length=1)


class BuyerUpdate(BaseModel):
    """Partial update: only the fields sent are changed (`is_active` deactivates)."""

    name: str | None = Field(default=None, min_length=1, max_length=255)
    code: str | None = Field(default=None, max_length=64)
    contact: str | None = Field(default=None, max_length=255)
    is_active: bool | None = None
    #: Send null to remove the rules.
    quality_rules: QualityRules | None = None
    roles: list[ContactRole] | None = Field(default=None, min_length=1)


class BuyerResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    code: str | None
    contact: str | None
    is_active: bool
    quality_rules: QualityRules | None = None
    roles: list[str] = Field(default_factory=lambda: ["MILK"])
    created_at: datetime
    updated_at: datetime
    version: int = 1
