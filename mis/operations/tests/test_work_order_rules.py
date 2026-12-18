"""Máy trạng thái của lệnh (`operations/rules/work_order.py`, story 4.2 phần A):
Python thuần, không CSDL. Phủ mọi cặp (trạng thái, trạng thái). Phần B: bộ lý do,
trạng thái sau khi tập lý do đổi, đường chuyển trực tiếp, chọn RTG."""

from __future__ import annotations

import itertools
from datetime import UTC
from datetime import datetime
from datetime import timedelta

import pytest

from mis.catalog.rules.equipment import EquipmentStatus
from mis.operations.rules import work_order as work_order_rules
from mis.operations.rules.work_order import ACTIVE
from mis.operations.rules.work_order import HOLDS_TARGET
from mis.operations.rules.work_order import LEAVING_KINDS
from mis.operations.rules.work_order import STATUS_LABELS
from mis.operations.rules.work_order import CascadeEffect
from mis.operations.rules.work_order import OrderKind
from mis.operations.rules.work_order import OrderStatus
from mis.operations.rules.work_order import Reason
from mis.operations.rules.work_order import ReasonCode
from mis.operations.rules.work_order import RtgEvent
from mis.operations.rules.work_order import RtgRecompute
from mis.operations.rules.work_order import SuspensionState
from mis.operations.rules.work_order import UndoDependent
from mis.operations.rules.work_order import UndoOriginal
from mis.operations.rules.work_order import add_reason
from mis.operations.rules.work_order import blocked_from_json
from mis.operations.rules.work_order import blocked_to_json
from mis.operations.rules.work_order import cascade
from mis.operations.rules.work_order import cascade_effect
from mis.operations.rules.work_order import complete_error
from mis.operations.rules.work_order import complete_kind_error
from mis.operations.rules.work_order import direct_transition_error
from mis.operations.rules.work_order import hc_reason_code
from mis.operations.rules.work_order import needs_rtg_recompute
from mis.operations.rules.work_order import not_started
from mis.operations.rules.work_order import pick_rtg
from mis.operations.rules.work_order import plan_cancellable
from mis.operations.rules.work_order import reasons_from_json
from mis.operations.rules.work_order import reasons_to_json
from mis.operations.rules.work_order import release_error
from mis.operations.rules.work_order import released_not_started
from mis.operations.rules.work_order import remove_reason
from mis.operations.rules.work_order import start_error
from mis.operations.rules.work_order import state_after
from mis.operations.rules.work_order import suspended_from_after
from mis.operations.rules.work_order import transition_error
from mis.operations.rules.work_order import undo_error
from mis.operations.rules.work_order import work_block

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
    assert {PENDING, RELEASED, IN_PROGRESS, SUSPENDED} == HOLDS_TARGET
    assert set(OrderStatus) - {DONE, CANCELLED} == ACTIVE
    assert {
        OrderKind.TRANSFER,
        OrderKind.LOAD,
        OrderKind.YARD_OUT,
        OrderKind.RESHUFFLE,
    } == LEAVING_KINDS
    assert set(STATUS_LABELS) == set(OrderStatus)


def test_suspended_from_follows_the_transition():
    assert suspended_from_after(RELEASED, SUSPENDED, None) is RELEASED
    assert suspended_from_after(IN_PROGRESS, SUSPENDED, None) is IN_PROGRESS
    assert suspended_from_after(SUSPENDED, RELEASED, RELEASED) is None
    assert suspended_from_after(SUSPENDED, CANCELLED, IN_PROGRESS) is None
    assert suspended_from_after(RELEASED, IN_PROGRESS, None) is None


# ---------------------------------------------------------------------------
# Phần B: bộ lý do, trạng thái sau, chuyển trực tiếp, chọn RTG.
# ---------------------------------------------------------------------------


