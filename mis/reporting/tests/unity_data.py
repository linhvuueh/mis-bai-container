"""Bộ dữ liệu có đáp số biết trước cho replay của Unity (story 8.6 phần B), dùng chung
cho test service và test API ngoài.

Sự kiện ghi thẳng bằng ORM (`ai_data.AiYard.event`) với `occurred_at` tường minh, theo
đúng thứ tự `id` dưới đây. Khoảng replay `[06:00, 23:00)` ngày 20/11/2026 (UTC):

Trước khoảng (vào ảnh chụp):
- `a`: PLACE F1-1-1-1 (SEED) 19/11 08:00;
- `b`: PLACE F1-2-1-1 19/11 09:00 (SUGGESTION);
- `c`: PLACE F2-1-1-1 19/11 10:00, REMOVE (TRUCK) 19/11 12:00;
- `d`: GATE_IN 20/11 05:00 (mốc cổng, không đổi vị trí).

Trong khoảng (6 sự kiện):
- `d`: PLACE H2-1-1-1 07:00 (FALLBACK, `FB-1`);
- `a`: MOVE F1-1-1-1 -> F1-3-1-1 08:00, rồi UNDO MOVE F1-3-1-1 -> F1-1-1-1 08:01
  (`reverses_id` = MOVE);
- `b`: REMOVE (TRUCK) 09:00, GATE_OUT 09:30;
- `e`: PLACE F2-2-1-1 10:00.

Sau khoảng: `e`: MOVE F2-2-1-1 -> F2-3-1-1 21/11 08:00.

Ảnh chụp tại 06:00: `a` ở F1-1-1-1, `b` ở F1-2-1-1. Tồn bãi tại 23:00: `a` ở F1-1-1-1,
`d` ở H2-1-1-1, `e` ở F2-2-1-1.
"""

from __future__ import annotations

from dataclasses import dataclass
from dataclasses import field
from typing import TYPE_CHECKING

from mis.catalog.tests.factories import create_default_blocks
from mis.catalog.tests.factories import create_equipment
from mis.catalog.tests.factories import create_vessel_visit
from mis.reporting.tests.ai_data import AiYard
from mis.reporting.tests.ai_data import at

if TYPE_CHECKING:
    from mis.audit.models import OperationEvent

START = at(20, 6)
END = at(20, 23)
RTG_CODE = "RTG07"


@dataclass
class UnityYard:
    yard: AiYard
    a: int = 0
    b: int = 0
    c: int = 0
    d: int = 0
    e: int = 0
    # Sự kiện trong khoảng, theo `id`.
    window: list[OperationEvent] = field(default_factory=list)
    move: OperationEvent | None = None
    undo: OperationEvent | None = None

    def number(self, container_id: int) -> str:
        return self.yard.numbers[container_id]


def build() -> UnityYard:
    """Bộ dữ liệu của docstring module."""
    yard = AiYard(
        blocks={block.code: block.pk for block in create_default_blocks()},
        vessel_id=create_vessel_visit().pk,
        rtg_id=create_equipment(RTG_CODE).pk,
    )
    data = UnityYard(yard=yard)
    event = yard.event
    data.a = yard.container()
    data.b = yard.container(kind="RF", set_temperature_c=-18)
    data.c = yard.container()
    data.d = yard.container()
    data.e = yard.container()

    event("PLACE", data.a, at(19, 8), target="F1-1-1-1", cause="SEED")
    event(
        "PLACE",
        data.b,
        at(19, 9),
        target="F1-2-1-1",
        suggestion_source="SUGGESTION",
    )
    event("PLACE", data.c, at(19, 10), target="F2-1-1-1")
    event("REMOVE", data.c, at(19, 12), source="F2-1-1-1")
    event("GATE_IN", data.d, at(20, 5))

    data.window.append(
        event(
            "PLACE",
            data.d,
            at(20, 7),
            target="H2-1-1-1",
            suggestion_source="FALLBACK",
            fallback_version="FB-1",
        ),
    )
    data.move = event("MOVE", data.a, at(20, 8), source="F1-1-1-1", target="F1-3-1-1")
    data.window.append(data.move)
    data.undo = event(
        "MOVE",
        data.a,
        at(20, 8, 1),
        source="F1-3-1-1",
        target="F1-1-1-1",
        cause="UNDO",
        reverses=data.move,
    )
    data.window.append(data.undo)
    data.window.append(event("REMOVE", data.b, at(20, 9), source="F1-2-1-1"))
    data.window.append(event("GATE_OUT", data.b, at(20, 9, 30)))
    data.window.append(event("PLACE", data.e, at(20, 10), target="F2-2-1-1"))

    event("MOVE", data.e, at(21, 8), source="F2-2-1-1", target="F2-3-1-1")
    return data
