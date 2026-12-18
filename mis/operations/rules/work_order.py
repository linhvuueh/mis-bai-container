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
  lõi tạm dừng, vào `RELEASED` chỉ qua phát hành (`release_error`; ngoại lệ duy nhất:
  "Chuyển RTG" của lệnh đã bắt đầu, `restarted_state`); chuyển tới
  `RELEASED → IN_PROGRESS` / `IN_PROGRESS → DONE` chỉ qua lõi bắt đầu / hoàn thành của
  cabin (`start_error`, `complete_error`, `complete_kind_error`; story 4.5). Gỡ hết lý
  do tạm dừng thì lệnh về `suspended_from` (có thể là `IN_PROGRESS`), không qua cabin.
- `work_block`, `pick_rtg`: block làm việc và RTG của lệnh.

Story 4.7 phần A: mã lý do sự cố `INCIDENT_*` (`IncidentKind`, `clean_incident_note`,
`incident_reason`, `incident_error`); mục "Cần xử lý" (`attention_of`: loại, hành động
theo `CHOOSE_SLOT_CODES`/`OPEN_MAP_CODES`); lệnh hiện tại của cabin
(`cabin_current_index`).

Story 4.8 phần A: luật "Sửa ô đích" (`retarget_error`: mọi lệnh chưa kết thúc có ô đích
trong bãi; `choose_slot_reasons` là các lý do được gỡ), "Chuyển RTG"
(`reassign_error` và các câu lỗi), "Đã xem" (`TARGET_NOT_ACKED_MESSAGE`,
`RECORDS_TARGET_CHANGE`). Lệnh đã bắt đầu chỉ chuyển RTG được khi là lệnh dỡ tàu, hạ
bãi có ô đích ở block RTG hiện tại không phụ trách (`started_outside_rtg`,
`ReassignMode`, `restarted_state`).

Story 4.10: tập lệnh cần tính lại RTG khi RTG chuyển bảo trì, về hoạt động hoặc đổi
block phụ trách (`RtgEvent`, `RtgRecompute`, `needs_rtg_recompute`; `not_started`,
`released_not_started`).

Story 4.11 phần A: hoàn tác "Hoàn thành" ở cabin (`UNDOABLE_KINDS`, `undo_error` cho
điều kiện 1-5; `transition_error(..., undo=True)` mở đúng các cặp `UNDO_ONLY`).

Story 5.11 phần A: hoàn tác "Xác nhận gate-in" (`gate_undo_order_error`: lệnh cổng chưa
bắt đầu, không lệnh đảo phục vụ nó đã bắt đầu).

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
from mis.common.rules.reason import REASON_MAX_LENGTH
from mis.common.rules.reason import check_reason

if TYPE_CHECKING:
    from collections.abc import Collection
    from collections.abc import Iterable
    from collections.abc import Mapping
    from collections.abc import Sequence
    from datetime import datetime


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

# Chuyển ngược chỉ đi được qua hoàn tác (AD-11, story 4.11); đường thường từ chối. Ngoại
# lệ duy nhất: "Chuyển RTG" của lệnh đã bắt đầu đưa `IN_PROGRESS` về `RELEASED`
# (`restarted_state`), không qua `transition_error`.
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


UNDO_PATH_ONLY = (
    "Lệnh đang ở trạng thái {current}; hoàn tác không chuyển sang {target} được."
)


