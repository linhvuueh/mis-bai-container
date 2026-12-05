"""Luật hủy chuyến tàu (FR-17, AD-6; story 6.6 phần B).

- Câu 409 khi chuyến đã hủy hay còn giao dịch cổng mở (`visit_cancel_error`), và câu
  khi sửa chuyến đã hủy.
- `visit_cancel_allows`: kế hoạch nào hủy được trên đường hủy chuyến. Đây là đường duy
  nhất cho `APPROVED → CANCELLED`; bảng `PLAN_TRANSITIONS` (hủy kế hoạch ở D3) không
  đổi, nên D3 vẫn không hủy được kế hoạch đã duyệt.
- `plan_cancel_sequence`: thứ tự hủy các kế hoạch của chuyến (kế hoạch thay thế trước kế
  hoạch nó thay; trong mỗi nhóm theo id tăng).
- `visit_cancel_audit`: `after` của nhật ký `VESSEL_VISIT_CANCEL`.

Python thuần: không import django.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC
from typing import TYPE_CHECKING
from typing import Any

from mis.operations.rules.vessel_plan import PlanStatus

if TYPE_CHECKING:
    from collections.abc import Iterable
    from datetime import datetime

VISIT_CANCELLED = "Chuyến {code} đã hủy."
VISIT_CANCELLED_NOT_EDITABLE = "Chuyến {code} đã hủy, không sửa được."
VISIT_OPEN_GATE = (
    "Chuyến {code} còn {count} giao dịch cổng chưa xong; từ chối hoặc chờ xe vào trước "
    "khi hủy chuyến."
)

# Kế hoạch bị hủy khi hủy chuyến: mọi kế hoạch còn sống, kể cả đã duyệt và kế hoạch
# thay thế đang mở.
VISIT_CANCELLABLE_PLAN_STATUSES = frozenset(
    {PlanStatus.COMPUTING, PlanStatus.PENDING_APPROVAL, PlanStatus.APPROVED},
)


def visit_cancel_error(
    code: str,
    *,
    cancelled: bool,
    open_gate_count: int,
) -> str | None:
    """Câu 409 `INVALID_TRANSITION` khi chuyến `code` không hủy được: đã hủy, hoặc còn
    giao dịch cổng mở có container chờ vào (xe tới cổng sẽ vướng lượt đã hủy). None khi
    hủy được."""
    if cancelled:
        return VISIT_CANCELLED.format(code=code)
    if open_gate_count > 0:
        return VISIT_OPEN_GATE.format(code=code, count=open_gate_count)
    return None


def visit_cancel_allows(status: PlanStatus) -> bool:
    """Kế hoạch ở `status` bị hủy được trên đường hủy chuyến (gồm `APPROVED`, khác
    `PLAN_TRANSITIONS` của hủy kế hoạch ở D3)."""
    return PlanStatus(status) in VISIT_CANCELLABLE_PLAN_STATUSES


@dataclass(frozen=True, slots=True)
class PlanToCancel:
    """Một kế hoạch còn sống của chuyến: id, id kế hoạch nó thay (None nếu không phải
    kế hoạch thay thế)."""

    id: int
    supersedes_id: int | None


def plan_cancel_sequence(plans: Iterable[PlanToCancel]) -> list[int]:
    """Id kế hoạch theo thứ tự hủy: kế hoạch thay thế (có `supersedes_id`) trước, rồi
    các kế hoạch còn lại; trong mỗi nhóm theo id tăng. Hủy kế hoạch thay thế trước để
    lúc hủy kế hoạch gốc không còn kế hoạch thay thế mở trỏ vào nó."""
    items = list(plans)
    replacements = sorted(plan.id for plan in items if plan.supersedes_id is not None)
    others = sorted(plan.id for plan in items if plan.supersedes_id is None)
    return [*replacements, *others]


def visit_cancel_audit(
    *,
    at: datetime,
    plan_count: int,
    cancelled_count: int,
    voided_count: int,
    kept_container_count: int,
) -> dict[str, Any]:
    """`after` của nhật ký `VESSEL_VISIT_CANCEL` (thời điểm ISO UTC)."""
    return {
        "cancelled_at": at.astimezone(UTC).isoformat(),
        "plan_count": plan_count,
        "cancelled_count": cancelled_count,
        "voided_count": voided_count,
        "kept_container_count": kept_container_count,
    }
