"""Thứ tự hàng đợi và dòng lý do (`operations/rules/queue.py`, story 4.4 phần A):
Python thuần, không CSDL. Phủ đủ 6 loại lệnh, mốc biên của ngưỡng cut-off, chuỗi đảo
chuyển, tie-break, tách phút sang giờ và câu tóm tắt lý do bị chặn/tạm dừng."""

from __future__ import annotations

from datetime import UTC
from datetime import datetime
from datetime import timedelta
from zoneinfo import ZoneInfo

import pytest

from mis.operations.rules.queue import Priority
from mis.operations.rules.queue import QueueItem
from mis.operations.rules.queue import duration_text
from mis.operations.rules.queue import issue_text
from mis.operations.rules.queue import order_queue
from mis.operations.rules.queue import priority_of
from mis.operations.rules.queue import reason_sentences
from mis.operations.rules.queue import reason_text
from mis.operations.rules.work_order import KIND_LABELS
from mis.operations.rules.work_order import OrderKind
from mis.operations.rules.work_order import OrderStatus
from mis.operations.rules.work_order import Reason
from mis.operations.rules.work_order import ReasonCode
from mis.operations.rules.work_order import cascade

VIETNAM = ZoneInfo("Asia/Ho_Chi_Minh")
HOURS = 6


def vn(day: int, hour: int, minute: int = 0, second: int = 0) -> datetime:
    return datetime(2026, 11, day, hour, minute, second, tzinfo=VIETNAM)


NOW = vn(29, 10, 0)


def item(  # noqa: PLR0913 (dữ kiện của một lệnh, gọi bằng tên)
    order_id: int,
    kind: OrderKind = OrderKind.TRANSFER,
    *,
    created: datetime = NOW,
    serves: int | None = None,
    cut_off: datetime | None = None,
    gated_in: datetime | None = None,
    status: OrderStatus = OrderStatus.RELEASED,
) -> QueueItem:
    return QueueItem(
        id=order_id,
        code=f"L-{order_id:04d}",
        kind=kind,
        status=status,
        created_at=created,
        serves_id=serves,
        cut_off=cut_off,
        gated_in_at=gated_in,
    )


def run(*items: QueueItem, now: datetime = NOW) -> list[tuple[int, Priority, str]]:
    return [
        (entry.item.id, entry.priority, entry.reason)
        for entry in order_queue(items, now=now, cutoff_hours=HOURS, tz=VIETNAM)
    ]


def ids(*items: QueueItem, now: datetime = NOW) -> list[int]:
    return [order_id for order_id, _, _ in run(*items, now=now)]


# ---------------------------------------------------------------------------
# Hạng ưu tiên, mốc biên của ngưỡng.
# ---------------------------------------------------------------------------


def rank(value: QueueItem) -> Priority:
    return priority_of(value, now=NOW, cutoff_hours=HOURS)


def test_load_near_cut_off_is_rank_one_with_time_left():
    load = item(1, OrderKind.LOAD, cut_off=NOW + timedelta(hours=4, minutes=20))

    assert run(load) == [(1, Priority.CUTOFF, "Cut-off còn 4 giờ 20 phút")]


def test_exactly_at_the_threshold_is_rank_one():
    load = item(1, OrderKind.LOAD, cut_off=NOW + timedelta(hours=6))

    assert run(load) == [(1, Priority.CUTOFF, "Cut-off còn 6 giờ")]


def test_one_minute_past_the_threshold_is_rank_four():
    load = item(1, OrderKind.LOAD, cut_off=NOW + timedelta(hours=6, minutes=1))

    assert rank(load) is Priority.OTHER
    assert run(load) == [(1, Priority.OTHER, "Tạo lúc 10:00")]


def test_past_cut_off_stays_rank_one():
    load = item(1, OrderKind.LOAD, cut_off=NOW - timedelta(minutes=65))

    assert run(load) == [(1, Priority.CUTOFF, "Đã quá cut-off 1 giờ 5 phút")]


def test_long_past_cut_off_is_still_rank_one():
    load = item(1, OrderKind.LOAD, cut_off=NOW - timedelta(days=2))

    assert run(load) == [(1, Priority.CUTOFF, "Đã quá cut-off 48 giờ")]


