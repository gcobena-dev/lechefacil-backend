"""Growth of the herd, computed live: category, daily gain, projection to the
sale weight, the weaning weight adjusted to 205 days, and the farm profile.

Category (Ecuador's names), from sex, age, calvings and the CASTRATION event:
- under 8 months: TERNERO (male) / TERNERA (female);
- female: VACA once she has calved, VACONA before;
- male: NOVILLO when castrated, TORO from 24 months, TORETE before.
Unknown sex or birth date: no category (a cow that calved is still a VACA).

Daily gain (ADG) is the one of services/weights: between the last two
weighings. "Not gaining": a growing animal (not a VACA nor a TORO) whose
last weighing is at most `RECENT_WEIGHING_DAYS` old and whose ADG is below
the farm's `min_adg_kg_day`. "Ready to sell": a growing animal whose last
weight reaches the farm's `target_sale_weight_kg`.

Projection: days to the target = (target - last weight) / ADG, from the date
of the last weighing, only when the animal is gaining (ADG >= the farm's
minimum) and it lands within `MAX_PROJECTION_DAYS`. Only for animals raised
for meat: purpose CARNE or DOBLE (its own, else the farm's default: a beef
farm CARNE, a milk farm LECHE, a mixed farm males CARNE and females LECHE).

Weaning weight adjusted to 205 days (BIF): birth weight + (weaning weight -
birth weight) / age in days * 205. The birth weight is the WEANING event's
`birth_weight_kg`, else a weighing within 3 days of birth, else 35 kg
(flagged as estimated). Only for weanings between 120 and 300 days of age.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from uuid import UUID

from src.application.services.health_protocols import age_in_months
from src.application.services.weights import WeightStats, stats_by_animal
from src.utils.datetime_tz import local_date

CALF_MONTHS = 8
BULL_MONTHS = 24
RECENT_WEIGHING_DAYS = 120
DEFAULT_MIN_ADG = Decimal("0.30")
DEFAULT_BIRTH_WEIGHT_KG = 35.0
WEANING_AGE_RANGE = (120, 300)
MAX_PROJECTION_DAYS = 730
MEAT_PURPOSES = {"CARNE", "DOBLE"}

GROWING = {"TERNERO", "TERNERA", "TORETE", "NOVILLO", "VACONA"}
COW_REPRO = {"VACIA", "SECA", "FRESCA"}


@dataclass(slots=True)
class FarmProfile:
    milk_enabled: bool = True
    beef_enabled: bool = False
    target_sale_weight_kg: float | None = None
    min_adg_kg_day: float = float(DEFAULT_MIN_ADG)

    def default_purpose(self) -> str | None:
        if self.milk_enabled and not self.beef_enabled:
            return "LECHE"
        if self.beef_enabled and not self.milk_enabled:
            return "CARNE"
        return None

    def purpose_of(self, animal) -> str:
        """Its own purpose, else the farm's; on a mixed farm by sex."""
        own = getattr(animal, "purpose", None)
        if own:
            return own
        default = self.default_purpose()
        if default:
            return default
        return "CARNE" if (getattr(animal, "sex", None) or "").upper() == "MALE" else "LECHE"


async def farm_profile(uow, tenant_id: UUID) -> FarmProfile:
    cfg = await uow.tenant_config.get(tenant_id)
    if cfg is None:
        return FarmProfile()
    target = getattr(cfg, "target_sale_weight_kg", None)
    min_adg = getattr(cfg, "min_adg_kg_day", None)
    return FarmProfile(
        milk_enabled=bool(getattr(cfg, "milk_enabled", True)),
        beef_enabled=bool(getattr(cfg, "beef_enabled", False)),
        target_sale_weight_kg=float(target) if target is not None else None,
        min_adg_kg_day=float(min_adg) if min_adg is not None else float(DEFAULT_MIN_ADG),
    )


def live_category(
    sex: str | None,
    birth_date: date | None,
    on_date: date,
    *,
    calved: bool = False,
    castrated: bool = False,
) -> str | None:
    sex = (sex or "").upper()
    if sex == "FEMALE" and calved:
        return "VACA"
    if birth_date is None or sex not in ("FEMALE", "MALE"):
        return None
    months = age_in_months(birth_date, on_date)
    if months < CALF_MONTHS:
        return "TERNERA" if sex == "FEMALE" else "TERNERO"
    if sex == "FEMALE":
        return "VACONA"
    if castrated:
        return "NOVILLO"
    return "TORO" if months >= BULL_MONTHS else "TORETE"


