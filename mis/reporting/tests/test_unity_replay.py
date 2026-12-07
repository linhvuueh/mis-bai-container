"""I/O Matrix story 8.6 phần B: `reporting.services.unity_replay`, hàm truy vấn duy
nhất của replay cho Unity (FR-27). Bộ dữ liệu ở `unity_data`."""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING
from typing import Any
from uuid import uuid4

import pytest
from django.core import signing
from django.db import connection
from django.test.utils import CaptureQueriesContext

from mis.audit import services as audit_services
from mis.audit.models import OperationEvent
from mis.audit.rules.events import EventCause
from mis.audit.rules.events import EventKind
from mis.audit.rules.events import YardExit
from mis.catalog.models import Block
from mis.catalog.tests.factories import create_default_blocks
from mis.catalog.tests.factories import create_equipment
from mis.common import clock
from mis.common import settle
from mis.common.actors import Actor
from mis.common.actors import ActorKind
from mis.common.entrypoint import entrypoint
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.models import SimulationRun
from mis.common.rules.slot import Slot
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.operations.models import WorkOrder
from mis.reporting import services
from mis.reporting.rules import replay as replay_rules
from mis.reporting.tests import unity_data
from mis.reporting.tests.ai_data import at
from mis.reporting.tests.unity_data import END
from mis.reporting.tests.unity_data import START
from mis.yard import services as yard_services
from mis.yard.models import CLAIM_SLOT
from mis.yard.models import SlotClaim
from mis.yard.rules.replay import PositionEvent
from mis.yard.rules.replay import occupancy

if TYPE_CHECKING:
    from datetime import datetime

pytestmark = pytest.mark.django_db

S = Slot.parse


@pytest.fixture
def data() -> unity_data.UnityYard:
    return unity_data.build()


def refused(**kwargs: Any) -> DomainError:
    with pytest.raises(DomainError) as caught:
        services.unity_replay(**kwargs)
    return caught.value


def all_pages(
    start: datetime,
    end: datetime,
    limit: int,
) -> list[services.UnityReplayPage]:
    pages = [services.unity_replay(start, end, limit=limit)]
    while (cursor := pages[-1].next_cursor) is not None:
        pages.append(services.unity_replay(start, end, cursor=cursor, limit=limit))
    return pages


def merged(
    page: services.UnityReplayPage,
    events: list[services.UnityEvent],
) -> dict[int, Slot]:
    """Gộp ảnh chụp với các sự kiện vị trí như Unity làm (chỉ dùng dữ liệu trả ra):
    ảnh chụp thành PLACE đứng trước mọi sự kiện, container nhận diện bằng
    `container_id`."""
    assert page.snapshot is not None
    initial = [
        PositionEvent(
            id=-len(page.snapshot.occupied) + index,
            occurred_at=page.snapshot.at,
            kind=EventKind.PLACE,
            container_id=item.container_id,
            target=item.slot,
        )
        for index, item in enumerate(page.snapshot.occupied)
    ]
    later = [
        PositionEvent(
            id=event.event_id,
            occurred_at=event.occurred_at,
            kind=event.kind,
            container_id=event.container_id,
            source=event.src_slot,
            target=event.dst_slot,
        )
        for event in events
        if event.container_id is not None
    ]
    return occupancy([*initial, *later])


