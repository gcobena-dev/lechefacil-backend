"""Genealogy read live from the animals' own parent columns.

Each animal stores its dam (`dam_id`) and its sire: a herd bull (`sire_id`), a
catalog bull (`sire_catalog_id`, AI semen) or an external code. A catalog entry
can be linked to a herd bull (`sire_catalog.animal_id`): then both are the same
sire and their offspring are merged.

- Offspring: the animals that point at this one (reverse lookup), with how many
  offspring each of them has in turn (to open the next generation).
- Ancestry: parents and grandparents. Siblings: full and half, by dam or sire.
- Progeny production: daughters' milk against the herd (services.progeny).
- Linking: set this animal as dam (female) or sire (male) of existing animals,
  to fill in history quickly. Never writes a copy of the parent anywhere else.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import date, timedelta
from uuid import UUID

from src.application.errors import NotFound, ValidationError
from src.application.services import progeny
from src.application.services import progeny_metrics as progeny_metrics_mod
from src.application.services.herd_status import FEMALE_STATUS_CODES
from src.domain.models.animal import Animal

INACTIVE = {"SOLD": "sold", "DEAD": "dead", "CULLED": "culled"}
MAX_DEPTH = 12


@dataclass(slots=True)
class ParentRef:
    kind: str  # "animal" | "catalog" | "external"
    id: UUID | None
    label: str


@dataclass(slots=True)
class Offspring:
    animal: Animal
    via: str  # "DAM" | "SIRE": how the queried parent relates to it
    status_code: str | None
    status_name: str | None
    other_parent: ParentRef | None
    children: int


@dataclass(slots=True)
class OffspringResult:
    items: list[Offspring]
    summary: dict = field(default_factory=dict)


def _label(a: Animal) -> str:
    return " · ".join(x for x in (a.tag, a.name) if x)


def is_female(animal: Animal, status_code: str | None) -> bool | None:
    """True / False by sex; with no sex recorded, a female-only status says female."""
    if animal.sex == "FEMALE":
        return True
    if animal.sex == "MALE":
        return False
    if status_code in FEMALE_STATUS_CODES:
        return True
    return None


async def _status_map(uow, tenant_id) -> dict[UUID, tuple[str, str]]:
    try:
        statuses = await uow.animal_statuses.list_for_tenant(tenant_id)
    except Exception:  # pragma: no cover - statuses table missing in some test setups
        return {}
    return {s.id: (s.code, s.get_name("es")) for s in statuses}


async def _sire_ref(uow, tenant_id, child: Animal, herd: dict[UUID, Animal]) -> ParentRef | None:
    if child.sire_id:
        bull = herd.get(child.sire_id) or await uow.animals.get(tenant_id, child.sire_id)
        if bull:
            return ParentRef("animal", bull.id, _label(bull))
    if child.sire_catalog_id:
        entry = await uow.sire_catalog.get(tenant_id, child.sire_catalog_id)
        if entry:
            return ParentRef("catalog", entry.id, entry.name)
    if child.external_sire_code:
        return ParentRef("external", None, child.external_sire_code)
    return None


async def offspring(
    uow, tenant_id: UUID, *, animal_id: UUID | None = None, sire_catalog_id: UUID | None = None
) -> OffspringResult:
    """Offspring of a herd animal (as dam or sire) or of a catalog bull."""
    parent_ids: list[UUID] = []
    catalog_ids: list[UUID] = []
    if animal_id is not None:
        if not await uow.animals.get(tenant_id, animal_id):
            raise NotFound("Animal not found")
        parent_ids.append(animal_id)
        entry = await uow.sire_catalog.get_by_animal(tenant_id, animal_id)
        if entry:
            catalog_ids.append(entry.id)
    if sire_catalog_id is not None:
        entry = await uow.sire_catalog.get(tenant_id, sire_catalog_id)
        if not entry:
            raise NotFound("Sire not found")
        catalog_ids.append(entry.id)
        if entry.animal_id:
            parent_ids.append(entry.animal_id)

    kids = await uow.animals.list_offspring(
        tenant_id, parent_ids=parent_ids, sire_catalog_ids=catalog_ids
    )
    grandkids = await uow.animals.list_offspring(tenant_id, parent_ids=[k.id for k in kids])
    children = Counter()
    for g in grandkids:
        for pid in {g.dam_id, g.sire_id}:
            if pid:
                children[pid] += 1
    statuses = await _status_map(uow, tenant_id)
    dams = await uow.animals.get_many(tenant_id, {k.dam_id for k in kids if k.dam_id})
    herd_bulls = await uow.animals.get_many(tenant_id, {k.sire_id for k in kids if k.sire_id})

    items = []
    for k in kids:
        via = "DAM" if k.dam_id in parent_ids else "SIRE"
        code, name = statuses.get(k.status_id, (None, None))
        if via == "DAM":
            other = await _sire_ref(uow, tenant_id, k, herd_bulls)
        else:
            dam = dams.get(k.dam_id) if k.dam_id else None
            other = ParentRef("animal", dam.id, _label(dam)) if dam else None
        items.append(Offspring(k, via, code, name, other, children[k.id]))

    def gone(o: Offspring) -> str | None:
        if o.status_code in INACTIVE:
            return INACTIVE[o.status_code]
        return "sold" if o.animal.disposition_at else None

    summary = {
        "total": len(items),
        "females": sum(1 for o in items if o.animal.sex == "FEMALE"),
        "males": sum(1 for o in items if o.animal.sex == "MALE"),
        "in_herd": sum(1 for o in items if gone(o) is None),
        "sold": sum(1 for o in items if gone(o) == "sold"),
        "dead": sum(1 for o in items if gone(o) == "dead"),
        "culled": sum(1 for o in items if gone(o) == "culled"),
        "grandchildren": len(grandkids),
    }
    return OffspringResult(items, summary)


async def ancestry(uow, tenant_id: UUID, animal_id: UUID, depth: int = 2) -> dict:
    """{"dam": node, "sire": node} with `depth` generations; node = kind/id/label/dam/sire."""
    animal = await uow.animals.get(tenant_id, animal_id)
    if not animal:
        raise NotFound("Animal not found")

    async def node_for(child: Animal, relation: str, level: int) -> dict | None:
        if relation == "dam":
            if not child.dam_id:
                return None
            parent = await uow.animals.get(tenant_id, child.dam_id)
            if not parent:
                return None
            ref = ParentRef("animal", parent.id, _label(parent))
        else:
            ref = await _sire_ref(uow, tenant_id, child, {})
            if ref is None:
                return None
            parent = None
            if ref.kind == "animal":
                parent = await uow.animals.get(tenant_id, ref.id)
            elif ref.kind == "catalog":
                entry = await uow.sire_catalog.get(tenant_id, ref.id)
                if entry and entry.animal_id:  # catalog bull born in the herd
                    parent = await uow.animals.get(tenant_id, entry.animal_id)
        node = {"kind": ref.kind, "id": ref.id, "label": ref.label, "dam": None, "sire": None}
        if ref.kind == "catalog" and parent is not None:
            node["animal_id"] = parent.id
        if parent is not None and level < depth:
            node["dam"] = await node_for(parent, "dam", level + 1)
            node["sire"] = await node_for(parent, "sire", level + 1)
        return node

    return {"dam": await node_for(animal, "dam", 1), "sire": await node_for(animal, "sire", 1)}


async def _ancestor_ids(uow, tenant_id: UUID, animal: Animal) -> set[UUID]:
    """Every herd ancestor of `animal` (to refuse a loop: a cow cannot be her own granddam)."""
    seen: set[UUID] = set()
    frontier = [animal]
    for _ in range(MAX_DEPTH):
        ids = {p for a in frontier for p in (a.dam_id, a.sire_id) if p and p not in seen}
        if not ids:
            break
        seen |= ids
        frontier = list((await uow.animals.get_many(tenant_id, ids)).values())
    return seen


@dataclass(slots=True)
class LinkResult:
    linked: list[UUID]
    skipped: list[tuple[UUID, str]]


def _born_before(parent_birth: date | None, child_birth: date | None) -> bool:
    return parent_birth is None or child_birth is None or parent_birth < child_birth


async def link_offspring(
    uow,
    tenant_id: UUID,
    child_ids: list[UUID],
    *,
    animal_id: UUID | None = None,
    sire_catalog_id: UUID | None = None,
) -> LinkResult:
    """Make existing animals offspring of a herd animal (dam or sire by its sex)
    or of a catalog bull. A child whose parent of that role is already someone
    else is skipped with a reason, never overwritten."""
    if animal_id is not None:
        parent = await uow.animals.get(tenant_id, animal_id)
        if not parent:
            raise NotFound("Animal not found")
        code = (await _status_map(uow, tenant_id)).get(parent.status_id, (None, None))[0]
        female = is_female(parent, code)
        if female is None:
            raise ValidationError("Registra primero el sexo de este animal")
        column = "dam_id" if female else "sire_id"
        target = animal_id
        ancestors = await _ancestor_ids(uow, tenant_id, parent)
        parent_birth = parent.birth_date
        # A herd bull that is also in the catalog: a child with that catalog
        # entry as sire is already his.
        entry = None if female else await uow.sire_catalog.get_by_animal(tenant_id, animal_id)
        same_sire = entry.id if entry else None
    else:
        entry = await uow.sire_catalog.get(tenant_id, sire_catalog_id)
        if not entry:
            raise NotFound("Sire not found")
        column, target, ancestors, parent_birth = "sire_catalog_id", entry.id, set(), None
        same_sire = entry.animal_id

    children = await uow.animals.get_many(tenant_id, set(child_ids))
    linked: list[UUID] = []
    skipped: list[tuple[UUID, str]] = []
    for cid in dict.fromkeys(child_ids):
        child = children.get(cid)
        if child is None:
            skipped.append((cid, "not_found"))
            continue
        current = getattr(child, column)
        other_sire = child.sire_catalog_id if column == "sire_id" else child.sire_id
        if current == target or (same_sire is not None and other_sire == same_sire):
            skipped.append((cid, "already_linked"))
        elif cid == target or cid in ancestors:
            skipped.append((cid, "would_loop"))
        elif current is not None or (
            column != "dam_id" and (child.sire_id or child.sire_catalog_id)
        ):
            skipped.append((cid, "has_other_parent"))
        elif not _born_before(parent_birth, child.birth_date):
            skipped.append((cid, "born_before_parent"))
        else:
            updated = await uow.animals.update(
                tenant_id, cid, data={column: target}, expected_version=child.version
            )
            if updated is None:
                skipped.append((cid, "changed_meanwhile"))
            else:
                linked.append(cid)
    return LinkResult(linked, skipped)


async def unlink_offspring(
    uow,
    tenant_id: UUID,
    child_id: UUID,
    *,
    animal_id: UUID | None = None,
    sire_catalog_id: UUID | None = None,
) -> None:
    child = await uow.animals.get(tenant_id, child_id)
    if not child:
        raise NotFound("Animal not found")
    # A herd bull and his catalog entry are the same sire: unlink from either side
    if animal_id is not None:
        entry = await uow.sire_catalog.get_by_animal(tenant_id, animal_id)
        bull_id, catalog_id = animal_id, entry.id if entry else None
    else:
        entry = await uow.sire_catalog.get(tenant_id, sire_catalog_id)
        bull_id, catalog_id = (entry.animal_id if entry else None), sire_catalog_id
    if animal_id is not None and child.dam_id == animal_id:
        column = "dam_id"
    elif bull_id is not None and child.sire_id == bull_id:
        column = "sire_id"
    elif catalog_id is not None and child.sire_catalog_id == catalog_id:
        column = "sire_catalog_id"
    else:
        raise ValidationError("Ese animal no es cría de este")
    if (
        await uow.animals.update(
            tenant_id, child_id, data={column: None}, expected_version=child.version
        )
        is None
    ):
        raise ValidationError("El animal cambió mientras tanto; vuelve a intentar")


@dataclass(slots=True)
class Sibling:
    offspring: Offspring  # as seen from the shared parent (other_parent = the other one)
    relation: str  # "FULL" | "MATERNAL" | "PATERNAL"


async def siblings(uow, tenant_id: UUID, animal_id: UUID) -> list[Sibling]:
    """Full siblings and half siblings by dam or by sire (herd bull or catalog bull)."""
    animal = await uow.animals.get(tenant_id, animal_id)
    if not animal:
        raise NotFound("Animal not found")
    maternal: dict[UUID, Offspring] = {}
    paternal: dict[UUID, Offspring] = {}
    if animal.dam_id:
        res = await offspring(uow, tenant_id, animal_id=animal.dam_id)
        maternal = {o.animal.id: o for o in res.items}
    if animal.sire_id:
        res = await offspring(uow, tenant_id, animal_id=animal.sire_id)
        paternal = {o.animal.id: o for o in res.items}
    elif animal.sire_catalog_id:
        res = await offspring(uow, tenant_id, sire_catalog_id=animal.sire_catalog_id)
        paternal = {o.animal.id: o for o in res.items}
    out = []
    for sid in dict.fromkeys([*maternal, *paternal]):
        if sid == animal_id:
            continue
        if sid in maternal and sid in paternal:
            out.append(Sibling(maternal[sid], "FULL"))
        elif sid in maternal:
            out.append(Sibling(maternal[sid], "MATERNAL"))
        else:
            out.append(Sibling(paternal[sid], "PATERNAL"))
    order = {"FULL": 0, "MATERNAL": 1, "PATERNAL": 2}
    out.sort(key=lambda s: (order[s.relation], s.offspring.animal.birth_date or date.max))
    return out


#: How far back the daughters' production is compared.
PROGENY_WINDOW_DAYS = 365


async def progeny_production(
    uow,
    tenant_id: UUID,
    on_date: date,
    *,
    animal_id: UUID | None = None,
    sire_catalog_id: UUID | None = None,
):
    """Daughters' milk against the herd at the same lactation stage (see services.progeny)."""
    kids = await offspring(uow, tenant_id, animal_id=animal_id, sire_catalog_id=sire_catalog_id)
    daughter_ids = [o.animal.id for o in kids.items if o.animal.sex != "MALE"]
    start = on_date - timedelta(days=PROGENY_WINDOW_DAYS)
    daily = await uow.milk_productions.daily_totals(tenant_id, start, on_date)
    lactations = await uow.lactations.list_started_by(tenant_id, on_date)
    spans = [
        progeny.LactationSpan(x.animal_id, x.number, x.start_date, x.end_date) for x in lactations
    ]
    result = progeny.compare(progeny.cow_days(daily, spans), daughter_ids)
    labels = {o.animal.id: o.animal for o in kids.items}
    return result, labels, start


