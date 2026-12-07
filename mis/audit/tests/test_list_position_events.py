"""`audit.services.list_position_events` (story 8.3 phần A): sự kiện vị trí trong
khoảng, lọc block (nguồn hoặc đích) và lượt, phân trang keyset theo (occurred_at, id)
giảm dần, kèm cờ bị bù. Chỉ đọc; một câu SQL mỗi trang.

Sự kiện ghi thẳng bằng ORM với `occurred_at` tường minh (sổ chỉ chặn UPDATE/DELETE,
INSERT được).
"""

from __future__ import annotations

from datetime import UTC
from datetime import datetime
from datetime import timedelta

import pytest

from mis.audit import services
from mis.audit.rules.events import EventCause
from mis.audit.rules.events import EventKind
from mis.audit.tests.test_last_position_events import NUMBER
from mis.audit.tests.test_last_position_events import A
from mis.audit.tests.test_last_position_events import B
from mis.audit.tests.test_last_position_events import C
from mis.audit.tests.test_last_position_events import event
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.rules.slot import Slot

pytestmark = pytest.mark.django_db

START = datetime(2026, 11, 10, tzinfo=UTC)
END = START + timedelta(days=1)


def at(hours: float) -> datetime:
    return START + timedelta(hours=hours)


def ids(page: services.Page[services.LogEvent]) -> list[int]:
    return [item.id for item in page.items]


def test_events_in_range_newest_first_with_reversed_flag(django_assert_num_queries):
    event("PLACE", 1, target=A, occurred_at=START - timedelta(seconds=1))
    placed = event(
        "PLACE",
        1,
        target=A,
        occurred_at=at(1),
        cause="ORDER",
        order_id=11,
        order_kind="YARD_IN",
        equipment_id=7,
        suggestion_source="SUGGESTION",
        simulated=True,
    )
    moved = event("MOVE", 1, source=A, target=B, occurred_at=at(2))
    undo = event(
        "MOVE",
        1,
        source=B,
        target=A,
        occurred_at=at(2.5),
        cause="UNDO",
        reverses_id=moved.pk,
    )
    event(
        "GATE_IN",
        2,
        occurred_at=at(3),
        cause="ORDER",
        order_id=12,
        order_kind="YARD_IN",
    )
    event("PLACE", 3, target=C, occurred_at=END)

    with django_assert_num_queries(1):
        page = services.list_position_events(start=START, end=END)

    assert ids(page) == [undo.pk, moved.pk, placed.pk]
    assert page.next_cursor is None
    by_id = {item.id: item for item in page.items}
    assert by_id[moved.pk].reversed is True
    assert by_id[undo.pk].reversed is False
    assert by_id[placed.pk] == services.LogEvent(
        id=placed.pk,
        occurred_at=at(1),
        kind=EventKind.PLACE,
        cause=EventCause.ORDER,
        container_id=1,
        container_number=NUMBER,
        src=None,
        dst=Slot.parse("F5-31-2-1"),
        order_id=11,
        order_kind="YARD_IN",
        equipment_id=7,
        suggestion_source="SUGGESTION",
        reversed=False,
        simulated=True,
    )
    assert by_id[moved.pk].src == Slot.parse("F5-31-2-1")
    assert by_id[moved.pk].order_kind is None
    assert by_id[moved.pk].suggestion_source is None


def test_block_filter_matches_source_or_destination():
    into_c = event("MOVE", 1, source=A, target=C, occurred_at=at(1))
    out_of_c = event("REMOVE", 2, source=C, occurred_at=at(2))
    event("PLACE", 3, target=A, occurred_at=at(3))

    page = services.list_position_events(start=START, end=END, block_codes={"F6"})

    assert ids(page) == [out_of_c.pk, into_c.pk]


def test_container_filter():
    first = event("PLACE", 1, target=A, occurred_at=at(1))
    event("PLACE", 2, target=B, occurred_at=at(2))

    page = services.list_position_events(start=START, end=END, container_ids=[1, 9])

    assert ids(page) == [first.pk]


@pytest.mark.parametrize(
    "values",
    [{"block_codes": set()}, {"container_ids": []}],
    ids=["khong-block", "khong-luot"],
)
def test_empty_scope_is_empty_page_without_query(values, django_assert_num_queries):
    event("PLACE", 1, target=A, occurred_at=at(1))

    with django_assert_num_queries(0):
        page = services.list_position_events(start=START, end=END, **values)

    assert page == services.Page(items=[], next_cursor=None)
    with pytest.raises(DomainError) as caught:
        services.list_position_events(
            start=START,
            end=END,
            cursor="hỏng",
            **values,
        )
    assert caught.value.code == ErrorCode.VALIDATION_ERROR
    assert list(caught.value.fields) == ["cursor"]


def test_keyset_pages_have_no_gap_or_duplicate():
    """Năm sự kiện, hai cặp cùng thời điểm: trang 2 dòng, đi hết bằng cursor."""
    created = [
        event("PLACE", n, target=A, occurred_at=at(hours))
        for n, hours in enumerate((1, 2, 2, 3, 3), start=1)
    ]
    expected = [
        row.pk
        for row in sorted(
            created,
            key=lambda row: (row.occurred_at, row.pk),
            reverse=True,
        )
    ]

    seen: list[int] = []
    cursor = None
    for _ in range(5):
        page = services.list_position_events(
            start=START,
            end=END,
            cursor=cursor,
            limit=2,
        )
        seen.extend(ids(page))
        cursor = page.next_cursor
        if cursor is None:
            break

    assert seen == expected


def test_bad_cursor_is_validation_error():
    with pytest.raises(DomainError) as caught:
        services.list_position_events(start=START, end=END, cursor="!!")

    assert caught.value.code == ErrorCode.VALIDATION_ERROR
    assert list(caught.value.fields) == ["cursor"]
