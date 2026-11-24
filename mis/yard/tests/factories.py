"""Dữ liệu test của `yard`."""

from __future__ import annotations

from typing import TYPE_CHECKING
from typing import Any

from mis.catalog.models import Block
from mis.common.rules.slot import Slot
from mis.yard.models import CLAIM_SLOT
from mis.yard.models import SlotClaim

if TYPE_CHECKING:
    from mis.containers.models import Container


def create_claim(
    container: Container,
    code: str,
    kind: str = "OCCUPIED",
    **values: Any,
) -> SlotClaim:
    """Một claim ghi thẳng bằng ORM (không qua `yard.services`, không sự kiện), vd. để
    dựng bãi cho D9 hay tạo `RESERVED` (story này không có `reserve()`). Block phải có
    sẵn. `RESERVED` mặc định `seq` 1, `holder_order_id` 1."""
    slot = Slot.parse(code)
    if kind == "RESERVED":
        values = {"seq": 1, "holder_order_id": 1, **values}
    return SlotClaim.objects.create(
        block=Block.objects.get(code=slot.block_code),
        kind=kind,
        container=container,
        **CLAIM_SLOT.values(slot),
        **values,
    )