def transition_error(  # noqa: PLR0911 (mỗi nhánh của bảng chuyển một câu trả)
    current: OrderStatus,
    target: OrderStatus,
    *,
    suspended_from: OrderStatus | None = None,
    undo: bool = False,
) -> str | None:
    """Câu tiếng Việt khi chuyển `current → target` không hợp lệ ở đường thường; None
    khi hợp lệ.

    `undo` (story 4.11, lõi hoàn tác): chỉ đúng các cặp trong `UNDO_ONLY` hợp lệ; mọi
    cặp khác bị từ chối (`UNDO_PATH_ONLY`).

    - Đường chính: `PLANNING → PENDING_APPROVAL | RELEASED`, `PENDING_APPROVAL →
      RELEASED`, `RELEASED → IN_PROGRESS → DONE`.
    - `RELEASED | IN_PROGRESS → SUSPENDED`; `SUSPENDED → X` chỉ khi `X =
      suspended_from`.
    - Mọi trạng thái chưa `DONE` (và chưa `CANCELLED`) `→ CANCELLED`.
    - `IN_PROGRESS → RELEASED`, `DONE → IN_PROGRESS` chỉ qua hoàn tác: từ chối. "Chuyển
      RTG" của lệnh đã bắt đầu về `RELEASED` bằng `restarted_state`, không hỏi hàm này.
    """
    current = OrderStatus(current)
    target = OrderStatus(target)
    labels = {"current": current.label, "target": target.label}
    if undo:
        if (current, target) in UNDO_ONLY:
            return None
        return UNDO_PATH_ONLY.format(**labels)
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
    (`HELD`), bị đè (`BURIED`), lan từ lệnh gốc (`CASCADE`), vi phạm HC (`HC_1`…), sự
    cố Lái RTG báo ở cabin (`INCIDENT_*`, story 4.7; ghi chú ở `params.note`), không
    còn ô hợp lệ cho container (`NO_FEASIBLE_SLOT`, story 5.4 phần A: lý do MIS tự hủy
    lệnh cổng khi áp dụng job không giữ được ô)."""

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
    INCIDENT_SLOT_TAKEN = "INCIDENT_SLOT_TAKEN"
    INCIDENT_WRONG_POSITION = "INCIDENT_WRONG_POSITION"
    INCIDENT_OTHER = "INCIDENT_OTHER"
    NO_FEASIBLE_SLOT = "NO_FEASIBLE_SLOT"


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


def is_held(
    status: OrderStatus,
    blocked: Reason | None,
    suspended: Iterable[Reason],
) -> bool:
    """Lệnh đang "Bị giữ" vì container chưa đủ điều kiện (D5 `held`, D7
    `load_order.held`; story 6.5): chưa phát hành mà `blocked_reason` mã `HELD`, hoặc
    đang tạm dừng mà có mục `suspend_reasons` mã `HELD` (đã phát hành rồi container bị
    giữ)."""
    if status in UNRELEASED:
        return blocked is not None and ReasonCode(blocked.code) is ReasonCode.HELD
    if status is OrderStatus.SUSPENDED:
        return any(ReasonCode(reason.code) is ReasonCode.HELD for reason in suspended)
    return False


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
# 409 `INVALID_TRANSITION`: loại lệnh chưa hoàn thành được ở cabin; `{kinds}` là nhãn
# các loại trong `COMPLETABLE_KINDS` (`complete_kind_error` dựng, theo thứ tự `OrderKind`).
COMPLETE_KIND_UNSUPPORTED = (
    "Lệnh {kind} chưa hoàn thành được ở cabin; hiện chỉ hỗ trợ lệnh {kinds}."
)
# Loại lệnh hoàn thành được ở cabin: dời container (Epic 4), hạ bãi từ cổng (story 5.4
# phần A), đảo chuyển (story 5.6 phần A), lấy ra cho xe lấy hàng (story 5.7 phần A), dỡ
# tàu (story 6.4 phần A), xếp tàu (story 6.5 phần A). Từ story 6.5 mọi loại lệnh đều
# hoàn thành được; câu 409 ở trên giữ cho loại lệnh thêm sau này.
COMPLETABLE_KINDS: frozenset[OrderKind] = frozenset(
    {
        OrderKind.TRANSFER,
        OrderKind.YARD_IN,
        OrderKind.RESHUFFLE,
        OrderKind.YARD_OUT,
        OrderKind.DISCHARGE,
        OrderKind.LOAD,
    },
)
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
    """Loại lệnh chưa hoàn thành được ở cabin (ngoài `COMPLETABLE_KINDS`): câu 409
    `INVALID_TRANSITION`; None khi được."""
    kind = OrderKind(kind)
    if kind in COMPLETABLE_KINDS:
        return None
    labels = [item.label for item in OrderKind if item in COMPLETABLE_KINDS]
    kinds = (
        f"{', '.join(labels[:-1])} và {labels[-1]}" if len(labels) > 1 else "".join(labels)
    )
    return COMPLETE_KIND_UNSUPPORTED.format(kind=kind.label, kinds=kinds)


# ---------------------------------------------------------------------------
# Hoàn tác "Hoàn thành" ở cabin (story 4.11 phần A; AD-11, UX-DR36).
# ---------------------------------------------------------------------------

# Loại lệnh hoàn tác được ở cabin: hoàn thành bằng một lần dời (`MOVE`), không đổi giai
# đoạn container `[GIẢ ĐỊNH — cần người dùng xác nhận]`. Lệnh `PLACE`/`REMOVE` (hạ bãi,
# dỡ tàu, lấy ra, xếp tàu) kéo theo giai đoạn, lượt xe, kế hoạch tàu: không hoàn tác
# ở v1.
UNDOABLE_KINDS: frozenset[OrderKind] = frozenset(
    {OrderKind.TRANSFER, OrderKind.RESHUFFLE},
)
UNDO_NOT_DONE = (
    "Lệnh đang ở trạng thái {current}; chỉ hoàn tác được lệnh vừa Hoàn thành."
)
UNDO_KIND_REFUSED = "Loại lệnh này không hoàn tác được ở cabin."
UNDO_NO_ORIGINAL = "Không tìm thấy lần Hoàn thành của lệnh để hoàn tác."
UNDO_ALREADY_REVERSED = "Lần Hoàn thành này đã được hoàn tác."
UNDO_NOT_COMPLETER = "Chỉ người đã hoàn thành lệnh mới hoàn tác được."
UNDO_WINDOW_PASSED = "Đã quá thời gian hoàn tác."
UNDO_DEPENDENT_STARTED = "Lệnh {code} chờ lệnh này đã bắt đầu; không hoàn tác được."
UNDO_RTG_BUSY = "{rtg} đang làm lệnh {code}; không hoàn tác được."


@dataclass(frozen=True, slots=True)
class UndoOriginal:
    """Sự kiện gốc của lần "Hoàn thành" (OperationEvent `MOVE`, `cause = ORDER`): ai
    bấm (`actor_id`), lúc nào (`occurred_at`, đồng hồ hệ thống), đã bị bù chưa."""

    actor_id: int | None
    occurred_at: datetime
    reversed: bool


@dataclass(frozen=True, slots=True)
class UndoDependent:
    """Một lệnh phụ thuộc lệnh sắp hoàn tác (`OrderDependency.depends_on`)."""

    code: str
    status: OrderStatus
    suspended_from: OrderStatus | None


def undo_error(  # noqa: PLR0911, PLR0913 (mỗi điều kiện một câu; đủ dữ kiện, gọi bằng tên)
    current: OrderStatus,
    kind: OrderKind,
    *,
    original: UndoOriginal | None,
    actor_id: int | None,
    now: datetime,
    window_seconds: int,
    dependents: Iterable[UndoDependent],
) -> str | None:
    """Câu 409 `UNDO_NOT_ALLOWED` của điều kiện 1-5 của hoàn tác, kiểm theo thứ tự;
    None khi đạt (phần "chưa ai chạm" do `yard` kiểm sau khi khóa block):
    1. lệnh ở `DONE`, loại trong `UNDOABLE_KINDS`;
    2. có sự kiện gốc và nó chưa bị bù;
    3. người gọi (`actor_id`) là người đã hoàn thành (tác nhân của sự kiện gốc);
    4. `now - occurred_at ≤ window_seconds`;
    5. không lệnh nào phụ thuộc lệnh này đã bắt đầu (`IN_PROGRESS`, `DONE`, hay
       `SUSPENDED` tạm dừng khi đang làm).
    """
    current = OrderStatus(current)
    if current is not OrderStatus.DONE:
        return UNDO_NOT_DONE.format(current=current.label)
    if OrderKind(kind) not in UNDOABLE_KINDS:
        return UNDO_KIND_REFUSED
    if original is None:
        return UNDO_NO_ORIGINAL
    if original.reversed:
        return UNDO_ALREADY_REVERSED
    if actor_id is None or original.actor_id != actor_id:
        return UNDO_NOT_COMPLETER
    if (now - original.occurred_at).total_seconds() > window_seconds:
        return UNDO_WINDOW_PASSED
    for dependent in dependents:
        status = OrderStatus(dependent.status)
        if status is OrderStatus.DONE or started(status, dependent.suspended_from):
            return UNDO_DEPENDENT_STARTED.format(code=dependent.code)
    return None


# Hoàn tác "Xác nhận gate-in" (story 5.11 phần A): điều kiện 5-6, kiểm dưới khóa lệnh.
UNDO_GATE_ORDER_STARTED = (
    "Lệnh {code} đang ở trạng thái {current}; chỉ hoàn tác gate-in được khi lệnh cổng "
    "chưa bắt đầu."
)
UNDO_GATE_SERVING_STARTED = (
    "Lệnh đảo {code} phục vụ lệnh cổng đã bắt đầu; không hoàn tác gate-in được."
)
# Lý do (cố định) của nhật ký `WORK_ORDER_CANCEL` khi hủy lệnh cổng vì hoàn tác.
GATE_UNDO_CANCEL_REASON = "Hoàn tác xác nhận gate-in."


def gate_undo_order_error(
    code: str,
    current: OrderStatus,
    suspended_from: OrderStatus | None,
    *,
    serving: Iterable[UndoDependent],
) -> str | None:
    """Câu 409 `UNDO_NOT_ALLOWED` của điều kiện 5-6 của hoàn tác gate-in; None khi đạt:
    5. lệnh cổng chưa bắt đầu và chưa kết thúc (`RELEASED`, `PLANNING` của lệnh lấy ra
       bị đè chờ đảo, `SUSPENDED` không phải tạm dừng khi đang làm);
    6. không lệnh `RESHUFFLE` nào phục vụ nó (`serving`) đã bắt đầu (`IN_PROGRESS`,
       `DONE`, `SUSPENDED` tạm dừng khi đang làm)."""
    current = OrderStatus(current)
    if current in TERMINAL or started(current, suspended_from):
        return UNDO_GATE_ORDER_STARTED.format(code=code, current=current.label)
    for order in serving:
        status = OrderStatus(order.status)
        if status is OrderStatus.DONE or started(status, order.suspended_from):
            return UNDO_GATE_SERVING_STARTED.format(code=order.code)
    return None


def cabin_current_index(
    items: Sequence[tuple[OrderStatus, OrderStatus | None]],
) -> int:
    """Vị trí lệnh hiện tại của cabin trong danh sách lệnh của RTG (theo thứ tự hàng
    đợi; mỗi mục là (trạng thái, `suspended_from`); story 4.7):
    1. lệnh `IN_PROGRESS`;
    2. không có thì lệnh `SUSPENDED` tạm dừng khi đang làm (`suspended_from =
       IN_PROGRESS`);
    3. không có nữa thì lệnh đầu tiên không ở `SUSPENDED` (lệnh độc lập kế tiếp lên
       đầu);
    4. mọi lệnh đều `SUSPENDED` (hoặc danh sách rỗng) thì 0."""
    states = [
        (OrderStatus(status), None if source is None else OrderStatus(source))
        for status, source in items
    ]
    rules = (
        lambda status, _: status is OrderStatus.IN_PROGRESS,
        lambda status, source: (
            status is OrderStatus.SUSPENDED and source is OrderStatus.IN_PROGRESS
        ),
        lambda status, _: status is not OrderStatus.SUSPENDED,
    )
    for rule in rules:
        for index, (status, source) in enumerate(states):
            if rule(status, source):
                return index
    return 0


# ---------------------------------------------------------------------------
# Báo sự cố ở cabin, "Cần xử lý", chọn ô mới (story 4.7 phần A; FR-15, AD-9).
# ---------------------------------------------------------------------------


class IncidentKind(StrEnum):
    """Loại sự cố Lái RTG báo ở cabin `[GIẢ ĐỊNH]`."""

    SLOT_TAKEN = "SLOT_TAKEN"
    WRONG_POSITION = "WRONG_POSITION"
    OTHER = "OTHER"


INCIDENT_REASONS: Mapping[IncidentKind, ReasonCode] = MappingProxyType(
    {
        IncidentKind.SLOT_TAKEN: ReasonCode.INCIDENT_SLOT_TAKEN,
        IncidentKind.WRONG_POSITION: ReasonCode.INCIDENT_WRONG_POSITION,
        IncidentKind.OTHER: ReasonCode.INCIDENT_OTHER,
    },
)
# Trường lỗi 422 và khóa trong `params` của lý do sự cố.
NOTE = "note"
NOTE_MAX_LENGTH = REASON_MAX_LENGTH
NOTE_REQUIRED = "Cần ghi chú cho sự cố Khác."


def clean_incident_note(kind: IncidentKind, note: str | None) -> tuple[str, list[str]]:
    """Ghi chú của sự cố đã bỏ khoảng trắng đầu/cuối, kèm lỗi (422 ở `note`): `OTHER`
    bắt buộc ghi chú; mọi loại tối đa `NOTE_MAX_LENGTH` ký tự, không ký tự NUL."""
    text = (note or "").strip()
    if not text:
        return text, [NOTE_REQUIRED] if IncidentKind(kind) is IncidentKind.OTHER else []
    return text, check_reason(text)


def incident_reason(kind: IncidentKind, note: str) -> Reason:
    """Lý do tạm dừng của một sự cố (`root` để `suspend_core` điền)."""
    return Reason(code=INCIDENT_REASONS[IncidentKind(kind)], params={NOTE: note})


def incident_error(current: OrderStatus) -> str | None:
    """Báo sự cố chỉ cho lệnh `RELEASED`/`IN_PROGRESS`; còn lại câu 409
    `INVALID_TRANSITION` nêu hai trạng thái."""
    current = OrderStatus(current)
    if current in SUSPENDABLE:
        return None
    return INVALID_TRANSITION.format(
        current=current.label,
        target=OrderStatus.SUSPENDED.label,
    )


# 409 `INVALID_TRANSITION`: lệnh đưa container ra khỏi bãi (`LOAD`, `YARD_OUT`) không có
# ô đích trong bãi.
INCIDENT_NO_TARGET = (
    "Lệnh {kind} không có ô đích trong bãi; không báo được sự cố Ô đích đã có "
    "container."
)


def incident_kind_error(kind: OrderKind, incident: IncidentKind) -> str | None:
    """Sự cố "Ô đích đã có container" chỉ cho loại lệnh có ô đích trong bãi
    (`NEEDS_TARGET`); còn lại câu 409 `INVALID_TRANSITION`."""
    kind = OrderKind(kind)
    if IncidentKind(incident) is IncidentKind.SLOT_TAKEN and kind not in NEEDS_TARGET:
        return INCIDENT_NO_TARGET.format(kind=kind.label)
    return None


# Lý do "Tiếp tục lệnh" gỡ được (retro Epic 6 B4): sự cố "Khác" do người xử lý xong
# ngoài hiện trường, không gắn với ô đích hay container nào để hệ thống tự biết.
RESUMABLE_CODES: frozenset[ReasonCode] = frozenset({ReasonCode.INCIDENT_OTHER})
NOT_RESUMABLE = "Lệnh không tạm dừng vì sự cố Khác; không tiếp tục tay được."


def resumable_reasons(reasons: Iterable[Reason]) -> tuple[Reason, ...]:
    """Các lý do "Tiếp tục lệnh" gỡ được (mã thuộc `RESUMABLE_CODES`)."""
    return tuple(reason for reason in reasons if reason.code in RESUMABLE_CODES)


def resume_error(current: OrderStatus, reasons: Iterable[Reason]) -> str | None:
    """ "Tiếp tục lệnh" chỉ cho lệnh `SUSPENDED` có lý do gỡ được; còn lại câu 409
    `INVALID_TRANSITION`."""
    if OrderStatus(current) is OrderStatus.SUSPENDED and resumable_reasons(reasons):
        return None
    return NOT_RESUMABLE


class AttentionKind(StrEnum):
    """Loại mục "Cần xử lý": lệnh tạm dừng vì lý do riêng, lệnh bị chặn lúc phát
    hành, lệnh đã phát hành chưa có RTG."""

    SUSPENDED = "SUSPENDED"
    BLOCKED = "BLOCKED"
    NO_RTG = "NO_RTG"


class AttentionAction(StrEnum):
    """Hành động duy nhất của một mục "Cần xử lý" (UX-DR52 `[GIẢ ĐỊNH]`)."""

    CHOOSE_SLOT = "CHOOSE_SLOT"
    OPEN_MAP = "OPEN_MAP"
    OPEN_QUEUE = "OPEN_QUEUE"


# Thứ tự nhóm của "Cần xử lý" (và thứ tự ưu tiên khi một lệnh rơi vào nhiều loại).
ATTENTION_RANK: Mapping[AttentionKind, int] = MappingProxyType(
    {AttentionKind.SUSPENDED: 0, AttentionKind.BLOCKED: 1, AttentionKind.NO_RTG: 2},
)
# Lý do riêng gỡ được bằng "Chọn ô mới" (ô đích có vấn đề); lý do còn lại cần xem trên
# sơ đồ bãi (container, không phải ô đích). Hai tập phủ mọi mã trừ `CASCADE`.
CHOOSE_SLOT_CODES: frozenset[ReasonCode] = frozenset(
    {
        ReasonCode.INCIDENT_SLOT_TAKEN,
        ReasonCode.INCIDENT_OTHER,
        ReasonCode.NO_FEASIBLE_SLOT,
    }
    | {code for code in ReasonCode if code.value.startswith("HC_")},
)
OPEN_MAP_CODES: frozenset[ReasonCode] = frozenset(
    {ReasonCode.INCIDENT_WRONG_POSITION, ReasonCode.HELD, ReasonCode.BURIED},
)


@dataclass(frozen=True, slots=True)
class Attention:
    """Một mục "Cần xử lý" của một lệnh: loại, hành động, và các lý do để dựng câu
    (lý do quyết định hành động đứng đầu; rỗng với `NO_RTG`)."""

    kind: AttentionKind
    action: AttentionAction
    reasons: tuple[Reason, ...]


def attention_of(
    status: OrderStatus,
    *,
    kind: OrderKind,
    rtg_id: int | None,
    blocked: Reason | None,
    reasons: Sequence[Reason],
) -> Attention | None:
    """Mục "Cần xử lý" của một lệnh đang hoạt động; None khi lệnh không cần xử lý. Một
    lệnh tối đa một mục, ưu tiên `SUSPENDED` > `BLOCKED` > `NO_RTG`:
    - `SUSPENDED`: lệnh tạm dừng có ít nhất một lý do không phải `CASCADE` (lệnh chỉ
      dừng theo lệnh khác không thành mục riêng). Hành động `CHOOSE_SLOT` khi có lý do
      thuộc `CHOOSE_SLOT_CODES`, không thì `OPEN_MAP`; loại lệnh không có ô đích trong
      bãi (ngoài `NEEDS_TARGET`) thì `OPEN_QUEUE` thay cho `CHOOSE_SLOT`.
    - `BLOCKED`: lệnh chưa phát hành có `blocked_reason` khác `CASCADE`; `OPEN_QUEUE`.
    - `NO_RTG`: lệnh đã phát hành (`RELEASED`/`IN_PROGRESS`/`SUSPENDED`) chưa có RTG;
      `OPEN_QUEUE`. Lệnh chưa phát hành chưa được chọn RTG nên không tính."""
    status = OrderStatus(status)
    own = [reason for reason in reasons if reason.code is not ReasonCode.CASCADE]
    if status is OrderStatus.SUSPENDED and own:
        choose = [reason for reason in own if reason.code in CHOOSE_SLOT_CODES]
        rest = [reason for reason in own if reason.code not in CHOOSE_SLOT_CODES]
        action = AttentionAction.CHOOSE_SLOT if choose else AttentionAction.OPEN_MAP
        if choose and OrderKind(kind) not in NEEDS_TARGET:
            action = AttentionAction.OPEN_QUEUE
        return Attention(AttentionKind.SUSPENDED, action, (*choose, *rest))
    if (
        status in UNRELEASED
        and blocked is not None
        and blocked.code is not ReasonCode.CASCADE
    ):
        return Attention(AttentionKind.BLOCKED, AttentionAction.OPEN_QUEUE, (blocked,))
    if status in TAKES_SUSPEND_REASONS and rtg_id is None:
        return Attention(AttentionKind.NO_RTG, AttentionAction.OPEN_QUEUE, ())
    return None


# 409 `INVALID_TRANSITION` của "Sửa ô đích" (story 4.8 phần A; thay luật "Chọn ô mới"
# chỉ cho lệnh tạm dừng của 4.7).
RETARGET_ENDED = "Lệnh đang ở trạng thái {current}; không sửa ô đích được."
RETARGET_NO_TARGET = "Lệnh {kind} không có ô đích trong bãi; không sửa ô đích được."


def choose_slot_reasons(reasons: Iterable[Reason]) -> tuple[Reason, ...]:
    """Các lý do "Sửa ô đích" gỡ được (mã thuộc `CHOOSE_SLOT_CODES`)."""
    return tuple(reason for reason in reasons if reason.code in CHOOSE_SLOT_CODES)


def retarget_error(current: OrderStatus, *, kind: OrderKind) -> str | None:
    """ "Sửa ô đích" (và bộ chọn ô của nó; story 4.8 phần A) cho mọi lệnh chưa kết thúc
    (không `DONE`/`CANCELLED`) có loại thuộc `NEEDS_TARGET`; còn lại câu 409
    `INVALID_TRANSITION`. Lệnh tạm dừng vì lý do không thuộc ô đích (vd. `HELD`) vẫn
    sửa ô được và vẫn tạm dừng."""
    current = OrderStatus(current)
    if current in TERMINAL:
        return RETARGET_ENDED.format(current=current.label)
    kind = OrderKind(kind)
    if kind not in NEEDS_TARGET:
        return RETARGET_NO_TARGET.format(kind=kind.label)
    return None


# "Hủy lệnh" (retro Epic 5 A2): lệnh cổng của xe đã vào cổng không hủy được. Hủy thì
# container kẹt `EXPECTED` (hạ hàng) hay lượt kẹt `PICKUP_NOT_DONE` (lấy hàng), giao
# dịch không bao giờ đóng.
CANCEL_GATED_IN = "Xe của lệnh này đã vào cổng nên không hủy được lệnh."


def cancel_error(
    current: OrderStatus,
    *,
    origin: OrderOrigin,
    gated_in: bool,
) -> str | None:
    """Câu 409 `INVALID_TRANSITION` khi hủy lệnh `origin=GATE` chưa kết thúc mà xe đã
    vào cổng (`gated_in`: `WorkOrder.gated_in_at` có giá trị); còn lại None (lệnh đã
    kết thúc để luật chuyển trạng thái báo câu của nó)."""
    if OrderStatus(current) in TERMINAL:
        return None
    if OrderOrigin(origin) is OrderOrigin.GATE and gated_in:
        return CANCEL_GATED_IN
    return None


# "Chuyển RTG" (story 4.8 phần A): lệnh đã bắt đầu giữ RTG, trừ lệnh dỡ tàu, hạ bãi có ô
# đích ở block RTG không phụ trách (`started_outside_rtg`); lệnh đã kết thúc không đổi.
REASSIGN_REFUSED = "Lệnh đang ở trạng thái {current}; không chuyển RTG được."
# 409 `INVALID_TRANSITION`: RTG đích không `ACTIVE`; RTG đích là RTG hiện tại.
RTG_NOT_ACTIVE = "{rtg} không hoạt động."
REASSIGN_SAME_RTG = "Lệnh đã ở {rtg}."
# 422 ở `rtg_id`: id không có, hoặc thiết bị không phải RTG.
RTG_ID = "rtg_id"
RTG_MISSING = "Không có RTG này."
NOT_AN_RTG = "{code} không phải RTG."


REASSIGN_STARTED = (
    "Lệnh tạm dừng khi đang làm (container có thể đang trên RTG); không chuyển RTG "
    "được."
)


class ReassignMode(StrEnum):
    """ "Chuyển RTG" của một lệnh lúc này: được (`ALLOWED`), được nhưng lệnh về lại "Đã
    phát hành" để lái RTG mới bấm "Bắt đầu" (`RESTART`), không được (`LOCKED`)."""

    ALLOWED = "ALLOWED"
    RESTART = "RESTART"
    LOCKED = "LOCKED"


