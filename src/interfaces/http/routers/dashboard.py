from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request

from src.application.errors import PermissionDenied
from src.domain.value_objects.owner_type import OwnerType
from src.infrastructure.auth.context import AuthContext
from src.interfaces.http.deps import get_auth_context, get_uow
from src.interfaces.http.schemas.dashboard import (
    AdminOverviewResponse,
    AlertsResponse,
    DailyKPIsResponse,
    DailyProgressResponse,
    DailySummaryMilk,
    DailySummaryResponse,
    DailySummarySection,
    ReproductionKPIsResponse,
    ReproductiveAnimalsResponse,
    TodayItemResponse,
    TodayResponse,
    TodaySectionResponse,
    TopProducersResponse,
    VetAlertsResponse,
    WorkerProgressResponse,
)
from src.utils.datetime_tz import local_today

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


def _item_response(item) -> TodayItemResponse:
    return TodayItemResponse(
        animal_id=item.animal_id,
        tag=item.tag,
        name=item.name,
        detail=item.detail,
        severity=item.severity,
        due_date=item.due_date,
        days=item.days,
        insemination_id=item.insemination_id,
        record_id=item.record_id,
        protocol_id=item.protocol_id,
        udder_test_id=item.udder_test_id,
        lactation_id=item.lactation_id,
        device_id=item.device_id,
        shift=item.shift,
    )


@router.get("/today", response_model=TodayResponse)
async def get_today(
    date_param: date | None = Query(None, alias="date"),
    format: Literal["json", "xlsx"] = Query("json"),
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
) -> TodayResponse:
    """What has to be done on the day, by section (see services/today.py)."""
    from src.application.services.today import build_today

    on_date = date_param or local_today()
    result = await build_today(uow, context.tenant_id, on_date)
    if format == "xlsx":
        from src.infrastructure.export.xlsx import xlsx_response
        from src.interfaces.http.exports import today_sheet

        return xlsx_response(f"hoy_{on_date.isoformat()}", [today_sheet(result.sections)])
    return TodayResponse(
        date=on_date,
        generated_at=datetime.now(UTC),
        sections=[
            TodaySectionResponse(
                key=s.key,
                title=s.title,
                severity=s.severity,
                count=s.count,
                items=[_item_response(i) for i in s.items],
            )
            for s in result.sections
        ],
    )


@router.get("/daily-summary", response_model=DailySummaryResponse)
async def get_daily_summary(
    date_param: date | None = Query(None, alias="date"),
    top: int = Query(5, ge=0, le=50, description="Items per section in `top`"),
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
) -> DailySummaryResponse:
    """The day's sections in short plus a WhatsApp-ready text (Spanish)."""
    from src.application.services.daily_summary import build_daily_summary, summary_title

    on_date = date_param or local_today()
    summary = await build_daily_summary(uow, context.tenant_id, on_date)
    return DailySummaryResponse(
        date=on_date,
        farm_name=summary.farm_name,
        milk=DailySummaryMilk(
            date=summary.milk.day,
            liters=summary.milk.liters.quantize(Decimal("0.01")),
            discarded_liters=summary.milk.discarded.quantize(Decimal("0.01")),
            previous_liters=summary.milk.previous_liters.quantize(Decimal("0.01")),
        ),
        sections=[
            DailySummarySection(
                key=s.key,
                title=summary_title(s),
                severity=s.severity,
                count=s.count,
                top=[_item_response(i) for i in s.items[:top]],
            )
            for s in summary.sections
        ],
        text=summary.text,
    )


def trend_vs_yesterday(current, previous, *, none_if_no_base: bool = False) -> str | None:
    """ "+12.5%" / "-3.0%" change vs the day before.

    With nothing the day before there is no percentage: None when
    `none_if_no_base`, else the historical "+100%" / "0%".
    """
    current = Decimal(str(current)) if current is not None else Decimal("0")
    previous = Decimal(str(previous)) if previous is not None else Decimal("0")
    if previous == 0:
        if none_if_no_base:
            return None
        return "+100%" if current > 0 else "0%"
    change = ((current - previous) / previous) * 100
    return f"{'+' if change >= 0 else ''}{change:.1f}%"


