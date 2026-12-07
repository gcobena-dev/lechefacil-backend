from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

from src.application.services.daily_summary import MilkLine, format_daily_summary
from src.application.services.herd_status import ServiceInfo, derive_herd_status
from src.application.services.production_drop import (
    daily_liters,
    daily_shift_counts,
    detect_production_drops,
)
from src.application.services.today import (
    SECTION_KEYS,
    TodayItem,
    TodaySection,
    build_today,
    heifer_items,
    milking_pending,
    reproduction_sections,
    scale_items,
    udder_items,
    withdrawal_items,
)
from src.application.services.udder_health import summarize_udder
from src.domain.models.animal import Animal
from src.domain.models.lactation import Lactation
from src.domain.models.udder_test import UdderTest
from src.infrastructure.db.session import SQLAlchemyUnitOfWork
from src.utils.datetime_tz import DEFAULT_TZ
from tests.unit.db_helpers import make_animal, make_production, sqlite_session_factory

TENANT = uuid4()
D = date(2026, 12, 6)


def cow(tag: str, **kw) -> Animal:
    return Animal.create(TENANT, tag, sex=kw.pop("sex", "FEMALE"), **kw)


def lac(animal: Animal, days_ago: int, number: int = 1) -> Lactation:
    return Lactation.create(TENANT, animal.id, number, D - timedelta(days=days_ago))


def svc(days_ago: int, status: str = "PENDING") -> ServiceInfo:
    return ServiceInfo(uuid4(), D - timedelta(days=days_ago), status)


def status(animal: Animal, **kw):
    kw.setdefault("status_code", None)
    return derive_herd_status(animal_id=animal.id, on_date=D, sex=animal.sex, **kw)


def local(hour: int, day: date = D) -> datetime:
    return datetime(day.year, day.month, day.day, hour, tzinfo=DEFAULT_TZ).astimezone(UTC)


def prod(animal_id, day, shift="AM", vol="10"):
    return SimpleNamespace(animal_id=animal_id, date=day, shift=shift, volume_l=Decimal(vol))


def test_milking_pending_by_shift_and_time():
    a, b, dry = cow("1"), cow("2"), cow("3")
    animals = {x.id: x for x in (a, b, dry)}
    herd = {
        a.id: status(a, lactations=[lac(a, 100)]),
        b.id: status(b, lactations=[lac(b, 100)]),
        dry.id: status(dry, status_code="DRY"),
    }
    y = D - timedelta(days=1)
    productions = [
        prod(a.id, y),
        prod(b.id, y),
        prod(dry.id, y),
        prod(a.id, y, "PM"),
        prod(a.id, D),  # a already milked this morning
    ]
    morning = milking_pending(animals, herd, productions, D, local(9))
    assert [(i.tag, i.shift, i.severity) for i in morning] == [("2", "AM", "warning")]
    # PM counts from 14:00; at 20:00 everything is late.
    night = milking_pending(animals, herd, productions, D, local(21))
    assert [(i.tag, i.shift, i.severity) for i in night] == [
        ("2", "AM", "critical"),
        ("1", "PM", "critical"),
    ]
    # A past day is over: critical. A future day: nothing.
    assert {i.severity for i in milking_pending(animals, herd, productions, y, local(9))} <= {
        "critical"
    }
    assert milking_pending(animals, herd, productions, D + timedelta(days=1), local(9)) == []


def test_reproduction_sections():
    check, late, heat, dry_soon, calving, open_cow, heifer = (cow(str(i)) for i in range(7))
    animals = {x.id: x for x in (check, late, heat, dry_soon, calving, open_cow, heifer)}
    herd = {
        check.id: status(check, lactations=[lac(check, 120)], service=svc(40)),
        late.id: status(late, lactations=[lac(late, 150)], service=svc(66)),
        heat.id: status(heat, lactations=[lac(heat, 80)], service=svc(20)),
        # Pregnant, in milk, calving in 63 days -> dry off in 3 days.
        dry_soon.id: status(
            dry_soon, lactations=[lac(dry_soon, 280)], service=svc(283 - 63, "CONFIRMED")
        ),
        # Dry and calving overdue by 2 days.
        calving.id: status(calving, status_code="PREGNANT_DRY", service=svc(285, "CONFIRMED")),
        open_cow.id: status(open_cow, lactations=[lac(open_cow, 130)]),
        heifer.id: status(heifer, status_code="HEIFER"),
    }
    s = reproduction_sections(animals, herd, D)
    assert [(i.tag, i.days, i.severity) for i in s["pregnancy_checks"]] == [
        ("1", 66, "critical"),
        ("0", 40, "warning"),
    ]
    assert s["pregnancy_checks"][0].insemination_id == herd[late.id].last_service_id
    assert [(i.tag, i.days) for i in s["heat_expected"]] == [("2", 1)]
    assert [(i.tag, i.days, i.severity) for i in s["dry_off"]] == [("3", 3, "warning")]
    assert [(i.tag, i.days, i.severity) for i in s["calving_soon"]] == [("4", -2, "critical")]
    assert [(i.tag, i.days, i.severity) for i in s["open_too_long"]] == [("5", 130, "critical")]


