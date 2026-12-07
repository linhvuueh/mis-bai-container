"""Sinh file xlsx tải về: file mẫu và file lỗi (AD-20, story 2.10 phần B).

Sinh trong bộ nhớ lúc tải, không lưu file. Ô chữ luôn ghi là chữ (kể cả chuỗi bắt đầu
bằng `=`, openpyxl sẽ hiểu là công thức), ký tự điều khiển bị bỏ (xlsx không chứa được).

`append_row`, `fit_columns`, `workbook_bytes` là helper dùng chung cho mọi file xlsx
MIS sinh ra (cả file xuất báo cáo của `reporting`, story 8.3 phần B).
"""

from __future__ import annotations

import io
from typing import TYPE_CHECKING
from typing import Any

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Font

from mis.common.imports import cells

if TYPE_CHECKING:
    from collections.abc import Sequence

    from openpyxl.worksheet.worksheet import Worksheet

    from mis.common.imports.registry import ImportHandler

XLSX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
DATA_SHEET = "Dữ liệu"
GUIDE_SHEET = "Hướng dẫn"
ERROR_SHEET = "Dòng lỗi"
ROW_HEADER = "Dòng"
ERROR_HEADER = "Lỗi"
GUIDE_HEADERS = ("Cột", "Tên trường API", "Bắt buộc", "Kiểu", "Định dạng")
GUIDE_NOTES = (
    (
        "Dòng 1 của sheet đầu là tiêu đề, giữ nguyên tên cột (không phân biệt hoa "
        "thường). Cột thừa bị bỏ qua, dòng trống bị bỏ qua."
    ),
    "Nhận file .xlsx (sheet đầu) hoặc .csv mã UTF-8.",
    (
        "Cột chữ và cột ngày giờ của sheet đầu để định dạng Text, để Excel không đổi "
        "số chuyến (001 thành 1) hay đảo ngày tháng: gõ ngày giờ dạng dd/mm/yyyy "
        "hh:mm (vd. 15/11/2026 14:00)."
    ),
)
# Định dạng Text của Excel cho cột chữ và cột ngày giờ của file mẫu.
TEXT_FORMAT = "@"
TEXT_FORMAT_TYPES = frozenset({cells.CellType.TEXT, cells.CellType.MOMENT})
BOLD = Font(bold=True)
MIN_WIDTH = 12
MAX_WIDTH = 60


def _cell_value(value: Any) -> Any:
    if isinstance(value, str):
        return ILLEGAL_CHARACTERS_RE.sub("", value)
    return value


def append_row(sheet: Worksheet, values: Sequence[Any], *, bold: bool = False) -> None:
    """Thêm một dòng: chuỗi luôn là chữ (không thành công thức), ký tự cấm bị bỏ."""
    sheet.append([_cell_value(value) for value in values])
    for cell in sheet[sheet.max_row]:
        if isinstance(cell.value, str):
            # Chuỗi bắt đầu bằng "=" vẫn là chữ, không thành công thức.
            cell.data_type = "s"
        if bold:
            cell.font = BOLD


def fit_columns(sheet: Worksheet) -> None:
    """Độ rộng cột theo ô dài nhất, trong khoảng `MIN_WIDTH`..`MAX_WIDTH`."""
    for column in sheet.columns:
        longest = max((len(str(cell.value or "")) for cell in column), default=0)
        letter = column[0].column_letter
        sheet.column_dimensions[letter].width = min(
            max(longest + 2, MIN_WIDTH),
            MAX_WIDTH,
        )


def workbook_bytes(workbook: Workbook) -> bytes:
    """Nội dung file xlsx của `workbook`."""
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def template(handler: ImportHandler) -> bytes:
    """File mẫu: sheet đầu chỉ có dòng tiêu đề (cột chữ và ngày giờ định dạng Text);
    sheet "Hướng dẫn" ghi kiểu và định dạng từng cột. Không có dòng mẫu."""
    workbook = Workbook()
    data = workbook.active
    data.title = DATA_SHEET
    append_row(data, [column.header for column in handler.columns], bold=True)
    fit_columns(data)
    for index, column in enumerate(handler.columns, start=1):
        if column.type in TEXT_FORMAT_TYPES:
            letter = data.cell(row=1, column=index).column_letter
            data.column_dimensions[letter].number_format = TEXT_FORMAT
    guide = workbook.create_sheet(GUIDE_SHEET)
    append_row(guide, GUIDE_HEADERS, bold=True)
    for column in handler.columns:
        fmt = cells.TYPE_FORMATS[column.type]
        append_row(
            guide,
            [
                column.header,
                column.field,
                "Có" if column.required else "Không",
                cells.TYPE_LABELS[column.type],
                f"{fmt} {column.hint}".strip(),
            ],
        )
    append_row(guide, [])
    for note in GUIDE_NOTES:
        append_row(guide, [note])
    fit_columns(guide)
    return workbook_bytes(workbook)


def errors(
    handler: ImportHandler,
    rows: Sequence[tuple[int, dict[str, Any], str]],
) -> bytes:
    """File lỗi: các cột gốc (giá trị như trong file đã tải lên), thêm "Dòng" (số dòng
    trong file) và "Lỗi". `rows`: (số dòng, giá trị thô theo trường, câu lỗi)."""
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = ERROR_SHEET
    append_row(
        sheet,
        [*(column.header for column in handler.columns), ROW_HEADER, ERROR_HEADER],
        bold=True,
    )
    for number, raw, message in rows:
        append_row(
            sheet,
            [*(raw.get(column.field) for column in handler.columns), number, message],
        )
    fit_columns(sheet)
    return workbook_bytes(workbook)
