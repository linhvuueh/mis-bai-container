"""Luật của lệnh tác nghiệp (WorkOrder; story 4.2 phần A, FR-12, AD-9).

- Các enum của lệnh: loại, trạng thái, nguồn tạo lệnh, nguồn ô đích, nguyên nhân phụ
  thuộc. Nhãn tiếng Việt của loại (`KIND_LABELS`, story 4.4) và của trạng thái.
- Máy trạng thái (bảng WorkOrder của spine): `transition_error` là nơi duy nhất quyết
  định một lần chuyển có hợp lệ không; trả câu tiếng Việt nêu hai trạng thái (bên gọi
  ném 409 `INVALID_TRANSITION`) hoặc None.
- `HOLDS_TARGET`: các trạng thái mà lệnh có ô đích thì giữ claim `RESERVED` (AD-6).
  `ACTIVE`: mọi trạng thái trừ `DONE`, `CANCELLED`.
- `LEAVING_KINDS`: loại lệnh lấy container khỏi ô hiện tại (đánh dấu `leaving_order_id`
  trên claim nguồn lúc tạo lệnh).

Phần B (story 4.2, AD-9):
- Bộ lý do dùng chung cho `suspend_reasons` và `blocked_reason`: một mục là `Reason`
  (`{code, params, root}` khi lưu JSON), mã `ReasonCode` (`HELD`, `BURIED`, `CASCADE`,
  `HC_1`…`HC_8`). `suspend_reasons` là danh sách không trùng (code, root);
  `blocked_reason` là một mục hoặc `{}`. `add_reason`, `remove_reason`,
  `reasons_from_json`/`reasons_to_json`, `blocked_from_json`/`blocked_to_json`.
- `state_after`: trạng thái và `suspended_from` sau khi tập lý do đổi (khác rỗng thì
  `SUSPENDED`, hết lý do thì về đúng `suspended_from`). `cascade_effect`: một lệnh bị
  lan `CASCADE` nhận mục trong `suspend_reasons`, `blocked_reason`, hay không gì.
- `direct_transition_error`: luật của `transition_core`; vào hay ra `SUSPENDED` chỉ qua
  lõi tạm dừng, vào `RELEASED` chỉ qua phát hành (`release_error`); chuyển tới
  `RELEASED → IN_PROGRESS` / `IN_PROGRESS → DONE` chỉ qua lõi bắt đầu / hoàn thành của
  cabin (`start_error`, `complete_error`, `complete_kind_error`; story 4.5). Gỡ hết lý
  do tạm dừng thì lệnh về `suspended_from` (có thể là `IN_PROGRESS`), không qua cabin.
- `work_block`, `pick_rtg`: block làm việc và RTG của lệnh.

Python thuần: không import django.
"""

from __future__ import annotations

from dataclasses import dataclass
from dataclasses import field
from enum import StrEnum
from types import MappingProxyType
from typing import TYPE_CHECKING
from typing import Any

from mis.catalog.rules.equipment import EquipmentStatus

if TYPE_CHECKING:
    from collections.abc import Iterable
    from collections.abc import Mapping


class OrderKind(StrEnum):
    """Loại lệnh (Từ điển của spine)."""

    DISCHARGE = "DISCHARGE"
    LOAD = "LOAD"
    YARD_IN = "YARD_IN"
    YARD_OUT = "YARD_OUT"
    RESHUFFLE = "RESHUFFLE"
    TRANSFER = "TRANSFER"

    @property
    def label(self) -> str:
        return KIND_LABELS[self]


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


KIND_LABELS: dict[OrderKind, str] = {
    OrderKind.DISCHARGE: "Dỡ tàu",
    OrderKind.LOAD: "Xếp tàu",
    OrderKind.YARD_IN: "Hạ bãi",
    OrderKind.YARD_OUT: "Lấy ra",
    OrderKind.RESHUFFLE: "Đảo chuyển",
    OrderKind.TRANSFER: "Dời container",
}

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

