"""Máy trạng thái của lệnh (`operations/rules/work_order.py`, story 4.2 phần A):
Python thuần, không CSDL. Phủ mọi cặp (trạng thái, trạng thái)."""

from __future__ import annotations

import itertools

import pytest

from mis.operations.rules.work_order import ACTIVE
from mis.operations.rules.work_order import HOLDS_TARGET
from mis.operations.rules.work_order import LEAVING_KINDS
from mis.operations.rules.work_order import STATUS_LABELS
from mis.operations.rules.work_order import OrderKind
from mis.operations.rules.work_order import OrderStatus
from mis.operations.rules.work_order import suspended_from_after
from mis.operations.rules.work_order import transition_error

PLANNING = OrderStatus.PLANNING
PENDING = OrderStatus.PENDING_APPROVAL
RELEASED = OrderStatus.RELEASED
IN_PROGRESS = OrderStatus.IN_PROGRESS
SUSPENDED = OrderStatus.SUSPENDED
DONE = OrderStatus.DONE
CANCELLED = OrderStatus.CANCELLED

# Bảng WorkOrder của spine, đường thường. `SUSPENDED` xét riêng theo `suspended_from`.
ALLOWED = {
    (PLANNING, PENDING),
    (PLANNING, RELEASED),
    (PLANNING, CANCELLED),
    (PENDING, RELEASED),
    (PENDING, CANCELLED),
    (RELEASED, IN_PROGRESS),
    (RELEASED, SUSPENDED),
    (RELEASED, CANCELLED),
    (IN_PROGRESS, DONE),
    (IN_PROGRESS, SUSPENDED),
    (IN_PROGRESS, CANCELLED),
    (SUSPENDED, CANCELLED),
}
UNDO_ONLY = {(IN_PROGRESS, RELEASED), (DONE, IN_PROGRESS)}

NOT_SUSPENDED = [status for status in OrderStatus if status is not SUSPENDED]


@pytest.mark.parametrize(
    ("current", "target"),
    list(itertools.product(NOT_SUSPENDED, OrderStatus)),
    ids=str,
)
def test_every_pair_from_a_non_suspended_status(current, target):
    error = transition_error(current, target)

    if (current, target) in ALLOWED:
        assert error is None
    else:
        assert error is not None
        assert current.label in error
        assert target.label in error
        if (current, target) in UNDO_ONLY:
            assert "hoàn tác" in error


@pytest.mark.parametrize("source", [RELEASED, IN_PROGRESS], ids=str)
@pytest.mark.parametrize("target", list(OrderStatus), ids=str)
def test_every_pair_from_suspended(source, target):
    error = transition_error(SUSPENDED, target, suspended_from=source)

    if target in {source, CANCELLED}:
        assert error is None
    else:
        assert error is not None
        assert SUSPENDED.label in error
        assert target.label in error


def test_suspended_without_a_source_only_cancels():
    assert transition_error(SUSPENDED, CANCELLED) is None
    assert transition_error(SUSPENDED, RELEASED) is not None
    assert transition_error(SUSPENDED, IN_PROGRESS) is not None


def test_messages_name_both_statuses_in_vietnamese():
    assert (
        transition_error(DONE, CANCELLED)
        == "Lệnh đang ở trạng thái Hoàn thành, không chuyển sang Đã hủy được."
    )
    assert transition_error(IN_PROGRESS, RELEASED) == (
        "Lệnh đang ở trạng thái Đang làm; chuyển về Đã phát hành chỉ làm được bằng "
        "hoàn tác."
    )
    assert transition_error(SUSPENDED, IN_PROGRESS, suspended_from=RELEASED) == (
        "Lệnh đang ở trạng thái Tạm dừng (tạm dừng khi Đã phát hành), chỉ tiếp tục về "
        "Đã phát hành, không chuyển sang Đang làm được."
    )


def test_sets():
    assert HOLDS_TARGET == {PENDING, RELEASED, IN_PROGRESS, SUSPENDED}
    assert ACTIVE == set(OrderStatus) - {DONE, CANCELLED}
    assert LEAVING_KINDS == {
        OrderKind.TRANSFER,
        OrderKind.LOAD,
        OrderKind.YARD_OUT,
        OrderKind.RESHUFFLE,
    }
    assert set(STATUS_LABELS) == set(OrderStatus)


def test_suspended_from_follows_the_transition():
    assert suspended_from_after(RELEASED, SUSPENDED, None) is RELEASED
    assert suspended_from_after(IN_PROGRESS, SUSPENDED, None) is IN_PROGRESS
    assert suspended_from_after(SUSPENDED, RELEASED, RELEASED) is None
    assert suspended_from_after(SUSPENDED, CANCELLED, IN_PROGRESS) is None
    assert suspended_from_after(RELEASED, IN_PROGRESS, None) is None
