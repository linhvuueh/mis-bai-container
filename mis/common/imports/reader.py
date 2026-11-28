"""Đọc file import (AD-20, story 2.10 phần B): xlsx hoặc CSV, tiêu đề, đổi kiểu ô.

- `.xlsx`: sheet đầu, openpyxl `read_only`, `data_only` (ô công thức lấy giá trị đã
  tính). `.csv`: UTF-8 hoặc UTF-8-BOM, phân cách bằng `,` hoặc `;` (chọn theo dòng tiêu
  đề). Đuôi khác, mã khác UTF-8 hay xlsx hỏng: 422 `IMPORT_TEMPLATE_MISMATCH`, lý do
  một dòng ở trường `file`.
- Dòng 1 là tiêu đề: so khớp sau khi bỏ khoảng trắng hai đầu, không phân biệt hoa
  thường, với tiêu đề tiếng Việt của mẫu hoặc tên trường API. Thiếu cột bắt buộc:
  `IMPORT_TEMPLATE_MISMATCH`. Cột thừa bị bỏ qua.
- Dòng trống hoàn toàn bị bỏ qua. Số dòng là số dòng trong file (dòng dữ liệu đầu là 2).
- Quá `max_bytes` hay quá `max_rows` dòng dữ liệu: 422 `IMPORT_TOO_LARGE`.

Không ghi gì xuống đĩa: file đọc từ bộ nhớ.
"""

from __future__ import annotations

import csv
import io
import logging
import unicodedata
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import TYPE_CHECKING
from typing import Any

from openpyxl import load_workbook

from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.imports import cells

if TYPE_CHECKING:
    from collections.abc import Iterable
    from collections.abc import Iterator

    from mis.common.imports.registry import Column
    from mis.common.imports.registry import ImportHandler

logger = logging.getLogger(__name__)

XLSX = ".xlsx"
CSV = ".csv"
EXTENSIONS = (XLSX, CSV)
# Dòng tiêu đề là dòng 1 của file; dòng dữ liệu đầu là dòng 2.
HEADER_ROW = 1
BYTES_PER_MB = 1024 * 1024
MISSING_COLUMNS = "Thiếu cột: {columns}."
# Lý do sai mẫu, đặt ở trường `file` (câu chính giữ nguyên).
WRONG_EXTENSION = "Chỉ nhận file .xlsx hoặc .csv."
NOT_UTF8 = "File CSV phải lưu mã UTF-8."
UNREADABLE = "Không đọc được file."
CSV_DELIMITERS = (",", ";")


@dataclass(frozen=True, slots=True)
class ReadRow:
    """Một dòng dữ liệu đã đọc. `values`: trường -> giá trị đã đổi kiểu (None khi ô
    trống hoặc đổi kiểu lỗi). `raw`: trường -> giá trị thô (JSON) để ghi lại vào file
    lỗi. `cell_errors`: trường -> câu lỗi đổi kiểu."""

    row: int
    values: dict[str, Any]
    raw: dict[str, Any]
    cell_errors: dict[str, str]


def _vietnamese_number(value: float) -> str:
    """5000 -> "5.000", 2.5 -> "2,5" (cách viết số của tiếng Việt)."""
    if float(value).is_integer():
        return f"{int(value):,}".replace(",", ".")
    return f"{value:,.1f}".replace(",", " ").replace(".", ",").replace(" ", ".")


def template_mismatch(
    handler: ImportHandler,
    detail: list[str] | None = None,
) -> DomainError:
    """422 `IMPORT_TEMPLATE_MISMATCH`: "File không đúng mẫu {tên}. Tải file mẫu." (tên
    là `handler.mismatch_name`: `template_name`, mặc định nhãn); `detail` (vd. cột
    thiếu) đặt ở trường `file`."""
    return DomainError(
        ErrorCode.IMPORT_TEMPLATE_MISMATCH,
        message=f"File không đúng mẫu {handler.mismatch_name}. Tải file mẫu.",
        fields={"file": detail} if detail else None,
    )


def too_many_rows(max_rows: int) -> DomainError:
    return DomainError(
        ErrorCode.IMPORT_TOO_LARGE,
        message=f"File vượt giới hạn {_vietnamese_number(max_rows)} dòng.",
    )


def too_many_bytes(max_bytes: int) -> DomainError:
    return DomainError(
        ErrorCode.IMPORT_TOO_LARGE,
        message=(
            f"File vượt giới hạn {_vietnamese_number(max_bytes / BYTES_PER_MB)} MB."
        ),
    )


def extension(file_name: str | None) -> str:
    return PurePosixPath((file_name or "").replace("\\", "/")).suffix.lower()


def _normalize_header(value: object) -> str:
    return unicodedata.normalize("NFC", str(value)).strip().casefold()


