"""Đọc file import (story 2.10 phần B, `mis/common/imports/reader.py`): xlsx/CSV, tiêu
đề, dòng trống, số dòng, giới hạn và các ca sai mẫu. Không cần CSDL."""

from __future__ import annotations

from datetime import datetime

import pytest

from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.imports import CellType
from mis.common.imports import Column
from mis.common.imports import ImportHandler
from mis.common.imports import RowAction
from mis.common.imports.cells import INTEGER_INVALID
from mis.common.imports.reader import read_rows
from mis.common.tests.import_helpers import csv_bytes
from mis.common.tests.import_helpers import xlsx_bytes

HANDLER = ImportHandler(
    kind="TEST_READER",
    label="Hàng thử",
    columns=(
        Column("name", "Tên hàng"),
        Column("qty", "Số lượng", CellType.INTEGER),
        Column("at", "Thời điểm", CellType.MOMENT, required=False),
    ),
    snapshot=dict,
    validate=lambda rows, snapshot: [],
    commit_row=lambda actor, row, snapshot: RowAction.CREATE,
)
MISMATCH = "File không đúng mẫu Hàng thử. Tải file mẫu."
HEADER = ["Tên hàng", "Số lượng", "Thời điểm"]


def read(name: str, data: bytes, *, max_rows: int = 100, max_bytes: int = 10**6):
    return read_rows(HANDLER, name, data, max_rows=max_rows, max_bytes=max_bytes)


def assert_refused(error: DomainError, code: ErrorCode, message: str) -> None:
    assert error.code is code
    assert error.message == message
    assert error.status == 422  # noqa: PLR2004


def test_xlsx_first_sheet_rows_are_numbered_like_the_file():
    data = xlsx_bytes(
        [
            HEADER,
            ["Gạo", 3, datetime(2026, 11, 15, 14, 0)],  # noqa: DTZ001
            [None, None, None],
            ["Muối", "4", "15/11/2026 08:30"],
        ],
        sheets=2,
    )

    rows = read("hang.xlsx", data)

    assert [row.row for row in rows] == [2, 4]
    assert rows[0].values == {
        "name": "Gạo",
        "qty": 3,
        "at": "2026-11-15T14:00:00+07:00",
    }
    assert rows[0].raw == {"name": "Gạo", "qty": 3, "at": "2026-11-15T14:00:00"}
    assert rows[1].values == {
        "name": "Muối",
        "qty": 4,
        "at": "2026-11-15T08:30:00+07:00",
    }
    assert rows[0].cell_errors == rows[1].cell_errors == {}


def test_csv_utf8_bom_with_uppercase_padded_headers_reads_like_xlsx():
    data = "﻿".encode() + csv_bytes(
        [
            ["  TÊN HÀNG ", "số lượng", "THỜI ĐIỂM"],
            ["Gạo", "3", "2026-11-15T14:00:00+07:00"],
        ],
    )

    rows = read("HANG.CSV", data)

    assert len(rows) == 1
    assert rows[0].row == 2  # noqa: PLR2004
    assert rows[0].values == {
        "name": "Gạo",
        "qty": 3,
        "at": "2026-11-15T14:00:00+07:00",
    }


def test_headers_match_api_field_names_and_extra_columns_are_ignored():
    data = csv_bytes([["Ghi chú", "QTY", "name"], ["bỏ qua", "2", "Gạo"]])

    rows = read("hang.csv", data)

    # Cột tùy chọn vắng mặt thì là ô trống.
    assert rows[0].values == {"name": "Gạo", "qty": 2, "at": None}


def test_short_csv_rows_are_padded_and_whitespace_rows_are_skipped():
    data = csv_bytes([HEADER, ["Gạo"], ["  ", "", " "], [], ["Muối", "x"]])

    rows = read("hang.csv", data)

    assert [row.row for row in rows] == [2, 5]
    assert rows[0].values == {"name": "Gạo", "qty": None, "at": None}
    assert rows[1].cell_errors == {"qty": INTEGER_INVALID}
    assert rows[1].values["qty"] is None
    assert rows[1].raw["qty"] == "x"


def test_file_with_only_a_header_has_no_rows():
    assert read("hang.xlsx", xlsx_bytes([HEADER])) == []


WRONG_EXTENSION = "Chỉ nhận file .xlsx hoặc .csv."
NOT_UTF8 = "File CSV phải lưu mã UTF-8."
UNREADABLE = "Không đọc được file."