def test_minutes_only_and_under_a_minute():
    soon = item(1, OrderKind.LOAD, cut_off=NOW + timedelta(minutes=35))
    now_cut = item(2, OrderKind.LOAD, cut_off=NOW + timedelta(seconds=30))
    just_passed = item(3, OrderKind.LOAD, cut_off=NOW - timedelta(seconds=10))

    reasons = {
        order_id: reason for order_id, _, reason in run(soon, now_cut, just_passed)
    }

    assert reasons == {
        1: "Cut-off còn 35 phút",
        2: "Cut-off còn dưới 1 phút",
        3: "Đã quá cut-off dưới 1 phút",
    }


def test_load_without_a_cut_off_is_rank_four():
    assert rank(item(1, OrderKind.LOAD)) is Priority.OTHER


def test_cut_off_only_ranks_load_orders():
    near = NOW + timedelta(hours=1)
    for kind in set(OrderKind) - {OrderKind.LOAD}:
        assert rank(item(1, kind, cut_off=near)) is not Priority.CUTOFF, kind


@pytest.mark.parametrize("kind", [OrderKind.YARD_IN, OrderKind.YARD_OUT])
def test_gate_order_with_gate_in_is_rank_two(kind):
    order = item(1, kind, gated_in=vn(29, 9, 38))

    assert run(order) == [(1, Priority.GATE, "Xe đã gate-in 09:38")]


@pytest.mark.parametrize("kind", [OrderKind.YARD_IN, OrderKind.YARD_OUT])
def test_gate_order_without_gate_in_is_rank_four(kind):
    assert rank(item(1, kind)) is Priority.OTHER


def test_gate_in_only_ranks_gate_orders():
    for kind in set(OrderKind) - {OrderKind.YARD_IN, OrderKind.YARD_OUT}:
        assert rank(item(1, kind, gated_in=NOW)) is not Priority.GATE, kind


def test_discharge_is_rank_three():
    assert run(item(1, OrderKind.DISCHARGE)) == [
        (1, Priority.DISCHARGE, "Lệnh dỡ tàu"),
    ]


@pytest.mark.parametrize("kind", [OrderKind.TRANSFER, OrderKind.RESHUFFLE])
def test_other_kinds_are_rank_four(kind):
    assert run(item(1, kind, created=vn(29, 8, 5))) == [
        (1, Priority.OTHER, "Tạo lúc 08:05"),
    ]


def test_all_six_kinds_in_rank_order():
    orders = [
        item(1, OrderKind.TRANSFER, created=vn(29, 7)),
        item(2, OrderKind.RESHUFFLE, created=vn(29, 7, 1)),
        item(3, OrderKind.DISCHARGE, created=vn(29, 9)),
        item(4, OrderKind.YARD_OUT, created=vn(29, 9), gated_in=vn(29, 9, 30)),
        item(5, OrderKind.YARD_IN, created=vn(29, 9), gated_in=vn(29, 9, 10)),
        item(6, OrderKind.LOAD, created=vn(29, 9), cut_off=NOW + timedelta(hours=2)),
    ]

    assert ids(*orders) == [6, 5, 4, 3, 1, 2]


# ---------------------------------------------------------------------------
# Thứ tự trong hạng và tie-break.
# ---------------------------------------------------------------------------


def test_rank_one_by_cut_off_then_created():
    early = item(1, OrderKind.LOAD, created=vn(29, 9), cut_off=NOW + timedelta(hours=3))
    late = item(2, OrderKind.LOAD, created=vn(29, 8), cut_off=NOW + timedelta(hours=5))
    passed = item(
        3,
        OrderKind.LOAD,
        created=vn(29, 9),
        cut_off=NOW - timedelta(hours=1),
    )
    same = item(4, OrderKind.LOAD, created=vn(29, 7), cut_off=NOW + timedelta(hours=3))

    assert ids(late, early, passed, same) == [3, 4, 1, 2]


def test_rank_two_by_gate_in():
    first = item(1, OrderKind.YARD_OUT, created=vn(29, 9), gated_in=vn(29, 9, 40))
    second = item(2, OrderKind.YARD_IN, created=vn(29, 8), gated_in=vn(29, 9, 45))

    assert ids(second, first) == [1, 2]


def test_two_transfers_by_created_time():
    later = item(1, created=vn(29, 10, 5))
    earlier = item(2, created=vn(29, 10, 0))

    assert run(later, earlier) == [
        (2, Priority.OTHER, "Tạo lúc 10:00"),
        (1, Priority.OTHER, "Tạo lúc 10:05"),
    ]


