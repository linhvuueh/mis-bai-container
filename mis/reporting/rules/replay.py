"""Luật thuần của replay nhật ký tác nghiệp cho Unity (FR-27, AD-10; story 8.6 phần B).

- `replay_problems`: kiểm khoảng `[start, end)` của một lần replay: có múi giờ,
  `start < end`, dài tối đa `max_span`, và `end` không sau mốc ổn định
  (`common.settle.settled_until()`): chỉ khoảng đã ổn định mới tất định.
- `ReplayCursor`, `cursor_payload`, `cursor_from_payload`: nội dung cursor của các
  trang sau: hai mốc cắt theo `id` của trang đầu (các trang sau không tính lại), id sự
  kiện cuối của trang trước, và dấu của khoảng (`start`, `end` tính bằng micro giây
  epoch) để cursor của khoảng khác bị từ chối. `reporting.services` ký nội dung này
  (`django.core.signing`), nên cursor giả không nâng được mốc cắt.
- `slot_sort_key`: thứ tự tự nhiên của ô (chữ khu, số block, bay, row, tier).

Python thuần (AD-2): `reporting.services.unity_replay` gọi các hàm này.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC
from datetime import datetime
from typing import TYPE_CHECKING

from mis.reporting.rules.periods import is_aware

if TYPE_CHECKING:
    from datetime import timedelta

    from mis.common.rules.slot import Slot

# Trang sự kiện: mặc định và tối đa (`limit`).
DEFAULT_LIMIT = 500
MAX_LIMIT = 1000

FIELD_START = "start"
FIELD_END = "end"
FIELD_CURSOR = "cursor"

NAIVE_ERROR = "Thời điểm phải có múi giờ."
ORDER_ERROR = "Thời điểm kết thúc phải sau thời điểm bắt đầu."
SPAN_ERROR = "Khoảng replay tối đa {days} ngày."
UNSETTLED_ERROR = "Khoảng chưa ổn định: `to` phải trước hiện tại trừ {window}."

# Id lớn nhất của cột bigint.
MAX_ID = 2**63 - 1
_CURSOR_VERSION = "u1"
_CURSOR_PARTS = 6
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def window_text(seconds: int) -> str:
    """Độ dài cửa sổ ổn định cho câu báo: `10 phút` khi chẵn phút, không thì giây."""
    if seconds % 60 == 0:
        return f"{seconds // 60} phút"
    return f"{seconds} giây"


def replay_problems(
    start: datetime,
    end: datetime,
    *,
    settled_until: datetime,
    settle_seconds: int,
    max_span: timedelta,
) -> dict[str, list[str]]:
    """Lỗi theo trường (`start`, `end`); rỗng là hợp lệ. Thiếu múi giờ thì chỉ báo lỗi
    đó (không so sánh được). `end` muộn hơn `settled_until` là lỗi ở `end`, câu báo nêu
    độ dài cửa sổ ổn định; `end` đúng bằng mốc ổn định thì hợp lệ."""
    problems: dict[str, list[str]] = {}
    if not is_aware(start):
        problems[FIELD_START] = [NAIVE_ERROR]
    if not is_aware(end):
        problems[FIELD_END] = [NAIVE_ERROR]
    if problems:
        return problems
    end_problems: list[str] = []
    if start >= end:
        end_problems.append(ORDER_ERROR)
    elif end - start > max_span:
        end_problems.append(SPAN_ERROR.format(days=max_span.days))
    if end > settled_until:
        end_problems.append(UNSETTLED_ERROR.format(window=window_text(settle_seconds)))
    if end_problems:
        problems[FIELD_END] = end_problems
    return problems


def _micros(moment: datetime) -> int:
    """Micro giây epoch của một thời điểm có múi giờ (dấu của khoảng trong cursor),
    tính nguyên (không qua số thực)."""
    delta = moment - _EPOCH
    return (delta.days * 86_400 + delta.seconds) * 1_000_000 + delta.microseconds


@dataclass(frozen=True, slots=True)
class ReplayCursor:
    """Nội dung cursor: khoảng (micro giây epoch), mốc cắt của `start` và `end` (id sự
    kiện, 0 là chưa có sự kiện nào), id sự kiện cuối của trang trước."""

    start_us: int
    end_us: int
    cut_from: int
    cut_to: int
    after_id: int

    def matches(self, start: datetime, end: datetime) -> bool:
        """Cursor thuộc đúng khoảng này."""
        return (self.start_us, self.end_us) == (_micros(start), _micros(end))


def cursor_payload(
    start: datetime,
    end: datetime,
    *,
    cut_from: int,
    cut_to: int,
    after_id: int,
) -> list[object]:
    """Nội dung cursor để ký (`reporting.services` ký bằng `django.core.signing`):
    `[phiên bản, start_us, end_us, cut_from, after_id, cut_to]`."""
    return [_CURSOR_VERSION, _micros(start), _micros(end), cut_from, after_id, cut_to]


def cursor_from_payload(payload: object) -> ReplayCursor | None:
    """Cursor từ nội dung đã kiểm chữ ký; sai dạng, sai phiên bản, hay các mốc không
    thỏa `0 ≤ cut_from < after_id ≤ cut_to ≤ MAX_ID` thì None."""
    if not isinstance(payload, list) or len(payload) != _CURSOR_PARTS:
        return None
    version, *numbers = payload
    if version != _CURSOR_VERSION or not all(
        isinstance(number, int) and not isinstance(number, bool) for number in numbers
    ):
        return None
    start_us, end_us, cut_from, after_id, cut_to = numbers
    if not 0 <= cut_from < after_id <= cut_to <= MAX_ID:
        return None
    return ReplayCursor(
        start_us=start_us,
        end_us=end_us,
        cut_from=cut_from,
        cut_to=cut_to,
        after_id=after_id,
    )


def slot_sort_key(slot: Slot) -> tuple[str, int, int, int, int]:
    """Thứ tự tự nhiên của ô: chữ khu, số block, bay, row, tier (số nguyên; F2 trước
    F10)."""
    return (
        slot.block_code[:1],
        int(slot.block_code[1:]),
        slot.bay,
        slot.row,
        slot.tier,
    )
