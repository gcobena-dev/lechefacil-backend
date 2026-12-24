"""The text at the top of Swagger. Its role table is built from `Role`, so it
always says what the code enforces."""

from __future__ import annotations

from collections.abc import Callable

from src.domain.value_objects.role import Role

PERMISSIONS: list[tuple[str, Callable[[Role], bool]]] = [
    ("Read animals, health and reproduction", Role.can_read),
    ("Milk deliveries; production, animals and herd reports", Role.can_see_farm_reports),
    ("Record milkings and deliveries", Role.can_record_milk),
    ("Edit milkings and deliveries", Role.can_update),
    ("Delete milkings and deliveries", Role.can_delete_milk),
    ("Record weights", Role.can_record_weights),
    ("Record health and udder tests; see treatment costs", Role.can_write_health),
    ("Record services and pregnancy checks", Role.can_record_reproduction),
    ("Create and edit animals", Role.can_update),
    ("Manage sires and semen stock", Role.can_manage_sires),
    ("Manage lots and breeds", Role.can_manage_catalogs),
    ("Register events (calving, dry-off, abortion, sale, death...)", Role.can_register_event),
    ("Void events", Role.can_void_event),
    ("See the farm's money (income, prices, amounts)", Role.can_see_money),
    ("Manage milk prices and buyers", Role.can_manage_prices),
    ("Manage farm costs, grazing, trades and the margin report", Role.can_manage_costs),
    ("Manage users and farm settings", Role.can_manage_users),
    ("Manage scale devices", Role.can_manage_devices),
    ("Delete animals and health records", Role.can_delete),
]


def _role_table() -> str:
    rows = [
        "| Permission | " + " | ".join(r.value for r in Role) + " |",
        "|---|" + ":-:|" * len(Role),
    ]
    for label, allowed in PERMISSIONS:
        rows.append(f"| {label} | " + " | ".join("✓" if allowed(r) else "–" for r in Role) + " |")
    return "\n".join(rows)


API_DESCRIPTION = f"""Multi-tenant API for dairy and beef farms.

Requests need `Authorization: Bearer <token>` and the farm in the tenant header.

## Roles

A role that may not do something gets **403**.

{_role_table()}

**Money.** For the roles that cannot see it, the money fields of an answer are
`null`, never 0: `price_snapshot`, `amount`, `total_amount`, `quality_adjustment*`,
`delivered_amount*`, `amount_with_quality`, `cost_per_straw`, `default_price_per_l`
and the buyers' `quality_rules`. A sale event loses its `price`, and Excel files
their price columns. The `cost` of a health record is `null` for WORKER.
"""