def test_withdrawal_udder_heifer_and_scale_items():
    a, b = cow("1", birth_date=D - timedelta(days=500)), cow("2")
    animals = {a.id: a, b.id: b}
    r1 = SimpleNamespace(
        id=uuid4(), animal_id=a.id, withdrawal_until=D, medication="Oxi", vaccine_name=None
    )
    r2 = SimpleNamespace(
        id=uuid4(),
        animal_id=a.id,
        withdrawal_until=D + timedelta(days=3),
        medication=None,
        vaccine_name=None,
    )
    items = withdrawal_items(animals, [r1, r2], D)
    assert [(i.tag, i.days, i.record_id) for i in items] == [("1", 3, r2.id)]

    pos = UdderTest.create(TENANT, b.id, D, quarters={"AD": "2"})
    old = UdderTest.create(TENANT, b.id, D - timedelta(days=10), quarters={"AD": "1"})
    items = udder_items(animals, summarize_udder([pos, old]))
    assert [(i.tag, i.severity, i.udder_test_id) for i in items] == [("2", "critical", pos.id)]
    assert "AD" in items[0].detail
    # A positive test more than 90 days old with nothing after it: not in Hoy.
    stale = UdderTest.create(TENANT, b.id, D - timedelta(days=91), quarters={"AD": "1"})
    assert udder_items(animals, summarize_udder([stale]), D) == []
    recent = UdderTest.create(TENANT, b.id, D - timedelta(days=90), quarters={"AD": "1"})
    assert [i.tag for i in udder_items(animals, summarize_udder([recent]), D)] == ["2"]

    herd = {a.id: status(a, status_code="HEIFER"), b.id: status(b, status_code="HEIFER")}
    assert [(i.tag, i.days) for i in heifer_items(animals, herd, D)] == [("1", 16)]

    now = local(9)
    devices = [
        SimpleNamespace(
            id=uuid4(), name="Corral", is_active=True, last_seen_at=now - timedelta(days=2)
        ),
        SimpleNamespace(
            id=uuid4(), name="Ok", is_active=True, last_seen_at=now - timedelta(hours=3)
        ),
        SimpleNamespace(id=uuid4(), name="Nueva", is_active=True, last_seen_at=None),
        SimpleNamespace(
            id=uuid4(), name="Vieja", is_active=False, last_seen_at=now - timedelta(days=9)
        ),
    ]
    assert [(i.name, i.days) for i in scale_items(devices, now)] == [("Corral", 2)]


def test_production_drop_rules():
    a, b, c = uuid4(), uuid4(), uuid4()
    daily = {
        # 10 L/day for 14 days, then 7 L/day: -30 %
        a: {
            **{D - timedelta(days=i): Decimal("10") for i in range(4, 18)},
            **{D - timedelta(days=i): Decimal("7") for i in range(1, 4)},
        },
        # 8.5 L/day: -15 %, not a drop
        b: {
            **{D - timedelta(days=i): Decimal("10") for i in range(4, 18)},
            **{D - timedelta(days=i): Decimal("8.5") for i in range(1, 4)},
        },
        # Not enough baseline days
        c: {
            **{D - timedelta(days=i): Decimal("10") for i in range(4, 9)},
            **{D - timedelta(days=i): Decimal("1") for i in range(1, 4)},
        },
    }
    drops = detect_production_drops(daily, D)
    assert [(d.animal_id, d.change_pct) for d in drops] == [(a, -30)]
    # One recent day missing: two recent days are enough.
    del daily[a][D - timedelta(days=1)]
    assert [d.animal_id for d in detect_production_drops(daily, D)] == [a]