def started(current: OrderStatus, suspended_from: OrderStatus | None) -> bool:
    """Lệnh đã bắt đầu và chưa kết thúc: `IN_PROGRESS`, hoặc `SUSPENDED` tạm dừng khi
    đang làm (`suspended_from = IN_PROGRESS`)."""
    current = OrderStatus(current)
    if current is OrderStatus.IN_PROGRESS:
        return True
    return (
        current is OrderStatus.SUSPENDED
        and suspended_from is not None
        and OrderStatus(suspended_from) is OrderStatus.IN_PROGRESS
    )


def started_outside_rtg(
    current: OrderStatus,
    suspended_from: OrderStatus | None,
    *,
    kind: OrderKind,
    target_block: str | None,
    rtg_blocks: Collection[str] | None,
) -> bool:
    """Lệnh làm việc ở block đích (`DISCHARGE`, `YARD_IN`) đã bắt đầu mà RTG hiện tại
    không phụ trách block của ô đích: bộ chọn ô cảnh báo, và Điều độ chuyển RTG được.
    `rtg_blocks`: mã các block RTG hiện tại phụ trách; None khi lệnh chưa có RTG."""
    return (
        started(current, suspended_from)
        and OrderKind(kind) not in SOURCE_BLOCK_KINDS
        and target_block is not None
        and rtg_blocks is not None
        and target_block not in rtg_blocks
    )