def block_counts(slots: dict[int, Slot]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for slot in slots.values():
        counts[slot.block_code] = counts.get(slot.block_code, 0) + 1
    return counts


def yard_at(at_: datetime) -> dict[int, Slot]:
    """Tồn bãi của MIS tại `at_` theo id lượt: gộp sổ tới mốc cắt (cùng đường với
    `_occupancy_at`)."""
    return occupancy(
        PositionEvent(
            id=event.id,
            occurred_at=event.occurred_at,
            kind=event.kind,
            container_id=event.container_id,
            source=event.source,
            target=event.target,
        )
        for event in audit_services.position_events_before(at_)
    )


def tampered(cursor: str, **changes: int) -> str:
    """Cursor với nội dung đã sửa nhưng giữ chữ ký cũ."""
    payload = signing.Signer(salt=services.UNITY_CURSOR_SALT).unsign_object(cursor)
    names = ["version", "start_us", "end_us", "cut_from", "after_id", "cut_to"]
    for name, number in changes.items():
        payload[names.index(name)] = number
    original, signature = cursor.rsplit(":", 1)
    forged = signing.Signer(salt="khac").sign_object(payload).rsplit(":", 1)[0]
    assert forged != original
    return f"{forged}:{signature}"


# ---------------------------------------------------------------------------
# Khoảng ổn định: ảnh chụp và sự kiện theo id.
# ---------------------------------------------------------------------------


def test_first_page_has_snapshot_at_from_and_window_events_by_id(data):
    page = services.unity_replay(START, END)

    assert page.next_cursor is None
    snapshot = page.snapshot
    assert snapshot is not None
    assert snapshot.at == START
    assert [
        (item.slot, item.container_id, item.container_number)
        for item in snapshot.occupied
    ] == [
        (S("F1-1-1-1"), data.a, data.number(data.a)),
        (S("F1-2-1-1"), data.b, data.number(data.b)),
    ]
    assert [item.category for item in snapshot.occupied] == ["GP", "RF"]
    assert len(snapshot.blocks) == 24  # noqa: PLR2004
    f1 = next(block for block in snapshot.blocks if block.code == "F1")
    f7 = next(block for block in snapshot.blocks if block.code == "F7")
    assert (f1.zone, f7.zone) == ("EXPORT", "IMPORT")
    assert min(f1.bays, f1.rows, f1.tiers) >= 1

    assert [item.event_id for item in page.items] == [row.pk for row in data.window]
    assert [item.kind for item in page.items] == [
        "PLACE",
        "MOVE",
        "MOVE",
        "REMOVE",
        "GATE_OUT",
        "PLACE",
    ]


def test_event_fields_carry_order_equipment_and_suggestion(data):
    items = services.unity_replay(START, END).items
    place_d, move, _undo, remove, gate_out, _ = items

    assert place_d.dst_slot == S("H2-1-1-1")
    assert place_d.src_slot is None
    assert place_d.equipment_code == unity_data.RTG_CODE
    assert place_d.order_kind == "YARD_IN"
    assert place_d.order_code is None  # lệnh không có trong bảng WorkOrder
    assert (place_d.suggestion_source, place_d.fallback_version) == ("FALLBACK", "FB-1")
    assert (move.src_slot, move.dst_slot) == (S("F1-1-1-1"), S("F1-3-1-1"))
    assert remove.exit_via == YardExit.TRUCK
    assert (gate_out.src_slot, gate_out.dst_slot) == (None, None)
    assert gate_out.container_number == data.number(data.b)
    assert [item.container_id for item in items] == [
        data.d,
        data.a,
        data.a,
        data.b,
        data.b,
        data.e,
    ]
    assert not any(item.simulated for item in items)


def test_undone_pair_is_listed_with_reverses_id(data):
    items = services.unity_replay(START, END).items
    by_id = {item.event_id: item for item in items}

    assert data.move is not None
    assert data.undo is not None
    assert by_id[data.move.pk].reverses_id is None
    assert by_id[data.undo.pk].cause == "UNDO"
    assert by_id[data.undo.pk].reverses_id == data.move.pk


def test_merging_snapshot_and_events_gives_occupancy_at_to(data):
    page = services.unity_replay(START, END)

    result = merged(page, page.items)

    assert result == {
        data.a: S("F1-1-1-1"),
        data.d: S("H2-1-1-1"),
        data.e: S("F2-2-1-1"),
    }
    assert result == yard_at(END)
    assert block_counts(result) == services._occupancy_at(END)  # noqa: SLF001


def test_merging_matches_live_occupied_claims_near_now(settings):
    """`to` sát hiện tại (cửa sổ ổn định 0): gộp ra đúng claim OCCUPIED sống, theo mẫu
    `yard/tests/test_occupancy.py`."""
    settings.MIS_SETTLE_WINDOW_SECONDS = 0
    settings.MIS_MAX_VGM_KG = 30_480
    create_default_blocks()
    actor = Actor(kind=ActorKind.USER, id=1, label="dieu.do")
    boxes = [create_container(container_number(870_001 + i)) for i in range(4)]

    @entrypoint
    def run(call):
        return call()

    def place(box, code):
        return run(
            lambda: yard_services.place(
                actor,
                container_id=box.pk,
                slot=S(code),
                cause=EventCause.SEED,
            ),
        )

    def move(box, code):
        return run(
            lambda: yard_services.move(
                actor,
                container_id=box.pk,
                target=S(code),
                cause=EventCause.SEED,
            ),
        )

    place(boxes[0], "F1-1-1-1")
    place(boxes[1], "F1-1-1-2")
    place(boxes[2], "F2-1-1-1")
    move(boxes[1], "F2-2-1-1")
    run(
        lambda: yard_services.remove(
            actor,
            container_id=boxes[2].pk,
            exit_via=YardExit.TRUCK,
            cause=EventCause.SEED,
        ),
    )
    place(boxes[3], "F1-1-1-2")
    end = clock.now()

    page = services.unity_replay(end - timedelta(hours=1), end)

    result = merged(page, page.items)
    assert result == {
        boxes[0].pk: S("F1-1-1-1"),
        boxes[1].pk: S("F2-2-1-1"),
        boxes[3].pk: S("F1-1-1-2"),
    }
    # So từng ô với claim OCCUPIED sống (mẫu `yard/tests/test_occupancy.py`).
    assert result == live_occupied()
    assert block_counts(result) == yard_services.occupancy_by_block().blocks


# ---------------------------------------------------------------------------
# Tất định.
# ---------------------------------------------------------------------------


def live_occupied() -> dict[int, Slot]:
    """Claim OCCUPIED hiện có: id lượt -> ô."""
    codes = dict(Block.objects.values_list("pk", "code"))
    result: dict[int, Slot] = {}
    for claim in SlotClaim.objects.filter(kind="OCCUPIED"):
        slot = CLAIM_SLOT.to_slot(claim, codes[claim.block_id])
        assert slot is not None
        result[claim.container_id] = slot
    return result


def test_same_range_twice_is_identical_even_after_new_events(data, monkeypatch):
    monkeypatch.setattr(settle, "settled_until", lambda now=None: END)
    first = all_pages(START, END, limit=4)

    # Sự kiện mới sau khoảng (lúc hiện tại, và đúng lúc `to`: khoảng nửa mở).
    data.yard.event("PLACE", data.c, clock.now(), target="F3-1-1-1")
    data.yard.event("MOVE", data.d, END, source="H2-1-1-1", target="H2-2-1-1")
    second = all_pages(START, END, limit=4)

    assert second == first
    assert len(first) == 2  # noqa: PLR2004


# ---------------------------------------------------------------------------
# Phân trang.
# ---------------------------------------------------------------------------


def test_pages_chain_without_gaps_or_duplicates_and_only_first_has_snapshot(data):
    pages = all_pages(START, END, limit=2)

    assert len(pages) == 3  # noqa: PLR2004
    assert pages[0].snapshot is not None
    assert [page.snapshot for page in pages[1:]] == [None, None]
    ids = [item.event_id for page in pages for item in page.items]
    assert ids == [row.pk for row in data.window]
    assert pages[-1].next_cursor is None


def test_cursor_carries_the_cuts_of_the_first_page(data):
    first = services.unity_replay(START, END, limit=2)
    assert first.next_cursor is not None
    # Sự kiện ghi sau trang đầu với `occurred_at` trong khoảng (id mới hơn mốc cắt):
    # các trang sau không thấy, vì không tính lại mốc cắt.
    data.yard.event("PLACE", data.c, at(20, 22), target="F3-1-1-1")

    rest: list[int] = []
    cursor: str | None = first.next_cursor
    while cursor is not None:
        page = services.unity_replay(START, END, cursor=cursor, limit=2)
        rest.extend(item.event_id for item in page.items)
        cursor = page.next_cursor

    assert [item.event_id for item in first.items] + rest == [
        row.pk for row in data.window
    ]
    decoded = replay_rules.cursor_from_payload(
        signing.Signer(salt=services.UNITY_CURSOR_SALT).unsign_object(
            first.next_cursor,
        ),
    )
    assert decoded is not None
    assert decoded.cut_from == audit_services.event_cut(START)
    assert decoded.cut_to == data.window[-1].pk


def test_query_count_does_not_grow_with_events(data):
    def count(**kwargs: Any) -> int:
        with CaptureQueriesContext(connection) as queries:
            services.unity_replay(START, END, **kwargs)
        return len(queries)

    def counts() -> tuple[int, int]:
        cursor = services.unity_replay(START, END, limit=1).next_cursor
        assert cursor is not None
        return count(limit=1000), count(cursor=cursor, limit=1000)

    before = counts()
    # Mỗi sự kiện mới một lệnh (order_id tự tăng) và một RTG khác nhau.
    for hour in range(11, 16):
        box = data.yard.container()
        data.yard.rtg_id = create_equipment(f"RTG{hour + 10}").pk
        data.yard.event("PLACE", box, at(20, hour), target=f"F4-{hour}-1-1")
    after = counts()

    assert after == before


# ---------------------------------------------------------------------------
# Lỗi.
# ---------------------------------------------------------------------------


def test_unsettled_to_is_rejected_with_window_minutes(data):
    now = clock.now()

    error = refused(start=now - timedelta(hours=1), end=now)

    assert error.code == ErrorCode.VALIDATION_ERROR
    assert error.fields == {
        "end": ["Khoảng chưa ổn định: `to` phải trước hiện tại trừ 10 phút."],
    }


def test_to_exactly_at_settled_until_is_accepted(data, monkeypatch):
    monkeypatch.setattr(settle, "settled_until", lambda now=None: END)

    assert services.unity_replay(START, END).snapshot is not None


@pytest.mark.parametrize(
    ("start", "end", "field"),
    [
        (END, START, "end"),
        (START, START, "end"),
        (START.replace(tzinfo=None), END, "start"),
    ],
)
def test_invalid_range_is_422(data, start, end, field):
    error = refused(start=start, end=end)

    assert error.code == ErrorCode.VALIDATION_ERROR
    assert list(error.fields) == [field]


def test_span_over_31_days_with_settled_end_is_422(data):
    error = refused(start=END - timedelta(days=31, seconds=1), end=END)

    assert error.fields == {"end": [replay_rules.SPAN_ERROR.format(days=31)]}


def test_span_of_exactly_31_days_is_accepted(data):
    page = services.unity_replay(END - timedelta(days=31), END)

    assert page.snapshot is not None


@pytest.mark.parametrize("cursor", ["không-phải-cursor", "dTF8MXwyfDN8NHw1", "abc"])
def test_bad_cursor_is_422(data, cursor):
    error = refused(start=START, end=END, cursor=cursor)

    assert error.fields == {"cursor": [services.INVALID_CURSOR]}


def test_tampered_cut_to_is_422(data):
    cursor = services.unity_replay(START, END, limit=2).next_cursor
    assert cursor is not None

    error = refused(
        start=START,
        end=END,
        cursor=tampered(cursor, cut_to=10**9),
        limit=2,
    )

    assert error.fields == {"cursor": [services.INVALID_CURSOR]}


def test_signed_cursor_with_inconsistent_cuts_is_422(data):
    payload = replay_rules.cursor_payload(START, END, cut_from=5, cut_to=3, after_id=4)
    cursor = signing.Signer(salt=services.UNITY_CURSOR_SALT).sign_object(payload)

    error = refused(start=START, end=END, cursor=cursor)

    assert error.fields == {"cursor": [services.INVALID_CURSOR]}


def test_cursor_of_another_range_is_422(data):
    cursor = services.unity_replay(START, END, limit=2).next_cursor

    error = refused(start=START + timedelta(minutes=1), end=END, cursor=cursor)

    assert list(error.fields) == ["cursor"]


def test_refused_while_history_is_loading(data):
    data.yard.event("PLACE", data.c, at(18, 8), target="F3-1-1-1", simulated=True)

    error = refused(start=START, end=END)
    assert error.code == ErrorCode.CONFLICT_RETRY
    assert error.status == 409  # noqa: PLR2004
    assert "nạp lịch sử giả lập" in error.message

    SimulationRun.objects.create(
        started_at=at(18, 0),
        ended_at=at(19, 0),
        days=1,
        scale=1.0,
    )
    page = services.unity_replay(START, END)
    assert page.snapshot is not None


# ---------------------------------------------------------------------------
# Mã lệnh thật và biên sát mốc cắt.
# ---------------------------------------------------------------------------


def test_order_code_comes_from_the_work_order(data):
    order = WorkOrder.objects.create(
        code="L-870001",
        kind="TRANSFER",
        status="DONE",
        origin="DISPATCHER",
        container_id=data.c,
    )
    event = OperationEvent.objects.create(
        occurred_at=at(20, 11),
        kind="PLACE",
        cause="ORDER",
        container_id=data.c,
        container_number=data.number(data.c),
        dst_block_id=data.yard.blocks["F3"],
        dst_block_code="F3",
        dst_bay=1,
        dst_row=1,
        dst_tier=1,
        order_id=order.pk,
        order_kind="TRANSFER",
        equipment_id=data.yard.rtg_id,
        actor_kind="SYSTEM",
        correlation_id=uuid4(),
    )

    items = {item.event_id: item for item in services.unity_replay(START, END).items}

    assert items[event.pk].order_code == "L-870001"
    assert items[event.pk].order_kind == "TRANSFER"


def test_out_of_order_events_near_the_cuts_follow_event_id(data):
    """`occurred_at` không theo thứ tự `id` sát hai mốc: cắt theo `id` vẫn gộp đúng."""
    event = data.yard.event
    # Ghi trước, `occurred_at` sau `from`; rồi một sự kiện trước `from` có id lớn hơn:
    # mốc cắt của `from` vượt qua nó, nên nó thuộc ảnh chụp.
    after_from = event("PLACE", data.c, at(20, 6, 30), target="F3-1-1-1")
    g = data.yard.container()
    event("PLACE", g, at(20, 5, 30), target="F4-2-1-1")
    # Ghi trước, `occurred_at` từ `to` trở đi; rồi một sự kiện trước `to` có id lớn hơn:
    # mốc cắt của `to` vượt qua nó, nên nó thuộc `items`.
    after_to = event(
        "MOVE",
        data.c,
        at(20, 23, 30),
        source="F3-1-1-1",
        target="F3-2-1-1",
    )
    h = data.yard.container()
    event("PLACE", h, at(20, 12), target="F4-1-1-1")

    page = services.unity_replay(START, END)
    assert page.snapshot is not None
    item_ids = [item.event_id for item in page.items]

    assert after_from.pk <= audit_services.event_cut(START)
    assert after_from.pk not in item_ids
    assert any(row.container_id == data.c for row in page.snapshot.occupied)
    assert after_to.occurred_at >= END
    assert after_to.pk in item_ids
    result = merged(page, page.items)
    assert result == yard_at(END)
    assert result[data.c] == S("F3-2-1-1")
    assert block_counts(result) == services._occupancy_at(END)  # noqa: SLF001
