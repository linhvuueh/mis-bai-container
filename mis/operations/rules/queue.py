"""Thứ tự hàng đợi tác nghiệp và dòng lý do (story 4.4 phần A; FR-11, UX-DR56).

Tính lúc đọc, không lưu: `order_queue` nhận các lệnh (`QueueItem`), giờ hiện tại
`now`, ngưỡng cut-off (giờ) và múi giờ hiển thị, trả các lệnh đã sắp kèm hạng và một
dòng lý do tiếng Việt. Hàm không đọc đồng hồ hay setting: services truyền vào.

Hạng ưu tiên (`Priority`):
1. `LOAD` có `cut_off - now <= ngưỡng`, kể cả khi đã quá cut-off;
2. lệnh cổng (`YARD_IN`, `YARD_OUT`) có `gated_in_at`;
3. `DISCHARGE`;
4. còn lại.

Trong cùng hạng: hạng 1 theo `cut_off` tăng, hạng 2 theo `gated_in_at` tăng; mọi hạng
cuối cùng theo (`created_at`, id). `RESHUFFLE` có `serves_id` trỏ tới một lệnh trong
danh sách thì đứng ngay trước lệnh đó (chuỗi đảo chuyển: lệnh xa nhất đứng đầu; nhiều
lệnh đảo cho cùng một lệnh thì theo (`created_at`, id)); lệnh được phục vụ không có
trong danh sách thì `RESHUFFLE` xếp theo hạng của chính nó.

`issue_text`: câu tóm tắt `blocked_reason`/`suspend_reasons` của lệnh (nhãn lý do
tiếng Việt theo mã của `work_order.ReasonCode`).

Python thuần: không import django.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from dataclasses import field
from datetime import timedelta
from enum import IntEnum
from typing import TYPE_CHECKING

from mis.operations.rules.work_order import OrderKind
from mis.operations.rules.work_order import OrderStatus
from mis.operations.rules.work_order import ReasonCode

if TYPE_CHECKING:
    from collections.abc import Iterable
    from collections.abc import Sequence
    from datetime import datetime
    from datetime import tzinfo

    from mis.operations.rules.work_order import Attention
    from mis.operations.rules.work_order import Reason


class Priority(IntEnum):
    """Hạng ưu tiên của hàng đợi; số nhỏ đứng trước."""

    CUTOFF = 1
    GATE = 2
    DISCHARGE = 3
    OTHER = 4


# Lệnh cổng: hạng 2 khi xe đã gate-in.
GATE_KINDS: frozenset[OrderKind] = frozenset({OrderKind.YARD_IN, OrderKind.YARD_OUT})

CUTOFF_LEFT = "Cut-off còn {duration}"
CUTOFF_PASSED = "Đã quá cut-off {duration}"
GATED_IN = "Xe đã gate-in {time}"
DISCHARGE_REASON = "Lệnh dỡ tàu"
CREATED_TODAY = "Tạo lúc {time}"
CREATED_OTHER_DAY = "Tạo lúc {time} {day}"
RESHUFFLE_FOR = "Đảo chuyển cho lệnh {code}"
UNDER_A_MINUTE = "dưới 1 phút"

MINUTES_PER_HOUR = 60
SECONDS_PER_MINUTE = 60


@dataclass(frozen=True, slots=True)
class QueueItem:
    """Dữ kiện của một lệnh cho hàng đợi. `cut_off`: cut-off của chuyến tàu của
    container (None khi không có chuyến); `gated_in_at`: lúc xe của lệnh cổng gate-in
    (None khi chưa có). Mọi thời điểm có múi giờ."""

    id: int
    code: str
    kind: OrderKind
    status: OrderStatus
    created_at: datetime
    serves_id: int | None = None
    cut_off: datetime | None = None
    gated_in_at: datetime | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "kind", OrderKind(self.kind))
        object.__setattr__(self, "status", OrderStatus(self.status))


@dataclass(frozen=True, slots=True)
class QueueEntry:
    """Một dòng của hàng đợi: lệnh, hạng (với `RESHUFFLE` đứng trước lệnh nó phục vụ:
    hạng của nhóm đó) và dòng lý do."""

    item: QueueItem
    priority: Priority
    reason: str


def duration_text(seconds: float) -> str:
    """Khoảng thời gian làm tròn xuống theo phút: "4 giờ 20 phút", "35 phút", "6 giờ";
    dưới một phút là "dưới 1 phút"."""
    minutes = int(max(seconds, 0) // SECONDS_PER_MINUTE)
    if minutes < 1:
        return UNDER_A_MINUTE
    hours, minutes = divmod(minutes, MINUTES_PER_HOUR)
    if hours and minutes:
        return f"{hours} giờ {minutes} phút"
    if hours:
        return f"{hours} giờ"
    return f"{minutes} phút"


def priority_of(item: QueueItem, *, now: datetime, cutoff_hours: float) -> Priority:
    """Hạng ưu tiên của một lệnh, không xét chuỗi đảo chuyển."""
    if (
        item.kind is OrderKind.LOAD
        and item.cut_off is not None
        and item.cut_off - now <= timedelta(hours=cutoff_hours)
    ):
        return Priority.CUTOFF
    if item.kind in GATE_KINDS and item.gated_in_at is not None:
        return Priority.GATE
    if item.kind is OrderKind.DISCHARGE:
        return Priority.DISCHARGE
    return Priority.OTHER


def _clock(moment: datetime, tz: tzinfo) -> str:
    return moment.astimezone(tz).strftime("%H:%M")


def _own_reason(
    item: QueueItem,
    priority: Priority,
    *,
    now: datetime,
    tz: tzinfo,
) -> str:
    if priority is Priority.CUTOFF and item.cut_off is not None:
        left = (item.cut_off - now).total_seconds()
        if left >= 0:
            return CUTOFF_LEFT.format(duration=duration_text(left))
        return CUTOFF_PASSED.format(duration=duration_text(-left))
    if priority is Priority.GATE and item.gated_in_at is not None:
        return GATED_IN.format(time=_clock(item.gated_in_at, tz))
    if priority is Priority.DISCHARGE:
        return DISCHARGE_REASON
    created = item.created_at.astimezone(tz)
    if created.date() == now.astimezone(tz).date():
        return CREATED_TODAY.format(time=created.strftime("%H:%M"))
    return CREATED_OTHER_DAY.format(
        time=created.strftime("%H:%M"),
        day=created.strftime("%d/%m"),
    )


def _index(items: Iterable[QueueItem]) -> dict[int, QueueItem]:
    by_id: dict[int, QueueItem] = {}
    for item in items:
        if item.id in by_id:
            msg = f"Lệnh {item.id} có hai lần trong hàng đợi."
            raise ValueError(msg)
        by_id[item.id] = item
    return by_id


def _sort_key(item: QueueItem, priority: Priority) -> tuple[object, ...]:
    """Khóa sắp của một lệnh theo hạng của chính nó: hạng, rồi `cut_off` (hạng 1) hay
    `gated_in_at` (hạng 2), rồi (`created_at`, id)."""
    if priority is Priority.CUTOFF:
        first: object = item.cut_off
    elif priority is Priority.GATE:
        first = item.gated_in_at
    else:
        first = 0
    return (priority, first, item.created_at, item.id)


@dataclass(slots=True)
class _Builder:
    """Dựng hàng đợi: mỗi nhóm là một lệnh gốc cùng các lệnh `RESHUFFLE` đi kèm (đệ
    quy), lệnh đi kèm đứng trước lệnh nó phục vụ."""

    by_id: dict[int, QueueItem]
    priorities: dict[int, Priority]
    now: datetime
    tz: tzinfo
    children: dict[int, list[QueueItem]] = field(default_factory=dict)
    placed: set[int] = field(default_factory=set)
    entries: list[QueueEntry] = field(default_factory=list)

    def key(self, item: QueueItem) -> tuple[object, ...]:
        return _sort_key(item, self.priorities[item.id])

    def parent(self, item: QueueItem) -> QueueItem | None:
        """Lệnh mà `item` đi kèm: chỉ `RESHUFFLE` có `serves_id` trong danh sách."""
        served = item.serves_id
        if item.kind is not OrderKind.RESHUFFLE or served is None or served == item.id:
            return None
        return self.by_id.get(served)

    def emit(self, item: QueueItem, group: Priority) -> None:
        if item.id in self.placed:
            return
        self.placed.add(item.id)
        for child in sorted(self.children.get(item.id, ()), key=self.key):
            self.emit(child, group)
        served = self.parent(item)
        reason = (
            RESHUFFLE_FOR.format(code=served.code)
            if served is not None
            else _own_reason(item, self.priorities[item.id], now=self.now, tz=self.tz)
        )
        self.entries.append(QueueEntry(item=item, priority=group, reason=reason))

    def build(self) -> list[QueueEntry]:
        for item in self.by_id.values():
            if (served := self.parent(item)) is not None:
                self.children.setdefault(served.id, []).append(item)
        ordered = sorted(self.by_id.values(), key=self.key)
        # Gốc của nhóm: lệnh không đi kèm lệnh nào; rồi tới lệnh còn sót (chuỗi đảo
        # chuyển vòng tròn, dữ liệu hỏng), xếp theo hạng của chính nó.
        roots = [item for item in ordered if self.parent(item) is None]
        for item in (*roots, *ordered):
            self.emit(item, self.priorities[item.id])
        return self.entries


def order_queue(
    items: Iterable[QueueItem],
    *,
    now: datetime,
    cutoff_hours: float,
    tz: tzinfo,
) -> list[QueueEntry]:
    """Các lệnh theo thứ tự hàng đợi, mỗi lệnh một dòng lý do (xem docstring module).

    `now` có múi giờ; `cutoff_hours`: ngưỡng hạng 1 (setting
    `MIS_LOAD_PRIORITY_CUTOFF_HOURS`); `tz`: múi giờ của giờ trong dòng lý do. Id trùng
    là lỗi lập trình (ValueError)."""
    by_id = _index(items)
    priorities = {
        item.id: priority_of(item, now=now, cutoff_hours=cutoff_hours)
        for item in by_id.values()
    }
    return _Builder(by_id=by_id, priorities=priorities, now=now, tz=tz).build()


# ---------------------------------------------------------------------------
# Câu tóm tắt lý do bị chặn / tạm dừng (`issue` của hàng đợi).
# ---------------------------------------------------------------------------

BURIED_TEXT = "Container đang bị đè"
CASCADE_TEXT = "Chờ lệnh {code}"
CASCADE_UNKNOWN = "Chờ lệnh khác"
HELD_TEXT = "Container chưa đủ điều kiện"
HC_TEXT = "Vi phạm {code}"
# Sự cố Lái RTG báo ở cabin (story 4.7).
INCIDENT_TEXTS: Mapping[ReasonCode, str] = {
    ReasonCode.INCIDENT_SLOT_TAKEN: "Ô đích đã có container",
    ReasonCode.INCIDENT_WRONG_POSITION: "Container không đúng vị trí",
}
INCIDENT_OTHER_TEXT = "Khác: {note}"
INCIDENT_OTHER_EMPTY = "Khác"
# MIS tự hủy lệnh cổng vì không còn ô hợp lệ (story 5.4 phần A).
NO_FEASIBLE_SLOT_TEXT = "Không còn ô hợp lệ cho container"
# Mã có câu cố định, không phụ thuộc `params`.
FIXED_TEXTS: Mapping[ReasonCode, str] = {
    **INCIDENT_TEXTS,
    ReasonCode.BURIED: BURIED_TEXT,
    ReasonCode.NO_FEASIBLE_SLOT: NO_FEASIBLE_SLOT_TEXT,
}
# Mục "Cần xử lý" của lệnh đã phát hành chưa có RTG.
NO_RTG_TEXT = "Lệnh chưa có RTG."


def reason_text(reason: Reason) -> str:
    """Câu tiếng Việt của một mục lý do, dựng từ `params`:
    - mã HC: `message` (thiếu thì "Vi phạm HC-n");
    - `HELD`: nối câu của `held_reasons` (thiếu thì `message`, rồi câu mặc định);
    - `BURIED`: "Container đang bị đè";
    - `CASCADE`: "Chờ lệnh {root_code}";
    - `INCIDENT_SLOT_TAKEN`: "Ô đích đã có container"; `INCIDENT_WRONG_POSITION`:
      "Container không đúng vị trí"; `INCIDENT_OTHER`: "Khác: {note}" (không có ghi
      chú thì "Khác");
    - `NO_FEASIBLE_SLOT`: "Không còn ô hợp lệ cho container"."""
    params = reason.params
    code = ReasonCode(reason.code)
    if code in FIXED_TEXTS:
        return FIXED_TEXTS[code]
    if code is ReasonCode.INCIDENT_OTHER:
        note = str(params.get("note") or "").strip()
        return INCIDENT_OTHER_TEXT.format(note=note) if note else INCIDENT_OTHER_EMPTY
    if code is ReasonCode.CASCADE:
        root_code = str(params.get("root_code") or "")
        return CASCADE_TEXT.format(code=root_code) if root_code else CASCADE_UNKNOWN
    if code is ReasonCode.HELD:
        held = [
            str(entry.get("message") or "")
            for entry in params.get("held_reasons") or ()
            if isinstance(entry, Mapping)
        ]
        text = " ".join(message for message in held if message)
        return text or str(params.get("message") or "") or HELD_TEXT
    return str(params.get("message") or "") or HC_TEXT.format(
        code=code.value.replace("_", "-"),
    )


def _sentence(text: str) -> str:
    return text if text.endswith((".", "!", "?")) else f"{text}."


def issue_text(blocked: Reason | None, suspended: Sequence[Reason]) -> str | None:
    """Câu tóm tắt lý do bị chặn (`blocked_reason`) và tạm dừng (`suspend_reasons`) của
    một lệnh; None khi không có lý do nào. Mỗi câu (`reason_text`) được chuẩn hóa để
    kết thúc bằng dấu chấm, rồi bỏ câu trùng và nối bằng khoảng trắng."""
    reasons = ([] if blocked is None else [blocked]) + list(suspended)
    texts: list[str] = []
    for reason in reasons:
        text = _sentence(reason_text(reason).strip())
        if text not in texts:
            texts.append(text)
    return " ".join(texts) if texts else None


def reason_sentences(blocked: Reason | None, suspended: Sequence[Reason]) -> list[str]:
    """Các câu lý do của một lệnh, từng câu một (D7, tóm tắt lệnh xếp; story 6.5 phần
    A): như `issue_text` nhưng không nối, và mục `HELD` tách thành từng câu của
    `held_reasons` (vd. "Container chưa vào bãi.", lý do hải quan). Câu chuẩn hóa kết
    thúc bằng dấu chấm, bỏ câu trùng; rỗng khi không có lý do."""
    reasons = ([] if blocked is None else [blocked]) + list(suspended)
    texts: list[str] = []
    for reason in reasons:
        parts = [reason_text(reason)]
        if ReasonCode(reason.code) is ReasonCode.HELD:
            held = [
                str(entry.get("message") or "").strip()
                for entry in reason.params.get("held_reasons") or ()
                if isinstance(entry, Mapping)
            ]
            parts = [message for message in held if message] or parts
        for part in parts:
            text = _sentence(part.strip())
            if text not in texts:
                texts.append(text)
    return texts


def attention_text(attention: Attention) -> str:
    """Câu lý do của một mục "Cần xử lý" (story 4.7): các lý do của mục (lý do quyết
    định hành động đứng đầu) nối như `issue_text`; mục `NO_RTG` là "Lệnh chưa có
    RTG."."""
    return issue_text(None, attention.reasons) or NO_RTG_TEXT
