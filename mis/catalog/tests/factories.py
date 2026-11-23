"""Dữ liệu test của `catalog`."""

from __future__ import annotations

from mis.catalog import services
from mis.catalog.models import Block
from mis.catalog.models import Equipment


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
