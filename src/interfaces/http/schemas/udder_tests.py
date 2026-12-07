from __future__ import annotations

from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, model_validator

CmtScore = Literal["N", "T", "1", "2", "3"]
UdderMethod = Literal["CMT", "CCS"]
UdderClassification = Literal["SANA", "INFECTADA", "CRONICA", "CURADA"]


class UdderQuarters(BaseModel):
    """CMT per quarter: AI/AD = front left/right, PI/PD = rear left/right."""

    AI: CmtScore | None = None
    AD: CmtScore | None = None
    PI: CmtScore | None = None
    PD: CmtScore | None = None


class UdderTestCreate(BaseModel):
    animal_id: UUID
    tested_on: date
    method: UdderMethod = "CMT"
    quarters: UdderQuarters = Field(default_factory=UdderQuarters)
    scc: int | None = Field(default=None, ge=0, description="Thousands of cells/mL")
    notes: str | None = None

    @model_validator(mode="after")
    def _needs_a_result(self):
        if self.scc is None and not any(self.quarters.model_dump().values()):
            raise ValueError("Give at least one quarter score or the cell count (scc)")
        return self


class UdderTestUpdate(BaseModel):
    tested_on: date | None = None
    method: UdderMethod | None = None
    quarters: UdderQuarters | None = None
    scc: int | None = Field(default=None, ge=0)
    notes: str | None = None


class UdderTestResponse(BaseModel):
    id: UUID
    animal_id: UUID
    tested_on: date
    method: str
    quarters: UdderQuarters
    scc: int | None
    notes: str | None
    positive: bool
    positive_quarters: list[str]
    recorded_by: UUID | None
    created_at: datetime
    updated_at: datetime
    version: int


class UdderAnimal(BaseModel):
    id: UUID
    tag: str
    name: str | None = None


class AnimalUdderTestsResponse(BaseModel):
    animal_id: UUID
    classification: UdderClassification | None
    items: list[UdderTestResponse]


class HerdUdderItem(BaseModel):
    animal: UdderAnimal
    classification: UdderClassification
    last_test: UdderTestResponse
    tests_count: int


class HerdUdderResponse(BaseModel):
    date: date
    summary: dict[str, int]  # SANA, INFECTADA, CRONICA, CURADA
    total: int
    items: list[HerdUdderItem]
