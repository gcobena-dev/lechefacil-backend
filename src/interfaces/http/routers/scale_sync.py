from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

from fastapi import APIRouter, Depends, Header, status
from fastapi.responses import JSONResponse

from src.application.use_cases.scale.import_records import refresh_production_from_records
from src.interfaces.http.deps import get_uow
from src.interfaces.http.schemas.scale_devices import (
    ScalePairRequest,
    ScalePairResponse,
    ScaleSyncRequest,
    ScaleSyncResponse,
)

router = APIRouter(prefix="/scale", tags=["scale-sync"])


async def _get_device_by_key(api_key: str, uow):
    """Look up device by API key; returns domain object or None."""
    return await uow.scale_devices.get_by_api_key(api_key)


@router.post("/sync", response_model=ScaleSyncResponse, status_code=status.HTTP_200_OK)
async def sync_records(
    payload: ScaleSyncRequest,
    x_device_key: str = Header(..., alias="X-Device-Key"),
    uow=Depends(get_uow),
):
    """ESP32 pushes scale records to the cloud."""
    device = await _get_device_by_key(x_device_key, uow)
    if device is None or not device.is_active:
        return JSONResponse(
            status_code=status.HTTP_401_UNAUTHORIZED,
            content={"code": "DEVICE_AUTH_FAILED", "message": "Invalid or inactive device key"},
        )

    from src.domain.models.scale_device_record import ScaleDeviceRecord, weighing_changed

    batch_id = uuid4()

    # Find existing records by (device_record_id, fecha)
    incoming_ids = [r.id for r in payload.records]
    existing = await uow.scale_device_records.find_duplicates(device.id, incoming_ids)
    before = {
        rec.id: rec
        for rec in await uow.scale_device_records.get_many(
            device.tenant_id, device.id, list(existing.values())
        )
    }

    new_records: list[ScaleDeviceRecord] = []
    updated_count = 0
    productions_to_refresh: set = set()
    for r in payload.records:
        key = (r.id, r.fecha)
        if key in existing:
            # Overwrite device-editable fields on the existing record
            previous = before.get(existing[key])
            record = await uow.scale_device_records.update_from_device(
                existing[key], peso=Decimal(r.peso), hora=r.hora, turno=r.turno
            )
            updated_count += 1
            # A corrected weight of an imported record fixes its production. A
            # plain resend (same weight and shift) leaves it alone: it would
            # undo any manual correction made to that production since.
            if (
                record
                and record.status == "imported"
                and record.milk_production_id
                and (previous is None or weighing_changed(previous, record))
            ):
                productions_to_refresh.add(record.milk_production_id)
        else:
            new_records.append(
                ScaleDeviceRecord.create(
                    tenant_id=device.tenant_id,
                    device_id=device.id,
                    device_record_id=r.id,
                    codigo=r.codigo,
                    peso=Decimal(r.peso),
                    fecha=r.fecha,
                    hora=r.hora,
                    turno=r.turno,
                    batch_id=batch_id,
                )
            )

    if new_records:
        await uow.scale_device_records.add_batch(new_records)

    for production_id in productions_to_refresh:
        await refresh_production_from_records(uow, device.tenant_id, production_id)

    # Update device last_seen_at
    await uow.scale_devices.update_last_seen(device.id, payload.firmware_version)

    await uow.commit()

    return ScaleSyncResponse(
        status="ok",
        batch_id=batch_id,
        accepted=len(new_records),
        updated=updated_count,
    )


@router.post("/pair", response_model=ScalePairResponse, status_code=status.HTTP_200_OK)
async def pair_device(
    payload: ScalePairRequest,
    uow=Depends(get_uow),
):
    """ESP32 exchanges a pairing PIN for its API key."""
    device = await uow.scale_devices.get_by_pairing_pin(payload.pin)
    if device is None:
        return JSONResponse(
            status_code=status.HTTP_401_UNAUTHORIZED,
            content={"code": "INVALID_PIN", "message": "Invalid or expired pairing PIN"},
        )

    await uow.scale_devices.clear_pairing_pin(device.id)
    await uow.commit()

    return ScalePairResponse(api_key=device.api_key, device_name=device.name)


@router.get("/config")
async def get_device_config(
    x_device_key: str = Header(..., alias="X-Device-Key"),
    uow=Depends(get_uow),
):
    """ESP32 fetches its configuration."""
    device = await _get_device_by_key(x_device_key, uow)
    if device is None or not device.is_active:
        return JSONResponse(
            status_code=status.HTTP_401_UNAUTHORIZED,
            content={"code": "DEVICE_AUTH_FAILED", "message": "Invalid or inactive device key"},
        )

    return {
        "wifi_ssid": device.wifi_ssid,
        "wifi_password": device.wifi_password,
        "device_name": device.name,
    }
