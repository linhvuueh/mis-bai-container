"""Luật của lệnh tác nghiệp (WorkOrder; story 4.2 phần A, FR-12, AD-9).

- Các enum của lệnh: loại, trạng thái, nguồn tạo lệnh, nguồn ô đích, nguyên nhân phụ
  thuộc.
- Máy trạng thái (bảng WorkOrder của spine): `transition_error` là nơi duy nhất quyết
  định một lần chuyển có hợp lệ không; trả câu tiếng Việt nêu hai trạng thái (bên gọi
  ném 409 `INVALID_TRANSITION`) hoặc None.
- `HOLDS_TARGET`: các trạng thái mà lệnh có ô đích thì giữ claim `RESERVED` (AD-6).
  `ACTIVE`: mọi trạng thái trừ `DONE`, `CANCELLED`.
- `LEAVING_KINDS`: loại lệnh lấy container khỏi ô hiện tại (đánh dấu `leaving_order_id`
  trên claim nguồn lúc tạo lệnh).

Python thuần: không import django.
"""

from __future__ import annotations

from enum import StrEnum


class OrderKind(StrEnum):
    """Loại lệnh (Từ điển của spine)."""

    DISCHARGE = "DISCHARGE"
    LOAD = "LOAD"
    YARD_IN = "YARD_IN"
    YARD_OUT = "YARD_OUT"
    RESHUFFLE = "RESHUFFLE"
    TRANSFER = "TRANSFER"


class OrderStatus(StrEnum):
    """Trạng thái lệnh (bảng "Trạng thái" của spine)."""

    PLANNING = "PLANNING"
    PENDING_APPROVAL = "PENDING_APPROVAL"
    RELEASED = "RELEASED"
    IN_PROGRESS = "IN_PROGRESS"
    SUSPENDED = "SUSPENDED"
    DONE = "DONE"
    CANCELLED = "CANCELLED"

    @property
    def label(self) -> str:
        return STATUS_LABELS[self]


class OrderOrigin(StrEnum):
    """Nơi sinh lệnh (AD-29)."""

    GATE = "GATE"
    PLAN = "PLAN"
    DISPATCHER = "DISPATCHER"
    RESHUFFLE = "RESHUFFLE"


class TargetSource(StrEnum):
    """Nguồn của ô đích: gán tay, theo gợi ý của bộ tối ưu, hay luật dự phòng."""

    MANUAL = "MANUAL"
    SUGGESTION = "SUGGESTION"
    FALLBACK = "FALLBACK"


class DependencyCause(StrEnum):
    """Vì sao lệnh phụ thuộc lệnh khác: ô đích tựa lên ô giữ chỗ của lệnh kia
    (`STACK`, từ `rests_on` của `yard.reserve`), hay chuỗi đảo chuyển (`RESHUFFLE`)."""

    STACK = "STACK"
    RESHUFFLE = "RESHUFFLE"


STATUS_LABELS: dict[OrderStatus, str] = {
    OrderStatus.PLANNING: "Đang lập",
    OrderStatus.PENDING_APPROVAL: "Chờ duyệt",
    OrderStatus.RELEASED: "Đã phát hành",
    OrderStatus.IN_PROGRESS: "Đang làm",
    OrderStatus.SUSPENDED: "Tạm dừng",
    OrderStatus.DONE: "Hoàn thành",
    OrderStatus.CANCELLED: "Đã hủy",
}

# Lệnh ở các trạng thái này mà có ô đích thì giữ đúng một claim `RESERVED` ở ô đó; ngoài
# tập này thì không có claim (AD-6).
HOLDS_TARGET: frozenset[OrderStatus] = frozenset(
    {
        OrderStatus.PENDING_APPROVAL,
        OrderStatus.RELEASED,
        OrderStatus.IN_PROGRESS,
        OrderStatus.SUSPENDED,
    },
)
TERMINAL: frozenset[OrderStatus] = frozenset({OrderStatus.DONE, OrderStatus.CANCELLED})
ACTIVE: frozenset[OrderStatus] = frozenset(OrderStatus) - TERMINAL

# Trạng thái nguồn của `SUSPENDED` (`suspended_from`).
SUSPENDABLE: frozenset[OrderStatus] = frozenset(
    {OrderStatus.RELEASED, OrderStatus.IN_PROGRESS},
)