def reassign_error(
    current: OrderStatus,
    suspended_from: OrderStatus | None = None,
    *,
    outside_rtg: bool = False,
) -> str | None:
    """ "Chuyển RTG" cho lệnh chưa bắt đầu và chưa kết thúc (`not_started`), và cho lệnh
    đã bắt đầu khi `outside_rtg` (`started_outside_rtg`). Còn lại (lệnh đã kết thúc,
    lệnh khác đã bắt đầu: RTG giữ lệnh) thì câu 409 `INVALID_TRANSITION`."""
    if not_started(current, suspended_from):
        return None
    current = OrderStatus(current)
    if not started(current, suspended_from):
        return REASSIGN_REFUSED.format(current=current.label)
    if outside_rtg:
        return None
    if current is OrderStatus.SUSPENDED:
        return REASSIGN_STARTED
    return REASSIGN_REFUSED.format(current=current.label)


def reassign_mode(
    current: OrderStatus,
    suspended_from: OrderStatus | None,
    *,
    outside_rtg: bool,
) -> ReassignMode:
    """Nút "Chuyển RTG" của Hàng đợi, cùng luật với `reassign_error`."""
    if reassign_error(current, suspended_from, outside_rtg=outside_rtg) is not None:
        return ReassignMode.LOCKED
    if started(current, suspended_from):
        return ReassignMode.RESTART
    return ReassignMode.ALLOWED