def test_reason_codes():
    assert {code.value for code in ReasonCode} == {
        "HELD",
        "BURIED",
        "CASCADE",
        *(f"HC_{number}" for number in range(1, 9)),
        # Sự cố cabin (story 4.7).
        "INCIDENT_SLOT_TAKEN",
        "INCIDENT_WRONG_POSITION",
        "INCIDENT_OTHER",
        # MIS tự hủy lệnh cổng (story 5.4 phần A).
        "NO_FEASIBLE_SLOT",
    }
    assert hc_reason_code("HC-5") is ReasonCode.HC_5


def test_reason_json_round_trip():
    reason = Reason(code=ReasonCode.HC_2, params={"message": "x"}, root=7)

    data = reason.to_json()

    assert data == {"code": "HC_2", "params": {"message": "x"}, "root": 7}
    assert Reason.from_json(data) == reason
    assert reasons_from_json([data, data]) == (reason,)
    assert reasons_to_json([reason]) == [data]
    assert blocked_from_json({}) is None
    assert blocked_from_json(data) == reason
    assert blocked_to_json(None) == {}
    assert cascade(3, "L-000003") == Reason(
        code=ReasonCode.CASCADE,
        params={"root_code": "L-000003"},
        root=3,
    )


def test_add_and_remove_keep_one_entry_per_code_and_root():
    held = Reason(code=ReasonCode.HELD, root=1)
    hc5 = Reason(code=ReasonCode.HC_5, root=1)
    other_root = Reason(code=ReasonCode.CASCADE, root=2)

    reasons = add_reason(add_reason((), held), hc5)
    assert reasons == (held, hc5)
    # Cùng (code, root), khác tham số: không thêm.
    same_key = Reason(code=ReasonCode.HELD, params={"a": 1}, root=1)
    assert add_reason(reasons, same_key) == reasons
    reasons = add_reason(reasons, other_root)
    assert remove_reason(reasons, ReasonCode.CASCADE, 2) == (held, hc5)
    assert remove_reason(reasons, ReasonCode.CASCADE, 9) == reasons
    assert remove_reason(reasons, ReasonCode.HELD, 1) == (hc5, other_root)


def test_state_after_suspends_and_returns_to_where_it_came_from():
    held = (Reason(code=ReasonCode.HELD, root=1),)

    assert state_after(RELEASED, None, held) == SuspensionState(SUSPENDED, RELEASED)
    assert state_after(IN_PROGRESS, None, held) == SuspensionState(
        SUSPENDED,
        IN_PROGRESS,
    )
    assert state_after(SUSPENDED, IN_PROGRESS, held) == SuspensionState(
        SUSPENDED,
        IN_PROGRESS,
    )
    assert state_after(SUSPENDED, IN_PROGRESS, ()) == SuspensionState(IN_PROGRESS, None)
    assert state_after(SUSPENDED, RELEASED, ()) == SuspensionState(RELEASED, None)
    assert state_after(RELEASED, None, ()) == SuspensionState(RELEASED, None)
    for status in (PLANNING, PENDING, DONE, CANCELLED):
        with pytest.raises(ValueError, match="không nhận lý do"):
            state_after(status, None, held)
    with pytest.raises(ValueError, match="suspended_from"):
        state_after(SUSPENDED, None, ())


def test_cascade_effect_by_status():
    assert {status: cascade_effect(status) for status in OrderStatus} == {
        PLANNING: CascadeEffect.BLOCK,
        PENDING: CascadeEffect.BLOCK,
        RELEASED: CascadeEffect.SUSPEND,
        IN_PROGRESS: CascadeEffect.SUSPEND,
        SUSPENDED: CascadeEffect.SUSPEND,
        DONE: CascadeEffect.NONE,
        CANCELLED: CascadeEffect.NONE,
    }


