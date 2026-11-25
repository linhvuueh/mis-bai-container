"""`audit.services.events_for_containers` (story 2.9): mọi sự kiện vị trí của các lượt
container, mỗi lượt theo `id` tăng dần. Chỉ đọc; một câu SQL dù bao nhiêu lượt.

Sự kiện ghi thẳng bằng ORM (sổ chỉ chặn UPDATE/DELETE, INSERT được).
"""

from __future__ import annotations

import pytest

from mis.audit import services
from mis.audit.rules.events import EventCause
from mis.audit.rules.events import EventKind
from mis.audit.rules.events import YardExit
from mis.audit.tests.test_last_position_events import A
from mis.audit.tests.test_last_position_events import B
from mis.audit.tests.test_last_position_events import C
from mis.audit.tests.test_last_position_events import event

pytestmark = pytest.mark.django_db


def test_no_ids_is_no_query(django_assert_num_queries):
    with django_assert_num_queries(0):
        assert services.events_for_containers([]) == {}


def test_events_of_each_visit_in_id_order(django_assert_num_queries):
    placed = event("PLACE", 1, target=A)
    event("PLACE", 2, target=C)
    moved = event(
        "MOVE",
        1,
        source=A,
        target=B,
        cause="ORDER",
        order_id=3,
        order_kind="YARD_MOVE",
        equipment_id=7,
        suggestion_source="OPTIMIZER",
    )
    removed = event("REMOVE", 1, source=B, exit_via="VESSEL")
    undone = event("PLACE", 1, target=A, cause="UNDO", reverses_id=removed.pk)
    event("PLACE", 3, target=A)

    with django_assert_num_queries(1):
        result = services.events_for_containers([1, 2, 99])

    assert set(result) == {1, 2}
    assert [item.id for item in result[1]] == [
        placed.pk,
        moved.pk,
        removed.pk,
        undone.pk,
    ]
    assert result[1][0] == services.ContainerEvent(
        id=placed.pk,
        kind=EventKind.PLACE,
        cause=EventCause.SEED,
        src=None,
        dst=A.slot,
        exit_via=None,
        suggestion_source=None,
        reverses_id=None,
        occurred_at=placed.occurred_at,
    )
    move = result[1][1]
    assert (move.src, move.dst) == (A.slot, B.slot)
    assert move.cause == EventCause.ORDER
    assert move.suggestion_source == "OPTIMIZER"
    remove = result[1][2]
    assert (remove.src, remove.dst, remove.exit_via) == (B.slot, None, YardExit.VESSEL)
    assert result[1][3].reverses_id == removed.pk
    assert result[1][3].cause == EventCause.UNDO
    assert [item.dst for item in result[2]] == [C.slot]
