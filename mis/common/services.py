"""Lớp services của `common` (AD-2, AD-28).

Transaction, khóa, nạp dữ liệu, gọi rules, ghi ORM.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC
from datetime import datetime
from typing import TYPE_CHECKING

from django.conf import settings
from django.utils import timezone

from mis.common.rules.sessions import is_session_expired
from mis.common.rules.sessions import session_expires_at

if TYPE_CHECKING:
    from django.contrib.sessions.backends.base import SessionBase


@dataclass(frozen=True, slots=True)
class Meta:
    """Cấu hình runtime SPA đọc một lần lúc khởi động (AD-19, AD-27)."""

    server_now: datetime
    session_idle_timeout_seconds: int
    session_expiry_warning_seconds: int
    # Màn hiện trường gửi heartbeat gia hạn phiên tối đa một lần mỗi chừng này giây.
    session_heartbeat_interval_seconds: int
    # Luật mật khẩu mới hiện trên màn hình (story 1.3).
    password_min_length: int


def get_meta() -> Meta:
    """Chỉ đọc, không ghi gì nên không cần transaction."""
    return Meta(
        server_now=timezone.now(),
        session_idle_timeout_seconds=settings.SESSION_IDLE_TIMEOUT_SECONDS,
        session_expiry_warning_seconds=settings.SESSION_EXPIRY_WARNING_SECONDS,
        session_heartbeat_interval_seconds=settings.SESSION_HEARTBEAT_INTERVAL_SECONDS,
        password_min_length=settings.PASSWORD_MIN_LENGTH,
    )


# ------------------------------------------------------------------------------------
# Phiên đăng nhập (AD-17): máy chủ tự đo thời gian không hoạt động bằng một mốc lưu
# trong phiên Django, không đổi thời hạn cookie. Mốc được ghi khi đăng nhập, ở mỗi
# request thường (SessionActivityMiddleware) và khi gia hạn; request poll không ghi.
# Phiên Django tự lưu xuống CSDL ở cuối request (SessionMiddleware), nên các hàm dưới
# không mở transaction.
# ------------------------------------------------------------------------------------

# Khóa trong phiên Django: mốc hoạt động cuối, giây epoch UTC (số thực, JSON được).
SESSION_ACTIVITY_KEY = "_mis_last_activity"


@dataclass(frozen=True, slots=True)
class SessionStatus:
    """Hạn của phiên hiện tại cho bộ theo dõi phiên của SPA."""

    expires_at: datetime
    server_now: datetime


def last_activity(session: SessionBase) -> datetime | None:
    """Mốc hoạt động cuối; None khi phiên chưa có mốc (phiên tạo trước story 1.5,
    SessionActivityMiddleware ghi mốc ở request đầu tiên thấy nó)."""
    value = session.get(SESSION_ACTIVITY_KEY)
    if not isinstance(value, int | float):
        return None
    return datetime.fromtimestamp(value, tz=UTC)


def record_activity(session: SessionBase, now: datetime | None = None) -> datetime:
    """Ghi mốc hoạt động (đăng nhập, request thường, gia hạn); trả mốc vừa ghi."""
    moment = now if now is not None else timezone.now()
    session[SESSION_ACTIVITY_KEY] = moment.timestamp()
    return moment


def is_expired(session: SessionBase, now: datetime | None = None) -> bool:
    """Phiên đã quá thời hạn không hoạt động. Phiên chưa có mốc thì chưa hết (middleware
    ghi mốc ngay ở request này)."""
    last = last_activity(session)
    if last is None:
        return False
    return is_session_expired(
        last,
        now if now is not None else timezone.now(),
        settings.SESSION_IDLE_TIMEOUT_SECONDS,
    )


def _status(last: datetime, now: datetime) -> SessionStatus:
    return SessionStatus(
        expires_at=session_expires_at(last, settings.SESSION_IDLE_TIMEOUT_SECONDS),
        server_now=now,
    )


def get_session_status(session: SessionBase) -> SessionStatus:
    """Hạn phiên, không gia hạn. Phiên chưa có mốc thì tính như vừa hoạt động."""
    now = timezone.now()
    return _status(last_activity(session) or now, now)


def extend_session(session: SessionBase) -> SessionStatus:
    """Nút "Gia hạn" và heartbeat màn hiện trường: ghi mốc hoạt động rồi trả hạn mới."""
    now = record_activity(session)
    return _status(now, now)