# Loại lệnh có ô đích trong bãi: phát hành khi chưa có ô đích bị từ chối. `LOAD`,
# `YARD_OUT` đưa container ra khỏi bãi nên không có ô đích.
NEEDS_TARGET: frozenset[OrderKind] = frozenset(OrderKind) - {
    OrderKind.LOAD,
    OrderKind.YARD_OUT,
}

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

INVALID_TRANSITION = (
    "Lệnh đang ở trạng thái {current}, không chuyển sang {target} được."
)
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


# ---------------------------------------------------------------------------
# Lý do tạm dừng và bị chặn (story 4.2 phần B, AD-9).
# ---------------------------------------------------------------------------


class ReasonCode(StrEnum):
    """Mã lý do, dùng chung cho `suspend_reasons` và `blocked_reason`: container bị giữ
    (`HELD`), bị đè (`BURIED`), lan từ lệnh gốc (`CASCADE`), vi phạm HC (`HC_1`…)."""

    HELD = "HELD"
    BURIED = "BURIED"
    CASCADE = "CASCADE"
    HC_1 = "HC_1"
    HC_2 = "HC_2"
    HC_3 = "HC_3"
    HC_4 = "HC_4"
    HC_5 = "HC_5"
    HC_6 = "HC_6"
    HC_7 = "HC_7"
    HC_8 = "HC_8"


def hc_reason_code(hc_code: str) -> ReasonCode:
    """Mã lý do của một mã HC của nhân HC (`HC-5` → `HC_5`)."""
    return ReasonCode(str(hc_code).replace("-", "_"))


def _frozen(params: Mapping[str, Any] | None) -> Mapping[str, Any]:
    return MappingProxyType(dict(params or {}))


@dataclass(frozen=True, slots=True)
class Reason:
    """Một mục lý do: mã, tham số (JSON, vd. câu của vi phạm HC), và `root` là id lệnh
    gốc (lệnh có vấn đề; với `CASCADE` là lệnh đã lan lý do sang). Hai mục cùng
    (code, root) là một (`key`). `root` None chỉ dùng khi truyền vào `suspend_core`:
    lõi điền id của chính lệnh."""

    code: ReasonCode
    params: Mapping[str, Any] = field(default_factory=dict)
    root: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "code", ReasonCode(self.code))
        object.__setattr__(self, "params", _frozen(self.params))

    @property
    def key(self) -> tuple[ReasonCode, int | None]:
        return (self.code, self.root)

    def with_root(self, root: int) -> Reason:
        return Reason(code=self.code, params=self.params, root=root)

    def to_json(self) -> dict[str, Any]:
        return {"code": self.code.value, "params": dict(self.params), "root": self.root}

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> Reason:
        return cls(
            code=ReasonCode(data["code"]),
            params=data.get("params") or {},
            root=data.get("root"),
        )


def cascade(root: int, root_code: str) -> Reason:
    """Mục `CASCADE` lan từ lệnh gốc `root` (mã `root_code`, để hiển thị)."""
    return Reason(code=ReasonCode.CASCADE, params={"root_code": root_code}, root=root)


def reasons_from_json(data: Iterable[Mapping[str, Any]] | None) -> tuple[Reason, ...]:
    """`suspend_reasons` đã lưu → các mục (giữ thứ tự, bỏ mục trùng (code, root))."""
    found: dict[tuple[ReasonCode, int | None], Reason] = {}
    for item in data or ():
        reason = Reason.from_json(item)
        found.setdefault(reason.key, reason)
    return tuple(found.values())


def reasons_to_json(reasons: Iterable[Reason]) -> list[dict[str, Any]]:
    return [reason.to_json() for reason in reasons]


def blocked_from_json(data: Mapping[str, Any] | None) -> Reason | None:
    """`blocked_reason` đã lưu → một mục, hoặc None khi `{}`."""
    return Reason.from_json(data) if data else None


def blocked_to_json(reason: Reason | None) -> dict[str, Any]:
    return {} if reason is None else reason.to_json()


def add_reason(reasons: Iterable[Reason], reason: Reason) -> tuple[Reason, ...]:
    """Tập lý do sau khi thêm `reason`; đã có mục cùng (code, root) thì giữ nguyên."""
    current = tuple(reasons)
    if any(item.key == reason.key for item in current):
        return current
    return (*current, reason)


