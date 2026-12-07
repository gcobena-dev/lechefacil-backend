"""The "Hoy" sections summarized as a WhatsApp message (Spanish).

Format: `*negrita*` titles, `• ` bullets, no tables or links, at most
MAX_LINES lines. Animals are shown as `tag nombre`. Sections are listed
worst severity first (in their usual order within a severity); each lists
up to 3 animals, fewer when the message would get too long, and "y N más"
when some are left out. Empty sections are skipped.

The message goes out at 06:00, before the morning milking is recorded, so
`milking_pending` is left out of the text (it stays in /dashboard/today).
The calving section is titled "Partos próximos o atrasados" when some
calving is already overdue.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from src.application.services.today import SEVERITY_ORDER, TodaySection

MAX_LINES = 25
MAX_ITEMS_PER_SECTION = 3
#: Sections never written in the WhatsApp text.
TEXT_EXCLUDED = frozenset({"milking_pending"})
CALVING_OVERDUE_TITLE = "Partos próximos o atrasados"


@dataclass(slots=True)
class MilkLine:
    day: date  # usually yesterday
    liters: Decimal
    discarded: Decimal
    previous_liters: Decimal


def _num(value: Decimal) -> str:
    """1234.5 -> '1.234,5' (Spanish grouping, one decimal)."""
    text = f"{value:,.1f}"
    return text.replace(",", "_").replace(".", ",").replace("_", ".")


def milk_line(m: MilkLine | None) -> str | None:
    if m is None or (m.liters == 0 and m.previous_liters == 0):
        return None
    line = f"Leche del {m.day:%d/%m}: *{_num(m.liters)} L*"
    if m.previous_liters > 0:
        pct = (m.liters - m.previous_liters) / m.previous_liters * 100
        sign = "+" if pct >= 0 else "−"
        prev_day = m.day - timedelta(days=1)
        line += f" ({sign}{_num(abs(pct))} % vs {prev_day:%d/%m})"
    if m.discarded > 0:
        line += f", {_num(m.discarded)} L descartados por retiro"
    return line


def summary_title(section: TodaySection) -> str:
    if section.key == "calving_soon" and any((i.days or 0) < 0 for i in section.items):
        return CALVING_OVERDUE_TITLE
    return section.title


def _section_lines(section: TodaySection, max_items: int) -> list[str]:
    lines = [f"*{summary_title(section)} ({section.count})*"]
    shown = section.items[:max_items]
    for item in shown:
        lines.append(f"• {item.label} — {item.detail}")
    rest = section.count - len(shown)
    if rest > 0 and max_items > 0:
        lines.append(f"• y {rest} más")
    return lines


def format_daily_summary(
    farm_name: str,
    on_date: date,
    today: date,
    sections: list[TodaySection],
    milk: MilkLine | None,
    *,
    max_lines: int = MAX_LINES,
) -> str:
    when = f"hoy {on_date:%d/%m}" if on_date == today else f"{on_date:%d/%m/%Y}"
    header = [f"*{farm_name} — {when}*"]
    ml = milk_line(milk)
    if ml:
        header.append(ml)

    pending = [s for s in sections if s.count > 0 and s.key not in TEXT_EXCLUDED]
    order = {s.key: i for i, s in enumerate(sections)}
    pending.sort(key=lambda s: (-SEVERITY_ORDER[s.severity], order[s.key]))
    if not pending:
        return "\n".join([*header, "", "Sin pendientes para hoy."])

    # Fewer animals per section until the message fits.
    for per_section in range(MAX_ITEMS_PER_SECTION, -1, -1):
        body: list[str] = []
        for s in pending:
            body.extend(_section_lines(s, per_section))
        if len(header) + 1 + len(body) <= max_lines:
            break
    lines = [*header, "", *body]
    if len(lines) > max_lines:
        hidden = len(lines) - (max_lines - 1)
        lines = [*lines[: max_lines - 1], f"… y {hidden} líneas más en la app"]
    return "\n".join(lines)


@dataclass(slots=True)
class DailySummary:
    date: date
    farm_name: str
    sections: list[TodaySection]
    milk: MilkLine
    text: str


async def build_daily_summary(uow, tenant_id, on_date: date, now=None) -> DailySummary:
    """`build_today` + yesterday's milk, formatted for WhatsApp."""
    from src.application.services.milk_withdrawal import load_withdrawal_spans, milk_by_day
    from src.application.services.today import build_today
    from src.utils.datetime_tz import local_today

    result = await build_today(uow, tenant_id, on_date, now=now)
    yesterday = on_date - timedelta(days=1)
    before = yesterday - timedelta(days=1)
    recent = [p for p in result.productions if before <= p.date <= yesterday]
    spans = await load_withdrawal_spans(
        uow, tenant_id, before, yesterday, {p.animal_id for p in recent if p.animal_id}
    )
    by_day = milk_by_day(recent, spans)
    y = by_day.get(yesterday)
    b = by_day.get(before)
    milk = MilkLine(
        day=yesterday,
        liters=y.produced if y else Decimal("0"),
        discarded=y.discarded if y else Decimal("0"),
        previous_liters=b.produced if b else Decimal("0"),
    )
    cfg = await uow.tenant_config.get(tenant_id)
    farm = (cfg.name if cfg and cfg.name else None) or "Mi Finca"
    text = format_daily_summary(farm, on_date, local_today(), result.sections, milk)
    return DailySummary(on_date, farm, result.sections, milk, text)
