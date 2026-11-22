"""`correlation_id` của lời gọi `@entrypoint` đang chạy (AD-28).

Mỗi lời gọi `@entrypoint` đặt một UUID mới; mọi bản ghi nhật ký của lời gọi đó mang
cùng UUID, nhờ vậy gom được các thay đổi của một thao tác. Lưu bằng `ContextVar` nên
mỗi luồng (và mỗi task async) có giá trị riêng.

Python thuần, không import django.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator
    from uuid import UUID

_current: ContextVar[UUID | None] = ContextVar("mis_correlation_id", default=None)


def current_correlation_id() -> UUID | None:
    """UUID của lời gọi `@entrypoint` hiện tại; None khi không ở trong lời gọi nào."""
    return _current.get()


@contextmanager
def correlation_scope(correlation_id: UUID) -> Iterator[UUID]:
    """Đặt `correlation_id` trong khối `with`, ra khỏi khối thì trả lại giá trị cũ."""
    token = _current.set(correlation_id)
    try:
        yield correlation_id
    finally:
        _current.reset(token)
