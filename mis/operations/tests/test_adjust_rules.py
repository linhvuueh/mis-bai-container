"""Luật thuần của story 4.8 phần A (`operations/rules/work_order.py`): "Sửa ô đích"
(thay luật "Chọn ô mới" của 4.7), "Chuyển RTG", trạng thái ghi `target_change`. Không
CSDL."""

from __future__ import annotations

import pytest

from mis.operations.rules.work_order import NEEDS_TARGET
from mis.operations.rules.work_order import RECORDS_TARGET_CHANGE
from mis.operations.rules.work_order import TERMINAL
from mis.operations.rules.work_order import OrderKind
from mis.operations.rules.work_order import OrderStatus
from mis.operations.rules.work_order import reassign_error
from mis.operations.rules.work_order import retarget_error

TRANSFER = OrderKind.TRANSFER


@pytest.mark.parametrize("status", list(OrderStatus), ids=str)
def test_retarget_is_open_to_every_status_but_done_and_cancelled(status):
    error = retarget_error(status, kind=TRANSFER)

    if status in TERMINAL:
        assert error == (
            f"Lệnh đang ở trạng thái {status.label}; không sửa ô đích được."
        )
    else:
        assert error is None


@pytest.mark.parametrize("kind", list(OrderKind), ids=str)
def test_retarget_needs_a_kind_with_a_target_in_the_yard(kind):
    error = retarget_error(OrderStatus.SUSPENDED, kind=kind)

    if kind in NEEDS_TARGET:
        assert error is None
    else:
        assert error == (
            f"Lệnh {kind.label} không có ô đích trong bãi; không sửa ô đích được."
        )


@pytest.mark.parametrize("status", list(OrderStatus), ids=str)
def test_reassign_refuses_in_progress_and_ended_orders(status):
    error = reassign_error(status)

    if status in {OrderStatus.IN_PROGRESS, OrderStatus.DONE, OrderStatus.CANCELLED}:
        assert error == (
            f"Lệnh đang ở trạng thái {status.label}; không chuyển RTG được."
        )
    else:
        assert error is None


def test_target_change_is_recorded_for_orders_on_the_cabin():
    assert (
        frozenset(
            {OrderStatus.RELEASED, OrderStatus.IN_PROGRESS, OrderStatus.SUSPENDED},
        )
        == RECORDS_TARGET_CHANGE
    )


def test_reassign_refuses_an_order_suspended_while_in_progress():
    suspended = OrderStatus.SUSPENDED

    assert reassign_error(suspended, OrderStatus.IN_PROGRESS) == (
        "Lệnh tạm dừng khi đang làm (container có thể đang trên RTG); không chuyển "
        "RTG được."
    )
    assert reassign_error(suspended, OrderStatus.RELEASED) is None
    assert reassign_error(suspended) is None