def map_header(handler: ImportHandler, header: Iterable[object]) -> dict[int, Column]:
    """Vị trí cột trong file -> cột của mẫu. Tiêu đề trùng thì lấy cột đầu tiên. Thiếu
    cột bắt buộc thì `IMPORT_TEMPLATE_MISMATCH`, nêu tên các cột thiếu."""
    names: dict[str, Column] = {}
    for column in handler.columns:
        names[_normalize_header(column.header)] = column
        names[_normalize_header(column.field)] = column
    mapping: dict[int, Column] = {}
    found: set[str] = set()
    for index, cell in enumerate(header):
        if cells.is_blank(cell):
            continue
        column = names.get(_normalize_header(cell))
        if column is not None and column.field not in found:
            mapping[index] = column
            found.add(column.field)
    missing = [
        column.header
        for column in handler.columns
        if column.required and column.field not in found
    ]
    if missing:
        raise template_mismatch(
            handler,
            [MISSING_COLUMNS.format(columns=", ".join(missing))],
        )
    return mapping


def _read_row(
    handler: ImportHandler,
    mapping: dict[int, Column],
    number: int,
    row: tuple[Any, ...],
) -> ReadRow:
    by_field = {column.field: index for index, column in mapping.items()}
    values: dict[str, Any] = {}
    raw_values: dict[str, Any] = {}
    errors: dict[str, str] = {}
    for column in handler.columns:
        index = by_field.get(column.field)
        raw = row[index] if index is not None and index < len(row) else None
        value, error = cells.convert(column.type, raw)
        values[column.field] = value
        raw_values[column.field] = cells.display(raw)
        if error is not None:
            errors[column.field] = error
    return ReadRow(row=number, values=values, raw=raw_values, cell_errors=errors)


def _rows(
    handler: ImportHandler,
    lines: Iterator[tuple[Any, ...]],
    *,
    max_rows: int,
) -> list[ReadRow]:
    """Tiêu đề rồi các dòng dữ liệu (bỏ dòng trống), dừng ngay khi quá `max_rows`."""
    header = next(lines, None)
    if header is None:
        raise template_mismatch(handler, ["File không có dòng tiêu đề."])
    mapping = map_header(handler, header)
    rows: list[ReadRow] = []
    for number, line in enumerate(lines, start=HEADER_ROW + 1):
        if all(cells.is_blank(cell) for cell in line):
            continue
        if len(rows) >= max_rows:
            raise too_many_rows(max_rows)
        rows.append(_read_row(handler, mapping, number, line))
    return rows


def _xlsx_lines(data: bytes) -> Iterator[tuple[Any, ...]]:
    workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    try:
        sheet = workbook.worksheets[0]
        header = next(sheet.iter_rows(max_row=HEADER_ROW, values_only=True), None)
        if header is None:
            return
        # Bỏ ô trống cuối dòng tiêu đề: cột không có tiêu đề bị bỏ qua, nên chỉ đọc tới
        # cột có tiêu đề cuối cùng (sheet khai kích thước lớn không làm chậm việc đọc).
        filled = [i for i, cell in enumerate(header) if not cells.is_blank(cell)]
        width = filled[-1] + 1 if filled else 1
        yield tuple(header[:width])
        yield from sheet.iter_rows(
            min_row=HEADER_ROW + 1,
            max_col=width,
            values_only=True,
        )
    finally:
        workbook.close()


def csv_delimiter(header_line: str) -> str:
    """Dấu phân cách của CSV theo dòng tiêu đề: `;` khi dòng đó có nhiều `;` hơn `,`
    (Excel đặt vùng Việt Nam lưu CSV bằng `;`), không thì `,`."""
    return ";" if header_line.count(";") > header_line.count(",") else ","


def _csv_lines(data: bytes) -> Iterator[tuple[Any, ...]]:
    # Lỗi giải mã (file không phải UTF-8) được ném ra ở đây, trước khi đọc dòng nào.
    text = data.decode("utf-8-sig")
    header_line = text.splitlines()[0] if text else ""
    reader = csv.reader(
        io.StringIO(text, newline=""),
        delimiter=csv_delimiter(header_line),
    )
    for line in reader:
        yield tuple(line)


def read_rows(
    handler: ImportHandler,
    file_name: str | None,
    data: bytes,
    *,
    max_rows: int,
    max_bytes: int,
) -> list[ReadRow]:
    """Các dòng dữ liệu của file (docstring module)."""
    if len(data) > max_bytes:
        raise too_many_bytes(max_bytes)
    suffix = extension(file_name)
    if suffix not in EXTENSIONS:
        raise template_mismatch(handler, [WRONG_EXTENSION])
    lines = _xlsx_lines(data) if suffix == XLSX else _csv_lines(data)
    try:
        return _rows(handler, lines, max_rows=max_rows)
    except DomainError:
        raise
    # File hỏng làm openpyxl hay csv ném đủ loại lỗi.
    except Exception as error:
        logger.info(
            "File import %r (%s) không đọc được: %s.",
            file_name,
            handler.kind,
            type(error).__name__,
        )
        not_utf8 = suffix == CSV and isinstance(error, UnicodeDecodeError)
        detail = NOT_UTF8 if not_utf8 else UNREADABLE
        raise template_mismatch(handler, [detail]) from error
    finally:
        # Dừng sớm (quá số dòng, lỗi) thì đóng workbook ngay, không chờ dọn rác.
        lines.close()
