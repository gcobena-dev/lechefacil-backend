"""Swagger: every endpoint says what it does, and the role table follows `Role`."""

from src.domain.value_objects.role import Role
from src.interfaces.http.api_docs import API_DESCRIPTION
from src.interfaces.http.main import app


def test_every_endpoint_is_described():
    missing = [
        f"{method} {path}"
        for path, operations in app.openapi()["paths"].items()
        for method, operation in operations.items()
        if not operation.get("description")
    ]
    assert missing == []


def test_role_table():
    lines = API_DESCRIPTION.splitlines()
    assert "| Permission | ADMIN | MANAGER | WORKER | VETERINARIAN |" in lines
    [money] = [line for line in lines if line.startswith("| See the farm's money")]
    assert money.split("|")[2:-1] == [" ✓ " if r.can_see_money() else " – " for r in Role]
