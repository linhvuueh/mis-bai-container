"""Khóa advisory của PostgreSQL theo transaction (AD-17).

`advisory_xact_lock(namespace, key)` gọi `pg_advisory_xact_lock(int, int)`: chờ tới khi
lấy được khóa, tự nhả khi transaction kết thúc (commit hay rollback), không có hàm nhả
tay. Chỉ gọi trong transaction do `@entrypoint` mở (hàm lõi của service).

Thứ tự khóa toàn cục: khóa dòng (`select_for_update`) trước, khóa `ADMIN_SET` sau
cùng. Giữ đúng thứ tự này để hai thao tác không chờ nhau thành vòng (deadlock).
"""

from __future__ import annotations

from enum import IntEnum

from django.db import connection

from mis.common.entrypoint import require_transaction

# Khóa của `pg_advisory_xact_lock(int, int)` là hai số nguyên 32 bit có dấu.
_INT4_MIN = -(2**31)
_INT4_MAX = 2**31 - 1


class LockNamespace(IntEnum):
    """Số đầu của khóa advisory: mỗi loại tài nguyên một số, không đổi số đã dùng."""

    # Tập Điều độ/Quản trị còn hoạt động; khóa `(ADMIN_SET, 0)` trước khi đổi vai trò
    # hoặc khóa một Điều độ/Quản trị rồi đếm lại (AD-17).
    ADMIN_SET = 1


def advisory_xact_lock(namespace: LockNamespace, key: int) -> None:
    """Lấy khóa advisory `(namespace, key)` tới hết transaction hiện tại (chờ nếu bận).

    Ngoài transaction là AssertionError (khóa sẽ nhả ngay sau câu lệnh, không giữ được
    gì). `key` ngoài khoảng int4 là ValueError.
    """
    require_transaction()
    if not _INT4_MIN <= key <= _INT4_MAX:
        msg = f"Khóa advisory phải nằm trong khoảng int4, nhận {key}."
        raise ValueError(msg)
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT pg_advisory_xact_lock(%s::int4, %s::int4)",
            [int(namespace), key],
        )
