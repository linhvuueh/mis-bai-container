"""Mã ô `common.rules.slot.Slot` (story 2.4): Python thuần, không CSDL.

- Parse/format hai chiều `F5-31-2-3` (block-bay-row-tier, đánh số từ 1).
- Chuẩn hóa đầu vào (khoảng trắng hai đầu, chữ thường); một mã ô chỉ có một cách viết.
- Hàm dựng từ chối giá trị sai; cận 1-99 khớp bố cục block.
"""

from __future__ import annotations

import re
from dataclasses import FrozenInstanceError

import pytest

from mis.catalog.rules import layout
from mis.common.rules import slot as slot_rules
from mis.common.rules.slot import Slot

# Câu do spec chép nguyên văn.
FORMAT_ERROR = "Mã ô phải có dạng block-bay-row-tier, ví dụ F5-31-2-3."


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("F5-31-2-3", Slot("F5", 31, 2, 3)),
        ("F1-1-1-1", Slot("F1", 1, 1, 1)),
        ("H12-38-6-4", Slot("H12", 38, 6, 4)),
        ("F10-9-10-2", Slot("F10", 9, 10, 2)),
        ("Z99-99-99-99", Slot("Z99", 99, 99, 99)),
    ],
)
def test_parse_and_format_round_trip(code, expected):
    parsed = Slot.parse(code)

    assert parsed == expected
    assert parsed.code == code
    assert str(parsed) == code
    assert Slot.parse(parsed.code) == parsed


@pytest.mark.parametrize(
    "text",
    [" f5-31-2-3 ", "f5-31-2-3", "\tF5-31-2-3\n", "  F5-31-2-3", "f5-31-2-3   "],
)
def test_parse_strips_and_uppercases(text):
    assert Slot.parse(text) == Slot("F5", 31, 2, 3)


@pytest.mark.parametrize(
    "text",
    [
        "F5-031-2-3",  # số 0 đứng đầu
        "F05-31-2-3",
        "F5-31-02-3",
        "F5-31-2-03",
        "F5-31-2",  # thiếu tier
        "F5-31-2-3-1",
        "F5-0-2-3",
        "F0-31-2-3",
        "F5-100-2-3",
        "F5-31-2-100",
        "F100-1-1-1",
        "FF5-31-2-3",
        "5-31-2-3",
        "F-31-2-3",
        "F5-31-2-3x",
        "F5 -31-2-3",
        "F5_31_2_3",
        "F5--31-2-3",
        "F5-+1-2-3",
        "F5-31-2--3",
        "F5\N{EN DASH}31\N{EN DASH}2\N{EN DASH}3",
        "F5-31-2-\N{ARABIC-INDIC DIGIT THREE}",
        # Chữ i không chấm, viết hoa thành "I".
        "\N{LATIN SMALL LETTER DOTLESS I}5-31-2-3",
        "",
        "   ",
    ],
)
def test_parse_rejects_wrong_format(text):
    with pytest.raises(ValueError, match=f"^{re.escape(FORMAT_ERROR)}$"):
        Slot.parse(text)


@pytest.mark.parametrize("value", [None, 5312, ["F5", 31, 2, 3]])
def test_parse_rejects_non_text(value):
    with pytest.raises(ValueError, match=re.escape(FORMAT_ERROR)):
        Slot.parse(value)


@pytest.mark.parametrize(
    "block_code",
    ["f5", "F0", "F05", "F100", "FF", "5", "", "F5 "],
)
def test_constructor_rejects_a_bad_block_code(block_code):
    with pytest.raises(ValueError, match="Mã block"):
        Slot(block_code, 1, 1, 1)


@pytest.mark.parametrize("field", ["bay", "row", "tier"])
@pytest.mark.parametrize("value", [0, -1, 100, True, False, 1.0, "3", None])
def test_constructor_rejects_a_bad_number(field, value):
    values = {"bay": 1, "row": 1, "tier": 1, field: value}

    with pytest.raises(ValueError, match=f"^{field} phải là số nguyên từ 1 đến 99"):
        Slot("F5", **values)


def test_bounds_match_the_block_layout_dimensions():
    assert slot_rules.MIN_NUMBER == layout.MIN_DIMENSION
    assert slot_rules.MAX_NUMBER == layout.MAX_DIMENSION
    assert Slot("F5", 99, 99, 99).code == "F5-99-99-99"
    assert Slot("F5", 1, 1, 1).code == "F5-1-1-1"


def test_with_tier_returns_a_new_slot_in_the_same_stack():
    slot = Slot("F5", 31, 2, 3)

    assert slot.with_tier(1) == Slot("F5", 31, 2, 1)
    assert slot == Slot("F5", 31, 2, 3)
    with pytest.raises(ValueError, match="tier"):
        slot.with_tier(0)
    with pytest.raises(ValueError, match="tier"):
        slot.with_tier(100)


def test_slot_is_frozen_and_hashable():
    slot = Slot("F5", 31, 2, 3)

    with pytest.raises(FrozenInstanceError):
        slot.tier = 4  # type: ignore[misc]
    assert {slot: "x"}[Slot.parse("f5-31-2-3")] == "x"