def test_production_drop_ignores_today_and_incomplete_days():
    cow = uuid4()
    rows = [
        prod(cow, D - timedelta(days=i), shift, "5") for i in range(1, 18) for shift in ("AM", "PM")
    ]
    # Today only the morning is recorded: half a day is not a drop.
    rows.append(prod(cow, D, "AM", "5"))
    daily, shifts = daily_liters(rows), daily_shift_counts(rows)
    assert detect_production_drops(daily, D, shifts) == []

    # The afternoons of the last two days are missing: those days are
    # incomplete and skipped (only one full recent day is left).
    half = {D - timedelta(days=1), D - timedelta(days=2)}
    rows = [r for r in rows if not (r.date in half and r.shift == "PM")]
    daily, shifts = daily_liters(rows), daily_shift_counts(rows)
    assert detect_production_drops(daily, D, shifts) == []
    # Without the shift counts those half days would raise a false alarm.
    assert [d.animal_id for d in detect_production_drops(daily, D)] == [cow]


def _section(key, n, severity="warning"):
    return TodaySection(
        key,
        [
            TodayItem(detail=f"detalle {i}", severity=severity, tag=f"{i:03d}", name=f"Vaca {i}")
            for i in range(n)
        ],
    )


def test_whatsapp_text_format_and_limits():
    sections = [
        _section("milking_pending", 0),
        _section("pregnancy_checks", 5, "critical"),
        _section("heifers_ready", 2, "info"),
        _section("withdrawals", 1),
    ]
    milk = MilkLine(D - timedelta(days=1), Decimal("1234.5"), Decimal("10"), Decimal("1100"))
    text = format_daily_summary("Finca X", D, D, sections, milk)
    lines = text.splitlines()
    assert lines[0] == "*Finca X — hoy 06/12*"
    assert lines[1] == (
        "Leche del 05/12: *1.234,5 L* (+12,2 % vs 04/12), 10,0 L descartados por retiro"
    )
    # Critical first, then warning, then info; empty sections skipped.
    assert lines[3] == "*Chequeos de preñez (5)*"
    assert lines[4] == "• 000 Vaca 0 — detalle 0"
    assert lines[7] == "• y 2 más"
    assert lines[8] == "*En retiro de leche (1)*"
    assert lines[10] == "*Vaconas listas para servir (2)*"
    assert "|" not in text and "http" not in text

    many = [_section(k, 10) for k in SECTION_KEYS]
    long_text = format_daily_summary("Finca X", D, D, many, None)
    assert len(long_text.splitlines()) <= 25
    assert "*Finca X — hoy 06/12*" in long_text

    quiet = format_daily_summary("Finca X", D, D + timedelta(days=1), [], None)
    assert quiet.splitlines() == ["*Finca X — 06/12/2026*", "", "Sin pendientes para hoy."]

    pending = TodaySection(
        "milking_pending",
        [TodayItem(detail="x", tag=str(i), shift="AM", severity="warning") for i in range(4)],
    )
    # At 06:00 the morning milking is always pending: left out of the text.
    text = format_daily_summary("F", D, D, [pending], None)
    assert "Ordeño" not in text and text.endswith("Sin pendientes para hoy.")


def test_whatsapp_calving_title_says_overdue_when_some_is_late():
    soon = TodaySection("calving_soon", [TodayItem(detail="x", tag="1", days=5)])
    assert "*Partos próximos (1)*" in format_daily_summary("F", D, D, [soon], None)
    late = TodaySection(
        "calving_soon",
        [
            TodayItem(detail="x", tag="1", days=5),
            TodayItem(detail="y", tag="2", days=-3, severity="critical"),
        ],
    )
    assert "*Partos próximos o atrasados (2)*" in format_daily_summary("F", D, D, [late], None)


async def test_build_today_from_the_database(tmp_path):
    async with sqlite_session_factory(tmp_path / "today.db") as factory:
        async with SQLAlchemyUnitOfWork(factory) as uow:
            a = make_animal(TENANT, "V-1", name="Lola")
            uow.session.add(a)
            await uow.session.flush()
            await uow.lactations.add(Lactation.create(TENANT, a.id, 1, D - timedelta(days=90)))
            uow.session.add(make_production(TENANT, a.id, D - timedelta(days=1), "10"))
            await uow.commit()
        async with SQLAlchemyUnitOfWork(factory) as uow:
            result = await build_today(uow, TENANT, D, now=local(21))
        assert [s.key for s in result.sections] == list(SECTION_KEYS)
        assert [(i.tag, i.severity) for i in result.section("milking_pending").items] == [
            ("V-1", "critical")
        ]
        assert [(i.tag, i.days) for i in result.section("open_too_long").items] == [("V-1", 90)]
        assert result.section("udder").count == 0
