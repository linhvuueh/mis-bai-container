"""Story 4.1 phần A: ca làm việc (`common/rules/shifts.py`, Python thuần).

Mốc biên theo giờ Việt Nam: 05:59, 06:00, 17:59, 18:00, 23:59, 00:00, và đổi ngày
(ca đêm qua nửa đêm thuộc ngày bắt đầu ca; cuối tháng, cuối năm).
"""

from __future__ import annotations

from datetime import UTC
from datetime import date
from datetime import datetime
from datetime import time
from datetime import timedelta
from zoneinfo import ZoneInfo

import pytest

from mis.common.rules.shifts import Shift
from mis.common.rules.shifts import ShiftClock
from mis.common.rules.shifts import ShiftKey
from mis.common.rules.shifts import current_shift
from mis.common.rules.shifts import has_ended
from mis.common.rules.shifts import shift_end
from mis.common.rules.shifts import shift_start
from mis.common.rules.shifts import shift_title

VIETNAM = ZoneInfo("Asia/Ho_Chi_Minh")
CLOCK = ShiftClock(tz=VIETNAM, day_start=time(6), night_start=time(18))


def vn(day: int, hour: int, minute: int = 0, *, month: int = 11, year: int = 2026):
    return datetime(year, month, day, hour, minute, tzinfo=VIETNAM)


@pytest.mark.parametrize(
    ("moment", "expected"),
    [
        (vn(29, 5, 59), ShiftKey(date(2026, 11, 28), Shift.NIGHT)),
        (vn(29, 6, 0), ShiftKey(date(2026, 11, 29), Shift.DAY)),
        (vn(29, 17, 59), ShiftKey(date(2026, 11, 29), Shift.DAY)),
        (vn(29, 18, 0), ShiftKey(date(2026, 11, 29), Shift.NIGHT)),
        (vn(29, 23, 59), ShiftKey(date(2026, 11, 29), Shift.NIGHT)),
        (vn(30, 0, 0), ShiftKey(date(2026, 11, 29), Shift.NIGHT)),
        # 02:00 ngày 29 thuộc ca đêm ngày 28.
        (vn(29, 2, 0), ShiftKey(date(2026, 11, 28), Shift.NIGHT)),
    ],
    ids=["05:59", "06:00", "17:59", "18:00", "23:59", "00:00", "02:00"],
)
def test_current_shift_at_the_boundaries(moment: datetime, expected: ShiftKey):
    assert current_shift(moment, CLOCK) == expected


def test_current_shift_reads_the_moment_in_local_time_whatever_its_zone():
    """00:30 UTC là 07:30 giờ Việt Nam: ca ngày; 22:30 UTC ngày 28 là 05:30 ngày 29:
    ca đêm ngày 28."""
    assert current_shift(datetime(2026, 11, 29, 0, 30, tzinfo=UTC), CLOCK) == ShiftKey(
        date(2026, 11, 29),
        Shift.DAY,
    )
    assert current_shift(
        datetime(2026, 11, 28, 22, 30, tzinfo=UTC),
        CLOCK,
    ) == ShiftKey(date(2026, 11, 28), Shift.NIGHT)


@pytest.mark.parametrize(
    ("moment", "expected"),
    [
        (vn(1, 0, 0, month=12), ShiftKey(date(2026, 11, 30), Shift.NIGHT)),
        (vn(1, 5, 59, year=2027, month=1), ShiftKey(date(2026, 12, 31), Shift.NIGHT)),
        (vn(1, 3, 0, month=3), ShiftKey(date(2026, 2, 28), Shift.NIGHT)),
    ],
    ids=["cuoi-thang", "cuoi-nam", "thang-hai"],
)
def test_night_shift_after_midnight_belongs_to_the_previous_day_across_months(
    moment: datetime,
    expected: ShiftKey,
):
    assert current_shift(moment, CLOCK) == expected