@pytest.mark.parametrize(
    ("current", "target"),
    list(itertools.product(NOT_SUSPENDED, OrderStatus)),
    ids=str,
)
def test_direct_transition_refuses_suspended_released_in_progress_and_done(
    current,
    target,
):
    error = direct_transition_error(current, target)

    if (current, target) in ALLOWED and target not in {
        SUSPENDED,
        RELEASED,
        IN_PROGRESS,
        DONE,
    }:
        assert error is None
    else:
        assert error is not None
        assert current.label in error
        assert target.label in error
    if (current, target) in {(RELEASED, SUSPENDED), (IN_PROGRESS, SUSPENDED)}:
        assert "Tạm dừng chỉ qua" in error
    if (current, target) in {(PLANNING, RELEASED), (PENDING, RELEASED)}:
        assert "chỉ qua phát hành" in error
    # Story 4.5: vào IN_PROGRESS / DONE chỉ qua lõi bắt đầu / hoàn thành của cabin.
    if (current, target) in {(RELEASED, IN_PROGRESS), (IN_PROGRESS, DONE)}:
        assert error == (
            f"Lệnh đang ở trạng thái {current.label}; chuyển sang {target.label} chỉ "
            "qua nút Bắt đầu hoặc Hoàn thành ở cabin."
        )


def test_start_only_from_released():
    assert start_error(RELEASED) is None
    for status in set(OrderStatus) - {RELEASED}:
        assert start_error(status) == (
            f"Lệnh đang ở trạng thái {status.label}, không chuyển sang Đang làm được."
        )


def test_complete_only_from_in_progress():
    assert complete_error(IN_PROGRESS) is None
    for status in set(OrderStatus) - {IN_PROGRESS}:
        assert complete_error(status) == (
            f"Lệnh đang ở trạng thái {status.label}, không chuyển sang Hoàn thành được."
        )


@pytest.mark.parametrize("kind", list(OrderKind), ids=str)
def test_every_kind_completes_at_the_cabin(kind):
    """Story 6.5 phần A: thêm Xếp tàu, nay mọi loại lệnh hoàn thành được ở cabin."""
    assert complete_kind_error(kind) is None


def test_a_kind_outside_completable_kinds_gets_the_unsupported_message(monkeypatch):
    """Câu 409 giữ cho loại lệnh thêm sau này (thử bằng cách bỏ Xếp tàu khỏi tập)."""
    monkeypatch.setattr(
        work_order_rules,
        "COMPLETABLE_KINDS",
        work_order_rules.COMPLETABLE_KINDS - {OrderKind.LOAD},
    )

    assert complete_kind_error(OrderKind.LOAD) == (
        "Lệnh Xếp tàu chưa hoàn thành được ở cabin; hiện chỉ hỗ trợ lệnh Dỡ tàu, "
        "Hạ bãi, Lấy ra, Đảo chuyển và Dời container."
    )
    monkeypatch.setattr(
        work_order_rules,
        "COMPLETABLE_KINDS",
        frozenset({OrderKind.TRANSFER}),
    )
    assert complete_kind_error(OrderKind.LOAD) == (
        "Lệnh Xếp tàu chưa hoàn thành được ở cabin; hiện chỉ hỗ trợ lệnh Dời container."
    )


def test_direct_transition_out_of_suspended_only_cancels():
    assert (
        direct_transition_error(SUSPENDED, CANCELLED, suspended_from=RELEASED) is None
    )
    error = direct_transition_error(SUSPENDED, RELEASED, suspended_from=RELEASED)
    assert error is not None
    assert "Tạm dừng chỉ qua" in error


def test_release_only_from_unreleased():
    assert release_error(PLANNING) is None
    assert release_error(PENDING) is None
    for status in (RELEASED, IN_PROGRESS, SUSPENDED, DONE, CANCELLED):
        assert release_error(status) == (
            f"Lệnh đang ở trạng thái {status.label}, không chuyển sang Đã phát hành "
            "được."
        )


ACTIVE_RTG = EquipmentStatus.ACTIVE
MAINTENANCE = EquipmentStatus.MAINTENANCE


@pytest.mark.parametrize(
    ("kind", "block"),
    [
        (OrderKind.LOAD, "SRC"),
        (OrderKind.YARD_OUT, "SRC"),
        (OrderKind.RESHUFFLE, "SRC"),
        (OrderKind.TRANSFER, "SRC"),
        (OrderKind.DISCHARGE, "DST"),
        (OrderKind.YARD_IN, "DST"),
    ],
    ids=str,
)
def test_work_block_and_pick_rtg_by_kind(kind, block):
    table = {"SRC": (7, ACTIVE_RTG), "DST": (8, ACTIVE_RTG)}

    assert work_block(kind, source="SRC", target="DST") == block
    picked = pick_rtg(
        kind,
        source="SRC",
        target="DST",
        block_rtgs=table,
        current=None,
        pinned=False,
    )
    assert picked == table[block][0]