def remove_reason(
    reasons: Iterable[Reason],
    code: ReasonCode,
    root: int | None,
) -> tuple[Reason, ...]:
    """Tập lý do sau khi gỡ mục (code, root); không có thì giữ nguyên."""
    key = (ReasonCode(code), root)
    return tuple(item for item in reasons if item.key != key)


@dataclass(frozen=True, slots=True)
class SuspensionState:
    """Trạng thái và `suspended_from` của một lệnh."""

    status: OrderStatus
    suspended_from: OrderStatus | None


def state_after(
    status: OrderStatus,
    suspended_from: OrderStatus | None,
    reasons: Iterable[Reason],
) -> SuspensionState:
    """Trạng thái sau khi tập lý do tạm dừng thành `reasons`.

    - Tập khác rỗng: lệnh `RELEASED`/`IN_PROGRESS` thành `SUSPENDED` và lưu trạng thái
      vừa rời vào `suspended_from`; lệnh đã `SUSPENDED` giữ nguyên.
    - Hết lý do: lệnh `SUSPENDED` về đúng `suspended_from` (xóa `suspended_from`).
    - Còn lại giữ nguyên. Lệnh ở trạng thái khác (chưa phát hành, đã kết thúc) có lý do
      là lỗi lập trình (ValueError): lệnh chưa phát hành nhận `blocked_reason`.
    """
    status = OrderStatus(status)
    source = None if suspended_from is None else OrderStatus(suspended_from)
    if tuple(reasons):
        if status in SUSPENDABLE:
            return SuspensionState(OrderStatus.SUSPENDED, status)
        if status is OrderStatus.SUSPENDED:
            return SuspensionState(status, source)
        msg = f"Lệnh {status} không nhận lý do tạm dừng (chỉ RELEASED, IN_PROGRESS)."
        raise ValueError(msg)
    if status is OrderStatus.SUSPENDED:
        if source is None:
            msg = "Lệnh SUSPENDED thiếu suspended_from."
            raise ValueError(msg)
        return SuspensionState(source, None)
    return SuspensionState(status, source)


# Lệnh nhận mục trong `suspend_reasons` (đã phát hành, chưa xong).
TAKES_SUSPEND_REASONS: frozenset[OrderStatus] = SUSPENDABLE | {OrderStatus.SUSPENDED}
# Lệnh chưa phát hành: nhận `blocked_reason`.
UNRELEASED: frozenset[OrderStatus] = frozenset(
    {OrderStatus.PLANNING, OrderStatus.PENDING_APPROVAL},
)


class CascadeEffect(StrEnum):
    """Lệnh bị lan lý do nhận gì: mục trong `suspend_reasons`, `blocked_reason` (khi
    đang trống), hay không gì (lệnh đã kết thúc)."""

    SUSPEND = "SUSPEND"
    BLOCK = "BLOCK"
    NONE = "NONE"


def cascade_effect(status: OrderStatus) -> CascadeEffect:
    """Lệnh `RELEASED`/`IN_PROGRESS`/`SUSPENDED` nhận mục `CASCADE`; lệnh
    `PLANNING`/`PENDING_APPROVAL` nhận `blocked_reason`; lệnh đã kết thúc không nhận."""
    status = OrderStatus(status)
    if status in TAKES_SUSPEND_REASONS:
        return CascadeEffect.SUSPEND
    if status in UNRELEASED:
        return CascadeEffect.BLOCK
    return CascadeEffect.NONE


SUSPENSION_ONLY_TRANSITION = (
    "Lệnh đang ở trạng thái {current}; vào hay ra Tạm dừng chỉ qua tạm dừng hoặc gỡ lý "
    "do tạm dừng, không chuyển sang {target} được."
)
RELEASE_ONLY_TRANSITION = (
    "Lệnh đang ở trạng thái {current}; chuyển sang {target} chỉ qua phát hành (kiểm ô "
    "đích, điều kiện, bị đè)."
)
CABIN_ONLY_TRANSITION = (
    "Lệnh đang ở trạng thái {current}; chuyển sang {target} chỉ qua nút Bắt đầu hoặc "
    "Hoàn thành ở cabin."
)
# Đích của hai chuyển tới chỉ lõi bắt đầu (`RELEASED → IN_PROGRESS`) và lõi hoàn thành
# (`IN_PROGRESS → DONE`) của cabin làm (story 4.5). Lệnh tạm dừng từ `IN_PROGRESS` vẫn
# về lại `IN_PROGRESS` khi hết lý do (lõi tạm dừng, không qua đây).
CABIN_ONLY: frozenset[OrderStatus] = frozenset(
    {OrderStatus.IN_PROGRESS, OrderStatus.DONE},
)


