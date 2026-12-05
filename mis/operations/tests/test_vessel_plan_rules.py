"""Luật của kế hoạch tàu (story 6.1 phần A): bảng chuyển trạng thái VesselPlan, lý do
`NOT_IN_YARD`, lý do tự sinh của lần import. Python thuần."""

from __future__ import annotations

import itertools

import pytest

from mis.common.rules.reason import REASON_MAX_LENGTH
from mis.operations.rules import vessel_plan as plan_rules
from mis.operations.rules.vessel_plan import ListKind
from mis.operations.rules.vessel_plan import PlanStatus
from mis.operations.rules.work_order import OrderKind
from mis.operations.rules.work_order import ReasonCode

COMPUTING = PlanStatus.COMPUTING
PENDING = PlanStatus.PENDING_APPROVAL
APPROVED = PlanStatus.APPROVED
CANCELLED = PlanStatus.CANCELLED
SUPERSEDED = PlanStatus.SUPERSEDED

# Bảng VesselPlan của spine (epic-6-context): mọi cặp hợp lệ, còn lại bị từ chối.
ALLOWED = {
    (COMPUTING, PENDING),
    (COMPUTING, CANCELLED),
    (PENDING, COMPUTING),
    (PENDING, APPROVED),
    (PENDING, CANCELLED),
    (PENDING, SUPERSEDED),
    (APPROVED, SUPERSEDED),
}


@pytest.mark.parametrize(
    ("current", "target"),
    list(itertools.product(PlanStatus, PlanStatus)),
    ids=lambda status: status.value,
)
def test_plan_transition_table(current, target):
    error = plan_rules.plan_transition_error(current, target)

    if (current, target) in ALLOWED:
        assert error is None
    else:
        assert error == (
            f"Kế hoạch đang ở trạng thái {current.label}, không chuyển sang "
            f"{target.label} được."
        )


def test_terminal_states_never_move():
    for terminal in (CANCELLED, SUPERSEDED):
        assert not plan_rules.PLAN_TRANSITIONS[terminal]


def test_list_kind_is_the_order_kind():
    assert ListKind.DISCHARGE.order_kind is OrderKind.DISCHARGE
    assert ListKind.LOAD.order_kind is OrderKind.LOAD


def test_not_in_yard_reason_has_the_held_shape():
    reason = plan_rules.not_in_yard_reason(42)

    assert reason.to_json() == {
        "code": ReasonCode.HELD.value,
        "params": {
            "held_reasons": [
                {"code": "NOT_IN_YARD", "message": "Container chưa vào bãi."},
            ],
        },
        "root": 42,
    }


def test_import_reason_names_the_list_the_file_and_the_import():
    assert (
        plan_rules.import_reason("Danh sách dỡ", "  ds  do.xlsx ", 12)
        == "Import danh sách dỡ từ file ds do.xlsx (lần import #12)"
    )
    assert (
        plan_rules.import_reason("Danh sách xếp", "\x00 ", 7)
        == "Import danh sách xếp (lần import #7)"
    )


def test_import_reason_cuts_a_long_file_name_to_fit_the_reason_limit():
    reason = plan_rules.import_reason("Danh sách xếp", "x" * 1000 + ".xlsx", 99)

    assert len(reason) == REASON_MAX_LENGTH
    assert reason.startswith("Import danh sách xếp từ file xxx")
    assert reason.endswith("… (lần import #99)")


def test_is_not_in_yard_reads_the_held_reasons():
    """Story 6.5 phần A: quét định kỳ nhận ra lệnh `LOAD` chờ container vào bãi."""
    assert plan_rules.is_not_in_yard(plan_rules.not_in_yard_reason(7)) is True
    cleared = plan_rules.held_reason(7, [("NOT_CLEARED", "Chưa thông quan.")])
    assert plan_rules.is_not_in_yard(cleared) is False
    assert plan_rules.is_not_in_yard(None) is False


def test_is_not_in_yard_accepts_a_str_code():
    """Mã lý do dạng chuỗi (như đọc từ JSON) và dạng enum cho cùng kết quả."""
    reason = plan_rules.not_in_yard_reason(7)
    as_str = plan_rules.Reason(code="HELD", params=dict(reason.params), root=7)
    assert plan_rules.is_not_in_yard(as_str) is True
