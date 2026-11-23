"""Khóa advisory của PostgreSQL theo transaction (AD-17).

`advisory_xact_lock(namespace, key)` gọi `pg_advisory_xact_lock(int, int)`: chờ tới khi
lấy được khóa, tự nhả khi transaction kết thúc (commit hay rollback), không có hàm nhả
tay. Chỉ gọi trong transaction do `@entrypoint` mở (hàm lõi của service).

Thứ tự khóa toàn cục, giữ đúng để hai thao tác không chờ nhau thành vòng (deadlock):
1. khóa block `(BLOCK, block_id)`, nhiều block thì theo id tăng dần
   (`yard.services.lock_blocks`);
2. khóa dòng Container (`select_for_update`);
3. khóa dòng của `catalog` (vd. dòng Block);
4. khóa `ADMIN_SET` sau cùng.
Khóa dòng khác (vd. dòng User) đứng trước `ADMIN_SET`.

Hai ngoại lệ có chủ ý:
- bản ghi `IdempotencyRecord` (AD-26) được giành bằng câu lệnh đầu tiên của
  transaction, trước mọi khóa trên: nó chỉ chặn yêu cầu cùng người gửi, cùng thao
  tác, cùng key, mà yêu cầu đó cũng giành bản ghi này trước khi lấy khóa nào khác,
  nên không tạo vòng chờ;
- lần nạp cấu hình mặc định (`yard.services.load_default_blocks_core`) tạo dòng Block
  mới rồi mới lấy khóa `(BLOCK, id)`: id chỉ có sau khi tạo, và dòng mới chưa
  transaction nào khác thấy trước khi commit, nên không ai chờ được trên nó.
"""

from __future__ import annotations

from enum import IntEnum
from enum import unique

from django.db import connection

from mis.common.entrypoint import require_transaction

# Khóa của `pg_advisory_xact_lock(int, int)` là hai số nguyên 32 bit có dấu.
_INT4_MIN = -(2**31)
_INT4_MAX = 2**31 - 1


@unique
class LockNamespace(IntEnum):
    """Số đầu của khóa advisory: mỗi loại tài nguyên một số, không đổi số đã dùng.

    `@unique`: hai tên trùng số là lỗi ngay lúc import (không thành bí danh âm thầm).
    """

    # Tập Điều độ/Quản trị còn hoạt động; khóa `(ADMIN_SET, 0)` trước khi đổi vai trò
    # hoặc khóa một Điều độ/Quản trị rồi đếm lại (AD-17).
    ADMIN_SET = 1
    # Một block, key là id của Block (story 2.1): sửa bố cục, và từ story 2.5 mọi thao
    # tác gán ô trong block. Lấy trước khi đọc dữ liệu của block (AD-17).
    BLOCK = 2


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