# Loại lệnh lấy container khỏi ô hiện tại: tạo lệnh thì đánh dấu claim nguồn
# (`yard.mark_leaving`).
LEAVING_KINDS: frozenset[OrderKind] = frozenset(
    {
        OrderKind.TRANSFER,
        OrderKind.LOAD,
        OrderKind.YARD_OUT,
        OrderKind.RESHUFFLE,
    },
)

# Đường thường (không gồm `SUSPENDED → suspended_from`, xét riêng).
_NORMAL: dict[OrderStatus, frozenset[OrderStatus]] = {
    OrderStatus.PLANNING: frozenset(
        {OrderStatus.PENDING_APPROVAL, OrderStatus.RELEASED, OrderStatus.CANCELLED},
    ),
    OrderStatus.PENDING_APPROVAL: frozenset(
        {OrderStatus.RELEASED, OrderStatus.CANCELLED},
    ),
    OrderStatus.RELEASED: frozenset(
        {OrderStatus.IN_PROGRESS, OrderStatus.SUSPENDED, OrderStatus.CANCELLED},
    ),
    OrderStatus.IN_PROGRESS: frozenset(
        {OrderStatus.DONE, OrderStatus.SUSPENDED, OrderStatus.CANCELLED},
    ),
    OrderStatus.SUSPENDED: frozenset({OrderStatus.CANCELLED}),
    OrderStatus.DONE: frozenset(),
    OrderStatus.CANCELLED: frozenset(),
}

# Chuyển ngược chỉ đi được qua hoàn tác (AD-11, story 4.11); đường thường từ chối.
UNDO_ONLY: frozenset[tuple[OrderStatus, OrderStatus]] = frozenset(
    {
        (OrderStatus.IN_PROGRESS, OrderStatus.RELEASED),
        (OrderStatus.DONE, OrderStatus.IN_PROGRESS),
    },
)

INVALID_TRANSITION = "Lệnh đang ở trạng thái {current}, không chuyển sang {target} được."
UNDO_ONLY_TRANSITION = (
    "Lệnh đang ở trạng thái {current}; chuyển về {target} chỉ làm được bằng hoàn tác."
)
RESUME_ELSEWHERE = (
    "Lệnh đang ở trạng thái {current} (tạm dừng khi {source}), chỉ tiếp tục về "
    "{source}, không chuyển sang {target} được."
)


def transition_error(
    current: OrderStatus,
    target: OrderStatus,
    *,
    suspended_from: OrderStatus | None = None,
) -> str | None:
    """Câu tiếng Việt khi chuyển `current → target` không hợp lệ ở đường thường; None
    khi hợp lệ.

    - Đường chính: `PLANNING → PENDING_APPROVAL | RELEASED`, `PENDING_APPROVAL →
      RELEASED`, `RELEASED → IN_PROGRESS → DONE`.
    - `RELEASED | IN_PROGRESS → SUSPENDED`; `SUSPENDED → X` chỉ khi `X =
      suspended_from`.
    - Mọi trạng thái chưa `DONE` (và chưa `CANCELLED`) `→ CANCELLED`.
    - `IN_PROGRESS → RELEASED`, `DONE → IN_PROGRESS` chỉ qua hoàn tác: từ chối.
    """
    current = OrderStatus(current)
    target = OrderStatus(target)
    labels = {"current": current.label, "target": target.label}
    if (current, target) in UNDO_ONLY:
        return UNDO_ONLY_TRANSITION.format(**labels)
    if target in _NORMAL[current]:
        return None
    if current is OrderStatus.SUSPENDED and target in SUSPENDABLE:
        if suspended_from is not None and OrderStatus(suspended_from) is target:
            return None
        if suspended_from is not None:
            return RESUME_ELSEWHERE.format(
                source=OrderStatus(suspended_from).label,
                **labels,
            )
    return INVALID_TRANSITION.format(**labels)


def suspended_from_after(
    current: OrderStatus,
    target: OrderStatus,
    suspended_from: OrderStatus | None,
) -> OrderStatus | None:
    """`suspended_from` sau một lần chuyển hợp lệ: vào `SUSPENDED` thì ghi trạng thái
    vừa rời; rời `SUSPENDED` thì xóa; còn lại giữ nguyên."""
    if target is OrderStatus.SUSPENDED:
        return OrderStatus(current)
    if current is OrderStatus.SUSPENDED:
        return None
    return suspended_from
