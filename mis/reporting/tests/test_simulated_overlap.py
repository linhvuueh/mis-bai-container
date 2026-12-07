"""Story 8.7 phần B: `reporting.services.simulated_overlap` và cờ `simulated` của
`kpi_report` (khoảng xem có chạm khoảng đã nạp lịch sử giả lập không)."""

from __future__ import annotations

from datetime import UTC
from datetime import datetime
from datetime import timedelta

import pytest

from mis.common import history
from mis.common.actors import SYSTEM
from mis.reporting import services
from mis.reporting.rules.kpi import overlaps_any

pytestmark = pytest.mark.django_db

T0 = datetime(2026, 11, 1, 17, 0, tzinfo=UTC)
WINDOW_START = T0 + timedelta(days=2)
WINDOW_END = T0 + timedelta(days=5)
HOUR = timedelta(hours=1)


def record(start: datetime, end: datetime) -> None:
    history.record_simulation_run(
        SYSTEM,
        started_at=start,
        ended_at=end,
        days=(end - start).days,
        scale=1.0,
        summary={},
    )


def test_no_simulation_run_is_never_simulated():
    assert services.simulated_overlap(T0, T0 + timedelta(days=30)) is False


@pytest.mark.parametrize(
    ("start", "end", "expected"),
    [
        (T0, WINDOW_START, False),  # trước, chạm mép đầu không tính
        (T0, WINDOW_START + HOUR, True),  # chạm phần đầu
        (WINDOW_END - HOUR, WINDOW_END + HOUR, True),  # chạm phần cuối
        (WINDOW_END, WINDOW_END + HOUR, False),  # sau, chạm mép cuối không tính
        (WINDOW_START + HOUR, WINDOW_END - HOUR, True),  # nằm trong
        (T0, WINDOW_END + timedelta(days=1), True),  # bao trọn
    ],
)
def test_overlap_with_one_simulation_run(start, end, expected):
    record(WINDOW_START, WINDOW_END)

    assert services.simulated_overlap(start, end) is expected


def test_any_of_several_runs_counts():
    record(WINDOW_START, WINDOW_END)
    later = WINDOW_END + timedelta(days=10)
    record(later, later + timedelta(days=1))

    assert services.simulated_overlap(later - HOUR, later + HOUR) is True
    assert services.simulated_overlap(WINDOW_END, later) is False


@pytest.mark.parametrize("width", [timedelta(0), -HOUR])
def test_empty_or_reversed_range_is_a_value_error(width):
    with pytest.raises(ValueError, match="Khoảng rỗng"):
        services.simulated_overlap(T0, T0 + width)


def test_naive_datetime_is_a_value_error():
    with pytest.raises(ValueError, match="múi giờ"):
        overlaps_any(datetime(2026, 11, 1), T0, [])  # noqa: DTZ001 (thử dữ liệu sai)


def test_kpi_report_carries_the_flag_next_to_all_kpis():
    record(WINDOW_START, WINDOW_END)
    inside = services.KpiFilter(start=WINDOW_START, end=WINDOW_START + HOUR)
    outside = services.KpiFilter(start=T0, end=T0 + HOUR)

    report = services.kpi_report(inside)

    assert report.simulated is True
    assert [kpi.code for kpi in report.kpis] == [
        kpi.code for kpi in services.all_kpis(inside)
    ]
    assert services.kpi_report(outside).simulated is False
