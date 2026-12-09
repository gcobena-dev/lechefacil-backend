from __future__ import annotations

from datetime import UTC, date, datetime
from uuid import uuid4

import pytest

from src.application.errors import ValidationError
from src.application.services import genealogy
from src.infrastructure.db.orm.sire_catalog import SireCatalogORM
from src.infrastructure.db.session import SQLAlchemyUnitOfWork
from tests.unit.db_helpers import make_animal, sqlite_session_factory

T = uuid4()


def sire(name, animal_id=None):
    now = datetime.now(UTC)
    return SireCatalogORM(
        id=uuid4(),
        tenant_id=T,
        name=name,
        animal_id=animal_id,
        is_active=True,
        created_at=now,
        updated_at=now,
        version=1,
    )


async def seed(uow):
    """granny → mom → (calf1 by catalog bull, calf2 by herd bull); bull is also in the catalog."""
    granny = make_animal(T, "001", birth_date=date(2015, 1, 1))
    bull = make_animal(T, "T1", sex="MALE", birth_date=date(2016, 1, 1))
    eliseo = sire("ELISEO")
    bull_entry = sire("TORO HATO", animal_id=bull.id)
    mom = make_animal(T, "010", dam_id=granny.id, birth_date=date(2019, 1, 1))
    calf1 = make_animal(
        T, "020", dam_id=mom.id, sire_catalog_id=eliseo.id, birth_date=date(2022, 1, 1)
    )
    calf2 = make_animal(
        T, "021", sex="MALE", dam_id=mom.id, sire_id=bull.id, birth_date=date(2023, 1, 1)
    )
    gcalf = make_animal(T, "030", dam_id=calf1.id, birth_date=date(2025, 1, 1))
    orphan = make_animal(T, "040", birth_date=date(2024, 1, 1))
    old = make_animal(T, "050", birth_date=date(2010, 1, 1))
    uow.session.add_all([granny, bull, eliseo, bull_entry, mom, calf1, calf2, gcalf, orphan, old])
    await uow.session.flush()
    return dict(
        granny=granny,
        bull=bull,
        eliseo=eliseo,
        bull_entry=bull_entry,
        mom=mom,
        calf1=calf1,
        calf2=calf2,
        gcalf=gcalf,
        orphan=orphan,
        old=old,
    )


@pytest.mark.asyncio
async def test_offspring_of_a_cow_with_other_parent_and_next_generation(tmp_path):
    async with sqlite_session_factory(tmp_path / "g.db") as factory:
        async with SQLAlchemyUnitOfWork(factory) as uow:
            a = await seed(uow)
            res = await genealogy.offspring(uow, T, animal_id=a["mom"].id)
            assert [o.animal.tag for o in res.items] == ["020", "021"]
            assert [o.via for o in res.items] == ["DAM", "DAM"]
            assert res.items[0].other_parent.kind == "catalog"
            assert res.items[0].other_parent.label == "ELISEO"
            assert res.items[1].other_parent.kind == "animal"
            assert [o.children for o in res.items] == [1, 0]
            assert res.summary["females"] == 1 and res.summary["males"] == 1
            assert res.summary["grandchildren"] == 1


@pytest.mark.asyncio
async def test_herd_bull_and_his_catalog_entry_share_offspring(tmp_path):
    async with sqlite_session_factory(tmp_path / "g.db") as factory:
        async with SQLAlchemyUnitOfWork(factory) as uow:
            a = await seed(uow)
            a["orphan"].sire_catalog_id = a["bull_entry"].id
            await uow.session.flush()
            by_animal = await genealogy.offspring(uow, T, animal_id=a["bull"].id)
            by_catalog = await genealogy.offspring(uow, T, sire_catalog_id=a["bull_entry"].id)
            tags = ["021", "040"]
            assert sorted(o.animal.tag for o in by_animal.items) == tags
            assert sorted(o.animal.tag for o in by_catalog.items) == tags
            assert all(o.via == "SIRE" for o in by_animal.items)
            # From the sire's side the other parent is the dam
            assert (
                next(o for o in by_animal.items if o.animal.tag == "021").other_parent.label
                == "010"
            )


@pytest.mark.asyncio
async def test_ancestry_two_generations(tmp_path):
    async with sqlite_session_factory(tmp_path / "g.db") as factory:
        async with SQLAlchemyUnitOfWork(factory) as uow:
            a = await seed(uow)
            tree = await genealogy.ancestry(uow, T, a["calf1"].id)
            assert tree["dam"]["label"] == "010"
            assert tree["dam"]["dam"]["label"] == "001"
            assert tree["dam"]["sire"] is None
            assert tree["sire"] == {
                "kind": "catalog",
                "id": a["eliseo"].id,
                "label": "ELISEO",
                "dam": None,
                "sire": None,
            }


