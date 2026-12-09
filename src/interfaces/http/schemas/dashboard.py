from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel


class DailyKPIsTrends(BaseModel):
    #: null when there was no milk the day before (no meaningful percentage).
    liters_vs_yesterday: str | None
    #: null for roles that may not see money.
    revenue_vs_yesterday: str | None = None
    average_vs_yesterday: str


class DailyKPIsResponse(BaseModel):
    date: date
    #: Everything produced that day (milk in withdrawal included).
    total_liters: Decimal
    #: Produced by cows in milk withdrawal (must be discarded).
    discarded_liters: Decimal = Decimal("0")
    #: total_liters - discarded_liters
    sellable_liters: Decimal = Decimal("0")
    #: Value of the sellable liters; null for roles that may not see money.
    total_revenue: Decimal | None = None
    average_per_animal: Decimal
    #: Animals in the herd (not sold, dead or culled).
    active_animals_count: int
    #: Distinct cows with a production that day.
    milked_today_count: int = 0
    trends: DailyKPIsTrends


class TopProducer(BaseModel):
    animal_id: UUID
    name: str
    tag: str
    today_liters: Decimal
    trend: Literal["up", "down", "stable"]
    trend_percentage: str
    primary_photo_url: str | None = None
    primary_photo_signed_url: str | None = None
    photos: list[dict] | None = None


class TopProducersResponse(BaseModel):
    top_producers: list[TopProducer]


class DashboardAlert(BaseModel):
    id: str
    type: Literal["health", "production", "price"]
    message: str
    priority: Literal["high", "medium", "low"]
    animal_id: UUID | None = None
    created_at: datetime
    # Additive: milk_withdrawal | treatment | vaccination, and its end/due date.
    kind: str | None = None
    until: date | None = None


class AlertsResponse(BaseModel):
    alerts: list[DashboardAlert]


class ShiftProgress(BaseModel):
    status: Literal["completed", "in_progress", "pending"]
    completed_at: datetime | None = None
    scheduled_at: datetime | None = None
    liters: Decimal


class DailyGoal(BaseModel):
    target_liters: Decimal
    current_liters: Decimal
    completion_percentage: Decimal


class DailyProgressResponse(BaseModel):
    date: date
    shifts: dict[str, ShiftProgress]  # "morning", "evening"
    daily_goal: DailyGoal


class WorkerProgress(BaseModel):
    animals_milked: int
    total_animals_assigned: int
    liters_recorded: Decimal
    current_shift: Literal["AM", "PM"]
    shift_start_time: datetime


class WorkerProgressResponse(BaseModel):
    today_progress: WorkerProgress


class VetHealthSummary(BaseModel):
    animals_in_treatment: int
    active_milk_withdrawals: int
    upcoming_vaccinations: int


class VetUrgentAlert(BaseModel):
    animal_id: UUID
    animal_name: str
    animal_tag: str
    alert_type: str
    message: str
    details: str
    priority: Literal["high", "medium", "low"]
    # Additive: withdrawal/treatment end or vaccination due date; source record.
    until: date | None = None
    record_id: UUID | None = None


class VetAlertsResponse(BaseModel):
    health_summary: VetHealthSummary
    urgent_alerts: list[VetUrgentAlert]


class AdminManagementOverview(BaseModel):
    monthly_profitability: str
    production_vs_goal: str
    pending_alerts: int
    upcoming_tasks: int


class AdminOverviewResponse(BaseModel):
    management_overview: AdminManagementOverview


# --- Reproduction Dashboard KPIs ---


class ReproductiveStatusBreakdown(BaseModel):
    pregnant: int
    open: int
    pending: int
    lost: int


class ServicesDistribution(BaseModel):
    one_service: int
    two_services: int
    three_plus_services: int


class MonthlyActivity(BaseModel):
    month: str
    straws_used: int
    cows_inseminated: int


class MonthlyTrend(BaseModel):
    month: str
    conception_rate: float
    insemination_count: int
    services_per_cow: float


class PostpartumAlert(BaseModel):
    animal_id: UUID
    animal_tag: str
    animal_name: str | None
    calving_date: date
    days_postpartum: int
    alert_level: str


class ReproductionPreviousPeriod(BaseModel):
    cows_inseminated: int
    straws_used: int
    services_per_cow: float
    pregnant_pct: float
    open_pct: float
    pending_pct: float
    conception_rate: float


class ReproductiveAnimalRowSchema(BaseModel):
    animal_id: UUID
    tag: str
    name: str | None
    days_postpartum: int | None
    last_calving_date: date | None
    days_pregnant: int | None = None
    expected_calving_date: date | None = None
    alert_level: str
    bucket: str
    situation_label: str
    last_event_type: str | None
    last_event_date: date | None
    last_insemination_id: UUID | None
    last_insemination_status: str | None
    method: str | None = None
    technician: str | None = None
    heat_detected: bool | None = None
    # Bull of the last insemination, so the list can show who served the cow
    sire_name: str | None = None
    sire_code: str | None = None
    labels: list[str] = []


class BucketCountsSchema(BaseModel):
    alertas: int = 0
    inseminadas: int = 0
    prenadas: int = 0
    vacias: int = 0
    sin_inseminar: int = 0
    todas: int = 0


class ReproductiveAnimalsResponse(BaseModel):
    items: list[ReproductiveAnimalRowSchema]
    total: int
    bucket_counts: BucketCountsSchema
    limit: int
    offset: int


class ReproductionKPIsResponse(BaseModel):
    cows_inseminated: int
    straws_used: int
    services_per_cow: float
    pregnant_pct: float
    open_pct: float
    pending_pct: float
    conception_rate: float
    status_breakdown: ReproductiveStatusBreakdown
    services_distribution: ServicesDistribution
    monthly_activity: list[MonthlyActivity]
    monthly_trends: list[MonthlyTrend]
    postpartum_alerts: list[PostpartumAlert]
    previous_period: ReproductionPreviousPeriod | None = None


# --- "Hoy" (today) ---

TodaySeverity = Literal["info", "warning", "critical"]


class TodayItemResponse(BaseModel):
    animal_id: UUID | None = None
    tag: str | None = None
    name: str | None = None
    detail: str
    severity: TodaySeverity
    due_date: date | None = None
    days: int | None = None
    insemination_id: UUID | None = None
    record_id: UUID | None = None
    protocol_id: UUID | None = None
    udder_test_id: UUID | None = None
    lactation_id: UUID | None = None
    device_id: UUID | None = None
    shift: str | None = None


class TodaySectionResponse(BaseModel):
    key: str
    title: str
    severity: TodaySeverity
    count: int
    items: list[TodayItemResponse]


class TodayResponse(BaseModel):
    date: date
    generated_at: datetime
    sections: list[TodaySectionResponse]


class DailySummarySection(BaseModel):
    key: str
    title: str
    severity: TodaySeverity
    count: int
    top: list[TodayItemResponse]


class DailySummaryMilk(BaseModel):
    date: date
    liters: Decimal
    discarded_liters: Decimal
    previous_liters: Decimal


class DailySummaryResponse(BaseModel):
    date: date
    farm_name: str
    milk: DailySummaryMilk
    sections: list[DailySummarySection]
    text: str
