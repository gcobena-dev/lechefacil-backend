from __future__ import annotations

from uuid import uuid4

import pytest

from src.application.errors import ValidationError
from src.domain.value_objects.role import Role
from src.infrastructure.auth.context import AuthContext
from src.interfaces.http.routers.weights import herd_weights


async def test_malformed_animal_ids_are_a_422_not_a_500():
    ctx = AuthContext(
        user_id=uuid4(), email="a@x", tenant_id=uuid4(), role=Role.ADMIN, memberships=[], claims={}
    )
    with pytest.raises(ValidationError) as exc:
        await herd_weights(animal_ids=f"{uuid4()},not-a-uuid", context=ctx, uow=None)
    assert exc.value.status_code == 422