@router.get("/daily-kpis", response_model=DailyKPIsResponse)
async def get_daily_kpis(
    date_param: date = Query(alias="date", default_factory=lambda: local_today()),
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
) -> DailyKPIsResponse:
    """KPIs of the day. Milk of cows in withdrawal is reported apart.

    - total_liters: everything produced (withdrawal included);
    - discarded_liters: produced by cows in milk withdrawal that day;
    - sellable_liters = total_liters - discarded_liters;
    - total_revenue: value of the sellable liters only;
    - active_animals_count: animals in the herd (not sold/dead/culled);
    - milked_today_count: distinct cows with a production that day.
    """
    from datetime import timedelta

    from src.application.services.milk_withdrawal import load_withdrawal_spans, milk_by_day

    yesterday = date_param - timedelta(days=1)
    productions = await uow.milk_productions.list(
        context.tenant_id, date_from=yesterday, date_to=date_param, animal_id=None
    )
    spans = await load_withdrawal_spans(
        uow,
        context.tenant_id,
        yesterday,
        date_param,
        {p.animal_id for p in productions if p.animal_id},
    )
    by_day = milk_by_day(productions, spans)
    today_milk = by_day.get(date_param)
    prev_milk = by_day.get(yesterday)

    def cows(day: date) -> int:
        return len({p.animal_id for p in productions if p.date == day and p.animal_id})

    milked_today = cows(date_param)
    milked_yesterday = cows(yesterday)
    total_liters = today_milk.produced if today_milk else Decimal("0")
    discarded = today_milk.discarded if today_milk else Decimal("0")
    total_revenue = today_milk.sellable_amount if today_milk else Decimal("0")
    yesterday_liters = prev_milk.produced if prev_milk else Decimal("0")
    yesterday_revenue = prev_milk.sellable_amount if prev_milk else Decimal("0")

    average_per_animal = total_liters / milked_today if milked_today else Decimal("0")
    yesterday_avg = yesterday_liters / milked_yesterday if milked_yesterday else Decimal("0")
    active_animals_count = await uow.animals.count(context.tenant_id, is_active=True)

    from src.interfaces.http.schemas.dashboard import DailyKPIsTrends

    trends = DailyKPIsTrends(
        # No milk yesterday: no meaningful % (was "+100%"); the app shows "—".
        liters_vs_yesterday=trend_vs_yesterday(
            total_liters, yesterday_liters, none_if_no_base=True
        ),
        revenue_vs_yesterday=(
            trend_vs_yesterday(total_revenue, yesterday_revenue)
            if context.role.can_see_money()
            else None
        ),
        average_vs_yesterday=trend_vs_yesterday(average_per_animal, yesterday_avg),
    )

    def quant(x):
        return Decimal(str(x)).quantize(Decimal("0.01"))

    return DailyKPIsResponse(
        date=date_param,
        total_liters=quant(total_liters),
        discarded_liters=quant(discarded),
        sellable_liters=quant(total_liters - discarded),
        # Income only for the roles that may see money
        total_revenue=quant(total_revenue) if context.role.can_see_money() else None,
        average_per_animal=quant(average_per_animal),
        active_animals_count=active_animals_count,
        milked_today_count=milked_today,
        trends=trends,
    )