@pytest.mark.parametrize(
    ("name", "data", "detail"),
    [
        # Latin-1: chỉ tên trường API mới mã hóa được; "é" là byte 0xE9, sai UTF-8.
        ("hang.csv", "name,qty\r\nCafé,1\r\n".encode("latin-1"), NOT_UTF8),
        ("hang.csv", csv_bytes([HEADER], encoding="utf-16"), NOT_UTF8),
        ("hang.pdf", b"%PDF-1.7", WRONG_EXTENSION),
        ("hang.xls", b"\xd0\xcf\x11\xe0", WRONG_EXTENSION),
        ("hang", csv_bytes([HEADER]), WRONG_EXTENSION),
        (None, csv_bytes([HEADER]), WRONG_EXTENSION),
        ("hang.xlsx", b"khong phai zip", UNREADABLE),
        ("hang.xlsx", csv_bytes([HEADER]), UNREADABLE),
        ("hang.csv", b"", "File không có dòng tiêu đề."),
        ("hang.csv", b"Ten,So\x00luong\n", "Thiếu cột: Tên hàng, Số lượng."),
    ],
    ids=[
        "csv-latin1",
        "csv-utf16",
        "pdf",
        "xls",
        "khong-duoi",
        "khong-ten",
        "xlsx-hong",
        "csv-doi-duoi-xlsx",
        "csv-rong",
        "csv-nul",
    ],
)
def test_wrong_file_is_template_mismatch_with_a_reason(name, data, detail):
    with pytest.raises(DomainError) as caught:
        read(name, data)

    assert_refused(caught.value, ErrorCode.IMPORT_TEMPLATE_MISMATCH, MISMATCH)
    assert caught.value.fields == {"file": [detail]}


def test_semicolon_csv_with_bom_from_vietnamese_excel_is_read():
    data = (
        b"\xef\xbb\xbf"
        + "Tên hàng;Số lượng;Thời điểm\r\nGạo, tẻ;3;15/11/2026 14:00\r\n".encode()
    )

    rows = read("hang.csv", data)

    assert [row.values for row in rows] == [
        {"name": "Gạo, tẻ", "qty": 3, "at": "2026-11-15T14:00:00+07:00"},
    ]


def test_comma_csv_with_semicolons_in_cells_stays_comma_separated():
    data = csv_bytes([HEADER, ["Gạo; tẻ", "3", ""]])

    assert read("hang.csv", data)[0].values["name"] == "Gạo; tẻ"


def test_nul_in_a_csv_cell_is_a_cell_error_kept_out_of_values_and_raw():
    data = csv_bytes([HEADER, ["Gạo\x00", "1", ""], ["Muối", "2", ""]])

    rows = read("hang.csv", data)

    assert rows[0].cell_errors == {"name": "Có ký tự không hợp lệ."}
    assert rows[0].values["name"] is None
    assert rows[0].raw["name"] == "Gạo"
    assert rows[1].cell_errors == {}
    assert "\x00" not in repr([row.values for row in rows] + [row.raw for row in rows])


def test_missing_required_column_is_template_mismatch_naming_it():
    with pytest.raises(DomainError) as caught:
        read("hang.xlsx", xlsx_bytes([["Tên hàng", "Thời điểm"], ["Gạo", None]]))

    assert_refused(caught.value, ErrorCode.IMPORT_TEMPLATE_MISMATCH, MISMATCH)
    assert caught.value.fields == {"file": ["Thiếu cột: Số lượng."]}


def test_more_rows_than_the_limit_is_too_large():
    rows = [HEADER, *(["Gạo", "1", ""] for _ in range(6))]

    assert len(read("hang.csv", csv_bytes(rows[:6]), max_rows=5)) == 5  # noqa: PLR2004
    with pytest.raises(DomainError) as caught:
        read("hang.csv", csv_bytes(rows), max_rows=5)

    assert_refused(
        caught.value,
        ErrorCode.IMPORT_TOO_LARGE,
        "File vượt giới hạn 5 dòng.",
    )


def test_blank_rows_do_not_count_toward_the_limit():
    rows = [HEADER, ["Gạo", "1", ""], ["", "", ""], ["", "", ""], ["Muối", "2", ""]]

    assert len(read("hang.csv", csv_bytes(rows), max_rows=2)) == 2  # noqa: PLR2004


def test_file_bigger_than_the_limit_is_too_large_in_mb():
    with pytest.raises(DomainError) as caught:
        read("hang.csv", b"x" * (5 * 1024 * 1024 + 1), max_bytes=5 * 1024 * 1024)

    assert_refused(
        caught.value,
        ErrorCode.IMPORT_TOO_LARGE,
        "File vượt giới hạn 5 MB.",
    )


def test_row_limit_message_uses_vietnamese_thousands_separator():
    rows = [HEADER, *(["Gạo", "1", ""] for _ in range(1001))]

    with pytest.raises(DomainError) as caught:
        read("hang.csv", csv_bytes(rows), max_rows=1000)

    assert caught.value.message == "File vượt giới hạn 1.000 dòng."
