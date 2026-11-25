"""Đổi kiểu ô của pipeline import (story 2.10 phần B, `mis/common/imports/cells.py`).
Python thuần, không cần CSDL."""

from __future__ import annotations

from datetime import UTC
from datetime import date
from datetime import datetime
from datetime import time

import pytest

from mis.common.imports.cells import INTEGER_INVALID
from mis.common.imports.cells import INVALID_CHARACTER
from mis.common.imports.cells import MOMENT_INVALID
from mis.common.imports.cells import CellType
from mis.common.imports.cells import convert
from mis.common.imports.cells import display
from mis.common.imports.cells import is_blank


@pytest.mark.parametrize("raw", [None, "", "   ", "\t\n"])
@pytest.mark.parametrize("cell_type", list(CellType), ids=str)
def test_blank_cell_is_none_without_error(cell_type, raw):
    assert is_blank(raw)
    assert convert(cell_type, raw) == (None, None)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("msc anna", "msc anna"),
        ("  245N ", "  245N "),
        (245, "245"),
        (245.0, "245"),
        (2.5, "2.5"),
        (True, "TRUE"),
        (datetime(2026, 11, 15, 14, 0), "2026-11-15T14:00:00"),  # noqa: DTZ001
    ],
)
def test_text(raw, expected):
    assert convert(CellType.TEXT, raw) == (expected, None)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [(1, 1), (2.0, 2), ("3", 3), (" 12 ", 12), ("-4", -4), ("+5", 5)],
)
def test_integer_accepts_int_digit_string_and_whole_float(raw, expected):
    value, error = convert(CellType.INTEGER, raw)

    assert (value, error) == (expected, None)
    assert type(value) is int


@pytest.mark.parametrize(
    "raw",
    [1.5, "1.0", "1,0", "một", "1_000", chr(0x661), True, float("nan"), float("inf")],
)
def test_integer_rejects_everything_else(raw):
    assert convert(CellType.INTEGER, raw) == (None, INTEGER_INVALID)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        # Ô ngày giờ của Excel (openpyxl trả datetime không múi giờ): giờ Việt Nam.
        (datetime(2026, 11, 15, 14, 0), "2026-11-15T14:00:00+07:00"),  # noqa: DTZ001
        (date(2026, 11, 15), "2026-11-15T00:00:00+07:00"),
        # datetime đã có múi giữ nguyên.
        (datetime(2026, 11, 15, 7, 0, tzinfo=UTC), "2026-11-15T07:00:00+00:00"),
        # ISO 8601 có và không có múi giờ.
        ("2026-11-15T14:00:00+07:00", "2026-11-15T14:00:00+07:00"),
        ("2026-11-15T07:00:00Z", "2026-11-15T07:00:00+00:00"),
        ("2026-11-15T14:00", "2026-11-15T14:00:00+07:00"),
        ("2026-11-15 14:00:00", "2026-11-15T14:00:00+07:00"),
        # dd/mm/yyyy hh:mm, giờ Việt Nam.
        ("15/11/2026 14:00", "2026-11-15T14:00:00+07:00"),
        (" 5/1/2026 9:05 ", "2026-01-05T09:05:00+07:00"),
        ("15/11/2026 14:00:30", "2026-11-15T14:00:30+07:00"),
    ],
)
def test_moment_is_iso_with_timezone(raw, expected):
    assert convert(CellType.MOMENT, raw) == (expected, None)


@pytest.mark.parametrize(
    "raw",
    [
        "31/02/2026 10:00",
        "15/11/2026 25:00",
        "15/11/2026",
        "11/15/2026 14:00 PM",
        "ngày mai",
        # ISO 8601 chỉ có ngày thiếu giờ, như 15/11/2026 (ô ngày của Excel thì nhận).
        "2026-11-15",
        "20261115",
        46000.5,
        46000,
        time(14, 0),
        True,
    ],
)
def test_moment_rejects_invalid_values(raw):
    assert convert(CellType.MOMENT, raw) == (None, MOMENT_INVALID)


def test_integer_with_more_digits_than_int_allows_is_a_cell_error():
    """`int()` từ chối chuỗi quá 4.300 chữ số: lỗi của ô, không làm hỏng cả file."""
    assert convert(CellType.INTEGER, "9" * 5000) == (None, INTEGER_INVALID)


@pytest.mark.parametrize("cell_type", list(CellType), ids=str)
def test_nul_character_is_a_cell_error_of_every_type(cell_type):
    """PostgreSQL (jsonb) không lưu được ký tự NUL."""
    assert convert(cell_type, "MSC\x00ANNA") == (None, INVALID_CHARACTER)
    assert convert(cell_type, "2026-11-15T14:00\x00:00+07:00") == (
        None,
        INVALID_CHARACTER,
    )


def test_display_keeps_json_values_and_writes_moments_as_iso():
    assert display(None) is None
    assert display("MSC") == "MSC"
    assert display(3) == 3  # noqa: PLR2004
    assert display(datetime(2026, 11, 15, 14, 0)) == "2026-11-15T14:00:00"  # noqa: DTZ001
    assert display(time(14, 0)) == "14:00:00"
    assert display("MSC\x00ANNA") == "MSCANNA"