def has_calved(herd_status) -> bool:
    """From a herd_status entry (None = unknown, not calved)."""
    if herd_status is None:
        return False
    return bool(
        (herd_status.lactation_number or 0) > 0
        or herd_status.last_calving_date is not None
        or herd_status.repro_status in COW_REPRO
    )


async def castrated_ids(uow, tenant_id: UUID) -> set[UUID]:
    events = await uow.animal_events.list_by_type(tenant_id, "CASTRATION")
    return {e.animal_id for e in events if e.voided_at is None}


@dataclass(slots=True)
class Projection:
    days_to_target: int | None
    projected_date: date | None
    ready_for_sale: bool
    not_gaining: bool


def project(
    stats: WeightStats | None,
    category: str | None,
    on_date: date,
    target_kg: float | None,
    min_adg: float,
) -> Projection:
    if stats is None or stats.last is None or category not in GROWING:
        return Projection(None, None, False, False)
    last_kg = stats.last_weight_kg
    adg = stats.adg_last
    recent = (on_date - stats.last.date).days <= RECENT_WEIGHING_DAYS
    not_gaining = recent and adg is not None and adg < min_adg
    if target_kg is None:
        return Projection(None, None, False, not_gaining)
    if last_kg >= target_kg:
        return Projection(0, stats.last.date, True, not_gaining)
    if adg is None or adg <= 0 or adg < min_adg:
        return Projection(None, None, False, not_gaining)
    days = int(round((target_kg - last_kg) / adg))
    if days > MAX_PROJECTION_DAYS:
        return Projection(None, None, False, not_gaining)
    return Projection(days, stats.last.date + timedelta(days=days), False, not_gaining)


@dataclass(slots=True)
class WeaningInfo:
    date: date
    weight_kg: float
    age_days: int | None
    birth_weight_kg: float | None
    birth_weight_estimated: bool
    adjusted_205_kg: float | None


def weaning_info(event, animal, weights: Iterable) -> WeaningInfo | None:
    """From the animal's last WEANING event (None without one or without weight)."""
    if event is None:
        return None
    data = event.data or {}
    try:
        kg = float(data.get("weight_kg")) if data.get("weight_kg") is not None else None
    except (TypeError, ValueError):
        kg = None
    if kg is None:
        return None
    on = local_date(event.occurred_at)
    birth = animal.birth_date if animal is not None else None
    age = (on - birth).days if birth else None
    bw, estimated = None, False
    if data.get("birth_weight_kg") is not None:
        bw = float(data["birth_weight_kg"])
    elif birth is not None:
        near = [w for w in weights if 0 <= (w.date - birth).days <= 3]
        if near:
            bw = float(near[0].weight_kg)
    if bw is None and birth is not None:
        bw, estimated = DEFAULT_BIRTH_WEIGHT_KG, True
    adjusted = None
    if age is not None and WEANING_AGE_RANGE[0] <= age <= WEANING_AGE_RANGE[1] and bw is not None:
        adjusted = round(bw + (kg - bw) / age * 205, 1)
    return WeaningInfo(on, kg, age, bw, estimated, adjusted)


@dataclass(slots=True)
class AnimalGrowth:
    category: str | None
    stats: WeightStats | None
    projection: Projection
    purpose: str
    #: The farm's sale weight when the animal is raised for meat, else None
    target_kg: float | None


async def growth_by_animal(
    uow, tenant_id: UUID, animals: list, on_date: date, herd_status: dict | None = None
) -> dict[UUID, AnimalGrowth]:
    """Category, weight stats and projection of `animals` (3 batch queries)."""
    if not animals:
        return {}
    profile = await farm_profile(uow, tenant_id)
    castrated = await castrated_ids(uow, tenant_id)
    ids = [a.id for a in animals]
    stats = stats_by_animal(await uow.animal_weights.list(tenant_id, animal_ids=ids), on_date)
    herd_status = herd_status or {}
    out = {}
    for a in animals:
        category = live_category(
            a.sex,
            a.birth_date,
            on_date,
            calved=has_calved(herd_status.get(a.id)),
            castrated=a.id in castrated,
        )
        st = stats.get(a.id)
        purpose = profile.purpose_of(a)
        target = profile.target_sale_weight_kg if purpose in MEAT_PURPOSES else None
        out[a.id] = AnimalGrowth(
            category,
            st,
            project(st, category, on_date, target, profile.min_adg_kg_day),
            purpose,
            target,
        )
    return out