def test_same_created_time_by_id():
    assert ids(item(9), item(3), item(5)) == [3, 5, 9]


def test_discharges_by_created_then_id():
    orders = [
        item(4, OrderKind.DISCHARGE, created=vn(29, 9)),
        item(2, OrderKind.DISCHARGE, created=vn(29, 9)),
        item(1, OrderKind.DISCHARGE, created=vn(29, 9, 30)),
    ]

    assert ids(*orders) == [2, 4, 1]


def test_created_on_another_day_shows_the_date():
    old = item(1, created=vn(28, 10, 38))

    assert run(old) == [(1, Priority.OTHER, "Tạo lúc 10:38 28/11")]


def test_reason_times_use_the_given_time_zone():
    # 17:30 UTC ngày 28 là 00:30 ngày 29 giờ Việt Nam: cùng ngày với `now`.
    created = datetime(2026, 11, 28, 17, 30, tzinfo=UTC)

    assert run(item(1, created=created)) == [(1, Priority.OTHER, "Tạo lúc 00:30")]


def test_empty_queue():
    assert run() == []


def test_duplicate_ids_are_a_programming_error():
    with pytest.raises(ValueError, match="hai lần"):
        run(item(1), item(1))


# ---------------------------------------------------------------------------
# Đảo chuyển.
# ---------------------------------------------------------------------------


def test_reshuffle_goes_right_before_the_order_it_serves():
    load = item(1, OrderKind.LOAD, created=vn(29, 9), cut_off=NOW + timedelta(hours=2))
    transfer = item(2, created=vn(29, 7))
    reshuffle = item(3, OrderKind.RESHUFFLE, created=vn(29, 9, 5), serves=1)

    assert run(transfer, load, reshuffle) == [
        (3, Priority.CUTOFF, "Đảo chuyển cho lệnh L-0001"),
        (1, Priority.CUTOFF, "Cut-off còn 2 giờ"),
        (2, Priority.OTHER, "Tạo lúc 07:00"),
    ]


def test_reshuffle_chain_farthest_first():
    pickup = item(1, OrderKind.YARD_OUT, gated_in=vn(29, 9))
    lower = item(2, OrderKind.RESHUFFLE, serves=1)
    upper = item(3, OrderKind.RESHUFFLE, serves=2)
    other = item(4, OrderKind.DISCHARGE)

    assert run(other, upper, pickup, lower) == [
        (3, Priority.GATE, "Đảo chuyển cho lệnh L-0002"),
        (2, Priority.GATE, "Đảo chuyển cho lệnh L-0001"),
        (1, Priority.GATE, "Xe đã gate-in 09:00"),
        (4, Priority.DISCHARGE, "Lệnh dỡ tàu"),
    ]


def test_two_reshuffles_for_one_order_by_created_then_id():
    target = item(1, OrderKind.DISCHARGE)
    second = item(2, OrderKind.RESHUFFLE, created=vn(29, 9, 1), serves=1)
    first = item(3, OrderKind.RESHUFFLE, created=vn(29, 9), serves=1)

    assert ids(second, target, first) == [3, 2, 1]


def test_reshuffle_whose_order_is_missing_ranks_on_its_own():
    reshuffle = item(1, OrderKind.RESHUFFLE, created=vn(29, 8), serves=99)
    transfer = item(2, created=vn(29, 7))

    assert run(reshuffle, transfer) == [
        (2, Priority.OTHER, "Tạo lúc 07:00"),
        (1, Priority.OTHER, "Tạo lúc 08:00"),
    ]


def test_only_reshuffles_follow_serves():
    target = item(1, OrderKind.DISCHARGE)
    transfer = item(2, created=vn(29, 7), serves=1)

    assert ids(transfer, target) == [1, 2]


def test_reshuffle_cycle_does_not_loop():
    first = item(1, OrderKind.RESHUFFLE, serves=2)
    second = item(2, OrderKind.RESHUFFLE, serves=1)

    assert sorted(ids(first, second)) == [1, 2]


# ---------------------------------------------------------------------------
# Tách phút sang giờ.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("seconds", "text"),
    [
        (0, "dưới 1 phút"),
        (59, "dưới 1 phút"),
        (60, "1 phút"),
        (59 * 60 + 59, "59 phút"),
        (60 * 60, "1 giờ"),
        (61 * 60, "1 giờ 1 phút"),
        (65 * 60 + 30, "1 giờ 5 phút"),
        (4 * 3600 + 20 * 60, "4 giờ 20 phút"),
        (26 * 3600, "26 giờ"),
    ],
)
def test_duration_text(seconds, text):
    assert duration_text(seconds) == text


