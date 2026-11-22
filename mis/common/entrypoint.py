"""`@entrypoint`: vỏ transaction của hàm service ngoài cùng (AD-28).

`ATOMIC_REQUESTS = False`, nên chỉ hàm service ngoài cùng mở transaction, bằng
`@entrypoint`. Mỗi thao tác có:
- một hàm lõi: gọi `require_transaction()` ở đầu, không tự mở transaction; service
  điều phối và handler import gọi thẳng hàm lõi;
- một vỏ `@entrypoint` mỏng chỉ gọi hàm lõi; lớp api, lệnh `manage.py` và worker gọi
  vỏ này.

`@entrypoint`:
1. assert khi đã ở trong transaction (gọi lồng trong `@entrypoint` khác hoặc trong
   `transaction.atomic()`);
2. đặt `correlation_id` mới (UUID, `mis.common.correlation`) cho cả lời gọi;
3. chạy hàm trong `transaction.atomic()`;
4. gặp deadlock (40P01) hoặc khóa bận (55P03) thì chạy lại cả hàm một lần (lần đầu đã
   rollback hết); lần hai vẫn gặp thì ném `DomainError(CONFLICT_RETRY)` (409).

`DomainError` đi qua nguyên vẹn; transaction rollback nên không có gì được ghi, kể cả
nhật ký. Idempotency (`Idempotency-Key`) story 1.8 thêm vào đây.

Vì có thể chạy lại, hàm được bọc phải an toàn khi chạy hai lần với cùng tham số:
- tham số đọc lại được (list, tuple, `Sequence`; không truyền generator hay iterator,
  lần hai sẽ thấy rỗng);
- không có tác dụng phụ ngoài CSDL (gửi email, gọi HTTP, ghi file), vì lần đầu chỉ
  rollback được phần trong CSDL.

Atomic bọc test của Django `TestCase` (pytest-django `django_db` không
`transaction=True`) không tính là transaction: trong test đó `@entrypoint` mở một
savepoint, như khi chạy thật nó mở transaction.
"""

from __future__ import annotations

import functools
import logging
from typing import TYPE_CHECKING
from uuid import uuid4

from django.db import DatabaseError
from django.db import transaction

from mis.common.correlation import correlation_scope
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode

if TYPE_CHECKING:
    from collections.abc import Callable

logger = logging.getLogger(__name__)

# SQLSTATE của PostgreSQL được thử lại một lần: deadlock_detected, lock_not_available.
DEADLOCK_DETECTED = "40P01"
LOCK_NOT_AVAILABLE = "55P03"
RETRYABLE_SQLSTATES = frozenset({DEADLOCK_DETECTED, LOCK_NOT_AVAILABLE})


def in_transaction() -> bool:
    """Đang ở trong một transaction thật của CSDL mặc định.

    Không tính atomic do Django `TestCase` mở để bọc test (Django dùng cùng dấu hiệu
    `_from_testcase` cho `atomic(durable=True)`).
    """
    connection = transaction.get_connection()
    return any(
        not getattr(block, "_from_testcase", False)
        for block in connection.atomic_blocks
    )


def require_transaction() -> None:
    """Hàm lõi gọi ở dòng đầu: phải đang chạy trong transaction do `@entrypoint` mở."""
    if not in_transaction():
        msg = (
            "Hàm lõi của service phải chạy trong transaction: gọi qua vỏ @entrypoint "
            "của nó (AD-28), không gọi thẳng từ lớp api hay lệnh manage.py."
        )
        raise AssertionError(msg)


def sqlstate(error: BaseException) -> str | None:
    """SQLSTATE của lỗi CSDL (Django bọc lỗi psycopg, lỗi gốc nằm ở `__cause__`)."""
    for candidate in (error, error.__cause__):
        code = getattr(candidate, "sqlstate", None) or getattr(
            candidate,
            "pgcode",
            None,
        )
        if code:
            return str(code)
    return None


def _is_retryable(error: DatabaseError) -> bool:
    return sqlstate(error) in RETRYABLE_SQLSTATES


def entrypoint[**P, R](func: Callable[P, R]) -> Callable[P, R]:
    """Đánh dấu hàm service ngoài cùng của một thao tác (xem docstring của module)."""

    @functools.wraps(func)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        if in_transaction():
            msg = (
                f"@entrypoint {func.__qualname__} được gọi khi đã ở trong transaction "
                "(trong @entrypoint khác hoặc transaction.atomic). Service điều phối "
                "gọi hàm lõi, không gọi vỏ @entrypoint (AD-28)."
            )
            raise AssertionError(msg)
        with correlation_scope(uuid4()):
            try:
                with transaction.atomic():
                    return func(*args, **kwargs)
            except DatabaseError as error:
                if not _is_retryable(error):
                    raise
                logger.warning(
                    "%s gặp SQLSTATE %s, chạy lại một lần.",
                    func.__qualname__,
                    sqlstate(error),
                )
            # Lần đầu đã rollback hết: chạy lại cả hàm, cùng correlation_id.
            try:
                with transaction.atomic():
                    return func(*args, **kwargs)
            except DatabaseError as error:
                if not _is_retryable(error):
                    raise
                raise DomainError(ErrorCode.CONFLICT_RETRY) from error

    return wrapper
