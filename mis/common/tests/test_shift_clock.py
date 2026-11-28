"""Story 4.1 phần A: `common.services.shift_clock` đọc ba setting ca làm việc."""

from __future__ import annotations

from datetime import time
from zoneinfo import ZoneInfo

import pytest
from django.core.exceptions import ImproperlyConfigured

from mis.common import services


def test_default_settings_are_vietnam_06_and_18():
    clock = services.shift_clock()

    assert clock.tz == ZoneInfo("Asia/Ho_Chi_Minh")
    assert (clock.day_start, clock.night_start) == (time(6), time(18))


def test_settings_are_read_at_each_call(settings):
    settings.MIS_TIME_ZONE = "Asia/Bangkok"
    settings.MIS_DAY_SHIFT_START = "07:30"
    settings.MIS_NIGHT_SHIFT_START = "19:30"

    clock = services.shift_clock()

    assert clock.tz == ZoneInfo("Asia/Bangkok")
    assert (clock.day_start, clock.night_start) == (time(7, 30), time(19, 30))


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("MIS_TIME_ZONE", "Khong/Co"),
        ("MIS_DAY_SHIFT_START", "6 giờ"),
        ("MIS_NIGHT_SHIFT_START", "05:00"),
        ("MIS_DAY_SHIFT_START", 6),
        ("MIS_TIME_ZONE", None),
    ],
)
def test_wrong_settings_are_improperly_configured(settings, name: str, value: object):
    setattr(settings, name, value)

    with pytest.raises(ImproperlyConfigured, match="ca làm việc"):
        services.shift_clock()
