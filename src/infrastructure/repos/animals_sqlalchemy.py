from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import exists, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from src.application.errors import ConflictError, InfrastructureError
from src.application.interfaces.repositories.animals import AnimalRepository
from src.domain.models.animal import Animal
from src.infrastructure.db.orm.animal import AnimalORM
from src.infrastructure.db.orm.health_record import HealthRecordORM
from src.infrastructure.repos.health_records_sqlalchemy import active_withdrawal_clause
from src.utils.datetime_tz import local_today


def _dialect_name(session: AsyncSession) -> str:
    """Best-effort SQL dialect name ('postgresql' in prod, 'sqlite' in tests)."""
    bind = session.bind
    return getattr(getattr(bind, "dialect", None), "name", "postgresql")


def _apply_animal_filters(
    stmt,
    *,
    breed_ids: list[UUID] | None,
    breed_names: list[str] | None,
    lot_ids: list[UUID] | None,
    lot_names: list[str] | None,
    sexes: list[str] | None,
    labels: list[str] | None,
    in_milk_withdrawal: bool | None,
    dialect_name: str,
):
    """Apply the optional attribute filters shared by list() and count().

    Breed and lot are matched against both the FK id column and the legacy
    free-text name column, so animals predating the id columns still match.
    """
    if breed_ids or breed_names:
        conds = []
        if breed_ids:
            conds.append(AnimalORM.breed_id.in_(breed_ids))
        if breed_names:
            conds.append(func.lower(AnimalORM.breed).in_([n.lower() for n in breed_names]))
        stmt = stmt.where(or_(*conds))
    if lot_ids or lot_names:
        conds = []
        if lot_ids:
            conds.append(AnimalORM.current_lot_id.in_(lot_ids))
        if lot_names:
            conds.append(func.lower(AnimalORM.lot).in_([n.lower() for n in lot_names]))
        stmt = stmt.where(or_(*conds))
    if sexes:
        stmt = stmt.where(func.upper(AnimalORM.sex).in_([s.upper() for s in sexes]))
    if in_milk_withdrawal is not None:
        # Live: the animal has a health record whose withdrawal covers today.
        # `animals.in_milk_withdrawal` is a stale column no longer written.
        in_withdrawal = exists(
            select(HealthRecordORM.id).where(
                HealthRecordORM.tenant_id == AnimalORM.tenant_id,
                HealthRecordORM.animal_id == AnimalORM.id,
                active_withdrawal_clause(local_today()),
            )
        )
        stmt = stmt.where(in_withdrawal if in_milk_withdrawal else ~in_withdrawal)
    if labels:
        if dialect_name == "postgresql":
            # Postgres array overlap: animal has at least one of the labels.
            stmt = stmt.where(AnimalORM.labels.op("&&")(labels))
        else:
            # SQLite stores the list as JSON text; match each quoted label.
            stmt = stmt.where(or_(*[AnimalORM.labels.like(f'%"{lbl}"%') for lbl in labels]))
    return stmt


