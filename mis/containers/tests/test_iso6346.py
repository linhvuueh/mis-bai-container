"""Số container ISO 6346 (`containers/rules/iso6346.py`, story 2.5)."""

from __future__ import annotations

import pytest

from mis.containers.rules import iso6346


@pytest.mark.parametrize(
    "number",
    [
        "TCXU0759543",
        "MSCU1234566",
        "CSQU3054383",
        # Tổng mod 11 bằng 10: chữ số kiểm tra tính là 0.
        "TCXU0000080",
        "ABCJ0000010",
        # Chữ loại thiết bị Z (tổng chia hết cho 11).
        "ABCZ0000010",
    ],
)
def test_valid_numbers_pass(number):
    assert iso6346.check_number(number) is None


def test_letter_values_skip_multiples_of_eleven():
    """A=10, B=12 (bỏ 11), K=21, L=23 (bỏ 22), U=32, V=34 (bỏ 33), Z=38."""
    values = iso6346._VALUES  # noqa: SLF001
    assert [values[letter] for letter in "ABKLUVZ"] == [10, 12, 21, 23, 32, 34, 38]
    assert all(value % 11 != 0 for value in values.values() if value >= 10)  # noqa: PLR2004


def test_check_digit_of_the_reference_number():
    assert iso6346.check_digit("TCXU075954") == 3  # noqa: PLR2004


@pytest.mark.parametrize("prefix", ["TCXU000008", "ABCJ000001"])
def test_check_digit_ten_counts_as_zero(prefix):
    """TCXU000008: 31 + 13x2 + 36x4 + 32x8 + 8x512 = 4553 = 11 x 413 + 10.
    ABCJ000001: 10 + 12x2 + 13x4 + 20x8 + 1x512 = 758 = 11 x 68 + 10."""
    total = sum(
        iso6346._VALUES[char] * 2**position  # noqa: SLF001
        for position, char in enumerate(prefix)
    )
    assert total % 11 == 10  # noqa: PLR2004
    assert iso6346.check_digit(prefix) == 0


@pytest.mark.parametrize(
    ("number", "message"),
    [
        ("TCXU0759544", iso6346.CHECK_DIGIT_WRONG),
        ("MSCU1234565", iso6346.CHECK_DIGIT_WRONG),
        ("", iso6346.REQUIRED),
        ("   ", iso6346.REQUIRED),
        ("TCXU075954", iso6346.NUMBER_INVALID),
        ("TCXU07595431", iso6346.NUMBER_INVALID),
        ("TCXA0759543", iso6346.NUMBER_INVALID),
        ("TC1U0759543", iso6346.NUMBER_INVALID),
        ("TCXU07595A3", iso6346.NUMBER_INVALID),
        ("TCXU-0759543", iso6346.NUMBER_INVALID),
        # Chữ số Unicode (không phải ASCII) không lọt qua.
        ("TCXU075954٣", iso6346.NUMBER_INVALID),
        ("TCXß0759543", iso6346.NUMBER_INVALID),
    ],
)
def test_invalid_numbers_have_a_message(number, message):
    assert iso6346.check_number(number) == message


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (" tcxu 075954 3 ", "TCXU0759543"),
        ("TCXU\t075954\n3", "TCXU0759543"),
        ("tcxu0759543", "TCXU0759543"),
    ],
)
def test_normalize_removes_spaces_and_uppercases(raw, expected):
    assert iso6346.normalize_number(raw) == expected
    assert iso6346.check_number(raw) is None


def test_display_format_groups_owner_serial_and_check_digit():
    assert iso6346.format_number_display(" tcxu 075954 3 ") == "TCXU 075954 3"


def test_display_of_an_invalid_number_is_the_normalized_text():
    assert iso6346.format_number_display("abc 12") == "ABC12"


def test_check_digit_rejects_a_bad_prefix():
    with pytest.raises(ValueError, match="10 ký tự"):
        iso6346.check_digit("TCXU07595")


def test_serial_number_is_the_six_digits_between_prefix_and_check_digit():
    assert iso6346.serial_number("TCXU0759543") == "075954"
    assert iso6346.serial_number(" tcxu 075954 3 ") == "075954"
    assert iso6346.serial_number("abc 12") is None


# ------------------------------------------------------------------------------------
# Đoạn tìm kiếm (story 2.9).
# ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "normalized"),
    [
        ("0759", "0759"),
        ("tcxu 07", "TCXU07"),
        (" T ", "T"),
        ("TCXU0759543", "TCXU0759543"),
        ("x\t1\n2", "X12"),
    ],
)
def test_valid_search_fragments(text, normalized):
    assert iso6346.check_search(text) is None
    assert iso6346.normalize_number(text) == normalized


@pytest.mark.parametrize(
    "text",
    ["", "   ", "TC-X", "TCXU07595431", "Đ12", "ß", "TCX%", "0759_"],
)
def test_invalid_search_fragments(text):
    assert iso6346.check_search(text) == iso6346.SEARCH_INVALID