@router.get("/top-producers", response_model=TopProducersResponse)
async def get_top_producers(
    request: Request,
    date_param: date = Query(alias="date", default_factory=lambda: local_today()),
    limit: int = Query(default=5, le=20),
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
) -> TopProducersResponse:
    """Animals that gave the most milk on a day."""
    # Get today's production data grouped by animal
    productions = await uow.milk_productions.list(
        context.tenant_id,
        date_from=date_param,
        date_to=date_param,
        animal_id=None,  # All animals
    )

    # Group by animal
    animal_production = {}
    for prod in productions:
        if prod.animal_id:
            if prod.animal_id not in animal_production:
                animal_production[prod.animal_id] = Decimal("0")
            animal_production[prod.animal_id] += prod.volume_l

    # Get yesterday's data for trends
    from datetime import timedelta

    yesterday = date_param - timedelta(days=1)
    yesterday_productions = await uow.milk_productions.list(
        context.tenant_id,
        date_from=yesterday,
        date_to=yesterday,
        animal_id=None,  # All animals
    )

    yesterday_animal_production = {}
    for prod in yesterday_productions:
        if prod.animal_id:
            if prod.animal_id not in yesterday_animal_production:
                yesterday_animal_production[prod.animal_id] = Decimal("0")
            yesterday_animal_production[prod.animal_id] += prod.volume_l

    # Get animal details
    animals_data = await uow.animals.list(context.tenant_id)
    animals_dict = {animal.id: animal for animal in animals_data}
    storage_svc = getattr(getattr(request.app, "state", None), "storage_service", None)

    # Create top producers list
    from src.interfaces.http.schemas.dashboard import TopProducer

    top_producers = []

    # Sort by production descending
    sorted_animals = sorted(animal_production.items(), key=lambda x: x[1], reverse=True)[:limit]

    for animal_id, today_liters in sorted_animals:
        animal = animals_dict.get(animal_id)
        if not animal:
            continue

        yesterday_liters = yesterday_animal_production.get(animal_id, Decimal("0"))

        # Calculate trend
        if yesterday_liters == 0:
            trend = "up" if today_liters > 0 else "stable"
            trend_percentage = "+100%" if today_liters > 0 else "0%"
        else:
            change = ((today_liters - yesterday_liters) / yesterday_liters) * 100
            if change > 2:
                trend = "up"
            elif change < -2:
                trend = "down"
            else:
                trend = "stable"
            trend_percentage = f"{'+' if change >= 0 else ''}{change:.1f}%"

        # Two decimals for liters
        today_liters_q = (
            today_liters.quantize(Decimal("0.01"))
            if isinstance(today_liters, Decimal)
            else today_liters
        )

        attachments = await uow.attachments.list_for_owner(
            context.tenant_id, OwnerType.ANIMAL, animal_id
        )
        signed_url: str | None = None
        primary = next((a for a in attachments if getattr(a, "is_primary", False)), None)
        if primary and storage_svc:
            try:
                signed_url = await storage_svc.get_public_url(primary.storage_key)
            except Exception:
                signed_url = None
        photos_payload = []
        for att in attachments:
            att_signed = None
            if storage_svc:
                try:
                    att_signed = await storage_svc.get_public_url(att.storage_key)
                except Exception:
                    att_signed = None
            photos_payload.append(
                {
                    "url": att.storage_key,
                    "signed_url": att_signed,
                    "is_primary": getattr(att, "is_primary", False),
                }
            )

        top_producers.append(
            TopProducer(
                animal_id=animal_id,
                name=animal.name,
                tag=animal.tag,
                today_liters=today_liters_q,
                trend=trend,
                trend_percentage=trend_percentage,
                primary_photo_url=primary.storage_key if primary else None,
                primary_photo_signed_url=signed_url,
                photos=photos_payload or None,
            )
        )

    return TopProducersResponse(top_producers=top_producers)


