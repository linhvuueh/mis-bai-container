"""Schema vào/ra của API `common` (JSON snake_case, enum chữ HOA)."""

from datetime import datetime

from ninja import Schema


class MetaOut(Schema):
    server_now: datetime
    session_idle_timeout_seconds: int
    session_expiry_warning_seconds: int
    session_heartbeat_interval_seconds: int
    password_min_length: int


class SessionOut(Schema):
    """Hạn phiên: SPA tính giờ còn lại theo `expires_at` trừ `server_now` (không lấy
    đồng hồ máy khách làm mốc)."""

    expires_at: datetime
    server_now: datetime