@dataclass(slots=True)
class HerdRecords:
    facts: progeny_metrics_mod.Facts
    animals: list[Animal]
    females: set[UUID]
    cow_days: list[progeny.CowDay]


async def load_herd_records(uow, tenant_id: UUID, on_date: date) -> HerdRecords:
    """Everything the per-sire figures need, loaded once for the whole herd."""
    statuses = await _status_map(uow, tenant_id)
    animals = await uow.animals.list_all(tenant_id)
    code = {a.id: statuses.get(a.status_id, (None, None))[0] for a in animals}
    spans = [
        progeny.LactationSpan(x.animal_id, x.number, x.start_date, x.end_date)
        for x in await uow.lactations.list_started_by(tenant_id, on_date)
    ]
    facts = progeny_metrics_mod.Facts(
        today=on_date,
        birth={a.id: a.birth_date for a in animals if a.birth_date},
        spans=spans,
        services=[
            progeny_metrics_mod.service_from_row(r)
            for r in await uow.inseminations.list_outcomes(tenant_id)
        ],
        gone={
            a.id: (
                code[a.id]
                if code[a.id] in progeny_metrics_mod.GONE
                else ("SOLD" if a.disposition_at else None)
            )
            for a in animals
        },
    )
    start = on_date - timedelta(days=PROGENY_WINDOW_DAYS)
    daily = await uow.milk_productions.daily_totals(tenant_id, start, on_date)
    return HerdRecords(
        facts,
        animals,
        {a.id for a in animals if is_female(a, code[a.id])},
        progeny.cow_days(daily, spans),
    )