def test_naive_moment_is_a_programming_error():
    with pytest.raises(ValueError, match="múi giờ"):
        current_shift(datetime(2026, 11, 29, 7, 0), CLOCK)  # noqa: DTZ001
    with pytest.raises(ValueError, match="múi giờ"):
        has_ended(date(2026, 11, 29), Shift.DAY, datetime(2026, 11, 29), CLOCK)  # noqa: DTZ001


def test_start_and_end_of_each_shift():
    day = date(2026, 11, 29)

    assert shift_start(day, Shift.DAY, CLOCK) == vn(29, 6)
    assert shift_end(day, Shift.DAY, CLOCK) == vn(29, 18)
    assert shift_start(day, Shift.NIGHT, CLOCK) == vn(29, 18)
    assert shift_end(day, Shift.NIGHT, CLOCK) == vn(30, 6)
    # Ca đêm cuối năm hết lúc 06:00 ngày đầu năm sau.
    assert shift_end(date(2026, 12, 31), Shift.NIGHT, CLOCK) == vn(
        1,
        6,
        year=2027,
        month=1,
    )
    # Mỗi ca dài 12 giờ với cấu hình mặc định.
    assert shift_end(day, Shift.NIGHT, CLOCK) - shift_start(
        day,
        Shift.NIGHT,
        CLOCK,
    ) == timedelta(hours=12)


@pytest.mark.parametrize(
    ("day", "shift", "moment", "ended"),
    [
        # Ca ngày hôm nay: còn tới 17:59, hết từ 18:00 (19:00 là đã qua).
        (date(2026, 11, 29), Shift.DAY, vn(29, 17, 59), False),
        (date(2026, 11, 29), Shift.DAY, vn(29, 18, 0), True),
        (date(2026, 11, 29), Shift.DAY, vn(29, 19, 0), True),
        # Ca chưa bắt đầu chưa kết thúc.
        (date(2026, 11, 29), Shift.DAY, vn(29, 5, 0), False),
        (date(2026, 11, 30), Shift.DAY, vn(29, 19, 0), False),
        # Ca đêm ngày 28 còn tới 05:59 ngày 29.
        (date(2026, 11, 28), Shift.NIGHT, vn(29, 5, 59), False),
        (date(2026, 11, 28), Shift.NIGHT, vn(29, 6, 0), True),
        # Ca ngày hôm qua.
        (date(2026, 11, 28), Shift.DAY, vn(29, 7, 0), True),
        # Ngày rất xa, hai phía: không tràn số.
        (date.max, Shift.NIGHT, vn(29, 7, 0), False),
        (date.min, Shift.DAY, vn(29, 7, 0), True),
    ],
)
def test_has_ended(day: date, shift: Shift, moment: datetime, ended: bool):  # noqa: FBT001
    assert has_ended(day, shift, moment, CLOCK) is ended


def test_custom_start_hours_are_passed_in():
    clock = ShiftClock(tz=VIETNAM, day_start=time(7, 30), night_start=time(19, 30))

    assert current_shift(vn(29, 7, 29), clock) == ShiftKey(
        date(2026, 11, 28),
        Shift.NIGHT,
    )
    assert current_shift(vn(29, 7, 30), clock).shift is Shift.DAY
    assert current_shift(vn(29, 19, 30), clock).shift is Shift.NIGHT


@pytest.mark.parametrize(
    ("day_start", "night_start"),
    [(time(18), time(6)), (time(6), time(6))],
)
def test_day_shift_must_start_before_night_shift(day_start: time, night_start: time):
    with pytest.raises(ValueError, match="trước giờ bắt đầu ca đêm"):
        ShiftClock(tz=VIETNAM, day_start=day_start, night_start=night_start)


def test_labels_and_order():
    assert [shift.value for shift in Shift] == ["DAY", "NIGHT"]
    assert Shift.DAY.label == "Ca ngày"
    assert Shift.NIGHT.label == "Ca đêm"
    assert Shift.DAY.position < Shift.NIGHT.position
    assert shift_title(date(2026, 11, 29), Shift.DAY) == "Ca ngày 29/11/2026"