def direct_transition_error(
    current: OrderStatus,
    target: OrderStatus,
    *,
    suspended_from: OrderStatus | None = None,
) -> str | None:
    """Luật của đường chuyển trực tiếp (`transition_core`): như `transition_error`,
    thêm các từ chối cho chuyển hợp lệ theo bảng nhưng có lõi riêng:
    - vào `SUSPENDED`, hay ra `SUSPENDED` (trừ hủy): chỉ qua `suspend_core` /
      `unsuspend_core`;
    - vào `RELEASED`: chỉ qua `release_core` (có kiểm);
    - vào `IN_PROGRESS` / `DONE`: chỉ qua lõi bắt đầu / hoàn thành của cabin (4.5).
    (Ra `SUSPENDED` về `suspended_from = IN_PROGRESS` là việc của lõi tạm dừng.)
    """
    current = OrderStatus(current)
    target = OrderStatus(target)
    if error := transition_error(current, target, suspended_from=suspended_from):
        return error
    labels = {"current": current.label, "target": target.label}
    if target is OrderStatus.SUSPENDED or (
        current is OrderStatus.SUSPENDED and target is not OrderStatus.CANCELLED
    ):
        return SUSPENSION_ONLY_TRANSITION.format(**labels)
    if target is OrderStatus.RELEASED:
        return RELEASE_ONLY_TRANSITION.format(**labels)
    if target in CABIN_ONLY:
        return CABIN_ONLY_TRANSITION.format(**labels)
    return None


# ---------------------------------------------------------------------------
# Bắt đầu và hoàn thành ở cabin (story 4.5 phần A; FR-13, FR-14, AD-9).
# ---------------------------------------------------------------------------

# 409 `ORDER_WAITING`: lệnh còn phụ thuộc một lệnh chưa kết thúc.
ORDER_WAITING_MESSAGE = "Chờ lệnh {code} hoàn thành trước."
# 409 `INVALID_TRANSITION`: RTG đang làm một lệnh khác (mỗi RTG một lệnh Đang làm).
RTG_BUSY_MESSAGE = "{rtg} đang làm lệnh {code}. Hoàn thành lệnh đó trước."
# 409 `INVALID_TRANSITION`: Epic 4 chỉ hoàn thành được lệnh dời container.
COMPLETE_KIND_UNSUPPORTED = (
    "Lệnh {kind} chưa hoàn thành được ở cabin; hiện chỉ hỗ trợ lệnh Dời container."
)
# Loại lệnh hoàn thành được ở cabin trong Epic 4 (Epic 5-6 thêm loại khác).
COMPLETABLE_KINDS: frozenset[OrderKind] = frozenset({OrderKind.TRANSFER})
# Trạng thái của lệnh hiện ở cabin (R1).
CABIN_STATUSES: frozenset[OrderStatus] = frozenset(
    {OrderStatus.RELEASED, OrderStatus.IN_PROGRESS, OrderStatus.SUSPENDED},
)
# Số lệnh kế tiếp xem trước ở cabin, dưới lệnh hiện tại.
CABIN_NEXT_COUNT = 3


class CabinOutcome(StrEnum):
    """Kết quả 200 của thao tác cabin: bắt đầu đạt (`STARTED`), bắt đầu không đạt kiểm
    lại nên lệnh tạm dừng (`SUSPENDED`), hoàn thành (`DONE`)."""

    STARTED = "STARTED"
    SUSPENDED = "SUSPENDED"
    DONE = "DONE"


