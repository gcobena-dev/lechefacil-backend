"""Who may do what: the endpoints refuse the roles that should not reach them.

The guards run before anything touches the database, so the endpoints are
called with no unit of work: a refused role never gets that far.
"""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace
from uuid import uuid4

import pytest

from src.application.errors import PermissionDenied
from src.domain.value_objects.role import Role
from src.infrastructure.auth.context import AuthContext
from src.interfaces.http.routers import (
    animals,
    auth,
    dashboard,
    inseminations,
    reports,
    semen_inventory,
    sire_catalog,
)

TENANT = uuid4()
A, M, W, V = Role.ADMIN, Role.MANAGER, Role.WORKER, Role.VETERINARIAN


def ctx(role: Role) -> AuthContext:
    return AuthContext(
        user_id=uuid4(), email="u@x", tenant_id=TENANT, role=role, memberships=[], claims={}
    )


def test_role_matrix():
    assert {r for r in Role if r.can_see_money()} == {A, M}
    assert {r for r in Role if r.can_record_reproduction()} == {A, M, V}
    assert {r for r in Role if r.can_manage_sires()} == {A, M}


# (call, roles refused)
CASES = {
    "record insemination": (
        lambda c: inseminations.create_insemination_endpoint(None, None, None, c, None),
        {W},
    ),
    "pregnancy check": (
        lambda c: inseminations.pregnancy_check_endpoint(uuid4(), None, None, None, c, None),
        {W},
    ),
    "create sire": (lambda c: sire_catalog.create_sire_endpoint(None, c, None), {W, V}),
    "import sires": (lambda c: sire_catalog.import_from_herd_endpoint(None, c, None), {W, V}),
    "edit sire": (lambda c: sire_catalog.update_sire_endpoint(uuid4(), None, c, None), {W, V}),
    "delete sire": (lambda c: sire_catalog.delete_sire_endpoint(uuid4(), c, None), {M, W, V}),
    "add semen": (lambda c: semen_inventory.add_semen_stock_endpoint(None, c, None), {W, V}),
    "edit semen": (
        lambda c: semen_inventory.update_semen_stock_endpoint(uuid4(), None, c, None),
        {W, V},
    ),
    "delete semen": (
        lambda c: semen_inventory.delete_semen_stock_endpoint(uuid4(), c, None),
        {M, W, V},
    ),
    "list users": (
        lambda c: auth.list_tenant_users_endpoint(str(TENANT), 1, 10, None, None, c, None),
        {M, W, V},
    ),
    "financial report": (lambda c: reports.generate_financial_report(None, c, None), {W, V}),
    "owner overview": (lambda c: dashboard.get_admin_overview(date.today(), c, None), {W, V}),
    "animal value": (
        lambda c: animals.animal_value_for_date(uuid4(), "2026-12-01", c, None),
        {W, V},
    ),
    "photo upload link": (
        lambda c: animals.presign_photo_upload(uuid4(), None, None, None, c, None),
        {W, V},
    ),
}


@pytest.mark.parametrize("name", CASES)
@pytest.mark.parametrize("role", [M, W, V])
async def test_refused_roles(name, role):
    call, refused = CASES[name]
    if role not in refused:
        pytest.skip("allowed role: covered by the feature tests")
    with pytest.raises(PermissionDenied):
        await call(ctx(role))


async def test_admin_cannot_create_users_in_another_farm():
    payload = SimpleNamespace(
        email="n@x", password="x" * 12, tenant_id=uuid4(), role=Role.ADMIN, is_active=True
    )
    with pytest.raises(PermissionDenied):
        await auth.register_user_endpoint(payload, ctx(A), None, None)
