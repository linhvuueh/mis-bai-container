"""Đổi kiểu một ô của file import (AD-20, story 2.10 phần B). Python thuần.

Ô đọc từ file là giá trị thô: chuỗi (CSV, ô chữ của Excel), số nguyên hoặc số thực (ô
số của Excel), `datetime` (ô ngày giờ của Excel), hoặc None (ô trống). `convert` đổi
một ô theo kiểu của cột (`CellType`) thành giá trị JSON được, để lưu vào payload của
task kiểm:

- `TEXT`: chuỗi như trong ô (số của Excel thành chữ số, `245.0` thành `"245"`);
- `INTEGER`: số nguyên, chuỗi chữ số, hoặc số thực không có phần lẻ;
- `MOMENT`: ô ngày giờ của Excel, chuỗi ISO 8601 có giờ, hoặc `dd/mm/yyyy hh:mm`; giờ
  không kèm múi giờ hiểu là giờ Việt Nam (Asia/Ho_Chi_Minh). Kết quả là chuỗi ISO 8601
  có múi giờ. Chuỗi chỉ có ngày (`2026-11-15`, `15/11/2026`) là sai.

Ô có ký tự NUL (jsonb không lưu được) là lỗi ở mọi kiểu. Ô trống (None, chuỗi toàn
khoảng trắng) đổi thành None, không lỗi: cột bắt buộc hay không là luật của handler.
Sai kiểu thì trả câu tiếng Việt, giá trị None.
2.11 (container, tồn bãi) dùng lại các kiểu này.
"""

from __future__ import annotations

import re
from datetime import date
from datetime import datetime
from datetime import time
from enum import StrEnum
from typing import Any
from zoneinfo import ZoneInfo

# Việt Nam không đổi giờ theo mùa: mọi giờ không kèm múi là +07:00.
VIETNAM = ZoneInfo("Asia/Ho_Chi_Minh")

INTEGER_INVALID = "Phải là số nguyên."
# Ký tự NUL: PostgreSQL (jsonb) không lưu được.
INVALID_CHARACTER = "Có ký tự không hợp lệ."
NUL = "\x00"
MOMENT_INVALID = (
    "Nhập ngày giờ dạng dd/mm/yyyy hh:mm (vd. 15/11/2026 14:00) hoặc ISO 8601 "
    "(vd. 2026-11-15T14:00:00+07:00)."
)

# Chuỗi chữ số ASCII, có thể kèm dấu (`int()` còn nhận `_` và chữ số Unicode).
_INTEGER_PATTERN = re.compile(r"[+-]?[0-9]+")
# dd/mm/yyyy hh:mm (ngày, tháng, giờ được viết một chữ số; giây không bắt buộc).
_DAY_FIRST_PATTERN = re.compile(
    r"(\d{1,2})/(\d{1,2})/(\d{4})\s+(\d{1,2}):(\d{2})(?::(\d{2}))?",
)


class CellType(StrEnum):
    TEXT = "TEXT"
    INTEGER = "INTEGER"
    MOMENT = "MOMENT"


# Mô tả kiểu cho sheet "Hướng dẫn" của file mẫu.
TYPE_LABELS: dict[CellType, str] = {
    CellType.TEXT: "Chữ",
    CellType.INTEGER: "Số nguyên",
    CellType.MOMENT: "Ngày giờ",
}
TYPE_FORMATS: dict[CellType, str] = {
    CellType.TEXT: "Chữ tự do.",
    CellType.INTEGER: "Số nguyên, vd. 1.",
    CellType.MOMENT: (
        "Ô ngày giờ của Excel, hoặc dd/mm/yyyy hh:mm (vd. 15/11/2026 14:00), hoặc ISO "
        "8601 (vd. 2026-11-15T14:00:00+07:00). Không ghi múi giờ thì hiểu là giờ Việt "
        "Nam."
    ),
}

type Converted = tuple[Any, str | None]