def _pick_transfer(table, *, source="F5"):
    return pick_rtg(
        OrderKind.TRANSFER,
        source=source,
        target="F6",
        block_rtgs=table,
        current=3,
        pinned=False,
    )


def test_pick_rtg_without_an_active_rtg_is_none():
    assert _pick_transfer({"F5": (7, MAINTENANCE)}) is None
    assert _pick_transfer({"F5": (None, None)}) is None
    assert _pick_transfer({}) is None
    assert _pick_transfer({"F5": (7, ACTIVE_RTG)}, source=None) is None


def test_pinned_rtg_is_kept():
    picked = pick_rtg(
        OrderKind.TRANSFER,
        source="F5",
        target="F6",
        block_rtgs={"F5": (7, MAINTENANCE)},
        current=3,
        pinned=True,
    )
    assert picked == 3


# ---------------------------------------------------------------------------
# Tính lại RTG (story 4.10).
# ---------------------------------------------------------------------------

# (trạng thái, suspended_from, chưa bắt đầu, đã phát hành và chưa bắt đầu)
RECOMPUTE_STATES = [
    (PLANNING, None, True, False),
    (PENDING, None, True, False),
    (RELEASED, None, True, True),
    (IN_PROGRESS, None, False, False),
    (SUSPENDED, RELEASED, True, True),
    (SUSPENDED, IN_PROGRESS, False, False),
    (DONE, None, False, False),
    (CANCELLED, None, False, False),
]
RECOMPUTE_IDS = [f"{state[0]}-{state[1]}" for state in RECOMPUTE_STATES]
ON_MAINTENANCE = RtgRecompute(event=RtgEvent.MAINTENANCE, rtg_id=7)
BACK_ACTIVE = RtgRecompute(event=RtgEvent.ACTIVE, rtg_id=7, blocks=frozenset({5}))
BLOCKS_MOVED = RtgRecompute(event=RtgEvent.BLOCKS, blocks=frozenset({5}))


def _needs(  # noqa: PLR0913 (dữ kiện của một lệnh, gọi bằng tên)
    scope,
    status=RELEASED,
    suspended_from=None,
    *,
    rtg_id=None,
    pinned=False,
    work_block=5,
):
    return needs_rtg_recompute(
        scope,
        status=status,
        suspended_from=suspended_from,
        rtg_id=rtg_id,
        pinned=pinned,
        work_block=work_block,
    )


@pytest.mark.parametrize("state", RECOMPUTE_STATES, ids=RECOMPUTE_IDS)
def test_not_started_and_released_not_started(state):
    status, suspended_from, unstarted, released = state
    assert not_started(status, suspended_from) is unstarted
    assert released_not_started(status, suspended_from) is released


@pytest.mark.parametrize("state", RECOMPUTE_STATES, ids=RECOMPUTE_IDS)
def test_plan_cancellable_follows_ad6(state):
    """Hủy kế hoạch (story 6.3, AD-6): lệnh chưa bắt đầu và chưa kết thúc bị hủy;
    `IN_PROGRESS`, tạm dừng khi đang làm và lệnh đã kết thúc giữ nguyên."""
    status, suspended_from, unstarted, _ = state
    assert plan_cancellable(status, suspended_from) is unstarted


@pytest.mark.parametrize("state", RECOMPUTE_STATES, ids=RECOMPUTE_IDS)
@pytest.mark.parametrize("pinned", [False, True], ids=["thuong", "gan-tay"])
def test_maintenance_takes_every_unstarted_order_of_the_rtg(state, pinned):
    """RTG bảo trì: mọi lệnh chưa bắt đầu của nó, kể cả gán tay và chưa phát hành;
    block làm việc không quan trọng."""
    status, suspended_from, unstarted, _ = state
    assert (
        _needs(
            ON_MAINTENANCE,
            status,
            suspended_from,
            rtg_id=7,
            pinned=pinned,
            work_block=None,
        )
        is unstarted
    )


