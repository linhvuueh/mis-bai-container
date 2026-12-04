"""`yard.rules.replay.occupancy` (story 2.5): gộp sự kiện vị trí thành bãi.

Python thuần. Kịch bản trên CSDL thật (khoảng 20 thao tác qua `place`/`move`/`remove`,
so với tập claim `OCCUPIED`) ở `test_occupancy.py`.
"""

from __future__ import annotations

from datetime import UTC
from datetime import datetime
from datetime import timedelta

import pytest

from mis.audit.rules.events import EventKind
from mis.common.rules.slot import Slot
from mis.yard.rules.replay import PositionEvent
from mis.yard.rules.replay import occupancy

T0 = datetime(2026, 11, 24, 1, 0, tzinfo=UTC)
S = Slot.parse


def event(  # noqa: PLR0913
    event_id: int,
    kind: EventKind,
    container_id: int,
    *,
    source: str | None = None,
    target: str | None = None,
    minutes: int | None = None,
) -> PositionEvent:
    return PositionEvent(
        id=event_id,
        occurred_at=T0 + timedelta(minutes=event_id if minutes is None else minutes),
        kind=kind,
        container_id=container_id,
        source=S(source) if source else None,
        target=S(target) if target else None,
    )


PLACE, MOVE, REMOVE = EventKind.PLACE, EventKind.MOVE, EventKind.REMOVE


def test_empty_log_is_an_empty_yard():
    assert occupancy([]) == {}


def test_place_move_remove_chain():
    events = [
        event(1, PLACE, 10, target="F1-31-2-1"),
        event(2, PLACE, 11, target="F1-31-2-2"),
        event(3, MOVE, 11, source="F1-31-2-2", target="F2-10-1-1"),
        event(4, REMOVE, 10, source="F1-31-2-1"),
        # Lượt sau của container khác vào lại đúng ô vừa trống.
        event(5, PLACE, 12, target="F1-31-2-1"),
    ]

    assert occupancy(events) == {11: S("F2-10-1-1"), 12: S("F1-31-2-1")}


def test_gate_milestones_do_not_move_anything():
    """GATE_IN (story 5.4 phần A) ghi trước PLACE của cùng container, không có ô."""
    events = [
        event(1, EventKind.GATE_IN, 10),
        event(2, PLACE, 10, target="F1-31-2-1"),
        event(3, EventKind.GATE_IN, 11),
    ]

    assert occupancy(events) == {10: S("F1-31-2-1")}


def test_order_is_id_not_input_order():
    events = [
        event(3, REMOVE, 10, source="F1-2-1-1", minutes=0),
        event(1, PLACE, 10, target="F1-1-1-1", minutes=0),
        event(2, MOVE, 10, source="F1-1-1-1", target="F1-2-1-1", minutes=0),
    ]

    assert occupancy(events) == {}


def test_order_follows_id_when_occurred_at_disagrees():
    """Transaction B bắt đầu sớm (t1) nhưng lấy khóa block sau transaction A (bắt đầu
    t2 > t1): A nhấc X khỏi ô S (id 2), rồi B đặt Y vào S (id 3). Sắp theo
    `occurred_at` sẽ thấy Y vào S khi X còn ở đó; sắp theo id thì đúng."""
    events = [
        event(1, PLACE, 10, target="F1-1-1-1", minutes=0),
        event(2, REMOVE, 10, source="F1-1-1-1", minutes=20),
        event(3, PLACE, 11, target="F1-1-1-1", minutes=10),
    ]

    assert occupancy(events) == {11: S("F1-1-1-1")}


@pytest.mark.parametrize(
    ("events", "match"),
    [
        (
            [
                event(1, PLACE, 10, target="F1-1-1-1"),
                event(2, PLACE, 10, target="F1-2-1-1"),
            ],
            "đang ở ô F1-1-1-1",
        ),
        (
            [
                event(1, PLACE, 10, target="F1-1-1-1"),
                event(2, PLACE, 11, target="F1-1-1-1"),
            ],
            "ô F1-1-1-1 đang có container 10",
        ),
        (
            [event(1, MOVE, 10, source="F1-1-1-1", target="F1-2-1-1")],
            "không nằm ở ô F1-1-1-1",
        ),
        (
            [
                event(1, PLACE, 10, target="F1-1-1-1"),
                event(2, REMOVE, 10, source="F1-9-1-1"),
            ],
            "không nằm ở ô F1-9-1-1",
        ),
        ([event(1, PLACE, 10)], "thiếu ô đích"),
    ],
    ids=[
        "dat-hai-lan",
        "hai-container-mot-o",
        "doi-khi-chua-dat",
        "nhac-sai-o",
        "thieu-dich",
    ],
)
def test_an_inconsistent_log_is_a_value_error(events, match):
    with pytest.raises(ValueError, match=match):
        occupancy(events)