@dataclass(frozen=True, slots=True)
class CabinGuard:
    """Giá trị bảo vệ của thao tác cabin (AD-9): ô đích (`target_version`) và RTG mà
    Lái RTG đang thấy. Lệch với lệnh lúc ghi thì 409 `TARGET_CHANGED`."""

    target_version: int
    rtg_id: int | None

    def matches(self, *, target_version: int, rtg_id: int | None) -> bool:
        return self.target_version == target_version and self.rtg_id == rtg_id


def start_error(current: OrderStatus) -> str | None:
    """Bắt đầu chỉ từ `RELEASED`; còn lại câu 409 `INVALID_TRANSITION` nêu hai trạng
    thái."""
    current = OrderStatus(current)
    if current is OrderStatus.RELEASED:
        return None
    return INVALID_TRANSITION.format(
        current=current.label,
        target=OrderStatus.IN_PROGRESS.label,
    )


def complete_error(current: OrderStatus) -> str | None:
    """Hoàn thành chỉ từ `IN_PROGRESS`; còn lại câu 409 `INVALID_TRANSITION` nêu hai
    trạng thái."""
    current = OrderStatus(current)
    if current is OrderStatus.IN_PROGRESS:
        return None
    return INVALID_TRANSITION.format(
        current=current.label,
        target=OrderStatus.DONE.label,
    )


def complete_kind_error(kind: OrderKind) -> str | None:
    """Loại lệnh chưa hoàn thành được ở cabin (mọi loại trừ `TRANSFER` ở Epic 4): câu
    409 `INVALID_TRANSITION`; None khi được."""
    kind = OrderKind(kind)
    if kind in COMPLETABLE_KINDS:
        return None
    return COMPLETE_KIND_UNSUPPORTED.format(kind=kind.label)


def release_error(current: OrderStatus) -> str | None:
    """Phát hành chỉ từ `PLANNING`/`PENDING_APPROVAL`; còn lại câu 409
    `INVALID_TRANSITION` nêu hai trạng thái."""
    current = OrderStatus(current)
    if current in UNRELEASED:
        return None
    return INVALID_TRANSITION.format(
        current=current.label,
        target=OrderStatus.RELEASED.label,
    )


# ---------------------------------------------------------------------------
# Chọn RTG (story 4.2 phần B, AD-9).
# ---------------------------------------------------------------------------

# Loại lệnh làm việc ở block nguồn (container đang nằm); còn lại ở block đích.
SOURCE_BLOCK_KINDS: frozenset[OrderKind] = frozenset(
    {OrderKind.LOAD, OrderKind.YARD_OUT, OrderKind.RESHUFFLE, OrderKind.TRANSFER},
)


def work_block[B](kind: OrderKind, *, source: B | None, target: B | None) -> B | None:
    """Block làm việc: block nguồn cho `LOAD`/`YARD_OUT`/`RESHUFFLE`/`TRANSFER`, block
    đích cho `DISCHARGE`/`YARD_IN`; None khi lệnh không có block đó."""
    return source if OrderKind(kind) in SOURCE_BLOCK_KINDS else target


def pick_rtg[B](  # noqa: PLR0913 (đủ dữ kiện của một lần chọn, gọi bằng tên)
    kind: OrderKind,
    *,
    source: B | None,
    target: B | None,
    block_rtgs: Mapping[B, tuple[int | None, EquipmentStatus | None]],
    current: int | None,
    pinned: bool,
) -> int | None:
    """RTG của lệnh (AD-9).

    - Lệnh `pinned` (Điều độ gán tay) giữ nguyên `current`.
    - Còn lại: RTG phụ trách block làm việc (`work_block`) nếu RTG đó `ACTIVE`; không
      có block làm việc, block không có RTG, hay RTG đang bảo trì thì None.
    `block_rtgs`: block → (id RTG phụ trách hoặc None, trạng thái RTG hoặc None).
    """
    if pinned:
        return current
    block = work_block(kind, source=source, target=target)
    if block is None:
        return None
    rtg_id, status = block_rtgs.get(block, (None, None))
    if rtg_id is None or status is None:
        return None
    if EquipmentStatus(status) is not EquipmentStatus.ACTIVE:
        return None
    return rtg_id
