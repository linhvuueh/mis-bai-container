"""Luật bố cục block (`catalog/rules/layout.py`, story 2.1): Python thuần, không CSDL.

- Cận của row, bay, tier (1-99), `1 <= tier_limit <= tiers`.
- `reefer_plugs` từ 0 đến row x bay x giới hạn tier, bằng 0 khi không phải khu Reefer.
- Kiểm kiểu và giá trị của dữ liệu thô (file cấu hình mặc định).
- Thứ tự vị trí F1…F12, H1…H12; trước/sau của nhật ký.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from mis.catalog.rules import layout as rules
from mis.catalog.rules.layout import BlockDirection
from mis.catalog.rules.layout import BlockLayout
from mis.catalog.rules.layout import LayoutChanges
from mis.catalog.rules.layout import SpecialZone

# Câu do spec và D9 hiển thị dưới ô (chép nguyên văn).
DIMENSION_RANGE = "Nhập số nguyên từ 1 đến 99."
NOT_REEFER = (
    "Chỉ block khu Reefer có ổ cắm reefer. Nhập 0, hoặc đổi khu đặc biệt sang Reefer."
)
REEFER_BOUND_1350 = (
    "Số ổ cắm reefer phải từ 0 đến 1.350 (số row nhân số bay nhân giới hạn tier)."
)

STANDARD = BlockLayout(
    rows=6,
    bays=75,
    tiers=4,
    tier_limit=4,
    direction=BlockDirection.EXPORT,
    special_zone=SpecialZone.NONE,
    reefer_plugs=0,
)
REEFER = replace(STANDARD, special_zone=SpecialZone.REEFER, reefer_plugs=150)


def raw(layout: BlockLayout = STANDARD, **overrides: Any) -> dict[str, Any]:
    """Một mục dạng JSON của bố cục (enum ghi bằng chuỗi)."""
    values = rules.layout_audit(layout)
    values.update(overrides)
    return values


# ---------------------------------------------------------------------------
# Mã block và vị trí.
# ---------------------------------------------------------------------------


def test_block_codes_are_f1_to_f12_then_h1_to_h12():
    assert (
        *(f"F{number}" for number in range(1, 13)),
        *(f"H{number}" for number in range(1, 13)),
    ) == rules.BLOCK_CODES


def test_block_position_follows_the_map_not_the_string_order():
    codes = ["H1", "F10", "F2", "H12", "F1", "H2"]

    assert sorted(codes, key=rules.block_position) == [
        "F1",
        "F2",
        "F10",
        "H1",
        "H2",
        "H12",
    ]


@pytest.mark.parametrize("code", ["f1", "F0", "F13", "H", "", "Z9", "F1\x00"])
def test_unknown_code_is_not_a_block_code(code):
    assert not rules.is_block_code(code)
    with pytest.raises(ValueError, match="Mã block"):
        rules.block_position(code)


# ---------------------------------------------------------------------------
# check_layout.
# ---------------------------------------------------------------------------


def test_standard_and_reefer_layouts_are_valid():
    assert rules.check_layout(STANDARD) == {}
    assert rules.check_layout(REEFER) == {}


@pytest.mark.parametrize("field", ["rows", "bays", "tiers"])
@pytest.mark.parametrize("value", [0, -1, 100, 10**12])
def test_dimension_outside_1_to_99_is_an_error(field, value):
    errors = rules.check_layout(replace(STANDARD, **{field: value}))

    # tier_limit 4 vẫn trong 1..99 nên chỉ trường này lỗi.
    assert errors == {field: [DIMENSION_RANGE]}


@pytest.mark.parametrize("field", ["rows", "bays", "tiers"])
@pytest.mark.parametrize("value", [1, 99])
def test_dimension_bounds_are_included(field, value):
    layout = replace(STANDARD, **{field: value, "tier_limit": 1})

    assert rules.check_layout(layout) == {}


def test_tier_limit_above_tiers_is_an_error():
    errors = rules.check_layout(replace(STANDARD, tiers=3, tier_limit=4))

    assert errors == {"tier_limit": ["Giới hạn tier phải từ 1 đến số tier (3)."]}


@pytest.mark.parametrize("tier_limit", [0, -2])
def test_tier_limit_below_one_is_an_error(tier_limit):
    errors = rules.check_layout(replace(STANDARD, tier_limit=tier_limit))

    assert errors == {"tier_limit": ["Giới hạn tier phải từ 1 đến số tier (4)."]}


def test_tier_limit_equal_to_tiers_or_lower_is_valid():
    assert rules.check_layout(replace(STANDARD, tier_limit=1)) == {}
    assert rules.check_layout(replace(STANDARD, tiers=6, tier_limit=6)) == {}


def test_tier_limit_with_invalid_tiers_is_only_checked_against_1_to_99():
    assert rules.check_layout(replace(STANDARD, tiers=0, tier_limit=4)) == {
        "tiers": [DIMENSION_RANGE],
    }
    assert rules.check_layout(replace(STANDARD, tiers=0, tier_limit=0)) == {
        "tiers": [DIMENSION_RANGE],
        "tier_limit": [DIMENSION_RANGE],
    }


@pytest.mark.parametrize("zone", [SpecialZone.NONE, SpecialZone.DG])
@pytest.mark.parametrize("plugs", [1, 150, -1])
def test_reefer_plugs_outside_a_reefer_zone_is_an_error(zone, plugs):
    errors = rules.check_layout(
        replace(STANDARD, special_zone=zone, reefer_plugs=plugs),
    )

    assert errors == {"reefer_plugs": [NOT_REEFER]}


def test_reefer_zone_accepts_0_up_to_rows_x_bays_x_tier_limit():
    assert rules.check_layout(replace(REEFER, reefer_plugs=0)) == {}
    assert rules.check_layout(replace(REEFER, reefer_plugs=6 * 75 * 4)) == {}
    # Cận theo giới hạn tier, không theo số tier.
    assert (
        rules.check_layout(replace(REEFER, tier_limit=3, reefer_plugs=6 * 75 * 3)) == {}
    )


def test_reefer_plugs_above_the_bound_is_an_error():
    errors = rules.check_layout(replace(REEFER, tier_limit=3, reefer_plugs=1351))

    assert errors == {"reefer_plugs": [REEFER_BOUND_1350]}


def test_negative_reefer_plugs_in_a_reefer_zone_is_an_error():
    errors = rules.check_layout(replace(REEFER, reefer_plugs=-1))

    assert errors == {"reefer_plugs": ["Số ổ cắm reefer không được âm."]}


def test_reefer_bound_is_skipped_when_a_size_is_already_wrong():
    errors = rules.check_layout(replace(REEFER, rows=0, reefer_plugs=10**6))

    assert errors == {"rows": [DIMENSION_RANGE]}


def test_several_errors_are_reported_together():
    layout = replace(
        STANDARD,
        rows=0,
        bays=100,
        tiers=3,
        tier_limit=4,
        reefer_plugs=5,
    )

    assert set(rules.check_layout(layout)) == {
        "rows",
        "bays",
        "tier_limit",
        "reefer_plugs",
    }


def test_slot_count_and_max_reefer_plugs():
    assert rules.slot_count(STANDARD) == 1800  # noqa: PLR2004
    assert rules.max_reefer_plugs(replace(STANDARD, tier_limit=3)) == 1350  # noqa: PLR2004


# ---------------------------------------------------------------------------
# apply_changes.
# ---------------------------------------------------------------------------


def test_apply_changes_keeps_fields_that_are_not_sent():
    changed = rules.apply_changes(
        STANDARD,
        LayoutChanges(layout_version=1, tier_limit=3, direction=BlockDirection.IMPORT),
    )

    assert changed == replace(
        STANDARD,
        tier_limit=3,
        direction=BlockDirection.IMPORT,
    )


def test_apply_changes_with_nothing_sent_is_the_same_layout():
    assert rules.apply_changes(STANDARD, LayoutChanges(layout_version=1)) == STANDARD


def test_apply_changes_takes_zero_as_a_value_not_as_missing():
    changed = rules.apply_changes(
        REEFER,
        LayoutChanges(layout_version=1, reefer_plugs=0),
    )

    assert changed.reefer_plugs == 0


# ---------------------------------------------------------------------------
# Dữ liệu thô (file cấu hình mặc định).
# ---------------------------------------------------------------------------


def test_layout_from_mapping_reads_a_valid_item():
    layout, errors = rules.layout_from_mapping(raw(REEFER))

    assert errors == {}
    assert layout == REEFER


def test_layout_from_mapping_reports_missing_fields():
    item = raw()
    del item["tiers"]
    del item["direction"]

    layout, errors = rules.layout_from_mapping(item)

    assert layout is None
    assert errors == {"tiers": ["Bắt buộc nhập."], "direction": ["Bắt buộc nhập."]}


@pytest.mark.parametrize("value", ["4", 4.0, True, None, [4]], ids=repr)
def test_layout_from_mapping_rejects_non_integers(value):
    layout, errors = rules.layout_from_mapping(raw(rows=value))

    assert layout is None
    assert errors == {"rows": ["Phải là số nguyên."]}


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("direction", "export"),
        ("direction", "REEFER"),
        ("special_zone", "OOG"),
        ("special_zone", 1),
    ],
)
def test_layout_from_mapping_rejects_values_outside_the_enum(field, value):
    layout, errors = rules.layout_from_mapping(raw(**{field: value}))

    assert layout is None
    assert errors == {field: ["Giá trị không nằm trong danh sách cho phép."]}


def test_layout_from_mapping_applies_the_layout_rules():
    layout, errors = rules.layout_from_mapping(raw(tier_limit=5))

    assert layout is None
    assert errors == {"tier_limit": ["Giới hạn tier phải từ 1 đến số tier (4)."]}


def default_items() -> list[dict[str, Any]]:
    return [{"code": code, **raw()} for code in rules.BLOCK_CODES]


def test_check_default_blocks_accepts_24_valid_blocks_in_any_order():
    items = list(reversed(default_items()))

    blocks, problems = rules.check_default_blocks(items)

    assert problems == []
    assert [block.code for block in blocks] == list(rules.BLOCK_CODES)
    assert all(block.layout == STANDARD for block in blocks)


def test_check_default_blocks_rejects_a_non_list():
    assert rules.check_default_blocks({"blocks": []}) == (
        [],
        ["Nội dung phải là một danh sách block."],
    )


def test_check_default_blocks_names_every_problem():
    items = default_items()
    items[0]["tier_limit"] = 5  # F1
    items[1]["reefer_plugs"] = 3  # F2: không phải khu Reefer
    items[2]["note"] = "x"  # F3: trường lạ
    items[3]["code"] = "F99"  # mã lạ, F4 thành thiếu
    items.append({"code": "H1", **raw()})  # trùng
    del items[23]  # bỏ H12 (mục cuối trước khi thêm H1 trùng)

    blocks, problems = rules.check_default_blocks(items)

    assert blocks == []
    assert problems == [
        "F1.tier_limit: Giới hạn tier phải từ 1 đến số tier (4).",
        f"F2.reefer_plugs: {NOT_REEFER}",
        "F3.note: trường không có trong bố cục block.",
        "Mục 3.code: mã block phải là một trong F1-F12, H1-H12.",
        "H1: mã block bị trùng.",
        "F4: thiếu block.",
        "H12: thiếu block.",
    ]


def test_check_default_blocks_rejects_an_item_that_is_not_an_object():
    items = [*default_items(), "F1"]

    blocks, problems = rules.check_default_blocks(items)

    assert blocks == []
    assert problems == ["Mục 24: phải là một object."]


# ---------------------------------------------------------------------------
# Nhật ký.
# ---------------------------------------------------------------------------


def test_layout_audit_has_every_layout_field_as_json_values():
    assert rules.layout_audit(REEFER) == {
        "rows": 6,
        "bays": 75,
        "tiers": 4,
        "tier_limit": 4,
        "direction": "EXPORT",
        "special_zone": "REEFER",
        "reefer_plugs": 150,
    }


def test_update_audit_has_only_changed_keys():
    after = replace(STANDARD, tier_limit=3, direction=BlockDirection.EMPTY)

    assert rules.update_audit(STANDARD, after) == (
        {"tier_limit": 4, "direction": "EXPORT"},
        {"tier_limit": 3, "direction": "EMPTY"},
    )
    assert rules.update_audit(STANDARD, STANDARD) == ({}, {})
