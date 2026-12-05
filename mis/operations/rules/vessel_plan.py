"""Luật của kế hoạch tàu (VesselPlan) và danh sách dỡ/xếp (story 6.1 phần A; AD-9,
AD-13, AD-20).

- `PlanStatus` và máy trạng thái của kế hoạch (bảng VesselPlan của spine):
  `COMPUTING → PENDING_APPROVAL | CANCELLED`; `PENDING_APPROVAL → COMPUTING` (tính lại)
  `| APPROVED | CANCELLED`; `PENDING_APPROVAL | APPROVED → SUPERSEDED`.
  `plan_transition_error` là nơi duy nhất quyết định một lần chuyển có hợp lệ không.
- `ListKind`: loại dòng của danh sách (`DISCHARGE`/`LOAD`), cũng là loại lệnh sinh ra.
- Lý do bị giữ của lệnh `LOAD` khi container chưa vào bãi (`NOT_IN_YARD`), cùng dạng
  mục `HELD` của kiểm phát hành (`params.held_reasons` là các `{code, message}`).
- Câu lỗi của dòng khi kiểm file danh sách dỡ/xếp, lý do tự sinh cho nhật ký.

Python thuần: không import django.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum

from mis.common.rules.reason import REASON_MAX_LENGTH
from mis.operations.rules.work_order import OrderKind
from mis.operations.rules.work_order import Reason
from mis.operations.rules.work_order import ReasonCode


class PlanStatus(StrEnum):
    """Trạng thái kế hoạch tàu (bảng VesselPlan của spine)."""

    COMPUTING = "COMPUTING"
    PENDING_APPROVAL = "PENDING_APPROVAL"
    APPROVED = "APPROVED"
    CANCELLED = "CANCELLED"
    SUPERSEDED = "SUPERSEDED"

    @property
    def label(self) -> str:
        return PLAN_STATUS_LABELS[self]


PLAN_STATUS_LABELS: dict[PlanStatus, str] = {
    PlanStatus.COMPUTING: "Đang tạo gợi ý",
    PlanStatus.PENDING_APPROVAL: "Chờ duyệt",
    PlanStatus.APPROVED: "Đã duyệt",
    PlanStatus.CANCELLED: "Đã hủy",
    PlanStatus.SUPERSEDED: "Đã thay thế",
}

PLAN_TRANSITIONS: dict[PlanStatus, frozenset[PlanStatus]] = {
    PlanStatus.COMPUTING: frozenset(
        {PlanStatus.PENDING_APPROVAL, PlanStatus.CANCELLED},
    ),
    PlanStatus.PENDING_APPROVAL: frozenset(
        {
            PlanStatus.COMPUTING,
            PlanStatus.APPROVED,
            PlanStatus.CANCELLED,
            PlanStatus.SUPERSEDED,
        },
    ),
    PlanStatus.APPROVED: frozenset({PlanStatus.SUPERSEDED}),
    PlanStatus.CANCELLED: frozenset(),
    PlanStatus.SUPERSEDED: frozenset(),
}

PLAN_INVALID_TRANSITION = (
    "Kế hoạch đang ở trạng thái {current}, không chuyển sang {target} được."
)


def plan_transition_error(current: PlanStatus, target: PlanStatus) -> str | None:
    """Câu tiếng Việt khi chuyển kế hoạch `current → target` không hợp lệ (bên gọi ném
    409 `INVALID_TRANSITION`); None khi hợp lệ (`PLAN_TRANSITIONS`)."""
    current = PlanStatus(current)
    target = PlanStatus(target)
    if target in PLAN_TRANSITIONS[current]:
        return None
    return PLAN_INVALID_TRANSITION.format(current=current.label, target=target.label)


class ListKind(StrEnum):
    """Loại dòng của danh sách (VesselListItem.kind): dỡ hay xếp."""

    DISCHARGE = "DISCHARGE"
    LOAD = "LOAD"

    @property
    def order_kind(self) -> OrderKind:
        """Loại lệnh của dòng: cùng mã (`DISCHARGE`, `LOAD`)."""
        return OrderKind(self.value)


# Mục `held_reasons` của lệnh `LOAD` khi container chưa vào bãi (lượt `EXPECTED`):
# lệnh mang `blocked_reason = HELD`, chưa đánh dấu lấy đi trên claim nguồn.
NOT_IN_YARD_CODE = "NOT_IN_YARD"
NOT_IN_YARD_MESSAGE = "Container chưa vào bãi."


def held_reason(order_id: int, items: list[tuple[str, str]]) -> Reason:
    """Mục `HELD` của lệnh `order_id` (cùng dạng kiểm phát hành `_held_blocker` của
    services): `params.held_reasons` là các `{code, message}` theo thứ tự `items`."""
    return Reason(
        code=ReasonCode.HELD,
        params={
            "held_reasons": [
                {"code": code, "message": message} for code, message in items
            ],
        },
        root=order_id,
    )


def not_in_yard_reason(order_id: int) -> Reason:
    """Mục `HELD` kèm `NOT_IN_YARD` "Container chưa vào bãi." của lệnh `order_id`."""
    return held_reason(order_id, [(NOT_IN_YARD_CODE, NOT_IN_YARD_MESSAGE)])


def is_not_in_yard(reason: Reason | None) -> bool:
    """Lý do là mục `HELD` có `NOT_IN_YARD` trong `held_reasons` (lệnh `LOAD` chờ
    container vào bãi; story 6.5 phần A, quét định kỳ của `worker-realtime`)."""
    if reason is None or ReasonCode(reason.code) is not ReasonCode.HELD:
        return False
    return any(
        isinstance(item, Mapping) and item.get("code") == NOT_IN_YARD_CODE
        for item in reason.params.get("held_reasons") or ()
    )


# ---------------------------------------------------------------------------
# Kiểm file danh sách dỡ/xếp.
# ---------------------------------------------------------------------------

VOYAGE_REQUIRED = "Nhập Tên tàu và Số chuyến của chuyến."
ONE_VOYAGE_PER_FILE = "Mọi dòng của file phải cùng một chuyến ({voyage})."
ALREADY_LISTED = "Container {number} đã có trong danh sách của chuyến {voyage}."

IMPORT_REASON = "Import {label} từ file {file_name} (lần import #{import_id})"
IMPORT_REASON_NO_FILE = "Import {label} (lần import #{import_id})"
_NUL = "\x00"
_ELLIPSIS = "…"


def import_reason(label: str, file_name: str, import_id: int) -> str:
    """Lý do tự sinh của nhật ký khi ghi một lần import danh sách: "Import <nhãn, chữ
    thường> từ file <tên file> (lần import #<id>)", vd. "Import danh sách dỡ từ file
    ds.xlsx (lần import #12)". Tên file bỏ NUL và khoảng trắng thừa; quá dài thì cắt,
    kết thúc "…", để cả câu không quá `REASON_MAX_LENGTH` ký tự (như
    `gate.rules.facts.import_reason`). Tên trống: "Import <nhãn> (lần import #<id>)"."""
    label = label[:1].lower() + label[1:]
    name = " ".join(file_name.replace(_NUL, "").split())
    if not name:
        return IMPORT_REASON_NO_FILE.format(label=label, import_id=import_id)
    reason = IMPORT_REASON.format(label=label, file_name=name, import_id=import_id)
    overflow = len(reason) - REASON_MAX_LENGTH
    if overflow > 0:
        name = name[: max(len(name) - overflow - len(_ELLIPSIS), 0)] + _ELLIPSIS
        reason = IMPORT_REASON.format(label=label, file_name=name, import_id=import_id)
    return reason
