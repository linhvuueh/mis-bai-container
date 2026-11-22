"""Lớp services của `common` (AD-2, AD-28).

Transaction, khóa, nạp dữ liệu, gọi rules, ghi ORM.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from django.conf import settings
from django.utils import timezone

if TYPE_CHECKING:
    from datetime import datetime


@dataclass(frozen=True, slots=True)
class Meta:
    """Cấu hình runtime SPA đọc một lần lúc khởi động (AD-19, AD-27)."""

    server_now: datetime
    session_idle_timeout_seconds: int
    session_expiry_warning_seconds: int
    # Luật mật khẩu mới hiện trên màn hình (story 1.3).
    password_min_length: int


def get_meta() -> Meta:
    """Chỉ đọc, không ghi gì nên không cần transaction."""
    return Meta(
        server_now=timezone.now(),
        session_idle_timeout_seconds=settings.SESSION_IDLE_TIMEOUT_SECONDS,
        session_expiry_warning_seconds=settings.SESSION_EXPIRY_WARNING_SECONDS,
        password_min_length=settings.PASSWORD_MIN_LENGTH,
    )
