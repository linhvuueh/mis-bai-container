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
from mis.operations.rules.work_order import ReassignMode
from mis.operations.rules.work_order import reassign_error
from mis.operations.rules.work_order import reassign_mode
from mis.operations.rules.work_order import restarted_state
from mis.operations.rules.work_order import retarget_error
from mis.operations.rules.work_order import started_outside_rtg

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


# (trạng thái, suspended_from) của lệnh đã bắt đầu.
STARTED = [
    (OrderStatus.IN_PROGRESS, None),
    (OrderStatus.SUSPENDED, OrderStatus.IN_PROGRESS),
]
NOT_STARTED = [
    (OrderStatus.PLANNING, None),
    (OrderStatus.PENDING_APPROVAL, None),
    (OrderStatus.RELEASED, None),
    (OrderStatus.SUSPENDED, OrderStatus.RELEASED),
]
ENDED = [(OrderStatus.DONE, None), (OrderStatus.CANCELLED, None)]


@pytest.mark.parametrize("state", STARTED + NOT_STARTED + ENDED, ids=str)
@pytest.mark.parametrize("kind", list(OrderKind), ids=str)
def test_started_outside_rtg_needs_all_three_conditions(kind, state):
    def outside(block: str | None, rtg_blocks: tuple[str, ...] | None) -> bool:
        return started_outside_rtg(
            *state,
            kind=kind,
            target_block=block,
            rtg_blocks=rtg_blocks,
        )

    expected = state in STARTED and kind in {OrderKind.DISCHARGE, OrderKind.YARD_IN}
    assert outside("F4", ("F5",)) is expected
    assert outside("F4", ()) is expected
    assert outside("F5", ("F5", "F6")) is False
    assert outside(None, ("F5",)) is False
    assert outside("F4", None) is False


@pytest.mark.parametrize("outside_rtg", [False, True])
@pytest.mark.parametrize("state", STARTED + NOT_STARTED + ENDED, ids=str)
def test_reassign_mode_matches_reassign_error(state, outside_rtg):
    if state in NOT_STARTED:
        expected = ReassignMode.ALLOWED
    elif state in STARTED and outside_rtg:
        expected = ReassignMode.RESTART
    else:
        expected = ReassignMode.LOCKED

    assert reassign_mode(*state, outside_rtg=outside_rtg) is expected
    error = reassign_error(*state, outside_rtg=outside_rtg)
    assert (error is not None) is (expected is ReassignMode.LOCKED)


def test_restarted_state_goes_back_to_released():
    running, paused = (restarted_state(*state) for state in STARTED)

    assert (running.status, running.suspended_from) == (OrderStatus.RELEASED, None)
    assert (paused.status, paused.suspended_from) == (
        OrderStatus.SUSPENDED,
        OrderStatus.RELEASED,
    )
    for state in NOT_STARTED + ENDED:
        with pytest.raises(ValueError, match="chưa bắt đầu hoặc đã kết thúc"):
            restarted_state(*state)
