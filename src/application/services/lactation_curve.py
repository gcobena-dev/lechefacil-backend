"""Lactation curve, 305-day projection and low producers, computed live.

Daily liters = sum of every shift of the day (`volume_l`); the liters of a day
the cow was in milk withdrawal are reported as discarded (see milk_withdrawal).
DIM (days in milk) = day - calving day.

305-day projection (`project_305`):

- `actual`: the lactation already reached 305 DIM, or it is closed (dried
  off) -> sum of the recorded liters of DIM 1..305.
- `wood`: Wood's incomplete gamma curve y(t) = a * t^b * exp(-c t), fitted by
  least squares on ln y = ln a + b ln t - c t over the recorded days (needs
  at least MIN_WOOD_DAYS recorded days spanning MIN_WOOD_SPAN DIM, and a
  sensible shape: a > 0, 0 < b < 1, 0 < c < 0.05, peak <= 150 DIM). The
  projection adds, for each DIM 1..305, the recorded liters of that day or,
  for days without a record, the fitted liters.
- `extension` (fallback): recorded days as they are, missing days inside the
  recorded span linearly interpolated, and after the last record the average
  of the last 7 records declining 0.25 % per day (about 7.5 % per month, a
  usual persistency for cows past the peak).
- No records: no projection (`method = "none"`).

`confidence`: high = actual, or Wood with >= 100 recorded days and R^2 (log
space) >= 0.6; medium = Wood otherwise; low = extension or Wood fitted on a
lactation younger than 60 DIM.

Low producers (`rank_low_producers`): for each cow in milk with at least
MIN_RECENT_DAYS recorded days in the last 14 days, her average liters/day
over those days is compared with the average of the herd cows whose DIM is
within +-PEER_DIM_WINDOW days of hers (at least MIN_PEERS peers, otherwise the
whole herd in milk). Ranked by that ratio (lowest first).
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from uuid import UUID

LACTATION_DAYS = 305
MIN_WOOD_DAYS = 30
MIN_WOOD_SPAN = 40
HIGH_CONFIDENCE_DAYS = 100
EXTENSION_DAILY_DECLINE = 0.9975
RECENT_WINDOW_DAYS = 14
MIN_RECENT_DAYS = 3
PEER_DIM_WINDOW = 30
MIN_PEERS = 3


@dataclass(slots=True)
class DayPoint:
    day: date
    dim: int
    liters: float
    discarded: float = 0.0

    @property
    def sellable(self) -> float:
        return self.liters - self.discarded


@dataclass(slots=True)
class WoodFit:
    a: float
    b: float
    c: float
    r2: float

    def predict(self, t: float) -> float:
        t = max(t, 1.0)
        return self.a * t**self.b * math.exp(-self.c * t)

    @property
    def peak_dim(self) -> int:
        return max(1, round(self.b / self.c))


@dataclass(slots=True)
class Projection:
    method: str  # actual | wood | extension | none
    confidence: str | None  # high | medium | low
    liters_305: float | None
    wood: WoodFit | None = None


def daily_points(
    productions: Iterable, calving: date, withdrawal_days: set[date] | None = None
) -> list[DayPoint]:
    """One point per recorded day (shifts summed), oldest first."""
    by_day: dict[date, float] = {}
    for p in productions:
        by_day[p.date] = by_day.get(p.date, 0.0) + float(p.volume_l or 0)
    withdrawal_days = withdrawal_days or set()
    return [
        DayPoint(
            day=d,
            dim=(d - calving).days,
            liters=round(v, 2),
            discarded=round(v, 2) if d in withdrawal_days else 0.0,
        )
        for d, v in sorted(by_day.items())
        if d >= calving
    ]


def _solve3(m: list[list[float]], v: list[float]) -> list[float] | None:
    """Gaussian elimination with partial pivoting for a 3x3 system."""
    a = [row[:] + [v[i]] for i, row in enumerate(m)]
    for col in range(3):
        piv = max(range(col, 3), key=lambda r: abs(a[r][col]))
        if abs(a[piv][col]) < 1e-12:
            return None
        a[col], a[piv] = a[piv], a[col]
        for r in range(3):
            if r != col:
                f = a[r][col] / a[col][col]
                for k in range(col, 4):
                    a[r][k] -= f * a[col][k]
    return [a[i][3] / a[i][i] for i in range(3)]


def fit_wood(points: list[tuple[int, float]]) -> WoodFit | None:
    """Least squares of ln y = ln a + b ln t - c t. None when it cannot fit."""
    data = [(max(t, 1), y) for t, y in points if y > 0]
    if len(data) < 3:
        return None
    rows = [(1.0, math.log(t), float(t)) for t, _ in data]
    ys = [math.log(y) for _, y in data]
    xtx = [[sum(r[i] * r[j] for r in rows) for j in range(3)] for i in range(3)]
    xty = [sum(r[i] * y for r, y in zip(rows, ys, strict=True)) for i in range(3)]
    sol = _solve3(xtx, xty)
    if sol is None:
        return None
    ln_a, b, slope = sol
    c = -slope
    mean = sum(ys) / len(ys)
    ss_tot = sum((y - mean) ** 2 for y in ys)
    ss_res = sum((y - (ln_a + b * r[1] + slope * r[2])) ** 2 for r, y in zip(rows, ys, strict=True))
    r2 = 1 - ss_res / ss_tot if ss_tot > 0 else 0.0
    return WoodFit(a=math.exp(ln_a), b=b, c=c, r2=r2)


def _wood_is_sensible(fit: WoodFit) -> bool:
    return fit.a > 0 and 0 < fit.b < 1 and 0 < fit.c < 0.05 and fit.peak_dim <= 150


def _extension_daily(points: list[DayPoint]) -> dict[int, float]:
    """Liters per DIM 1..305 for the fallback method."""
    recorded = {p.dim: p.liters for p in points if p.dim >= 1}
    if not recorded:
        return {}
    dims = sorted(recorded)
    last = dims[-1]
    tail = [recorded[d] for d in dims[-7:]]
    tail_avg = sum(tail) / len(tail)
    out: dict[int, float] = {}
    for t in range(1, LACTATION_DAYS + 1):
        if t in recorded:
            out[t] = recorded[t]
        elif t < dims[0]:
            out[t] = recorded[dims[0]]
        elif t < last:
            lo = max(d for d in dims if d < t)
            hi = min(d for d in dims if d > t)
            out[t] = recorded[lo] + (recorded[hi] - recorded[lo]) * (t - lo) / (hi - lo)
        else:
            out[t] = tail_avg * EXTENSION_DAILY_DECLINE ** (t - last)
    return out


def project_305(
    points: list[DayPoint], current_dim: int | None = None, *, closed: bool = False
) -> Projection:
    """Projected liters of DIM 1..305 (see the module docstring).

    A closed lactation (dried off) is never extended: its 305-day yield is what
    she gave. The Wood fit is returned whenever it is sensible (for the chart).
    """
    useful = [p for p in points if p.dim >= 1 and p.liters > 0]
    if not useful:
        return Projection(method="none", confidence=None, liters_305=None)
    span = max(p.dim for p in useful) - min(p.dim for p in useful)
    fit = None
    if len(useful) >= MIN_WOOD_DAYS and span >= MIN_WOOD_SPAN:
        fit = fit_wood([(p.dim, p.liters) for p in useful])
        if fit is not None and not _wood_is_sensible(fit):
            fit = None

    reached = max(current_dim or 0, max(p.dim for p in useful))
    if closed or reached >= LACTATION_DAYS:
        total = sum(p.liters for p in useful if p.dim <= LACTATION_DAYS)
        return Projection("actual", "high", round(total, 1), fit)
    if fit is not None:
        recorded = {p.dim: p.liters for p in useful}
        total = sum(recorded.get(t, fit.predict(t)) for t in range(1, LACTATION_DAYS + 1))
        if len(useful) >= HIGH_CONFIDENCE_DAYS and fit.r2 >= 0.6:
            confidence = "high"
        elif reached < 60:
            confidence = "low"
        else:
            confidence = "medium"
        return Projection("wood", confidence, round(total, 1), fit)
    daily = _extension_daily(useful)
    return Projection("extension", "low", round(sum(daily.values()), 1))


# --- Low producers ----------------------------------------------------------


@dataclass(slots=True)
class CowRecent:
    animal_id: UUID
    dim: int
    recent_avg: float
    recent_days: int
    lactation_id: UUID | None = None
    projected_305: float | None = None
    projection_method: str | None = None


@dataclass(slots=True)
class LowProducer:
    cow: CowRecent
    peer_avg: float
    peers: int
    peer_scope: str  # similar_dim | herd

    @property
    def ratio(self) -> float:
        return self.cow.recent_avg / self.peer_avg if self.peer_avg > 0 else 1.0

    @property
    def change_pct(self) -> int:
        return round((self.ratio - 1) * 100)


def recent_average(points: list[DayPoint], on_date: date) -> tuple[float, int]:
    since = on_date - timedelta(days=RECENT_WINDOW_DAYS - 1)
    recent = [p.liters for p in points if since <= p.day <= on_date]
    if not recent:
        return 0.0, 0
    return sum(recent) / len(recent), len(recent)


def rank_low_producers(cows: list[CowRecent]) -> list[LowProducer]:
    eligible = [c for c in cows if c.recent_days >= MIN_RECENT_DAYS]
    out = []
    for cow in eligible:
        peers = [
            o
            for o in eligible
            if o.animal_id != cow.animal_id and abs(o.dim - cow.dim) <= PEER_DIM_WINDOW
        ]
        scope = "similar_dim"
        if len(peers) < MIN_PEERS:
            peers = [o for o in eligible if o.animal_id != cow.animal_id]
            scope = "herd"
        if not peers:
            continue
        peer_avg = sum(o.recent_avg for o in peers) / len(peers)
        out.append(LowProducer(cow, peer_avg, len(peers), scope))
    out.sort(key=lambda lp: (lp.ratio, lp.cow.recent_avg))
    return out


def _num(v: float, decimals: int = 1) -> str:
    text = f"{v:,.{decimals}f}"
    return text.replace(",", "_").replace(".", ",").replace("_", ".")


def low_producer_reason(lp: LowProducer) -> str:
    who = "de vacas con DEL similar" if lp.peer_scope == "similar_dim" else "del hato"
    text = (
        f"Promedio 14 días {_num(lp.cow.recent_avg)} L/día vs {_num(lp.peer_avg)} L/día {who}"
        f" ({lp.change_pct:+d} %), DEL {lp.cow.dim}"
    )
    if lp.cow.projected_305 is not None:
        text += f"; proyección 305 días {_num(lp.cow.projected_305, 0)} L"
    return text


@dataclass(slots=True)
class CurveResult:
    points: list[DayPoint]
    projection: Projection
    current_dim: int | None
    total_liters: float = 0.0
    discarded_liters: float = 0.0
    fitted: list[tuple[int, float]] = field(default_factory=list)


def build_curve(
    points: list[DayPoint], current_dim: int | None, *, closed: bool = False
) -> CurveResult:
    projection = project_305(points, current_dim, closed=closed)
    fitted = []
    if projection.wood is not None:
        fitted = [
            (t, round(projection.wood.predict(t), 2)) for t in range(1, LACTATION_DAYS + 1, 5)
        ]
    return CurveResult(
        points=points,
        projection=projection,
        current_dim=current_dim,
        total_liters=round(sum(p.liters for p in points), 2),
        discarded_liters=round(sum(p.discarded for p in points), 2),
        fitted=fitted,
    )


# --- Loaders ------------------------------------------------------------------


async def _withdrawal_days(uow, tenant_id: UUID, animal_ids, date_from: date, date_to: date):
    from src.application.services.milk_withdrawal import load_withdrawal_spans

    spans = await load_withdrawal_spans(uow, tenant_id, date_from, date_to, animal_ids)
    out: dict[UUID, set[date]] = {}
    for animal_id, ranges in spans.items():
        days = out.setdefault(animal_id, set())
        for start, until in ranges:
            d = max(start, date_from)
            while d <= min(until, date_to):
                days.add(d)
                d += timedelta(days=1)
    return out


async def load_curve(uow, tenant_id: UUID, lactation, today: date) -> CurveResult:
    prods = (await uow.lactations.productions_by_lactation(tenant_id, [lactation.id]))[lactation.id]
    end = lactation.end_date or today
    wd = await _withdrawal_days(uow, tenant_id, [lactation.animal_id], lactation.start_date, end)
    points = daily_points(prods, lactation.start_date, wd.get(lactation.animal_id))
    current_dim = (end - lactation.start_date).days
    return build_curve(points, current_dim, closed=lactation.end_date is not None)


async def load_low_producers(uow, tenant_id: UUID, on_date: date) -> tuple[list, dict]:
    """(ranked LowProducer list, {animal_id: (Animal, AnimalHerdStatus)})."""
    from src.application.services.herd_status import load_herd_status
    from src.domain.models.animal_status import INACTIVE_STATUS_CODES

    statuses = await uow.animal_statuses.list_for_tenant(tenant_id)
    code_by_id = {s.id: s.code for s in statuses}
    inactive = {s.id for s in statuses if s.code in INACTIVE_STATUS_CODES}
    animals = [
        a
        for a in await uow.animals.list(tenant_id, is_active=True)
        if a.disposition_at is None and a.status_id not in inactive
    ]
    herd = await load_herd_status(uow, tenant_id, animals, on_date, status_code_by_id=code_by_id)
    milking = {
        aid: st
        for aid, st in herd.items()
        if st.in_milk and st.lactation_id is not None and st.days_in_milk is not None
    }
    by_lac = await uow.lactations.productions_by_lactation(
        tenant_id, [st.lactation_id for st in milking.values()]
    )
    cows = []
    for aid, st in milking.items():
        prods = [p for p in by_lac.get(st.lactation_id, []) if p.date <= on_date]
        points = daily_points(prods, st.last_calving_date)
        avg, n = recent_average(points, on_date)
        proj = project_305(points, st.days_in_milk)
        cows.append(
            CowRecent(
                animal_id=aid,
                dim=st.days_in_milk,
                recent_avg=avg,
                recent_days=n,
                lactation_id=st.lactation_id,
                projected_305=proj.liters_305,
                projection_method=proj.method,
            )
        )
    by_id = {a.id: a for a in animals}
    return rank_low_producers(cows), {aid: (by_id[aid], herd[aid]) for aid in milking}
