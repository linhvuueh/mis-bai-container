"""Luật thuần của story 4.7 phần A (`operations/rules/work_order.py`,
`operations/rules/queue.py`): mã lý do sự cố, ghi chú, mục "Cần xử lý" và hành động,
luật "Chọn ô mới", lệnh hiện tại của cabin. Không CSDL."""

from __future__ import annotations

import pytest

from mis.operations.rules.queue import NO_RTG_TEXT
from mis.operations.rules.queue import attention_text
from mis.operations.rules.queue import issue_text
from mis.operations.rules.queue import reason_text
from mis.operations.rules.work_order import ATTENTION_RANK
from mis.operations.rules.work_order import CHOOSE_SLOT_CODES
from mis.operations.rules.work_order import NOTE_MAX_LENGTH
from mis.operations.rules.work_order import NOTE_REQUIRED
from mis.operations.rules.work_order import OPEN_MAP_CODES
from mis.operations.rules.work_order import RETARGET_WRONG_REASON
from mis.operations.rules.work_order import AttentionAction
from mis.operations.rules.work_order import AttentionKind
from mis.operations.rules.work_order import IncidentKind
from mis.operations.rules.work_order import OrderKind
from mis.operations.rules.work_order import OrderStatus
from mis.operations.rules.work_order import Reason
from mis.operations.rules.work_order import ReasonCode
from mis.operations.rules.work_order import attention_of
from mis.operations.rules.work_order import cabin_current_index
from mis.operations.rules.work_order import cascade
from mis.operations.rules.work_order import choose_slot_reasons
from mis.operations.rules.work_order import clean_incident_note
from mis.operations.rules.work_order import incident_error
from mis.operations.rules.work_order import incident_kind_error
from mis.operations.rules.work_order import incident_reason
from mis.operations.rules.work_order import retarget_error
from mis.operations.rules.work_order import slots_error

TRANSFER = OrderKind.TRANSFER
# Loại lệnh đưa container ra khỏi bãi: không có ô đích trong bãi.
OUTBOUND = (OrderKind.LOAD, OrderKind.YARD_OUT)
RELEASED = OrderStatus.RELEASED
IN_PROGRESS = OrderStatus.IN_PROGRESS
SUSPENDED = OrderStatus.SUSPENDED
SLOT_TAKEN = Reason(code=ReasonCode.INCIDENT_SLOT_TAKEN, params={"note": ""}, root=1)
WRONG = Reason(code=ReasonCode.INCIDENT_WRONG_POSITION, params={"note": ""}, root=1)
HELD = Reason(code=ReasonCode.HELD, params={"message": "Chưa thông quan."}, root=1)
HC5 = Reason(code=ReasonCode.HC_5, params={"message": "Vi phạm HC-5: x."}, root=1)


# ---------------------------------------------------------------------------
# Sự cố: mã, ghi chú, câu.
# ---------------------------------------------------------------------------


def test_each_incident_kind_maps_to_its_reason_code_with_the_note():
    assert incident_reason(IncidentKind.SLOT_TAKEN, "") == Reason(
        code=ReasonCode.INCIDENT_SLOT_TAKEN,
        params={"note": ""},
    )
    assert incident_reason(IncidentKind.WRONG_POSITION, "x").code is (
        ReasonCode.INCIDENT_WRONG_POSITION
    )
    other = incident_reason(IncidentKind.OTHER, "Cẩu kẹt")
    assert other.code is ReasonCode.INCIDENT_OTHER
    assert other.params == {"note": "Cẩu kẹt"}
    assert other.root is None


def test_other_needs_a_note_and_every_kind_caps_its_length():
    assert clean_incident_note(IncidentKind.OTHER, None) == ("", [NOTE_REQUIRED])
    assert clean_incident_note(IncidentKind.OTHER, "   ") == ("", [NOTE_REQUIRED])
    assert clean_incident_note(IncidentKind.OTHER, " Cẩu kẹt ") == ("Cẩu kẹt", [])
    assert clean_incident_note(IncidentKind.SLOT_TAKEN, None) == ("", [])
    too_long = "x" * (NOTE_MAX_LENGTH + 1)
    for kind in IncidentKind:
        _, problems = clean_incident_note(kind, too_long)
        assert problems == ["Tối đa 500 ký tự."], kind
    assert clean_incident_note(IncidentKind.OTHER, "x" * NOTE_MAX_LENGTH)[1] == []
    assert clean_incident_note(IncidentKind.OTHER, "a\x00b")[1] == [
        "Có ký tự không hợp lệ.",
    ]


def test_incident_only_from_released_or_in_progress():
    assert incident_error(RELEASED) is None
    assert incident_error(IN_PROGRESS) is None
    for status in set(OrderStatus) - {RELEASED, IN_PROGRESS}:
        error = incident_error(status)
        assert error is not None, status
        assert "Tạm dừng" in error


