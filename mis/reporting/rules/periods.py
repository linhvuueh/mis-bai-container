"""Kỳ báo cáo theo giờ Việt Nam (Epic 8; story 8.1): ngày, tuần, ca.

Mọi kỳ là khoảng nửa mở `[start, end)` có múi giờ, dùng chung cho dashboard (8.2), báo
cáo và file xuất (8.3), để cùng một kỳ luôn ra cùng ranh giới.

- `day_range`: 00:00 tới 00:00 hôm sau theo giờ địa phương (giờ Việt Nam: 00:00 là
  17:00 UTC hôm trước).
- `week_range`: thứ Hai 00:00 tới thứ Hai kế tiếp 00:00, giờ địa phương.
- `shift_range`: một ca (`common.rules.shifts`), ca đêm qua nửa đêm thuộc ngày bắt
  đầu ca.

Python thuần (AD-2): múi giờ và cấu hình ca truyền vào; mặc định là giờ Việt Nam,
services truyền múi giờ đọc từ setting `MIS_TIME_ZONE`.
"""

from __future__ import annotations

from datetime import date
from datetime import datetime
from datetime import time
from datetime import timedelta
from datetime import tzinfo
from typing import NamedTuple
from zoneinfo import ZoneInfo

from mis.common.rules.shifts import ShiftClock
from mis.common.rules.shifts import ShiftKey
from mis.common.rules.shifts import shift_end
from mis.common.rules.shifts import shift_start

VIETNAM = ZoneInfo("Asia/Ho_Chi_Minh")
ONE_DAY = timedelta(days=1)
ONE_WEEK = timedelta(days=7)


class Period(NamedTuple):
    """Khoảng nửa mở `[start, end)`, cả hai đầu có múi giờ."""

    start: datetime
    end: datetime


def is_aware(moment: datetime) -> bool:
    """Thời điểm có múi giờ (có `tzinfo` và `utcoffset()` khác None)."""
    return moment.tzinfo is not None and moment.utcoffset() is not None


def _midnight(day: date, tz: tzinfo) -> datetime:
    return datetime.combine(day, time(0, 0), tzinfo=tz)


def day_range(day: date, tz: tzinfo = VIETNAM) -> Period:
    """Ngày `day` theo giờ địa phương: `[00:00, 00:00 hôm sau)`.

    Giờ Việt Nam: `day_range(07/12)` là 06/12 17:00 UTC tới 07/12 17:00 UTC.
    """
    return Period(_midnight(day, tz), _midnight(day + ONE_DAY, tz))


def week_range(day: date, tz: tzinfo = VIETNAM) -> Period:
    """Tuần chứa `day`: thứ Hai 00:00 tới thứ Hai kế tiếp 00:00, giờ địa phương."""
    monday = day - timedelta(days=day.weekday())
    return Period(_midnight(monday, tz), _midnight(monday + ONE_WEEK, tz))


def shift_range(key: ShiftKey, clock: ShiftClock) -> Period:
    """Ca `key` (ngày bắt đầu ca, ca): `[giờ bắt đầu, giờ bắt đầu ca kế tiếp)`."""
    return Period(
        shift_start(key.date, key.shift, clock),
        shift_end(key.date, key.shift, clock),
    )