@pytest.mark.parametrize("rtg_id", [None, 8], ids=["chua-co", "rtg-khac"])
def test_maintenance_skips_orders_of_other_rtgs(rtg_id):
    assert _needs(ON_MAINTENANCE, rtg_id=rtg_id) is False


@pytest.mark.parametrize("state", RECOMPUTE_STATES, ids=RECOMPUTE_IDS)
@pytest.mark.parametrize(
    ("scope", "rtg_id"),
    [(BACK_ACTIVE, None), (BLOCKS_MOVED, None), (BLOCKS_MOVED, 7)],
    ids=["hoat-dong", "doi-block-chua-co-rtg", "doi-block-co-rtg"],
)
def test_active_and_blocks_take_released_unstarted_orders_only(state, scope, rtg_id):
    """RTG về hoạt động, đổi block: chỉ lệnh đã phát hành, chưa bắt đầu (lệnh chưa
    phát hành chọn RTG lúc phát hành)."""
    status, suspended_from, _, released = state
    assert _needs(scope, status, suspended_from, rtg_id=rtg_id) is released


@pytest.mark.parametrize(
    "scope",
    [BACK_ACTIVE, BLOCKS_MOVED],
    ids=["hoat-dong", "doi-block"],
)
def test_active_and_blocks_skip_pinned_orders_and_other_blocks(scope):
    assert _needs(scope, pinned=True) is False
    assert _needs(scope, work_block=6) is False
    assert _needs(scope, work_block=None) is False


def test_back_to_active_only_takes_orders_without_rtg():
    assert _needs(BACK_ACTIVE, rtg_id=None) is True
    assert _needs(BACK_ACTIVE, rtg_id=8) is False
    assert _needs(BACK_ACTIVE, rtg_id=7) is False


def test_is_held_unreleased_blocked_or_suspended_with_a_held_reason():
    """Story 6.5 phần B: một luật "Bị giữ" cho D5 (`held`) và D7 (`load_order.held`)."""
    held = Reason(code=ReasonCode.HELD, params={"held_reasons": []}, root=1)
    hc = Reason(code=ReasonCode.HC_2, params={"message": "x"}, root=1)
    is_held = work_order_rules.is_held
    assert is_held(OrderStatus.PENDING_APPROVAL, held, ())
    assert is_held(OrderStatus.PLANNING, held, ())
    assert not is_held(OrderStatus.PENDING_APPROVAL, hc, ())
    assert not is_held(OrderStatus.PENDING_APPROVAL, None, ())
    assert is_held(OrderStatus.SUSPENDED, None, (hc, held))
    assert not is_held(OrderStatus.SUSPENDED, None, (hc,))
    # Đã phát hành, chưa tạm dừng: không bị giữ (kể cả `blocked_reason` cũ còn sót).
    assert not is_held(OrderStatus.RELEASED, held, ())
    assert not is_held(OrderStatus.IN_PROGRESS, None, (held,))


def test_cancel_error_refuses_only_a_gated_in_gate_order_not_finished():
    """Retro Epic 5 A2: chỉ lệnh `GATE` chưa kết thúc mà xe đã vào cổng bị từ chối."""
    refuse = work_order_rules.cancel_error
    gate = work_order_rules.OrderOrigin.GATE
    assert refuse(OrderStatus.RELEASED, origin=gate, gated_in=True) == (
        work_order_rules.CANCEL_GATED_IN
    )
    assert refuse(OrderStatus.SUSPENDED, origin=gate, gated_in=True) is not None
    assert refuse(OrderStatus.RELEASED, origin=gate, gated_in=False) is None
    for status in (OrderStatus.DONE, OrderStatus.CANCELLED):
        assert refuse(status, origin=gate, gated_in=True) is None
    for origin in work_order_rules.OrderOrigin:
        if origin is not gate:
            assert refuse(OrderStatus.RELEASED, origin=origin, gated_in=True) is None


