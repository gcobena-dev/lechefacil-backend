from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class BuyerCreate(BaseModel):
    name: str
    code: str | None = None
    contact: str | None = None
    is_active: bool = True


class BuyerUpdate(BaseModel):
    """Partial update: only the fields sent are changed (`is_active` deactivates)."""

    name: str | None = Field(default=None, min_length=1, max_length=255)
    code: str | None = Field(default=None, max_length=64)
    contact: str | None = Field(default=None, max_length=255)
    is_active: bool | None = None


class BuyerResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    code: str | None
    contact: str | None
    is_active: bool
    created_at: datetime
    updated_at: datetime
    version: int = 1
