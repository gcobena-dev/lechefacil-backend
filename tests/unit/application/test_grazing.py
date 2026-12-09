from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest

from src.application.errors import ValidationError
from src.application.services.grazing import accrue_contract, accrued_costs, open_heads
from src.application.services.margin import compute_margin
from src.domain.models.grazing import GrazingContract, GrazingStay
from src.domain.value_objects.role import Role
from src.infrastructure.auth.context import AuthContext
from src.infrastructure.db.orm.lot import LotORM
from src.infrastructure.db.session import SQLAlchemyUnitOfWork
from src.interfaces.http.routers import grazing as api
from src.interfaces.http.schemas.grazing import (
    GrazingContractCreate,
    GrazingStaysAdd,
    GrazingStaysExit,
)
from tests.unit.db_helpers import make_animal, sqlite_session_factory

T = uuid4()


def per_head(rate="15", start=date(2026, 1, 1), end=None):
    return GrazingContract.create(
        T, "PER_HEAD", "Potrero", start, end_date=end, rate_per_head=Decimal(rate)
    )


def stay(contract, start, end=None):
    return GrazingStay.create(T, contract.id, uuid4(), start, end_date=end)


def r(x):
    return {k: v.quantize(Decimal("0.01")) for k, v in x.items()}


def test_per_head_whole_months_and_a_half_month_arrival():
    c = per_head("15")
    stays = [stay(c, date(2026, 1, 1)), stay(c, date(2026, 4, 16))]  # April has 30 days
    got = r(accrue_contract(c, stays, date(2026, 3, 1), date(2026, 4, 30)))
    assert got == {"2026-03": Decimal("15.00"), "2026-04": Decimal("22.50")}


def test_per_head_exit_and_contract_end_cut_the_stay():
    c = per_head("12", end=date(2026, 5, 31))
    stays = [stay(c, date(2026, 5, 1), date(2026, 5, 10)), stay(c, date(2026, 5, 1))]
    got = r(accrue_contract(c, stays, date(2026, 5, 1), date(2026, 7, 31)))
    # 10 of 31 days + the whole month; nothing after the contract ends
    assert got == {"2026-05": (Decimal("12") * 10 / 31 + 12).quantize(Decimal("0.01"))}


def test_deleted_stay_and_report_window_mid_month():
    c = per_head("30")
    gone = stay(c, date(2026, 6, 1))
    gone.deleted_at = datetime.now(UTC)
    s = stay(c, date(2026, 6, 1))
    got = r(accrue_contract(c, [gone, s], date(2026, 6, 16), date(2026, 6, 30)))
    assert got == {"2026-06": Decimal("15.00")}


def test_lease_spread_evenly_by_day():
    c = GrazingContract.create(
        T,
        "LEASE",
        "Terreno",
        date(2026, 1, 1),
        end_date=date(2028, 12, 31),
        total_amount=Decimal("6000"),
    )
    got = accrue_contract(c, [], date(2026, 1, 1), date(2028, 12, 31))
    assert len(got) == 36
    assert sum(got.values()).quantize(Decimal("0.01")) == Decimal("6000.00")
    # 31 of the 1096 days
    assert got["2026-01"].quantize(Decimal("0.01")) == (Decimal(6000) * 31 / 1096).quantize(
        Decimal("0.01")
    )
    assert accrue_contract(c, [], date(2029, 1, 1), date(2029, 2, 1)) == {}


def test_open_heads_and_margin_category():
    c = per_head("15")
    stays = [stay(c, date(2026, 1, 1)), stay(c, date(2026, 1, 1), date(2026, 1, 20))]
    assert open_heads(stays, c.id, date(2026, 1, 10)) == 2
    assert open_heads(stays, c.id, date(2026, 2, 1)) == 1
    costs = accrued_costs([c], stays, date(2026, 2, 1), date(2026, 2, 28))
    months, total = compute_margin(
        date(2026, 2, 1),
        date(2026, 2, 28),
        produced=[],
        delivered=[],
        costs=costs,
        lot_of_animal={},
        lot_names={},
    )
    assert total.costs_by_category["POTRERAJE"] == Decimal("15")
    assert total.feed_cost == 0 and total.other_costs == Decimal("15")