def is_blank(raw: object) -> bool:
    """Ô trống: None hoặc chuỗi chỉ có khoảng trắng."""
    return raw is None or (isinstance(raw, str) and not raw.strip())


def display(raw: object) -> str | int | float | bool | None:
    """Giá trị thô của ô ở dạng JSON được (để ghi lại vào file lỗi đúng như người
    dùng đã nhập): `datetime`, `date`, `time` thành chuỗi ISO 8601; bỏ ký tự NUL."""
    if isinstance(raw, str):
        return raw.replace(NUL, "")
    if raw is None or isinstance(raw, int | float | bool):
        return raw
    if isinstance(raw, date | time):
        return raw.isoformat()
    return str(raw)


def _to_text(raw: object) -> Converted:
    if isinstance(raw, bool):
        return ("TRUE" if raw else "FALSE"), None
    if isinstance(raw, float) and raw.is_integer():
        return str(int(raw)), None
    if isinstance(raw, date | time):
        return raw.isoformat(), None
    return str(raw), None


def _to_integer(raw: object) -> Converted:
    if isinstance(raw, bool):
        return None, INTEGER_INVALID
    if isinstance(raw, int):
        return raw, None
    if isinstance(raw, float):
        return (int(raw), None) if raw.is_integer() else (None, INTEGER_INVALID)
    if isinstance(raw, str) and _INTEGER_PATTERN.fullmatch(raw.strip()):
        try:
            return int(raw.strip()), None
        except ValueError:
            # Quá giới hạn số chữ số của `int()` (4.300).
            return None, INTEGER_INVALID
    return None, INTEGER_INVALID


def _in_vietnam(moment: datetime) -> datetime:
    """Giờ không kèm múi giờ là giờ Việt Nam; giờ có múi giữ nguyên."""
    if moment.utcoffset() is None:
        return moment.replace(tzinfo=VIETNAM)
    return moment


def _parse_moment_text(text: str) -> datetime | None:
    match = _DAY_FIRST_PATTERN.fullmatch(text)
    try:
        if match is not None:
            day, month, year, hour, minute, second = match.groups()
            return datetime(  # noqa: DTZ001 (múi giờ gắn ở `_in_vietnam`)
                int(year),
                int(month),
                int(day),
                int(hour),
                int(minute),
                int(second or 0),
            )
        if "T" not in text.upper() and " " not in text:
            # ISO 8601 chỉ có ngày (2026-11-15): thiếu giờ, như 15/11/2026.
            return None
        return datetime.fromisoformat(text)
    except ValueError:
        # Ngày ngoài lịch (31/02), giờ 25:00, hay chuỗi không phải ISO 8601.
        return None


def _to_moment(raw: object) -> Converted:
    if isinstance(raw, datetime):
        moment: datetime | None = raw
    elif isinstance(raw, date):
        moment = datetime.combine(raw, time())
    elif isinstance(raw, str):
        text = raw.strip()
        # `fromisoformat` của CPython bỏ qua phần sau ký tự NUL: chặn ký tự điều khiển.
        moment = _parse_moment_text(text) if text.isprintable() else None
    else:
        # Số (ô chưa định dạng ngày giờ), giờ không có ngày (`time`), đúng/sai.
        moment = None
    if moment is None:
        return None, MOMENT_INVALID
    return _in_vietnam(moment).isoformat(), None


_CONVERTERS = {
    CellType.TEXT: _to_text,
    CellType.INTEGER: _to_integer,
    CellType.MOMENT: _to_moment,
}


def convert(cell_type: CellType, raw: object) -> Converted:
    """(giá trị JSON được, câu lỗi) của một ô theo kiểu cột. Ô trống: (None, None).
    Sai kiểu: (None, câu lỗi)."""
    if is_blank(raw):
        return None, None
    if isinstance(raw, str) and NUL in raw:
        return None, INVALID_CHARACTER
    return _CONVERTERS[cell_type](raw)