def test_slot_taken_incident_only_for_kinds_with_a_yard_target():
    for kind in OrderKind:
        error = incident_kind_error(kind, IncidentKind.SLOT_TAKEN)
        if kind in OUTBOUND:
            assert error is not None, kind
            assert kind.label in error
        else:
            assert error is None, kind
    for kind in OUTBOUND:
        assert incident_kind_error(kind, IncidentKind.WRONG_POSITION) is None
        assert incident_kind_error(kind, IncidentKind.OTHER) is None


def test_incident_reason_texts():
    assert reason_text(SLOT_TAKEN) == "Ô đích đã có container"
    assert reason_text(WRONG) == "Container không đúng vị trí"
    other = Reason(code=ReasonCode.INCIDENT_OTHER, params={"note": "Cẩu kẹt"})
    assert reason_text(other) == "Khác: Cẩu kẹt"
    assert reason_text(Reason(code=ReasonCode.INCIDENT_OTHER)) == "Khác"
    assert issue_text(None, [SLOT_TAKEN, cascade(9, "L-0009")]) == (
        "Ô đích đã có container. Chờ lệnh L-0009."
    )


# ---------------------------------------------------------------------------
# "Cần xử lý".
# ---------------------------------------------------------------------------


def test_action_groups_cover_every_code_but_cascade_exactly_once():
    assert CHOOSE_SLOT_CODES.isdisjoint(OPEN_MAP_CODES)
    every_code_but_cascade = set(ReasonCode) - {ReasonCode.CASCADE}
    assert every_code_but_cascade == CHOOSE_SLOT_CODES | OPEN_MAP_CODES
    assert {code for code in CHOOSE_SLOT_CODES if code.value.startswith("HC_")} == {
        ReasonCode(f"HC_{number}") for number in range(1, 9)
    }


@pytest.mark.parametrize(
    ("reason", "action"),
    [
        (SLOT_TAKEN, AttentionAction.CHOOSE_SLOT),
        (
            Reason(code=ReasonCode.INCIDENT_OTHER, params={"note": "x"}, root=1),
            AttentionAction.CHOOSE_SLOT,
        ),
        (HC5, AttentionAction.CHOOSE_SLOT),
        (WRONG, AttentionAction.OPEN_MAP),
        (HELD, AttentionAction.OPEN_MAP),
        (Reason(code=ReasonCode.BURIED, root=1), AttentionAction.OPEN_MAP),
    ],
    ids=lambda value: getattr(value, "value", None) or str(value.code),
)
def test_suspended_order_action_follows_its_reason(reason, action):
    attention = attention_of(
        SUSPENDED, kind=TRANSFER, rtg_id=7, blocked=None, reasons=[reason],
    )

    assert attention is not None
    assert attention.kind is AttentionKind.SUSPENDED
    assert attention.action is action
    assert attention.reasons == (reason,)


def test_choose_slot_wins_over_open_map_and_leads_the_reasons():
    attention = attention_of(
        SUSPENDED,
        kind=TRANSFER,
        rtg_id=7,
        blocked=None,
        reasons=[HELD, cascade(9, "L-0009"), SLOT_TAKEN],
    )

    assert attention is not None
    assert attention.action is AttentionAction.CHOOSE_SLOT
    # CASCADE không vào câu của mục; lý do quyết định hành động đứng đầu.
    assert attention.reasons == (SLOT_TAKEN, HELD)
    assert attention_text(attention) == ("Ô đích đã có container. Chưa thông quan.")


def test_order_suspended_only_by_cascade_is_no_item():
    reasons = [cascade(9, "L-0009")]

    assert (
        attention_of(SUSPENDED, kind=TRANSFER, rtg_id=7, blocked=None, reasons=reasons)
        is None
    )
    # Nhưng chưa có RTG thì là mục NO_RTG.
    no_rtg = attention_of(
        SUSPENDED, kind=TRANSFER, rtg_id=None, blocked=None, reasons=reasons,
    )
    assert no_rtg is not None
    assert no_rtg.kind is AttentionKind.NO_RTG


@pytest.mark.parametrize("status", [OrderStatus.PLANNING, OrderStatus.PENDING_APPROVAL])
def test_unreleased_order_with_its_own_block_reason_is_blocked(status):
    attention = attention_of(
        status, kind=TRANSFER, rtg_id=None, blocked=HC5, reasons=[],
    )

    assert attention is not None
    assert attention.kind is AttentionKind.BLOCKED
    assert attention.action is AttentionAction.OPEN_QUEUE
    assert attention_text(attention) == "Vi phạm HC-5: x."
    # Bị chặn do lan không thành mục; chưa phát hành chưa chọn RTG nên không NO_RTG.
    cascaded = cascade(9, "L-0009")
    assert (
        attention_of(status, kind=TRANSFER, rtg_id=None, blocked=cascaded, reasons=[])
        is None
    )
    assert (
        attention_of(status, kind=TRANSFER, rtg_id=None, blocked=None, reasons=[])
        is None
    )