def restarted_state(
    current: OrderStatus,
    suspended_from: OrderStatus | None,
) -> SuspensionState:
    """Trạng thái của lệnh đã bắt đầu sau khi chuyển RTG: `IN_PROGRESS` về `RELEASED`;
    `SUSPENDED` vẫn tạm dừng, hết lý do thì về `RELEASED`. Chỉ "Chuyển RTG" đi đường
    này (`transition_error` vẫn từ chối `IN_PROGRESS → RELEASED`). Lệnh chưa bắt đầu hay
    đã kết thúc là lỗi lập trình (ValueError)."""
    if not started(current, suspended_from):
        msg = f"Lệnh {current} (từ {suspended_from}) chưa bắt đầu hoặc đã kết thúc."
        raise ValueError(msg)
    if OrderStatus(current) is OrderStatus.SUSPENDED:
        return SuspensionState(OrderStatus.SUSPENDED, OrderStatus.RELEASED)
    return SuspensionState(OrderStatus.RELEASED, None)


# 409 `TARGET_NOT_ACKED`: "Hoàn thành" khi còn lần đổi ô đích Lái RTG chưa bấm "Đã xem".
TARGET_NOT_ACKED_MESSAGE = 'Ô đích đã đổi. Bấm "Đã xem" trước khi hoàn thành.'
# Lệnh ở các trạng thái này mà ô đích đổi thì ghi `target_change` (Lái RTG có thể đã
# thấy ô cũ trên cabin).
RECORDS_TARGET_CHANGE: frozenset[OrderStatus] = CABIN_STATUSES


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