# ---------------------------------------------------------------------------
# Hoàn tác "Hoàn thành" ở cabin (story 4.11 phần A).
# ---------------------------------------------------------------------------

UNDO_AT = datetime(2026, 11, 29, 3, 0, tzinfo=UTC)
WINDOW = 300
COMPLETER = 7


@pytest.mark.parametrize(
    ("current", "target"),
    list(itertools.product(OrderStatus, OrderStatus)),
    ids=str,
)
def test_undo_path_opens_exactly_the_undo_only_pairs(current, target):
    error = transition_error(current, target, undo=True)

    if (current, target) in UNDO_ONLY:
        assert error is None
    else:
        assert error is not None
        assert current.label in error
        assert target.label in error


def test_normal_path_still_refuses_done_to_in_progress():
    assert transition_error(DONE, IN_PROGRESS) is not None
    assert transition_error(DONE, IN_PROGRESS, undo=True) is None


def test_undoable_kinds_are_the_move_kinds():
    assert {OrderKind.TRANSFER, OrderKind.RESHUFFLE} == work_order_rules.UNDOABLE_KINDS


def _undo(**changes) -> str | None:
    values = {
        "current": DONE,
        "kind": OrderKind.TRANSFER,
        "original": UndoOriginal(
            actor_id=COMPLETER,
            occurred_at=UNDO_AT - timedelta(seconds=10),
            reversed=False,
        ),
        "actor_id": COMPLETER,
        "now": UNDO_AT,
        "window_seconds": WINDOW,
        "dependents": (),
    }
    values.update(changes)
    current, kind = values.pop("current"), values.pop("kind")
    return undo_error(current, kind, **values)


def test_undo_passes_for_the_completer_inside_the_window():
    assert _undo() is None
    assert _undo(kind=OrderKind.RESHUFFLE) is None


@pytest.mark.parametrize("current", [s for s in OrderStatus if s is not DONE], ids=str)
def test_undo_needs_a_done_order(current):
    assert _undo(current=current) == (
        f"Lệnh đang ở trạng thái {current.label}; chỉ hoàn tác được lệnh vừa Hoàn "
        "thành."
    )


@pytest.mark.parametrize(
    "kind",
    [OrderKind.YARD_IN, OrderKind.YARD_OUT, OrderKind.DISCHARGE, OrderKind.LOAD],
    ids=str,
)
def test_place_and_remove_kinds_are_not_undone(kind):
    assert _undo(kind=kind) == "Loại lệnh này không hoàn tác được ở cabin."


def test_undo_needs_an_original_event_not_yet_reversed():
    assert _undo(original=None) == "Không tìm thấy lần Hoàn thành của lệnh để hoàn tác."
    reversed_original = UndoOriginal(
        actor_id=COMPLETER,
        occurred_at=UNDO_AT,
        reversed=True,
    )
    assert _undo(original=reversed_original) == "Lần Hoàn thành này đã được hoàn tác."


@pytest.mark.parametrize("actor_id", [COMPLETER + 1, None])
def test_only_the_completer_undoes(actor_id):
    assert _undo(actor_id=actor_id) == "Chỉ người đã hoàn thành lệnh mới hoàn tác được."


def test_window_edge_is_inclusive():
    edge = UndoOriginal(
        actor_id=COMPLETER,
        occurred_at=UNDO_AT - timedelta(seconds=WINDOW),
        reversed=False,
    )
    late = UndoOriginal(
        actor_id=COMPLETER,
        occurred_at=UNDO_AT - timedelta(seconds=WINDOW, microseconds=1),
        reversed=False,
    )
    assert _undo(original=edge) is None
    assert _undo(original=late) == "Đã quá thời gian hoàn tác."