class AnimalsSQLAlchemyRepository(AnimalRepository):
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    def _to_domain(self, orm: AnimalORM) -> Animal:
        return Animal(
            id=orm.id,
            tenant_id=orm.tenant_id,
            tag=orm.tag,
            name=orm.name,
            breed=orm.breed,
            breed_variant=orm.breed_variant,
            breed_id=orm.breed_id,
            birth_date=orm.birth_date,
            lot=orm.lot,
            current_lot_id=orm.current_lot_id,
            status_id=orm.status_id,
            photo_url=orm.photo_url,
            labels=orm.labels or [],
            sex=orm.sex,
            dam_id=orm.dam_id,
            sire_id=orm.sire_id,
            sire_catalog_id=orm.sire_catalog_id,
            external_sire_code=orm.external_sire_code,
            external_sire_registry=orm.external_sire_registry,
            purpose=orm.purpose,
            disposition_at=orm.disposition_at,
            disposition_reason=orm.disposition_reason,
            deleted_at=orm.deleted_at,
            created_at=orm.created_at,
            updated_at=orm.updated_at,
            version=orm.version,
        )

    async def add(self, animal: Animal) -> Animal:
        orm = AnimalORM(
            id=animal.id,
            tenant_id=animal.tenant_id,
            tag=animal.tag,
            name=animal.name,
            breed=animal.breed,
            breed_variant=animal.breed_variant,
            breed_id=animal.breed_id,
            birth_date=animal.birth_date,
            lot=animal.lot,
            current_lot_id=animal.current_lot_id,
            status_id=animal.status_id,
            photo_url=animal.photo_url,
            labels=animal.labels,
            sex=animal.sex,
            dam_id=animal.dam_id,
            sire_id=animal.sire_id,
            sire_catalog_id=animal.sire_catalog_id,
            external_sire_code=animal.external_sire_code,
            external_sire_registry=animal.external_sire_registry,
            purpose=animal.purpose,
            disposition_at=animal.disposition_at,
            disposition_reason=animal.disposition_reason,
            deleted_at=animal.deleted_at,
            created_at=animal.created_at,
            updated_at=animal.updated_at,
            version=animal.version,
        )
        self.session.add(orm)
        try:
            await self.session.flush()
        except IntegrityError as exc:
            raise ConflictError("Animal tag already exists for tenant") from exc
        return self._to_domain(orm)

    async def taken_tags(self, tenant_id: UUID, tags: list[str]) -> set[str]:
        """Which of these tags the farm already uses (deleted animals too: the
        unique constraint still holds them), compared without case."""
        wanted = {t.strip().lower() for t in tags if t and t.strip()}
        if not wanted:
            return set()
        stmt = select(AnimalORM.tag).where(
            AnimalORM.tenant_id == tenant_id, func.lower(AnimalORM.tag).in_(wanted)
        )
        return {t.lower() for t in (await self.session.execute(stmt)).scalars().all()}

    async def get(self, tenant_id: UUID, animal_id: UUID) -> Animal | None:
        stmt = (
            select(AnimalORM)
            .where(AnimalORM.tenant_id == tenant_id)
            .where(AnimalORM.id == animal_id)
            .where(AnimalORM.deleted_at.is_(None))
        )
        result = await self.session.execute(stmt)
        orm = result.scalar_one_or_none()
        return self._to_domain(orm) if orm else None

    async def get_many(self, tenant_id: UUID, animal_ids) -> dict[UUID, Animal]:
        """Not-deleted animals by id."""
        ids = list(set(animal_ids))
        if not ids:
            return {}
        result = await self.session.execute(
            select(AnimalORM)
            .where(AnimalORM.tenant_id == tenant_id)
            .where(AnimalORM.id.in_(ids))
            .where(AnimalORM.deleted_at.is_(None))
        )
        return {orm.id: self._to_domain(orm) for orm in result.scalars().all()}

    async def list(
        self,
        tenant_id: UUID,
        *,
        limit: int | None = None,
        cursor: UUID | None = None,
        offset: int | None = None,
        is_active: bool | None = None,
        status_ids: list[UUID] | None = None,
        sort_by: str | None = None,
        sort_dir: str | None = None,
        search: str | None = None,
        breed_ids: list[UUID] | None = None,
        breed_names: list[str] | None = None,
        lot_ids: list[UUID] | None = None,
        lot_names: list[str] | None = None,
        sexes: list[str] | None = None,
        labels: list[str] | None = None,
        in_milk_withdrawal: bool | None = None,
    ) -> list[Animal] | tuple[list[Animal], UUID | None]:
        from sqlalchemy import asc, desc

        from .animal_statuses_sqlalchemy import AnimalStatusORM

        stmt = select(AnimalORM).where(AnimalORM.tenant_id == tenant_id)
        stmt = stmt.where(AnimalORM.deleted_at.is_(None))

        # Text search across common fields (case-insensitive)
        if search:
            pattern = f"%{search.lower()}%"
            stmt = stmt.where(
                or_(
                    func.lower(AnimalORM.tag).like(pattern),
                    func.lower(AnimalORM.name).like(pattern),
                    func.lower(AnimalORM.breed).like(pattern),
                    func.lower(AnimalORM.lot).like(pattern),
                )
            )

        # Filter by status_ids if provided
        if status_ids is not None:
            stmt = stmt.where(AnimalORM.status_id.in_(status_ids))
        elif is_active is not None:
            # Legacy is_active filter - implemented using status codes
            # Get inactive status IDs (SOLD, DEAD, CULLED)
            from src.domain.models.animal_status import INACTIVE_STATUS_CODES

            from .animal_statuses_sqlalchemy import AnimalStatusORM

            inactive_statuses_stmt = select(AnimalStatusORM.id).where(
                AnimalStatusORM.code.in_(sorted(INACTIVE_STATUS_CODES))
            )
            inactive_status_result = await self.session.execute(inactive_statuses_stmt)
            inactive_status_ids = [row[0] for row in inactive_status_result.fetchall()]

            if is_active:
                # Include animals that are NOT in inactive statuses (or have null status_id)
                if inactive_status_ids:
                    stmt = stmt.where(
                        (AnimalORM.status_id.is_(None))
                        | (~AnimalORM.status_id.in_(inactive_status_ids))
                    )
            else:
                # Only include animals with inactive statuses
                if inactive_status_ids:
                    stmt = stmt.where(AnimalORM.status_id.in_(inactive_status_ids))

        # Attribute filters (breed / lot / sex / labels / milk withdrawal)
        stmt = _apply_animal_filters(
            stmt,
            breed_ids=breed_ids,
            breed_names=breed_names,
            lot_ids=lot_ids,
            lot_names=lot_names,
            sexes=sexes,
            labels=labels,
            in_milk_withdrawal=in_milk_withdrawal,
            dialect_name=_dialect_name(self.session),
        )

        # Order handling
        order_direction = (sort_dir or "asc").lower()
        direction_fn = asc if order_direction != "desc" else desc
        sort_key = (sort_by or "tag").lower()

        if sort_key == "name":
            stmt = stmt.order_by(direction_fn(AnimalORM.name))
        elif sort_key == "breed":
            stmt = stmt.order_by(direction_fn(AnimalORM.breed))
        elif sort_key == "age":
            # Age correlates with older birth_date; we sort by birth_date
            stmt = stmt.order_by(direction_fn(AnimalORM.birth_date))
        elif sort_key == "lot":
            stmt = stmt.order_by(direction_fn(AnimalORM.lot))
        elif sort_key == "classification":
            # Left join on statuses to order by code
            stmt = stmt.join(
                AnimalStatusORM, AnimalStatusORM.id == AnimalORM.status_id, isouter=True
            )
            stmt = stmt.order_by(direction_fn(AnimalStatusORM.code))
        else:
            # default by tag/code
            stmt = stmt.order_by(direction_fn(AnimalORM.tag))

        # Use offset-based pagination if offset is provided
        if offset is not None:
            stmt = stmt.offset(offset)
            if limit is not None:
                stmt = stmt.limit(limit)
            result = await self.session.execute(stmt)
            rows = result.scalars().all()
            # For offset pagination, return items and None cursor
            return [self._to_domain(item) for item in rows], None
        # Use cursor-based pagination otherwise
        elif cursor:
            stmt = stmt.where(AnimalORM.id > cursor)
            if limit is not None:
                stmt = stmt.limit(limit + 1)
                result = await self.session.execute(stmt)
                rows = result.scalars().all()
                has_more = len(rows) > limit
                items = rows[:limit]
                next_cursor = items[-1].id if has_more else None
                return [self._to_domain(item) for item in items], next_cursor
            else:
                result = await self.session.execute(stmt)
                rows = result.scalars().all()
                return [self._to_domain(item) for item in rows], None
        else:
            # No pagination specified
            if limit is not None:
                stmt = stmt.limit(limit + 1)
                result = await self.session.execute(stmt)
                rows = result.scalars().all()
                has_more = len(rows) > limit
                items = rows[:limit]
                next_cursor = items[-1].id if has_more else None
                return [self._to_domain(item) for item in items], next_cursor
            else:
                result = await self.session.execute(stmt)
                rows = result.scalars().all()
                return [self._to_domain(item) for item in rows]

    async def list_labels(self, tenant_id: UUID) -> list[str]:
        """Every distinct label in use by the tenant's animals, sorted A→Z.

        Resolved in a single query on purpose: collecting the labels by walking
        the paginated listing dropped animals, because the cursor advances by
        `id` while the rows come back ordered by `tag`.
        """
        if _dialect_name(self.session) == "postgresql":
            stmt = (
                select(func.unnest(AnimalORM.labels))
                .where(AnimalORM.tenant_id == tenant_id)
                .where(AnimalORM.deleted_at.is_(None))
                .distinct()
            )
            result = await self.session.execute(stmt)
            labels = {row[0] for row in result.fetchall() if row[0]}
        else:
            # SQLite keeps the labels as a JSON blob, so unnest them in Python.
            stmt = (
                select(AnimalORM.labels)
                .where(AnimalORM.tenant_id == tenant_id)
                .where(AnimalORM.deleted_at.is_(None))
            )
            result = await self.session.execute(stmt)
            labels = {lbl for (row,) in result.fetchall() for lbl in (row or []) if lbl}

        return sorted(labels, key=lambda label: (label.lower(), label))

    async def count(
        self,
        tenant_id: UUID,
        *,
        is_active: bool | None = None,
        status_ids: list[UUID] | None = None,
        search: str | None = None,
        breed_ids: list[UUID] | None = None,
        breed_names: list[str] | None = None,
        lot_ids: list[UUID] | None = None,
        lot_names: list[str] | None = None,
        sexes: list[str] | None = None,
        labels: list[str] | None = None,
        in_milk_withdrawal: bool | None = None,
    ) -> int:
        stmt = select(func.count(AnimalORM.id)).where(AnimalORM.tenant_id == tenant_id)
        stmt = stmt.where(AnimalORM.deleted_at.is_(None))

        if search:
            pattern = f"%{search.lower()}%"
            stmt = stmt.where(
                or_(
                    func.lower(AnimalORM.tag).like(pattern),
                    func.lower(AnimalORM.name).like(pattern),
                    func.lower(AnimalORM.breed).like(pattern),
                    func.lower(AnimalORM.lot).like(pattern),
                )
            )

        # Filter by status_ids if provided
        if status_ids is not None:
            stmt = stmt.where(AnimalORM.status_id.in_(status_ids))
        elif is_active is not None:
            # Legacy is_active filter - implemented using status codes
            # Get inactive status IDs (SOLD, DEAD, CULLED)
            from src.domain.models.animal_status import INACTIVE_STATUS_CODES

            from .animal_statuses_sqlalchemy import AnimalStatusORM

            inactive_statuses_stmt = select(AnimalStatusORM.id).where(
                AnimalStatusORM.code.in_(sorted(INACTIVE_STATUS_CODES))
            )
            inactive_status_result = await self.session.execute(inactive_statuses_stmt)
            inactive_status_ids = [row[0] for row in inactive_status_result.fetchall()]

            if is_active:
                # Exclude animals with inactive statuses
                # Also include animals with null status_id (treated as active)
                stmt = stmt.where(
                    (AnimalORM.status_id.is_(None))
                    | (~AnimalORM.status_id.in_(inactive_status_ids))
                )
            else:
                # Only include animals with inactive statuses
                if inactive_status_ids:
                    stmt = stmt.where(AnimalORM.status_id.in_(inactive_status_ids))

        stmt = _apply_animal_filters(
            stmt,
            breed_ids=breed_ids,
            breed_names=breed_names,
            lot_ids=lot_ids,
            lot_names=lot_names,
            sexes=sexes,
            labels=labels,
            in_milk_withdrawal=in_milk_withdrawal,
            dialect_name=_dialect_name(self.session),
        )

        result = await self.session.execute(stmt)
        return result.scalar() or 0

    async def update(
        self,
        tenant_id: UUID,
        animal_id: UUID,
        data: dict,
        expected_version: int,
    ) -> Animal | None:
        values = {**data, "version": expected_version + 1}
        stmt = (
            update(AnimalORM)
            .where(AnimalORM.tenant_id == tenant_id, AnimalORM.id == animal_id)
            .where(AnimalORM.version == expected_version)
            .where(AnimalORM.deleted_at.is_(None))
            .values(**values)
            .returning(AnimalORM)
        )
        try:
            result = await self.session.execute(stmt)
        except IntegrityError as exc:
            raise ConflictError("Failed to update animal due to constraint violation") from exc
        orm = result.scalar_one_or_none()
        if not orm:
            return None
        return self._to_domain(orm)

    async def delete(self, tenant_id: UUID, animal_id: UUID) -> bool:
        stmt = (
            update(AnimalORM)
            .where(AnimalORM.tenant_id == tenant_id)
            .where(AnimalORM.id == animal_id)
            .where(AnimalORM.deleted_at.is_(None))
            .values(deleted_at=func.now(), version=AnimalORM.version + 1)
            .returning(AnimalORM.id)
        )
        try:
            result = await self.session.execute(stmt)
        except IntegrityError as exc:
            raise InfrastructureError("Failed to delete animal") from exc
        return result.scalar_one_or_none() is not None

    async def hard_delete_if_unreferenced(self, tenant_id: UUID, animal_id: UUID) -> bool:
        """Remove an animal row for good (used to undo a calf created by mistake).

        Its parentage rows go with it. Runs in a savepoint: when any other row
        still points at the animal the delete is rolled back and False returned.
        """
        from sqlalchemy import delete

        from src.infrastructure.db.orm.animal_parentage import AnimalParentageORM

        try:
            async with self.session.begin_nested():
                await self.session.execute(
                    delete(AnimalParentageORM).where(
                        AnimalParentageORM.tenant_id == tenant_id,
                        AnimalParentageORM.child_id == animal_id,
                    )
                )
                result = await self.session.execute(
                    delete(AnimalORM).where(
                        AnimalORM.tenant_id == tenant_id, AnimalORM.id == animal_id
                    )
                )
        except IntegrityError:
            return False
        return bool(result.rowcount)

    async def list_all(self, tenant_id: UUID) -> list[Animal]:
        """Every not-deleted animal, sold and dead ones included (herd-wide comparisons)."""
        stmt = select(AnimalORM).where(
            AnimalORM.tenant_id == tenant_id, AnimalORM.deleted_at.is_(None)
        )
        return [self._to_domain(o) for o in (await self.session.execute(stmt)).scalars().all()]

    async def list_offspring(
        self,
        tenant_id: UUID,
        *,
        parent_ids: list[UUID] | None = None,
        sire_catalog_ids: list[UUID] | None = None,
    ) -> list[Animal]:
        """Not-deleted animals whose dam or sire is one of `parent_ids`, or whose
        sire is one of the catalog bulls `sire_catalog_ids`; oldest first."""
        conds = []
        if parent_ids:
            conds += [AnimalORM.dam_id.in_(parent_ids), AnimalORM.sire_id.in_(parent_ids)]
        if sire_catalog_ids:
            conds.append(AnimalORM.sire_catalog_id.in_(sire_catalog_ids))
        if not conds:
            return []
        stmt = (
            select(AnimalORM)
            .where(AnimalORM.tenant_id == tenant_id, AnimalORM.deleted_at.is_(None))
            .where(or_(*conds))
            .order_by(AnimalORM.birth_date.asc().nulls_last(), AnimalORM.tag)
        )
        return [self._to_domain(o) for o in (await self.session.execute(stmt)).scalars().all()]

    async def count_offspring(self, tenant_id: UUID, animal_id: UUID) -> int:
        stmt = select(func.count(AnimalORM.id)).where(
            AnimalORM.tenant_id == tenant_id,
            or_(AnimalORM.dam_id == animal_id, AnimalORM.sire_id == animal_id),
        )
        return int((await self.session.execute(stmt)).scalar() or 0)

    async def rename_catalog_reference(
        self,
        tenant_id: UUID,
        *,
        breed_id: UUID | None = None,
        lot_id: UUID | None = None,
        new_name: str | None = None,
    ) -> int:
        """Carry a breed/lot rename over to the animals pointing at it.

        `animals.breed` and `animals.lot` hold the catalog name as text next to
        the id, because the list filters, searches and sorts on it in SQL. That
        text is the one place in the herd where a name is stored twice, so a
        rename has to reach it or the list keeps showing the old name and the
        filter for the new one matches nothing.

        Returns how many animals were touched.
        """
        column = AnimalORM.breed if breed_id is not None else AnimalORM.lot
        reference = AnimalORM.breed_id if breed_id is not None else AnimalORM.current_lot_id
        reference_id = breed_id if breed_id is not None else lot_id
        if reference_id is None:
            return 0
        stmt = (
            update(AnimalORM)
            .where(AnimalORM.tenant_id == tenant_id)
            .where(reference == reference_id)
            .where(column.is_distinct_from(new_name))
            .values({column: new_name, AnimalORM.updated_at: datetime.now(UTC)})
        )
        result = await self.session.execute(stmt)
        await self.session.flush()
        return int(result.rowcount or 0)

    async def count_by_breed_id_or_name(
        self, tenant_id: UUID, *, breed_id: UUID | None = None, breed_name: str | None = None
    ) -> int:
        stmt = select(func.count(AnimalORM.id)).where(AnimalORM.tenant_id == tenant_id)
        if breed_id is not None:
            stmt = stmt.where(AnimalORM.breed_id == breed_id)
        if breed_name is not None:
            stmt = stmt.where(func.lower(AnimalORM.breed) == func.lower(breed_name))
        result = await self.session.execute(stmt)
        return result.scalar() or 0

    async def count_by_current_lot_id_or_name(
        self, tenant_id: UUID, *, lot_id: UUID | None = None, lot_name: str | None = None
    ) -> int:
        stmt = select(func.count(AnimalORM.id)).where(AnimalORM.tenant_id == tenant_id)
        if lot_id is not None:
            stmt = stmt.where(AnimalORM.current_lot_id == lot_id)
        if lot_name is not None:
            stmt = stmt.where(func.lower(AnimalORM.lot) == func.lower(lot_name))
        result = await self.session.execute(stmt)
        return result.scalar() or 0
