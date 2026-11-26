"""Dữ liệu test của `catalog`."""

from __future__ import annotations

from datetime import UTC
from datetime import datetime
from datetime import timedelta
from typing import Any

from mis.catalog import services
from mis.catalog.models import Block
from mis.catalog.models import Equipment
from mis.catalog.models import VesselVisit

# Lịch mẫu hợp lệ (UTC): ETA 15/11 05:00, ETB 15/11 07:00 (14:00 giờ Việt Nam), ETD
# 16/11 01:00, cut-off 15/11 01:00.
SAMPLE_SCHEDULE: dict[str, datetime] = {
    "eta": datetime(2026, 11, 15, 5, 0, tzinfo=UTC),
    "etb": datetime(2026, 11, 15, 7, 0, tzinfo=UTC),
    "etd": datetime(2026, 11, 16, 1, 0, tzinfo=UTC),
    "cutoff": datetime(2026, 11, 15, 1, 0, tzinfo=UTC),
}


def schedule_with_cutoff(cutoff: datetime) -> dict[str, datetime]:
    """Lịch hợp lệ có cut-off `cutoff`: ETA = cut-off, ETB 2 giờ sau, ETD 20 giờ sau
    (cho test chuyến còn hay đã quá cut-off so với giờ máy chủ)."""
    return {
        "eta": cutoff,
        "etb": cutoff + timedelta(hours=2),
        "etd": cutoff + timedelta(hours=20),
        "cutoff": cutoff,
    }


def create_default_blocks() -> list[Block]:
    """24 block của file cấu hình mặc định, ghi thẳng bằng ORM (không nhật ký), cho
    test chỉ cần bãi có block. Test lệnh nạp mặc định gọi API thật."""
    return Block.objects.bulk_create(
        Block(
            code=block.code,
            rows=block.layout.rows,
            bays=block.layout.bays,
            tiers=block.layout.tiers,
            tier_limit=block.layout.tier_limit,
            direction=block.layout.direction.value,
            special_zone=block.layout.special_zone.value,
            reefer_plugs=block.layout.reefer_plugs,
        )
        for block in services.default_blocks()
    )


def create_equipment(
    code: str,
    kind: str = "RTG",
    *,
    status: str = "ACTIVE",
    blocks: tuple[str, ...] = (),
) -> Equipment:
    """Một thiết bị ghi thẳng bằng ORM (không nhật ký), kèm các block (đã có) nó phụ
    trách. Test lệnh thêm và gán block gọi API thật."""
    equipment = Equipment.objects.create(code=code, type=kind, status=status)
    if blocks:
        Block.objects.filter(code__in=blocks).update(rtg=equipment)
    return equipment


def create_vessel_visit(
    vessel_name: str = "MSC ANNA",
    voyage_no: str = "245N",
    **values: Any,
) -> VesselVisit:
    """Một chuyến ghi thẳng bằng ORM (không nhật ký), lịch mặc định `SAMPLE_SCHEDULE`.
    Tên tàu, số chuyến truyền đúng dạng đã lưu (chữ hoa). Test lệnh thêm gọi API
    thật."""
    fields: dict[str, Any] = {"line": "MSC", "berth": 1, **SAMPLE_SCHEDULE, **values}
    return VesselVisit.objects.create(
        vessel_name=vessel_name,
        voyage_no=voyage_no,
        **fields,
    )
