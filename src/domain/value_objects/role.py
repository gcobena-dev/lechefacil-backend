from __future__ import annotations

from enum import Enum


class Role(str, Enum):
    ADMIN = "ADMIN"
    MANAGER = "MANAGER"
    WORKER = "WORKER"
    VETERINARIAN = "VETERINARIAN"

    def can_create(self) -> bool:
        return self in {Role.ADMIN, Role.MANAGER}

    def can_update(self) -> bool:
        return self in {Role.ADMIN, Role.MANAGER}

    def can_delete(self) -> bool:
        return self is Role.ADMIN

    def can_manage_users(self) -> bool:
        return self is Role.ADMIN

    def can_read(self) -> bool:
        return self in {Role.ADMIN, Role.MANAGER, Role.WORKER, Role.VETERINARIAN}

    # --- Per-action permissions (see docs/mejoras-2026-12/PLAN.md, "Roles") ---
    # The generic helpers above stay as they are for the modules that use them;
    # the ones below spell out the actions whose rules differ from them.

    def can_record_milk(self) -> bool:
        """Register milk productions and deliveries (also from the scale)."""
        return self in {Role.ADMIN, Role.MANAGER, Role.WORKER}

    def can_delete_milk(self) -> bool:
        """Delete a milk production or delivery."""
        return self in {Role.ADMIN, Role.MANAGER}

    def can_write_health(self) -> bool:
        """Create and edit health records and udder tests."""
        return self in {Role.ADMIN, Role.MANAGER, Role.VETERINARIAN}

    def can_delete_health(self) -> bool:
        """Delete a health record."""
        return self is Role.ADMIN

    def can_void_event(self) -> bool:
        """Void (annul) an animal event."""
        return self is Role.ADMIN

    def can_register_event(self) -> bool:
        """Calving, dry-off, abortion, sale, death...: they change the herd."""
        return self is Role.ADMIN

    def can_manage_catalogs(self) -> bool:
        """Catalogs: lots and breeds."""
        return self in {Role.ADMIN, Role.MANAGER}

    def can_manage_prices(self) -> bool:
        """Milk prices and buyers (what each one pays)."""
        return self is Role.ADMIN

    def can_manage_devices(self) -> bool:
        """Scale devices: register, pair, rotate keys, deactivate."""
        return self is Role.ADMIN

    def can_manage_costs(self) -> bool:
        """Farm costs, purchases and sales of animals, and the margin report."""
        return self is Role.ADMIN

    def can_see_money(self) -> bool:
        """Income, prices paid and animal value: the farm's money."""
        return self is Role.ADMIN

    def can_see_farm_reports(self) -> bool:
        """The farm's milk, and its production, animals and herd reports (not for vets)."""
        return self in {Role.ADMIN, Role.MANAGER, Role.WORKER}

    def can_record_reproduction(self) -> bool:
        """Record services (inseminations) and pregnancy checks."""
        return self in {Role.ADMIN, Role.MANAGER, Role.VETERINARIAN}

    def can_manage_sires(self) -> bool:
        """Create and edit sires and semen stock (deleting needs can_delete)."""
        return self in {Role.ADMIN, Role.MANAGER}

    def can_record_weights(self) -> bool:
        """Record animal weighings."""
        return self in {Role.ADMIN, Role.MANAGER, Role.WORKER, Role.VETERINARIAN}