@pytest.mark.parametrize("status", [RELEASED, IN_PROGRESS])
def test_released_order_without_rtg_is_no_rtg(status):
    attention = attention_of(
        status, kind=TRANSFER, rtg_id=None, blocked=None, reasons=[],
    )

    assert attention is not None
    assert attention.kind is AttentionKind.NO_RTG
    assert attention.action is AttentionAction.OPEN_QUEUE
    assert attention_text(attention) == NO_RTG_TEXT
    assert (
        attention_of(status, kind=TRANSFER, rtg_id=7, blocked=None, reasons=[]) is None
    )


@pytest.mark.parametrize("kind", OUTBOUND)
def test_outbound_order_with_a_slot_reason_opens_the_queue(kind):
    other = Reason(code=ReasonCode.INCIDENT_OTHER, params={"note": "x"}, root=1)

    attention = attention_of(
        SUSPENDED,
        kind=kind,
        rtg_id=7,
        blocked=None,
        reasons=[HELD, other],
    )

    assert attention is not None
    assert attention.kind is AttentionKind.SUSPENDED
    assert attention.action is AttentionAction.OPEN_QUEUE
    held_only = attention_of(
        SUSPENDED, kind=kind, rtg_id=7, blocked=None, reasons=[HELD],
    )
    assert held_only is not None
    assert held_only.action is AttentionAction.OPEN_MAP


def test_suspended_without_rtg_is_one_suspended_item():
    attention = attention_of(
        SUSPENDED, kind=TRANSFER, rtg_id=None, blocked=None, reasons=[HC5],
    )

    assert attention is not None
    assert attention.kind is AttentionKind.SUSPENDED


def test_attention_rank_order():
    assert sorted(AttentionKind, key=ATTENTION_RANK.__getitem__) == [
        AttentionKind.SUSPENDED,
        AttentionKind.BLOCKED,
        AttentionKind.NO_RTG,
    ]


# ---------------------------------------------------------------------------
# "Chọn ô mới".
# ---------------------------------------------------------------------------


def test_slot_picker_only_for_suspended_orders():
    assert slots_error(SUSPENDED) is None
    for status in set(OrderStatus) - {SUSPENDED}:
        assert slots_error(status) is not None, status


def test_retarget_needs_a_choose_slot_reason():
    assert retarget_error(SUSPENDED, [SLOT_TAKEN], kind=TRANSFER) is None
    assert retarget_error(SUSPENDED, [HELD, HC5], kind=TRANSFER) is None
    assert retarget_error(SUSPENDED, [HELD], kind=TRANSFER) == RETARGET_WRONG_REASON
    assert retarget_error(SUSPENDED, [WRONG], kind=TRANSFER) == RETARGET_WRONG_REASON
    assert (
        retarget_error(SUSPENDED, [cascade(9, "L-0009")], kind=TRANSFER)
        == RETARGET_WRONG_REASON
    )
    assert retarget_error(RELEASED, [SLOT_TAKEN], kind=TRANSFER) is not None
    for kind in OrderKind:
        error = retarget_error(SUSPENDED, [HC5], kind=kind)
        if kind in OUTBOUND:
            assert error is not None, kind
            assert kind.label in error
        else:
            assert error is None, kind
    assert choose_slot_reasons([HELD, SLOT_TAKEN, WRONG, HC5]) == (SLOT_TAKEN, HC5)


# ---------------------------------------------------------------------------
# Lệnh hiện tại của cabin.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("items", "expected"),
    [
        ([], 0),
        ([(RELEASED, None), (RELEASED, None)], 0),
        ([(RELEASED, None), (IN_PROGRESS, None)], 1),
        # Lệnh đầu bị dừng (từ RELEASED): lệnh độc lập kế tiếp lên đầu.
        ([(SUSPENDED, RELEASED), (RELEASED, None)], 1),
        # Lệnh đang làm bị dừng vẫn là lệnh hiện tại.
        ([(RELEASED, None), (SUSPENDED, IN_PROGRESS)], 1),
        ([(SUSPENDED, IN_PROGRESS), (IN_PROGRESS, None)], 1),
        # Mọi lệnh đều tạm dừng: lệnh đầu.
        ([(SUSPENDED, RELEASED), (SUSPENDED, RELEASED)], 0),
    ],
)
def test_cabin_current_index(items, expected):
    assert cabin_current_index(items) == expected