# ---------------------------------------------------------------------------
# Tính lại RTG khi RTG đổi trạng thái hoặc đổi block phụ trách (story 4.10, AD-9).
# ---------------------------------------------------------------------------


class RtgEvent(StrEnum):
    """Sự kiện làm tính lại RTG: RTG chuyển bảo trì, RTG về hoạt động, đổi RTG phụ
    trách block."""

    MAINTENANCE = "MAINTENANCE"
    ACTIVE = "ACTIVE"
    BLOCKS = "BLOCKS"


@dataclass(frozen=True, slots=True)
class RtgRecompute:
    """Phạm vi một lần tính lại: sự kiện, RTG đổi trạng thái (`MAINTENANCE`,
    `ACTIVE`), và tập block liên quan: block RTG đó phụ trách (`ACTIVE`) hoặc các block
    đổi RTG (`BLOCKS`)."""

    event: RtgEvent
    rtg_id: int | None = None
    blocks: frozenset[int] = frozenset()


def not_started(current: OrderStatus, suspended_from: OrderStatus | None) -> bool:
    """Lệnh chưa bắt đầu và chưa kết thúc: `PLANNING`, `PENDING_APPROVAL`, `RELEASED`,
    `SUSPENDED` tạm dừng khi chưa làm. Lệnh đã bắt đầu (`started`) giữ RTG khi MIS tính
    lại RTG, kể cả lúc Điều độ chuyển RTG của nó được (`started_outside_rtg`)."""
    return OrderStatus(current) not in TERMINAL and not started(current, suspended_from)


