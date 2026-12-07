"""Luật KPI và kỳ báo cáo (`reporting/rules/kpi.py`, `rules/periods.py`; story 8.1):
Python thuần, không CSDL.

- p95 nearest-rank, làm tròn 0,1 bằng số nguyên;
- sáu KPI trên dữ liệu đã lọc, kể cả ca không có mẫu;
- bộ lọc: lỗi theo field, phạm vi block, bộ lọc bị bỏ qua;
- kỳ: ranh giới 00:00 giờ Việt Nam (17:00 UTC hôm trước), tuần từ thứ Hai, ca đêm.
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
from mis.operations.rules.work_order import OrderStatus
from mis.reporting.rules import kpi
from mis.reporting.rules import periods
from mis.reporting.rules.kpi import BreakdownRow
from mis.reporting.rules.kpi import Dimension
from mis.reporting.rules.kpi import KpiCode
from mis.reporting.rules.kpi import KpiFilter
from mis.reporting.rules.kpi import Lift
from mis.reporting.rules.overview import block_fill

VIETNAM = ZoneInfo("Asia/Ho_Chi_Minh")
CLOCK = ShiftClock(tz=VIETNAM, day_start=time(6, 0), night_start=time(18, 0))


def vn(hour: int, minute: int = 0, day: int = 7) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=VIETNAM)


def lift(
    block: str = "F1",
    kind: str = "YARD_IN",
    equipment: int | None = 1,
    at: datetime | None = None,
) -> Lift:
    return Lift(
        occurred_at=at or vn(8),
        block_code=block,
        order_kind=kind,
        equipment_id=equipment,
    )


# ---------------------------------------------------------------------------
# Phép tính chung.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("numerator", "denominator", "expected"),
    [
        (200, 9, 22.2),
        (1, 4, 0.3),
        (1, 20, 0.1),
        (1, 21, 0.0),
        (0, 5, 0.0),
        (4, 2, 2.0),
        (2, 3, 0.7),
    ],
)
def test_round_ratio_rounds_half_up_to_one_decimal(numerator, denominator, expected):
    assert kpi.round_ratio(numerator, denominator) == expected


def test_round_ratio_needs_positive_denominator():
    with pytest.raises(ValueError, match="Mẫu số"):
        kpi.round_ratio(1, 0)


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        (list(range(1, 21)), 19),
        (list(range(20, 0, -1)), 19),
        ([7], 7),
        ([1, 2], 2),
        (list(range(1, 101)), 95),
        (list(range(1, 11)), 10),
    ],
)
def test_percentile_nearest_rank(values, expected):
    assert kpi.percentile_nearest_rank(values) == expected


def test_percentile_of_nothing_is_an_error():
    with pytest.raises(ValueError, match="Không có giá trị"):
        kpi.percentile_nearest_rank([])


def test_every_kpi_has_a_vietnamese_definition_ending_with_a_period():
    assert set(kpi.KPI_META) == set(KpiCode)
    for meta in kpi.KPI_META.values():
        assert meta.title
        assert meta.unit
        assert meta.definition.strip()
        assert meta.definition.endswith(".")


# ---------------------------------------------------------------------------
# Sáu KPI.
# ---------------------------------------------------------------------------


def test_reshuffle_rate_counts_reshuffles_over_all_lifts_by_zone():
    lifts = [
        *(lift("F1") for _ in range(5)),
        lift("F2", kind="RESHUFFLE"),
        lift("H3", kind="RESHUFFLE"),
        lift("H3"),
        lift("H4", kind="DISCHARGE"),
    ]

    result = kpi.reshuffle_rate(lifts)

    assert result.code == KpiCode.RESHUFFLE_RATE
    assert (result.value, result.unit, result.sample_size) == (22.2, "%", 9)
    assert result.breakdown == (
        BreakdownRow(Dimension.ZONE, "F", "Khu F", 16.7, 1, 6),
        BreakdownRow(Dimension.ZONE, "H", "Khu H", 33.3, 1, 3),
    )
    assert result.ignored_filters == ()


def test_reshuffle_rate_without_lifts_is_none():
    result = kpi.reshuffle_rate([])

    assert result.value is None
    assert result.sample_size == 0
    assert [row.value for row in result.breakdown] == [None, None]


def test_turnaround_mean_and_p95_in_minutes():
    result = kpi.turnaround(
        [timedelta(minutes=minute) for minute in range(1, 21)],
        ignored_filters=("zone",),
    )

    assert (result.value, result.unit, result.sample_size) == (10.5, "phút", 20)
    assert result.extra == {"p95": 19.0}
    assert result.ignored_filters == ("zone",)


def test_turnaround_rounds_seconds():
    result = kpi.turnaround([timedelta(minutes=1, seconds=3)])

    assert (result.value, result.extra) == (1.1, {"p95": 1.1})


def test_turnaround_without_visits_is_none():
    result = kpi.turnaround([])

    assert result.value is None
    assert result.sample_size == 0
    assert result.extra == {"p95": None}


def test_rtg_productivity_counts_clock_hours_with_lifts():
    lifts = [
        lift(equipment=1, at=vn(8, 5)),
        lift(equipment=1, at=vn(8, 30)),
        lift(equipment=1, at=vn(8, 50)),
        lift(equipment=1, at=vn(10, 10)),
        lift(equipment=2, at=vn(9, 0)),
        lift(equipment=3, at=vn(9, 59)),
    ]

    result = kpi.rtg_productivity(lifts, tz=VIETNAM, codes={1: "RTG01", 2: "RTG02"})

    assert (result.value, result.sample_size) == (1.5, 6)
    assert result.unit == "lệnh/giờ"
    assert result.breakdown == (
        # Thiết bị không còn trong danh mục: nhãn `#id`, xếp theo nhãn.
        BreakdownRow(Dimension.RTG, "3", "#3", 1.0, 1, 1),
        BreakdownRow(Dimension.RTG, "1", "RTG01", 2.0, 4, 2),
        BreakdownRow(Dimension.RTG, "2", "RTG02", 1.0, 1, 1),
    )


def test_rtg_active_hours_follow_local_time_not_utc():
    # Múi giờ lệch nửa giờ (+05:30): 08:10 và 08:40 giờ địa phương cùng khung 08:00,
    # nhưng theo UTC là 02:40 và 03:10, hai khung khác nhau.
    kolkata = ZoneInfo("Asia/Kolkata")
    lifts = [
        lift(at=datetime(2026, 12, 7, 8, 10, tzinfo=kolkata).astimezone(UTC)),
        lift(at=datetime(2026, 12, 7, 8, 40, tzinfo=kolkata).astimezone(UTC)),
    ]

    local = kpi.rtg_productivity(lifts, tz=kolkata, codes={})
    utc = kpi.rtg_productivity(lifts, tz=UTC, codes={})

    assert [row.denominator for row in local.breakdown] == [1]
    assert [row.denominator for row in utc.breakdown] == [2]
    assert kpi.active_hour(vn(8, 59).astimezone(UTC), VIETNAM) == vn(8)


def test_rtg_productivity_without_lifts_is_none():
    result = kpi.rtg_productivity([], tz=VIETNAM, codes={})

    assert result.value is None
    assert result.sample_size == 0
    assert result.breakdown == ()


def test_yard_fill_by_block_and_zone():
    blocks = [
        ("F1", block_fill(rows=2, bays=5, tier_limit=2, occupied=5)),
        ("F2", block_fill(rows=2, bays=5, tier_limit=2, occupied=0)),
        ("H1", block_fill(rows=2, bays=5, tier_limit=2, occupied=10)),
    ]

    result = kpi.yard_fill(blocks, ignored_filters=("start",))

    assert (result.value, result.sample_size) == (25.0, 15)
    assert result.ignored_filters == ("start",)
    assert result.breakdown == (
        BreakdownRow(Dimension.BLOCK, "F1", "F1", 25.0, 5, 20),
        BreakdownRow(Dimension.BLOCK, "F2", "F2", 0.0, 0, 20),
        BreakdownRow(Dimension.BLOCK, "H1", "H1", 50.0, 10, 20),
        BreakdownRow(Dimension.ZONE, "F", "Khu F", 12.5, 5, 40),
        BreakdownRow(Dimension.ZONE, "H", "Khu H", 50.0, 10, 20),
    )


def test_yard_fill_lists_only_zones_in_scope_and_none_without_blocks():
    only_h = kpi.yard_fill(
        [("H2", block_fill(rows=1, bays=1, tier_limit=3, occupied=1))],
    )

    assert [(row.key, row.value) for row in only_h.breakdown] == [
        ("H2", 33.3),
        ("H", 33.3),
    ]
    assert only_h.value == only_h.breakdown[0].value
    assert kpi.yard_fill([]).value is None


def test_dwell_mean_and_p95_in_hours():
    result = kpi.dwell([timedelta(hours=10), timedelta(hours=30, minutes=3)])

    assert (result.value, result.unit, result.extra) == (20.0, "giờ", {"p95": 30.1})
    assert kpi.dwell([]).value is None


def test_orders_by_status_lists_all_seven_statuses_in_enum_order():
    result = kpi.orders_by_status(
        {OrderStatus.DONE: 3, OrderStatus.PLANNING: 1},
        ignored_filters=("start", "end"),
    )

    assert (result.value, result.sample_size) == (4, 4)
    assert [(row.key, row.value) for row in result.breakdown] == list(
        zip(OrderStatus, [1, 0, 0, 0, 0, 3, 0], strict=True),
    )
    assert result.breakdown[0].label == "Đang lập"
    assert kpi.orders_by_status({}).value == 0


# ---------------------------------------------------------------------------
# Bộ lọc.
# ---------------------------------------------------------------------------

BLOCKS = ("F1", "F2", "H1", "H2")


def test_valid_filter_has_no_problems():
    kpi_filter = KpiFilter(start=vn(0), end=vn(1), block_codes={"F1"}, zone="F")

    assert kpi.filter_problems(kpi_filter, BLOCKS) == {}
    assert kpi_filter.block_codes == frozenset({"F1"})


def test_filter_problems_by_field():
    naive = KpiFilter(start=datetime(2026, 12, 7), end=vn(1))  # noqa: DTZ001 (lỗi đang thử)
    reversed_range = KpiFilter(
        start=vn(1),
        end=vn(1),
        zone="X",
        block_codes={"F9", "F1"},
    )

    assert kpi.filter_problems(naive, BLOCKS) == {"start": [kpi.NAIVE_ERROR]}
    assert kpi.filter_problems(reversed_range, BLOCKS) == {
        "end": [kpi.ORDER_ERROR],
        "zone": [kpi.ZONE_ERROR],
        "block_codes": ["Không có block F9."],
    }


@pytest.mark.parametrize("vessel_visit_id", [0, -1, 2**63])
def test_vessel_id_out_of_range_is_a_problem(vessel_visit_id):
    kpi_filter = KpiFilter(start=vn(0), end=vn(1), vessel_visit_id=vessel_visit_id)

    assert not kpi.vessel_id_storable(vessel_visit_id)
    assert kpi.filter_problems(kpi_filter, BLOCKS) == {
        "vessel_visit_id": [kpi.VESSEL_ERROR],
    }


def test_unknown_vessel_is_a_problem():
    kpi_filter = KpiFilter(start=vn(0), end=vn(1), vessel_visit_id=5)

    assert kpi.filter_problems(kpi_filter, BLOCKS) == {}
    assert kpi.filter_problems(kpi_filter, BLOCKS, vessel_known=False) == {
        "vessel_visit_id": [kpi.VESSEL_ERROR],
    }


def test_scope_blocks_intersects_blocks_and_zone():
    assert kpi.scope_blocks(KpiFilter(start=vn(0), end=vn(1)), BLOCKS) is None
    assert kpi.scope_blocks(KpiFilter(start=vn(0), end=vn(1), zone="H"), BLOCKS) == {
        "H1",
        "H2",
    }
    assert kpi.scope_blocks(
        KpiFilter(start=vn(0), end=vn(1), zone="H", block_codes={"F1", "H2"}),
        BLOCKS,
    ) == {"H2"}
    # Tập rỗng là không lọc.
    assert (
        kpi.scope_blocks(
            KpiFilter(start=vn(0), end=vn(1), block_codes=set()),
            BLOCKS,
        )
        is None
    )


def test_ignored_lists_only_filters_with_values():
    kpi_filter = KpiFilter(start=vn(0), end=vn(1), zone="F")

    assert kpi.ignored(kpi_filter, ("block_codes", "zone")) == ("zone",)
    assert kpi.ignored(kpi_filter, ("start", "vessel_visit_id")) == ("start",)


# ---------------------------------------------------------------------------
# Kỳ.
# ---------------------------------------------------------------------------


def test_day_range_starts_at_vietnam_midnight():
    period = periods.day_range(date(2026, 12, 7))

    assert period.start == datetime(2026, 12, 6, 17, 0, tzinfo=UTC)
    assert period.end == datetime(2026, 12, 7, 17, 0, tzinfo=UTC)
    assert periods.is_aware(period.start)


def test_week_range_is_monday_to_monday():
    # 07/12/2026 là thứ Hai; 13/12 là Chủ nhật cùng tuần.
    for day in (date(2026, 12, 7), date(2026, 12, 10), date(2026, 12, 13)):
        period = periods.week_range(day)
        assert period.start == datetime(2026, 12, 6, 17, 0, tzinfo=UTC)
        assert period.end == datetime(2026, 12, 13, 17, 0, tzinfo=UTC)


def test_shift_ranges_including_night_shift_over_midnight():
    day = periods.shift_range(ShiftKey(date(2026, 12, 7), Shift.DAY), CLOCK)
    night = periods.shift_range(ShiftKey(date(2026, 12, 7), Shift.NIGHT), CLOCK)

    assert day == (vn(6), vn(18))
    assert night.start == vn(18)
    assert night.end == vn(6, day=8)
    assert night.end == datetime(2026, 12, 7, 23, 0, tzinfo=UTC)


def test_is_aware():
    assert not periods.is_aware(datetime(2026, 12, 7))  # noqa: DTZ001 (lỗi đang thử)
    assert periods.is_aware(vn(0))


# ---------------------------------------------------------------------------
# Nâng hạ theo giờ (story 8.2).
# ---------------------------------------------------------------------------


def test_hour_starts_cover_vietnam_day():
    day = periods.day_range(date(2026, 12, 7))

    starts = kpi.hour_starts(day.start, day.end, VIETNAM)

    assert len(starts) == 24  # noqa: PLR2004
    assert starts[0] == vn(0)
    assert starts[-1] == vn(23)
    # 00:00 giờ VN là 17:00 UTC hôm trước.
    assert starts[0].astimezone(UTC) == datetime(2026, 12, 6, 17, tzinfo=UTC)


def test_hour_starts_of_partial_range_include_partial_hours():
    assert kpi.hour_starts(vn(8, 20), vn(10, 5), VIETNAM) == [vn(8), vn(9), vn(10)]
    assert kpi.hour_starts(vn(8), vn(10), VIETNAM) == [vn(8), vn(9)]
    assert kpi.hour_starts(vn(0), vn(0) + timedelta(seconds=1), VIETNAM) == [vn(0)]


@pytest.mark.parametrize(
    ("start", "end"),
    [
        pytest.param(vn(9), vn(9), id="rong"),
        pytest.param(vn(10), vn(9), id="nguoc"),
        pytest.param(datetime(2026, 12, 7, 8), vn(9), id="khong-mui-gio"),  # noqa: DTZ001 (lỗi đang thử)
    ],
)
def test_hour_starts_rejects_bad_range(start, end):
    with pytest.raises(ValueError, match="start"):
        kpi.hour_starts(start, end, VIETNAM)


def test_hourly_counts_buckets_by_vietnam_clock_hour_with_zero_hours():
    # 16:59 UTC là 23:59 giờ VN hôm trước: ngoài khoảng; 17:00 UTC là 00:00.
    moments = [
        datetime(2026, 12, 6, 16, 59, tzinfo=UTC),
        datetime(2026, 12, 6, 17, 0, tzinfo=UTC),
        vn(0, 59),
        vn(2, 0),
        vn(2, 30),
    ]

    buckets = kpi.hourly_counts(moments, vn(0), vn(3), tz=VIETNAM)

    assert buckets == [
        kpi.HourBucket(vn(0), 2),
        kpi.HourBucket(vn(1), 0),
        kpi.HourBucket(vn(2), 2),
    ]


def test_hourly_counts_ignores_moments_at_end():
    assert kpi.hourly_counts([vn(3)], vn(2), vn(3), tz=VIETNAM) == [
        kpi.HourBucket(vn(2), 0),
    ]