@pytest.mark.parametrize(
    ("status", "suspended_from", "refused"),
    [
        (IN_PROGRESS, None, True),
        (DONE, None, True),
        (SUSPENDED, IN_PROGRESS, True),
        (SUSPENDED, RELEASED, False),
        (RELEASED, None, False),
        (PLANNING, None, False),
        (CANCELLED, None, False),
    ],
)
def test_started_dependent_blocks_the_undo(status, suspended_from, refused):
    dependents = [
        UndoDependent(code="WO-000002", status=RELEASED, suspended_from=None),
        UndoDependent(code="WO-000009", status=status, suspended_from=suspended_from),
    ]
    error = _undo(dependents=dependents)
    if refused:
        assert error == "Lệnh WO-000009 chờ lệnh này đã bắt đầu; không hoàn tác được."
    else:
        assert error is None


def test_undo_checks_run_in_the_spec_order():
    late = UndoOriginal(actor_id=COMPLETER + 1, occurred_at=UNDO_AT, reversed=False)
    started_dependent = [
        UndoDependent(code="WO-000009", status=IN_PROGRESS, suspended_from=None),
    ]
    # Loại lệnh trước người gọi; người gọi trước cửa sổ; cửa sổ trước lệnh phụ thuộc.
    assert _undo(kind=OrderKind.LOAD, original=late) == (
        "Loại lệnh này không hoàn tác được ở cabin."
    )
    assert _undo(original=late, now=UNDO_AT + timedelta(hours=1)) == (
        "Chỉ người đã hoàn thành lệnh mới hoàn tác được."
    )
    assert _undo(
        now=UNDO_AT + timedelta(hours=1),
        dependents=started_dependent,
    ) == ("Đã quá thời gian hoàn tác.")


# ---------------------------------------------------------------------------
# Hoàn tác "Xác nhận gate-in" (story 5.11 phần A): điều kiện 5-6.
# ---------------------------------------------------------------------------


def _gate_undo(
    current: OrderStatus,
    suspended_from: OrderStatus | None = None,
    serving: tuple[UndoDependent, ...] = (),
) -> str | None:
    return work_order_rules.gate_undo_order_error(
        "LT-000009",
        current,
        suspended_from,
        serving=serving,
    )


@pytest.mark.parametrize(
    ("current", "suspended_from"),
    [
        (OrderStatus.RELEASED, None),
        (OrderStatus.PLANNING, None),
        (OrderStatus.SUSPENDED, OrderStatus.RELEASED),
    ],
    ids=str,
)
def test_gate_undo_accepts_a_gate_order_not_started(current, suspended_from):
    assert _gate_undo(current, suspended_from) is None


@pytest.mark.parametrize(
    ("current", "suspended_from"),
    [
        (OrderStatus.IN_PROGRESS, None),
        (OrderStatus.SUSPENDED, OrderStatus.IN_PROGRESS),
        (OrderStatus.DONE, None),
        (OrderStatus.CANCELLED, None),
    ],
    ids=str,
)
def test_gate_undo_refuses_a_gate_order_started_or_ended(current, suspended_from):
    assert _gate_undo(current, suspended_from) == (
        f"Lệnh LT-000009 đang ở trạng thái {current.label}; chỉ hoàn tác gate-in được "
        "khi lệnh cổng chưa bắt đầu."
    )


@pytest.mark.parametrize(
    ("status", "suspended_from", "refused"),
    [
        (OrderStatus.PLANNING, None, False),
        (OrderStatus.RELEASED, None, False),
        (OrderStatus.SUSPENDED, OrderStatus.RELEASED, False),
        (OrderStatus.CANCELLED, None, False),
        (OrderStatus.IN_PROGRESS, None, True),
        (OrderStatus.SUSPENDED, OrderStatus.IN_PROGRESS, True),
        (OrderStatus.DONE, None, True),
    ],
    ids=str,
)
def test_gate_undo_refuses_when_a_serving_reshuffle_started(
    status,
    suspended_from,
    refused,
):
    serving = (
        UndoDependent(
            code="LT-000010",
            status=OrderStatus.RELEASED,
            suspended_from=None,
        ),
        UndoDependent(code="LT-000011", status=status, suspended_from=suspended_from),
    )
    expected = (
        "Lệnh đảo LT-000011 phục vụ lệnh cổng đã bắt đầu; không hoàn tác gate-in được."
        if refused
        else None
    )
    assert _gate_undo(OrderStatus.PLANNING, serving=serving) == expected
