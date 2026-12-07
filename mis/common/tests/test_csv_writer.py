"""Ghi CSV dùng chung (`mis/common/exports/csv_writer.py`, story 8.5 phần B): BOM, phân
cách, xuống dòng, ô trống, bool, chống chèn công thức. Không cần CSDL."""

from __future__ import annotations

import csv
import io

import pytest

from mis.common.exports.csv_writer import csv_bytes
from mis.common.exports.csv_writer import csv_cell


def test_bom_header_and_crlf():
    content = csv_bytes(["a", "b"], [[1, "x"], [2, "y"]])

    assert content.startswith(b"\xef\xbb\xbf")
    assert content == b"\xef\xbb\xbfa,b\r\n1,x\r\n2,y\r\n"


def test_none_bool_and_numbers():
    content = csv_bytes(["n", "t", "f", "i", "x"], [[None, True, False, 0, 4.5]])

    assert content.decode("utf-8-sig") == "n,t,f,i,x\r\n,true,false,0,4.5\r\n"


def test_quotes_commas_newlines_and_vietnamese_round_trip():
    row = ['MSC ANNA / 245N, chuyến "đặc biệt"', "dòng 1\ndòng 2", "Cảng Ặ Ữ"]

    content = csv_bytes(["a", "b", "c"], [row])

    parsed = list(csv.reader(io.StringIO(content.decode("utf-8-sig"), newline="")))
    assert parsed == [["a", "b", "c"], row]


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ('=HYPERLINK("http://x")', '\'=HYPERLINK("http://x")'),
        ("+1", "'+1"),
        ("-1", "'-1"),
        ("@SUM(A1)", "'@SUM(A1)"),
        ("\tx", "'\tx"),
        ("SGSIN", "SGSIN"),
        ("2026-11-20T01:00:00Z", "2026-11-20T01:00:00Z"),
        ("", ""),
        ("'abc", "''abc"),
        ("a'b", "a'b"),
    ],
)
def test_formula_cells_are_escaped(value, expected):
    assert csv_cell(value) == expected


def test_negative_numbers_are_not_escaped():
    assert csv_cell(-18) == "-18"
    assert csv_cell(-0.5) == "-0.5"


def test_dangerous_cell_in_file():
    content = csv_bytes(["pod"], [['=HYPERLINK("http://x","y")']])

    parsed = list(csv.reader(io.StringIO(content.decode("utf-8-sig"), newline="")))
    assert parsed[1] == ['\'=HYPERLINK("http://x","y")']


@pytest.mark.parametrize("value", [{"a": 1}, [1, 2], (1,)])
def test_nested_values_are_rejected(value):
    with pytest.raises(TypeError):
        csv_cell(value)


@pytest.mark.parametrize("value", ["=1+2", "'=1+2", "''x", "-ABC", "plain", ""])
def test_stripping_one_leading_quote_restores_the_value(value):
    text = csv_cell(value)

    assert (text[1:] if text.startswith("'") else text) == value