@router.get("/daily-progress", response_model=DailyProgressResponse)
async def get_daily_progress(
    date_param: date = Query(alias="date", default_factory=lambda: local_today()),
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
) -> DailyProgressResponse:
    """Progress of the milkings of a day."""
    # Get productions for the day
    productions = await uow.milk_productions.list(
        context.tenant_id,
        date_from=date_param,
        date_to=date_param,
        animal_id=None,  # All animals
    )

    # Separate by shifts. Prefer recorded shift (AM/PM) over hour heuristic.
    morning_liters = Decimal("0")
    evening_liters = Decimal("0")
    morning_completed_at = None
    evening_completed_at = None

    for prod in productions:
        shift_val = (getattr(prod, "shift", None) or "").upper()
        if shift_val == "AM":
            morning_liters += prod.volume_l
            if not morning_completed_at or prod.date_time > morning_completed_at:
                morning_completed_at = prod.date_time
        elif shift_val == "PM":
            evening_liters += prod.volume_l
            if not evening_completed_at or prod.date_time > evening_completed_at:
                evening_completed_at = prod.date_time
        else:
            # Fallback to time-based heuristic if shift missing/unknown
            if prod.date_time.hour < 12:
                morning_liters += prod.volume_l
                if not morning_completed_at or prod.date_time > morning_completed_at:
                    morning_completed_at = prod.date_time
            else:
                evening_liters += prod.volume_l
                if not evening_completed_at or prod.date_time > evening_completed_at:
                    evening_completed_at = prod.date_time

    from src.interfaces.http.schemas.dashboard import ShiftProgress

    # Determine shift status
    current_time = datetime.now(UTC)
    morning_status = (
        "completed"
        if morning_liters > 0
        else ("in_progress" if 6 <= current_time.hour < 12 else "pending")
    )
    evening_status = (
        "completed"
        if evening_liters > 0
        else ("in_progress" if 12 <= current_time.hour < 22 else "pending")
    )

    shifts = {
        "morning": ShiftProgress(
            status=morning_status,
            completed_at=morning_completed_at,
            scheduled_at=datetime.combine(date_param, datetime.min.time().replace(hour=6)).replace(
                tzinfo=UTC
            ),
            liters=morning_liters,
        ),
        "evening": ShiftProgress(
            status=evening_status,
            completed_at=evening_completed_at,
            scheduled_at=datetime.combine(date_param, datetime.min.time().replace(hour=18)).replace(
                tzinfo=UTC
            ),
            liters=evening_liters,
        ),
    }

    # Compute dynamic daily goal based on liters-per-cow average
    from collections import defaultdict
    from datetime import timedelta

    window_days = 30
    window_start = date_param - timedelta(days=window_days)
    recent_productions = await uow.milk_productions.list(
        context.tenant_id,
        date_from=window_start,
        date_to=date_param,
        animal_id=None,
    )

    # Group production by day: {date: {total_liters, distinct_animals}}
    daily_stats: dict = defaultdict(lambda: {"liters": Decimal("0"), "animals": set()})
    for p in recent_productions:
        daily_stats[p.date]["liters"] += p.volume_l
        if p.animal_id:
            daily_stats[p.date]["animals"].add(p.animal_id)

    # Compute liters/cow per day (only days with identified animals)
    daily_avg_per_cow: list[Decimal] = []
    for _day, stats in daily_stats.items():
        n_animals = len(stats["animals"])
        if n_animals > 0:
            daily_avg_per_cow.append(stats["liters"] / Decimal(n_animals))

    avg_liters_per_cow = (
        sum(daily_avg_per_cow) / Decimal(len(daily_avg_per_cow))
        if daily_avg_per_cow
        else Decimal("0")
    )

    # Cows milked today
    cows_today = len({p.animal_id for p in productions if p.animal_id})

    # Target = avg_liters_per_cow × cows_today (fallback to avg alone if no cows yet today)
    target_liters = (
        avg_liters_per_cow * Decimal(cows_today) if cows_today > 0 else avg_liters_per_cow
    )

    current_liters = morning_liters + evening_liters
    completion_percentage = (
        (current_liters / target_liters * 100) if target_liters > 0 else Decimal("0")
    )

    from src.interfaces.http.schemas.dashboard import DailyGoal

    def quant(x):
        return x.quantize(Decimal("0.01")) if isinstance(x, Decimal) else x

    daily_goal = DailyGoal(
        target_liters=quant(target_liters),
        current_liters=quant(current_liters),
        completion_percentage=quant(completion_percentage),
    )

    return DailyProgressResponse(
        date=date_param,
        shifts=shifts,
        daily_goal=daily_goal,
    )


@router.get("/alerts", response_model=AlertsResponse)
async def get_alerts(
    priority: Literal["all", "high", "medium", "low"] = Query(default="all"),
    date_param: date = Query(alias="date", default_factory=lambda: local_today()),
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
) -> AlertsResponse:
    """Live health alerts: milk withdrawals, ongoing treatments, due vaccinations."""
    from src.application.services.health_alerts import collect_health_alerts
    from src.interfaces.http.schemas.dashboard import DashboardAlert

    now = datetime.now(UTC)
    alerts = [
        DashboardAlert(
            id=a.id,
            type="health",
            message=a.message,
            priority=a.priority,
            animal_id=a.animal.id,
            created_at=a.record.created_at or now,
            kind=a.kind,
            until=a.until,
        )
        for a in await collect_health_alerts(uow, context.tenant_id, date_param)
    ]
    if priority != "all":
        alerts = [alert for alert in alerts if alert.priority == priority]
    return AlertsResponse(alerts=alerts)


