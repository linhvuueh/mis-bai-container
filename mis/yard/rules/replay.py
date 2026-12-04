"""Gộp sổ sự kiện vị trí thành bãi (AD-10; story 2.5).

`occupancy(events)` đi qua các sự kiện PLACE/MOVE/REMOVE theo `id` tăng dần từ bãi
rỗng và trả vị trí hiện tại của từng container `{container_id: Slot}`. Ghi đúng (mỗi
thao tác của `yard.services` một sự kiện, cùng transaction với claim) thì kết quả trùng
tập claim `OCCUPIED` hiện có.

Chuỗi sự kiện mâu thuẫn là ValueError (không lặng lẽ bỏ qua): đặt container đang ở
trong bãi, dời hay nhấc container từ ô nó không nằm, hai container cùng một ô. Mốc cổng
(GATE_IN, story 5.4 phần A) không đổi vị trí nên bị bỏ qua.

Thứ tự là `id` (thứ tự INSERT), không phải `occurred_at`: `occurred_at` là `now()` lúc
transaction bắt đầu, nên transaction bắt đầu sớm mà lấy khóa block muộn có
`occurred_at` nhỏ hơn sự kiện đã ghi trước nó. Ghi sự kiện chạy sau khóa block và khóa
dòng Container, nên với hai thao tác chạm cùng ô hay cùng container, `id` theo đúng
thứ tự lấy khóa. `occurred_at` chỉ để hiển thị và lọc.

Python thuần (AD-2): sự kiện là dataclass, `yard.services` hoặc test dựng từ sổ.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from mis.audit.rules.events import POSITION_KINDS
from mis.audit.rules.events import EventKind

if TYPE_CHECKING:
    from collections.abc import Iterable
    from datetime import datetime

    from mis.common.rules.slot import Slot


@dataclass(frozen=True, slots=True)
class PositionEvent:
    """Một sự kiện vị trí đã ghi: PLACE có `target`, MOVE có cả hai, REMOVE có
    `source`."""

    id: int
    # Chỉ để hiển thị; không dùng để sắp (docstring module).
    occurred_at: datetime
    kind: EventKind
    container_id: int
    source: Slot | None = None
    target: Slot | None = None


def occupancy(events: Iterable[PositionEvent]) -> dict[int, Slot]:
    """Vị trí hiện tại của từng container sau mọi sự kiện, theo `id` tăng dần."""
    by_container: dict[int, Slot] = {}
    by_slot: dict[Slot, int] = {}
    for event in sorted(events, key=lambda event: event.id):
        if event.kind not in POSITION_KINDS:
            continue
        container_id = event.container_id
        current = by_container.get(container_id)
        if event.kind != EventKind.PLACE:
            if current is None or current != event.source:
                msg = (
                    f"Sự kiện {event.id} ({event.kind}): container {container_id} "
                    f"không nằm ở ô {event.source} (đang ở {current})."
                )
                raise ValueError(msg)
            del by_container[container_id]
            del by_slot[current]
        elif current is not None:
            msg = (
                f"Sự kiện {event.id} (PLACE): container {container_id} đang ở ô "
                f"{current}."
            )
            raise ValueError(msg)
        if event.kind == EventKind.REMOVE:
            continue
        target = event.target
        if target is None:
            msg = f"Sự kiện {event.id} ({event.kind}) thiếu ô đích."
            raise ValueError(msg)
        if (holder := by_slot.get(target)) is not None:
            msg = (
                f"Sự kiện {event.id} ({event.kind}): ô {target} đang có container "
                f"{holder}."
            )
            raise ValueError(msg)
        by_container[container_id] = target
        by_slot[target] = container_id
    return by_container
