"""`audit.services.last_position_events` (story 2.8): sự kiện PLACE/MOVE gần nhất (theo
`id`) đưa một lượt container tới đúng một ô. Chỉ đọc; một câu SQL dù bao nhiêu cặp.

Sự kiện ghi thẳng bằng ORM (sổ chỉ chặn UPDATE/DELETE, INSERT được).
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest

from mis.audit import services
from mis.audit.models import OperationEvent
from mis.audit.rules.events import EventCause
from mis.audit.rules.events import EventKind
from mis.audit.rules.events import EventSlot
from mis.common.rules.slot import Slot

pytestmark = pytest.mark.django_db

NUMBER = "TCXU0759543"
A = EventSlot(block_id=5, slot=Slot.parse("F5-31-2-1"))
B = EventSlot(block_id=5, slot=Slot.parse("F5-31-2-2"))
C = EventSlot(block_id=6, slot=Slot.parse("F6-31-2-1"))


def _columns(prefix: str, value: EventSlot) -> dict[str, Any]:
    return {
        f"{prefix}block_id": value.block_id,
        f"{prefix}block_code": value.slot.block_code,
        f"{prefix}bay": value.slot.bay,
        f"{prefix}row": value.slot.row,
        f"{prefix}tier": value.slot.tier,
    }


def event(
    kind: str,
    container_id: int,
    *,
    source: EventSlot | None = None,
    target: EventSlot | None = None,
    **values: Any,
) -> OperationEvent:
    fields: dict[str, Any] = {
        "kind": kind,
        "cause": "SEED",
        "container_id": container_id,
        "container_number": NUMBER,
        "actor_kind": "SYSTEM",
        "correlation_id": uuid4(),
        **(_columns("src_", source) if source else {}),
        **(_columns("dst_", target) if target else {}),
        "exit_via": "TRUCK" if kind == "REMOVE" else "",
        **values,
    }
    return OperationEvent.objects.create(**fields)


def test_no_pairs_is_no_query(django_assert_num_queries):
    with django_assert_num_queries(0):
        assert services.last_position_events([]) == {}


def test_latest_place_or_move_to_that_slot():
    placed = event("PLACE", 1, target=A, cause="IMPORT")
    moved = event("MOVE", 1, source=A, target=B)
    back = event(
        "MOVE",
        1,
        source=B,
        target=A,
        cause="ORDER",
        order_id=3,
        order_kind="YARD_MOVE",
        equipment_id=7,
        suggestion_source="OPTIMIZER",
    )

    result = services.last_position_events([(1, A), (1, B)])

    assert result[1, A] == services.PositionEvent(
        id=back.pk,
        kind=EventKind.MOVE,
        cause=EventCause.ORDER,
        suggestion_source="OPTIMIZER",
        occurred_at=back.occurred_at,
    )
    assert result[1, B].id == moved.pk
    assert result[1, B].suggestion_source is None
    assert placed.pk < moved.pk


def test_seeded_then_moved_is_the_move_with_cause_seed():
    event("PLACE", 2, target=A)
    moved = event("MOVE", 2, source=A, target=B)

    position = services.last_position_events([(2, B)])[2, B]

    assert position.id == moved.pk
    assert position.kind == EventKind.MOVE
    assert position.cause == EventCause.SEED


def test_other_container_other_block_and_remove_do_not_count():
    event("PLACE", 3, target=C)
    event("REMOVE", 4, source=A)
    event("PLACE", 5, target=A)

    assert services.last_position_events([(4, A), (3, A), (6, C)]) == {}


def test_one_query_for_many_pairs(django_assert_num_queries):
    pairs = []
    for container_id in range(10, 34):
        target = EventSlot(
            5,
            Slot("F5", 31, container_id % 6 + 1, container_id % 4 + 1),
        )
        event("PLACE", container_id, target=target)
        pairs.append((container_id, target))

    with django_assert_num_queries(1):
        result = services.last_position_events(pairs)

    assert set(result) == set(pairs)
