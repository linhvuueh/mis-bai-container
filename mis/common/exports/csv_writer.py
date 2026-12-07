"""Ghi CSV dùng chung cho file xuất (story 8.5 phần B; "Xuất CSV cho AI").

Python thuần, ghi trong bộ nhớ:

- mã UTF-8 có BOM (Excel tự nhận ra tiếng Việt), phân cách `,`, xuống dòng CRLF
  (RFC 4180), dòng đầu là tên cột; ô có dấu phẩy, nháy kép hay xuống dòng thì được bọc
  trong nháy kép;
- ô `None` thành ô trống; `bool` thành `true`/`false` (như JSON); số giữ dạng `str()`;
- chống chèn công thức (CSV injection, như `common/imports/workbook.py` làm với xlsx):
  ô chuỗi bắt đầu bằng `=`, `+`, `-`, `@`, tab hay CR được thêm dấu `'` ở đầu, để
  Excel/LibreOffice không chạy nó như công thức. Chuỗi vốn bắt đầu bằng `'` cũng được
  thêm một `'`, nên phép thoát không mất thông tin: bên đọc bỏ đúng một dấu `'` đầu ở
  mọi ô bắt đầu bằng `'` là được giá trị gốc;
- giá trị lồng (dict, list, tuple, set) không ghi được vào một ô: TypeError, không ghi
  repr Python ra file.
"""

from __future__ import annotations

import csv
import io
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable
    from collections.abc import Sequence

CSV_ENCODING = "utf-8-sig"
CSV_LINE_TERMINATOR = "\r\n"
CSV_DELIMITER = ","
# Ký tự đầu ô khiến bảng tính hiểu ô là công thức (OWASP CSV injection).
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
FORMULA_ESCAPE = "'"
# Ký tự đầu ô được thêm `FORMULA_ESCAPE`: ký tự công thức và chính `'` (để bên đọc bỏ
# đúng một `'` đầu là ra giá trị gốc).
ESCAPED_PREFIXES = (*FORMULA_PREFIXES, FORMULA_ESCAPE)
_NESTED = (dict, list, tuple, set, frozenset)


def csv_cell(value: object) -> str:
    """Chữ của một ô: None là trống, bool là `true`/`false`, chuỗi bắt đầu bằng
    `ESCAPED_PREFIXES` có thêm `'` ở đầu, số là `str(value)`. Giá trị lồng là
    TypeError."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return FORMULA_ESCAPE + value if value.startswith(ESCAPED_PREFIXES) else value
    if isinstance(value, _NESTED):
        msg = f"Ô CSV không chứa được giá trị lồng ({type(value).__name__})."
        raise TypeError(msg)
    return str(value)


def csv_bytes(header: Sequence[str], rows: Iterable[Sequence[object]]) -> bytes:
    """Nội dung file CSV: dòng tiêu đề `header` rồi các dòng `rows` (mỗi ô qua
    `csv_cell`, kể cả tiêu đề)."""
    buffer = io.StringIO(newline="")
    writer = csv.writer(
        buffer,
        delimiter=CSV_DELIMITER,
        lineterminator=CSV_LINE_TERMINATOR,
        quoting=csv.QUOTE_MINIMAL,
    )
    writer.writerow([csv_cell(name) for name in header])
    writer.writerows([csv_cell(value) for value in row] for row in rows)
    return buffer.getvalue().encode(CSV_ENCODING)
