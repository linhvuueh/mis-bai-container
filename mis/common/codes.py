"""Mã nghiệp vụ dạng `<tiền tố>-<số>` (story 3.2).

Mỗi tiền tố một sequence PostgreSQL (`common_code_<tiền tố chữ thường>_seq`), tạo bằng
`RunSQL` trong migration của `common` (`0004_code_sequences`): tiền tố mới phải thêm cả
giá trị enum lẫn một migration tạo sequence (`common/tests/test_codes.py` kiểm).

- `next_code(CodePrefix.GD)` trả `GD-000001`, `GD-000002`, ...: số đệm 0 cho đủ ít nhất
  `CODE_DIGITS` chữ số; vượt 999.999 thì số dài thêm, không quay vòng.
- `nextval` không rollback: transaction bị hủy thì số đó bị bỏ qua (mã có lỗ là chấp
  nhận được, không bao giờ trùng). Cột chứa mã có unique để chặn ghi tay trùng.
- Gọi trong transaction do `@entrypoint` mở (hàm lõi), như các khóa của
  `common.locks`.

Tiền tố dùng ở Epic 3: `GD` (giao dịch cổng đã duyệt), `LX` (lượt xe). Epic sau thêm
`L`, `KH`, `J`.
"""

from __future__ import annotations

from enum import StrEnum
from enum import unique

from django.db import connection

from mis.common.entrypoint import require_transaction

# Số chữ số tối thiểu của phần số (đệm 0).
CODE_DIGITS = 6


@unique
class CodePrefix(StrEnum):
    """Tiền tố của mã nghiệp vụ; mỗi giá trị có một sequence riêng."""

    # Giao dịch cổng đã duyệt (`gate.GateTransaction.code`, story 3.2).
    GD = "GD"
    # Lượt xe (`gate.TruckVisit.code`, story 3.2).
    LX = "LX"


def sequence_name(prefix: CodePrefix) -> str:
    """Tên sequence PostgreSQL của tiền tố, vd. `common_code_gd_seq`."""
    return f"common_code_{CodePrefix(prefix).value.lower()}_seq"


def format_code(prefix: CodePrefix, number: int) -> str:
    """`GD`, 12 -> `GD-000012`."""
    return f"{CodePrefix(prefix).value}-{number:0{CODE_DIGITS}d}"


def next_code(prefix: CodePrefix) -> str:
    """Mã kế tiếp của tiền tố (`nextval` của sequence riêng). Ngoài transaction là
    AssertionError; tiền tố lạ là ValueError."""
    require_transaction()
    name = sequence_name(prefix)
    with connection.cursor() as cursor:
        cursor.execute("SELECT nextval(%s::regclass)", [name])
        (number,) = cursor.fetchone()
    return format_code(prefix, number)
