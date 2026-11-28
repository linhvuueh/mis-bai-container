"""Ca làm việc (story 4.1 phần A; FR-23, UX-DR51).

Hai ca mỗi ngày theo giờ địa phương của cảng: ca ngày từ `day_start` tới `night_start`,
ca đêm từ `night_start` tới `day_start` hôm sau (mặc định 06:00-18:00 và 18:00-06:00,
giờ Việt Nam). Ca đêm qua nửa đêm thuộc ngày bắt đầu ca `[GIẢ ĐỊNH]`: 02:00 ngày 29 là
ca đêm ngày 28.

Một ca được gọi bằng cặp (ngày, ca) (`ShiftKey`). Múi giờ và giờ bắt đầu hai ca truyền
vào qua `ShiftClock`: services đọc ba setting `MIS_TIME_ZONE`, `MIS_DAY_SHIFT_START`,
`MIS_NIGHT_SHIFT_START` (`common.services.shift_clock`) rồi truyền xuống.

Python thuần: không import django, không đọc giờ hệ thống hay setting (giờ truyền vào).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from datetime import datetime
from datetime import time
from datetime import timedelta
from datetime import tzinfo
from enum import StrEnum
from typing import NamedTuple

ONE_DAY = timedelta(days=1)


class Shift(StrEnum):
    """Ca làm việc trong một ngày, theo thứ tự trong ngày."""

    DAY = "DAY"
    NIGHT = "NIGHT"

    @property
    def label(self) -> str:
        return SHIFT_LABELS[self]

    @property
    def position(self) -> int:
        """Thứ tự trong ngày (ca ngày trước ca đêm), để sắp danh sách."""
        return SHIFT_POSITIONS[self]


SHIFT_LABELS: dict[Shift, str] = {
    Shift.DAY: "Ca ngày",
    Shift.NIGHT: "Ca đêm",
}
SHIFT_POSITIONS: dict[Shift, int] = {Shift.DAY: 0, Shift.NIGHT: 1}


@dataclass(frozen=True, slots=True)
class ShiftClock:
    """Cấu hình ca: múi giờ địa phương và giờ bắt đầu hai ca (giờ địa phương, không
    múi giờ). Ca ngày nằm gọn trong một ngày: `day_start` < `night_start`."""

    tz: tzinfo
    day_start: time
    night_start: time

    def __post_init__(self) -> None:
        if self.day_start.tzinfo is not None or self.night_start.tzinfo is not None:
            msg = "Giờ bắt đầu ca là giờ địa phương, không kèm múi giờ."
            raise ValueError(msg)
        if not self.day_start < self.night_start:
            msg = (
                "Giờ bắt đầu ca ngày phải trước giờ bắt đầu ca đêm, nhận "
                f"{self.day_start} và {self.night_start}."
            )
            raise ValueError(msg)


class ShiftKey(NamedTuple):
    """Một ca cụ thể: ngày bắt đầu ca (giờ địa phương) và ca."""

    date: date
    shift: Shift


def _require_aware(moment: datetime) -> None:
    if moment.tzinfo is None or moment.utcoffset() is None:
        msg = f"Thời điểm phải có múi giờ, nhận {moment!r}."
        raise ValueError(msg)


def current_shift(now: datetime, clock: ShiftClock) -> ShiftKey:
    """Ca chứa thời điểm `now` (có múi giờ). Trước `day_start` theo giờ địa phương là
    ca đêm của ngày hôm trước."""
    _require_aware(now)
    local = now.astimezone(clock.tz)
    moment = local.time().replace(tzinfo=None)
    today = local.date()
    if moment < clock.day_start:
        return ShiftKey(today - ONE_DAY, Shift.NIGHT)
    if moment < clock.night_start:
        return ShiftKey(today, Shift.DAY)
    return ShiftKey(today, Shift.NIGHT)


def shift_start(day: date, shift: Shift, clock: ShiftClock) -> datetime:
    """Thời điểm bắt đầu ca (có múi giờ địa phương)."""
    start = clock.day_start if shift is Shift.DAY else clock.night_start
    return datetime.combine(day, start, tzinfo=clock.tz)


def shift_end(day: date, shift: Shift, clock: ShiftClock) -> datetime:
    """Thời điểm kết thúc ca (có múi giờ địa phương), cũng là lúc ca kế tiếp bắt đầu:
    ca ngày hết lúc `night_start` cùng ngày, ca đêm hết lúc `day_start` hôm sau."""
    if shift is Shift.DAY:
        return datetime.combine(day, clock.night_start, tzinfo=clock.tz)
    return datetime.combine(day + ONE_DAY, clock.day_start, tzinfo=clock.tz)


def has_ended(day: date, shift: Shift, now: datetime, clock: ShiftClock) -> bool:
    """Ca (ngày, ca) đã kết thúc ở thời điểm `now` (đúng giờ kết thúc là đã hết).

    Ca bắt đầu sau hôm nay (giờ địa phương) chưa kết thúc; ca của trước hôm qua đã kết
    thúc: hai trường hợp này không tính giờ, nên ngày rất xa (vd. 9999-12-31 gửi lên
    API) không làm tràn số."""
    _require_aware(now)
    today = now.astimezone(clock.tz).date()
    if day > today:
        return False
    if day < today - ONE_DAY:
        return True
    return now >= shift_end(day, shift, clock)


def shift_title(day: date, shift: Shift) -> str:
    """Tên ca cho câu thông báo, vd. "Ca ngày 29/11/2026"."""
    return f"{shift.label} {day:%d/%m/%Y}"
