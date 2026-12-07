"""Phase 4 analysis responses (all computed live)."""

from __future__ import annotations

from datetime import date as DtDate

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
    start: DtDate
    end: DtDate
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
    date_from: DtDate
    date_to: DtDate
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


class CurvePoint(BaseModel):
    date: DtDate
    dim: int
    liters: float
    sellable_liters: float
    discarded_liters: float
    fitted_liters: float | None = None


class FittedPoint(BaseModel):
    dim: int
    liters: float


class CurvePeak(BaseModel):
    date: DtDate
    dim: int
    liters: float


class WoodParams(BaseModel):
    a: float
    b: float
    c: float
    r2: float
    peak_dim: int


class Projection305(BaseModel):
    liters: float | None
    method: str  # actual | wood | extension | none
    confidence: str | None  # high | medium | low
    wood: WoodParams | None = None


class LactationCurveResponse(BaseModel):
    lactation_id: str
    animal_id: str
    number: int
    start_date: DtDate
    end_date: DtDate | None
    status: str
    current_dim: int | None
    recorded_days: int
    total_liters: float
    sellable_liters: float
    discarded_liters: float
    average_daily_liters: float | None
    peak: CurvePeak | None
    projection_305: Projection305
    points: list[CurvePoint]
    fitted_curve: list[FittedPoint]  # Wood curve every 5 DIM (1..305), empty without fit


class LowProducerItem(BaseModel):
    rank: int
    animal_id: str
    tag: str
    name: str | None
    lactation_id: str | None
    lactation_number: int | None
    days_in_milk: int
    repro_status: str | None
    recent_avg_liters: float
    recent_days: int
    peer_avg_liters: float
    peers: int
    peer_scope: str  # similar_dim | herd
    ratio: float
    change_pct: int
    projected_305: float | None
    projection_method: str | None
    reason: str


class LowProducersResponse(BaseModel):
    date: DtDate
    total: int  # cows in milk with enough recent data
    items: list[LowProducerItem]
