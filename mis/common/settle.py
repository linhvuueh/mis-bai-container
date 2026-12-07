"""Cửa sổ ổn định và giới hạn thời lượng transaction (AD-10, AD-11; story 8.6 phần A).

Replay cho Unity (phần B) chỉ trả khoảng `[từ, đến)` đã ổn định: mọi transaction có thể
ghi sự kiện mang `occurred_at < đến` đều đã kết thúc. `occurred_at` là giờ *bắt đầu*
transaction, nên một transaction mở lúc T có thể commit sự kiện mang mốc T muộn nhất
lúc T + thời lượng của nó. Hai thứ chặn thời lượng đó:

- `transaction_timeout` của PostgreSQL, đặt cho mọi kết nối qua
  `DATABASES["default"]["OPTIONS"]` (`MIS_TRANSACTION_TIMEOUT_MS`). Quá giới hạn thì
  PostgreSQL ngắt cả phiên (transaction rollback, kết nối đóng);
- hoàn tác (AD-11) chỉ trong `MIS_UNDO_WINDOW_SECONDS`: sự kiện bù của một thao tác
  ghi muộn nhất chừng đó sau thao tác gốc.

Do đó `MIS_SETTLE_WINDOW_SECONDS` ≥ `MIS_UNDO_WINDOW_SECONDS` + timeout (làm tròn lên
giây) + `SETTLE_MARGIN_SECONDS`; `ReportingConfig.ready()` kiểm bằng
`settle_window_problems` (luật thuần ở `rules/settle.py`) lúc khởi động.
`settled_until()` là mốc muộn nhất mà `đến` được phép.

Đường chạy dài có chủ đích nâng giới hạn trên kết nối của chúng lên
`MIS_LONG_TRANSACTION_TIMEOUT_MS` bằng `long_transaction_timeout()` (vẫn hữu hạn); danh
sách ở README, mục "Cửa sổ ổn định và giới hạn transaction". Không dùng cho đường
request web.
"""

from __future__ import annotations

import logging
from contextlib import contextmanager
from datetime import timedelta
from typing import TYPE_CHECKING

from django.conf import settings
from django.db import DEFAULT_DB_ALIAS
from django.db import DatabaseError
from django.db import connections

from mis.common import clock
from mis.common.rules.settle import settle_window_problems

__all__ = ["long_transaction_timeout", "settle_window_problems", "settled_until"]

if TYPE_CHECKING:
    from collections.abc import Iterator
    from datetime import datetime

    from django.db.backends.base.base import BaseDatabaseWrapper

logger = logging.getLogger(__name__)

# Tên setting của PostgreSQL (bản 17 trở lên).
TIMEOUT_SETTING = "transaction_timeout"


def settled_until(now: datetime | None = None) -> datetime:
    """Mốc ổn định: `now` (mặc định `clock.now()`) trừ `MIS_SETTLE_WINDOW_SECONDS`.
    Khoảng replay có `đến` muộn hơn mốc này thì chưa ổn định."""
    current = clock.now() if now is None else now
    return current - timedelta(seconds=settings.MIS_SETTLE_WINDOW_SECONDS)


def _in_real_transaction(conn: BaseDatabaseWrapper) -> bool:
    """Đang trong một atomic thật; không tính atomic do Django `TestCase` mở để bọc test
    (cùng dấu hiệu `_from_testcase` như `atomic(durable=True)` và
    `entrypoint.in_transaction`)."""
    return any(
        not getattr(block, "_from_testcase", False) for block in conn.atomic_blocks
    )


@contextmanager
def long_transaction_timeout(using: str = DEFAULT_DB_ALIAS) -> Iterator[None]:
    """Nâng `transaction_timeout` của phiên trên kết nối `using` lên
    `MIS_LONG_TRANSACTION_TIMEOUT_MS` trong khối `with`, rồi trả lại giá trị trước đó
    (không `RESET`: giá trị trước có thể khác giá trị của kết nối, vd. test đặt nhỏ
    hơn). Giới hạn vẫn hữu hạn: đường kẹt (chờ khóa, câu đọc treo) vẫn kết thúc.

    Chỉ gọi ngoài transaction (`RuntimeError` nếu đang trong atomic): đổi giới hạn giữa
    transaction làm PostgreSQL bật lại bộ đếm từ lúc đổi, phá trần của AD-10. Như
    `atomic(durable=True)`, atomic bọc test của Django `TestCase` không tính: trong đó
    giá trị phiên vẫn đổi (test đọc được), còn bộ đếm đang chạy của transaction bọc
    test giữ nguyên (PostgreSQL chỉ bật bộ đếm khi nó chưa chạy).

    Khi thoát, không bao giờ ném lỗi (không che lỗi đang bay):
    - kết nối đã đóng: không làm gì, kết nối mới mang giá trị của `OPTIONS`;
    - trả lại lỗi CSDL (vd. phiên đã bị ngắt): đóng kết nối, kết nối mới cũng mang giá
      trị của `OPTIONS` (trong atomic bọc test thì chỉ ghi log: rollback của test trả
      lại giá trị).
    Kết nối mở lại *bên trong* khối mang giới hạn thường, không mang giới hạn dài.
    """
    conn = connections[using]
    if _in_real_transaction(conn):
        msg = (
            "long_transaction_timeout() phải gọi ngoài transaction: đổi "
            "transaction_timeout giữa transaction phá trần thời lượng của AD-10."
        )
        raise RuntimeError(msg)
    previous: str | None = None
    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT current_setting(%s)", [TIMEOUT_SETTING])
            (previous,) = cursor.fetchone()
            cursor.execute(
                "SELECT set_config(%s, %s, false)",
                [TIMEOUT_SETTING, str(settings.MIS_LONG_TRANSACTION_TIMEOUT_MS)],
            )
        yield
    finally:
        if previous is not None:
            _restore(using, previous)


def _restore(using: str, previous: str) -> None:
    conn = connections[using]
    if conn.connection is None or conn.needs_rollback:
        return
    try:
        with conn.cursor() as cursor:
            cursor.execute(
                "SELECT set_config(%s, %s, false)",
                [TIMEOUT_SETTING, previous],
            )
    except DatabaseError:
        logger.warning(
            "Không trả lại được transaction_timeout (%s): bỏ kết nối để kết nối mới "
            "mang giá trị cấu hình.",
            previous,
            exc_info=True,
        )
        if not conn.in_atomic_block:
            conn.close()
