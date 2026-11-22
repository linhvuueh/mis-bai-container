"""Luật hết phiên vì không hoạt động (AD-17, NFR-07).

Phiên hết khi từ mốc hoạt động cuối đã qua `idle_timeout_seconds`. Mốc do services đọc
từ phiên Django; giờ hiện tại truyền vào (rules không đọc giờ hệ thống).
"""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from datetime import datetime


def session_expires_at(last_activity: datetime, idle_timeout_seconds: int) -> datetime:
    """Lúc phiên hết nếu từ `last_activity` không còn request thường nào."""
    return last_activity + timedelta(seconds=idle_timeout_seconds)


def is_session_expired(
    last_activity: datetime,
    now: datetime,
    idle_timeout_seconds: int,
) -> bool:
    """Đã tới hoặc đã qua lúc hết phiên."""
    return now >= session_expires_at(last_activity, idle_timeout_seconds)