def ctx():
    return AuthContext(
        user_id=uuid4(), email="a@x", tenant_id=T, role=Role.ADMIN, memberships=[], claims={}
    )


async def test_contract_animals_by_hand_and_by_lot(tmp_path):
    async with sqlite_session_factory(tmp_path / "grazing.db") as factory:
        lot_id = uuid4()
        async with SQLAlchemyUnitOfWork(factory) as uow:
            now = datetime.now(UTC)
            uow.session.add(
                LotORM(
                    id=lot_id,
                    tenant_id=T,
                    name="Vaconas",
                    active=True,
                    created_at=now,
                )
            )
            a = make_animal(T, "001")
            b = make_animal(T, "002", current_lot_id=lot_id)
            c = make_animal(T, "003", current_lot_id=lot_id)
            uow.session.add_all([a, b, c])
            await uow.commit()
        async with SQLAlchemyUnitOfWork(factory) as uow:
            created = await api.create_contract(
                GrazingContractCreate(
                    kind="PER_HEAD",
                    name="Don Luis",
                    start_date=date(2026, 11, 1),
                    rate_per_head=Decimal("12.5"),
                ),
                context=ctx(),
                uow=uow,
            )
        async with SQLAlchemyUnitOfWork(factory) as uow:
            res = await api.add_stays(
                created.id,
                GrazingStaysAdd(
                    animal_ids=[a.id, b.id], lot_id=lot_id, start_date=date(2026, 11, 1)
                ),
                context=ctx(),
                uow=uow,
            )
            assert (res.added, res.already_there) == (3, 0)
        async with SQLAlchemyUnitOfWork(factory) as uow:
            again = await api.add_stays(
                created.id,
                GrazingStaysAdd(animal_ids=[a.id], start_date=date(2026, 11, 5)),
                context=ctx(),
                uow=uow,
            )
            assert (again.added, again.already_there) == (0, 1)
        async with SQLAlchemyUnitOfWork(factory) as uow:
            stays = await api.list_stays(created.id, context=ctx(), uow=uow)
            assert sorted(s.tag for s in stays) == ["001", "002", "003"]
            first = next(s for s in stays if s.tag == "001")
            await api.exit_stays(
                created.id,
                GrazingStaysExit(stay_ids=[first.id], end_date=date(2026, 11, 15)),
                context=ctx(),
                uow=uow,
            )
        async with SQLAlchemyUnitOfWork(factory) as uow:
            contracts = await uow.grazing.list_contracts(T)
            all_stays = await uow.grazing.list_stays(T)
            got = r(accrue_contract(contracts[0], all_stays, date(2026, 11, 1), date(2026, 11, 30)))
            # Two whole months of 12.50 + 15 of 30 days
            assert got == {"2026-11": Decimal("31.25")}


async def test_lease_needs_total_and_end(tmp_path):
    async with sqlite_session_factory(tmp_path / "lease.db") as factory:
        async with SQLAlchemyUnitOfWork(factory) as uow:
            with pytest.raises(ValidationError):
                await api.create_contract(
                    GrazingContractCreate(
                        kind="LEASE",
                        name="Terreno",
                        start_date=date(2026, 1, 1),
                        total_amount=Decimal("6000"),
                    ),
                    context=ctx(),
                    uow=uow,
                )
            lease = await api.create_contract(
                GrazingContractCreate(
                    kind="LEASE",
                    name="Terreno",
                    start_date=date(2026, 1, 1),
                    end_date=date(2028, 12, 31),
                    total_amount=Decimal("6000"),
                ),
                context=ctx(),
                uow=uow,
            )
            assert lease.monthly_lease == Decimal("166.67")
            with pytest.raises(ValidationError):
                await api.add_stays(
                    lease.id,
                    GrazingStaysAdd(animal_ids=[uuid4()], start_date=date(2026, 2, 1)),
                    context=ctx(),
                    uow=uow,
                )