async def progeny_metrics(
    uow,
    tenant_id: UUID,
    on_date: date,
    *,
    animal_id: UUID | None = None,
    sire_catalog_id: UUID | None = None,
) -> list[progeny_metrics_mod.Metric]:
    """A bull's service results and his (or a cow's) daughters' figures, against the herd."""
    kids = await offspring(uow, tenant_id, animal_id=animal_id, sire_catalog_id=sire_catalog_id)
    herd = await load_herd_records(uow, tenant_id, on_date)
    daughters = {o.animal.id for o in kids.items if o.animal.sex != "MALE"}
    others = herd.females - daughters - ({animal_id} if animal_id else set())
    metrics = []
    # A bull's services are recorded against his catalog entry
    sire_ids: set[UUID] = set()
    if sire_catalog_id is not None:
        sire_ids.add(sire_catalog_id)
    elif animal_id is not None:
        entry = await uow.sire_catalog.get_by_animal(tenant_id, animal_id)
        if entry:
            sire_ids.add(entry.id)
    if sire_ids:
        metrics += progeny_metrics_mod.service_metrics(herd.facts, sire_ids)
    metrics += progeny_metrics_mod.daughters_metrics(herd.facts, daughters, others)
    return metrics


@dataclass(slots=True)
class SireRow:
    label: str
    sire_catalog_id: UUID | None
    animal_id: UUID | None
    offspring: int
    daughters: int
    milk: progeny.ProgenyComparison | None
    metrics: list[progeny_metrics_mod.Metric]


