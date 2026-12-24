"""Health report: events in a date range plus the live health status of the herd.

- events of the range (Ecuador days) by type: count and cost;
- the events themselves (newest first);
- active milk withdrawals, udder classification counts (and the infected
  cows) and protocol applications due, all as of `as_of` = min(date_to, today).
Optional filters: the animal filters of the other reports (animal_ids, labels,
breed, lot, status).
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID

from src.application.services.health_protocols import load_protocols_due
from src.application.services.udder_health import count_by_classification, load_udder_status
from src.interfaces.http.schemas.reports import ReportRequest, ReportResponse
from src.utils.datetime_tz import local_date, local_today

EVENT_TYPE_LABELS = {
    "VACCINATION": "Vacunación",
    "TREATMENT": "Tratamiento",
    "VET_OBSERVATION": "Observación veterinaria",
    "EMERGENCY": "Emergencia",
}
MAX_EVENTS = 5000


def summarize_events(records) -> list[dict]:
    """[{event_type, label, count, cost}] for every type, in a fixed order."""
    out = []
    for etype, label in EVENT_TYPE_LABELS.items():
        of_type = [r for r in records if r.event_type == etype]
        out.append(
            {
                "event_type": etype,
                "label": label,
                "count": len(of_type),
                "cost": sum((r.cost or Decimal("0") for r in of_type), Decimal("0")),
            }
        )
    return out


async def build_health_report_data(
    uow, tenant_id: UUID, date_from: date, date_to: date, animal_ids: set[UUID] | None
) -> dict:
    as_of = min(date_to, local_today())
    records, _ = await uow.health_records.list_for_tenant(
        tenant_id, date_from=date_from, date_to=date_to, limit=MAX_EVENTS
    )
    if animal_ids is not None:
        records = [r for r in records if r.animal_id in animal_ids]
    withdrawals = await uow.health_records.get_active_withdrawals(tenant_id, as_of)
    udder = await load_udder_status(uow, tenant_id, on_date=as_of)
    due = await load_protocols_due(uow, tenant_id, as_of)

    involved = {r.animal_id for r in records} | {r.animal_id for r in withdrawals} | set(udder)
    animals = await uow.animals.get_many(tenant_id, involved)
    statuses = await uow.animal_statuses.list_for_tenant(tenant_id)
    gone = {s.id for s in statuses if not s.is_active}

    def keep(aid: UUID) -> bool:
        a = animals.get(aid)
        return a is not None and (animal_ids is None or aid in animal_ids)

    def active(aid: UUID) -> bool:
        a = animals.get(aid)
        return keep(aid) and a.disposition_at is None and a.status_id not in gone

    def label(aid: UUID) -> str:
        a = animals.get(aid)
        return " ".join(x for x in (a.tag, a.name) if x) if a else "—"

    # Records of deleted animals are left out everywhere (totals and list alike).
    records = [r for r in records if keep(r.animal_id)]

    best_withdrawal: dict[UUID, object] = {}
    for r in withdrawals:
        if active(r.animal_id) and (
            r.animal_id not in best_withdrawal
            or r.withdrawal_until > best_withdrawal[r.animal_id].withdrawal_until
        ):
            best_withdrawal[r.animal_id] = r
    udder_live = [u for aid, u in udder.items() if active(aid)]
    due = [d for d in due if animal_ids is None or d.animal.id in animal_ids]

    return {
        "period_from": date_from,
        "period_to": date_to,
        "as_of": as_of,
        "by_type": summarize_events(records),
        "total_events": len(records),
        "total_cost": sum((r.cost or Decimal("0") for r in records), Decimal("0")),
        "events": [
            {
                "date": local_date(r.occurred_at),
                "animal_id": r.animal_id,
                "animal": label(r.animal_id),
                "event_type": r.event_type,
                "type_label": EVENT_TYPE_LABELS.get(r.event_type, r.event_type),
                "product": r.medication or r.vaccine_name,
                "veterinarian": r.veterinarian,
                "cost": r.cost,
                "withdrawal_until": r.withdrawal_until,
                "notes": r.notes,
            }
            for r in records
        ],
        "active_withdrawals": sorted(
            (
                {
                    "animal_id": aid,
                    "animal": label(aid),
                    "until": r.withdrawal_until,
                    "product": r.medication or r.vaccine_name,
                    "record_id": r.id,
                }
                for aid, r in best_withdrawal.items()
            ),
            key=lambda x: x["until"],
        ),
        "udder_summary": count_by_classification(udder_live),
        "udder_alerts": [
            {
                "animal_id": u.animal_id,
                "animal": label(u.animal_id),
                "classification": u.classification,
                "last_test_on": u.last_test.tested_on,
                "positive_quarters": u.last_test.positive_quarters,
            }
            for u in udder_live
            if u.classification in ("INFECTADA", "CRONICA")
        ],
        "protocols_due": [
            {
                "protocol_id": d.protocol.id,
                "protocol": d.protocol.name,
                "animal_id": d.animal.id,
                "animal": label(d.animal.id) if d.animal.id in animals else d.animal.tag,
                "due_date": d.due_date,
                "status": d.status,
                "first_time": d.first_time,
            }
            for d in due
        ],
    }


def _jsonable(obj):
    if isinstance(obj, dict):
        return {k: _jsonable(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_jsonable(v) for v in obj]
    if isinstance(obj, Decimal):
        return round(float(obj), 2)
    if isinstance(obj, (date, datetime)):
        return obj.isoformat()
    if isinstance(obj, UUID):
        return str(obj)
    return obj


async def generate_health_report(
    service, tenant_id: UUID, request: ReportRequest, uow, include_cost: bool = True
) -> ReportResponse:
    animal_ids = await service._get_filtered_animal_ids(tenant_id, request, uow)
    data = await build_health_report_data(
        uow,
        tenant_id,
        request.date_from,
        request.date_to,
        set(animal_ids) if animal_ids is not None else None,
    )
    if not include_cost:
        for row in (data, *data["by_type"], *data["events"]):
            row.pop("total_cost", None)
            row.pop("cost", None)
    report_id = str(uuid.uuid4())
    name = f"salud_{request.date_from}_{request.date_to}"
    if request.format == "json":
        return ReportResponse(
            report_id=report_id,
            title="Reporte de Salud",
            generated_at=datetime.now(UTC).isoformat(),
            format="json",
            data=_jsonable(data),
            file_name=f"{name}.json",
        )

    pdf = service.pdf_generator
    elements = []
    elements.extend(
        pdf.create_header(
            "Reporte de Salud",
            f"Período: {request.date_from:%d/%m/%Y} - {request.date_to:%d/%m/%Y}",
        )
    )
    kpis = {"Eventos sanitarios": data["total_events"]}
    if include_cost:
        kpis["Costo total"] = data["total_cost"]
    for t in data["by_type"]:
        kpis[t["label"]] = t["count"]
    kpis["En retiro de leche"] = len(data["active_withdrawals"])
    for k, v in data["udder_summary"].items():
        kpis[f"Ubre {k.lower()}"] = v
    kpis["Aplicaciones por hacer"] = len(data["protocols_due"])
    elements.extend(pdf.create_kpi_section(f"Resumen (al {data['as_of']:%d/%m/%Y})", kpis))
    elements.extend(
        pdf.create_table_section(
            "Retiros de leche activos",
            [
                {"animal": w["animal"], "hasta": w["until"], "producto": w["product"]}
                for w in data["active_withdrawals"]
            ],
            ["Animal", "Hasta", "Producto"],
        )
    )
    elements.extend(
        pdf.create_table_section(
            "Ubre: infectadas y crónicas",
            [
                {
                    "animal": u["animal"],
                    "clasificación": u["classification"],
                    "última_prueba": u["last_test_on"],
                    "cuartos": ", ".join(u["positive_quarters"]),
                }
                for u in data["udder_alerts"]
            ],
            ["Animal", "Clasificación", "Última prueba", "Cuartos"],
        )
    )
    elements.extend(
        pdf.create_table_section(
            "Vacunas y protocolos por aplicar",
            [
                {
                    "protocolo": d["protocol"],
                    "animal": d["animal"],
                    "fecha": d["due_date"],
                    "estado": {"OVERDUE": "Atrasado", "DUE": "Hoy"}.get(d["status"], "Próximo"),
                }
                for d in data["protocols_due"][:200]
            ],
            ["Protocolo", "Animal", "Fecha", "Estado"],
        )
    )
    elements.extend(
        pdf.create_table_section(
            "Eventos del período",
            [
                {
                    "fecha": e["date"],
                    "animal": e["animal"],
                    "tipo": e["type_label"],
                    "producto": e["product"],
                    "costo": e["cost"],
                }
                for e in data["events"][:500]
            ],
            ["Fecha", "Animal", "Tipo", "Producto", "Costo"],
        )
    )
    return ReportResponse(
        report_id=report_id,
        title="Reporte de Salud",
        generated_at=datetime.now(UTC).isoformat(),
        format="pdf",
        content=pdf.generate_pdf(elements),
        file_name=f"{name}.pdf",
    )
