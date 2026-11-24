"""Luật tổng quan bãi (`reporting/rules/overview.py`, story 2.7): Python thuần.

- Phần trăm làm tròn xuống một chữ số thập phân, không quá 100.
- Sức chứa row x bay x giới hạn tier; bay cao nhất (bằng nhau thì bay số nhỏ).
- Tổng khu F/H luôn đủ hai khu; bộ lọc chuẩn hóa.
"""

from __future__ import annotations

import pytest

from mis.containers.rules.facts import CargoKind
from mis.reporting.rules import overview as rules
from mis.reporting.rules.overview import BayPeak
from mis.reporting.rules.overview import Fill
from mis.reporting.rules.overview import OverviewFilters


@pytest.mark.parametrize(
    ("part", "whole", "percent"),
    [
        (0, 1800, 0.0),
        (1, 1800, 0.0),
        (252, 1800, 14.0),
        (21, 24, 87.5),
        # 2/3 = 66.666…: làm tròn xuống, không lên 66.7.
        (2, 3, 66.6),
        (1799, 1800, 99.9),
        (1800, 1800, 100.0),
        # Vượt sức chứa (vd. giới hạn tier vừa hạ): không quá 100.
        (1900, 1800, 100.0),
        (5, 0, 0.0),
    ],
)
def test_fill_percent_floors_to_one_decimal_and_caps_at_100(part, whole, percent):
    assert rules.fill_percent(part, whole) == percent


def test_block_fill_uses_tier_limit_not_tiers():
    assert rules.block_fill(rows=6, bays=75, tier_limit=4, occupied=252) == Fill(
        capacity=1800,
        occupied=252,
        fill_percent=14.0,
    )
    assert rules.block_fill(rows=6, bays=75, tier_limit=3, occupied=0) == Fill(
        capacity=1350,
        occupied=0,
        fill_percent=0.0,
    )


def test_peak_bay_tie_takes_the_smaller_bay():
    peak = rules.peak_bay({30: 21, 12: 21, 5: 3}, rows=6, tier_limit=4)

    assert peak == BayPeak(bay=12, occupied=21, percent=87.5)


def test_peak_bay_takes_the_fullest_bay():
    peak = rules.peak_bay({1: 2, 40: 24, 12: 21}, rows=6, tier_limit=4)

    assert peak == BayPeak(bay=40, occupied=24, percent=100.0)


@pytest.mark.parametrize("counts", [{}, {3: 0}], ids=["khong-bay", "bay-0"])
def test_peak_bay_of_an_empty_block_is_none(counts):
    assert rules.peak_bay(counts, rows=6, tier_limit=4) == BayPeak(
        bay=None,
        occupied=0,
        percent=0.0,
    )


def test_block_side():
    assert rules.block_side("F12") == "F"
    assert rules.block_side("H1") == "H"
    with pytest.raises(ValueError, match="X1"):
        rules.block_side("X1")


def test_zone_fills_sum_per_side_and_always_have_both_zones():
    fills = [
        ("F1", Fill(capacity=1800, occupied=252, fill_percent=14.0)),
        ("F2", Fill(capacity=1800, occupied=1, fill_percent=0.0)),
        ("H1", Fill(capacity=1350, occupied=1350, fill_percent=100.0)),
    ]

    assert rules.zone_fills(fills) == {
        "F": Fill(capacity=3600, occupied=253, fill_percent=7.0),
        "H": Fill(capacity=1350, occupied=1350, fill_percent=100.0),
    }
    assert rules.zone_fills([]) == {
        "F": Fill(capacity=0, occupied=0, fill_percent=0.0),
        "H": Fill(capacity=0, occupied=0, fill_percent=0.0),
    }


def test_normalize_filters():
    filters = rules.normalize_filters(
        vessel_visit_ids=[7, 3, 7],
        pods=[" sgsin ", "HKHKG", "SGSIN", "  "],
        kinds=[CargoKind.DG, CargoKind.GP, CargoKind.DG],
    )

    assert filters == OverviewFilters(
        vessel_visit_ids=(3, 7),
        pods=("HKHKG", "SGSIN"),
        kinds=(CargoKind.GP, CargoKind.DG),
    )
    assert filters.active


def test_no_filters_is_inactive():
    assert not rules.normalize_filters().active
    # POD chỉ có khoảng trắng bị bỏ: không còn lọc nào.
    assert not rules.normalize_filters(pods=[" "]).active


def test_bay_capacity_is_rows_times_tier_limit():
    """Story 2.8: sức chứa một bay (dải bay D2), cùng mẫu số với bay cao nhất."""
    assert rules.bay_capacity(6, 4) == 24  # noqa: PLR2004
    assert rules.bay_capacity(6, 3) == 18  # noqa: PLR2004
    assert rules.fill_percent(22, rules.bay_capacity(6, 4)) == 91.6  # noqa: PLR2004
