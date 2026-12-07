"""Phase 4 analysis responses (all computed live)."""

from __future__ import annotations

from datetime import date

from pydantic import BaseModel


class AvgDays(BaseModel):
    avg_days: float | None
    count: int


class ServicesPerConception(BaseModel):
    value: float | None
    services: int  # resolved services (CONFIRMED + OPEN + LOST)
    conceptions: int  # CONFIRMED


class ConceptionRateGroup(BaseModel):
    key: str | None  # sire_catalog_id / normalized technician; null = none recorded
    label: str
    services: int
    confirmed: int
    rate_pct: float | None


class HeatCycleRow(BaseModel):
    start: date
    end: date
    eligible: int
    bred: int
    pregnant: int
    counts_for_pregnancy_rate: bool


class RateSummary(BaseModel):
    value_pct: float | None
    eligible: int
    count: int  # bred (HDR) or pregnant (PR)
    cycles: int


class ExtendedReproductionKPIsResponse(BaseModel):
    date_from: date
    date_to: date
    vwp_days: int
    calving_interval: AvgDays
    days_open: AvgDays
    services_per_conception: ServicesPerConception
    conception_rate_pct: float | None
    conception_by_sire: list[ConceptionRateGroup]
    conception_by_technician: list[ConceptionRateGroup]
    heat_detection_rate: RateSummary
    pregnancy_rate_21d: RateSummary
    cycles: list[HeatCycleRow]