@router.get("/worker-progress", response_model=WorkerProgressResponse)
async def get_worker_progress(
    user_id: UUID | None = Query(default=None),
    date_param: date = Query(alias="date", default_factory=lambda: local_today()),
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
) -> WorkerProgressResponse:
    """Milk recorded by one user on a day (by default, the caller).

    Workers only see their own progress; admins and managers may ask for anyone.
    """
    from src.application.errors import PermissionDenied
    from src.application.services.milk_productions import shift_start_local
    from src.domain.value_objects.role import Role
    from src.interfaces.http.schemas.dashboard import WorkerProgress
    from src.utils.datetime_tz import DEFAULT_TZ

    target = user_id or context.user_id
    if target != context.user_id and context.role not in (Role.ADMIN, Role.MANAGER):
        raise PermissionDenied("Only admins and managers can see other users' progress")

    productions = await uow.milk_productions.list(
        context.tenant_id,
        date_from=date_param,
        date_to=date_param,
        animal_id=None,
        recorded_by=target,
    )
    animals_milked = len({p.animal_id for p in productions if p.animal_id})
    total_animals_assigned = await uow.animals.count(context.tenant_id, is_active=True)
    liters_recorded = sum((p.volume_l for p in productions), Decimal("0"))

    current_shift = "AM" if datetime.now(DEFAULT_TZ).hour < 12 else "PM"
    today_progress = WorkerProgress(
        animals_milked=animals_milked,
        total_animals_assigned=total_animals_assigned,
        liters_recorded=liters_recorded,
        current_shift=current_shift,
        # Ecuador local time with its offset (e.g. 2026-12-06T14:00:00-05:00).
        shift_start_time=shift_start_local(date_param, current_shift),
    )
    return WorkerProgressResponse(today_progress=today_progress)


@router.get("/vet-alerts", response_model=VetAlertsResponse)
async def get_vet_alerts(
    date_param: date = Query(alias="date", default_factory=lambda: local_today()),
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
) -> VetAlertsResponse:
    """Live health summary and per-animal alerts for the veterinarian."""
    from src.application.services.health_alerts import collect_health_alerts
    from src.interfaces.http.schemas.dashboard import VetHealthSummary, VetUrgentAlert

    alerts = await collect_health_alerts(uow, context.tenant_id, date_param)

    def animals_of(kind: str) -> int:
        return len({a.animal.id for a in alerts if a.kind == kind})

    return VetAlertsResponse(
        health_summary=VetHealthSummary(
            animals_in_treatment=animals_of("treatment"),
            active_milk_withdrawals=animals_of("milk_withdrawal"),
            upcoming_vaccinations=animals_of("vaccination"),
        ),
        urgent_alerts=[
            VetUrgentAlert(
                animal_id=a.animal.id,
                animal_name=a.animal.name or a.animal.tag,
                animal_tag=a.animal.tag,
                alert_type=a.kind,
                message=a.title,
                details=a.details,
                priority=a.priority,
                until=a.until,
                record_id=a.record.id,
            )
            for a in alerts
        ],
    )


