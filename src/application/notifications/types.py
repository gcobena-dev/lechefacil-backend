from __future__ import annotations


class NotificationType:
    """Canonical notification type names used across backend/frontend."""

    DELIVERY_RECORDED = "delivery_recorded"
    PRODUCTION_RECORDED = "production_recorded"
    PRODUCTION_LOW = "production_low"
    PRODUCTION_BULK_RECORDED = "production_bulk_recorded"
    ANIMAL_CREATED = "animal_created"
    ANIMAL_UPDATED = "animal_updated"
    ANIMAL_EVENT_CREATED = "animal_event_created"
    PREGNANCY_CHECK_RECORDED = "pregnancy_check_recorded"
    SEMEN_STOCK_LOW = "semen_stock_low"
    PREGNANCY_CHECK_DUE = "pregnancy_check_due"
    CALVING_EXPECTED_SOON = "calving_expected_soon"
    WITHDRAWAL_ENDING = "withdrawal_ending"
    HEALTH_PROTOCOL_DUE = "health_protocol_due"
    DRY_OFF_DUE = "dry_off_due"
    HEAT_EXPECTED = "heat_expected"
    OPEN_TOO_LONG = "open_too_long"
    SCALE_UNSYNCED = "scale_unsynced"
    MILKING_NOT_RECORDED = "milking_not_recorded"


ALL_TYPES = {
    NotificationType.DELIVERY_RECORDED,
    NotificationType.PRODUCTION_RECORDED,
    NotificationType.PRODUCTION_LOW,
    NotificationType.PRODUCTION_BULK_RECORDED,
    NotificationType.ANIMAL_CREATED,
    NotificationType.ANIMAL_UPDATED,
    NotificationType.ANIMAL_EVENT_CREATED,
    NotificationType.PREGNANCY_CHECK_RECORDED,
    NotificationType.SEMEN_STOCK_LOW,
    NotificationType.PREGNANCY_CHECK_DUE,
    NotificationType.CALVING_EXPECTED_SOON,
    NotificationType.WITHDRAWAL_ENDING,
    NotificationType.HEALTH_PROTOCOL_DUE,
    NotificationType.DRY_OFF_DUE,
    NotificationType.HEAT_EXPECTED,
    NotificationType.OPEN_TOO_LONG,
    NotificationType.SCALE_UNSYNCED,
    NotificationType.MILKING_NOT_RECORDED,
}