@pytest.mark.asyncio
async def test_link_offspring_rules(tmp_path):
    async with sqlite_session_factory(tmp_path / "g.db") as factory:
        async with SQLAlchemyUnitOfWork(factory) as uow:
            a = await seed(uow)
            res = await genealogy.link_offspring(
                uow,
                T,
                [a["orphan"].id, a["calf1"].id, a["granny"].id, a["old"].id, a["mom"].id],
                animal_id=a["mom"].id,
            )
            assert res.linked == [a["orphan"].id]
            assert dict(res.skipped) == {
                a["calf1"].id: "already_linked",
                a["granny"].id: "would_loop",
                a["old"].id: "born_before_parent",
                a["mom"].id: "would_loop",
            }
            # A child that already has a dam is never overwritten
            res = await genealogy.link_offspring(uow, T, [a["gcalf"].id], animal_id=a["mom"].id)
            assert res.skipped == [(a["gcalf"].id, "has_other_parent")]
            assert (await uow.animals.get(T, a["orphan"].id)).dam_id == a["mom"].id


@pytest.mark.asyncio
async def test_link_as_sire_and_catalog_and_unlink(tmp_path):
    async with sqlite_session_factory(tmp_path / "g.db") as factory:
        async with SQLAlchemyUnitOfWork(factory) as uow:
            a = await seed(uow)
            # calf1 already has ELISEO; calf2 is already the herd bull's
            res = await genealogy.link_offspring(
                uow, T, [a["orphan"].id, a["calf1"].id, a["calf2"].id], animal_id=a["bull"].id
            )
            assert res.linked == [a["orphan"].id]
            assert dict(res.skipped) == {
                a["calf1"].id: "has_other_parent",
                a["calf2"].id: "already_linked",
            }
            # Through his catalog entry, a child pointing at the herd bull is his too
            res = await genealogy.link_offspring(
                uow, T, [a["calf2"].id, a["gcalf"].id], sire_catalog_id=a["bull_entry"].id
            )
            assert res.linked == [a["gcalf"].id]
            assert res.skipped == [(a["calf2"].id, "already_linked")]

            await genealogy.unlink_offspring(uow, T, a["orphan"].id, animal_id=a["bull"].id)
            assert (await uow.animals.get(T, a["orphan"].id)).sire_id is None
            with pytest.raises(ValidationError):
                await genealogy.unlink_offspring(uow, T, a["orphan"].id, animal_id=a["bull"].id)
            # gcalf was linked through the catalog entry: the herd bull can unlink it too
            await genealogy.unlink_offspring(uow, T, a["gcalf"].id, animal_id=a["bull"].id)
            assert (await uow.animals.get(T, a["gcalf"].id)).sire_catalog_id is None


@pytest.mark.asyncio
async def test_link_needs_the_parent_sex(tmp_path):
    async with sqlite_session_factory(tmp_path / "g.db") as factory:
        async with SQLAlchemyUnitOfWork(factory) as uow:
            a = await seed(uow)
            a["old"].sex = None
            await uow.session.flush()
            with pytest.raises(ValidationError):
                await genealogy.link_offspring(uow, T, [a["orphan"].id], animal_id=a["old"].id)


@pytest.mark.asyncio
async def test_siblings_full_and_half(tmp_path):
    async with sqlite_session_factory(tmp_path / "g.db") as factory:
        async with SQLAlchemyUnitOfWork(factory) as uow:
            a = await seed(uow)
            # Same dam and same catalog bull as calf1: full sister
            full = make_animal(
                T,
                "022",
                dam_id=a["mom"].id,
                sire_catalog_id=a["eliseo"].id,
                birth_date=date(2024, 6, 1),
            )
            # Another cow's daughter by ELISEO: paternal half sister
            half = make_animal(
                T, "023", sire_catalog_id=a["eliseo"].id, birth_date=date(2024, 7, 1)
            )
            uow.session.add_all([full, half])
            await uow.session.flush()
            sibs = await genealogy.siblings(uow, T, a["calf1"].id)
            assert [(s.offspring.animal.tag, s.relation) for s in sibs] == [
                ("022", "FULL"),
                ("021", "MATERNAL"),
                ("023", "PATERNAL"),
            ]