def released_not_started(
    current: OrderStatus,
    suspended_from: OrderStatus | None,
) -> bool:
    """Lệnh đã phát hành, chưa bắt đầu: `RELEASED`, hoặc `SUSPENDED` có
    `suspended_from = RELEASED`. Lệnh chưa phát hành được chọn RTG lúc phát hành."""
    current = OrderStatus(current)
    if current is OrderStatus.RELEASED:
        return True
    return (
        current is OrderStatus.SUSPENDED
        and suspended_from is not None
        and OrderStatus(suspended_from) is OrderStatus.RELEASED
    )


def plan_cancellable(
    current: OrderStatus,
    suspended_from: OrderStatus | None,
) -> bool:
    """Lệnh bị hủy khi kế hoạch tàu của nó bị hủy hay bị thay (AD-6, story 6.3; story
    6.6 dùng lại): chưa phát hành (`PLANNING`, `PENDING_APPROVAL`), hoặc đã phát hành
    mà chưa bắt đầu (`released_not_started`: `RELEASED`, `SUSPENDED` từ `RELEASED`).
    Lệnh `IN_PROGRESS`, tạm dừng khi đang làm, hay đã kết thúc giữ nguyên."""
    current = OrderStatus(current)
    return current in UNRELEASED or released_not_started(current, suspended_from)


