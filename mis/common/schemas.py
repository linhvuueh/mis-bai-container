"""Schema vào/ra của API `common` (JSON snake_case, enum chữ HOA)."""

from datetime import datetime

from ninja import Schema


class MetaOut(Schema):
    server_now: datetime
    session_idle_timeout_seconds: int
    session_expiry_warning_seconds: int
    password_min_length: int
