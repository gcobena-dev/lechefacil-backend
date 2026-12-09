from __future__ import annotations

from datetime import date
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


class ParentRefResponse(BaseModel):
    kind: Literal["animal", "catalog", "external"]
    id: UUID | None
    label: str


class OffspringItem(BaseModel):
    id: UUID
    tag: str
    name: str | None
    sex: str | None
    birth_date: date | None
    status_code: str | None
    status: str | None
    via: Literal["DAM", "SIRE"]
    other_parent: ParentRefResponse | None
    children: int = Field(description="Offspring of this animal (next generation)")


class OffspringSummary(BaseModel):
    total: int
    females: int
    males: int
    in_herd: int
    sold: int
    dead: int
    culled: int
    grandchildren: int


class OffspringResponse(BaseModel):
    summary: OffspringSummary
    items: list[OffspringItem]


class AncestorNode(BaseModel):
    kind: Literal["animal", "catalog", "external"]
    id: UUID | None
    label: str
    animal_id: UUID | None = Field(default=None, description="Catalog bull born in the herd")
    dam: AncestorNode | None = None
    sire: AncestorNode | None = None


class AncestryResponse(BaseModel):
    dam: AncestorNode | None
    sire: AncestorNode | None


class LinkOffspringRequest(BaseModel):
    animal_ids: list[UUID] = Field(min_length=1, max_length=500)


SkipReason = Literal[
    "not_found",
    "already_linked",
    "would_loop",
    "has_other_parent",
    "born_before_parent",
    "changed_meanwhile",
]


class SkippedChild(BaseModel):
    animal_id: UUID
    reason: SkipReason


class LinkOffspringResponse(BaseModel):
    linked: int
    skipped: list[SkippedChild]


class SiblingItem(OffspringItem):
    relation: Literal["FULL", "MATERNAL", "PATERNAL"]


class SiblingsResponse(BaseModel):
    items: list[SiblingItem]


class DaughterProduction(BaseModel):
    id: UUID
    tag: str
    name: str | None
    milking_days: int
    avg_liters: float
    expected_liters: float = Field(description="Herd average at her same lactation stages")
    index: float = Field(description="avg / expected - 1 (0.12 = 12 % more than the herd)")
    last_dim: int
    first_lactation: bool


class ProgenyProductionResponse(BaseModel):
    date_from: date
    date_to: date
    daughters_with_data: int
    avg_liters: float | None
    expected_liters: float | None
    index: float | None
    low_confidence: bool
    herd_avg_liters: float | None
    min_milking_days: int
    daughters: list[DaughterProduction]


MetricKey = Literal[
    "semen_conception",
    "pregnancy_loss",
    "heifer_conception",
    "cow_conception",
    "days_open",
    "age_first_calving_months",
    "still_in_herd",
]


class ProgenyMetric(BaseModel):
    key: MetricKey
    group: Literal["services", "daughters"]
    better: Literal["lower", "higher", "neutral"]
    value: float | None
    n: int
    herd_value: float | None
    herd_n: int
    low_confidence: bool
    detail: dict | None = None


class ProgenyMetricsResponse(BaseModel):
    metrics: list[ProgenyMetric]


class SireMilk(BaseModel):
    daughters_with_data: int
    avg_liters: float | None
    expected_liters: float | None
    index: float | None
    low_confidence: bool


class SireReportRow(BaseModel):
    label: str
    sire_catalog_id: UUID | None
    animal_id: UUID | None
    offspring: int
    daughters: int
    milk: SireMilk | None
    metrics: list[ProgenyMetric]


class SiresReportResponse(BaseModel):
    min_n: int
    herd: list[ProgenyMetric]
    rows: list[SireReportRow]