async def sires_report(
    uow, tenant_id: UUID, on_date: date
) -> tuple[list[SireRow], list[progeny_metrics_mod.Metric]]:
    """Every bull with daughters or services, each against the rest of the herd;
    plus the herd's own figures as the reference line."""
    herd = await load_herd_records(uow, tenant_id, on_date)
    entries = await uow.sire_catalog.list(tenant_id, active_only=False)
    by_animal = {e.animal_id: e for e in entries if e.animal_id}
    herd_by_id = {a.id: a for a in herd.animals}
    # Herd bulls used as sire without a catalog entry are bulls too
    bulls = {a.sire_id for a in herd.animals if a.sire_id and a.sire_id not in by_animal}

    sires: list[tuple[str, UUID | None, UUID | None]] = [
        (e.name, e.id, e.animal_id) for e in entries
    ] + [(_label(herd_by_id[b]), None, b) for b in bulls if b in herd_by_id]
    rows = []
    for label, catalog_id, bull_id in sires:
        kids = [
            a
            for a in herd.animals
            if (catalog_id and a.sire_catalog_id == catalog_id)
            or (bull_id and a.sire_id == bull_id)
        ]
        daughters = {a.id for a in kids if a.sex != "MALE"}
        metrics = progeny_metrics_mod.service_metrics(
            herd.facts, {catalog_id} if catalog_id else set()
        )
        if not kids and not metrics:
            continue
        milk = progeny.compare(herd.cow_days, list(daughters)) if daughters else None
        metrics += progeny_metrics_mod.daughters_metrics(
            herd.facts, daughters, herd.females - daughters
        )
        rows.append(SireRow(label, catalog_id, bull_id, len(kids), len(daughters), milk, metrics))
    rows.sort(key=lambda r: (-r.daughters, -r.offspring, r.label))
    # The herd's own figures: every female, and every service whatever the bull
    reference = progeny_metrics_mod.daughters_metrics(herd.facts, herd.females, set())
    all_sires = {s.sire_catalog_id for s in herd.facts.services}
    reference += progeny_metrics_mod.service_metrics(herd.facts, all_sires)
    return rows, reference