@router.get("/admin-overview", response_model=AdminOverviewResponse)
async def get_admin_overview(
    date_param: date = Query(alias="date", default_factory=lambda: local_today()),
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
) -> AdminOverviewResponse:
    """Month to date of the farm, with its money (ADMIN)."""
    if not context.role.can_see_money():
        raise PermissionDenied("Role not allowed to see financial data")
    from datetime import timedelta
    from decimal import Decimal

    from src.interfaces.http.schemas.dashboard import AdminManagementOverview

    # Periods
    start_of_month = date_param.replace(day=1)
    days_elapsed = date_param.day

    # Previous month same elapsed days window
    prev_month_end = start_of_month - timedelta(days=1)
    prev_month_start = prev_month_end.replace(day=1)
    prev_window_end = prev_month_start + timedelta(days=days_elapsed - 1)

    # 1) Production vs goal (Month-to-date) using last-30-days average as daily goal
    productions_mtd = await uow.milk_productions.list(
        context.tenant_id,
        date_from=start_of_month,
        date_to=date_param,
        animal_id=None,
    )
    produced_liters_mtd: Decimal = sum(p.volume_l for p in productions_mtd)

    # Compute daily goal based on liters-per-cow average (last 30 days)
    from collections import defaultdict

    window_days = 30
    window_start = date_param - timedelta(days=window_days)
    recent_productions = await uow.milk_productions.list(
        context.tenant_id,
        date_from=window_start,
        date_to=date_param,
        animal_id=None,
    )

    daily_stats_admin: dict = defaultdict(lambda: {"liters": Decimal("0"), "animals": set()})
    for p in recent_productions:
        daily_stats_admin[p.date]["liters"] += p.volume_l
        if p.animal_id:
            daily_stats_admin[p.date]["animals"].add(p.animal_id)

    daily_avg_per_cow_admin: list[Decimal] = []
    for _day, stats in daily_stats_admin.items():
        n_animals = len(stats["animals"])
        if n_animals > 0:
            daily_avg_per_cow_admin.append(stats["liters"] / Decimal(n_animals))

    avg_liters_per_cow_admin = (
        sum(daily_avg_per_cow_admin) / Decimal(len(daily_avg_per_cow_admin))
        if daily_avg_per_cow_admin
        else Decimal("0")
    )

    # Average cows per day this month for MTD goal
    mtd_stats: dict = defaultdict(lambda: {"animals": set()})
    for p in productions_mtd:
        if p.animal_id:
            mtd_stats[p.date]["animals"].add(p.animal_id)
    avg_cows_mtd = (
        Decimal(sum(len(s["animals"]) for s in mtd_stats.values())) / Decimal(len(mtd_stats))
        if mtd_stats
        else Decimal("0")
    )

    daily_goal_liters = avg_liters_per_cow_admin * avg_cows_mtd
    monthly_goal_to_date = daily_goal_liters * Decimal(days_elapsed)
    production_vs_goal_pct = (
        (produced_liters_mtd / monthly_goal_to_date * Decimal("100"))
        if monthly_goal_to_date > 0
        else Decimal("0")
    )

    # 2) "Monthly profitability" proxy: revenue growth vs previous month window
    # Use deliveries amounts as gross revenue proxy
    deliveries_mtd = await uow.milk_deliveries.list(
        context.tenant_id,
        date_from=start_of_month,
        date_to=date_param,
        buyer_id=None,
    )
    revenue_mtd: Decimal = sum((d.amount or Decimal("0")) for d in deliveries_mtd)

    deliveries_prev = await uow.milk_deliveries.list(
        context.tenant_id,
        date_from=prev_month_start,
        date_to=prev_window_end,
        buyer_id=None,
    )
    revenue_prev: Decimal = sum((d.amount or Decimal("0")) for d in deliveries_prev)

    if revenue_prev == 0:
        profitability_change = Decimal("100") if revenue_mtd > 0 else Decimal("0")
    else:
        profitability_change = (revenue_mtd - revenue_prev) / revenue_prev * Decimal("100")

    # 3) Pending alerts and upcoming tasks (real data from health records)
    # Pending alerts: count of active milk withdrawals
    # (animals, not records: two treatments of one cow are one alert)
    withdrawals = await uow.health_records.withdrawals_by_animal(context.tenant_id)
    pending_alerts = len(withdrawals)

    # Upcoming tasks: vaccinations due in the next 7 days
    upcoming_vaccinations = await uow.health_records.get_upcoming_vaccinations(
        context.tenant_id, days_ahead=7
    )
    upcoming_tasks = len(upcoming_vaccinations)

    management_overview = AdminManagementOverview(
        monthly_profitability=(
            f"+{profitability_change:.1f}%"
            if profitability_change >= 0
            else f"{profitability_change:.1f}%"
        ),
        production_vs_goal=f"{production_vs_goal_pct:.0f}%",
        pending_alerts=pending_alerts,
        upcoming_tasks=upcoming_tasks,
    )

    return AdminOverviewResponse(management_overview=management_overview)


async def _compute_repro_kpis_for_range(uow, tenant_id, dt_from, dt_to) -> dict:
    """Compute the scalar KPI numbers for a [dt_from, dt_to] window.

    - pregnant/open/pending %: per cow served in the window, by the outcome
      of her latest service in it (pregnant cows / served cows), so a cow
      served three times counts once;
    - conception_rate: per service, confirmed services / services;
    - status_breakdown: cows by that latest outcome.
    """
    stats = await uow.inseminations.get_reproductive_stats(tenant_id, dt_from, dt_to)
    cows_inseminated = stats["cows_inseminated"]
    total_inseminations = stats["total_inseminations"]
    straws_used = stats["straws_used"]
    per_service = stats["status_counts"]
    per_cow = stats.get("animal_status_counts", per_service)
    pregnant = per_cow.get("CONFIRMED", 0)
    open_count = per_cow.get("OPEN", 0)
    pending = per_cow.get("PENDING", 0)
    lost = per_cow.get("LOST", 0)
    cows = pregnant + open_count + pending + lost

    def pct(n: int, d: int) -> float:
        return round(n / d * 100, 1) if d else 0.0

    return {
        "cows_inseminated": cows_inseminated,
        "straws_used": straws_used,
        "services_per_cow": (
            round(total_inseminations / cows_inseminated, 2) if cows_inseminated else 0.0
        ),
        "pregnant_pct": pct(pregnant, cows),
        # A lost pregnancy leaves the cow open again.
        "open_pct": pct(open_count + lost, cows),
        "pending_pct": pct(pending, cows),
        "conception_rate": pct(per_service.get("CONFIRMED", 0), total_inseminations),
        "_status_counts": {
            "pregnant": pregnant,
            "open": open_count,
            "pending": pending,
            "lost": lost,
        },
    }