def hand_touched(
    *,
    rtg_pinned: bool,
    target_source: TargetSource | None,
    reasons: Iterable[Reason],
) -> bool:
    """Người đã can thiệp vào lệnh (retro Epic 6 B6): RTG gán tay, ô đích sửa tay, hay
    đang có sự cố Lái RTG báo. Tàu đổi lịch thì lệnh đó không bị thay bằng lệnh mới."""
    return (
        rtg_pinned
        or target_source is TargetSource.MANUAL
        or any(reason.code in INCIDENT_REASONS.values() for reason in reasons)
    )


def needs_rtg_recompute(  # noqa: PLR0913 (đủ dữ kiện của một lệnh, gọi bằng tên)
    scope: RtgRecompute,
    *,
    status: OrderStatus,
    suspended_from: OrderStatus | None,
    rtg_id: int | None,
    pinned: bool,
    work_block: int | None,
) -> bool:
    """Lệnh có thuộc tập cần tính lại RTG của `scope` không.

    - `MAINTENANCE` (RTG X chuyển bảo trì): mọi lệnh chưa bắt đầu (`not_started`) có
      `rtg_id = X`, kể cả lệnh `pinned` (lệnh đó bỏ pin).
    - `ACTIVE` (RTG X về hoạt động): lệnh đã phát hành, chưa bắt đầu
      (`released_not_started`), không `pinned`, chưa có RTG, block làm việc thuộc
      block của X.
    - `BLOCKS` (đổi RTG phụ trách block): lệnh đã phát hành, chưa bắt đầu, không
      `pinned`, block làm việc thuộc các block đổi RTG.
    `work_block`: block làm việc của lệnh (`work_block`); không dùng ở `MAINTENANCE`.
    """
    event = RtgEvent(scope.event)
    if event is RtgEvent.MAINTENANCE:
        return (
            scope.rtg_id is not None
            and rtg_id == scope.rtg_id
            and not_started(status, suspended_from)
        )
    if pinned or not released_not_started(status, suspended_from):
        return False
    if work_block is None or work_block not in scope.blocks:
        return False
    return event is RtgEvent.BLOCKS or rtg_id is None