# ---------------------------------------------------------------------------
# Nhãn loại và câu tóm tắt lý do.
# ---------------------------------------------------------------------------


def test_every_kind_has_a_label():
    assert set(KIND_LABELS) == set(OrderKind)
    assert OrderKind.TRANSFER.label == "Dời container"


def test_hc_reason_uses_its_message():
    reason = Reason(code=ReasonCode.HC_2, params={"message": "Ô phía dưới đã trống."})

    assert issue_text(None, [reason]) == "Ô phía dưới đã trống."


def test_hc_reason_without_message():
    assert reason_text(Reason(code=ReasonCode.HC_5)) == "Vi phạm HC-5"


def test_no_feasible_slot_reason():
    assert reason_text(Reason(code=ReasonCode.NO_FEASIBLE_SLOT)) == (
        "Không còn ô hợp lệ cho container"
    )


def test_held_reason_joins_held_reasons():
    reason = Reason(
        code=ReasonCode.HELD,
        params={
            "held_reasons": [
                {"code": "NOT_CLEARED", "message": "Chưa đủ điều kiện qua khu vực."},
                {"code": "VGM_MISSING", "message": "Chưa có VGM."},
            ],
        },
    )

    assert reason_text(reason) == "Chưa đủ điều kiện qua khu vực. Chưa có VGM."


def test_held_reason_falls_back():
    assert reason_text(Reason(code=ReasonCode.HELD, params={"message": "Thử"})) == "Thử"
    assert reason_text(Reason(code=ReasonCode.HELD)) == "Container chưa đủ điều kiện"


def test_buried_and_cascade():
    buried = Reason(code=ReasonCode.BURIED, params={"above": ["F5-31-2-2"]})

    assert issue_text(buried, []) == "Container đang bị đè."
    assert issue_text(None, [cascade(7, "L-0931")]) == "Chờ lệnh L-0931."
    assert reason_text(Reason(code=ReasonCode.CASCADE, root=7)) == "Chờ lệnh khác"


def test_no_reason_is_no_issue():
    assert issue_text(None, []) is None


def test_several_reasons_are_joined_as_sentences():
    reasons = [
        Reason(code=ReasonCode.HC_2, params={"message": "Ô phía dưới đã trống."}),
        cascade(7, "L-0931"),
        cascade(8, "L-0931"),
    ]

    assert issue_text(None, reasons) == "Ô phía dưới đã trống. Chờ lệnh L-0931."


def test_a_sentence_with_and_without_a_period_is_one_sentence():
    with_period = Reason(code=ReasonCode.HC_5, params={"message": "Sai khu."})
    without = Reason(code=ReasonCode.HC_6, params={"message": "Sai khu"})

    assert issue_text(with_period, [without]) == "Sai khu."
    assert issue_text(None, [without]) == "Sai khu."


def test_reason_sentences_split_held_reasons_one_sentence_each():
    """Story 6.5 phần A (D7): mục `HELD` tách thành từng câu của `held_reasons`, các
    lý do khác một câu mỗi mục; câu trùng bị bỏ, rỗng khi không có lý do."""
    held = Reason(
        code=ReasonCode.HELD,
        params={
            "held_reasons": [
                {"code": "NOT_CLEARED", "message": "Chưa thông quan"},
                {"code": "VGM_MISSING", "message": "Thiếu VGM."},
            ],
        },
    )

    assert reason_sentences(held, [cascade(7, "L-0931")]) == [
        "Chưa thông quan.",
        "Thiếu VGM.",
        "Chờ lệnh L-0931.",
    ]
    assert reason_sentences(None, [cascade(7, "L-0931"), cascade(7, "L-0931")]) == [
        "Chờ lệnh L-0931.",
    ]
    assert reason_sentences(None, []) == []
    bare = Reason(code=ReasonCode.HELD, params={"message": "Bị giữ"})
    assert reason_sentences(bare, []) == ["Bị giữ."]


def test_reason_sentences_accept_a_str_code():
    held = Reason(
        code="HELD",
        params={"held_reasons": [{"code": "NOT_IN_YARD", "message": "Chưa vào bãi."}]},
    )
    assert reason_sentences(held, []) == ["Chưa vào bãi."]