def repro_period_bounds(date_from: date, date_to: date) -> tuple[datetime, datetime]:
    """[first instant of date_from, last instant of date_to] in Ecuador, as UTC."""
    from src.infrastructure.repos.health_records_sqlalchemy import day_end_utc, day_start_utc

    return day_start_utc(date_from), day_end_utc(date_to) - timedelta(microseconds=1)


@router.get("/reproduction-kpis", response_model=ReproductionKPIsResponse)
async def get_reproduction_kpis(
    date_from: date = Query(...),
    date_to: date = Query(...),
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
) -> ReproductionKPIsResponse:
    """Reproduction indicators of a range, compared with the previous period."""

    from src.interfaces.http.schemas.dashboard import (
        MonthlyActivity,
        MonthlyTrend,
        PostpartumAlert,
        ReproductionPreviousPeriod,
        ReproductiveStatusBreakdown,
        ServicesDistribution,
    )

    # Ecuador days (not UTC midnights): a service at 20:00 local is that day's.
    dt_from, dt_to = repro_period_bounds(date_from, date_to)
    tenant_id = context.tenant_id

    # Current period KPIs
    current = await _compute_repro_kpis_for_range(uow, tenant_id, dt_from, dt_to)

    # Previous period (same length, ending just before dt_from)
    period_length = dt_to - dt_from
    prev_to = dt_from
    prev_from = prev_to - period_length
    previous = await _compute_repro_kpis_for_range(uow, tenant_id, prev_from, prev_to)

    # Period-dependent charts and aggregates (current only)
    distribution = await uow.inseminations.get_services_distribution(tenant_id, dt_from, dt_to)
    monthly_activity = await uow.inseminations.get_monthly_activity(tenant_id, dt_from, dt_to)
    monthly_trends = await uow.inseminations.get_monthly_trends(tenant_id, dt_from, dt_to)

    cows_inseminated = current["cows_inseminated"]
    straws_used = current["straws_used"]
    counts = current["_status_counts"]
    pregnant = counts["pregnant"]
    open_count = counts["open"]
    pending = counts["pending"]
    lost = counts["lost"]
    services_per_cow = current["services_per_cow"]
    pregnant_pct = current["pregnant_pct"]
    open_pct = current["open_pct"]
    pending_pct = current["pending_pct"]
    conception_rate = current["conception_rate"]

    # 3. Postpartum alerts from open lactations (no date filter)
    open_lactations = await uow.lactations.list_open_with_animal(tenant_id)
    latest_ins = await uow.inseminations.get_latest_per_animal(tenant_id)
    today = local_today()
    alerts: list[PostpartumAlert] = []
    for lac in open_lactations:
        # Skip confirmed-pregnant cows: they already conceived and are not
        # postpartum alerts regardless of days since calving.
        ins = latest_ins.get(lac["animal_id"])
        if ins and ins["pregnancy_status"] == "CONFIRMED":
            continue
        days_pp = (today - lac["start_date"]).days
        if days_pp < 90:
            level = "optimal"
        elif days_pp <= 120:
            level = "warning"
        else:
            level = "critical"
        alerts.append(
            PostpartumAlert(
                animal_id=lac["animal_id"],
                animal_tag=lac["animal_tag"],
                animal_name=lac["animal_name"],
                calving_date=lac["start_date"],
                days_postpartum=days_pp,
                alert_level=level,
            )
        )

    # Sort: critical > warning > optimal
    level_order = {"critical": 0, "warning": 1, "optimal": 2}
    alerts.sort(key=lambda a: level_order.get(a.alert_level, 3))

    return ReproductionKPIsResponse(
        cows_inseminated=cows_inseminated,
        straws_used=straws_used,
        services_per_cow=services_per_cow,
        pregnant_pct=pregnant_pct,
        open_pct=open_pct,
        pending_pct=pending_pct,
        conception_rate=conception_rate,
        status_breakdown=ReproductiveStatusBreakdown(
            pregnant=pregnant, open=open_count, pending=pending, lost=lost
        ),
        services_distribution=ServicesDistribution(**distribution),
        monthly_activity=[MonthlyActivity(**m) for m in monthly_activity],
        monthly_trends=[MonthlyTrend(**m) for m in monthly_trends],
        postpartum_alerts=alerts,
        previous_period=ReproductionPreviousPeriod(
            cows_inseminated=previous["cows_inseminated"],
            straws_used=previous["straws_used"],
            services_per_cow=previous["services_per_cow"],
            pregnant_pct=previous["pregnant_pct"],
            open_pct=previous["open_pct"],
            pending_pct=previous["pending_pct"],
            conception_rate=previous["conception_rate"],
        ),
    )


def _csv_param(value: str | None) -> list[str] | None:
    """Parse a comma-separated query param into a list, or None when empty."""
    if not value:
        return None
    items = [v.strip() for v in value.split(",") if v.strip()]
    return items or None


@router.get("/reproductive-animals", response_model=ReproductiveAnimalsResponse)
async def list_reproductive_animals_endpoint(
    filter: str = Query("todas"),
    sort: str = Query("postpartum"),
    sort_dir: str = Query("desc"),
    search: str | None = Query(None),
    alert_level: str | None = Query(None, description="CSV: optimal,warning,critical,none"),
    method: str | None = Query(None, description="CSV: AI,NATURAL,ET,IATF"),
    pregnancy_status: str | None = Query(None, description="CSV: PENDING,CONFIRMED,OPEN,LOST"),
    technician: str | None = Query(None, description="CSV of technician names"),
    heat_detected: bool | None = Query(None),
    last_event_type: str | None = Query(None, description="CSV: calving,insemination,check"),
    labels: str | None = Query(None, description="CSV of animal labels"),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
) -> ReproductiveAnimalsResponse:
    """Females with their reproductive status, with filters and sorting."""
    from src.application.use_cases.reproduction import list_reproductive_animals
    from src.interfaces.http.schemas.dashboard import (
        BucketCountsSchema,
        ReproductiveAnimalRowSchema,
    )

    result = await list_reproductive_animals.execute(
        uow,
        context.tenant_id,
        filter=filter,
        sort=sort,
        sort_dir=sort_dir,
        search=search,
        alert_levels=_csv_param(alert_level),
        methods=_csv_param(method),
        pregnancy_statuses=_csv_param(pregnancy_status),
        technicians=_csv_param(technician),
        heat_detected=heat_detected,
        last_event_types=_csv_param(last_event_type),
        labels=_csv_param(labels),
        limit=limit,
        offset=offset,
    )
    return ReproductiveAnimalsResponse(
        items=[
            ReproductiveAnimalRowSchema(
                animal_id=r.animal_id,
                tag=r.tag,
                name=r.name,
                days_postpartum=r.days_postpartum,
                last_calving_date=r.last_calving_date,
                days_pregnant=r.days_pregnant,
                expected_calving_date=r.expected_calving_date,
                alert_level=r.alert_level,
                bucket=r.bucket,
                situation_label=r.situation_label,
                last_event_type=r.last_event_type,
                last_event_date=r.last_event_date,
                last_insemination_id=r.last_insemination_id,
                last_insemination_status=r.last_insemination_status,
                method=r.method,
                technician=r.technician,
                heat_detected=r.heat_detected,
                sire_name=r.sire_name,
                sire_code=r.sire_code,
                labels=r.labels,
            )
            for r in result.items
        ],
        total=result.total,
        bucket_counts=BucketCountsSchema(
            alertas=result.bucket_counts.alertas,
            inseminadas=result.bucket_counts.inseminadas,
            prenadas=result.bucket_counts.prenadas,
            vacias=result.bucket_counts.vacias,
            sin_inseminar=result.bucket_counts.sin_inseminar,
            todas=result.bucket_counts.todas,
        ),
        limit=limit,
        offset=offset,
    )
